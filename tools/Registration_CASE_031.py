"""CASE-031 verifies an account is created only after email confirmation."""

import sys

if __name__ == '__main__':
    from run_automation import main

    raise SystemExit(main(['31', *sys.argv[1:]]))

from django.contrib.auth import get_user_model
from django.core import mail

from tools.automation_browser import expect
from tools.registration_browser import RegistrationBrowserCase
from tools.selenium_audit import emulate_viewport


class RegistrationCase031(RegistrationBrowserCase):
    def test_case_031_registration_requires_email_activation(self):
        emulate_viewport(self.page, 390, 844, mobile=True)
        self.request_code()
        self.assertFalse(get_user_model().objects.filter(email=self.email).exists())
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.email])

        expect(self.page.get_by_text(self.email, exact=True)).to_be_visible()
        self.assertTrue(self.page.driver.execute_script('return document.documentElement.scrollWidth <= innerWidth'))
        expect(self.page.locator('#resendRegistrationCode')).to_be_disabled()
        code = self.verification_code()
        self.page.get_by_label('Digit 1', exact=True).fill(code[0])
        expect(self.page.get_by_label('Digit 2', exact=True)).to_be_focused()
        self.page.get_by_label('Digit 2', exact=True).evaluate('''(input, code) => {
            const transfer = new DataTransfer();
            transfer.setData('text/plain', code);
            input.dispatchEvent(new ClipboardEvent('paste', {clipboardData: transfer, cancelable: true}));
        }''', code)
        self.page.get_by_role('button', name='Verify', exact=True).click()
        expect(self.page).to_have_url(f'{self.live_server_url}/register/complete/')
        expect(self.page.get_by_text('Email verified', exact=True)).to_be_visible()
        self.assertFalse(get_user_model().objects.filter(email=self.email).exists())
        self.fill_registration()
        self.page.get_by_role('link', name='Go to login', exact=True).click()
        expect(self.page).to_have_url(f'{self.live_server_url}/login/')

        self.submit_login()
        expect(self.page).to_have_url(f'{self.live_server_url}/dashboard/')
        account = get_user_model().objects.get(email=self.email)
        self.assertIsNotNone(account.email_verified_at)
