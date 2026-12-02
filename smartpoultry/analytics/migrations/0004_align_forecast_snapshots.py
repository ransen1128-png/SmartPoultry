from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('analytics', '0003_revenue_forecast_snapshot')]

    operations = [
        migrations.RemoveConstraint(
            model_name='revenueforecastsnapshot',
            name='unique_revenue_forecast_owner_month',
        ),
        migrations.RenameModel('RevenueForecastSnapshot', 'ForecastSnapshot'),
        migrations.RenameField('forecastsnapshot', 'target_month', 'target_period'),
        migrations.AddField(
            model_name='forecastsnapshot',
            name='scope',
            field=models.CharField(default='analytics', max_length=48),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='forecastsnapshot',
            name='metric',
            field=models.CharField(default='revenue', max_length=16),
            preserve_default=False,
        ),
        migrations.AddConstraint(
            model_name='forecastsnapshot',
            constraint=models.UniqueConstraint(
                fields=('user', 'scope', 'metric', 'target_period'),
                name='unique_forecast_scope_metric_period',
            ),
        ),
    ]
