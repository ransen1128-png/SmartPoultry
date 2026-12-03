"""Forecasting browser test CASE-136."""

import sys

if __name__ == "__main__":
    from run_automation import main

    raise SystemExit(main(["136", *sys.argv[1:]]))

from tools.automation_browser import expect


from core.branch_forecasting import add_months
from tools.forecasting_browser import ForecastingBrowserCase
from tools.selenium_audit import emulate_viewport


class ForecastingCase136(ForecastingBrowserCase):
    def test_case_136_fewer_than_four_months_disables_forecasts(self):
        for offset in (-3, -2, -1):
            self.record_month(add_months(self.today.replace(day=1), offset))
        self.open_forecasting()
        self.assert_readiness(3)
        for name in ('Revenue Forecast', 'Expected Profit', 'Production Forecast'):
            expect(self.metric(name).locator('strong')).to_have_text('\u2014')

    def test_forecast_chart_text_is_rendered_at_the_display_size(self):
        self.open_forecasting()
        for width, height in ((1440, 900), (390, 844)):
            with self.subTest(width=width):
                emulate_viewport(self.page, width, height, mobile=width < 500)
                self.page.wait_for_function('''() => {
                    const canvases = [...document.querySelectorAll('.forecast-chart canvas')];
                    return canvases.length === 4 && canvases.every(canvas => {
                        const chart = window.Chart?.getChart(canvas);
                        const rect = canvas.getBoundingClientRect();
                        return chart && chart.height >= 250 &&
                            Math.abs(chart.width - rect.width) < 2 &&
                            Math.abs(chart.height - rect.height) < 2;
                    });
                }''')
                self.assertEqual(self.page.evaluate('''() =>
                    [...document.querySelectorAll('.forecast-chart canvas')].map(canvas => {
                        const chart = Chart.getChart(canvas);
                        return [chart.options.plugins.legend.labels.font.size,
                                chart.options.scales.x.ticks.font.size,
                                chart.options.scales.y.ticks.font.size];
                    })'''), [[14, 13, 13]] * 4)
