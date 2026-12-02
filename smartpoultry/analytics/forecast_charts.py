from .models import ForecastSnapshot


def aligned_forecasts(user, scope, periods, projections):
    """Keep the first forecast shown for each metric and align it by date."""
    snapshots = ForecastSnapshot.objects.filter(
        user=user, scope=scope, metric__in=projections,
        target_period__range=(periods[0], periods[-1]),
    )

    def saved_values():
        return {
            (metric, period): float(amount)
            for metric, period, amount in snapshots.values_list(
                'metric', 'target_period', 'forecast_amount',
            )
        }

    saved = saved_values()
    missing = [
        ForecastSnapshot(user=user, scope=scope, metric=metric, target_period=period, forecast_amount=amount)
        for metric, values in projections.items()
        for period, amount in values.items()
        if amount is not None and (metric, period) not in saved
    ]
    if missing:
        ForecastSnapshot.objects.bulk_create(missing, ignore_conflicts=True)
        saved = saved_values()
    return {
        metric: [saved.get((metric, period)) for period in periods]
        for metric in projections
    }
