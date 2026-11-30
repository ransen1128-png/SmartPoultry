from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from expenses.models import Expense
from flocks.models import Flock
from production.models import HealthRecord


class HealthRecordsTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user('health-owner')
        self.flock = Flock.objects.create(user=self.owner, flock_id='01', breed='layers', quantity=10)
        self.payload = {'flock': self.flock.pk, 'date': timezone.localdate().isoformat(),
                        'health_status': 'sick', 'disease_name': 'Recorded condition', 'affected_birds': 3,
                        'medication': 'Medicine purchase', 'medicine_cost': '25.50'}
        self.client.force_login(self.owner)

    def test_medicine_expense_is_created_updated_and_removed_with_record(self):
        self.assertContains(self.client.get(reverse('health_records')), 'Health Records')
        response = self.client.post(reverse('health_record_create'), self.payload)
        self.assertRedirects(response, reverse('health_records'))
        record = HealthRecord.objects.get(flock=self.flock)
        expense = Expense.objects.get(health_record=record)
        self.assertEqual((expense.user_id, expense.expense_type, expense.amount),
                         (self.owner.pk, 'medicine', Decimal('25.50')))
        response = self.client.post(reverse('health_record_update', args=[record.pk]),
                                    {**self.payload, 'medicine_cost': '30.00'})
        self.assertRedirects(response, reverse('health_records'))
        expense.refresh_from_db()
        self.assertEqual(expense.amount, Decimal('30.00'))
        self.assertEqual(Expense.objects.filter(health_record=record).count(), 1)
        self.client.post(reverse('health_record_delete', args=[record.pk]))
        self.assertFalse(Expense.objects.filter(pk=expense.pk).exists())

    def test_existing_expense_links_once_and_survives_health_record_deletion(self):
        expense = Expense.objects.create(user=self.owner, amount=50, expense_type='medicine',
                                         description='Existing medicine', date=timezone.localdate())
        data = {**self.payload, 'medicine_cost': '', 'existing_expense': expense.pk}
        self.assertRedirects(self.client.post(reverse('health_record_create'), data), reverse('health_records'))
        record = HealthRecord.objects.get(flock=self.flock)
        self.assertEqual(record.affected_birds, 3)
        self.assertEqual(record.existing_expense, expense)
        self.assertContains(self.client.get(reverse('health_records')), '(linked)')
        self.assertEqual(Expense.objects.filter(user=self.owner).count(), 1)
        self.assertContains(self.client.post(reverse('health_record_create'), data), 'Select a valid choice')
        self.client.post(reverse('health_record_delete', args=[record.pk]))
        self.assertEqual(Expense.objects.get(pk=expense.pk).amount, Decimal('50.00'))

    def test_another_account_cannot_view_or_edit_the_record(self):
        record = HealthRecord.objects.create(flock=self.flock, date=timezone.localdate())
        other = get_user_model().objects.create_user('another-health-owner')
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse('health_record_update', args=[record.pk])).status_code, 404)
        self.assertEqual(self.client.get(f'/api/production/health/{record.pk}/').status_code, 404)

    def test_form_and_api_reject_missing_details_for_sick_flock(self):
        data = {**self.payload, 'disease_name': '', 'medication': '', 'medicine_cost': '0'}
        data.pop('affected_birds')
        message = 'Enter the disease, treatment, medication, vaccination or notes'
        self.assertContains(self.client.post(reverse('health_record_create'), data), message)
        self.assertContains(self.client.post('/api/production/health/', data, content_type='application/json'),
                            message, status_code=400)
        self.assertFalse(HealthRecord.objects.exists())
        self.assertFalse(Expense.objects.exists())

    def test_form_and_api_reject_new_records_for_inactive_flock(self):
        self.flock.status = 'inactive'
        self.flock.save(update_fields=['status'])
        self.assertContains(self.client.post(reverse('health_record_create'), self.payload), 'Select a valid choice')
        self.assertContains(self.client.post('/api/production/health/', self.payload, content_type='application/json'),
                            'Select an active flock', status_code=400)
        self.assertFalse(HealthRecord.objects.exists())
