"""Verify registration password fails complexity validation with isolated test mail."""
import sys

if __name__ == '__main__':
    from run_automation import main

    raise SystemExit(main(['28', *sys.argv[1:]]))

from tools.automation_browser import expect
from tools.registration_browser import RegistrationBrowserCase


class RegistrationCase028(RegistrationBrowserCase):
    email = 'registration-case-028@gmail.com'

    def test_case_028_password_fails_complexity_validation(self):
        self.open_account_form()
        self.fill_account_fields()
        password = self.page.get_by_label('Password', exact=True)
        password.fill('syntheticpassword')
        self.page.get_by_label('Confirm Password', exact=True).fill('syntheticpassword')
        self.page.get_by_role('button', name='Send verification code', exact=True).click()
        expect(password).to_be_focused()
        self.assertIn('special symbol', password.evaluate('input => input.validationMessage'))
