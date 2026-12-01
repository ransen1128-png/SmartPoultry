"""Owner-scoped farm maps and address lookup."""
import hashlib
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode, urlsplit

import requests
from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST, require_safe

from .models import Branch, Farm


def lookup_address(record):
    address = record.display_address.strip()
    if address and address.rsplit(',', 1)[-1].strip().casefold() != 'philippines':
        return f'{address}, Philippines'
    return address


def address_key(record):
    normalized = ' '.join(lookup_address(record).casefold().split())
    return hashlib.sha256(normalized.encode()).hexdigest()


def address_changed(record, previous_key):
    if address_key(record) != previous_key:
        record.confirmed_location_address = ''
        record.location_suggestions = {}
        return True
    return False


def confirmed(record):
    prior_match = record.location_suggestions
    if prior_match and not prior_match.get('matched_property'):
        return False
    return (record.latitude is not None and record.longitude is not None
            and record.confirmed_location_address == address_key(record))


class PinForm(forms.Form):
    latitude = forms.DecimalField(min_value=-90, max_value=90, max_digits=8, decimal_places=6)
    longitude = forms.DecimalField(min_value=-180, max_value=180, max_digits=9, decimal_places=6)


def geocode(address):
    if not address:
        return {'status': 'missing_address', 'matches': []}
    endpoint = settings.FARM_GEOCODER_URL
    # Farm addresses are sent only to an explicitly configured provider.
    try:
        parsed = urlsplit(endpoint)
    except ValueError:
        return {'status': 'unavailable', 'matches': []}
    if parsed.scheme != 'https' or not parsed.hostname:
        return {'status': 'unavailable', 'matches': []}
    headers = {'User-Agent': settings.FARM_GEOCODER_USER_AGENT}
    if settings.FARM_GEOCODER_TOKEN:
        headers['Authorization'] = f'Bearer {settings.FARM_GEOCODER_TOKEN}'
    try:
        response = requests.get(
            endpoint, params={'q': address, 'format': 'jsonv2', 'countrycodes': 'ph', 'limit': 5, 'addressdetails': 1},
            headers=headers, timeout=(2, 3), allow_redirects=False,
        )
        response.raise_for_status()
        results = response.json() if response.status_code == 200 else None
    except (requests.RequestException, ValueError):
        results = None
    if not isinstance(results, list):
        return {'status': 'unavailable', 'matches': []}

    matches = []
    for result in results[:5]:
        if not isinstance(result, dict):
            continue
        country = result.get('address')
        if isinstance(country, dict) and country.get('country_code', 'ph') != 'ph':
            continue
        try:
            pin = PinForm({field: Decimal(str(result[key])).quantize(Decimal('.000001'))
                           for field, key in [('latitude', 'lat'), ('longitude', 'lon')]})
        except (KeyError, InvalidOperation):
            continue
        if pin.is_valid():
            details = result.get('address')
            matches.append({
                **{key: str(value) for key, value in pin.cleaned_data.items()},
                'label': str(result.get('display_name') or address)[:512],
                'name': str(result.get('name') or '')[:255],
                'address_type': result.get('addresstype'),
                'places': [str(value)[:120] for value in details.values()][:20] if isinstance(details, dict) else [],
            })
    return {'status': 'suggested' if matches else 'no_match', 'matches': matches}


# Words that differ between how owners type a place and how map services name it.
PLACE_NOISE = {'city', 'of', 'municipality', 'municipal', 'barangay', 'brgy', 'province'}


def place_words(value):
    words = ''.join(ch if ch.isalnum() else ' ' for ch in value.casefold()).split()
    return tuple(word for word in words if word not in PLACE_NOISE) or tuple(words)


def public_place_results(place):
    # Send public locality names only. Cache results shared across farm owners.
    key = 'farm-public-place:' + hashlib.sha256(place.encode()).hexdigest()
    matches = cache.get(key)
    if matches is not None:
        return matches
    try:
        response = requests.get(
            'https://geocoding-api.open-meteo.com/v1/search',
            params={'name': place, 'countryCode': 'PH', 'count': 20},
            timeout=(2, 3), allow_redirects=False,
        )
        response.raise_for_status()
        data = response.json() if response.status_code == 200 else None
    except (requests.RequestException, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get('results', []), list):
        return None
    matches = data.get('results', [])
    cache.set(key, matches, 86400)
    return matches


