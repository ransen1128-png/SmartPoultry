"""Read-only independent evaluation gate; never trains or replaces a model.

CSV fields: image,age_months,chicken_id,age_verified,identity_verified,
not_in_training_verified,record_reference. Verification fields must be 'yes'.
References must identify an actual age/identity and training-membership record.
"""
import argparse
import csv
import hashlib
import json
import sys
import random
from datetime import datetime,timezone
from pathlib import Path
from collections import Counter
from io import BytesIO

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'smartpoultry'))
from audit_spur_dataset import digest, inspect, EXTENSIONS
from age_evaluation_metrics import metrics


def validate(rows, known, base):
    issues, accepted, seen = [], [], set()
    hashes = {r['sha256'] for r in known}
    pixels = {r['pixel_sha256'] for r in known}
    dhashes = {int(r['dhash'], 16) for r in known if r.get('dhash')}
    for number, row in enumerate(rows, 2):
        reasons = []
        path = Path(row.get('image', ''))
        if not path.is_absolute(): path = base / path
        if not path.is_file():
            issues.append({'line': number, 'reasons': ['Missing image file']}); continue
        image = inspect(path)
        if image['error']: reasons.append('Image cannot be decoded')
        if image['sha256'] in hashes or image['pixel_sha256'] in pixels:
            reasons.append('Identical training-corpus image; cannot be an unseen test')
        elif image['dhash'] and any((int(image['dhash'], 16) ^ h).bit_count() <= 6 for h in dhashes):
            reasons.append('Visual similarity requires provenance review before independent testing')
        if image['pixel_sha256'] in seen: reasons.append('Duplicate within evaluation set')
        seen.add(image['pixel_sha256'])
        try:
            age = float(row.get('age_months', ''))
            if not 1 <= age <= 24: raise ValueError()
        except ValueError:
            age = None; reasons.append('Age must be verified and within 1-24 months')
        for field in ('age_verified', 'identity_verified', 'not_in_training_verified'):
            if row.get(field) != 'yes': reasons.append(f'{field} must be yes with supporting records')
        if not row.get('chicken_id', '').strip() or not row.get('record_reference', '').strip():
            reasons.append('Persistent chicken ID and provenance reference are required')
        if reasons: issues.append({'line': number, 'image': str(path), 'reasons': reasons})
        else: accepted.append({**row, **image, 'age_months': age})
    # Near-identical evaluation frames are also blocked, rather than inflated as independent samples.
    for i, row in enumerate(accepted):
        if any((int(row['dhash'], 16) ^ int(other['dhash'], 16)).bit_count() <= 6 for other in accepted[:i]):
            issues.append({'image': row['path'], 'reasons': ['Near-identical evaluation frames need review']})
    return accepted, issues


def screen_folder(folder, known):
    known_hashes = {row['sha256'] for row in known}
    photos = [path for path in folder.rglob('*') if path.is_file() and path.suffix.lower() in EXTENSIONS]
    known_count = sum(digest(photo) in known_hashes for photo in photos)
    return {
        'folder': str(folder), 'image_files': len(photos),
        'exact_known_corpus_matches': known_count,
        'images_requiring_provenance_review': len(photos) - known_count,
    }


