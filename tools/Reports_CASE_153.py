"""Reports browser test CASE-153."""

import sys

if __name__ == "__main__":
    from run_automation import main

    raise SystemExit(main(["153", *sys.argv[1:]]))


from tools.reports_browser import ReportsBrowserCase


class ReportsCase153(ReportsBrowserCase):
    def test_case_153_reports(self):
        report = self.generate_monthly_report()
        self.dismiss_report_confirmation()
        self.assert_download(report, 'Excel', 'xlsx')
        self.assert_download(report, 'PDF', 'pdf')

    def test_case_153_weekly_pdf_uses_selected_branch_and_dates(self):
        self.fill_expense_filter(self.branch.name, start='2026-11-15', end='2026-11-21')
        self.page.get_by_label('Use these dates for Daily, Weekly, and Annual report downloads').click()
        report = self.generate_report('weekly')
        self.dismiss_report_confirmation()
        self.assertEqual(report.branch_filter, str(self.branch.pk))
        self.assertEqual(str(report.start_date), '2026-11-15')
        self.assertEqual(str(report.end_date), '2026-11-21')
        self.assert_download(report, 'PDF', 'pdf')

    def dismiss_report_confirmation(self):
        self.page.locator('#appDialog[open]').get_by_role(
            'button', name='Close notification', exact=True,
        ).click()

    def assert_download(self, report, format_label, extension):
        with self.page.expect_download() as download:
            self.generated_report_row(report).get_by_role(
                'link', name=f'Download {report.title} as {format_label}', exact=True,
            ).click()
        self.assertEqual(
            download.value.suggested_filename,
            f'{report.report_type}_report_{report.start_date}_to_{report.end_date}.{extension}',
        )
        if extension == 'pdf':
            with download.value.path.open('rb') as document:
                self.assertEqual(document.read(5), b'%PDF-')
