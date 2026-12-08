"""Download the open-licensed chicken photos listed in chicken_age_photos.csv.

The CSV comes from the photo-search prompt sent to ChatGPT or Claude. Each
listed photo is downloaded unchanged, checked, and documented in manifest.csv
and ATTRIBUTION.md in the output folder.

Wikimedia Commons photos are looked up through the Commons API, so the file,
author and license come from Commons rather than from the CSV, and the stated
age is checked against the file's title and description. Photos from other
sites keep the CSV's author and license and are flagged for checking by hand.

Ages are as stated by the photographers. They are not verified hatch records.
This script never adds photos to training, evaluation or the verified-age
reference library.

    .venv\\Scripts\\python.exe tools/download_age_photos.py path\\to\\chicken_age_photos.csv
"""
import argparse
import csv
import hashlib
import html
import math
import re
import sys
import time
from collections import Counter
from pathlib import Path
from urllib.parse import unquote, urlparse

import requests

from audit_spur_dataset import EXTENSIONS, inspect

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / 'reports' / 'age_photo_collection'
DEFAULT_INVENTORY = ROOT / 'reports' / 'dataset_audit' / 'image_inventory.csv'
DEFAULT_KNOWN = ROOT / 'reports' / 'unseen_evaluation' / 'rooster_reference_photos'
COMMONS_API = 'https://commons.wikimedia.org/w/api.php'
USER_AGENT = 'chicken-age-photo-downloader/1.0 (python-requests)'
REQUIRED = ('photo_id', 'month_of_age', 'age_days', 'stated_age_text', 'image_url',
            'source_page_url', 'author', 'license')
ADDED = ('status', 'reason', 'review_flags', 'local_file', 'download_url', 'commons_title',
         'verified_source_page', 'verified_author', 'verified_license', 'verified_license_url',
         'verified_capture_date', 'sha256', 'pixel_sha256', 'dhash', 'width', 'height', 'format',
         'nearest_known_dhash_bits')
FORMATS = {'JPEG': '.jpg', 'PNG': '.png', 'WEBP': '.webp'}
DAYS_PER_MONTH = 30.44
MAX_BYTES = 25 * 1024 * 1024
MIN_SIDE = 256
MONTH_SLACK_DAYS = 3  # a bird stated as exactly 6 months old is day 183, the edge of month 7
NEAR_COPY_BITS = 6  # the same limit evaluate_unseen_chickens.py uses
NUMBER_WORDS = {word: str(number) for number, word in enumerate(
    'zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen '
    'fifteen sixteen seventeen eighteen nineteen twenty'.split())}
AGE_PATTERN = re.compile(r'(\d+(?:\.\d+)?) (day|week|month|year)s?\b')


class Problem(Exception):
    """A photo that cannot be used. The message is recorded as the reason."""


class RateLimited(requests.HTTPError):
    """The server kept refusing after we waited. Stop and try again later."""


def month_for_days(days):
    """Month of age as the prompts define it: month 1 = days 1-30, month 24 = days 701-730."""
    return max(1, math.ceil(days / DAYS_PER_MONTH))


def month_matches(month, days):
    """True when age_days falls in month_of_age, give or take MONTH_SLACK_DAYS at its edges."""
    start = math.floor(DAYS_PER_MONTH * (month - 1)) + 1
    end = math.floor(DAYS_PER_MONTH * month)
    return start - MONTH_SLACK_DAYS <= days <= end + MONTH_SLACK_DAYS


def plain_text(value):
    text = html.unescape(re.sub(r'<[^>]+>', ' ', value or ''))
    return ' '.join(text.split())


def normalize(text):
    text = plain_text(text).lower().replace('_', ' ').replace('-', ' ')
    words = re.findall(r'[a-z]+|\d+(?:\.\d+)?', text)
    return ' '.join(NUMBER_WORDS.get(word, word) for word in words)


