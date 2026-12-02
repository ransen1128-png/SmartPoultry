from django.db import models
from django.conf import settings
from django.utils import timezone


class Prediction(models.Model):
    """Production predictions and forecasts."""
    PREDICTION_TYPES = [
        ('eggs', 'Egg Production'),
        ('meat', 'Meat Production'),
        ('profit', 'Profit Forecast'),
        ('expenses', 'Expense Forecast'),
    ]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='predictions', null=True, blank=True)
    prediction_type = models.CharField(max_length=50, choices=PREDICTION_TYPES)
    forecast_date = models.DateField()
    predicted_value = models.DecimalField(max_digits=15, decimal_places=2)
    actual_value = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    accuracy_percentage = models.FloatField(default=0)
    method = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.prediction_type} - {self.forecast_date}"

    class Meta:
        ordering = ['-forecast_date']


class ForecastSnapshot(models.Model):
    """The first chart forecast shown to an owner for a target period."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    scope = models.CharField(max_length=48)
    metric = models.CharField(max_length=16)
    target_period = models.DateField()
    forecast_amount = models.DecimalField(max_digits=20, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'scope', 'metric', 'target_period'],
                name='unique_forecast_scope_metric_period',
            ),
        ]
