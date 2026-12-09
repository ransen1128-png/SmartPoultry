from base64 import urlsafe_b64decode
from datetime import date, timedelta
from decimal import Decimal
from email import policy
from email.parser import BytesParser
from io import BytesIO
import json
import re
import shutil
import tempfile
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import RegistrationCode
from analytics.models import Prediction
from core.models import RoosterAgeEstimate, TransactionRecord, Farm, Branch
from expenses.models import Expense
from flocks.models import Flock
from inventory.models import Inventory, InventoryDistribution
from PIL import Image
from production.models import ProductionRecord, MortalityRecord
from core.forms import ProductionRecordForm
from reports.models import Report
from revenue.models import Revenue


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend', DEFAULT_FROM_EMAIL='verification@example.com')
class RegistrationTests(TestCase):
    def registration_details(self, email):
        return {
            'email': email, 'username': email.split('@')[0], 'first_name': 'New', 'last_name': 'Owner',
            'password': 'RegistrationTest123!', 'password2': 'RegistrationTest123!',
            'question_one': 'school_trip', 'answer_one': 'Private mountain trip',
            'question_two': 'stuffed_toy', 'answer_two': 'Purple toy dragon',
        }

    def test_registration_owns_verification_link_navigation(self):
        destination = reverse('resend_registration')
        self.assertContains(self.client.get(reverse('register')), f'href="{destination}"')
        self.assertNotContains(self.client.get(reverse('login')), f'href="{destination}"')

    @override_settings(
        EMAIL_BACKEND='core.email_backend.GmailEmailBackend',
        DEFAULT_FROM_EMAIL='SmartPoultry <admin@example.com>',
        GMAIL_OAUTH_CLIENT_ID='test-client',
        GMAIL_OAUTH_CLIENT_SECRET='test-secret',
        GMAIL_OAUTH_REFRESH_TOKEN='test-refresh',
        PASSWORD_RESET_BASE_URL='https://smartpoultry.example',
        PASSWORD_RESET_METHOD='email',
    )
    @patch('core.email_backend.urlopen')
    def test_registration_sends_verification_through_the_admin_gmail_account(self, opener):
        opener.return_value.__enter__.return_value.read.side_effect = [
            b'{"access_token":"test-access-token"}', b'{"id":"sent-message"}',
        ]
        response = self.client.post(reverse('register'), self.registration_details('gmail-test-owner@gmail.com'))
        self.assertRedirects(response, reverse('register_code'))
        token_request, send_request = (call.args[0] for call in opener.call_args_list)
        self.assertEqual(token_request.full_url, 'https://oauth2.googleapis.com/token')
        self.assertEqual(parse_qs(token_request.data.decode())['grant_type'], ['refresh_token'])
        self.assertEqual(send_request.full_url, 'https://gmail.googleapis.com/gmail/v1/users/me/messages/send')
        self.assertEqual(send_request.get_header('Authorization'), 'Bearer test-access-token')
        mime = BytesParser(policy=policy.default).parsebytes(
            urlsafe_b64decode(json.loads(send_request.data)['raw']),
        )
        self.assertEqual(mime['From'].addresses[0].addr_spec, 'admin@example.com')
        self.assertEqual(mime['To'].addresses[0].addr_spec, 'gmail-test-owner@gmail.com')
        self.assertFalse(get_user_model().objects.filter(email='gmail-test-owner@gmail.com').exists())
        code = re.search(r'\b[0-9]{6}\b', mime.get_content())[0]
        self.assertRedirects(self.client.post(reverse('register_code'), {'code': code}), reverse('register_done'))

        users = get_user_model().objects
        pending = users.create_user(
            'gmail-pending', 'gmail-pending@example.com', 'Password123!',
            is_active=False, email_verification_pending=True,
        )
        owner = users.create_user('gmail-reset', 'gmail-reset@example.com', 'Password123!')
        for route, recipient, redirect_to, link_path in (
            ('resend_registration', pending, 'resend_registration', '/register/verify/'),
            ('forgot_password', owner, 'password_reset_done', '/reset-password/'),
        ):
            with self.subTest(flow=route):
                opener.reset_mock()
                opener.return_value.__enter__.return_value.read.side_effect = [
                    b'{"access_token":"test-access-token"}', b'{"id":"sent-message"}',
                ]
                self.assertRedirects(self.client.post(reverse(route), {'email': recipient.email}), reverse(redirect_to))
                sent = opener.call_args.args[0]
                mime = BytesParser(policy=policy.default).parsebytes(
                    urlsafe_b64decode(json.loads(sent.data)['raw']),
                )
                self.assertEqual(mime['To'].addresses[0].addr_spec, recipient.email)
                self.assertIn(f'https://smartpoultry.example{link_path}', mime.get_content())

    @override_settings(
        EMAIL_BACKEND='core.email_backend.GmailEmailBackend',
        GMAIL_OAUTH_CLIENT_ID='test-client',
        GMAIL_OAUTH_CLIENT_SECRET='test-secret',
        GMAIL_OAUTH_REFRESH_TOKEN='test-refresh',
    )
    @patch('core.email_backend.urlopen')
    def test_gmail_refreshes_after_rejection_and_reports_revoked_tokens_safely(self, opener):
        from core.email_backend import GMAIL_SEND_URL, GOOGLE_TOKEN_URL

        response = opener.return_value.__enter__.return_value
        response.read.side_effect = [b'{"access_token":"stale"}', b'{"access_token":"fresh"}', b'{"id":"sent"}']
        opener.side_effect = [
            opener.return_value,
            HTTPError(GMAIL_SEND_URL, 401, 'private provider message', {}, BytesIO()),
            opener.return_value,
            opener.return_value,
        ]
        self.assertRedirects(
            self.client.post(reverse('register'), self.registration_details('gmail-retry@gmail.com')),
            reverse('register_code'),
        )
        requests = [call.args[0] for call in opener.call_args_list]
        self.assertEqual([request.full_url for request in requests], [GOOGLE_TOKEN_URL, GMAIL_SEND_URL] * 2)
        self.assertEqual(requests[-1].get_header('Authorization'), 'Bearer fresh')

        opener.reset_mock()
        opener.side_effect = HTTPError(
            GOOGLE_TOKEN_URL, 400, 'private provider message', {},
            BytesIO(b'{"error":"invalid_grant","error_description":"private provider details"}'),
        )
        with self.assertLogs('core.email_backend', level='WARNING') as logs:
            result = self.client.post(reverse('register'), self.registration_details('gmail-revoked@gmail.com'))
        self.assertContains(result, 'The verification code could not be sent.')
        self.assertFalse(RegistrationCode.objects.filter(email='gmail-revoked@gmail.com').exists())
        self.assertEqual(opener.call_count, 1)
        self.assertIn('Reauthorize the sender.', logs.output[0])
        for secret in ('private provider', 'test-secret', 'test-refresh', 'gmail-revoked@gmail.com'):
            self.assertNotIn(secret, logs.output[0])

    def test_email_change_requires_confirmation_from_profile_and_api(self):
        user = get_user_model().objects.create_user('email-change', 'current@example.com', 'Password123!')
        self.client.force_login(user)
        self.assertRedirects(self.client.post(reverse('profile'), {
            'username': user.username, 'email': 'First@Example.com',
        }), reverse('profile'))
        first_link = urlsplit(mail.outbox[-1].body.split()[-1]).path
        url = reverse('user-detail', args=[user.pk])
        response = self.client.patch(url, {'email': 'Second@Example.com'}, content_type='application/json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['pending_email'], 'second@example.com')
        user.refresh_from_db()
        self.assertEqual(user.email, 'current@example.com')
        self.assertTrue(user.is_active)
        self.assertContains(self.client.post(first_link), 'already been used or replaced', status_code=400)
        second_link = urlsplit(mail.outbox[-1].body.split()[-1]).path
        self.assertEqual(self.client.get(second_link).status_code, 200)
        user.refresh_from_db()
        self.assertEqual(user.email, 'current@example.com')
        self.assertRedirects(self.client.post(second_link), reverse('profile'))
        self.assertContains(self.client.post(second_link), 'already been used or replaced', status_code=400)
        user.refresh_from_db()
        self.assertEqual(user.email, 'second@example.com')
        self.assertEqual(user.pending_email, '')
        self.assertIsNotNone(user.email_verified_at)
        self.client.logout()
        self.assertRedirects(self.client.post(reverse('login'), {
            'email': 'SECOND@example.com', 'password': 'Password123!',
        }), reverse('dashboard'))

    def test_case_insensitive_duplicate_email_blocked_in_profile_api_and_database(self):
        users = get_user_model().objects
        user = users.create_user('email-owner', 'owner@example.com')
        users.create_user('email-other', 'other@example.com')
        self.client.force_login(user)
        self.assertContains(self.client.post(reverse('profile'), {
            'username': user.username, 'email': 'OTHER@example.com',
        }), 'That email is already registered.')
        response = self.client.patch(reverse('user-detail', args=[user.pk]),
                                     {'email': 'OTHER@example.com'}, content_type='application/json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('already registered', response.json()['email'][0])
        with self.assertRaises(IntegrityError), transaction.atomic():
            users.filter(pk=user.pk).update(email='OTHER@example.com')
        user.refresh_from_db()
        self.assertEqual(user.email, 'owner@example.com')
        self.assertEqual(user.pending_email, '')

    def test_verified_email_is_required_and_bound_to_the_new_account(self):
        email = 'new-owner@gmail.com'
        details = self.registration_details(email)
        self.assertRedirects(self.client.post(reverse('register_complete'), details), reverse('register'))
        self.assertContains(self.client.post(reverse('register'), {'email': email}), 'This field is required.')
        self.assertFalse(RegistrationCode.objects.exists())
        self.assertRedirects(self.client.post(reverse('register'), details), reverse('register_code'))
        self.assertFalse(get_user_model().objects.filter(email=email).exists())
        code = re.search(r'\b[0-9]{6}\b', mail.outbox[0].body)[0]
        draft = RegistrationCode.objects.get(email=email)
        self.assertNotEqual(code, draft.code_hash)
        for field in ('password', 'answer_one', 'answer_two'):
            self.assertNotIn(details[field], json.dumps(draft.registration_details))
        self.assertRedirects(Client().post(reverse('register_code'), {'code': code}), reverse('register'))
        self.assertRedirects(self.client.post(reverse('register_complete'), details), reverse('register'))
        created = self.client.post(reverse('register_code'), {
            'code': code, 'email': 'forged@gmail.com', 'username': 'forged-user',
        }, follow=True)
        self.assertRedirects(created, reverse('register_done'))
        self.assertContains(created, 'Account created')
        account = get_user_model().objects.get(username=details['username'])
        self.assertEqual((account.email, account.first_name, account.last_name), (email, 'New', 'Owner'))
        self.assertTrue(account.is_active)
        self.assertIsNotNone(account.email_verified_at)
        self.assertFalse(RegistrationCode.objects.filter(email=email).exists())
        self.assertRedirects(self.client.post(reverse('register_code'), {'code': code}), reverse('register'))
        self.assertRedirects(self.client.post(reverse('login'), {'email': email, 'password': details['password']}),
                             reverse('dashboard'))

    @patch('core.registration.randbelow', side_effect=[123456, 789012])
    def test_attempts_expiration_resending_and_old_code_rejection(self, _random):
        email = 'retry-owner@gmail.com'
        self.client.post(reverse('register'), self.registration_details(email))
        resend = reverse('register_resend_code')
        code_page = reverse('register_code')
        self.assertContains(self.client.post(resend), 'Please wait')
        self.assertEqual(len(mail.outbox), 1)
        for _ in range(5):
            self.client.post(code_page, {'code': '000000'})
        self.assertContains(self.client.post(code_page, {'code': '123456'}), 'Too many incorrect attempts')
        RegistrationCode.objects.filter(email=email).update(sent_at=timezone.now() - timedelta(minutes=6))
        self.assertContains(self.client.post(code_page, {'code': '123456'}), 'This code has expired')
        self.assertRedirects(self.client.post(resend), code_page)
        self.assertEqual(len(mail.outbox), 2)
        self.assertContains(self.client.post(code_page, {'code': '123456'}), 'Incorrect code')
        self.assertRedirects(self.client.post(code_page, {'code': '789012'}), reverse('register_done'))

    @patch('core.registration.randbelow', side_effect=[123456, 789012])
    def test_editing_email_requires_verifying_the_new_address(self, _random):
        register = reverse('register')
        verify = reverse('register_code')
        old_email = 'old-address@gmail.com'
        new_email = 'new-address@gmail.com'
        self.assertRedirects(self.client.post(register, self.registration_details(old_email)), verify)
        self.assertContains(self.client.get(register), old_email)
        self.assertRedirects(self.client.post(register, self.registration_details(new_email)), verify)
        self.assertContains(self.client.post(verify, {'code': '123456'}), 'Incorrect code')
        self.assertFalse(get_user_model().objects.filter(email__in=[old_email, new_email]).exists())
        self.assertRedirects(self.client.post(verify, {'code': '789012'}), reverse('register_done'))
        self.assertTrue(get_user_model().objects.filter(email=new_email).exists())
        self.assertFalse(get_user_model().objects.filter(email=old_email).exists())

    def test_invalid_duplicate_email_and_delivery_failure_stop_registration(self):
        url = reverse('register')
        email = 'used@gmail.com'
        get_user_model().objects.create_user(username='used-owner', email=email)
        self.assertContains(self.client.post(url, self.registration_details('owner@example.com')), 'Enter a valid Gmail address')
        self.assertContains(self.client.post(url, self.registration_details(email.upper())), 'already has a SmartPoultry account')
        with patch('core.registration.send_mail', return_value=0):
            response = self.client.post(url, self.registration_details('failed-mail@gmail.com'))
        self.assertContains(response, 'The verification code could not be sent.')
        self.assertFalse(RegistrationCode.objects.exists())
        self.assertFalse(get_user_model().objects.filter(email='failed-mail@gmail.com').exists())

    def test_expired_verification_link_can_be_resent(self):
        from core.email_verification import SALT
        from django.core import signing

        email = 'expired-verification@example.com'
        account = get_user_model().objects.create_user(
            'pending-mail-owner', email=email, is_active=False, email_verification_pending=True,
        )
        token = signing.dumps({'id': account.pk, 'email': email}, salt=SALT)
        with patch('core.email_verification.LINK_LIFETIME', -1):
            self.assertContains(self.client.get(reverse('verify_registration', args=[token])),
                                'verification link has expired', status_code=400)
        url = reverse('resend_registration')
        self.assertRedirects(self.client.post(url, {'email': email}), url)
        self.assertRedirects(self.client.post(url, {'email': email}), url)
        self.assertEqual(len(mail.outbox), 1)
        fresh_link = urlsplit(mail.outbox[0].body.split()[-1]).path
        self.assertRedirects(self.client.post(fresh_link), reverse('login'))
        account.refresh_from_db()
        self.assertTrue(account.is_active)


class BranchTrackingTests(TestCase):
    def test_records_reference_the_branch_they_came_from(self):
        user = get_user_model().objects.create_user(username='branch-owner', password='password123')
        farm = Farm.objects.create(
            owner=user,
            name='Branch Farm',
            location='Main City',
            established_date=date(2024, 1, 1),
            contact_email='owner@example.com',
            contact_phone='09123456789',
        )
        branch = Branch.objects.create(
            farm=farm,
            name='North Branch',
            location='North District',
            address='North Street',
            contact_number='09111111111',
            description='North branch',
        )
        flock = Flock.objects.create(
            user=user,
            branch=branch,
            flock_id='FLOCK-001',
            breed='layers',
            quantity=100,
            status='active',
        )

        production = ProductionRecord.objects.create(
            user=user,
            flock=flock,
            branch=branch,
            product_type='eggs',
            quantity=Decimal('30'),
            unit='eggs',
            date=date(2026, 7, 4),
        )
        mortality = MortalityRecord.objects.create(
            user=user,
            flock=flock,
            branch=branch,
            quantity=2,
            reason='disease',
            date=date(2026, 7, 5),
        )
        revenue = Revenue.objects.create(
            user=user,
            branch=branch,
            revenue_type='eggs',
            quantity=Decimal('12'),
            unit='tray',
            price_per_unit=Decimal('180'),
            date=date(2026, 7, 6),
        )
        expense = Expense.objects.create(
            user=user,
            branch=branch,
            expense_type='feed',
            description='Layer feed',
            amount=Decimal('1250.00'),
            date=date(2026, 7, 7),
            category='supplies',
        )

        self.assertEqual(flock.branch, branch)
        self.assertEqual(production.branch, branch)
        self.assertEqual(mortality.branch, branch)
        self.assertEqual(revenue.branch, branch)
        self.assertEqual(expense.branch, branch)

    def test_dashboard_filters_metrics_and_trends_by_branch_and_month(self):
        user = get_user_model().objects.create_user(username='dashboard-owner', password='password123')
        farm = Farm.objects.create(
            owner=user,
            name='Dashboard Farm',
            location='Main City',
            established_date=date(2024, 1, 1),
            contact_email='dashboard@example.com',
            contact_phone='09123456789',
        )
        north = Branch.objects.create(farm=farm, name='North Branch')
        south = Branch.objects.create(farm=farm, name='South Branch')
        north_flock = Flock.objects.create(
            user=user, branch=north, flock_id='NORTH-001', breed='layers', quantity=40, status='active',
        )
        Flock.objects.create(
            user=user, branch=south, flock_id='SOUTH-001', breed='layers', quantity=60, status='active',
        )
        Revenue.objects.create(
            user=user, branch=north, revenue_type='eggs', quantity=10, unit='tray',
            price_per_unit=20, date=date(2026, 6, 10),
        )
        Revenue.objects.create(
            user=user, branch=south, revenue_type='eggs', quantity=30, unit='tray',
            price_per_unit=30, date=date(2026, 6, 10),
        )
        Expense.objects.create(
            user=user, branch=north, expense_type='feed', description='North feed',
            amount=25, date=date(2026, 6, 11),
        )
        Expense.objects.create(
            user=user, branch=south, expense_type='feed', description='South feed',
            amount=100, date=date(2026, 6, 11),
        )
        ProductionRecord.objects.create(
            user=user, branch=north, flock=north_flock, product_type='eggs',
            quantity=11, unit='eggs', date=date(2026, 6, 12),
        )
        self.client.force_login(user)

        response = self.client.get(reverse('dashboard'), {'branch': north.pk, 'month': 6, 'year': 2026})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['selected_branch'], north)
        self.assertEqual(response.context['metrics']['revenue'], Decimal('200'))
        self.assertEqual(response.context['metrics']['expenses'], Decimal('25'))
        self.assertEqual(response.context['metrics']['feed_cost'], Decimal('25'))
        self.assertEqual(response.context['metrics']['total_birds'], 40)
        self.assertEqual(response.context['metrics']['production_total'], Decimal('11'))
        self.assertEqual(response.context['chart_data']['labels'][-1], 'Jun')
        self.assertEqual(response.context['chart_data']['revenue'][-1], 200.0)
        self.assertEqual(len(response.context['branch_summaries']), 1)
        self.assertEqual(response.context['branch_summaries'][0]['branch'], north)
        self.assertContains(response, 'Overview of North Branch performance')

        south_response = self.client.get(reverse('dashboard'), {'branch': south.pk, 'month': 6, 'year': 2026})
        self.assertEqual(south_response.context['metrics']['total_birds'], 60)
        self.assertEqual(south_response.context['metrics']['active_flocks'], 1)
        self.assertEqual(south_response.context['chart_data']['revenue'][-1], 900.0)
        self.assertEqual([row['branch'] for row in south_response.context['branch_summaries']], [south])

        all_response = self.client.get(reverse('dashboard'), {'branch': '', 'month': 6, 'year': 2026})
        self.assertIsNone(all_response.context['selected_branch'])
        self.assertEqual(all_response.context['metrics']['total_birds'], 100)
        self.assertEqual(all_response.context['metrics']['active_flocks'], 2)
        self.assertEqual(all_response.context['metrics']['revenue'], Decimal('1100'))
        self.assertEqual(all_response.context['metrics']['expenses'], Decimal('125'))
        self.assertEqual(all_response.context['chart_data']['revenue'][-1], 1100.0)
        self.assertEqual({row['branch'] for row in all_response.context['branch_summaries']}, {north, south})


class DashboardInventoryFeedCostTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='feed-dashboard-owner', password='password123')
        self.farm = Farm.objects.create(owner=self.user, name='Feed farm', location='Test',
            established_date=date(2026, 1, 1), contact_email='feed@example.com', contact_phone='123')
        self.branch = Branch.objects.create(farm=self.farm, name='Main')
        Flock.objects.create(user=self.user,branch=self.branch,flock_id='Ready',breed='other',quantity=10)
        self.client.force_login(self.user)

    def test_feed_purchase_appears_once_and_distribution_does_not_reduce_cost(self):
        added = self.client.post(reverse('inventory-list'), {
            'item_type': 'feed', 'name': 'Feed purchase', 'quantity': '100', 'unit': 'kg',
            'cost_per_unit': '50', 'date_added': '2026-11-12',
        })
        self.assertEqual(added.status_code, 201)
        item = Inventory.objects.get(pk=added.json()['id'])
        Expense.objects.create(user=self.user, branch=self.branch, expense_type='feed',
            description='Separate feed expense', amount=250, date=date(2026, 11, 12))
        Inventory.objects.create(user=self.user, item_type='medicine', name='Medicine', quantity=2,
            unit='bottle', cost_per_unit=100, date_added=date(2026, 11, 12))
        for distributed in (False, True):
            if distributed:
                distribution = self.client.post(reverse('inventory-distribution-list'), {
                    'inventory': item.pk, 'branch': self.branch.pk, 'quantity': '20', 'date': '2026-11-12',
                })
                self.assertEqual(distribution.status_code, 201)
            response = self.client.get(reverse('dashboard'), {'month': 11, 'year': 2026})
            self.assertEqual(response.context['metrics']['feed_cost'], Decimal('5250'))
            self.assertEqual(response.context['metrics']['inventory_feed_cost'], Decimal('4000') if distributed else Decimal('5000'))
            self.assertEqual(response.context['metrics']['expenses'], Decimal('5450'))
            self.assertEqual(response.context['unassigned_summary']['expense_total'],
                             Decimal('4200') if distributed else Decimal('5200'))
            self.assertContains(response, 'Unassigned farm activity')
            self.assertEqual(response.context['chart_data']['feed'][-1], 5250.)
            self.assertNotContains(response, 'in inventory feed purchases')
        item.refresh_from_db()
        self.assertEqual(item.total_value, Decimal('4000'))
        self.assertEqual(Expense.objects.filter(user=self.user, category='inventory', expense_type='feed').count(), 1)

    def test_branch_view_shows_farm_purchase_cost_without_misattributing_it(self):
        Inventory.objects.create(user=self.user, item_type='feed', name='Current feed', quantity=10,
            unit='kg', cost_per_unit=50, date_added=date(2026, 11, 12))
        Inventory.objects.create(user=self.user, item_type='feed', name='Old feed', quantity=100,
            unit='kg', cost_per_unit=50, date_added=date(2026, 10, 12))
        neighbor = get_user_model().objects.create_user(username='feed-dashboard-neighbor', password='password123')
        Inventory.objects.create(user=neighbor, item_type='feed', name='Private feed', quantity=100,
            unit='kg', cost_per_unit=50, date_added=date(2026, 11, 12))
        response = self.client.get(reverse('dashboard'), {'branch': self.branch.pk, 'month': 11, 'year': 2026})
        self.assertEqual(response.context['metrics']['feed_cost'], 0)
        self.assertEqual(response.context['metrics']['inventory_feed_cost'], Decimal('500'))
        self.assertIsNone(response.context['unassigned_summary'])
        self.assertContains(response, 'Undistributed feed cost:')
        self.assertContains(response, 'View farm-wide feed cost')
        self.assertContains(response, 'month=11&amp;year=2026')