def public_place_lookup(record):
    city = place_words(record.city)
    province = place_words(record.province)
    if not (city and province):
        return {'status': 'needs_address_components', 'matches': []}
    unavailable = False
    for place in dict.fromkeys((place_words(record.barangay), city)):
        if not place:
            continue
        results = public_place_results(' '.join(place))
        if results is None:
            unavailable = True
            continue
        matches = []
        for result in results:
            if not isinstance(result, dict) or result.get('country_code') != 'PH':
                continue
            name = str(result.get('name') or '')
            areas = {place_words(str(result.get(f'admin{index}') or '')) for index in range(1, 5)}
            if place_words(name) != place or province not in areas or (place != city and city not in areas):
                continue
            try:
                pin = PinForm({field: Decimal(str(result[field])).quantize(Decimal('.000001'))
                               for field in ('latitude', 'longitude')})
            except (KeyError, InvalidOperation):
                continue
            if pin.is_valid():
                label = ', '.join(dict.fromkeys((name, record.city, record.province, 'Philippines')))
                matches.append({
                    **{field: str(value) for field, value in pin.cleaned_data.items()},
                    'label': label[:512], 'address_type': 'locality',
                })
        if matches:
            return {'status': 'suggested', 'matches': matches[:5], 'source': 'public_places'}
    return {'status': 'unavailable' if unavailable else 'no_match', 'matches': []}


def exact_match(record, result):
    """Auto-confirm only a uniquely matched, named property with the saved address."""
    if result.get('status') != 'suggested' or len(result.get('matches', [])) != 1:
        return None
    match = result['matches'][0]
    if match.get('address_type') not in ('farm', 'farmyard', 'house', 'building'):
        return None
    if place_words(match.get('name', '')) != place_words(record.name):
        return None
    places = {place_words(place) for place in match.get('places', [])}
    required = [record.barangay, record.city, record.province]
    if not all(part.strip() for part in required):
        return None
    if record.sitio:
        required.append(record.sitio)
    if all(place_words(part) in places for part in required):
        return match
    return None


def stored_suggestions(record):
    cached = record.location_suggestions
    return cached if cached.get('address_key') == address_key(record) else {}


def refresh_suggestions(record, *, retry=False):
    current = stored_suggestions(record)
    if confirmed(record) or current.get('status') == 'suggested' or (
        not retry and current.get('status') in {'no_match', 'missing_address'}
    ):
        return
    key = address_key(record)
    result = geocode(lookup_address(record))
    if settings.FARM_PUBLIC_PLACE_LOOKUP and result['status'] in {'unavailable', 'no_match'}:
        result = public_place_lookup(record)
    # Fetch remotely outside the transaction. Discard the response if the
    # address or confirmation changed while the provider was working.
    with transaction.atomic():
        saved = type(record).objects.select_for_update().filter(pk=record.pk).first()
        if saved and address_key(saved) == key and not confirmed(saved):
            match = exact_match(saved, result)
            if match:
                saved.latitude = Decimal(match['latitude'])
                saved.longitude = Decimal(match['longitude'])
                saved.confirmed_location_address = key
                saved.location_suggestions = {
                    'address_key': key, 'status': 'auto_confirmed', 'label': match['label'], 'matched_property': True,
                }
                saved.save(update_fields=['latitude', 'longitude', 'confirmed_location_address', 'location_suggestions'])
            elif stored_suggestions(saved).get('status') != 'suggested':
                saved.location_suggestions = {'address_key': key, **result}
                saved.save(update_fields=['location_suggestions'])


def lookup_after_save(record):
    if lookup_address(record) and (settings.FARM_GEOCODER_URL or settings.FARM_PUBLIC_PLACE_LOOKUP):
        transaction.on_commit(lambda: refresh_suggestions(record), robust=True)


def location_entry(record, kind):
    key = f'{kind}-{record.pk}'
    is_confirmed = confirmed(record)
    suggestions = stored_suggestions(record)
    match = next(iter(suggestions.get('matches', [])), None)
    address = lookup_address(record)
    details = f"{reverse('farm_branches')}?{urlencode({'location': key})}#location-{key}"
    return {
        'key': key, 'name': record.name, 'address': address,
        'kind': 'Main farm' if kind == 'farm' else 'Branch',
        'details': details, 'action': reverse('update_farm_location', args=[kind, record.pk]),
        'review': f'?edit={key}#pin-editor',
        'google_maps': f'https://www.google.com/maps/search/?{urlencode({"api": 1, "query": address})}' if address else '',
        'match': match,
        'confirmed': is_confirmed, 'needs_review': record.latitude is not None and not is_confirmed,
        'address_changed': record.confirmed_location_address != address_key(record),
        'latitude': record.latitude, 'longitude': record.longitude,
        'address_key': address_key(record), 'lookup': suggestions,
    }


