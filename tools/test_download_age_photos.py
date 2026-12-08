import csv
import hashlib
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

from audit_spur_dataset import inspect
from download_age_photos import (COMMONS_API, Screen, age_text_found, commons_title, license_ok,
                                 month_for_days, month_matches, run)

FIELDS = ['photo_id', 'month_of_age', 'age_days', 'stated_age_text', 'sex', 'breed', 'image_url',
          'source_page_url', 'author', 'license', 'license_url', 'capture_date', 'notes']
COMMONS_PAGE = 'https://commons.wikimedia.org/wiki/File:Rooster_(5_months).jpg'
COMMONS_UPLOAD = 'https://upload.wikimedia.org/wikipedia/commons/a/ab/Rooster_(5_months).jpg'


def photo(seed, size=(400, 300)):
    pixels = np.random.default_rng(seed).integers(0, 255, (size[1], size[0], 3), dtype=np.uint8)
    buffer = io.BytesIO()
    Image.fromarray(pixels).save(buffer, 'JPEG')
    return buffer.getvalue()


def commons_info(data, license_name='CC BY-SA 4.0'):
    return {'url': COMMONS_UPLOAD, 'descriptionurl': COMMONS_PAGE, 'sha1': hashlib.sha1(data).hexdigest(),
            'extmetadata': {'LicenseShortName': {'value': license_name},
                            'LicenseUrl': {'value': 'https://creativecommons.org/licenses/by-sa/4.0'},
                            'Artist': {'value': '<a href="https://example.org/u">Jane Doe</a>'},
                            'ImageDescription': {'value': 'Rooster, five months old'},
                            'DateTimeOriginal': {'value': '2016-05-01'}}}


class FakeResponse:
    def __init__(self, status=200, body=b'', data=None, headers=None):
        self.status_code, self.body, self.data, self.headers = status, body, data, headers or {}

    def json(self):
        return self.data

    def iter_content(self, size):
        for start in range(0, len(self.body), size):
            yield self.body[start:start + size]

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class FakeSession:
    def __init__(self, files, commons, fail_after=None):
        self.files, self.commons, self.calls, self.fail_after = files, commons, [], fail_after
        self.busy = {}  # url -> number of 429 answers to give before succeeding

    def get(self, url, params=None, timeout=None, stream=False):
        if self.fail_after is not None and len(self.calls) >= self.fail_after:
            raise KeyboardInterrupt
        self.calls.append(params['titles'] if params else url)
        if url == COMMONS_API:
            title = params['titles'].replace('_', ' ')
            info = self.commons.get(title)
            page = {'title': title, 'imageinfo': [info]} if info else {'title': title, 'missing': True}
            return FakeResponse(data={'query': {'pages': [page]}})
        if self.busy.get(url):
            self.busy[url] -= 1
            return FakeResponse(429, headers={'Retry-After': '7'})
        if url not in self.files:
            return FakeResponse(404)
        return FakeResponse(body=self.files[url])


class ParsingTests(unittest.TestCase):
    def test_commons_titles(self):
        self.assertEqual(commons_title(COMMONS_PAGE), 'File:Rooster_(5_months).jpg')
        self.assertEqual(commons_title(COMMONS_UPLOAD), 'File:Rooster_(5_months).jpg')
        self.assertEqual(commons_title('https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/'
                                       'Hen%20at%201%20year.jpg/800px-Hen%20at%201%20year.jpg'),
                         'File:Hen at 1 year.jpg')
        self.assertEqual(commons_title('https://commons.wikimedia.org/wiki/Special:FilePath/Chick.jpg'),
                         'File:Chick.jpg')
        self.assertIsNone(commons_title('https://commons.wikimedia.org/wiki/Category:Chickens'))
        self.assertIsNone(commons_title('https://www.inaturalist.org/photos/123'))

    def test_licenses(self):
        for name in ('CC BY-SA 4.0', 'CC-BY-2.0', 'CC0', 'Public domain'):
            self.assertTrue(license_ok(name), name)
        for name in ('CC BY-NC 2.0', 'CC BY-NC-SA 4.0', 'CC BY-ND 3.0', 'All rights reserved', 'GFDL', ''):
            self.assertFalse(license_ok(name), name)

    def test_stated_age_matching(self):
        self.assertTrue(age_text_found('8 weeks old', 'File:Buff_Orpington_rooster_at_8_weeks_old.JPG'))
        self.assertTrue(age_text_found('5-month-old rooster', 'Icelandic rooster five months old'))
        self.assertFalse(age_text_found('9 months', 'Rooster, 6 months old'))
        self.assertFalse(age_text_found('8 weeks', 'Pullet at 18 weeks'))

    def test_month_boundaries_match_the_prompts(self):
        for days, month in ((1, 1), (30, 1), (31, 2), (60, 2), (61, 3), (700, 23), (701, 24), (730, 24)):
            self.assertEqual(month_for_days(days), month, days)

    def test_stated_whole_months_match_their_month(self):
        for month, days in ((6, 183), (6, 180), (9, 274), (12, 365), (18, 548), (24, 730), (2, 56)):
            self.assertTrue(month_matches(month, days), (month, days))
        for month, days in ((13, 400), (5, 183), (1, 40)):
            self.assertFalse(month_matches(month, days), (month, days))


class DownloadTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / 'photos'
        self.rooster = photo(1)
        corpus_file = self.root / 'corpus.jpg'
        corpus_file.write_bytes(photo(2))
        self.corpus_image = inspect(corpus_file)
        self.files = {COMMONS_UPLOAD: self.rooster,
                      'https://example.org/page.jpg': b'<html>not an image</html>',
                      'https://example.org/copy.jpg': self.rooster,
                      'https://example.org/corpus.jpg': photo(2),
                      'https://example.org/hen.jpg': photo(3)}
        self.commons = {'File:Rooster (5 months).jpg': commons_info(self.rooster)}

    def write_csv(self, rows):
        path = self.root / 'chicken_age_photos.csv'
        with path.open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            writer.writeheader()
            for row in rows:
                writer.writerow({field: row.get(field, '') for field in FIELDS})
        return path

    def row(self, photo_id, url, license_name='CC BY 2.0', days=152, month=5, stated='5 months old'):
        return {'photo_id': photo_id, 'month_of_age': month, 'age_days': days, 'stated_age_text': stated,
                'image_url': url, 'source_page_url': url, 'author': 'Someone', 'license': license_name}

    def run_quietly(self, path, session, dry_run=False):
        screen = Screen([{**self.corpus_image, 'origin': 'the audited training corpus'}])
        with redirect_stdout(io.StringIO()):
            return {row['photo_id']: row for row in run(path, self.out, session, screen, dry_run)}

    def test_each_photo_is_downloaded_or_skipped_with_a_reason(self):
        path = self.write_csv([
            self.row('p1', COMMONS_PAGE, license_name='CC BY-NC 4.0', stated='5-month-old rooster'),
            self.row('p2', 'https://commons.wikimedia.org/wiki/File:Invented.jpg'),
            self.row('p3', 'https://example.org/page.jpg'),
            self.row('p4', 'https://example.org/nc.jpg', license_name='CC BY-NC-SA 2.0'),
            self.row('p5', 'https://example.org/copy.jpg'),
            self.row('p6', 'https://example.org/corpus.jpg'),
            self.row('p7', 'https://example.org/hen.jpg', days=400, month=13, stated='13 months'),
        ])
        session = FakeSession(self.files, self.commons)
        rows = self.run_quietly(path, session)

        self.assertEqual(rows['p1']['status'], 'downloaded')
        self.assertEqual(rows['p1']['local_file'], 'm05_152d_p1.jpg')
        self.assertEqual((self.out / 'm05_152d_p1.jpg').read_bytes(), self.rooster)
        self.assertEqual(rows['p1']['verified_license'], 'CC BY-SA 4.0')
        self.assertEqual(rows['p1']['verified_author'], 'Jane Doe')
        self.assertIn('Commons says "CC BY-SA 4.0"', rows['p1']['review_flags'])
        self.assertNotIn('Stated age not found', rows['p1']['review_flags'])
        self.assertIn('has no file named', rows['p2']['reason'])
        self.assertIn('Not a readable image', rows['p3']['reason'])
        self.assertIn('is not public domain', rows['p4']['reason'])
        self.assertNotIn('https://example.org/nc.jpg', session.calls)
        self.assertIn('this collection (photo_id p1)', rows['p5']['reason'])
        self.assertIn('the audited training corpus', rows['p6']['reason'])
        self.assertEqual(rows['p7']['status'], 'downloaded')
        self.assertIn('expected month 14', rows['p7']['review_flags'])
        self.assertIn('confirm the author, license', rows['p7']['review_flags'])
        self.assertEqual(sorted(p.name for p in self.out.iterdir()),
                         ['ATTRIBUTION.md', 'm05_152d_p1.jpg', 'm13_400d_p7.jpg', 'manifest.csv'])

        attribution = (self.out / 'ATTRIBUTION.md').read_text(encoding='utf-8')
        self.assertIn('[original file and attribution](https://commons.wikimedia.org/wiki/'
                      'File:Rooster_%285_months%29.jpg)', attribution)
        self.assertIn('[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0)', attribution)
        self.assertIn('Capture date: 2016-05-01.', attribution)
        self.assertIn('- p4: skipped.', attribution)
        with (self.out / 'manifest.csv').open(encoding='utf-8-sig', newline='') as stream:
            manifest = list(csv.DictReader(stream))
        self.assertEqual([row['status'] for row in manifest],
                         ['downloaded', 'skipped', 'skipped', 'skipped', 'skipped', 'skipped', 'downloaded'])

    def test_rerun_reuses_downloaded_files(self):
        path = self.write_csv([self.row('p1', COMMONS_UPLOAD, license_name='CC BY-SA 4.0'),
                               self.row('p7', 'https://example.org/hen.jpg', days=400, month=14)])
        self.run_quietly(path, FakeSession(self.files, self.commons))
        session = FakeSession(self.files, self.commons)
        rows = self.run_quietly(path, session)
        self.assertEqual([row['status'] for row in rows.values()], ['downloaded', 'downloaded'])
        self.assertEqual(session.calls, ['File:Rooster_(5_months).jpg'])
        self.assertEqual(rows['p1']['review_flags'], '')

    def test_commons_checksum_mismatch_leaves_no_file(self):
        self.commons['File:Rooster (5 months).jpg']['sha1'] = '0' * 40
        rows = self.run_quietly(self.write_csv([self.row('p1', COMMONS_PAGE)]),
                                FakeSession(self.files, self.commons))
        self.assertIn('checksum', rows['p1']['reason'])
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ['ATTRIBUTION.md', 'manifest.csv'])

    def test_rate_limited_download_waits_and_retries(self):
        session = FakeSession(self.files, self.commons)
        session.busy['https://example.org/hen.jpg'] = 2
        with patch('download_age_photos.time.sleep') as sleep:
            rows = self.run_quietly(self.write_csv([self.row('p7', 'https://example.org/hen.jpg',
                                                             days=400, month=14)]), session)
        self.assertEqual(rows['p7']['status'], 'downloaded')
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [7, 7])

    def test_persistent_rate_limit_stops_the_run(self):
        session = FakeSession(self.files, self.commons)
        session.busy['https://example.org/hen.jpg'] = 10
        with patch('download_age_photos.time.sleep') as sleep:
            rows = self.run_quietly(self.write_csv([
                self.row('p7', 'https://example.org/hen.jpg', days=400, month=14),
                self.row('p1', COMMONS_PAGE, license_name='CC BY-SA 4.0')]), session)
        self.assertEqual(sleep.call_count, 3)
        self.assertEqual(rows['p7']['status'], 'failed')
        self.assertIn('HTTP 429 from example.org', rows['p7']['reason'])
        self.assertEqual(rows['p1']['status'], 'not_processed')
        self.assertEqual(session.calls, ['https://example.org/hen.jpg'] * 4)

    def test_interrupted_run_still_writes_the_manifest(self):
        path = self.write_csv([self.row('p7', 'https://example.org/hen.jpg', days=400, month=14),
                               self.row('p8', 'https://example.org/hen.jpg', days=420, month=14)])
        with self.assertRaises(KeyboardInterrupt):
            self.run_quietly(path, FakeSession(self.files, self.commons, fail_after=1))
        with (self.out / 'manifest.csv').open(encoding='utf-8-sig', newline='') as stream:
            self.assertEqual([row['status'] for row in csv.DictReader(stream)], ['downloaded', 'not_processed'])

    def test_dry_run_makes_no_requests_or_files(self):
        session = FakeSession(self.files, self.commons)
        rows = self.run_quietly(self.write_csv([self.row('p1', COMMONS_PAGE),
                                                self.row('p4', 'https://example.org/nc.jpg', 'CC BY-NC 2.0')]),
                                session, dry_run=True)
        self.assertEqual((rows['p1']['status'], rows['p4']['status']), ('ok', 'skipped'))
        self.assertEqual(session.calls, [])
        self.assertFalse(self.out.exists())


if __name__ == '__main__':
    unittest.main()
