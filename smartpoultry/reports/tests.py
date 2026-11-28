import csv
import io
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from openpyxl import load_workbook
from rest_framework.test import APIClient

from expenses.models import Expense
from .models import Report


class ReportWorkflowTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(username='report-workflow-owner')
        self.other = get_user_model().objects.create_user(username='report-workflow-other')
        self.client = APIClient()
        self.client.force_authenticate(self.owner)
        self.end = date(2026, 11, 22)
        Expense.objects.create(user=self.owner, expense_type='feed', description='Owner feed', amount=625, date=self.end)
        Expense.objects.create(user=self.other, expense_type='feed', description='Private other feed', amount=9999, date=self.end)
        Expense.objects.create(user=self.owner, expense_type='feed', description='Outside range', amount=500, date=date(2025, 12, 1))

    def test_all_generation_periods_download_correct_owner_totals(self):
        starts = {'daily': self.end, 'weekly': self.end - timedelta(days=6),
                  'monthly': self.end.replace(day=1), 'annual': self.end.replace(month=1, day=1)}
        for period, start in starts.items():
            with self.subTest(period=period):
                # UTC is still November 21 when it is November 22 on the farm.
                instant = datetime(2026, 11, 21, 16, 30, tzinfo=timezone.utc)
                with patch('reports.views.timezone.now', return_value=instant):
                    created = self.client.post('/api/reports/generate/', {
                        'report_type': period, 'title': 'Wrong browser date',
                    }, format='json')
                self.assertEqual(created.status_code, 201)
                report = Report.objects.get(pk=created.data['id'])
                self.assertEqual(report.user, self.owner)
                self.assertEqual((report.start_date, report.end_date), (start, self.end))
                self.assertEqual(report.title, f'{period.title()} Report - 11/22/2026')
                downloaded = self.client.get(f'/api/reports/{report.pk}/download/')
                self.assertEqual(downloaded.status_code, 200)
                self.assertIn('attachment;', downloaded['Content-Disposition'])
                workbook = load_workbook(io.BytesIO(downloaded.content))
                text = ' '.join(str(cell.value) for sheet in workbook for row in sheet.iter_rows() for cell in row if cell.value is not None)
                self.assertEqual(workbook['Summary']['B8'].value, 625)  # Total expenses card
                self.assertIn(f'{start:%B %d, %Y}', workbook['Summary']['A2'].value)
                self.assertIn('Owner feed', text)
                self.assertNotIn('Private other feed', text)
                self.assertNotIn('Outside range', text)
                self.client.force_authenticate(self.other)
                self.assertEqual(self.client.get(f'/api/reports/{report.pk}/download/').status_code, 404)
                self.client.force_authenticate(self.owner)

    def test_monthly_generation_and_excel_use_the_explicit_range(self):
        Expense.objects.create(user=self.owner, expense_type='feed', description='October feed',
                               amount=310, date=date(2026, 10, 31))
        response = self.client.post('/api/reports/generate/', {
            'report_type': 'monthly', 'start_date': '2026-10-01', 'end_date': '2026-10-31',
        }, format='json')
        self.assertEqual(response.status_code, 201)
        report = Report.objects.get(pk=response.data['id'])
        self.assertEqual((report.start_date, report.end_date, report.title), (
            date(2026, 10, 1), date(2026, 10, 31), 'Monthly Report - 10/31/2026',
        ))
        downloaded = self.client.get(f'/api/reports/{report.pk}/download/')
        self.assertEqual(downloaded.status_code, 200)
        self.assertIn('monthly_report_2026-10-01_to_2026-10-31.xlsx', downloaded['Content-Disposition'])
        workbook = load_workbook(io.BytesIO(downloaded.content))
        self.assertIn('October 01, 2026', workbook['Summary']['A2'].value)
        self.assertIn('October 31, 2026', workbook['Summary']['A2'].value)
        self.assertEqual(workbook['Summary']['B8'].value, 310)
        self.assertIn('October feed', tuple(cell.value for row in workbook['Expenses'] for cell in row))

    def test_invalid_monthly_range_does_not_save_report(self):
        for start, end in (('2026-10-31', '2026-10-01'), ('invalid', '2026-10-31'), ('2026-10-01', None)):
            with self.subTest(start=start, end=end):
                response = self.client.post('/api/reports/generate/', {
                    'report_type': 'monthly', 'start_date': start, 'end_date': end,
                }, format='json')
                self.assertEqual(response.status_code, 400)
        self.assertFalse(Report.objects.exists())

    def test_filtered_expense_csv_and_invalid_date_recovery(self):
        url = '/api/reports/branch-expenses/'
        self.assertEqual(self.client.get(url, {'start': '2026-11-22', 'end': '2026-11-01'}).status_code, 400)
        params = {'start': '2026-11-01', 'end': '2026-11-22'}
        result = self.client.get(url, params)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(Decimal(result.data['total']), 625)
        downloaded = self.client.get(url, {**params, 'export': 'csv'})
        self.assertEqual(downloaded.status_code, 200)
        rows = list(csv.reader(io.StringIO(downloaded.content.decode())))
        self.assertEqual(rows[0], ['Financial date', 'Branch', 'Expense type', 'Description', 'Amount', 'Distribution date'])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][3:5], ['Owner feed', '625.00'])
