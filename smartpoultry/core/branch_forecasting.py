"""Forecast each branch from its own records; warehouse stock stays farm-wide."""
from collections import defaultdict
from django.db.models import Sum
from django.db.models.functions import TruncMonth
from django.utils import timezone
from analytics.forecast_charts import aligned_forecasts
from expenses.models import Expense
from flocks.models import Flock
from inventory.models import Inventory,InventoryDistribution
from production.models import ProductionRecord
from revenue.models import Revenue
from .random_forest_forecast import random_forest_forecast
from inventory.quantities import measurement_totals


def add_months(value,months):
    index=value.month-1+months
    return value.replace(year=value.year+index//12,month=index%12+1,day=1)


def forecast_context(user,branches,selected_branch=None):
    today=timezone.localdate();month=today.replace(day=1)
    start=add_months(month,-23)
    history=[add_months(month,index) for index in range(-5,1)]
    chart_months = [add_months(month, offset) for offset in range(-6, 6)]
    earliest_chart_input = add_months(chart_months[0], -23)
    future = chart_months[6:]
    def monthly(model,field,**extra):
        return list(model.objects.filter(user=user,date__gte=earliest_chart_input,date__lte=today,**extra)
            .annotate(month=TruncMonth('date')).order_by().values('branch_id','month').annotate(total=Sum(field)))
    revenue=monthly(Revenue,'total_amount')
    expenses=monthly(Expense,'amount')
    production=monthly(ProductionRecord,'quantity',product_type='eggs')
    birds=list(Flock.objects.filter(user=user,status='active',quantity__gt=0).exclude(branch__status='inactive')
        .order_by().values('branch_id').annotate(total=Sum('quantity')))
    stock=measurement_totals(Inventory.objects.filter(user=user,item_type='feed'))
    deliveries=list(InventoryDistribution.objects.filter(user=user,inventory__item_type='feed',reversed_at__isnull=True,
        date__gte=history[0],date__lte=today).order_by('unit_snapshot').values('branch_id','unit_snapshot','package_size_snapshot','content_unit_snapshot').annotate(quantity=Sum('quantity')))

    def project(branch_id=None, include_chart=False):
        def series(rows):
            totals=defaultdict(float)
            for row in rows:
                if branch_id is None or row['branch_id']==branch_id:
                    key=row['month'].date() if hasattr(row['month'],'date') else row['month']
                    totals[key]+=float(row['total'])
            return totals
        income=series(revenue);cost=series(expenses);eggs=series(production)
        series_by_metric = {'revenue': income, 'expenses': cost, 'production': eggs}
        recorded_months = income.keys() | cost.keys() | eggs.keys()
        model_scope = f'{user.pk}:{branch_id}'
        income_history=[income[value] for value in history if value in income]
        cost_history=[cost[value] for value in history if value in cost]
        egg_history=[eggs[value] for value in history if value in eggs]
        reports = {
            metric: random_forest_forecast(
                f'{model_scope}:{metric}', {period: value for period, value in values.items() if period >= start},
                month, future,
            )
            for metric, values in series_by_metric.items()
        }
        projected_revenue=reports['revenue']['forecasts'];projected_cost=reports['expenses']['forecasts']
        active_birds=sum(row['total'] for row in birds if branch_id is None or row['branch_id']==branch_id)
        feed_deliveries=defaultdict(float)
        for row in deliveries:
            if branch_id is None or row['branch_id']==branch_id:
                unit=row['content_unit_snapshot'] if row['package_size_snapshot'] is not None else row['unit_snapshot']
                quantity=row['quantity']*row['package_size_snapshot'] if row['package_size_snapshot'] is not None else row['quantity']
                feed_deliveries[unit]+=float(quantity)
        def difference(revenue_amount, expense_amount):
            if revenue_amount is not None and expense_amount is not None:
                return round(revenue_amount - expense_amount, 2)
            return None

        result = {'revenue_forecast':projected_revenue[1],
            'expected_profit':difference(projected_revenue[1], projected_cost[1]),
            'production_forecast':reports['production']['forecasts'][1],
            'model_reports':reports,
            'feed_demand':round(float(active_birds)*0.12*30,2),
            'feed_deliveries':[{'unit':unit,'quantity':quantity} for unit,quantity in sorted(feed_deliveries.items())],
            'encoded_months':sum(period >= start for period in recorded_months),
            'has_encoded_data':bool(income_history or cost_history or egg_history or active_birds)}
        if include_chart:
            projections = {name: dict(zip(future, report['forecasts'])) for name, report in reports.items()}
            projections['profit'] = {
                period: difference(amount, cost_amount)
                for period, amount, cost_amount in zip(future, projected_revenue, projected_cost)
            }
            forecasts = aligned_forecasts(user, f'forecasting:{branch_id or "all"}', chart_months, projections)
            recalculated = {metric: [False] * len(chart_months) for metric in forecasts}
            for index, period in enumerate(chart_months[:6]):
                if period not in recorded_months:
                    continue
                earliest = add_months(period, -23)
                for metric, values in series_by_metric.items():
                    if forecasts[metric][index] is not None:
                        continue
                    earlier = {date: value for date, value in values.items() if earliest <= date < period}
                    estimate = random_forest_forecast(f'{model_scope}:{metric}', earlier, period, [period])['forecasts'][0]
                    forecasts[metric][index] = estimate
                    recalculated[metric][index] = estimate is not None
                if forecasts['profit'][index] is None:
                    estimate = difference(forecasts['revenue'][index], forecasts['expenses'][index])
                    forecasts['profit'][index] = estimate
                    recalculated['profit'][index] = estimate is not None

            result['chart_data'] = {
                'labels': [period.strftime('%b %Y') for period in chart_months],
                'actualRevenue': [income.get(period) for period in chart_months],
                'forecastRevenue': forecasts['revenue'],
                'actualExpenses': [cost.get(period) for period in chart_months],
                'forecastExpenses': forecasts['expenses'],
                'actualEggs': [eggs.get(period) for period in chart_months],
                'forecastEggs': forecasts['production'],
                'actualProfit': [
                    round(income.get(period, 0) - cost.get(period, 0), 2)
                    if period in income or period in cost else None
                    for period in chart_months
                ],
                'forecastProfit': forecasts['profit'],
                'recalculated': {
                    'Revenue': recalculated['revenue'], 'Expenses': recalculated['expenses'],
                    'Eggs': recalculated['production'], 'Profit': recalculated['profit'],
                },
            }
        return result

    selected=project(selected_branch.pk if selected_branch else None, include_chart=True)
    comparisons=[{'branch':branch,**project(branch.pk)} for branch in branches]
    return {**selected,'branches':branches,'selected_branch':selected_branch,'branch_forecasts':comparisons,
        'feed_stock':sum(row['quantity'] for row in stock),'feed_stock_by_unit':stock}
