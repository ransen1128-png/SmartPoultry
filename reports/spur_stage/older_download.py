"""Collect the accepted rooster photos in older_candidates.csv, plus three young roosters the project already holds.

usage: python -I older_download.py FOLDER      (rerun to fetch only what is still missing)
Every photo goes into its own folder under a shuffled code (R01, R02, ...), so it can be rated without its name or age.
Only openly licensed files are listed. Photos belong to their owners: keep the folder out of the repository.
"""
import csv, hashlib, io, json, random, sys, time
from pathlib import Path
from urllib.parse import urlparse
import requests
from PIL import Image, ImageOps
HERE = Path(__file__).resolve().parent; ROOT = HERE.parents[1]; OUT = Path(sys.argv[1]); MAX = 25 * 1024 * 1024
HELD = ROOT/'reports/unseen_evaluation/rooster_reference_photos'
DECOYS = {'young_bantam': 'bantam_6_months.jpg', 'young_icelandic': 'icelandic_9_months.jpg', 'young_sindhi': 'sindhi_kaura_5_months.jpg'}
rows = [r for r in csv.DictReader(open(HERE/'older_candidates.csv', encoding='utf-8-sig')) if r['decision'] == 'accepted']
assert 0 < len(rows) <= 30, 'the approval covers at most 30 downloads'
items = [dict(r, kind='older') for r in rows] + [{'id': k, 'kind': 'young', 'file': v} for k, v in DECOYS.items()]
random.Random(20261217).shuffle(items)
OUT.mkdir(parents=True, exist_ok=True); kf = OUT/'key.json'; key = json.loads(kf.read_text(encoding='utf8')) if kf.exists() else {}
s = requests.Session(); s.headers['User-Agent'] = 'photo-check/1.0 (python-requests)'

def get(url, **kw):
    """One polite request: waits as long as the server asks, and gives up after four tries."""
    assert urlparse(url).scheme == 'https'
    for attempt in range(4):
        with s.get(url, timeout=60, stream=True, **kw) as resp:
            if resp.status_code in (429, 503) and attempt < 3:
                asked = resp.headers.get('Retry-After', ''); wait = min(max(int(asked) if asked.isdigit() else 0, 20 * (attempt + 1)), 180) + 5
            else:
                resp.raise_for_status(); data = b''
                for chunk in resp.iter_content(65536):
                    data += chunk
                    if len(data) > MAX: raise ValueError('larger than 25 MB')
                return data, resp
        time.sleep(wait)

def commons(title, info):
    """Wikimedia asks for its listed thumbnail sizes instead of originals; its API supplies the address."""
    for width in (1920, 1280, 960, 500):
        data, _ = get('https://commons.wikimedia.org/w/api.php', params={'action': 'query', 'titles': title, 'prop': 'imageinfo',
                      'iiprop': 'url|size', 'iiurlwidth': width, 'format': 'json', 'maxlag': 5})
        i = next(iter(json.loads(data)['query']['pages'].values()))['imageinfo'][0]; time.sleep(2)
        info['original_size'] = [i['width'], i['height']]
        if i['width'] > width:
            data, resp = get(i['thumburl']); info.update(final_host=urlparse(resp.url).netloc, thumbnail_width=width); return data
    raise ValueError('no listed thumbnail size fits')

for n, r in enumerate(items, 1):
    code = f'R{n:02d}'; d = OUT/code; d.mkdir(exist_ok=True)
    if key.get(code, {}).get('ok'): continue
    info = {'id': r['id'], 'kind': r['kind']}
    try:
        if r['kind'] == 'young': data = (HELD/r['file']).read_bytes(); info['source'] = 'already in the project'
        elif r['title'].startswith('File:'): data = commons(r['title'], info); info['source'] = 'downloaded thumbnail'
        else: data, resp = get(r['photo_url']); info.update(source='downloaded', final_host=urlparse(resp.url).netloc)
        with Image.open(io.BytesIO(data)) as im: im.verify()
        with Image.open(io.BytesIO(data)) as im: info['format'] = im.format; info['size'] = ImageOps.exif_transpose(im).size
        (d/('photo.' + {'JPEG': 'jpg', 'PNG': 'png', 'WEBP': 'webp'}[info['format']])).write_bytes(data)
        info['sha256'] = hashlib.sha256(data).hexdigest(); info['ok'] = True
    except Exception as e:
        info['ok'] = False; info['error'] = f'{type(e).__name__}: {str(e)[:160]}'
    key[code] = info; kf.write_text(json.dumps(key, indent=2), encoding='utf8')
    if r['kind'] == 'older': time.sleep(3)
# Prints no names or ages, so the rater stays as blind as possible.
print('have', sum(k['ok'] for k in key.values()), 'of', len(items))
for c in sorted(key): print(c, 'ok' if key[c]['ok'] else 'FAILED ' + key[c].get('error', ''), key[c].get('size'))
