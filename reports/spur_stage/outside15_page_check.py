"""Read-only: run the project's estimator-page checks (Render/ONNX runtime, full mode, no dates) on the 15 outside photos.

usage: python -I outside15_page_check.py FOLDER_FROM_outside15_download. No Django setup, database or upload is used.
"""
import ast, io, json, os, sys
from pathlib import Path
os.environ['SMARTPOULTRY_INFERENCE_RUNTIME'] = 'onnx'
R = Path(__file__).resolve().parents[2]; D = Path(sys.argv[1]); sys.path.insert(0, str(R/'smartpoultry'))
from PIL import Image, ImageFilter, ImageOps, ImageStat, UnidentifiedImageError
from core.chicken_detection import detect_chicken
from core.poultry_vision import analyze_poultry
from core.detection_refinement import refine_chicken, refine_anatomy
from core.estimator_subject import verify_subject, has_local_spur_evidence
from core.age_inference import predict_rooster_age
try: from core.detection_refinement import constrain_legs_to_body
except ImportError: from core.poultry_vision import constrain_legs_to_body
tree = ast.parse((R/'smartpoultry/core/views.py').read_text(encoding='utf8')); fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'analyze_rooster_photo')
ns = dict(Image=Image, ImageFilter=ImageFilter, ImageOps=ImageOps, ImageStat=ImageStat, UnidentifiedImageError=UnidentifiedImageError); exec(compile(ast.Module([fn], []), 'views', 'exec'), ns)
out = {}
for d in sorted(D.glob('Q*')):
    data = next(d.glob('photo.*')).read_bytes(); ph = io.BytesIO(data); q = ns['analyze_rooster_photo'](ph)
    det = refine_chicken(ph, detect_chicken(ph), detect_chicken); an = constrain_legs_to_body(det, analyze_poultry(ph, None))
    an = constrain_legs_to_body(det, refine_anatomy(ph, det, an, analyze_poultry, None, detection_only=False))
    sub = verify_subject(det, an); spur = has_local_spur_evidence(an); shown = bool(sub['accepted'] and spur and q['quality'] in {'good', 'limited'} and not q.get('retake_required'))
    ph.seek(0); age = predict_rooster_age(ph, model_variant='finetuned')['age_months'] if shown else None
    out[d.name] = {'age_shown': shown, 'months': age, 'quality': q['quality'], 'retake': bool(q.get('retake_required')), 'body': det.get('status'), 'top_spur_score': max([b['score'] for b in an.get('spurs', [])], default=None), 'legs': len(an.get('legs', []))}
    print(d.name, out[d.name], flush=True)
(Path(__file__).resolve().parent/'outside15_page_check.json').write_text(json.dumps(out, indent=1)); print('age shown for', sum(v['age_shown'] for v in out.values()), 'of 15')