def age_text_found(stated, source_text):
    """True when every age in the stated text (number and unit) appears in the source text."""
    stated, source = normalize(stated), normalize(source_text)
    ages = AGE_PATTERN.findall(stated)
    if not ages:
        return bool(stated) and stated in source
    found = set(AGE_PATTERN.findall(source))
    return all(age in found for age in ages)


def license_ok(name):
    """Public domain, CC0, CC BY and CC BY-SA are allowed; NC, ND and anything else are not."""
    text = (name or '').lower()
    if re.search(r'\b(nc|nd)\b|non.?commercial|no.?deriv|all rights reserved|fair use', text):
        return False
    return bool(re.search(r'\bcc0\b|public domain|\bpd\b|cc.?by\b|copyrighted free use', text))


def commons_title(url):
    """The Commons file title for a Commons page or upload link, otherwise None."""
    parsed = urlparse(url or '')
    host, path = parsed.netloc.lower(), unquote(parsed.path)
    if host == 'upload.wikimedia.org' and path.startswith('/wikipedia/commons/'):
        parts = path.split('/')
        if 'thumb' in parts:
            index = parts.index('thumb') + 3
            return 'File:' + parts[index] if index < len(parts) else None
        return 'File:' + parts[-1]
    if host in ('commons.wikimedia.org', 'commons.m.wikimedia.org') and path.startswith('/wiki/'):
        page = path[len('/wiki/'):]
        if page.startswith('Special:FilePath/'):
            return 'File:' + page.split('/', 1)[1]
        prefix, _, name = page.partition(':')
        if prefix.lower() in ('file', 'image') and name:
            return 'File:' + name
    return None


def slug(text):
    return re.sub(r'[^A-Za-z0-9]+', '-', text).strip('-').lower()[:40] or 'photo'


class Throttled:
    """Wraps a requests session so consecutive requests are at least `delay` seconds apart."""

    def __init__(self, session, delay):
        self.session, self.delay, self.last = session, delay, None

    def get(self, *args, **kwargs):
        if self.last is not None:
            wait = self.last + self.delay - time.monotonic()
            if wait > 0:
                time.sleep(wait)
        try:
            return self.session.get(*args, **kwargs)
        finally:
            self.last = time.monotonic()


def request(session, url, **kwargs):
    """GET, waiting and retrying up to three times when the server asks us to slow down."""
    for attempt in range(4):
        response = session.get(url, timeout=60, **kwargs)
        if response.status_code in (429, 503) and attempt < 3:
            wait = response.headers.get('Retry-After', '')
            response.close()
            time.sleep(min(int(wait) if wait.isdigit() else 10 * 2 ** attempt, 60))
            continue
        if response.status_code != 200:
            response.close()
            error = RateLimited if response.status_code in (429, 503) else requests.HTTPError
            raise error(f'HTTP {response.status_code} from {urlparse(url).netloc}')
        return response


def commons_file(session, title):
    params = {'action': 'query', 'format': 'json', 'formatversion': '2', 'redirects': '1',
              'titles': title, 'prop': 'imageinfo', 'iiprop': 'url|sha1|mime|size|extmetadata'}
    with request(session, COMMONS_API, params=params) as response:
        pages = response.json().get('query', {}).get('pages', [])
    page = pages[0] if pages else {}
    info = (page.get('imageinfo') or [None])[0]
    if page.get('missing') or page.get('invalid') or not info:
        raise Problem(f'Wikimedia Commons has no file named "{title}"; the link may be invented')
    meta = info.get('extmetadata', {})

    def field(key):
        return plain_text(meta.get(key, {}).get('value', ''))

    return {
        'title': page['title'], 'url': info['url'], 'page_url': info.get('descriptionurl', ''),
        'sha1': info.get('sha1', ''), 'license': field('LicenseShortName'),
        'license_url': field('LicenseUrl'), 'author': field('Artist') or field('Credit'),
        'capture_date': field('DateTimeOriginal'),
        'text': ' '.join([page['title'], field('ObjectName'), field('ImageDescription')]),
    }


