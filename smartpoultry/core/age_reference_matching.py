"""Match a photo against a prepared library using the existing ONNX features."""
import json
import logging
import math
import os
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from . import free_inference

logger = logging.getLogger(__name__)
VIEWS = {"whole_bird", "leg_closeup", "spur_closeup"}
ONLINE_VIEW = 'spur_closeup'
UNAVAILABLE = 'Reference matching is unavailable because a compatible verified-age library has not been configured.'


def embedding_session():
    # Expose the existing ResNet feature vector without modifying the deployed file.
    import onnx
    import onnxruntime

    model = onnx.load(free_inference.verified_file('age.onnx'))
    age_head = next(node for node in model.graph.node if model.graph.output[0].name in node.output)
    if age_head.op_type != 'Gemm':
        raise ValueError('The installed age model does not have the expected linear age head.')
    features = age_head.input[0]
    model.graph.output.append(onnx.helper.make_tensor_value_info(features, onnx.TensorProto.FLOAT, [1, 512]))
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    options.enable_cpu_mem_arena = False
    options.enable_mem_pattern = False
    return onnxruntime.InferenceSession(
        model.SerializeToString(), sess_options=options, providers=['CPUExecutionProvider'],
    )


def infer(session, row):
    meta = free_inference.metadata('age')
    with Image.open(row['path']) as source:
        free_inference.check_image_size(source)
        image = ImageOps.exif_transpose(source).convert('RGB')
        image = image.resize((meta['image_size'],) * 2, Image.Resampling.BILINEAR)
        pixels = np.asarray(image, dtype=np.float32).transpose(2, 0, 1) / 255
    mean = np.asarray(meta['mean'], dtype=np.float32)[:, None, None]
    std = np.asarray(meta['std'], dtype=np.float32)[:, None, None]
    outputs = session.run(None, {session.get_inputs()[0].name: ((pixels - mean) / std)[None]})
    age, features = float(outputs[0].item()), outputs[1].ravel()
    norm = np.linalg.norm(features)
    if not np.isfinite(age) or not np.isfinite(norm) or norm == 0:
        raise ValueError(f'Invalid model output for {row["chicken_id"]}.')
    return round(max(meta['age_min'], min(meta['age_max'], age)), 1), features / norm


def match(query, view, references, min_similarity, max_age_spread):
    candidates = [
        (float(query @ features), row)
        for row, features in references if row['photo_view'] == view
    ]
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    neighbors = [(similarity, row) for similarity, row in candidates[:3] if similarity >= min_similarity]
    evidence = [
        {key: row[key] for key in ('chicken_id', 'source_group', 'age_months', 'record_reference')}
        | {'cosine_similarity': similarity}
        for similarity, row in neighbors
    ]
    if len(neighbors) < 3 or len({row['source_group'] for _, row in neighbors}) < 2:
        return None, 'Insufficient strong matches across sources', evidence
    ages = [row['age_months'] for _, row in neighbors]
    if max(ages) - min(ages) > max_age_spread:
        return None, 'Matched ages disagree', evidence
    return round(float(np.median(ages)), 1), 'Estimated from verified-age references', evidence


@lru_cache(maxsize=2)
def _read_index(path, modified):
    if path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError('Reference index exceeds 16 MiB.')
    data = json.loads(path.read_text(encoding='utf-8'))
    expected = {entry['filename']: entry['sha256'] for entry in free_inference.manifest()['files']
                if entry['filename'] in {'age.onnx', 'age.json'}}
    if data['version'] != 1 or data['inference_files'] != expected:
        raise ValueError('Reference index does not match the deployed age model.')
    similarity = float(data['min_similarity'])
    spread = float(data['max_age_spread_months'])
    if not 0 < similarity <= 1 or not 0 <= spread <= 2:
        raise ValueError('Invalid matching thresholds.')

    library, ids = [], set()
    for row in data['references']:
        if row['photo_view'] != ONLINE_VIEW:
            continue
        features = np.asarray(row['features'], dtype=np.float32)
        age = float(row['age_months'])
        bird_id = row['chicken_id']
        if (not 1 <= age <= 24 or not bird_id or bird_id in ids
                or not row['source_group'] or not row['record_reference']
                or features.shape != (512,) or not math.isclose(float(np.linalg.norm(features)), 1, abs_tol=1e-4)):
            raise ValueError('Invalid or duplicate reference record.')
        ids.add(bird_id)
        library.append(({key: row[key] for key in ('chicken_id', 'source_group', 'record_reference', 'photo_view')}
                        | {'age_months': age}, features))
    if len(library) < 3 or len({row['source_group'] for row, _ in library}) < 2:
        raise ValueError('The library needs three spur close-ups from at least two sources.')
    return library, similarity, spread


def configured_index():
    location = os.environ.get('SMARTPOULTRY_AGE_REFERENCE_INDEX', '').strip()
    if location:
        path = Path(location)
        try:
            return _read_index(path, path.stat().st_mtime_ns)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            logger.warning('The chicken age reference index could not be loaded.')
    return None


def predict_reference_age(photo, index):
    library, similarity, spread = index
    try:
        with free_inference.LOCK:
            session = embedding_session()
            try:
                _, query = infer(session, {'path': photo, 'chicken_id': 'upload'})
            finally:
                del session
        age, reason, evidence = match(query, ONLINE_VIEW, library, similarity, spread)
        if age is None:
            return None, reason + '. Try a sharp side-on photo with the spur base and tip in frame.'
        return {'age_months': age, 'method': 'reference_matching', 'match_count': len(evidence),
                'age_min': min(row['age_months'] for row in evidence),
                'age_max': max(row['age_months'] for row in evidence)}, ''
    except Exception:
        # ONNX Runtime exposes several backend-specific exception types.
        logger.warning('Chicken age reference inference failed.')
        return None, 'Reference matching could not analyze this photo. Please try again.'
    finally:
        photo.seek(0)
