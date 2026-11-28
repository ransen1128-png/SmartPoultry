"""Estimate the population exposed to mortality during a dashboard month."""
from django.db.models import Exists, OuterRef, Q, Sum
from django.db.models.functions import Coalesce

from flocks.models import Flock
from production.models import MortalityRecord, ProductionRecord


def monthly_population(user, start, end, branch=None):
    flocks = Flock.objects.filter(user=user)
    if branch is not None:
        flocks = flocks.filter(branch=branch)
    deaths = MortalityRecord.objects.filter(user=user)
    production = ProductionRecord.objects.filter(user=user)
    # Older flocks can have a creation date after their backdated farm records.
    # Use those records as evidence of presence if the arrival date is missing.
    already_present = Q(placement_date__isnull=True, purchase_date__isnull=True) & (
        Exists(deaths.filter(flock_id=OuterRef('pk'), date__lt=end)) |
        Exists(production.filter(flock_id=OuterRef('pk'), date__lt=end))
    )
    enrolled = flocks.alias(arrival=Coalesce('placement_date', 'purchase_date', 'date_added')).filter(
        Q(arrival__lt=end) | already_present,
    )
    live = enrolled.aggregate(total=Sum('quantity'))['total'] or 0
    # Undo applied reductions from the beginning of the selected month onward.
    # This includes reductions recorded after that month ended.
    applied_deaths = deaths.filter(
        flock__in=enrolled, date__gte=start, flock_quantity_applied=True,
    ).aggregate(total=Sum('quantity'))['total'] or 0
    applied_harvests = production.filter(
        flock__in=enrolled, date__gte=start, birds_removed__gt=0,
    ).aggregate(total=Sum('birds_removed'))['total'] or 0
    return live + applied_deaths + applied_harvests