def download(session, url):
    with request(session, url, stream=True) as response:
        data = bytearray()
        for chunk in response.iter_content(1 << 16):
            data += chunk
            if len(data) > MAX_BYTES:
                raise Problem('File is larger than 25 MB')
    return bytes(data)


class Screen:
    """Rejects copies of photos we already have and measures how close new photos are to them."""

    def __init__(self, rows):
        self.exact, self.dhashes = {}, []
        for row in rows:
            self.add(row, row['origin'])

    def add(self, image, origin):
        for key in ('sha256', 'pixel_sha256'):
            if image.get(key):
                self.exact.setdefault(image[key], origin)
        if image.get('dhash'):
            self.dhashes.append(int(image['dhash'], 16))

    def nearest(self, image):
        origin = self.exact.get(image['sha256']) or self.exact.get(image['pixel_sha256'])
        if origin:
            raise Problem(f'Same photo is already in {origin}')
        if not self.dhashes or not image['dhash']:
            return None
        value = int(image['dhash'], 16)
        return min((value ^ other).bit_count() for other in self.dhashes)


def load_known(inventory, known_folder):
    """Hashes of the audited training corpus and of reference photos already collected."""
    known = []
    if inventory and Path(inventory).is_file():
        with open(inventory, encoding='utf-8', newline='') as stream:
            known += [{**row, 'origin': 'the audited training corpus'}
                      for row in csv.DictReader(stream) if not row.get('error')]
    if known_folder and Path(known_folder).is_dir():
        for path in sorted(Path(known_folder).iterdir()):
            if path.suffix.lower() in EXTENSIONS:
                image = inspect(path)
                if not image['error']:
                    known.append({**image, 'origin': f'{Path(known_folder).name}/{path.name}'})
    return known


def check_row(row):
    """Checks that need no network. Returns (days, month, flags, Commons title or None)."""
    missing = [field for field in REQUIRED if not row.get(field)]
    if missing:
        raise Problem('Missing ' + ', '.join(missing))
    try:
        days, month = round(float(row['age_days'])), int(float(row['month_of_age']))
    except ValueError:
        raise Problem('age_days and month_of_age must be numbers') from None
    if not 1 <= days <= 730:
        raise Problem(f'age_days {days} is outside day 1-730')
    flags = []
    if not month_matches(month, days):
        flags.append(f'month_of_age {month} does not match age_days {days} '
                     f'(expected month {month_for_days(days)})')
    for field in ('image_url', 'source_page_url'):
        if urlparse(row[field]).scheme not in ('http', 'https'):
            raise Problem(f'{field} is not a web link')
    title = commons_title(row['image_url']) or commons_title(row['source_page_url'])
    if not title and not license_ok(row['license']):
        raise Problem(f'License "{row["license"]}" is not public domain, CC0, CC BY or CC BY-SA')
    return days, month, flags, title


