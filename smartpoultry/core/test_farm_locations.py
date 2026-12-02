from datetime import date
from decimal import Decimal
import importlib.util
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import unittest
from unittest.mock import Mock, patch

import requests
from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from .farm_locations import address_key, confirmed, geocode, refresh_suggestions
from .models import Branch, Farm
from .test_farm_branches import create_farm


FARM_ADDRESS = {'province': 'Cebu', 'city': 'Argao', 'barangay': 'Poblacion', 'sitio': 'Upper Hill'}
MATCHES = [
    {'lat': '9.8813417', 'lon': '123.6014031', 'display_name': 'Poblacion, Argao, Cebu, Philippines',
     'address': {'village': 'Poblacion', 'town': 'Argao', 'state': 'Cebu', 'country_code': 'ph'}},
    {'lat': '9.8962000', 'lon': '123.5783000', 'display_name': 'Argao, Cebu, Philippines'},
]


@override_settings(FARM_GEOCODER_URL='https://geocode.example.invalid/search', FARM_GEOCODER_TOKEN='test-token',
                   FARM_PUBLIC_PLACE_LOOKUP=False)
class FarmLocationTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user('map-owner')
        self.client.force_login(self.owner)
        self.farms = reverse('farm_branches')
        self.map = reverse('farm_locations')

    def action(self, record, action, **fields):
        kind = 'farm' if isinstance(record, Farm) else 'branch'
        return self.client.post(reverse('update_farm_location', args=[kind, record.pk]),
                                {'action': action, **fields})

    def save_pin(self, record, latitude='9.881342', longitude='123.601403', key=None):
        return self.action(record, 'confirm', address_key=address_key(record) if key is None else key,
                           latitude=latitude, longitude=longitude)

    def test_farm_and_branch_forms_lookup_addresses_then_require_confirmation(self):
        with patch('core.farm_locations.requests.get') as request:
            request.return_value = Mock(status_code=200, json=Mock(return_value=MATCHES))
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post(self.farms, {
                    'farm_name': 'Hill Farm', 'established_date': date(2000, 1, 1),
                    'contact_email': 'owner@example.invalid', 'contact_phone': '09123456789', **FARM_ADDRESS,
                })
            self.assertRedirects(response, self.farms)
            farm = Farm.objects.get(owner=self.owner)
            self.assertFalse(confirmed(farm))
            self.assertEqual(farm.location_suggestions['matches'][0]['latitude'], '9.881342')
            self.assertEqual(request.call_args.kwargs['params']['q'], 'Upper Hill, Poblacion, Argao, Cebu, Philippines')
            self.assertEqual(request.call_args.kwargs['headers']['Authorization'], 'Bearer test-token')
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post(self.farms, {
                    'branch_name': 'Valley Branch', 'contact_number': '09123456789',
                    'status': 'active', **{**FARM_ADDRESS, 'sitio': ''},
                }, HTTP_ACCEPT='application/json')
            self.assertEqual(response.status_code, 200)
            branch = farm.branches.get()
            self.assertEqual(request.call_args.kwargs['params']['q'], 'Poblacion, Argao, Cebu, Philippines')
            self.assertFalse(confirmed(branch))
            page = self.client.get(self.action(branch, 'locate').url)
            self.assertContains(page, 'These matches can be approximate')
            self.assertContains(page, 'Poblacion, Argao, Cebu, Philippines')
            self.assertEqual(len(branch.location_suggestions['matches']), 1)
            self.assertNotContains(page, 'test-token')
            self.assertEqual(request.call_count, 2)
            self.assertRedirects(self.save_pin(branch, '9.896200', '123.578300'), self.map)
            branch.refresh_from_db()
            self.assertTrue(confirmed(branch))
            self.assertEqual(branch.latitude, Decimal('9.896200'))
            self.assertEqual({pin['name'] for pin in self.client.get(self.map).context['pins']}, {'Hill Farm', 'Valley Branch'})
            self.assertEqual(request.call_count, 2)

    def test_address_updates_remove_old_pins_and_reject_stale_editor(self):
        farm = create_farm(self.owner)
        branch = Branch.objects.create(farm=farm, name='Valley Branch', contact_number='09123456789', **FARM_ADDRESS)
        self.save_pin(farm)
        self.save_pin(branch)
        original_keys = [address_key(farm), address_key(branch)]
        with patch('core.farm_locations.geocode', return_value={'status': 'no_match', 'matches': []}) as lookup:
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post(self.farms, {'action': 'update_farm_address', **FARM_ADDRESS})
                self.client.post(self.farms, {
                    'branch_id': branch.pk, 'branch_name': branch.name,
                    'contact_number': branch.contact_number, 'status': 'active',
                    **{**FARM_ADDRESS, 'sitio': 'New Site'},
                })
            self.assertEqual(lookup.call_count, 2)
        self.assertEqual(self.client.get(self.map).context['pins'], [])
        for record, old_key in zip((farm, branch), original_keys):
            record.refresh_from_db()
            self.assertEqual(record.latitude, Decimal('9.881342'))
            self.assertFalse(confirmed(record))
            self.assertContains(self.client.get(self.save_pin(record, key=old_key).url),
                                'The saved address changed')
            record.refresh_from_db()
            self.assertFalse(confirmed(record))
            self.assertRedirects(self.save_pin(record), self.map)

    def test_existing_record_lookup_failure_allows_manual_pin_and_keeps_address(self):
        farm = create_farm(self.owner)
        with patch('core.farm_locations.requests.get', side_effect=requests.Timeout) as request:
            response = self.client.get(self.action(farm, 'locate').url)
            self.assertContains(response, 'Address lookup is unavailable')
            self.assertEqual(request.call_args.kwargs['params']['q'], 'Original address, Philippines')
        for latitude, longitude in [('nan', '123.601403'), ('91', '0'), ('0', '-181'), ('9.8813429', '0')]:
            self.assertContains(self.client.get(self.save_pin(farm, latitude, longitude).url), 'Place the pin on the map')
        self.assertRedirects(self.save_pin(farm, '0', '0'), self.map)
        farm.refresh_from_db()
        self.assertTrue(confirmed(farm))
        self.assertEqual(farm.address, 'Original address')

    def test_other_owners_cannot_view_locate_or_confirm(self):
        other = get_user_model().objects.create_user('another-owner')
        farm = create_farm(other, 'Another farm')
        branch = Branch.objects.create(farm=farm, name='Private branch', **FARM_ADDRESS)
        self.assertNotContains(self.client.get(self.map, {'edit': f'branch-{branch.pk}'}), branch.name)
        self.assertNotContains(self.client.get(self.map), farm.name)
        for record in (farm, branch):
            self.assertEqual(self.action(record, 'locate').status_code, 404)
            self.assertEqual(self.save_pin(record).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(self.map).status_code, 302)

    @override_settings(GOOGLE_MAPS_EMBED_API_KEY='test-embed-key')
    def test_preview_uses_only_the_selected_owners_saved_address(self):
        farm = create_farm(self.owner)
        other = get_user_model().objects.create_user('other-map-preview-owner')
        other_farm = create_farm(other, 'Other private farm')
        page = self.client.get(self.map)
        self.assertContains(page, 'Preview in Google Maps')
        self.assertNotContains(page, 'test-embed-key')
        preview = self.client.get(self.map, {'google': f'farm-{farm.pk}'})
        url = urlsplit(preview.context['google_preview']['embed_url'])
        self.assertEqual((url.scheme, url.netloc, url.path), ('https', 'www.google.com', '/maps/embed/v1/place'))
        self.assertEqual(parse_qs(url.query), {'key': ['test-embed-key'], 'q': ['Original address, Philippines']})
        self.assertContains(preview, 'referrerpolicy="strict-origin-when-cross-origin"')
        foreign = self.client.get(self.map, {'google': f'farm-{other_farm.pk}'})
        self.assertNotContains(foreign, 'test-embed-key')
        self.assertNotContains(foreign, 'Other private farm')

    def test_late_suggestion_cannot_replace_result_for_a_changed_address(self):
        farm = create_farm(self.owner)

        def change_address(_address):
            Farm.objects.filter(pk=farm.pk).update(**FARM_ADDRESS)
            return {'status': 'suggested', 'matches': MATCHES}

        with patch('core.farm_locations.geocode', side_effect=change_address):
            refresh_suggestions(farm)
        farm.refresh_from_db()
        self.assertEqual(farm.location_suggestions, {})

    def test_single_exact_match_is_saved_without_confirmation(self):
        exact = [{'lat': '9.8813417', 'lon': '123.6014031', 'display_name': 'Hill Farm, Upper Hill, Poblacion, Argao, Cebu, Philippines',
                  'name': 'Hill Farm', 'addresstype': 'farm',
                  'address': {'village': 'Poblacion', 'town': 'Argao', 'state': 'Cebu', 'country': 'Philippines',
                              'hamlet': 'Upper Hill', 'country_code': 'ph'}}]
        with patch('core.farm_locations.requests.get') as request:
            request.return_value = Mock(status_code=200, json=Mock(return_value=exact))
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post(self.farms, {
                    'farm_name': 'Hill Farm', 'established_date': date(2000, 1, 1),
                    'contact_email': 'owner@example.invalid', 'contact_phone': '09123456789', **FARM_ADDRESS,
                })
        farm = Farm.objects.get(owner=self.owner)
        self.assertTrue(confirmed(farm))
        self.assertEqual((farm.latitude, farm.longitude), (Decimal('9.881342'), Decimal('123.601403')))
        self.assertEqual([pin['name'] for pin in self.client.get(self.map).context['pins']], ['Hill Farm'])

        # An existing record found through Locate on Map is saved the same way.
        branch = Branch.objects.create(farm=farm, name='Valley Branch', contact_number='09123456789',
                                       **{**FARM_ADDRESS, 'sitio': ''})
        with patch('core.farm_locations.requests.get') as request:
            request.return_value = Mock(status_code=200, json=Mock(return_value=[{**exact[0], 'name': branch.name}]))
            response = self.action(branch, 'locate')
        self.assertRedirects(response, self.map, fetch_redirect_response=False)
        branch.refresh_from_db()
        self.assertTrue(confirmed(branch))
        self.assertContains(self.client.get(self.map), 'Location found and saved for Valley Branch')

    def test_approximate_or_ambiguous_matches_still_need_the_owner(self):
        farm = create_farm(self.owner)
        Farm.objects.filter(pk=farm.pk).update(**FARM_ADDRESS)
        farm.refresh_from_db()
        town_only = {'lat': '9.8962', 'lon': '123.5783', 'display_name': 'Argao, Cebu, Philippines',
                     'address': {'town': 'Argao', 'state': 'Cebu', 'country_code': 'ph'}}
        other_barangay = {**town_only, 'address': {'village': 'Talaga', 'town': 'Argao', 'state': 'Cebu', 'country_code': 'ph'}}
        locality = {**town_only, 'addresstype': 'village',
                    'address': {'village': 'Poblacion', 'town': 'Argao', 'state': 'Cebu', 'country_code': 'ph'}}
        property_match = {**locality, 'name': farm.name, 'addresstype': 'farm'}
        different_sitio = {**property_match, 'address': {**locality['address'], 'hamlet': 'Lower Hill'}}
        similar_barangay = {**property_match, 'address': {**locality['address'], 'village': 'Poblacion Norte',
                                                          'hamlet': 'Upper Hill'}}
        for results in ([town_only], [other_barangay], [locality], [property_match], [different_sitio],
                        [similar_barangay], [locality, town_only], MATCHES[:1]):
            with self.subTest(results=results):
                Farm.objects.filter(pk=farm.pk).update(location_suggestions={}, latitude=None, longitude=None,
                                                       confirmed_location_address='')
                with patch('core.farm_locations.requests.get') as request:
                    request.return_value = Mock(status_code=200, json=Mock(return_value=results))
                    page = self.client.get(self.action(farm, 'locate').url)
                farm.refresh_from_db()
                self.assertFalse(confirmed(farm))
                self.assertIsNone(farm.latitude)
                self.assertContains(page, 'These matches can be approximate' if farm.location_suggestions['matches']
                                    else 'No reliable match for the saved address')
                self.assertEqual(bool(farm.location_suggestions['matches']), results[0] not in [
                    town_only, other_barangay, similar_barangay,
                ])

    def test_legacy_automatic_pin_remains_available_for_review_and_manual_confirmation(self):
        farm = create_farm(self.owner)
        farm.latitude = Decimal('9.881342')
        farm.longitude = Decimal('123.601403')
        farm.confirmed_location_address = address_key(farm)
        farm.location_suggestions = {'address_key': address_key(farm), 'status': 'auto_confirmed'}
        farm.save()
        self.assertEqual(self.client.get(self.map).context['pins'], [])
        with patch('core.farm_locations.requests.get', side_effect=requests.Timeout):
            page = self.client.get(self.action(farm, 'locate').url)
        self.assertContains(page, 'The previous lookup returned an unverified location.')
        farm.refresh_from_db()
        self.assertFalse(confirmed(farm))
        self.assertEqual(farm.latitude, Decimal('9.881342'))
        self.assertRedirects(self.save_pin(farm), self.map)
        farm.refresh_from_db()
        self.assertTrue(confirmed(farm))

    def test_missing_provider_and_non_philippine_or_invalid_matches(self):
        with self.settings(FARM_GEOCODER_URL=''):
            self.assertEqual(geocode('Cebu, Philippines')['status'], 'unavailable')
        with patch('core.farm_locations.requests.get') as request:
            request.return_value = Mock(status_code=200, json=Mock(return_value=[
                {'lat': 'NaN', 'lon': '123.6'}, {'lat': '10', 'lon': '190'},
                {'lat': '10', 'lon': '123.6', 'address': {'country_code': 'us'}},
            ]))
            self.assertEqual(geocode('Cebu, Philippines')['status'], 'no_match')

    @override_settings(GOOGLE_MAPS_GEOCODING_API_KEY='server-test-key', GOOGLE_MAPS_BROWSER_API_KEY='browser-test-key')
    @patch('core.farm_locations.requests.get')
    def test_google_exact_approximate_confirmation_and_failure(self, request):
        farm = create_farm(self.owner)
        branch = Branch.objects.create(farm=farm, name='Google test branch', **FARM_ADDRESS)
        locator = reverse('update_farm_location', args=['branch', branch.pk])
        result = {
            'place_id': 'google-test-place', 'geometry': {'location_type': 'ROOFTOP', 'location': {'lat': 10, 'lng': 123}},
            'address_components': [
                {'long_name': value, 'types': [component_type]}
                for value, component_type in zip(FARM_ADDRESS.values(), (
                    'administrative_area_level_2', 'locality', 'sublocality_level_1', 'route',
                ))
            ]
                + [{'types': ['country'], 'short_name': 'PH', 'long_name': 'Philippines'}],
        }

        def locate(payload):
            request.return_value = Mock(status_code=200, json=Mock(return_value=payload))
            return self.client.post(locator, {'action': 'locate', 'automatic': '1'}, HTTP_ACCEPT='application/json').json()['entry']

        entries = self.client.get(self.map, HTTP_ACCEPT='application/json').json()['entries']
        self.assertTrue(next(entry for entry in entries if entry['key'] == f'branch-{branch.pk}')['auto_lookup'])
        entry = locate({'status': 'OK', 'results': [result]})
        self.assertTrue(entry['confirmed'])
        self.assertEqual(entry['place_id'], result['place_id'])
        self.assertIsNone(entry['latitude'])
        self.assertEqual(request.call_args.args[0], 'https://maps.googleapis.com/maps/api/geocode/json')
        self.assertEqual(request.call_args.kwargs['params']['components'], 'country:PH')
        page = self.client.get(self.map)
        self.assertContains(page, 'browser-test-key')
        self.assertNotContains(page, 'server-test-key')
        for status, matches in (('OK', [{**result, 'partial_match': True}]), ('ZERO_RESULTS', []), ('REQUEST_DENIED', [])):
            Branch.objects.filter(pk=branch.pk).update(location_suggestions={}, confirmed_location_address='')
            entry = locate({'status': status, 'results': matches})
            self.assertFalse(entry['confirmed'])
            self.assertFalse(entry['auto_lookup'])
            if matches:
                self.assertEqual(entry['match'], {'place_id': result['place_id']})
                response = self.client.post(locator, {'action': 'confirm', 'address_key': entry['address_key'],
                    'place_id': result['place_id']}, HTTP_ACCEPT='application/json')
                self.assertTrue(response.json()['entry']['confirmed'])
            else:
                self.assertIn(entry['lookup']['status'], ('no_match', 'unavailable'))
                self.assertIsNone(entry['match'])
                attempts = request.call_count
                locate({'status': status})
                self.assertEqual(request.call_count, attempts)
        branch.refresh_from_db()
        self.assertEqual(branch.sitio, FARM_ADDRESS['sitio'])
        self.assertIsNone(branch.latitude)

    @override_settings(GOOGLE_MAPS_GEOCODING_API_KEY='server-test-key', GOOGLE_MAPS_BROWSER_API_KEY='browser-test-key')
    @patch('core.farm_locations.requests.get')
    def test_google_retries_at_the_saved_barangay_when_full_address_returns_another_barangay(self, request):
        farm = create_farm(self.owner)
        Branch.objects.create(farm=farm, name='Paknaan branch', province='Cebu', city='Mandaue',
                              barangay='Paknaan', sitio='Test zone')
        branch = farm.branches.get()
        components = [
            {'types': ['country'], 'short_name': 'PH', 'long_name': 'Philippines'},
            {'types': ['administrative_area_level_2'], 'long_name': 'Cebu'},
            {'types': ['locality'], 'long_name': 'Mandaue City'},
        ]
        request.side_effect = [
            Mock(status_code=200, json=Mock(return_value={'status': 'OK', 'results': [{
                'place_id': place_id,
                'address_components': components + [{'types': ['sublocality_level_1'], 'long_name': barangay}],
            }]}))
            for place_id, barangay in (('wrong-barangay', 'Looc'), ('saved-barangay', 'Pakna-an'))
        ]
        self.action(branch, 'locate')
        branch.refresh_from_db()
        self.assertFalse(confirmed(branch))
        self.assertEqual(branch.location_suggestions['matches'], [{'place_id': 'saved-barangay'}])
        self.assertEqual(
            [call.kwargs['params']['address'] for call in request.call_args_list],
            ['Test zone, Paknaan, Mandaue, Cebu, Philippines', 'Paknaan, Mandaue, Cebu, Philippines'],
        )

    @override_settings(FARM_GEOCODER_URL='', FARM_PUBLIC_PLACE_LOOKUP=True)
    @patch('core.farm_locations.barangay_boundary_point', return_value=None)
    @patch('core.farm_locations.public_place_results')
    def test_cached_wrong_barangay_pin_is_hidden_and_not_replaced_by_city_center(self, lookup, _point):
        farm = create_farm(self.owner)
        Farm.objects.filter(pk=farm.pk).update(province='Cebu', city='Mandaue', barangay='Paknaan', sitio='Test zone')
        farm.refresh_from_db()
        farm.location_suggestions = {
            'address_key': address_key(farm), 'status': 'suggested', 'source': 'public_places',
            'matches': [{'latitude': '10.333330', 'longitude': '123.950000', 'label': 'Mandaue, Cebu, Philippines'}],
        }
        farm.save(update_fields=['location_suggestions'])
        lookup.return_value = [
            {'name': 'Paknaan', 'country_code': 'PH', 'admin2': 'Cebu', 'admin3': 'Mandaue',
             'latitude': 10.33333, 'longitude': 123.95},
            {'name': 'Looc', 'country_code': 'PH', 'admin2': 'Cebu', 'admin3': 'Mandaue',
             'latitude': 10.32345, 'longitude': 123.94456},
            {'name': 'Mandaue', 'country_code': 'PH', 'admin2': 'Cebu',
             'latitude': 10.31844, 'longitude': 123.95112},
        ]
        page = self.client.get(self.map)
        self.assertEqual(page.context['pins'], [])
        self.assertTrue(page.context['entries'][0]['auto_lookup'])
        page = self.client.get(self.action(farm, 'locate').url)
        self.assertContains(page, 'No reliable match for the saved address')
        self.assertEqual(page.context['pins'], [])
        lookup.assert_called_once_with('paknaan')

    @override_settings(FARM_GEOCODER_URL='', FARM_PUBLIC_PLACE_LOOKUP=True)
    @patch('core.farm_locations.barangay_data')
    @patch('core.farm_locations.public_place_results')
    def test_automatic_lookup_replaces_coarse_paknaan_pin_with_barangay_boundary_point(self, lookup, data):
        farm = create_farm(self.owner)
        Farm.objects.filter(pk=farm.pk).update(province='Cebu', city='Mandaue', barangay='Paknaan', sitio='Test zone')
        farm.refresh_from_db()
        farm.location_suggestions = {'address_key': address_key(farm), 'version': 2,
                                     'status': 'no_match', 'matches': []}
        farm.save(update_fields=['location_suggestions'])
        lookup.return_value = [{'name': 'Paknaan', 'country_code': 'PH', 'admin2': 'Cebu', 'admin3': 'Mandaue',
                                'latitude': 10.33333, 'longitude': 123.95}]
        files = {
            'index': {'regions': [{
                'provinces': [{'name': 'Cebu', 'code': '0702200000'}],
                'independent': [{'name': 'City of Mandaue', 'code': '0731300000'}],
            }]},
            'areas/0702200000': {'cities': []},
            'areas/0731300000': {'cities': [{
                'name': 'City of Mandaue',
                'barangays': [['0731300020', 'Pakna-an'], ['0731300016', 'Looc']],
            }]},
            'points/0731300000': {'b': {'0731300020': [10.3447, 123.9608], '0731300016': [10.32, 123.95]}},
        }
        data.side_effect = files.__getitem__
        page = self.client.get(self.map)
        self.assertTrue(page.context['entries'][0]['auto_lookup'])
        response = self.client.post(
            reverse('update_farm_location', args=['farm', farm.pk]),
            {'action': 'locate', 'automatic': '1'}, HTTP_ACCEPT='application/json',
        )
        entry = response.json()['entry']
        self.assertEqual(entry['lookup']['source'], 'barangay_boundaries')
        self.assertEqual((entry['match']['latitude'], entry['match']['longitude']), ('10.3447', '123.9608'))
        self.assertFalse(entry['confirmed'])
        editor = self.client.get(self.map, {'edit': entry['key']})
        self.assertContains(editor, 'The pin marks the saved barangay.')
        self.assertEqual(self.client.get(self.map).context['pins'][0]['longitude'], '123.9608')

    @override_settings(FARM_GEOCODER_URL='', FARM_PUBLIC_PLACE_LOOKUP=True)
    @patch('core.farm_locations.barangay_data')
    @patch('core.farm_locations.public_place_results')
    def test_branch_save_and_retry_can_use_boundaries_without_geonames_results(self, lookup, data):
        farm = create_farm(self.owner)
        files = {
            'index': {'regions': [{'provinces': [{'name': 'Cebu', 'code': '0702200000'}], 'independent': []}]},
            'areas/0702200000': {'cities': [{'name': 'Argao', 'barangays': [['0702205035', 'Poblacion']]}]},
            'points/0702200000': {'b': {'0702205035': [9.881342, 123.601403]}},
        }
        data.side_effect = files.__getitem__
        lookup.return_value = []
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(self.farms, {
                'branch_name': 'Boundary Branch', 'contact_number': '09123456789',
                'status': 'active', **FARM_ADDRESS,
            }, HTTP_ACCEPT='application/json')
        self.assertEqual(response.status_code, 200)
        branch = farm.branches.get()
        self.assertEqual(branch.location_suggestions['source'], 'barangay_boundaries')
        self.assertEqual(self.client.get(self.map).context['pins'][0]['latitude'], '9.881342')

        branch.location_suggestions = {**branch.location_suggestions, 'status': 'no_match', 'matches': []}
        branch.save(update_fields=['location_suggestions'])
        lookup.return_value = None
        response = self.client.post(
            reverse('update_farm_location', args=['branch', branch.pk]),
            {'action': 'locate'}, HTTP_ACCEPT='application/json',
        )
        entry = response.json()['entry']
        self.assertEqual(entry['lookup']['source'], 'barangay_boundaries')
        self.assertEqual(entry['match']['longitude'], '123.601403')
        self.assertFalse(entry['confirmed'])

    @override_settings(FARM_GEOCODER_URL='', FARM_PUBLIC_PLACE_LOOKUP=True)
    @patch('core.farm_locations.requests.get')
    def test_saved_address_shows_approximate_pin_without_provider_credentials(self, request):
        cache.clear()
        self.addCleanup(cache.clear)
        request.return_value = Mock(status_code=200, json=Mock(return_value={'results': [{
            'name': 'Paknaan', 'country_code': 'PH', 'admin2': 'Province of Cebu',
            'admin3': 'Mandaue City', 'latitude': 10.34955, 'longitude': 123.95872,
        }]}))
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(self.farms, {
                'farm_name': 'Private Farm Name', 'established_date': date(2000, 1, 1),
                'contact_email': 'owner@example.invalid', 'contact_phone': '09123456789',
                'province': 'Cebu', 'city': 'Mandaue', 'barangay': 'Paknaan', 'sitio': 'Private Street Number',
            })
        farm = Farm.objects.get(owner=self.owner)
        self.assertFalse(confirmed(farm))
        self.assertEqual(request.call_args.kwargs['params']['name'], 'paknaan')
        self.assertEqual(request.call_count, 1)
        page = self.client.get(self.map)
        self.assertEqual(page.context['pins'][0]['latitude'], '10.349550')
        self.assertIn('review', page.context['pins'][0])
        self.assertContains(page, 'Suggested location')
        self.assertContains(page, 'https://www.google.com/maps/search/?api=1')
        editor = self.client.get(self.action(farm, 'locate').url)
        self.assertContains(editor, 'The pin shows the approximate area.')
        self.assertContains(editor, 'type="hidden" name="latitude"')
        self.assertNotContains(editor, '>Latitude</label>')
        self.assertEqual(request.call_count, 1)


