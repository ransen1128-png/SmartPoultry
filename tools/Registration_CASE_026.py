"""Verify registration duplicate username or email with isolated test mail."""
import sys

if __name__ == '__main__':
    from run_automation import main

    raise SystemExit(main(['26', *sys.argv[1:]]))

from django.contrib.auth import get_user_model

from tools.automation_browser import expect
from tools.registration_browser import RegistrationBrowserCase


class RegistrationCase026(RegistrationBrowserCase):
    email = 'registration-case-026@gmail.com'

    def test_case_026_duplicate_username_or_email(self):
        users = get_user_model().objects
        users.create_user('registered-owner', 'registered-owner@gmail.com')
        self.page.goto(self.live_server_url + '/register/')
        self.fill_account_fields()
        self.page.get_by_label('Gmail address').fill('REGISTERED-OWNER@gmail.com')
        self.page.get_by_role('button', name='Send verification code', exact=True).click()
        expect(self.page.get_by_role('alert')).to_have_text('This email already has a SmartPoultry account.')
        self.open_account_form()
        self.fill_account_fields()
        self.page.get_by_label('Username', exact=True).fill('registered-owner')
        self.page.get_by_role('button', name='Send verification code', exact=True).click()
        expect(self.page.get_by_text('Username already taken.', exact=True)).to_be_visible()
