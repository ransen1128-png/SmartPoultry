"""CASE-031 verifies that a new account must confirm its email before sign-in."""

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
        account = get_user_model().objects.get(email=self.email)
        self.assertFalse(account.is_active)
        self.assertTrue(account.email_verification_pending)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.email])

        self.submit_login()
        expect(self.page.get_by_text('Incorrect email or password. Please try again.')).to_be_visible()
        link = self.verification_url()
        self.page.goto(link)
        account.refresh_from_db()
        self.assertFalse(account.is_active)
        self.page.get_by_role('button', name='Verify Email', exact=True).click()
        expect(self.page).to_have_url(f'{self.live_server_url}/login/')

        self.submit_login()
        expect(self.page).to_have_url(f'{self.live_server_url}/dashboard/')
        account.refresh_from_db()
        self.assertIsNotNone(account.email_verified_at)
        self.page.goto(link)
        expect(self.page.get_by_text('This verification link has already been used.')).to_be_visible()
