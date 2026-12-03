"""Require subject and age-range evidence before running the age model."""
import math
from calendar import monthrange
from datetime import date


AGE_UNAVAILABLE = (
    'Age estimate unavailable. This model supports roosters aged 1–24 months. '
    'If you know the hatch date, use it to calculate the chick’s age.'
)

SPUR_DETAIL_REQUIRED = (
    'Age estimate unavailable. Upload a sharp side-on close-up of the leg and spur, '
    'with the spur base and tip in frame.'
)


def _month_anniversary(day, months):
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    month += 1
    return year, month, min(day.day, monthrange(year, month)[1])


def assess_age_range(hatch_input, photo_input, today):
    """Check owner-supplied dates when given; without dates the photo is estimated from the image alone."""
    if not hatch_input and not photo_input:
        return {'status': 'supported', 'source': 'photo'}
    try:
        hatch_date = date.fromisoformat(hatch_input)
        photo_date = date.fromisoformat(photo_input)
    except ValueError:
        raise ValueError('Enter both a valid hatch date and the date the photo was taken.') from None
    if not hatch_date <= photo_date <= today:
        raise ValueError('The photo date must be on or after the hatch date and cannot be in the future.')

    age_days = (photo_date - hatch_date).days
    captured = photo_date.year, photo_date.month, photo_date.day
    if captured < _month_anniversary(hatch_date, 1):
        status = 'younger'
    elif captured > _month_anniversary(hatch_date, 24):
        status = 'older'
    else:
        status = 'supported'
    return {
        'status': status, 'hatch_date': hatch_date.isoformat(),
        'photo_date': photo_date.isoformat(), 'age_days': age_days,
    }


def _box(region):
    box = region.get('xyxy', [])
    return (isinstance(box, (list, tuple)) and len(box) == 4 and all(type(v) in (int, float) and math.isfinite(v) for v in box)
            and 0 <= box[0] < box[2] and 0 <= box[1] < box[3])


def verify_subject(detection, anatomy):
    if detection.get('status') == 'detected' and any(
        _box(box) and type(box.get('score')) in (int, float) and math.isfinite(box['score']) and box['score'] >= .35
        for box in detection.get('boxes', [])
    ):
        return {'accepted': True, 'source': 'chicken_detector', 'message': 'Chicken body detected.'}
    for box in anatomy.get('spurs', []) if anatomy.get('status') == 'completed' else []:
        if not _box(box):
            continue
        api = anatomy.get('api_spur_assistance') or {}
        if box.get('source') == 'gemini_api' and api.get('status') == 'completed':
            return {'accepted': True, 'source': 'spur_api', 'message': 'A chicken spur candidate was identified by the API.'}
        if type(box.get('score')) in (int, float) and math.isfinite(box['score']) and box['score'] >= .5:
            return {'accepted': True, 'source': 'spur_detector', 'message': 'The anatomy model identified a spur candidate.'}
    return {'accepted': False, 'source': 'none', 'message':
        'No age estimate: a chicken or chicken spur could not be verified. Upload a clear chicken or spur photo. '
        'If detection is unavailable, try again later.'}


def has_local_spur_evidence(anatomy):
    local_anatomy = {
        **anatomy,
        'spurs': [region for region in anatomy.get('spurs', []) if region.get('source') != 'gemini_api'],
    }
    return verify_subject({}, local_anatomy)['accepted']
