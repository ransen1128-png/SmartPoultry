import csv
import io
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from openpyxl import load_workbook
from rest_framework.test import APIClient

from core.models import Branch, Farm
from expenses.models import Expense
from flocks.models import Flock
from inventory.models import Inventory, InventoryDistribution, InventoryUsage
from production.models import MortalityRecord, ProductionRecord
from revenue.models import Revenue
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

    def test_pdf_download_uses_the_saved_report_and_requires_its_owner(self):
        report = Report.objects.create(user=self.owner, report_type='daily', title='Daily report',
                                       start_date=self.end, end_date=self.end)
        url = f'/api/reports/{report.pk}/download-pdf/'
        downloaded = self.client.get(url)
        self.assertEqual(downloaded.status_code, 200)
        self.assertEqual(downloaded['Content-Type'], 'application/pdf')
        self.assertTrue(downloaded.content.startswith(b'%PDF-'))
        self.assertIn('.pdf', downloaded['Content-Disposition'])
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_weekly_and_monthly_pdf_respect_the_saved_period_and_amounts(self):
        farm = Farm.objects.create(owner=self.owner, name='Farm', established_date=date(2026, 1, 1))
        branch = Branch.objects.create(farm=farm, name='Selected Branch')
        other_branch = Branch.objects.create(farm=farm, name='Unselected Branch')
        Expense.objects.filter(user=self.owner, description='Owner feed').update(branch=branch)
        Expense.objects.create(user=self.owner, branch=other_branch, expense_type='feed',
                               description='Unselected feed', amount=9999, date=self.end)
        for period, start in (('weekly', '2026-11-16'), ('monthly', '2026-11-01')):
            with self.subTest(period=period):
                generated = self.client.post('/api/reports/generate/', {
                    'report_type': period, 'start_date': start, 'end_date': self.end.isoformat(), 'branch': branch.pk,
                }, format='json')
                self.assertEqual(generated.status_code, 201)
                report = Report.objects.get(pk=generated.data['id'])
                with patch('reportlab.rl_config.pageCompression', 0):
                    response = self.client.get(f'/api/reports/{report.pk}/download-pdf/')
                self.assertEqual(response.status_code, 200)
                self.assertIn(f'{period}_report_{start}_to_2026-11-22.pdf', response['Content-Disposition'])
                self.assertIn(b'(SmartPoultry) Tj', response.content)
                self.assertIn(f'(Poultry Farm Owner: {self.owner.username}) Tj'.encode(), response.content)
                self.assertIn(f'{period.title()} Report'.encode(), response.content)
                self.assertIn(f'{report.start_date:%d %b %Y} to {self.end:%d %b %Y}'.encode(), response.content)
                self.assertIn(b'Selected Branch', response.content)
                self.assertIn(b'625.00', response.content)
                self.assertNotIn(b'Private other feed', response.content)
                self.assertNotIn(b'Unselected feed', response.content)
                excel = self.client.get(f'/api/reports/{report.pk}/download/')
                self.assertEqual(excel.status_code, 200)
                self.assertIn(f'{period}_report_{start}_to_2026-11-22.xlsx', excel['Content-Disposition'])
                summary = load_workbook(io.BytesIO(excel.content))['Summary']
                self.assertIn('Selected Branch', summary['A2'].value)
                self.assertIn(f'{report.start_date:%B %d, %Y}', summary['A2'].value)
                self.assertEqual(summary['B8'].value, 625)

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

    def test_saved_branch_filters_every_workbook_sheet_and_summary(self):
        farm = Farm.objects.create(owner=self.owner, name='Farm', established_date=date(2026, 1, 1))
        branches = [Branch.objects.create(farm=farm, name=name) for name in ('Forecast Test', 'Other Branch')]
        day = date(2026, 10, 21)
        for branch, count, amount in zip(branches, (300, 254), (100, 900)):
            flock = Flock.objects.create(user=self.owner, branch=branch, flock_id='01', breed='layers', quantity=count + 1)
            batch = ProductionRecord.objects.create(user=self.owner, branch=branch, flock=flock, quantity=amount,
                                                     product_type='eggs', egg_size='large', date=day)
            Revenue.objects.create(user=self.owner, production=batch, quantity=1, price_per_unit=amount,
                                   date=day, buyer_name='QA')
            MortalityRecord.objects.create(user=self.owner, branch=branch, flock=flock, quantity=1, date=day)
            Expense.objects.create(user=self.owner, branch=branch, expense_type='labor', amount=amount, date=day)
            Expense.objects.create(user=self.owner, branch=branch, expense_type='labor', amount=amount * 2,
                                   date=date(2026, 9, 21))
            item = Inventory.objects.create(user=self.owner, name=f'{branch.name} feed', item_type='feed',
                                            quantity=Decimal('10'), unit='kg', cost_per_unit=Decimal('5'), date_added=day)
            lot = InventoryDistribution.objects.create(user=self.owner, inventory=item, branch=branch, quantity=Decimal('4'), date=day)
            InventoryUsage.objects.create(user=self.owner, distribution=lot, quantity=Decimal('1'), date=day, reason='Feed used')

        data = {'report_type': 'monthly', 'start_date': '2026-10-01', 'end_date': '2026-10-31'}
        created = self.client.post('/api/reports/generate/', {**data, 'branch': branches[0].pk}, format='json')
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(created.data['branch_label'], 'Forecast Test')
        report = Report.objects.get(pk=created.data['id'])
        self.assertEqual(report.branch_filter, str(branches[0].pk))
        result = self.client.get(f'/api/reports/{report.pk}/download/')
        workbook = load_workbook(io.BytesIO(result.content))
        summary = workbook['Summary']
        self.assertIn('Forecast Test', summary['A2'].value)
        self.assertEqual([summary.cell(8, col).value for col in range(1, 7)], [100, 120, -20, 100, 1, 300])
        self.assertIn('40.0%', summary['B9'].value)
        for sheet, branch_column in (('Revenue', 'B'), ('Expenses', 'B'), ('Production', 'B'),
                                     ('Mortality', 'B'), ('Flocks', 'A')):
            rows = {cell.value for cell in workbook[sheet][branch_column][1:] if cell.value in {'Forecast Test', 'Other Branch'}}
            self.assertEqual(rows, {'Forecast Test'}, sheet)
        inventory = workbook['Inventory']
        self.assertEqual([inventory[f'{col}2'].value for col in 'BDEF'], ['Forecast Test feed', 4, 1, 3])
        self.assertEqual(inventory.max_row, 3)

        # Older reports have an empty saved filter and retain their all-branch scope.
        legacy = Report.objects.create(user=self.owner, title='Earlier report', report_type='monthly',
                                       start_date=date(2026, 10, 1), end_date=date(2026, 10, 31))
        exported = self.client.get(f'/api/reports/{legacy.pk}/download/')
        self.assertEqual(load_workbook(io.BytesIO(exported.content))['Summary']['F8'].value, 554)

    def test_report_cannot_be_generated_for_another_owners_branch(self):
        other_farm = Farm.objects.create(owner=self.other, name='Private Farm', established_date=self.end)
        private = Branch.objects.create(farm=other_farm, name='Private Branch')
        created = self.client.post('/api/reports/generate/', {'report_type': 'monthly', 'branch': private.pk}, format='json')
        self.assertEqual(created.status_code, 400)
        self.assertIn('branch', created.data)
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