def process(row, session, out, screen):
    """Download and check one photo, filling the added columns. Raises Problem to skip it."""
    days, month, flags, title = check_row(row)
    url = row['image_url']
    commons = commons_file(session, title) if title else None
    if commons:
        if not license_ok(commons['license']):
            raise Problem(f'Commons license "{commons["license"]}" is not allowed')
        if normalize(commons['license']) != normalize(row['license']):
            flags.append(f'CSV said license "{row["license"]}"; Commons says "{commons["license"]}"')
        if not age_text_found(row['stated_age_text'], commons['text']):
            flags.append('Stated age not found in the Commons title or description; check it by hand')
        url = commons['url']
        row.update(commons_title=commons['title'], verified_source_page=commons['page_url'],
                   verified_author=commons['author'], verified_license=commons['license'],
                   verified_license_url=commons['license_url'],
                   verified_capture_date=commons['capture_date'])
    else:
        flags.append('Not on Wikimedia Commons: confirm the author, license and stated age '
                     'on the source page')

    stem = f'm{month:02d}_{days:03d}d_{slug(row["photo_id"])}'
    previous = [path for path in out.glob(stem + '.*') if path.suffix in FORMATS.values()]
    path = previous[0] if previous else out / (stem + '.part')
    data = path.read_bytes() if previous else download(session, url)
    if commons and commons['sha1'] and hashlib.sha1(data).hexdigest() != commons['sha1']:
        raise Problem('Downloaded file does not match the Commons checksum')
    if not previous:
        path.write_bytes(data)
    try:
        image = inspect(path)
        if image['error']:
            raise Problem('Not a readable image; the link may point to a web page, not the photo')
        if image['format'] not in FORMATS:
            raise Problem(f'Unsupported image format {image["format"]}')
        if min(image['width'], image['height']) < MIN_SIDE:
            raise Problem(f'Image is smaller than {MIN_SIDE} px on its shortest side')
        nearest = screen.nearest(image)
        if nearest is not None and nearest <= NEAR_COPY_BITS:
            flags.append(f'Looks very similar to a photo we already have (difference hash '
                         f'{nearest} bits apart); check it is not the same picture')
        if not previous:
            final = out / (stem + FORMATS[image['format']])
            path.replace(final)
            path = final
    finally:
        if path.suffix == '.part':
            path.unlink(missing_ok=True)
    screen.add(image, f'this collection (photo_id {row["photo_id"]})')
    row.update(status='downloaded', local_file=path.name, download_url=url,
               review_flags='; '.join(flags), nearest_known_dhash_bits='' if nearest is None else nearest,
               **{key: image[key] for key in ('sha256', 'pixel_sha256', 'dhash', 'width', 'height', 'format')})


