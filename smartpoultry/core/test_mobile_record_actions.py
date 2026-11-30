import importlib.util
import unittest
from datetime import date

from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import Client
from django.utils import timezone

from core.models import Branch, Farm
from flocks.models import Flock
from production.models import ProductionRecord
from revenue.models import Revenue


@unittest.skipUnless(importlib.util.find_spec('playwright'), 'Desktop Playwright is not installed')
class MobileRecordActionsTests(StaticLiveServerTestCase):
    def test_primary_actions_have_accessible_names_and_open_the_correct_forms(self):
        from playwright.sync_api import Error, expect, sync_playwright

        owner = get_user_model().objects.create_user('qa-mobile-record-actions')
        farm = Farm.objects.create(owner=owner, name='Mobile Farm', established_date=date(2000, 1, 1))
        branch = Branch.objects.create(farm=farm, name='Mobile Branch')
        flock = Flock.objects.create(user=owner, branch=branch, flock_id='01', breed='layers', quantity=50)
        batch = ProductionRecord.objects.create(
            user=owner, branch=branch, flock=flock, date=timezone.localdate(),
            product_type='eggs', quantity=45, unit='eggs', egg_size='large',
        )
        self.client.force_login(owner)
        session = self.client.cookies['sessionid'].value
        administrator = get_user_model().objects.create_superuser('qa-mobile-notifications')
        admin_client = Client()
        admin_client.force_login(administrator)
        admin_session = admin_client.cookies['sessionid'].value
        actions = [
            ('/farm/branches/', 'button', 'Add Branch', '#addBranchModal'),
            ('/flocks/', 'button', 'Add New Flock', '#addFlockModal'),
            ('/inventory/', 'button', 'Add Item', '#addInventoryModal'),
            ('/revenue/', 'button', 'Add Revenue', '#addRevenueModal'),
            ('/expenses/', 'button', 'Add Expense', '#addExpenseModal'),
            ('/production-records/', 'link', 'Add Record', None),
            ('/mortality-records/', 'link', 'Add Record', None),
            ('/health-records/', 'link', 'Add Record', None),
        ]
        with sync_playwright() as playwright:
            try:
                browser = playwright.chromium.launch(channel='chrome', headless=True)
            except Error as error:
                raise unittest.SkipTest(str(error))
            try:
                page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
                page.set_default_timeout(5000)
                page.context.add_cookies([{'name': 'sessionid', 'value': session, 'url': self.live_server_url}])
                for width in (320, 390):
                    page.set_viewport_size({'width': width, 'height': 844})
                    page.goto(self.live_server_url + '/farm/branches/', wait_until='load')
                    page.locator('#userNotificationBell').tap()
                    menu = page.locator('#userNotificationMenu')
                    expect(menu).to_be_visible()
                    bounds = menu.bounding_box()
                    self.assertGreaterEqual(bounds['x'], 0)
                    self.assertLessEqual(bounds['x'] + bounds['width'], width)
                for path, role, label, modal_selector in actions:
                    with self.subTest(path=path):
                        page.goto(self.live_server_url + path, wait_until='load', timeout=15000)
                        page.get_by_role(role, name=label, exact=True).first.tap()
                        if modal_selector:
                            modal = page.locator(modal_selector)
                            expect(modal).to_be_visible()
                            expect(modal.locator('form').first).to_be_visible()
                        else:
                            expect(page).to_have_url(self.live_server_url + path + 'add/')
                            expect(page.locator('main form').first).to_be_visible()
                        if path == '/revenue/':
                            modal.locator('[name="branch"]').select_option(label=branch.name)
                            modal.locator('[name="production"]').first.select_option(str(batch.pk))
                            quantity = modal.locator('[name="quantity"]').first
                            quantity.fill('46')
                            self.assertTrue(quantity.evaluate('field => field.validity.rangeOverflow'))
                            expect(modal.locator('.sale-quantity-feedback').first).to_have_text(
                                'Requested 46; only 45 available for this item.'
                            )
                            quantity.fill('0.5')
                            self.assertTrue(quantity.evaluate('field => field.validity.customError'))
                        if path == '/production-records/':
                            page.locator('#id_quantity').fill('0')
                            expect(page.locator('#id_quantity_feedback')).to_contain_text('Enter')
                        if path == '/mortality-records/':
                            page.locator('#id_quantity').fill('-1')
                            expect(page.locator('#id_quantity_feedback')).to_have_text('Enter at least 1 chicken.')
                page.context.add_cookies([{'name': 'sessionid', 'value': admin_session, 'url': self.live_server_url}])
                page.goto(self.live_server_url + '/admin-dashboard/', wait_until='load')
                page.locator('#adminNotificationBell').tap()
                admin_menu = page.locator('.notification-menu[aria-labelledby="adminNotificationBell"]')
                expect(admin_menu).to_be_visible()
                bounds = admin_menu.bounding_box()
                self.assertGreaterEqual(bounds['x'], 0)
                self.assertLessEqual(bounds['x'] + bounds['width'], 390)
            finally:
                browser.close()
        self.assertFalse(Revenue.objects.filter(user=owner).exists())
