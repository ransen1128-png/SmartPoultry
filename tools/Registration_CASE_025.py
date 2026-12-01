"""Verify registration empty required fields with isolated test mail."""
import sys

if __name__ == '__main__':
    from run_automation import main

    raise SystemExit(main(['25', *sys.argv[1:]]))

from tools.automation_browser import expect
from tools.registration_browser import RegistrationBrowserCase


class RegistrationCase025(RegistrationBrowserCase):
    email = 'registration-case-025@gmail.com'

    def test_case_025_empty_required_fields(self):
        self.page.goto(self.live_server_url + '/register/')
        self.page.get_by_role('button', name='Send verification code', exact=True).click()
        expect(self.page.get_by_label('Gmail address')).to_be_focused()
        self.open_account_form()
        self.page.get_by_role('button', name='Create account', exact=True).click()
        expect(self.page.get_by_label('First name', exact=True)).to_be_focused()
