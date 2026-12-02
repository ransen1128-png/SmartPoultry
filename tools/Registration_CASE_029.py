"""Verify registration duplicate recovery question with isolated test mail."""
import sys

if __name__ == '__main__':
    from run_automation import main

    raise SystemExit(main(['29', *sys.argv[1:]]))

from tools.automation_browser import expect
from tools.registration_browser import RegistrationBrowserCase


class RegistrationCase029(RegistrationBrowserCase):
    email = 'registration-case-029@gmail.com'

    def test_case_029_duplicate_recovery_question(self):
        self.open_account_form()
        self.fill_account_fields()
        self.page.get_by_label('Recovery Question 2', exact=True).select_option('school_trip')
        self.page.get_by_role('button', name='Send verification code', exact=True).click()
        expect(self.page.get_by_text('Choose two different recovery questions.', exact=True)).to_be_visible()
