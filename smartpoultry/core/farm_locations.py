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
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_safe

from .models import Branch, Farm


SUGGESTION_VERSION = 4
BARANGAY_DATA_URL = 'https://cdn.jsdelivr.net/gh/Tenasia/ph-psgc@2026-Q2/psgc'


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
    if prior_match.get('source') == 'google' and prior_match.get('place_id'):
        return (google_enabled() and prior_match.get('status') in {'auto_confirmed', 'confirmed'}
                and record.confirmed_location_address == address_key(record))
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
                'localities': [
                    str(details[key])[:120] for key in (
                        'barangay', 'village', 'suburb', 'quarter', 'neighbourhood', 'hamlet', 'city_district', 'locality',
                    ) if key in details
                ] if isinstance(details, dict) else [],
            })
    return {'status': 'suggested' if matches else 'no_match', 'matches': matches}


# Words that differ between how owners type a place and how map services name it.
PLACE_NOISE = {'city', 'of', 'municipality', 'municipal', 'barangay', 'brgy', 'province'}


def place_words(value):
    words = ''.join(ch if ch.isalnum() else ' ' for ch in value.casefold()).split()
    return tuple(word for word in words if word not in PLACE_NOISE) or tuple(words)


def barangay_name(value):
    return ''.join(place_words(value))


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


