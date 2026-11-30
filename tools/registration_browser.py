"""Isolated sign-up and verification workflows with test mail."""

from urllib.parse import urlsplit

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
    email = 'registration-qa@example.com'
    password = 'Cedar!Wings42'

    def setUp(self):
        super().setUp()
        mail.get_connection()
        mail.outbox.clear()
        browser = launch_browser()
        self.addCleanup(browser.close)
        self.page = browser.new_page(locale='en-US')

    def submit_registration(self):
        page = self.page
        page.goto(f'{self.live_server_url}/register/')
        page.get_by_label('Username', exact=True).fill('registration-qa')
        page.get_by_label('Email', exact=True).fill(self.email)
        for label in ('Password', 'Confirm Password'):
            page.get_by_label(label, exact=True).fill(self.password)
        for number, answer in enumerate(('Synthetic cedar answer', 'Synthetic maple answer'), start=1):
            page.get_by_label(f'Recovery Question {number}', exact=True).select_option(('school_trip', 'stuffed_toy')[number - 1])
            page.get_by_label(f'Answer {number}', exact=True).fill(answer)
        page.get_by_role('button', name='Register', exact=True).click()
        try:
            expect(page).to_have_url(f'{self.live_server_url}/login/')
        except AssertionError as error:
            details = page.locator('#appDialogText, [role="alert"], .errorlist').all_text_contents()
            raise AssertionError(f'Registration did not redirect to Login. Feedback: {details}') from error

    def submit_login(self):
        self.page.goto(f'{self.live_server_url}/login/')
        self.page.get_by_label('Email', exact=True).fill(self.email)
        self.page.get_by_label('Password', exact=True).fill(self.password)
        self.page.get_by_role('button', name='Login', exact=True).click()

    def verification_url(self):
        self.assertTrue(mail.outbox)
        path = urlsplit(mail.outbox[-1].body.split()[-1]).path
        return f'{self.live_server_url}{path}'
