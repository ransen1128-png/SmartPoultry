"""Collect the 15 scored outside photos listed in external_candidate_predictions.csv.

usage: python -I outside15_download.py FOLDER      (rerun to fetch only what is still missing)
Every photo goes into its own folder under a shuffled code (Q01-Q15), so it can be rated without its name or age.
Copies the project already holds are reused. When a server says to slow down, its Retry-After time is respected and
the photo is skipped after three tries. Photos belong to their owners: keep the folder out of the repository.
"""
import csv, hashlib, io, json, random, sys, time
from pathlib import Path
from urllib.parse import urlparse
import requests
from PIL import Image, ImageOps
ROOT = Path(__file__).resolve().parents[2]; OUT = Path(sys.argv[1]); MAX = 25 * 1024 * 1024
HELD = ROOT/'reports/unseen_evaluation/rooster_reference_photos'
LOCAL = {'Tricolor Icelandic': HELD/'icelandic_5_months.jpg', 'Buff Orpington': HELD/'buff_orpington_8_weeks.jpg'}  # unchanged Commons originals
rows = [r for r in csv.DictReader(open(ROOT/'reports/unseen_evaluation/external_candidate_predictions.csv', encoding='utf-8-sig')) if r['status'] == 'Scored']
assert len(rows) == 15
random.Random(20261216).shuffle(rows)
OUT.mkdir(parents=True, exist_ok=True); kf = OUT/'key.json'; key = json.loads(kf.read_text(encoding='utf8')) if kf.exists() else {}
s = requests.Session(); s.headers['User-Agent'] = 'photo-check/1.0 (python-requests)'

def fetch(url, info):
    assert urlparse(url).scheme == 'https'
    for attempt in range(3):
        with s.get(url, timeout=40, stream=True) as resp:
            info['http'] = resp.status_code; info['final_host'] = urlparse(resp.url).netloc
            if resp.status_code in (429, 503) and attempt < 2:
                asked = resp.headers.get('Retry-After', ''); wait = max(int(asked) if asked.isdigit() else 0, 20 * (attempt + 1)) + 5
                if wait > 180: resp.raise_for_status()
            else:
                resp.raise_for_status(); data = b''
                for chunk in resp.iter_content(65536):
                    data += chunk
                    if len(data) > MAX: raise ValueError('larger than 25 MB')
                return data
        time.sleep(wait)

def commons_thumb(url, info):
    """Wikimedia's refusal asks for its listed thumbnail sizes instead of originals; its API supplies the address."""
    title = 'File:' + urlparse(url).path.rsplit('/', 1)[1]
    for width in (960, 500):
        q = s.get('https://commons.wikimedia.org/w/api.php', timeout=40, params={'action': 'query', 'titles': title, 'prop': 'imageinfo',
                  'iiprop': 'url|size', 'iiurlwidth': width, 'format': 'json', 'maxlag': 5})
        q.raise_for_status(); i = next(iter(q.json()['query']['pages'].values()))['imageinfo'][0]; time.sleep(5)
        if i['width'] > width:
            resp = s.get(i['thumburl'], timeout=40); info['http'] = resp.status_code; info['final_host'] = urlparse(resp.url).netloc
            resp.raise_for_status(); info['thumbnail_width'] = width; return resp.content
    raise ValueError('no listed thumbnail size fits')

for n, r in enumerate(rows, 1):
    code = f'Q{n:02d}'; d = OUT/code; d.mkdir(exist_ok=True)
    if key.get(code, {}).get('ok'): continue
    info = {'chicken_id': r['chicken_id'], 'url': r['photo_url'], 'recorded_sha256': r['sha256'], 'recorded_input': r['image_input']}
    try:
        local = LOCAL.get(r['chicken_id'])
        if local and local.exists(): data = local.read_bytes(); info['source'] = 'copy already in the project'
        elif urlparse(r['photo_url']).netloc == 'upload.wikimedia.org': data = commons_thumb(r['photo_url'], info); info['source'] = 'downloaded thumbnail'
        else: data = fetch(r['photo_url'], info); info['source'] = 'downloaded'
        with Image.open(io.BytesIO(data)) as im: im.verify()
        with Image.open(io.BytesIO(data)) as im: info['format'] = im.format; info['size'] = ImageOps.exif_transpose(im).size
        (d/('photo.' + {'JPEG': 'jpg', 'PNG': 'png', 'WEBP': 'webp'}[info['format']])).write_bytes(data)
        info['sha256'] = hashlib.sha256(data).hexdigest(); info['same_file_as_recorded'] = info['sha256'] == r['sha256']; info['ok'] = True
    except Exception as e:
        info['ok'] = False; info['error'] = f'{type(e).__name__}: {str(e)[:160]}'
    key[code] = info; kf.write_text(json.dumps(key, indent=2), encoding='utf8')
    if info.get('source') != 'copy already in the project': time.sleep(12)
print('have', sum(k['ok'] for k in key.values()), 'of', len(key), '| same file as recorded:', sum(bool(k.get('same_file_as_recorded')) for k in key.values()))
for c in sorted(key):
    k = key[c]; print(c, 'ok' if k['ok'] else 'FAILED', k.get('http', ''), k.get('size'), k.get('source', 'downloaded'), 'match' if k.get('same_file_as_recorded') else f"differs (recorded input: {k['recorded_input']})", k.get('error', ''))
