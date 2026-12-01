"""Isolated sign-up and verification workflows with test mail."""

import re

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core import mail
from django.test import override_settings

from tools.automation_browser import expect, launch_browser


@override_settings(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    DEFAULT_FROM_EMAIL='verification@example.invalid',
    PASSWORD_RESET_BASE_URL='',
)
class RegistrationBrowserCase(StaticLiveServerTestCase):
    email = 'registration-qa@gmail.com'
    password = 'Cedar!Wings42'

    def setUp(self):
        super().setUp()
        mail.get_connection()
        mail.outbox.clear()
        browser = launch_browser()
        self.addCleanup(browser.close)
        self.page = browser.new_page(locale='en-US')

    def request_code(self):
        page = self.page
        page.goto(f'{self.live_server_url}/register/')
        page.get_by_label('Gmail address', exact=True).fill(self.email)
        page.get_by_role('button', name='Send verification code', exact=True).click()
        expect(page).to_have_url(f'{self.live_server_url}/register/code/')

    def fill_registration(self):
        self.fill_account_fields()
        self.page.get_by_role('button', name='Create account', exact=True).click()
        expect(self.page).to_have_url(f'{self.live_server_url}/register/done/')

    def fill_account_fields(self):
        page = self.page
        page.get_by_label('First name', exact=True).fill('Cedar')
        page.get_by_label('Last name', exact=True).fill('Wing')
        page.get_by_label('Username', exact=True).fill('registration-qa')
        for label in ('Password', 'Confirm Password'):
            page.get_by_label(label, exact=True).fill(self.password)
        for number, answer in enumerate(('Synthetic cedar answer', 'Synthetic maple answer'), start=1):
            page.get_by_label(f'Recovery Question {number}', exact=True).select_option(('school_trip', 'stuffed_toy')[number - 1])
            page.get_by_label(f'Answer {number}', exact=True).fill(answer)

    def open_account_form(self):
        self.request_code()
        for position, digit in enumerate(self.verification_code(), start=1):
            self.page.get_by_label(f'Digit {position}', exact=True).fill(digit)
        self.page.get_by_role('button', name='Verify', exact=True).click()
        expect(self.page).to_have_url(f'{self.live_server_url}/register/complete/')

    def submit_login(self):
        self.page.goto(f'{self.live_server_url}/login/')
        self.page.get_by_label('Email', exact=True).fill(self.email)
        self.page.get_by_label('Password', exact=True).fill(self.password)
        self.page.get_by_role('button', name='Login', exact=True).click()

    def verification_code(self):
        self.assertTrue(mail.outbox)
        return re.search(r'\b[0-9]{6}\b', mail.outbox[-1].body)[0]
