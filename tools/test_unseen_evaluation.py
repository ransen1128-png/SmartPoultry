"""Verify that evaluation gates reject leakage and unsupported provenance."""
import tempfile
import unittest
from pathlib import Path
from PIL import Image
from evaluate_unseen_chickens import screen_folder, validate
from audit_spur_dataset import inspect
from age_evaluation_metrics import metrics


class UnseenEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.path = self.base/'fixture.png'
        Image.new('RGB', (20, 20), 'red').save(self.path)
        self.row = dict(image=str(self.path), age_months='3', chicken_id='verified-fixture',
                        age_verified='yes', identity_verified='yes', not_in_training_verified='yes',
                        record_reference='Test fixture record; never used for training')

    def test_panel_tolerance_counts_the_exact_one_month_boundary(self):
        rows = [
            {'age_months': 1.2, 'prediction_months': 2.2},
            {'age_months': 2.2, 'prediction_months': 1.2},
            {'age_months': 1.2, 'prediction_months': 2.200001},
        ]
        self.assertEqual(metrics(rows)['within_1_month_fraction'], 2 / 3)

    def test_identical_photo_is_rejected_even_with_another_identity(self):
        _, issues = validate([self.row], [inspect(self.path)], self.base)
        self.assertTrue(any('Identical training-corpus' in reason for issue in issues for reason in issue['reasons']))

    def test_missing_provenance_and_nonfinite_age_are_rejected(self):
        _, issues = validate([{**self.row, 'record_reference':'', 'age_months':'nan'}], [], self.base)
        self.assertEqual(len(issues[0]['reasons']), 2)

    def test_folder_screen_counts_known_files_and_unreviewed_candidates(self):
        Image.new('RGB', (20, 20), 'blue').save(self.base / 'other.jpg')
        (self.base / 'register.csv').write_text('bird,age')
        summary = screen_folder(self.base, [inspect(self.path)])
        self.assertEqual(summary['image_files'], 2)
        self.assertEqual(summary['exact_known_corpus_matches'], 1)
        self.assertEqual(summary['images_requiring_provenance_review'], 1)

    def test_duplicate_evaluation_frames_do_not_count_twice(self):
        _, issues = validate([self.row, {**self.row,'chicken_id':'another-fixture'}], [], self.base)
        self.assertTrue(any('Duplicate within' in reason for issue in issues for reason in issue['reasons']))


if __name__ == '__main__': unittest.main()
