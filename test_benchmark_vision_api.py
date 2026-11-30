import hashlib
import json
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from tools import benchmark_vision_api as benchmark


class VisionBenchmarkWorkflowTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / 'reports').mkdir()
        self.enterContext(patch.object(benchmark, 'ROOT', self.root))
        self.enterContext(patch('sys.stdout', new_callable=StringIO))
        self.enterContext(patch('sys.argv', ['benchmark_vision_api.py']))

    def test_missing_credentials_write_readiness_report(self):
        with patch.dict('os.environ', {'GEMINI_API_KEY': '', 'GOOGLE_API_KEY': '', 'GEMINI_VISION_MODEL': ''}):
            self.assertEqual(benchmark.main(), 2)
        report = json.loads((self.root / 'reports/vision_api/readiness.json').read_text())
        self.assertEqual(report['status'], 'blocked_missing_credentials')
        self.assertFalse(report['accuracy_comparison_executed'])

    def test_completed_validation_compares_paired_predictions_without_deploying(self):
        photo = self.root / 'fixture.png'
        Image.new('RGB', (60, 40)).save(photo)
        sha256 = hashlib.sha256(photo.read_bytes()).hexdigest()
        manifest = self.root / 'spur_age/experiments/20261109T074813049131Z/split_manifest.csv'
        manifest.parent.mkdir(parents=True)
        manifest.write_text(
            'image,sha256,pixel_sha256,source_family,split,age_verified,age_months\n'
            f'{photo},{sha256},fixture-pixels,fixture-family,validation,yes,10\n',
            encoding='utf-8',
        )
        with patch.dict('os.environ', {'GEMINI_API_KEY': 'fixture', 'GEMINI_VISION_MODEL': 'fixture-model'}):
            with patch('core.age_model_registry.candidate_entry', return_value={'sha256': 'fixture-checkpoint'}):
                with patch('core.rooster_age_classifier.predict_rooster_age', side_effect=[
                    {'age_months': 12}, {'age_months': 10.5},
                ]):
                    with patch.object(benchmark, 'locate_spurs', return_value={
                        'status': 'completed', 'boxes': [[5, 5, 25, 20]],
                    }) as lookup:
                        self.assertEqual(benchmark.main(), 0)
        report = json.loads((self.root / 'reports/vision_api/validation.json').read_text())
        self.assertEqual((report['status'], report['n'], report['crops_used']), ('complete', 1, 1))
        self.assertEqual((report['baseline_mae_months'], report['api_crop_mae_months']), (2, 0.5))
        self.assertFalse(report['deployed'])
        lookup.assert_called_once()


if __name__ == '__main__':
    unittest.main()