def barangay_data(path):
    key = f'farm-psgc-2026-Q2:{path}'
    data = cache.get(key)
    if data is None:
        try:
            response = requests.get(f'{BARANGAY_DATA_URL}/{path}.json', timeout=(2, 3), allow_redirects=False)
            response.raise_for_status()
            data = response.json() if response.status_code == 200 else None
        except (requests.RequestException, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        cache.set(key, data, 86400)
    return data


def administrative_areas(result):
    return {place_words(str(result.get(f'admin{index}') or '')) for index in range(1, 5)}


def barangay_boundary_point(record, *, locality_verified=False):
    """Find a point inside the saved barangay, municipality, and province."""
    city_name = place_words(record.city)
    province_name = place_words(record.province)
    area_codes = set()
    independent_codes = set()
    for region in barangay_data('index').get('regions', []):
        provinces = [province['code'] for province in region['provinces']
                     if place_words(province['name']) == province_name]
        if provinces:
            area_codes.update(provinces)
            independent_codes.update(city['code'] for city in region['independent']
                                     if place_words(city['name']) == city_name)
    if independent_codes:
        # Independent cities are grouped by region in PSGC. Verify the geographic province separately.
        if locality_verified or any(
            isinstance(result, dict) and result.get('country_code') == 'PH'
            and place_words(str(result.get('name') or '')) == city_name
            and province_name in administrative_areas(result)
            for result in (public_place_results(' '.join(city_name)) or [])
        ):
            area_codes.update(independent_codes)
    matches = []
    for area_code in sorted(area_codes):
        if not (isinstance(area_code, str) and len(area_code) == 10 and area_code.isascii() and area_code.isdigit()):
            continue
        for city in barangay_data(f'areas/{area_code}').get('cities', []):
            if place_words(city['name']) != city_name:
                continue
            for code, name, *_ in city['barangays']:
                if barangay_name(name) == barangay_name(record.barangay):
                    matches.append((area_code, code))
    if len(matches) == 1:
        area_code, code = matches[0]
        return barangay_data(f'points/{area_code}').get('b', {}).get(code)
    return None


def public_place_lookup(record):
    barangay = place_words(record.barangay)
    city = place_words(record.city)
    province = place_words(record.province)
    if not (barangay and city and province):
        return {'status': 'needs_address_components', 'matches': []}
    results = public_place_results(' '.join(barangay))
    matches = []
    locality_verified = False
    for result in results or []:
        if not isinstance(result, dict) or result.get('country_code') != 'PH':
            continue
        name = str(result.get('name') or '')
        areas = administrative_areas(result)
        if barangay_name(name) != barangay_name(record.barangay) or province not in areas or city not in areas:
            continue
        locality_verified = True
        try:
            pin = PinForm({field: Decimal(str(result[field])).quantize(Decimal('.000001'))
                           for field in ('latitude', 'longitude')})
        except (KeyError, InvalidOperation):
            continue
        if not pin.is_valid():
            continue
        # Whole-arcminute points can land in the next barangay even when the name matches.
        arcminutes = [coordinate * 60 for coordinate in pin.cleaned_data.values()]
        if all(abs(value - round(value)) <= Decimal('.0003') for value in arcminutes):
            continue
        label = ', '.join(dict.fromkeys((name, record.city, record.province, 'Philippines')))
        matches.append({
            **{field: str(value) for field, value in pin.cleaned_data.items()},
            'label': label[:512], 'address_type': 'locality',
        })
    if not matches:
        point = barangay_boundary_point(record, locality_verified=locality_verified)
        if isinstance(point, list) and len(point) == 2:
            pin = PinForm(dict(zip(('latitude', 'longitude'), point)))
            if pin.is_valid():
                match = {field: str(value) for field, value in pin.cleaned_data.items()}
                match['label'] = f'{record.barangay}, {record.city}, {record.province}, Philippines'
                return {'status': 'suggested', 'matches': [match], 'source': 'barangay_boundaries'}
    if not matches:
        return {'status': 'unavailable' if results is None else 'no_match', 'matches': []}
    return {'status': 'suggested', 'matches': matches[:5], 'source': 'public_places'}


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
    if cached.get('address_key') != address_key(record):
        return {}
    if not confirmed(record) and cached.get('version') != SUGGESTION_VERSION:
        return {}
    return cached


def google_enabled():
    return bool(settings.GOOGLE_MAPS_BROWSER_API_KEY and settings.GOOGLE_MAPS_GEOCODING_API_KEY)


def lookup_enabled():
    return bool(google_enabled() or settings.FARM_GEOCODER_URL or settings.FARM_PUBLIC_PLACE_LOOKUP)

def complete_address(record):
    return all(value.strip() for value in (record.province, record.city, record.barangay))


def google_lookup(record, *, barangay_only=False):
    """Keep Google's place IDs, and resolve coordinates on the Google map."""
    address = lookup_address(record)
    if barangay_only:
        address = ', '.join((record.barangay, record.city, record.province, 'Philippines'))
    try:
        response = requests.get('https://maps.googleapis.com/maps/api/geocode/json', params={
            'address': address, 'components': 'country:PH',
            'key': settings.GOOGLE_MAPS_GEOCODING_API_KEY,
        }, timeout=(2, 4), allow_redirects=False)
        response.raise_for_status()
        payload = response.json() if response.status_code == 200 else {}
    except (requests.RequestException, ValueError):
        payload = {}
    if not isinstance(payload, dict) or payload.get('status') not in {'OK', 'ZERO_RESULTS'}:
        return {'status': 'unavailable', 'matches': [], 'source': 'google'}
    results = payload.get('results')
    if not isinstance(results, list):
        results = []
    matches = []
    exact = False
    for item in results[:5]:
        if not isinstance(item, dict) or not isinstance(item.get('place_id'), str) or not item['place_id']:
            continue
        components = [part for part in (item.get('address_components') or []) if isinstance(part, dict)]
        if not any('country' in (part.get('types') or []) and part.get('short_name') == 'PH' for part in components):
            continue
        places = {place_words(str(part.get('long_name') or '')) for part in components}
        localities = {
            barangay_name(str(part.get('long_name') or ''))
            for part in components
            if any(kind in {'locality', 'neighborhood'} or kind.startswith(('sublocality', 'administrative_area_level_'))
                   for kind in (part.get('types') or []))
        }
        if (not complete_address(record) or barangay_name(record.barangay) not in localities
                or any(place_words(value) not in places for value in (record.province, record.city))):
            continue
        matches.append({'place_id': item['place_id']})
        exact = (
            not barangay_only and len(results) == 1 and not item.get('partial_match')
            and (item.get('geometry') or {}).get('location_type') == 'ROOFTOP'
            and all(place_words(value) in places for value in (record.province, record.city, record.barangay, record.sitio) if value)
        )
    if exact:
        return {'status': 'auto_confirmed', 'place_id': matches[0]['place_id'], 'source': 'google'}
    return {'status': 'suggested' if matches else 'no_match', 'matches': matches, 'source': 'google'}


def refresh_suggestions(record, *, retry=False):
    current = stored_suggestions(record)
    if confirmed(record) or current.get('status') == 'suggested' or (
        not retry and current.get('status') in {'no_match', 'missing_address', 'unavailable', 'needs_address_components'}
    ):
        return
    key = address_key(record)
    address = lookup_address(record)
    use_google = google_enabled() and bool(address)
    result = google_lookup(record) if use_google else geocode(address)
    if use_google and record.sitio and complete_address(record) and result['status'] == 'no_match':
        result = google_lookup(record, barangay_only=True)
    if not use_google and result['status'] == 'suggested':
        matches = []
        for match in result['matches']:
            places = {place_words(value) for value in match.get('places', [])}
            localities = {barangay_name(value) for value in match.get('localities', [])}
            if (complete_address(record) and barangay_name(record.barangay) in localities
                    and all(place_words(part) in places for part in (record.province, record.city))):
                matches.append(match)
        result = {**result, 'status': 'suggested' if matches else 'no_match', 'matches': matches}
    if settings.FARM_PUBLIC_PLACE_LOOKUP and result['status'] in {'unavailable', 'no_match'}:
        fallback = public_place_lookup(record)
        if not use_google or fallback['status'] == 'suggested':
            result = fallback
    # Fetch remotely outside the transaction. Discard the response if the
    # address or confirmation changed while the provider was working.
    with transaction.atomic():
        saved = type(record).objects.select_for_update().filter(pk=record.pk).first()
        if saved and address_key(saved) == key and not confirmed(saved):
            match = exact_match(saved, result)
            if result['status'] == 'auto_confirmed':
                saved.latitude = saved.longitude = None
                saved.confirmed_location_address = key
                saved.location_suggestions = {'address_key': key, 'version': SUGGESTION_VERSION, **result}
                saved.save(update_fields=['latitude', 'longitude', 'confirmed_location_address', 'location_suggestions'])
            elif match:
                saved.latitude = Decimal(match['latitude'])
                saved.longitude = Decimal(match['longitude'])
                saved.confirmed_location_address = key
                saved.location_suggestions = {
                    'address_key': key, 'status': 'auto_confirmed', 'label': match['label'], 'matched_property': True,
                }
                saved.save(update_fields=['latitude', 'longitude', 'confirmed_location_address', 'location_suggestions'])
            elif stored_suggestions(saved).get('status') != 'suggested':
                saved.location_suggestions = {'address_key': key, 'version': SUGGESTION_VERSION, **result}
                saved.save(update_fields=['location_suggestions'])


def lookup_after_save(record):
    if lookup_address(record) and lookup_enabled():
        transaction.on_commit(lambda: refresh_suggestions(record), robust=True)


def location_entry(record, kind, *, allow_legacy_lookup=False):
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
        'place_id': suggestions.get('place_id') if is_confirmed else None,
        'auto_lookup': bool(address and (allow_legacy_lookup or complete_address(record))
                            and lookup_enabled() and not is_confirmed and not suggestions),
        'confirmed': is_confirmed, 'needs_review': record.latitude is not None and not is_confirmed,
        'address_changed': record.confirmed_location_address != address_key(record),
        'latitude': record.latitude if is_confirmed else None,
        'longitude': record.longitude if is_confirmed else None,
        'address_key': address_key(record), 'lookup': suggestions,
    }