@unittest.skipUnless(importlib.util.find_spec('playwright'), 'Desktop Playwright is not installed')
@override_settings(FARM_MAP_TILE_URL='https://tiles.example.invalid/{z}/{x}/{y}.png',
                   FARM_GEOCODER_URL='', FARM_PUBLIC_PLACE_LOOKUP=False)
class FarmLocationBrowserTests(StaticLiveServerTestCase):
    @override_settings(FARM_GEOCODER_URL='https://provider.example.invalid/search')
    def test_address_saves_update_two_pins_without_reloading_the_map(self):
        from threading import Event
        from playwright.sync_api import Error, expect, sync_playwright

        owner = get_user_model().objects.create_user('live-map-owner')
        farm = create_farm(owner)
        self.client.force_login(owner)
        release_lookup = Event()
        tile = Path(__file__).parents[1] / 'static/vendor/leaflet/images/layers.png'

        def lookup(address):
            if 'First Site' in address:
                release_lookup.wait(8)
            if 'Missing Site' in address or address.startswith('Original address'):
                return {'status': 'no_match', 'matches': []}
            site = address.split(',')[0]
            name = 'Second Branch' if site == 'Second Site' else 'First Branch'
            latitude = {'First Site': '10.000000', 'Second Site': '10.100000',
                        'Moved Site': '10.200000', 'Approximate Site': '10.250000'}[site]
            return {'status': 'suggested', 'matches': [{
                'latitude': latitude, 'longitude': '123.700000', 'label': address,
                'name': name, 'address_type': 'locality' if site == 'Approximate Site' else 'farm',
                'places': [site, FARM_ADDRESS['barangay'], FARM_ADDRESS['city'], FARM_ADDRESS['province']],
                'localities': [FARM_ADDRESS['barangay']],
            }]}

        with patch('core.farm_locations.geocode', side_effect=lookup), sync_playwright() as playwright:
            try:
                browser = playwright.chromium.launch(channel='chrome', headless=True)
            except Error as error:
                raise unittest.SkipTest(str(error))
            try:
                context = browser.new_context()
                context.add_cookies([{'name': 'sessionid', 'value': self.client.cookies['sessionid'].value,
                                      'url': self.live_server_url}])
                context.route('https://tiles.example.invalid/**', lambda route: route.fulfill(path=tile))
                source = tile.parents[1].joinpath('leaflet.js').read_text(encoding='utf-8')
                context.route('**/static/vendor/leaflet/leaflet.js', lambda route: route.fulfill(
                    content_type='text/javascript', body=source + '\nL.Map.addInitHook(function () { window.testFarmMap = this; });'))
                map_page = context.new_page()
                map_page.goto(self.live_server_url + reverse('farm_locations'))
                map_page.evaluate('window.originalMapDocument = true')
                farms_page = context.new_page()
                farms_page.goto(self.live_server_url + reverse('farm_branches'))
                status = farms_page.locator('#farmLookupStatus')

                def save(name, site, *, edit=False):
                    button = 'Edit ' + name if edit else 'Add Branch'
                    farms_page.get_by_role('button', name=button, exact=True).first.click()
                    modal = farms_page.locator('.modal.show')
                    if not edit:
                        modal.get_by_label('Branch Name', exact=True).fill(name)
                        modal.get_by_label('Contact Number', exact=True).fill('09123456789')
                    for label, value in (('Province', FARM_ADDRESS['province']), ('City or municipality', FARM_ADDRESS['city']),
                                         ('Barangay', FARM_ADDRESS['barangay']), ('Sitio / Barrio', site)):
                        modal.get_by_label(label, exact=True).fill(value)
                    modal.get_by_role('button', name='Save Changes' if edit else 'Add Branch', exact=True).click()
                    farms_page.locator('.sp-popup-ok').click()

                def marker(name):
                    return map_page.locator(f'.farm-map-marker[aria-label="{name}"]')

                save('First Branch', 'First Site')
                expect(status).to_have_text('Locating address…')
                release_lookup.set()
                expect(marker('First Branch')).to_have_count(1)
                save('Second Branch', 'Second Site')
                expect(marker('Second Branch')).to_have_count(1)
                map_page.evaluate(
                    "() => { window.otherPin = Object.values(testFarmMap._layers).find(layer => layer.options?.title === 'Second Branch'); }")
                save('First Branch', 'Moved Site', edit=True)
                map_page.wait_for_function(
                    "() => Object.values(testFarmMap._layers).some(layer => layer.options?.title === 'First Branch' && layer.getLatLng().lat === 10.2)")
                self.assertTrue(map_page.evaluate(
                    "() => Object.values(testFarmMap._layers).includes(window.otherPin) && otherPin.getLatLng().lat === 10.1"))
                expect(map_page.locator('.farm-map-marker')).to_have_count(2)
                map_page.get_by_role('button', name='Show All Locations').click()
                map_page.wait_for_function(
                    "() => testFarmMap.getBounds().contains([10.2, 123.7]) && testFarmMap.getBounds().contains([10.1, 123.7])")

                save('First Branch', 'Approximate Site', edit=True)
                row = map_page.locator('[data-location-entry]').filter(has_text='First Branch')
                row.get_by_role('link', name='Confirm location').click()
                expect(map_page.locator('#farmPinForm')).to_be_visible()
                expect(map_page.locator('.farm-map-pin-draft')).to_have_count(1)
                map_page.locator('#farmLocationMap').click(position={'x': 145, 'y': 145})
                expect(map_page.locator('#farmPinForm [name=latitude]')).not_to_have_value('10.250000')
                map_page.get_by_role('button', name='Confirm Location').click()
                expect(marker('First Branch').locator('.farm-map-pin-draft')).to_have_count(0)
                expect(row.get_by_role('link', name='Move Pin')).to_be_visible()

                save('First Branch', 'Missing Site', edit=True)
                expect(row.get_by_role('status')).to_have_text('Pin not placed')
                expect(row.get_by_role('button', name='Retry')).to_be_visible()
                expect(row.get_by_role('link', name='Place pin manually')).to_be_visible()
                expect(marker('Second Branch')).to_have_count(1)
                expect(marker('First Branch')).to_have_count(0)
                row.get_by_role('button', name='Retry').click()
                expect(map_page.get_by_text('No reliable match for the saved address', exact=False)).to_be_visible()
                expect(map_page.locator('#farmPinForm [name=latitude]')).to_have_value('')
                expect(map_page.get_by_role('button', name='Confirm Location')).to_be_disabled()
                map_page.get_by_role('link', name='Cancel', exact=True).click()
                row.get_by_role('link', name='Place pin manually').click()
                expect(map_page.locator('#farmPinForm')).to_be_visible()
                self.assertTrue(map_page.evaluate('window.originalMapDocument'))
            finally:
                release_lookup.set()
                browser.close()
        self.assertEqual(farm.branches.get(name='First Branch').sitio, 'Missing Site')

    def test_desktop_and_mobile_map_controls_and_pin_workflow(self):
        from playwright.sync_api import Error, expect, sync_playwright

        owner = get_user_model().objects.create_user('browser-map-owner')
        farm = create_farm(owner)
        branch = Branch.objects.create(farm=farm, name='Unset Branch', **FARM_ADDRESS)
        farm.latitude, farm.longitude = Decimal('9.881342'), Decimal('123.601403')
        farm.confirmed_location_address = address_key(farm)
        farm.save()
        self.client.force_login(owner)
        tile = Path(__file__).parents[1] / 'static/vendor/leaflet/images/layers.png'

        def open_map(page):
            page.context.add_cookies([{'name': 'sessionid', 'value': self.client.cookies['sessionid'].value,
                                       'url': self.live_server_url}])
            page.route('https://tiles.example.invalid/**', lambda route: route.fulfill(path=tile))
            page.route('**/static/vendor/leaflet/leaflet.js', lambda route: route.fulfill(
                content_type='text/javascript',
                body=tile.parents[1].joinpath('leaflet.js').read_text(encoding='utf-8')
                + '\nL.Map.addInitHook(function () { window.testFarmMap = this; });',
            ))
            page.goto(self.live_server_url + reverse('farm_locations'), wait_until='domcontentloaded')
            expect(page.get_by_role('heading', name='Farm Locations')).to_be_visible()
            expect(page.locator('#farmLocationMap')).to_be_visible()

        def wait_for_zoom(page, zoom):
            page.wait_for_function(
                'zoom => window.testFarmMap?.getZoom() === zoom && !window.testFarmMap._animatingZoom',
                arg=zoom, timeout=8000,
            )

        with sync_playwright() as playwright:
            try:
                browser = playwright.chromium.launch(channel='chrome', headless=True)
            except Error as error:
                raise unittest.SkipTest(str(error))
            try:
                desktop = browser.new_page(viewport={'width': 1280, 'height': 900})
                errors = []
                desktop.on('pageerror', lambda error: errors.append(str(error)))
                open_map(desktop)
                wait_for_zoom(desktop, 16)
                desktop.get_by_role('button', name='Zoom in').click()
                wait_for_zoom(desktop, 17)
                desktop.get_by_role('button', name='Zoom out').click()
                wait_for_zoom(desktop, 16)
                desktop.locator('#farmLocationMap').hover()
                desktop.mouse.wheel(0, -240)
                desktop.wait_for_function('window.testFarmMap.getZoom() > 16 && !window.testFarmMap._animatingZoom',
                                          timeout=8000)
                center = desktop.evaluate('window.testFarmMap.getCenter().lat')
                bounds = desktop.locator('#farmLocationMap').bounding_box()
                desktop.mouse.move(bounds['x'] + 110, bounds['y'] + 110)
                desktop.mouse.down()
                desktop.mouse.move(bounds['x'] + 160, bounds['y'] + 160, steps=6)
                desktop.mouse.up()
                desktop.wait_for_function('lat => window.testFarmMap.getCenter().lat !== lat', arg=center, timeout=8000)
                desktop.get_by_role('button', name='Show Pin').click()
                expect(desktop.locator('.leaflet-popup')).to_contain_text('Original address, Philippines')
                desktop.locator('.leaflet-popup').get_by_role('link', name='View Details').click()
                expect(desktop.locator('#farmDetails')).to_be_visible()
                desktop.goto(self.live_server_url + reverse('farm_locations'), wait_until='domcontentloaded')
                desktop.get_by_role('button', name='Locate on Map').click()
                expect(desktop.get_by_text('Address lookup is unavailable.', exact=False)).to_be_visible()
                desktop.locator('#farmLocationMap').click(position={'x': 170, 'y': 180})
                latitude = desktop.locator('#farmPinForm input[type=hidden][name=latitude]')
                expect(latitude).not_to_have_value('')
                previous = latitude.input_value()
                draft = desktop.locator('.farm-map-pin-draft')
                box = draft.bounding_box()
                desktop.mouse.move(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
                desktop.mouse.down()
                desktop.mouse.move(box['x'] + box['width'] / 2 + 25, box['y'] + box['height'] / 2 + 25, steps=5)
                desktop.mouse.up()
                expect(latitude).not_to_have_value(previous)
                with desktop.expect_response(lambda response: response.request.method == 'POST') as saved:
                    desktop.get_by_role('button', name='Confirm Location').click()
                self.assertEqual(saved.value.status, 200, saved.value.text())
                expect(desktop.locator('.farm-map-pin:not(.farm-map-pin-draft)')).to_have_count(2)
                self.assertEqual(errors, [])

                mobile = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
                open_map(mobile)
                map_area = mobile.locator('#farmLocationMap')
                self.assertGreater(mobile.locator('.farm-location-list').bounding_box()['y'], map_area.bounding_box()['y'])
                mobile.get_by_role('button', name='Show Pin').first.tap()
                wait_for_zoom(mobile, 16)
                map_area.locator('.leaflet-popup-close-button').tap()
                mobile.get_by_role('button', name='Zoom in').tap()
                wait_for_zoom(mobile, 17)
                mobile.get_by_role('button', name='Zoom out').tap()
                wait_for_zoom(mobile, 16)
                bounds = map_area.bounding_box()
                gesture = mobile.context.new_cdp_session(mobile)
                gesture.send('Input.synthesizePinchGesture', {
                    'x': int(bounds['x'] + bounds['width'] / 2),
                    'y': int(bounds['y'] + bounds['height'] / 2),
                    'scaleFactor': 2.5, 'gestureSourceType': 'touch', 'relativeSpeed': 250,
                })
                mobile.wait_for_function('window.testFarmMap.getZoom() > 16', timeout=8000)

                offline = browser.new_page()
                open_map(offline)
                offline.route('https://tiles.example.invalid/**', lambda route: route.abort())
                offline.reload(wait_until='domcontentloaded')
                expect(offline.get_by_text('Some map tiles are unavailable.', exact=False)).to_be_visible()
                expect(offline.get_by_text('Unset Branch', exact=True)).to_be_visible()
                offline.get_by_role('link', name='Move Pin').last.click()
                expect(offline.locator('#farmPinForm input[type=hidden][name=latitude]')).not_to_have_value('')
                expect(offline.get_by_role('button', name='Confirm Location')).to_be_enabled()
            finally:
                browser.close()
        branch.refresh_from_db()
        self.assertTrue(confirmed(branch))