@login_required(login_url='login')
@require_safe
def locations_page(request):
    farm = Farm.objects.filter(owner=request.user).first()
    entries = []
    if farm:
        entries = [location_entry(farm, 'farm')]
        entries.extend(location_entry(branch, 'branch') for branch in farm.branches.all())
    selected = next((entry for entry in entries if entry['key'] == request.GET.get('edit')), None)
    google_maps_enabled = bool(settings.GOOGLE_MAPS_EMBED_API_KEY)
    google_preview = None
    if google_maps_enabled:
        selected_key = request.GET.get('google')
        google_preview = next((entry for entry in entries if entry['key'] == selected_key and entry['address']), None)
        if google_preview:
            query = urlencode({'key': settings.GOOGLE_MAPS_EMBED_API_KEY, 'q': google_preview['address']})
            google_preview = {**google_preview, 'embed_url': f'https://www.google.com/maps/embed/v1/place?{query}'}
    pins = []
    for entry in entries:
        if not entry['confirmed'] and not entry['match']:
            continue
        pin = {field: entry[field] for field in ('key', 'name', 'address', 'details', 'latitude', 'longitude')}
        if not entry['confirmed']:
            pin.update(latitude=entry['match']['latitude'], longitude=entry['match']['longitude'],
                       review=entry['review'])
        pins.append(pin)
    return render(request, 'farm_locations.html', {
        'entries': entries, 'selected': selected, 'pins': pins,
        'google_maps_enabled': google_maps_enabled, 'google_preview': google_preview,
        'tile_url': settings.FARM_MAP_TILE_URL,
        'tile_attribution': settings.FARM_MAP_TILE_ATTRIBUTION,
        'tile_attribution_url': settings.FARM_MAP_TILE_ATTRIBUTION_URL,
        'geocoder_attribution': settings.FARM_GEOCODER_ATTRIBUTION,
        'public_place_attribution': any(entry['lookup'].get('source') == 'public_places' for entry in entries),
    })


def get_record(user, kind, pk, *, lock=False):
    if kind == 'farm':
        queryset = Farm.objects.filter(owner=user)
    elif kind == 'branch':
        queryset = Branch.objects.filter(farm__owner=user)
    else:
        raise Http404
    if lock:
        queryset = queryset.select_for_update(of=('self',))
    return get_object_or_404(queryset, pk=pk)


@login_required(login_url='login')
@require_POST
def update_location(request, kind, pk):
    record = get_record(request.user, kind, pk)
    edit_url = f"{reverse('farm_locations')}?edit={kind}-{pk}#pin-editor"
    action = request.POST.get('action')
    if action == 'locate':
        refresh_suggestions(record, retry=True)
        record.refresh_from_db()
        if confirmed(record):
            messages.success(request, f'Location found and saved for {record.name}. Use Move Pin if it needs adjusting.')
            return redirect('farm_locations')
        return redirect(edit_url)
    if action != 'confirm':
        raise Http404

    form = PinForm(request.POST)
    if not form.is_valid():
        messages.error(request, 'Place the pin on the map before confirming the location.')
        return redirect(edit_url)

    with transaction.atomic():
        # Match branch management's lock order and prevent stale submissions.
        if kind == 'branch':
            get_record(request.user, 'farm', record.farm_id, lock=True)
        record = get_record(request.user, kind, pk, lock=True)
        key = address_key(record)
        if request.POST.get('address_key') != key:
            messages.error(request, 'The saved address changed. Review it before saving a pin.')
            return redirect(edit_url)
        record.latitude = form.cleaned_data['latitude']
        record.longitude = form.cleaned_data['longitude']
        record.confirmed_location_address = key
        record.location_suggestions = {}
        record.save(update_fields=['latitude', 'longitude', 'confirmed_location_address', 'location_suggestions'])

    messages.success(request, f'Location saved for {record.name}.')
    return redirect('farm_locations')
