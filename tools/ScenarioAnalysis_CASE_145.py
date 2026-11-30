"""Scenario Analysis browser test CASE-145."""

import sys

if __name__ == "__main__":
    from run_automation import main

    raise SystemExit(main(["145", *sys.argv[1:]]))

from datetime import date

from expenses.models import Expense
from tools.automation_browser import expect

from tools.scenario_analysis_browser import ScenarioAnalysisBrowserCase


class ScenarioAnalysisCase145(ScenarioAnalysisBrowserCase):
    def test_case_145_scenario_analysis(self):
        for month, amount in ((8, 1000), (9, 1500), (10, 2000)):
            Expense.objects.create(user=self.user, branch=self.branch, expense_type='feed',
                                   description='Completed-month feed', date=date(2026, month, 1), amount=amount)
        self.page.reload()
        expect(self.page.get_by_text('Aug 2026, Sep 2026, Oct 2026')).to_be_visible()
        for label, loss in (('Nov 2026 (month to date)', '5026.00'), ('Predicted December 2026', '1500.00')):
            row = self.page.get_by_role('row').filter(has=self.page.get_by_role('cell', name=label, exact=True))
            cell = row.get_by_role('cell').nth(3)
            expect(cell).to_be_visible()
            self.assertEqual(cell.inner_text().replace(',', ''), f'\u20b1-{loss}')
