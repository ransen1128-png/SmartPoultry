"""Verify registration password confirmation mismatch with isolated test mail."""
import sys

if __name__ == '__main__':
    from run_automation import main

    raise SystemExit(main(['27', *sys.argv[1:]]))

from tools.automation_browser import expect
from tools.registration_browser import RegistrationBrowserCase


class RegistrationCase027(RegistrationBrowserCase):
    email = 'registration-case-027@gmail.com'

    def test_case_027_password_confirmation_mismatch(self):
        self.open_account_form()
        self.fill_account_fields()
        self.page.get_by_label('Confirm Password', exact=True).fill('Synthetic!028Bravo')
        self.page.get_by_role('button', name='Create account', exact=True).click()
        expect(self.page.get_by_text('Passwords do not match.', exact=True)).to_be_visible()
        expect(self.page).to_have_url(self.live_server_url + '/register/complete/')
