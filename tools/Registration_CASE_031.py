"""CASE-031 verifies an account is created only after email confirmation."""

import sys

if __name__ == '__main__':
    from run_automation import main

    raise SystemExit(main(['31', *sys.argv[1:]]))

from django.contrib.auth import get_user_model
from django.core import mail

from tools.automation_browser import expect
from tools.registration_browser import RegistrationBrowserCase


class RegistrationCase031(RegistrationBrowserCase):
    def test_case_031_registration_requires_email_activation(self):
        self.submit_registration()
        self.assertFalse(get_user_model().objects.filter(email=self.email).exists())
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.email])

        self.submit_login()
        expect(self.page.get_by_text('Incorrect email or password. Please try again.')).to_be_visible()
        link = self.verification_url()
        self.page.goto(link)
        self.assertFalse(get_user_model().objects.filter(email=self.email).exists())
        self.page.get_by_role('button', name='Verify Email', exact=True).click()
        expect(self.page).to_have_url(f'{self.live_server_url}/login/')

        self.submit_login()
        expect(self.page).to_have_url(f'{self.live_server_url}/dashboard/')
        account = get_user_model().objects.get(email=self.email)
        self.assertIsNotNone(account.email_verified_at)
        self.page.goto(link)
        expect(self.page.get_by_text('This verification link has already been used', exact=False)).to_be_visible()
