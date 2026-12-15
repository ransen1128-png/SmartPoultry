"""Score the 5 outside photos with documented ages already on disk, and draw review sheets for label correction."""
import json
from pathlib import Path
src = (Path(__file__).resolve().parent/'offline_test.py').read_text(encoding='utf8')
exec(compile(src.split("R['A_photo_to_over12']")[0].replace('__file__', repr(str(Path(__file__).resolve()))), 'offline_test_head', 'exec'))
photos = sorted((ROOT/'reports/unseen_evaluation/rooster_reference_photos').glob('*.jpg')); keep = L
L = [{'photo': p.relative_to(ROOT).as_posix()} for p in photos]; Z = embed(); L = keep
res = {p.name: {} for p in photos}
for C in (1e-3, 1e-2, 1e-1):
    m = make_pipeline(StandardScaler(), LogisticRegression(C=C, class_weight='balanced', max_iter=3000)).fit(X, over, logisticregression__sample_weight=W)
    for p, pr in zip(photos, m.predict_proba(Z)[:, list(m.classes_).index('over')]): res[p.name][f'prob_over12_C{C}'] = round(float(pr), 2)
(OUT/'outside_check.json').write_text(json.dumps(res, indent=2), encoding='utf8'); print(json.dumps(res, indent=1))
from PIL import ImageDraw, ImageFont
(OUT/'photo_sheets').mkdir(exist_ok=True); w = 470; font = ImageFont.truetype('arialbd.ttf', 22)
for s in range(0, len(L), 12):
    sh = Image.new('RGB', (w*4, (w+34)*3), 'white'); d = ImageDraw.Draw(sh)
    for k, l in enumerate(L[s:s+12]):
        im = ImageOps.contain(ImageOps.exif_transpose(Image.open(ROOT/l['photo'])).convert('RGB'), (w-6, w-6)); x, y = k%4*w, k//4*(w+34)
        sh.paste(im, (x, y+30)); d.text((x+4, y+2), f"{l['code']}  {l['draft_stage']}  ({l['confidence']})", fill='black', font=font)
    sh.save(OUT/'photo_sheets'/f'sheet_{s//12+1:02d}.jpg', quality=85)
