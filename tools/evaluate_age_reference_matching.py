"""Compare verified-photo matching with the existing ONNX age estimate offline.

Use the unseen-evaluation CSV columns plus source_group and photo_view.
Allowed views are whole_bird, leg_closeup, and spur_closeup. Paths are relative
to the manifest. Set matching thresholds using separate development data
before running this tool against a fresh test manifest.
"""
import argparse
import csv
import json
import math
from pathlib import Path

from evaluate_unseen_chickens import ROOT, prepare_model, validate
from core.age_reference_matching import VIEWS, embedding_session, infer, match
from age_evaluation_metrics import metrics
from audit_spur_dataset import inspect


def read_rows(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return [{**row, 'image': str((path.parent / row.get('image', '')).resolve())}
                for row in csv.DictReader(stream)]


def load_datasets(reference_path, test_path):
    references, tests = read_rows(reference_path), read_rows(test_path)
    if not references or not tests:
        raise ValueError('Provide a populated reference manifest and a separate populated test manifest.')
    accepted = check_photos(references + tests)
    references, tests = accepted[:len(references)], accepted[len(references):]
    if {row['source_group'] for row in references} & {row['source_group'] for row in tests}:
        raise ValueError('Reference and test photos must come from different farm or source groups.')
    return references, tests


def load_training_diagnostic(reference_path, test_path):
    """Allow audited training photos as references for an offline diagnostic only."""
    with (ROOT / 'reports/dataset_audit/visual_family_members.csv').open(encoding='utf-8-sig', newline='') as stream:
        training = {row['pixel_sha256']: row for row in csv.DictReader(stream)}
    with (ROOT / 'reports/dataset_audit/image_inventory.csv').open(encoding='utf-8-sig', newline='') as stream:
        known = [row for row in csv.DictReader(stream) if not row['error']]
    references, tests = read_rows(reference_path), read_rows(test_path)
    if len(references) < 3 or not tests:
        raise ValueError('Provide at least three audited reference families and a comparison set.')
    fingerprints = {int(row['dhash'], 16) for row in known if row['dhash']}
    known_pixels = {row['pixel_sha256'] for row in known}
    seen_test_pixels = set()
    used_families = set()
    for row in references + tests:
        age = float(row['age_months'])
        if not math.isfinite(age) or not 1 <= age <= 24 or row['photo_view'] not in VIEWS:
            raise ValueError(f'Unsupported age or view for {row["chicken_id"]}.')
        if not all(row.get(field, '').strip() for field in ('chicken_id', 'source_group', 'record_reference')):
            raise ValueError('Every comparison row needs an ID, a source group and an age reference.')
        row['age_months'] = age
        row['path'] = Path(row['image'])
    for row in references:
        photo = inspect(row['path'])
        audited = training.get(photo['pixel_sha256'])
        if (not audited or audited['age_verified'] != 'yes' or float(audited['age_months']) != row['age_months']
                or audited['source_family'] != row['source_group'] or row['source_group'] in used_families):
            raise ValueError(f'Reference must match a unique audited visual family and its existing age label: {row["chicken_id"]}.')
        used_families.add(row['source_group'])
    exclusions = []
    accepted = []
    if len({row['chicken_id'] for row in references + tests}) != len(references) + len(tests):
        raise ValueError('Use each candidate ID only once.')
    for row in tests:
        photo = inspect(row['path'])
        if photo['error']:
            raise ValueError(f'Could not decode the comparison photo for {row["chicken_id"]}.')
        image_hash = int(photo['dhash'], 16)
        if (photo['pixel_sha256'] in known_pixels or photo['pixel_sha256'] in seen_test_pixels
                or any((image_hash ^ other).bit_count() <= 5 for other in fingerprints)):
            exclusions.append({'chicken_id': row['chicken_id'], 'reason': 'Exact or near-duplicate image match'})
            continue
        seen_test_pixels.add(photo['pixel_sha256'])
        fingerprints.add(image_hash)
        accepted.append(row)
    if not accepted:
        raise ValueError('No comparison photos passed image-duplicate screening.')
    return references, accepted, exclusions


def check_photos(rows):
    for row in rows:
        for field in ('chicken_id', 'source_group'):
            row[field] = (row.get(field) or '').strip().casefold()
        if not row['source_group'] or row.get('photo_view') not in VIEWS:
            raise ValueError('Every row needs a farm or source group and one supported photo view.')
    if len({row['chicken_id'] for row in rows}) != len(rows):
        raise ValueError('Use one photo per bird across the two manifests.')
    inventory = ROOT / 'reports/dataset_audit/image_inventory.csv'
    with inventory.open(encoding='utf-8', newline='') as stream:
        known = [row for row in csv.DictReader(stream) if not row['error']]
    accepted, issues = validate(rows, known, ROOT)
    if issues:
        raise ValueError(f'Photo provenance or duplicate check failed: {issues[0]}')
    return accepted


def build_index(reference_path, min_similarity, max_age_spread):
    references = [row for row in check_photos(read_rows(reference_path)) if row['photo_view'] == 'spur_closeup']
    if len(references) < 3 or len({row['source_group'] for row in references}) < 2:
        raise ValueError('The online index needs three verified spur close-ups from at least two sources.')
    _, _, _, model = prepare_model('onnx')
    session = embedding_session()
    return {
        'version': 1,
        'inference_files': model['inference_files'],
        'min_similarity': min_similarity,
        'max_age_spread_months': max_age_spread,
        'references': [
            {key: row[key] for key in ('chicken_id', 'source_group', 'record_reference', 'photo_view', 'age_months')}
            | {'features': infer(session, row)[1].tolist()} for row in references
        ],
    }


def score(rows, prediction_key):
    completed = [{'age_months': row['age_months'], 'prediction_months': row[prediction_key]}
                 for row in rows if row[prediction_key] is not None]
    summary = metrics(completed)
    passes = round((summary['within_1_month_fraction'] or 0) * len(completed))
    return {
        'eligible_birds': len(rows),
        'estimates': len(completed),
        'withheld': len(rows) - len(completed),
        'within_one_month_count': passes,
        'within_one_month_percent': 100 * passes / len(rows) if rows else None,
        'mae_months_on_estimates': summary['mae_months'],
    }


def evaluate(references, tests, min_similarity, max_age_spread):
    _, _, _, model = prepare_model('onnx')
    session = embedding_session()
    library = [(row, infer(session, row)[1]) for row in references]
    results = []
    for row in tests:
        baseline, query = infer(session, row)
        prediction, reason, matches = match(query, row['photo_view'], library, min_similarity, max_age_spread)
        results.append({
            **{key: row[key] for key in ('chicken_id', 'source_group', 'age_months', 'photo_view', 'record_reference')},
            'baseline_months': baseline, 'matched_months': prediction, 'reason': reason, 'matches': matches,
            'assisted_months': baseline if prediction is None else round((baseline + prediction) / 2, 1),
        })
    cohorts = {'all': results}
    for low, high in ((1, 7), (7, 13), (13, 25)):
        cohorts[f'{low} to under {high} months'] = [row for row in results if low <= row['age_months'] < high]
    return {
        'scope': 'Offline model comparison. Does not include the production upload and subject checks.',
        'model': model,
        'reference_birds': len(references),
        'matching': {'neighbors': 3, 'min_similarity': min_similarity, 'max_age_spread_months': max_age_spread},
        'scores': {name: {'baseline': score(rows, 'baseline_months'), 'matching': score(rows, 'matched_months'),
                          'assisted': score(rows, 'assisted_months')}
                   for name, rows in cohorts.items()},
        'results': results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--references', type=Path, required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--test', type=Path)
    action.add_argument('--build-index', action='store_true',
                        help='Write the verified spur reference index for SMARTPOULTRY_AGE_REFERENCE_INDEX.')
    parser.add_argument('--min-similarity', type=float, required=True)
    parser.add_argument('--max-age-spread', type=float, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--training-diagnostic', action='store_true',
                        help='Use audited training reference photos in an offline comparison. Cannot build a live index.')
    args = parser.parse_args()
    if args.training_diagnostic and not args.test:
        parser.error('--training-diagnostic requires --test.')
    if not 0 < args.min_similarity <= 1 or not 0 <= args.max_age_spread <= 2:
        parser.error('Choose a cosine similarity in (0, 1] and an age spread from 0 to 2 months.')
    try:
        if args.build_index:
            report = build_index(args.references, args.min_similarity, args.max_age_spread)
        elif args.training_diagnostic:
            references, tests, exclusions = load_training_diagnostic(args.references, args.test)
            report = evaluate(references, tests, args.min_similarity, args.max_age_spread)
            report['scope'] = (
                'Preliminary offline comparison using training references. Candidate labels are from existing records '
                'and owner captions. Image screening does not verify bird or source independence. '
                'The web upload and subject checks are outside this comparison.'
            )
            report['exclusions'] = exclusions
        else:
            references, tests = load_datasets(args.references, args.test)
            report = evaluate(references, tests, args.min_similarity, args.max_age_spread)
        with args.output.open('x', encoding='utf-8') as stream:
            json.dump(report, stream, indent=2, allow_nan=False)
            stream.write('\n')
    except (OSError, ValueError, RuntimeError, ImportError) as exc:
        parser.exit(1, f'Evaluation stopped: {exc}\n')


if __name__ == '__main__':
    main()
