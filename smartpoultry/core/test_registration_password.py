from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import RegistrationCode
from .registration import SESSION_KEY


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend', DEFAULT_FROM_EMAIL='test@example.com')
@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class RegistrationPasswordTests(TestCase):
    def setUp(self):
        now = timezone.now()
        verified = RegistrationCode.objects.create(email='owner@gmail.com', sent_at=now, time_window_started_at=now, verified_at=now)
        session = self.client.session
        session[SESSION_KEY] = str(verified.nonce)
        session.save()

    def details(self, password):
        return {'username': 'new-owner', 'first_name': 'New', 'last_name': 'Owner', 'password': password, 'password2': password,
            'question_one': 'school_trip', 'question_two': 'stuffed_toy',
            'answer_one': 'Private mountain trip', 'answer_two': 'Purple toy dragon'}

    def test_each_missing_rule_is_rejected_on_server(self):
        examples = [('Ab1!', 'too short'), ('lowercase12!', 'uppercase letter'),
            ('UPPERCASE12!', 'lowercase letter'), ('Mixedletters!', 'number'), ('Mixedletters12', 'special symbol')]
        for password, expected in examples:
            with self.subTest(password=password):
                response = self.client.post(reverse('register_complete'), self.details(password))
                self.assertContains(response, expected)
                self.assertFalse(get_user_model().objects.filter(username='new-owner').exists())

    def test_password_confirmation_must_match(self):
        response = self.client.post(reverse('register_complete'), {**self.details('Strong-secret!79'), 'password2': 'Different-secret!79'})
        self.assertContains(response, 'Passwords do not match.')
        self.assertFalse(get_user_model().objects.filter(username='new-owner').exists())

    def test_valid_password_registers_and_returns_to_login(self):
        response = self.client.post(reverse('register_complete'), self.details('Strong-secret!79'), follow=True)
        self.assertRedirects(response, reverse('register_done'))
        self.assertContains(response, 'Go to login')
        self.assertTrue(get_user_model().objects.get(username='new-owner').check_password('Strong-secret!79'))
        self.assertNotIn('_auth_user_id', self.client.session)
