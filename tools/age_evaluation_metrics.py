"""Age-estimate metrics shared by both inference runtimes."""

from decimal import Decimal

import numpy as np


def metrics(rows):
    if not rows:
        return {'n': 0, **{key: None for key in (
            'mae_months', 'median_absolute_error_months', 'rmse_months', 'bias_months',
            'within_1_month_fraction', 'within_3_months_fraction', 'p90_absolute_error_months')}}
    decimal_errors = [
        Decimal(str(row['prediction_months'])) - Decimal(str(row['age_months']))
        for row in rows
    ]
    errors = np.array([float(error) for error in decimal_errors])
    return {'n': len(rows), 'mae_months': float(np.abs(errors).mean()),
            'median_absolute_error_months': float(np.median(np.abs(errors))),
            'rmse_months': float(np.sqrt((errors ** 2).mean())),
            'bias_months': float(errors.mean()),
            'within_1_month_fraction': sum(abs(error) <= 1 for error in decimal_errors) / len(rows),
            'within_3_months_fraction': sum(abs(error) <= 3 for error in decimal_errors) / len(rows),
            'p90_absolute_error_months': float(np.quantile(np.abs(errors), .9))}
