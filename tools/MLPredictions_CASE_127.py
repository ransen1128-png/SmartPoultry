"""ML Predictions browser test CASE-127."""

import sys

if __name__ == "__main__":
    from run_automation import main

    raise SystemExit(main(["127", *sys.argv[1:]]))

from math import isfinite

from tools.ml_predictions_browser import MLPredictionsBrowserCase


class MLPredictionsCase127(MLPredictionsBrowserCase):
    def test_case_127_profit_chart_shows_six_months(self):
        chart = self.plotted_data('profitPredictionChart')
        self.assertEqual(len(chart['labels']), 12)
        self.assertEqual(chart['labels'][6:], self.forecast_months)
        actual = chart['series']['Actual Profit (PHP)']
        predictions = chart['series']['Forecast Profit (PHP)']
        self.assertEqual((actual[6], predictions[6]), (-5026, -5026))
        self.assertTrue(all(isfinite(value) for value in predictions[6:]))