@never_cache
@login_required(login_url='login')
@require_safe
def locations_page(request):
    farm = Farm.objects.filter(owner=request.user).first()
    entries = []
    if farm:
        entries = [location_entry(farm, 'farm', allow_legacy_lookup=True)]
        entries.extend(location_entry(branch, 'branch', allow_legacy_lookup=True) for branch in farm.branches.all())
    selected = next((entry for entry in entries if entry['key'] == request.GET.get('edit')), None)
    google_maps_enabled = bool(settings.GOOGLE_MAPS_EMBED_API_KEY)
    if 'application/json' in request.headers.get('Accept', ''):
        context = {'entries': entries, 'selected': selected, 'google_maps_enabled': google_maps_enabled}
        return JsonResponse({'entries': entries, 'selected': selected,
            'list_html': render_to_string('includes/farm_location_entries.html', context, request=request),
            'editor_html': render_to_string('includes/farm_pin_editor.html', context, request=request)})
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
        pin = {field: entry[field] for field in ('key', 'name', 'address', 'details', 'latitude', 'longitude', 'place_id')}
        if not entry['confirmed']:
            pin.update({field: entry['match'].get(field) for field in ('latitude', 'longitude', 'place_id')})
            pin['review'] = entry['review']
        pins.append(pin)
    return render(request, 'farm_locations.html', {
        'entries': entries, 'selected': selected, 'pins': pins,
        'google_maps_enabled': google_maps_enabled, 'google_preview': google_preview,
        'google_browser_key': settings.GOOGLE_MAPS_BROWSER_API_KEY if google_enabled() else '',
        'tile_url': settings.FARM_MAP_TILE_URL,
        'tile_attribution': settings.FARM_MAP_TILE_ATTRIBUTION,
        'tile_attribution_url': settings.FARM_MAP_TILE_ATTRIBUTION_URL,
        'geocoder_attribution': settings.FARM_GEOCODER_ATTRIBUTION,
        'public_place_attribution': any(entry['lookup'].get('source') == 'public_places' for entry in entries),
        'barangay_attribution': settings.FARM_PUBLIC_PLACE_LOOKUP,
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
    json_request = 'application/json' in request.headers.get('Accept', '')
    if action == 'locate':
        refresh_suggestions(record, retry=request.POST.get('automatic') != '1')
        if json_request:
            return JsonResponse({'entry': location_entry(get_record(request.user, kind, pk), kind)})
        record.refresh_from_db()
        if confirmed(record):
            messages.success(request, f'Location found and saved for {record.name}. Use Move Pin if it needs adjusting.')
            return redirect('farm_locations')
        return redirect(edit_url)
    if action != 'confirm':
        raise Http404

    form = PinForm(request.POST)
    place_id = request.POST.get('place_id', '')
    if not place_id and not form.is_valid():
        if json_request:
            return JsonResponse({'error': 'Place the pin on the map before confirming the location.'}, status=400)
        messages.error(request, 'Place the pin on the map before confirming the location.')
        return redirect(edit_url)

    with transaction.atomic():
        # Match branch management's lock order and prevent stale submissions.
        if kind == 'branch':
            get_record(request.user, 'farm', record.farm_id, lock=True)
        record = get_record(request.user, kind, pk, lock=True)
        key = address_key(record)
        if request.POST.get('address_key') != key:
            if json_request:
                return JsonResponse({'error': 'The saved address changed. Review it before saving a pin.'}, status=409)
            messages.error(request, 'The saved address changed. Review it before saving a pin.')
            return redirect(edit_url)
        suggestions = stored_suggestions(record)
        if place_id:
            allowed = {match.get('place_id') for match in suggestions.get('matches', [])}
            allowed.add(suggestions.get('place_id'))
            if not google_enabled() or place_id not in allowed:
                if json_request:
                    return JsonResponse({'error': 'This suggestion changed. Locate the address again.'}, status=409)
                messages.error(request, 'This suggestion changed. Locate the address again.')
                return redirect(edit_url)
            record.latitude = record.longitude = None
            record.location_suggestions = {'status': 'confirmed', 'source': 'google', 'address_key': key, 'place_id': place_id}
        else:
            record.latitude = form.cleaned_data['latitude']
            record.longitude = form.cleaned_data['longitude']
            record.location_suggestions = {}
        record.confirmed_location_address = key
        record.save(update_fields=['latitude', 'longitude', 'confirmed_location_address', 'location_suggestions'])

    if json_request:
        return JsonResponse({'entry': location_entry(record, kind)})
    messages.success(request, f'Location saved for {record.name}.')
    return redirect('farm_locations')