def read_rows(path):
    with open(path, encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        fields = [(name or '').strip().lower() for name in reader.fieldnames or []]
        missing = [field for field in REQUIRED if field not in fields]
        if missing:
            raise SystemExit(f'{path} is missing columns: {", ".join(missing)}')
        rows = []
        for raw in reader:
            row = {key.strip().lower(): (value or '').strip() for key, value in raw.items() if key}
            if any(row.values()):
                rows.append(row)
    return rows, fields


def cell(text):
    return ' '.join(str(text).split()).replace('|', '\\|')


def link(url):
    return url.replace(' ', '%20').replace('(', '%28').replace(')', '%29')


def write_manifest(path, rows, fields):
    columns = fields + [field for field in ADDED if field not in fields]
    with open(path, 'w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)


def write_attribution(path, rows):
    done = sorted((row for row in rows if row['status'] == 'downloaded'), key=lambda row: row['local_file'])
    lines = [
        '# Chicken age photos', '',
        'The images are unchanged copies of the originals linked below. Ages are as stated by the '
        'photographers or uploaders. Hatch dates are undocumented, bird identity is unverified, and '
        'the photos have not been reviewed for training, evaluation or the verified-age reference '
        'library.', '',
        '| File | Month | Credit and license | Age evidence |',
        '| --- | ---: | --- | --- |',
    ]
    for row in done:
        license_name = row['verified_license'] or row['license']
        license_url = row['verified_license_url'] or row.get('license_url', '')
        credit = (f'{cell(row["verified_author"] or row["author"])}, [original file and attribution]'
                  f'({link(row["verified_source_page"] or row["source_page_url"])}), ')
        credit += f'[{cell(license_name)}]({link(license_url)})' if license_url else cell(license_name)
        date = row['verified_capture_date'] or row.get('capture_date', '') or 'unknown'
        evidence = f'Source states "{row["stated_age_text"]}" ({row["age_days"]} days). Capture date: {date}.'
        if row['review_flags']:
            evidence += f' Review: {row["review_flags"]}.'
        if row.get('notes'):
            evidence += f' Note: {row["notes"]}'
        lines.append(f'| {row["local_file"]} | {cell(row["month_of_age"])} | {credit} | {cell(evidence)} |')

    counts = Counter(int(float(row['month_of_age'])) for row in done)
    lines += ['', '## Photos per month of age', '', '| Month | Photos |', '| ---: | ---: |']
    lines += [f'| {month} | {counts.get(month, 0)} |' for month in range(1, 25)]
    gaps = [str(month) for month in range(1, 25) if not counts.get(month)]
    if gaps:
        lines += ['', f'No photos yet for months {", ".join(gaps)}.']
    others = [row for row in rows if row['status'] != 'downloaded']
    if others:
        lines += ['', '## Not downloaded', '']
        lines += [f'- {cell(row.get("photo_id") or "(no photo_id)")}: {row["status"]}. {cell(row["reason"])}'
                  for row in others]
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')


def run(csv_path, out, session, screen, dry_run=False):
    rows, fields = read_rows(csv_path)
    if not dry_run:
        out.mkdir(parents=True, exist_ok=True)
    seen = set()
    try:
        for number, row in enumerate(rows, 1):
            row.update({field: '' for field in ADDED})
            photo_id = row.get('photo_id', '')
            try:
                if photo_id and photo_id in seen:
                    raise Problem('photo_id is used by an earlier row')
                seen.add(photo_id)
                if dry_run:
                    _, _, flags, title = check_row(row)
                    row.update(status='ok', review_flags='; '.join(flags),
                               reason='Wikimedia Commons' if title else 'other site; license from CSV')
                else:
                    process(row, session, out, screen)
            except Problem as exc:
                row.update(status='skipped', reason=str(exc))
            except RateLimited as exc:
                row.update(status='failed', reason=f'{exc} (still refusing after waiting)')
                print(f'[{number}/{len(rows)}] {photo_id}: failed. {row["reason"]}')
                print('Stopped: the site is still limiting requests.')
                break
            except (requests.RequestException, OSError, ValueError) as exc:
                row.update(status='failed', reason=f'{type(exc).__name__}: {exc}')
            detail = row['local_file'] or row['reason']
            print(f'[{number}/{len(rows)}] {photo_id or "(no photo_id)"}: {row["status"]}. {detail}')
            if row['review_flags']:
                print(f'    review: {row["review_flags"]}')
    finally:
        for row in rows:
            for field in ADDED:
                row.setdefault(field, '')
            row['status'] = row['status'] or 'not_processed'
        if not dry_run:
            write_manifest(out / 'manifest.csv', rows, fields)
            write_attribution(out / 'ATTRIBUTION.md', rows)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('csv', type=Path, help='chicken_age_photos.csv from the photo-search prompt')
    parser.add_argument('--out', type=Path, default=DEFAULT_OUT,
                        help=f'folder for photos, manifest.csv and ATTRIBUTION.md (default: {DEFAULT_OUT})')
    parser.add_argument('--inventory', type=Path, default=DEFAULT_INVENTORY,
                        help='image_inventory.csv of the audited training corpus, to reject copies')
    parser.add_argument('--known-folder', type=Path, default=DEFAULT_KNOWN,
                        help='folder of reference photos already collected, to reject copies')
    parser.add_argument('--delay', type=float, default=1.0, help='seconds between requests (default 1)')
    parser.add_argument('--user-agent', default=USER_AGENT,
                        help='User-Agent header; add contact details if Wikimedia blocks requests')
    parser.add_argument('--dry-run', action='store_true', help='check the CSV without downloading anything')
    args = parser.parse_args()
    sys.stdout.reconfigure(errors='replace')

    if not args.dry_run and not args.inventory.is_file():
        print(f'{args.inventory} not found; copies of training-corpus images will not be detected.')
    screen = Screen([] if args.dry_run else load_known(args.inventory, args.known_folder))
    session = requests.Session()
    session.headers['User-Agent'] = args.user_agent
    rows = run(args.csv, args.out, Throttled(session, args.delay), screen, args.dry_run)

    counts = Counter(row['status'] for row in rows)
    print(', '.join(f'{count} {status}' for status, count in sorted(counts.items())))
    if not args.dry_run:
        print(f'Photos, manifest.csv and ATTRIBUTION.md are in {args.out}')
    if counts.get('failed') or counts.get('not_processed'):
        print('Wait a while (an hour is safe), then run the same command again to retry the failed '
              'or unprocessed photos. Photos already downloaded are reused, not downloaded again.')


if __name__ == '__main__':
    main()