def prepare_model(runtime):
    from core.age_model_registry import candidate_entry

    candidate = candidate_entry()
    variant = 'finetuned' if candidate else 'original'
    if runtime == 'onnx':
        from core import free_inference

        if not free_inference.age_ready(variant):
            raise RuntimeError(f'The application ONNX export for {variant} is unavailable or failed verification.')
        artifact = free_inference.verified_file('age.onnx')
        preprocessing = free_inference.verified_file('age.json')
        checkpoint_hash = free_inference.metadata('age')['sha256']
        if candidate and checkpoint_hash != candidate['sha256']:
            raise RuntimeError('The ONNX export does not match the registered age checkpoint.')
        predict = free_inference.predict_age
    else:
        from core.rooster_age_classifier import MODEL_PATH, predict_rooster_age

        artifact = candidate['resolved_path'] if candidate else MODEL_PATH
        checkpoint_hash = digest(artifact)
        if candidate and checkpoint_hash != candidate['sha256']:
            raise RuntimeError('Checkpoint differs from its registered checksum.')
        preprocessing = None
        predict = predict_rooster_age
    files = {artifact: digest(artifact)}
    if preprocessing:
        files[preprocessing] = digest(preprocessing)
    identity = {
        'runtime': runtime, 'model_variant': variant, 'checkpoint_sha256': checkpoint_hash,
        'inference_files': {path.name: sha for path, sha in files.items()},
        'scope': 'Age model on eligible photos with known subjects. The web upload and subject detection are outside this score.',
    }
    return predict, variant, files, identity


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path)
    parser.add_argument('--screen-folder', type=Path,
                        help='Audit exact known-corpus file matches in an additional photo directory.')
    parser.add_argument('--runtime', choices=('onnx', 'pytorch'), default='onnx',
                        help='Inference backend (default: the ONNX runtime used on Render).')
    parser.add_argument('--provenance',type=Path,help='Existing capture/identity register supporting the manifest. Its digest is saved; verification still requires human review.')
    parser.add_argument('--output', type=Path, default=ROOT/'reports/unseen_evaluation')
    args = parser.parse_args()
    if args.screen_folder is not None and not args.screen_folder.is_dir():
        parser.error('--screen-folder must be an existing directory.')
    args.output.mkdir(parents=True, exist_ok=True)
    with (ROOT/'reports/dataset_audit/image_inventory.csv').open(encoding='utf-8', newline='') as f:
        known = [r for r in csv.DictReader(f) if r.get('age_months') and not r['error']]
    report = {'independent_evaluation_executed': False, 'source_images_unchanged': True,
              'generated_utc':datetime.now(timezone.utc).isoformat(), 'seed':2026,
              'requested_runtime': args.runtime,
              'known_distinct_photos': len({r['pixel_sha256'] for r in known}),
              'panel_target': {'absolute_error_tolerance_months': 1, 'required_percent': 90,
                               'evaluated_images': 0, 'evaluated_chickens': 0,
                               'measured_percent': None, 'met': None},
              'limitation': 'Hash screening cannot establish chicken identity. Provenance requires human confirmation against training history.'}
    if args.screen_folder is not None:
        report['folder_screen'] = screen_folder(args.screen_folder, known)
    if args.manifest is None:
        sources = [inspect(p) for p in (ROOT/'spurs images').rglob('*') if p.suffix.lower() in EXTENSIONS]
        known_pixels = {r['pixel_sha256'] for r in known}
        report.update(status='blocked_no_verified_unseen_manifest', existing_source_files=len(sources),
                      existing_source_files_already_in_corpus=sum(r['pixel_sha256'] in known_pixels for r in sources),
                      missing=['Verified persistent chicken identities and ages for photographs outside all prior training',
                               'Capture/register references confirming those chickens were not in prior training'])
        with (args.output/'manifest_template.csv').open('w', newline='', encoding='utf-8') as f:
            csv.writer(f).writerow(['image','age_months','chicken_id','age_verified','identity_verified','not_in_training_verified','record_reference'])
    else:
        manifest_hash=hashlib.sha256(args.manifest.read_bytes()).hexdigest()
        with args.manifest.open(encoding='utf-8-sig', newline='') as f: rows = list(csv.DictReader(f))
        accepted, issues = validate(rows, known, args.manifest.resolve().parent)
        if args.provenance is None or not args.provenance.is_file():
            issues.append({'reasons':['Provide --provenance pointing to the existing age/identity/capture register supporting the manifest.']})
        report.update(status='blocked_manifest_review', rows=len(rows), issues=issues)
        if rows and not issues:
            predict, variant, model_files, model_identity = prepare_model(args.runtime)
            predictions = []
            for row in accepted:
                content=Path(row['path']).read_bytes()
                if hashlib.sha256(content).hexdigest()!=row['sha256']:raise RuntimeError('Image changed after validation')
                result = predict(BytesIO(content), model_variant=variant)
                if result is None: raise RuntimeError('Inference failed; no evaluation success recorded')
                predictions.append({'chicken_id':row['chicken_id'], 'sha256':row['sha256'],
                    'age_months':row['age_months'], 'prediction_months':result['age_months']})
            report.update(status='completed_with_provenance_attestation', independent_evaluation_executed=True,
                metrics=metrics(predictions), distinct_chickens=len({r['chicken_id'] for r in predictions}),
                chicken_balanced_mae_months=sum(sum(abs(r['prediction_months']-r['age_months']) for r in predictions if r['chicken_id']==chicken)/n
                    for chicken,n in Counter(r['chicken_id'] for r in predictions).items())/len({r['chicken_id'] for r in predictions}),
                per_age={str(age): metrics([r for r in predictions if r['age_months']==age]) for age in sorted(set(range(1,25))|{r['age_months'] for r in predictions})},
                predictions=predictions, checkpoint_sha256=model_identity['checkpoint_sha256'],
                evaluated_model=model_identity,
                manifest_sha256=manifest_hash,
                provenance_sha256=hashlib.sha256(args.provenance.read_bytes()).hexdigest(),
                age_groups={f'{low}-{low+5}':metrics([r for r in predictions if low<=r['age_months']<low+6]) for low in (1,7,13,19)})
            if any(digest(path) != expected for path, expected in model_files.items()):
                raise RuntimeError('An inference file changed during evaluation.')
            if hashlib.sha256(args.manifest.read_bytes()).hexdigest()!=manifest_hash:raise RuntimeError('Manifest changed during evaluation')
            within_one_month = report['metrics']['within_1_month_fraction']
            report['panel_target'].update(
                evaluated_images=len(predictions), evaluated_chickens=report['distinct_chickens'],
                measured_percent=within_one_month * 100, met=within_one_month >= .90,
            )
            bird_errors=[sum(abs(r['prediction_months']-r['age_months']) for r in predictions if r['chicken_id']==bird)/count for bird,count in Counter(r['chicken_id'] for r in predictions).items()]
            rng=random.Random(2026)
            draws=sorted(sum(rng.choices(bird_errors,k=len(bird_errors)))/len(bird_errors) for _ in range(2000))
            report['bird_bootstrap_mae_interval_95_months']=[draws[49],draws[1949]]
            report['small_sample_warning']=len(bird_errors)<30
            with (args.output/'predictions.csv').open('w',newline='',encoding='utf-8') as f:
                writer=csv.DictWriter(f,fieldnames=list(predictions[0]));writer.writeheader();writer.writerows(predictions)
            with (args.output/'confusion_rounded_months.csv').open('w',newline='',encoding='utf-8') as f:
                writer=csv.writer(f);writer.writerow(['actual_age/predicted_age',*range(1,25)])
                for age in range(1,25):writer.writerow([age,*[sum(round(r['age_months'])==age and max(1,min(24,round(r['prediction_months'])))==guess for r in predictions) for guess in range(1,25)]])
    (args.output/'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k not in ('predictions','checkpoint')}, indent=2))
    return 0 if report['independent_evaluation_executed'] else 2


if __name__ == '__main__': sys.exit(main())