class MortalityProductionDisplayTests(TestCase):
    def test_production_pagination_has_no_repeated_records(self):
        owner = get_user_model().objects.create_user('paged-production-owner')
        flock = Flock.objects.create(user=owner, flock_id='01', breed='layers', quantity=100)
        ProductionRecord.objects.bulk_create([
            ProductionRecord(user=owner, flock=flock, product_type='eggs', quantity=10, unit='eggs',
                             date=date(2026, 10, 1) - timedelta(days=index))
            for index in range(11)
        ])
        self.client.force_login(owner)
        url = reverse('production_records')
        filters = {'q': '01', 'branch': 'unassigned', 'product': 'eggs', 'sort': 'oldest'}
        first = self.client.get(url, filters)
        second = self.client.get(url, {**filters, 'page': 2})
        self.assertContains(first, 'q=01&amp;branch=unassigned&amp;product=eggs&amp;sort=oldest&amp;page=2')
        self.assertEqual(first.context['records'][0].date, date(2026, 9, 21))
        self.assertEqual(list(first.context['totals']), list(second.context['totals']))
        self.assertEqual(first.context['totals'][0]['available'], 110)
        self.assertContains(first, 'Next page')
        self.assertContains(second, 'Previous page')
        self.assertEqual((len(first.context['records']), len(second.context['records'])), (10, 1))
        self.assertNotIn(second.context['records'][0], first.context['records'])

    def test_mortality_records_after_the_first_page_are_accessible(self):
        owner = get_user_model().objects.create_user('paged-mortality-owner')
        flock = Flock.objects.create(user=owner, flock_id='01', breed='layers', quantity=100)
        MortalityRecord.objects.bulk_create([
            MortalityRecord(user=owner, flock=flock, quantity=1, date=date(2026, 10, 1))
            for _ in range(11)
        ])
        self.client.force_login(owner)
        first = self.client.get(reverse('mortality_records'))
        second = self.client.get(reverse('mortality_records'), {'page': 2})
        self.assertContains(first, 'Next page')
        self.assertEqual((len(first.context['records']), len(second.context['records'])), (10, 1))

    def test_mortality_rejects_overcount_and_pre_purchase_date(self):
        owner = get_user_model().objects.create_user('mortality-validation')
        farm = Farm.objects.create(owner=owner, name='Farm', established_date=date(2025, 1, 1))
        branch = Branch.objects.create(farm=farm, name='A')
        flock = Flock.objects.create(user=owner, branch=branch, flock_id='01', breed='layers',
                                     quantity=10, purchase_date=date(2025, 2, 1))
        self.client.force_login(owner)
        form_url = reverse('mortality_record_create')
        api_url = reverse('mortality-list')
        data = {'branch': branch.pk, 'flock': flock.pk, 'quantity': 10,
                'reason': 'disease', 'date': '2025-02-01'}
        for field, value, message in (
            ('quantity', 11, 'selected flock quantity (10)'),
            ('date', '2025-01-31', 'before the flock purchase date'),
        ):
            invalid = {**data, field: value}
            with self.subTest(field=field):
                form = self.client.post(form_url, invalid)
                self.assertContains(form, message)
                api = self.client.post(api_url, invalid)
                self.assertEqual(api.status_code, 400)
                self.assertIn(message, api.json()[field][0])
        flock.refresh_from_db()
        self.assertEqual(flock.quantity, 10)
        self.assertFalse(MortalityRecord.objects.filter(flock=flock).exists())
        self.assertEqual(self.client.post(api_url, data).status_code, 201)
        flock.refresh_from_db()
        self.assertEqual(flock.quantity, 0)
        record = MortalityRecord.objects.get(flock=flock)
        self.assertEqual(self.client.patch(reverse('mortality-detail', args=[record.pk]),
            {'quantity': 9}, content_type='application/json').status_code, 200)
        flock.refresh_from_db()
        self.assertEqual(flock.quantity, 1)

    def test_production_page_shows_flock_balance_after_mortality(self):
        user = get_user_model().objects.create_user(username='mortality-production', password='password123')
        flock = Flock.objects.create(
            user=user,
            flock_id='LAYERS-01',
            breed='layers',
            quantity=20,
            status='active',
        )
        ProductionRecord.objects.create(
            user=user,
            flock=flock,
            product_type='eggs',
            quantity=10,
            unit='eggs',
            date=date(2026, 10, 20),
        )
        MortalityRecord.objects.create(
            user=user,
            flock=flock,
            quantity=3,
            reason='disease',
            date=date(2026, 10, 21),
        )
        self.client.force_login(user)

        response = self.client.get(reverse('production_records'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Current Chicken Remaining')
        self.assertContains(response, '<td>17</td>', html=True)
        self.assertContains(response, '<td>10</td>', html=True)
        self.assertNotContains(response, '<th>Notes</th>', html=True)


class InventoryDistributionTests(TestCase):
    def test_distribution_records_branch_and_date_and_reduces_stock(self):
        user = get_user_model().objects.create_user(username='inventory-distributor', password='password123')
        farm = Farm.objects.create(
            owner=user,
            name='Distribution Farm',
            location='Main City',
            established_date=date(2024, 1, 1),
            contact_email='distribution@example.com',
            contact_phone='09123456789',
        )
        branch = Branch.objects.create(farm=farm, name='North Branch')
        # Distribution requires a live flock at the receiving branch (1c82784).
        Flock.objects.create(user=user, branch=branch, flock_id='F1', breed='layers', quantity=20)
        inventory = Inventory.objects.create(
            user=user,
            item_type='feed',
            name='Layer feed',
            quantity=Decimal('10.00'),
            unit='kg',
            cost_per_unit=Decimal('25.00'),
            date_added=date(2026, 10, 20),
        )
        self.client.force_login(user)
        endpoint = reverse('inventory-distribution-list')
        response = self.client.post(
            endpoint,
            {
                'inventory': inventory.pk,
                'branch': branch.pk,
                'quantity': '3.50',
                'date': '2026-10-20',
            },
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 201, response.content)
        inventory.refresh_from_db()
        distribution = InventoryDistribution.objects.get(inventory=inventory)
        self.assertEqual(inventory.quantity, Decimal('6.50'))
        self.assertEqual(inventory.total_value, Decimal('162.50'))
        self.assertEqual(distribution.branch, branch)
        self.assertEqual(distribution.date, date(2026, 10, 20))

        history_response = self.client.get(endpoint, {'inventory': inventory.pk})

        self.assertEqual(history_response.status_code, 200)
        self.assertEqual(history_response.data['results'][0]['branch_name'], 'North Branch')
        self.assertEqual(history_response.data['results'][0]['quantity'], '3.50')

    def test_distribution_cannot_exceed_available_stock(self):
        user = get_user_model().objects.create_user(username='inventory-limited', password='password123')
        farm = Farm.objects.create(
            owner=user,
            name='Limited Farm',
            location='Main City',
            established_date=date(2024, 1, 1),
            contact_email='limited@example.com',
            contact_phone='09123456789',
        )
        branch = Branch.objects.create(farm=farm, name='South Branch')
        inventory = Inventory.objects.create(
            user=user,
            item_type='feed',
            name='Starter feed',
            quantity=Decimal('2.00'),
            unit='kg',
            cost_per_unit=Decimal('20.00'),
        )
        self.client.force_login(user)

        response = self.client.post(
            reverse('inventory-distribution-list'),
            {
                'inventory': inventory.pk,
                'branch': branch.pk,
                'quantity': '3.00',
                'date': '2026-10-21',
            },
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 400)
        inventory.refresh_from_db()
        self.assertEqual(inventory.quantity, Decimal('2.00'))
        self.assertFalse(InventoryDistribution.objects.exists())


class InventoryPurchaseDateTests(TestCase):
    def test_inventory_page_displays_purchase_record_date(self):
        user = get_user_model().objects.create_user(username='inventory-date-viewer', password='password123')
        self.client.force_login(user)

        response = self.client.get(reverse('inventory'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Date Purchased/Recorded')
        self.assertContains(response, 'name="date_added"')

    def test_inventory_purchase_date_is_saved_and_used_for_purchase_expense(self):
        user = get_user_model().objects.create_user(username='inventory-date-owner', password='password123')
        self.client.force_login(user)

        response = self.client.post(
            reverse('inventory-list'),
            {
                'item_type': 'feed',
                'name': 'Dated feed',
                'date_added': '2026-10-12',
                'quantity': '4',
                'unit': 'bags',
                'cost_per_unit': '50.00',
            },
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 201, response.content)
        item = Inventory.objects.get(user=user, name='Dated feed')
        expense = Expense.objects.get(description='Inventory purchase: Dated feed')
        self.assertEqual(item.date_added, date(2026, 10, 12))
        self.assertEqual(expense.date, date(2026, 10, 12))


class ProductionProductTypeTests(TestCase):
    def test_product_type_matches_flock_breed(self):
        user = get_user_model().objects.create_user(username='production-owner', password='password123')
        layers = Flock.objects.create(
            user=user,
            flock_id='LAYERS-001',
            breed='layers',
            quantity=20,
            status='active',
        )
        broilers = Flock.objects.create(
            user=user,
            flock_id='BROILERS-001',
            breed='broilers',
            placement_date=date(2026,7,1),
            quantity=20,
            status='active',
        )

        layers_form = ProductionRecordForm({
            'flock': layers.pk,
            'product_type': 'eggs',
            'egg_size':'medium',
            'quantity': '10',
            'unit': 'eggs',
            'date': '2026-09-13',
        }, user=user)
        broilers_form = ProductionRecordForm({
            'flock': broilers.pk,
            'product_type': 'meat_ready',
            'quantity': '10',
            'unit': 'birds',
            'date': '2026-09-13',
        }, user=user)

        self.assertTrue(layers_form.is_valid(), layers_form.errors)
        self.assertTrue(broilers_form.is_valid(), broilers_form.errors)
        self.assertEqual([value for value, _ in layers_form.fields['product_type'].choices], ['eggs', 'meat_ready'])

    def test_production_form_only_accepts_flock_from_selected_branch(self):
        user = get_user_model().objects.create_user(username='production-branch-owner', password='password123')
        farm = Farm.objects.create(
            owner=user,
            name='Production Farm',
            location='Main City',
            established_date=date(2024, 1, 1),
            contact_email='production@example.com',
            contact_phone='09123456789',
        )
        north = Branch.objects.create(farm=farm, name='North Branch')
        south = Branch.objects.create(farm=farm, name='South Branch')
        north_flock = Flock.objects.create(
            user=user, branch=north, flock_id='01', breed='layers', quantity=50,
        )
        south_flock = Flock.objects.create(
            user=user, branch=south, flock_id='01', breed='layers', quantity=40,
        )
        form_data = {
            'branch': north.pk,
            'flock': south_flock.pk,
            'product_type': 'eggs',
            'quantity': 10,
            'unit': 'eggs',
            'date': '2026-10-21',
            'notes': '',
        }

        form = ProductionRecordForm(form_data, user=user)

        self.assertFalse(form.is_valid())
        self.assertIn('flock', form.errors)
        self.assertIn(f'data-branch-id="{north.pk}"', str(form['flock']))
        self.assertIn(f'data-branch-id="{south.pk}"', str(form['flock']))


class TransactionRecordTests(TestCase):
    def test_revenue_creates_transaction_record(self):
        revenue = Revenue.objects.create(
            revenue_type='eggs',
            quantity=Decimal('12'),
            unit='tray',
            price_per_unit=Decimal('180'),
            date=date(2026, 7, 4),
            notes='Morning sale',
        )

        transaction = TransactionRecord.objects.get(source_object_id=revenue.pk)

        self.assertEqual(transaction.transaction_type, 'income')
        self.assertEqual(transaction.action, 'created')
        self.assertEqual(transaction.amount, revenue.total_amount)
        self.assertEqual(transaction.transaction_date, revenue.date)

    def test_expense_creates_transaction_record(self):
        expense = Expense.objects.create(
            expense_type='feed',
            description='Layer feed',
            amount=Decimal('1250.00'),
            date=date(2026, 7, 4),
            category='supplies',
        )

        transaction = TransactionRecord.objects.get(source_object_id=expense.pk)

        self.assertEqual(transaction.transaction_type, 'expense')
        self.assertEqual(transaction.action, 'created')
        self.assertEqual(transaction.amount, expense.amount)
        self.assertEqual(transaction.description, expense.description)

    def test_inventory_create_creates_matching_expense(self):
        item = Inventory.objects.create(
            item_type='feed',
            name='Chicken Feeds',
            quantity=Decimal('10'),
            unit='kg',
            cost_per_unit=Decimal('125.00'),
        )

        expense = Expense.objects.get(description='Inventory purchase: Chicken Feeds')

        self.assertEqual(expense.expense_type, item.item_type)
        self.assertEqual(expense.amount, Decimal('1250.00'))
        self.assertEqual(expense.date, item.date_added)
        self.assertEqual(expense.category, 'inventory')

    def test_inventory_delete_deletes_matching_expense(self):
        item = Inventory.objects.create(
            item_type='other',
            name='Hen House',
            quantity=Decimal('1'),
            unit='units',
            cost_per_unit=Decimal('5000.00'),
        )
        expense = Expense.objects.get(description='Inventory purchase: Hen House')

        item.delete()

        self.assertFalse(Inventory.objects.filter(pk=item.pk).exists())
        self.assertFalse(Expense.objects.filter(pk=expense.pk).exists())

    def test_expense_create_does_not_create_inventory_item(self):
        Expense.objects.create(
            expense_type='feed',
            description='Manual feed expense',
            amount=Decimal('750.00'),
            date=date(2026, 7, 5),
            category='manual',
        )

        self.assertFalse(Inventory.objects.exists())


class RoosterAgeEstimatorTests(TestCase):
    eligible_dates = {'hatch_date': '2025-01-01', 'photo_date': '2025-11-01'}

    def test_missing_age_runtime_does_not_crash_upload(self):
        import builtins
        original_import=builtins.__import__
        def missing_runtime(name,*args,**kwargs):
            if name=='core.rooster_age_classifier':raise ModuleNotFoundError("No module named 'torch'")
            return original_import(name,*args,**kwargs)
        photo=BytesIO();Image.new('RGB',(256,256),'brown').save(photo,format='JPEG')
        for mode in ('age_only','full'):
            with self.subTest(mode=mode),patch('builtins.__import__',side_effect=missing_runtime):
                response=self.client.post(reverse('rooster_age_estimator'),{**self.eligible_dates,'analysis_mode':mode,'photos':[SimpleUploadedFile('photo.jpg',photo.getvalue(),content_type='image/jpeg')]})
            self.assertEqual(response.status_code,200)
            record=RoosterAgeEstimate.objects.filter(user=self.user).latest('pk')
            self.assertIsNone(record.analysis['age_prediction'])
            self.assertEqual(record.analysis['age_prediction_status'],'not_produced')
            self.assertContains(response,'Age estimation is temporarily unavailable on this server.')

    def setUp(self):
        self.detector_patch = patch('core.chicken_detection.load_detector', return_value=None)
        self.detector_patch.start()
        self.addCleanup(self.detector_patch.stop)
        self.anatomy_patch = patch('core.poultry_vision.load_vision_models', return_value=None)
        self.anatomy_patch.start()
        self.addCleanup(self.anatomy_patch.stop)
        self.media_root = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media_root)
        self.override.enable()
        self.user = get_user_model().objects.create_user(
            username='tester',
            password='password123',
        )
        self.client.force_login(self.user)

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.media_root, ignore_errors=True)

    def test_opening_estimator_does_not_import_heavy_model_runtimes(self):
        import builtins
        original_import = builtins.__import__

        def reject_model_import(name, *args, **kwargs):
            if name in ('core.rooster_age_classifier', 'torch', 'transformers', 'ultralytics'):
                raise AssertionError('Opening the estimator tried to load an ML runtime: ' + name)
            return original_import(name, *args, **kwargs)

        with patch('builtins.__import__', side_effect=reject_model_import):
            response = self.client.get(reverse('rooster_age_estimator'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Model availability is checked when you submit')
        self.assertContains(response, 'Example of a clear close-up')

    @patch('core.age_inference.model_is_ready', return_value=True)
    @patch('core.age_inference.predict_rooster_age')
    @patch('core.chicken_detection.detect_chicken', return_value={
        'status': 'detected', 'boxes': [{'xyxy': [10, 10, 200, 200], 'score': .9}],
        'message': 'Chicken detected.',
    })
    def test_blurry_image_requires_a_retake_before_age_inference(self, _subject, predict, _ready):
        from pathlib import Path
        from PIL import ImageFilter

        source = Path(__file__).resolve().parents[1] / 'static/images/spur-photo-example.jpg'
        stream = BytesIO()
        with Image.open(source) as image:
            image.filter(ImageFilter.GaussianBlur(8)).save(stream, format='JPEG')
        for mode in ('full', 'age_only'):
            with self.subTest(mode=mode):
                response = self.client.post(reverse('rooster_age_estimator'), {
                    **self.eligible_dates, 'analysis_mode': mode,
                    'photos': [SimpleUploadedFile('blurred.jpg', stream.getvalue(), content_type='image/jpeg')],
                })
                self.assertContains(response, 'This photo is too blurry or lacks detail')
                record = RoosterAgeEstimate.objects.latest('pk')
                self.assertTrue(record.analysis['image_quality']['retake_required'])
                self.assertIsNone(record.analysis['age_prediction'])
                self.assertContains(self.client.get(reverse('rooster_age_estimator'), {'estimate': record.pk}),
                                    'Choose another photo')
        predict.assert_not_called()

    @patch('core.age_inference.model_is_ready', return_value=False)
    @patch('core.poultry_vision.analyze_poultry', return_value={
        'status': 'completed', 'legs': [], 'spurs': [], 'masks': [], 'measurements': [],
        'message': 'Anatomy analysis completed.',
    })
    @patch('core.chicken_detection.detect_chicken', return_value={
        'status': 'detected', 'boxes': [{'xyxy': [10, 10, 200, 200], 'score': .9}],
        'message': 'Chicken detected.',
    })
    def test_full_analysis_prompts_for_a_clearer_view_when_no_spur_is_detected(self, _subject, _anatomy, _ready):
        from pathlib import Path

        source = Path(__file__).resolve().parents[1] / 'static/images/spur-photo-example.jpg'
        response = self.client.post(reverse('rooster_age_estimator'), {
            **self.eligible_dates,
            'photos': [SimpleUploadedFile('photo.jpg', source.read_bytes(), content_type='image/jpeg')],
        })
        self.assertContains(response, 'The full spur could not be seen clearly.')

    @patch('core.chicken_detection.detect_chicken', return_value={'status':'detected','boxes':[{'xyxy':[0,0,100,100],'score':.9}],'message':'Chicken detected.'})
    def test_quick_mode_verifies_subject_and_skips_outline_processing(self, subject):
        from pathlib import Path
        content=(Path(__file__).resolve().parents[2]/'spurs images/4months.jpg').read_bytes()
        full=self.client.post(reverse('rooster_age_estimator'),{**self.eligible_dates,'photos':[SimpleUploadedFile('full.jpg',content,content_type='image/jpeg')]})
        full_record=RoosterAgeEstimate.objects.get(pk=full.context['results'][0]['id'])
        with patch('core.poultry_vision.analyze_poultry',side_effect=AssertionError('Outline processing ran')):
            quick=self.client.post(reverse('rooster_age_estimator'),{**self.eligible_dates,'analysis_mode':'age_only','photos':[SimpleUploadedFile('quick.jpg',content,content_type='image/jpeg')]})
        record=RoosterAgeEstimate.objects.get(pk=quick.context['results'][0]['id'])
        self.assertEqual(record.analysis['age_prediction'],full_record.analysis['age_prediction'])
        self.assertTrue(record.analysis['subject_verification']['accepted'])
        self.assertEqual(record.analysis['anatomy']['status'],'not_run')
        self.assertContains(quick,'Subject verification is required')

    @patch('core.chicken_detection.detect_chicken', return_value={'status':'detected','boxes':[{'xyxy':[0,0,100,100],'score':.9}],'message':'Chicken detected.'})
    def test_single_finetuned_model_keeps_original_checkpoint_as_backup(self, subject):
        from pathlib import Path
        import hashlib
        from core.age_model_registry import candidate_entry
        if candidate_entry() is None:
            self.skipTest('Comparison weights are not installed')
        root = Path(__file__).resolve().parents[2]
        original_path = root / 'spur_age/models/spur_age_model.pth'
        original_hash = hashlib.sha256(original_path.read_bytes()).hexdigest()
        response = self.client.post(reverse('rooster_age_estimator'), {
            **self.eligible_dates,
            'age_model': 'finetuned',
            'photos': [SimpleUploadedFile('arbitrary-name.jpg', (root / 'spurs images/4months.jpg').read_bytes(), content_type='image/jpeg')],
        })
        self.assertEqual(response.status_code, 200)
        record = RoosterAgeEstimate.objects.get()
        self.assertEqual(record.analysis['age_model'], 'finetuned')
        self.assertEqual(record.analysis['age_prediction']['model_variant'], 'finetuned')
        self.assertLess(abs(record.analysis['age_prediction']['age_months']-3), 1)
        self.assertIsNone(record.analysis['original_age_prediction'])
        self.assertNotContains(response, 'name="age_model"')
        self.assertNotContains(response, 'Original-model estimate:')
        saved = self.client.get(reverse('rooster_age_estimator'), {'estimate': record.pk})
        self.assertEqual(saved.context['selected_age_model'], 'finetuned')
        self.assertEqual(hashlib.sha256(original_path.read_bytes()).hexdigest(), original_hash)

    def test_saves_only_uploaded_rooster_photos(self):
        photo = SimpleUploadedFile(
            'rooster.jpg',
            b'fake image bytes',
            content_type='image/jpeg',
        )

        response = self.client.post(reverse('rooster_age_estimator'), {
            'photos': [photo],
            'spur_visibility': ['clear', 'clear'],
            'spur_length': ['short', 'long'],
            'spur_thickness': ['thin', 'thick'],
            'spur_point_shape': ['rounded', 'pointed'],
            'spur_curvature': ['straight', 'curved'],
            'secondary_clues': ['', 'extra blank card'],
        })

        self.assertEqual(response.status_code, 200)
        estimates = RoosterAgeEstimate.objects.filter(user=self.user)
        self.assertEqual(estimates.count(), 1)
        self.assertEqual(estimates.first().photo_name, 'rooster.jpg')
        self.assertTrue(estimates.first().photo)
        self.assertEqual(estimates.first().estimated_age_range, 'Insufficient evidence')
        self.assertEqual(estimates.first().spur_visibility, 'unassessed')

    def test_image_result_does_not_claim_unvalidated_visual_analysis(self):
        image_bytes = BytesIO()
        Image.effect_noise((900, 700), 100).convert('RGB').save(image_bytes, format='JPEG')
        image_bytes.seek(0)
        photo = SimpleUploadedFile(
            'clear-rooster.jpg',
            image_bytes.read(),
            content_type='image/jpeg',
        )

        response = self.client.post(reverse('rooster_age_estimator'), {
            'photos': [photo],
            'spur_visibility': ['clear'],
            'spur_length': ['medium'],
            'spur_thickness': ['moderate'],
            'spur_point_shape': ['pointed'],
            'spur_curvature': ['slight'],
            'secondary_clues': ['large comb and adult feathers'],
        })

        self.assertEqual(response.status_code, 200)
        result = response.context['results'][0]
        self.assertEqual(result['chicken_detected'], 'Detection unavailable')
        self.assertIn('no chicken detector is configured', result['chicken_location_assessment'])
        self.assertIn('unavailable', result['leg_detection_status'])
        self.assertIn('unavailable', result['spur_detection_status'])
        self.assertEqual(result['spur_visibility'], 'Not assessed')
        self.assertEqual(result['estimated_age_range'], 'Insufficient evidence')
        self.assertEqual(result['confidence'], 'Not available')
        self.assertIn('could not be verified', result['spur_observations'])
        self.assertIn('Technical image quality', result['image_assessment'])
        self.assertIn('does not authorize age estimation', result['limitations'])

    def test_page_no_longer_requests_manual_spur_observations(self):
        response = self.client.get(reverse('rooster_age_estimator'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'accuracy on unseen chickens is not established.')
        self.assertNotContains(response, 'name="experimental_closeup"')
        self.assertContains(response, 'Estimate Age')
        self.assertNotContains(response, 'name="spur_visibility"')
        self.assertNotContains(response, 'name="spur_length"')
        self.assertNotContains(response, 'name="secondary_clues"')

    def test_chicken_detection_is_saved_separately_from_experimental_age(self):
        from core.rooster_age_classifier import predict_rooster_age
        stream = BytesIO()
        Image.effect_noise((900, 700), 100).convert('RGB').save(stream, format='JPEG')
        output = {'status': 'detected', 'boxes': [{'xyxy': [10, 20, 300, 400], 'score': 0.8}],
                  'message': 'Box [10, 20, 300, 400] pixels; detector score 0.800'}
        with patch('core.chicken_detection.detect_chicken', return_value=output), \
             patch('core.rooster_age_classifier.predict_rooster_age', wraps=predict_rooster_age) as predict:
            response = self.client.post(reverse('rooster_age_estimator'), {
                **self.eligible_dates,
                'photos': [SimpleUploadedFile('chicken.jpg', stream.getvalue(), content_type='image/jpeg')],
            })
        result = response.context['results'][0]
        self.assertEqual(result['chicken_detected'], 'Yes')
        self.assertEqual(result['chicken_boxes'], output['boxes'])
        self.assertIn(output['message'], RoosterAgeEstimate.objects.get().spur_observations)
        self.assertTrue(result['estimated_age_range'].startswith('Experimental estimate:'))
        self.assertEqual(result['spur_visibility'], 'Not assessed')
        predict.assert_called_once()

    @patch('core.chicken_detection.detect_chicken', return_value={'status':'detected','boxes':[{'xyxy':[0,0,100,100],'score':.9}],'message':'Chicken detected.'})
    def test_real_age_model_upload_ignores_filenames_and_keeps_detection_unassessed(self, subject):
        from pathlib import Path
        photo_path = Path(__file__).resolve().parents[2] / 'spur_age/dataset/images/10months (1).jpg'
        self.assertTrue(photo_path.is_file(), 'The audited real photograph must be available for this integration check.')
        content = photo_path.read_bytes()
        predictions = []
        for filename in ('1months.jpg', '24months.jpg'):
            response = self.client.post(reverse('rooster_age_estimator'), {
                **self.eligible_dates,
                'photos': [SimpleUploadedFile(filename, content, content_type='image/jpeg')],
            })
            self.assertEqual(response.status_code, 200)
            result = response.context['results'][0]
            record = RoosterAgeEstimate.objects.get(pk=result['id'])
            prediction = record.analysis['age_prediction']
            self.assertIsNotNone(prediction)
            self.assertGreaterEqual(prediction['age_months'], 1)
            self.assertLessEqual(prediction['age_months'], 24)
            predictions.append(prediction['age_months'])
            self.assertEqual(record.analysis['age_prediction_status'], 'experimental')
            self.assertEqual(record.analysis['spur_detection']['status'], 'unavailable')
            self.assertEqual(record.spur_visibility, 'unassessed')
            self.assertEqual(record.chicken_detected, 'yes')
            self.assertEqual(len(prediction['model_sha256']), 64)
            self.assertIn('not independent validation', result['model_evaluation'])
        self.assertEqual(predictions[0], predictions[1])

    def test_does_not_predict_unreadable_upload(self):
        with patch('core.rooster_age_classifier.predict_rooster_age') as predict:
            response = self.client.post(reverse('rooster_age_estimator'), {
                'photos': [SimpleUploadedFile('bad.jpg', b'not an image', content_type='image/jpeg')],
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['results'][0]['estimated_age_range'], 'Insufficient evidence')
        predict.assert_not_called()

    @override_settings(DEBUG=False)
    def test_unverified_bright_photo_is_blocked_and_preview_works_without_debug(self):
        from pathlib import Path
        source = Path(__file__).resolve().parents[2] / 'spurs images/3monthsss.jpg'
        content = source.read_bytes()
        response = self.client.post(reverse('rooster_age_estimator'), {
            'photos': [SimpleUploadedFile('bright-spur.jpg', content, content_type='image/jpeg')],
        })
        self.assertEqual(response.status_code, 200)
        result = response.context['results'][0]
        record = RoosterAgeEstimate.objects.get(pk=result['id'])
        self.assertEqual(record.analysis['image_quality']['quality'], 'limited')
        self.assertIn('too bright', record.analysis['image_quality']['summary'])
        self.assertEqual(result['estimated_age_range'], 'Insufficient evidence')
        self.assertFalse(record.analysis['subject_verification']['accepted'])
        self.assertIsNone(record.analysis['age_prediction'])
        self.assertEqual(record.analysis['input_mode'], 'experimental_image_estimate')
        self.assertEqual(record.spur_visibility, 'unassessed')
        self.assertEqual(result['photo_url'], reverse('rooster_estimate_photo', args=[record.pk]))
        preview = self.client.get(result['photo_url'])
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview['Content-Type'], 'image/jpeg')
        self.assertEqual(b''.join(preview.streaming_content), content)

    def test_photo_preview_is_private_and_requires_a_readable_file(self):
        response = self.client.post(reverse('rooster_age_estimator'), {
            'photos': [SimpleUploadedFile('bad.jpg', b'broken image bytes', content_type='image/jpeg')],
        })
        record = RoosterAgeEstimate.objects.get()
        url = reverse('rooster_estimate_photo', args=[record.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(response.context['results'][0]['photo_url'], '')

        # Use a valid image so a 404 for another user proves authorization,
        # rather than merely rejecting the corrupt file above.
        from pathlib import Path
        content = (Path(__file__).resolve().parents[2] / 'spurs images/3monthsss.jpg').read_bytes()
        record.photo.save('private.jpg', SimpleUploadedFile('private.jpg', content, content_type='image/jpeg'))
        owner_preview = self.client.get(url)
        self.assertEqual(owner_preview.status_code, 200)
        b''.join(owner_preview.streaming_content)  # Reading to the end closes the file.
        other_user = get_user_model().objects.create_user(username='other-photo-owner', password='password123')
        self.client.force_login(other_user)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.logout()
        self.assertRedirects(self.client.get(url), f'{reverse("login")}?next={url}', fetch_redirect_response=False)

    @patch('core.chicken_detection.detect_chicken', return_value={'status':'detected','boxes':[{'xyxy':[0,0,100,100],'score':.9}],'message':'Chicken detected.'})
    def test_missing_photo_and_model_failures_have_specific_reasons(self, subject):
        from pathlib import Path
        content = (Path(__file__).resolve().parents[2] / 'spurs images/3monthsss.jpg').read_bytes()
        with patch('core.rooster_age_classifier.model_is_ready', return_value=False):
            response = self.client.post(reverse('rooster_age_estimator'), {
                **self.eligible_dates,
                'photos': [SimpleUploadedFile('readable.jpg', content, content_type='image/jpeg')],
            })
        result = response.context['results'][0]
        self.assertIn('age model could not be loaded', result['spur_observations'])
        self.assertNotIn('quality checks did not pass', result['spur_observations'])
        record = RoosterAgeEstimate.objects.get(pk=result['id'])
        record.photo.storage.delete(record.photo.name)
        self.assertEqual(self.client.get(result['photo_url']).status_code, 404)

        with patch('core.rooster_age_classifier.predict_rooster_age', return_value=None):
            failed = self.client.post(reverse('rooster_age_estimator'), {
                **self.eligible_dates,
                'photos': [SimpleUploadedFile('readable-again.jpg', content, content_type='image/jpeg')],
            })
        self.assertIn('could not generate a prediction', failed.context['results'][0]['spur_observations'])

    def test_reanalysis_preserves_original_and_checks_ownership(self):
        content = BytesIO()
        Image.new('RGB', (320, 320), 'white').save(content, format='JPEG')
        self.client.post(reverse('rooster_age_estimator'), {
            'photos': [SimpleUploadedFile('saved.jpg', content.getvalue(), content_type='image/jpeg')],
        })
        original = RoosterAgeEstimate.objects.get()
        original_analysis = original.analysis
        response = self.client.post(reverse('rooster_age_estimator'), {'reanalyze_estimate_id': str(original.pk)})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(RoosterAgeEstimate.objects.count(), 2)
        latest = RoosterAgeEstimate.objects.exclude(pk=original.pk).get()
        self.assertEqual(latest.analysis['reanalysis_of'], original.pk)
        self.assertIn(f'estimate={latest.pk}', response.url)
        original.refresh_from_db()
        self.assertEqual(original.analysis, original_analysis)
        saved = self.client.get(response.url)
        self.assertContains(saved, 'You are viewing a saved analysis')
        self.assertContains(saved, 'Analyze again with current models')
        other = get_user_model().objects.create_user(username='other-reanalysis', password='password123')
        self.client.force_login(other)
        self.assertEqual(self.client.post(reverse('rooster_age_estimator'), {'reanalyze_estimate_id': str(original.pk)}).status_code, 404)
        self.assertEqual(RoosterAgeEstimate.objects.count(), 2)

    def test_saved_anatomy_analysis_is_viewable_without_rerunning_models(self):
        from pathlib import Path
        content = (Path(__file__).resolve().parents[2] / 'spurs images/3monthsss.jpg').read_bytes()
        anatomy = {
            'status': 'completed', 'image_width': 598, 'image_height': 513,
            'legs': [{'xyxy': [10, 20, 120, 450], 'score': .8}],
            'spurs': [{'xyxy': [100, 150, 200, 250], 'score': .7}],
            'masks': [{'xyxy': [100, 150, 200, 250], 'polygon': [[100, 150], [200, 150], [150, 250]], 'score': .75}],
            'measurements': [{'length_px': 80., 'physical_length_cm': 8., 'truncated_at_frame': False,
                              'centerline': [[120, 160], [150, 230]], 'mask_index': 0}],
            'message': 'Experimental anatomy outputs.',
        }
        with patch('core.poultry_vision.analyze_poultry', return_value=anatomy) as predict:
            response = self.client.post(reverse('rooster_age_estimator'), {
                'pixels_per_cm': '10',
                'photos': [SimpleUploadedFile('spur.jpg', content, content_type='image/jpeg')],
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(predict.call_args.args[1], 10.)
        record = RoosterAgeEstimate.objects.get()
        self.assertEqual(record.analysis['anatomy'], anatomy)
        self.assertEqual(record.chicken_detected, 'unassessed')
        self.assertEqual(record.spur_visibility, 'clear')
        with patch('core.poultry_vision.analyze_poultry') as rerun, patch('core.rooster_age_classifier.predict_rooster_age') as age_rerun:
            saved = self.client.get(reverse('rooster_age_estimator'), {'estimate': record.pk})
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.context['results'][0]['overlay']['masks'], anatomy['masks'])
        self.assertContains(saved, '8.00 cm using your supplied scale')
        rerun.assert_not_called()
        age_rerun.assert_not_called()
        other_user = get_user_model().objects.create_user(username='other-anatomy-owner', password='password123')
        self.client.force_login(other_user)
        self.assertEqual(self.client.get(reverse('rooster_age_estimator'), {'estimate': record.pk}).status_code, 404)

    def test_invalid_or_batch_calibration_does_not_produce_centimeter_values(self):
        from pathlib import Path
        content = (Path(__file__).resolve().parents[2] / 'spurs images/3monthsss.jpg').read_bytes()
        from core.poultry_vision import analyze_poultry
        for scale, count in [('nan', 1), ('-1', 1), ('10', 2)]:
            with patch('core.poultry_vision.analyze_poultry', wraps=analyze_poultry) as predict:
                response = self.client.post(reverse('rooster_age_estimator'), {
                    'pixels_per_cm': scale,
                    'photos': [SimpleUploadedFile(f'spur-{i}.jpg', content, content_type='image/jpeg') for i in range(count)],
                })
            self.assertEqual(response.status_code, 200)
            self.assertTrue(all(call.args[1] is None for call in predict.call_args_list))


class AnalyticsForecastTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username='owner', password='password123')
        self.other_user = User.objects.create_user(username='neighbor', password='password123')

    def test_revenue_forecast_uses_only_logged_in_users_actual_revenue(self):
        today = timezone.localdate()
        Revenue.objects.create(
            user=self.user,
            revenue_type='eggs',
            quantity=Decimal('10'),
            unit='tray',
            price_per_unit=Decimal('100'),
            date=today,
        )
        Revenue.objects.create(
            user=self.other_user,
            revenue_type='eggs',
            quantity=Decimal('10'),
            unit='tray',
            price_per_unit=Decimal('900'),
            date=today,
        )

        self.client.force_login(self.user)
        response = self.client.get(reverse('analytics'))

        self.assertEqual(response.status_code, 200)
        actual_revenue = response.context['chart_data']['actualVsPredicted']['actualRevenue']
        predicted_revenue = response.context['chart_data']['actualVsPredicted']['predictedRevenue']
        self.assertIn(1000.0, actual_revenue)
        self.assertNotIn(9000.0, actual_revenue)
        self.assertEqual([value for value in predicted_revenue if value is not None], [1000.0] * 6)
        self.assertFalse(Prediction.objects.filter(user=self.other_user, predicted_value=1000).exists())


class ForecastingPageTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username='forecaster', password='password123')
        self.other_user = User.objects.create_user(username='other-forecaster', password='password123')

    def test_forecasting_page_uses_logged_in_users_encoded_data(self):
        today = timezone.localdate()
        flock = Flock.objects.create(
            user=self.user,
            flock_id='LAYER-1',
            breed='layers',
            quantity=20,
            status='active',
        )
        Revenue.objects.create(
            user=self.user,
            revenue_type='eggs',
            quantity=Decimal('10'),
            unit='tray',
            price_per_unit=Decimal('100'),
            date=today,
        )
        Revenue.objects.create(
            user=self.other_user,
            revenue_type='eggs',
            quantity=Decimal('10'),
            unit='tray',
            price_per_unit=Decimal('900'),
            date=today,
        )
        Expense.objects.create(
            user=self.user,
            expense_type='feed',
            description='Layer feed',
            amount=Decimal('300.00'),
            date=today,
        )
        ProductionRecord.objects.create(
            user=self.user,
            flock=flock,
            product_type='eggs',
            quantity=Decimal('55'),
            unit='eggs',
            date=today,
        )
        Inventory.objects.create(
            user=self.user,
            item_type='feed',
            name='Layer mash',
            quantity=Decimal('40'),
            unit='kg',
            cost_per_unit=Decimal('25'),
        )

        self.client.force_login(self.user)
        response = self.client.get(reverse('forecasting'))

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context['revenue_forecast'])
        self.assertIsNone(response.context['expected_profit'])
        self.assertEqual(response.context['model_reports']['revenue']['status'],'insufficient_history')
        self.assertEqual(response.context['feed_demand'], 72.0)
        self.assertEqual(response.context['feed_stock'], Decimal('40'))
        self.assertIsNone(response.context['production_forecast'])
        self.assertNotIn(9000.0, response.context['chart_data']['actualRevenue'])


class ScenarioAnalysisPageTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username='scenario-owner', password='password123')
        self.other_user = User.objects.create_user(username='scenario-other', password='password123')

    def test_scenario_analysis_uses_logged_in_users_encoded_data(self):
        today = timezone.localdate()
        prior_month = today.replace(day=1) - timedelta(days=1)
        Revenue.objects.create(
            user=self.user, revenue_type='eggs', quantity=Decimal('9'), unit='tray',
            price_per_unit=Decimal('100'), date=prior_month,
        )
        Expense.objects.create(
            user=self.user, expense_type='feed', description='Previous month feed',
            amount=Decimal('150.00'), date=prior_month,
        )
        Revenue.objects.create(
            user=self.user,
            revenue_type='eggs',
            quantity=Decimal('10'),
            unit='tray',
            price_per_unit=Decimal('100'),
            date=today,
        )
        Revenue.objects.create(
            user=self.other_user,
            revenue_type='eggs',
            quantity=Decimal('10'),
            unit='tray',
            price_per_unit=Decimal('900'),
            date=today,
        )
        Expense.objects.create(
            user=self.user,
            expense_type='feed',
            description='Layer feed',
            amount=Decimal('300.00'),
            date=today,
        )

        self.client.force_login(self.user)
        response = self.client.get(reverse('scenario_analysis'))

        self.assertEqual(response.status_code, 200)
        metrics = response.context['scenario_metrics']
        self.assertEqual(metrics['revenue'], Decimal('1000.00'))
        self.assertEqual(metrics['expenses'], Decimal('300.00'))
        self.assertEqual(metrics['profit'], Decimal('700.00'))
        self.assertEqual(metrics['feed_cost'], Decimal('300.00'))
        self.assertEqual(metrics['predicted_revenue'], 300.0)
        self.assertEqual(metrics['predicted_expenses'], 50.0)
        self.assertEqual(metrics['predicted_profit'], 250.0)
        self.assertIn(prior_month.strftime('%b %Y'), metrics['prediction_source_months'])
        self.assertNotIn(today.strftime('%b %Y'), metrics['prediction_source_months'])
        self.assertEqual(len(response.context['monthly_profit']), 6)
        self.assertNotContains(response, '120,000.00')
        self.assertNotContains(response, '9,000.00')


class ReportDownloadTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username='report-owner', password='password123')
        self.other_user = User.objects.create_user(username='report-other', password='password123')

    def test_dashboard_report_shortcuts_preselect_period(self):
        self.client.force_login(self.user)
        dashboard = self.client.get(reverse('dashboard'))
        for period in ('daily', 'weekly', 'monthly', 'annual'):
            with self.subTest(period=period):
                url = f'{reverse("reports")}?period={period}'
                if period == 'monthly':
                    url += f'&start={dashboard.context["report_month_start"]}&end={dashboard.context["report_month_end"]}'
                self.assertContains(dashboard, url.replace('&', '&amp;') + '#reportPeriods')
                response = self.client.get(url)
                self.assertContains(response, f'aria-current="true" data-report-period="{period}"', count=1)
        invalid = self.client.get(reverse('reports'), {'period': 'invalid'})
        self.assertIsNone(invalid.context['selected_period'])

    def test_report_download_exports_logged_in_users_data_as_csv(self):
        today = timezone.localdate()
        report = Report.objects.create(
            user=self.user,
            report_type='daily',
            title='Daily Report',
            start_date=today,
            end_date=today,
        )
        Revenue.objects.create(
            user=self.user,
            revenue_type='eggs',
            quantity=Decimal('10'),
            unit='tray',
            price_per_unit=Decimal('100'),
            date=today,
            notes='Owner sale',
        )
        Revenue.objects.create(
            user=self.other_user,
            revenue_type='eggs',
            quantity=Decimal('10'),
            unit='tray',
            price_per_unit=Decimal('900'),
            date=today,
            notes='Other sale',
        )
        Expense.objects.create(
            user=self.user,
            expense_type='feed',
            description='Owner feed',
            amount=Decimal('300.00'),
            date=today,
        )

        self.client.force_login(self.user)
        response = self.client.get(f'/api/reports/{report.id}/download/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        self.assertIn('attachment; filename="daily_report_', response['Content-Disposition'])
        from io import BytesIO
        from openpyxl import load_workbook
        workbook = load_workbook(BytesIO(response.content))
        text = ' '.join(str(cell.value) for sheet in workbook for row in sheet.iter_rows() for cell in row if cell.value is not None)
        summary = workbook['Summary']
        self.assertEqual(summary['A1'].value, 'SMARTPOULTRY · Daily Report')
        self.assertEqual((summary['A8'].value, summary['B8'].value, summary['C8'].value), (1000, 300, 700))
        self.assertIn('Owner sale', text)
        self.assertIn('Owner feed', text)
        self.assertNotIn('Other sale', text)
        self.assertNotIn('9000', text)
