from datetime import date
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from analytics.models import ForecastSnapshot
from expenses.models import Expense
from flocks.models import Flock
from production.models import ProductionRecord
from revenue.models import Revenue


class AnalyticsProjectionTests(TestCase):
    """AT-33: an unfinished month must not be projected as a collapse in revenue."""

    def setUp(self):
        self.user = get_user_model().objects.create_user('projection-owner')
        self.client.force_login(self.user)

    def month(self, month, revenue, expense):
        day = date(2026, month, 2)
        Revenue.objects.create(user=self.user, revenue_type='eggs', quantity=1, price_per_unit=revenue, date=day)
        Expense.objects.create(user=self.user, expense_type='feed', description='Feed', amount=expense, date=day)

    def chart(self, today=date(2026, 11, 25)):
        with mock.patch('core.views.timezone.localdate', return_value=today):
            response = self.client.get(reverse('analytics'))
        data = response.context['chart_data']
        return response, data['actualVsPredicted']['predictedRevenue'][-6:], data['profit']['predicted'][-6:]

    def test_unfinished_month_does_not_change_the_projection(self):
        for month, revenue in ((6, 6840), (7, 7200), (8, 7488), (9, 7920), (10, 8280)):
            self.month(month, revenue, 5000)
        _, before, profit_before = self.chart()
        self.month(11, 380, 35)
        _, after, profit_after = self.chart()
        self.assertEqual((before, profit_before), (after, profit_after))
        # Average of the last three completed months (7896) plus the recent slope (360).
        self.assertEqual(after[0], 8256.0)

    def test_chart_uses_calendar_months_even_when_recent_revenue_is_missing(self):
        for month, revenue in ((6, 100), (7, 100), (8, 900)):
            self.month(month, revenue, 50)
        response, _, _ = self.chart()
        chart = response.context['chart_data']['actualVsPredicted']
        self.assertEqual(len(chart['labels']), 12)
        self.assertEqual((chart['labels'][0], chart['labels'][6], chart['labels'][-1]),
                         ('May 2026', 'Nov 2026', 'Apr 2027'))
        self.assertEqual(chart['actualRevenue'][3:6], [900.0, None, None])
        self.assertEqual(chart['predictedRevenue'][:6], [None, None, 100.0, 100.0, None, None])
        self.assertEqual(chart['recalculatedRevenue'][:6], [False, False, True, True, False, False])
        self.assertEqual(chart['actualRevenue'][6:], [None] * 6)

    def test_month_rollover_keeps_the_saved_forecasts_aligned_with_actuals(self):
        self.month(11, 1000, 500)
        december, original_forecasts, _ = self.chart(date(2026, 12, 15))
        december_chart = december.context['chart_data']['actualVsPredicted']
        self.assertEqual((december_chart['labels'][0], december_chart['labels'][-1]),
                         ('Jun 2026', 'May 2027'))
        self.assertEqual(original_forecasts, [1000.0] * 6)

        self.month(12, 1600, 500)
        january, _, _ = self.chart(date(2027, 1, 15))
        january_chart = january.context['chart_data']['actualVsPredicted']
        self.assertEqual((january_chart['labels'][0], january_chart['labels'][-1]),
                         ('Jul 2026', 'Jun 2027'))
        self.assertEqual(january_chart['labels'][5], 'Dec 2026')
        self.assertEqual(january_chart['actualRevenue'][5], 1600.0)
        self.assertEqual(january_chart['predictedRevenue'][5:11], original_forecasts)
        self.assertFalse(january_chart['recalculatedRevenue'][5])
        self.assertEqual(january_chart['predictedRevenue'][-1], 4900.0)
        self.assertEqual(ForecastSnapshot.objects.filter(user=self.user, metric='revenue').count(), 7)
        january_data = january.context['chart_data']
        self.assertEqual(january_data['expenses']['labels'], january_chart['labels'])
        self.assertEqual(january_data['expenses']['actual'][5], 500.0)
        self.assertEqual(january_data['expenses']['predicted'][5], 500.0)
        self.assertEqual(january_data['profit']['actual'][5], 1100.0)
        self.assertEqual(january_data['profit']['predicted'][5], 500.0)

        other_user = get_user_model().objects.create_user('other-projection-owner')
        self.client.force_login(other_user)
        other_response, _, _ = self.chart(date(2027, 1, 15))
        other_chart = other_response.context['chart_data']['actualVsPredicted']
        self.assertEqual(other_chart['predictedRevenue'], [None] * 12)
        self.assertEqual(other_chart['actualRevenue'], [None] * 12)

    def test_forecast_line_recalculates_past_months_from_earlier_actuals(self):
        self.month(5, 100, 50)
        self.month(6, 200, 50)
        self.month(7, 900, 50)
        response, _, _ = self.chart(date(2026, 12, 15))
        chart = response.context['chart_data']['actualVsPredicted']
        self.assertEqual(chart['labels'][:3], ['Jun 2026', 'Jul 2026', 'Aug 2026'])
        self.assertEqual(chart['actualRevenue'][:3], [200.0, 900.0, None])
        self.assertEqual(chart['predictedRevenue'][:3], [100.0, 250.0, None])
        self.assertEqual(chart['recalculatedRevenue'][:3], [True, True, False])
        self.assertFalse(ForecastSnapshot.objects.filter(
            user=self.user, metric='revenue', target_period__lt=date(2026, 12, 1),
        ).exists())

    def test_current_month_is_used_when_it_is_the_only_one(self):
        self.month(11, 1000, 400)
        _, revenue, _ = self.chart()
        self.assertEqual(revenue, [1000.0] * 6)

    def test_page_names_its_method(self):
        response, _, _ = self.chart()
        self.assertContains(response, 'Recent-trend projection')
        self.assertNotContains(response, 'SQLite')

    def test_egg_forecast_weeks_follow_the_recorded_weeks(self):
        flock = Flock.objects.create(user=self.user, flock_id='01', breed='layers', quantity=15)
        ProductionRecord.objects.create(
            user=self.user, flock=flock, product_type='eggs', quantity=10, unit='eggs', date=date(2026, 11, 17),
        )
        first, _, _ = self.chart()
        first_eggs = first.context['chart_data']['production']
        self.assertEqual(first_eggs['labels'][6], 'Nov 23, 2026')
        self.assertEqual(first_eggs['predicted'][6], 10)
        self.assertIsNone(first_eggs['actual'][6])

        ProductionRecord.objects.create(
            user=self.user, flock=flock, product_type='eggs', quantity=12, unit='eggs', date=date(2026, 11, 25),
        )
        next_week, _, _ = self.chart(date(2026, 12, 2))
        eggs = next_week.context['chart_data']['production']
        self.assertEqual(eggs['labels'][5], 'Nov 23, 2026')
        self.assertEqual((eggs['actual'][5], eggs['predicted'][5]), (12, 10))
        self.assertEqual(len(eggs['labels']), 12)
