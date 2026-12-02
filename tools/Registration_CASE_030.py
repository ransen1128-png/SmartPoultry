"""Verify registration duplicate recovery answers with isolated test mail."""
import sys

if __name__ == '__main__':
    from run_automation import main

    raise SystemExit(main(['30', *sys.argv[1:]]))

from tools.automation_browser import expect
from tools.registration_browser import RegistrationBrowserCase


class RegistrationCase030(RegistrationBrowserCase):
    email = 'registration-case-030@gmail.com'

    def test_case_030_duplicate_recovery_answers(self):
        self.open_account_form()
        self.fill_account_fields()
        self.page.get_by_label('Answer 2', exact=True).fill('Synthetic cedar answer')
        self.page.get_by_role('button', name='Send verification code', exact=True).click()
        expect(self.page.get_by_text('Use a different answer for each question.', exact=True)).to_be_visible()
