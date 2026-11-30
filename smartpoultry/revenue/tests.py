from datetime import date
from decimal import Decimal
from io import BytesIO

from django.test import TestCase
from django.contrib.auth import get_user_model
from django.urls import reverse
from openpyxl import load_workbook
from core.models import Farm, Branch
from flocks.models import Flock
from production.models import ProductionRecord
from revenue.models import Revenue


class ProductionSalesTests(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_user(username='production-sales',password='password123')
        farm=Farm.objects.create(owner=self.user,name='Farm',location='Test',established_date=date(2026,1,1),contact_email='a@example.com',contact_phone='123')
        self.branch=Branch.objects.create(farm=farm,name='Main')
        self.flock=Flock.objects.create(user=self.user,branch=self.branch,flock_id='EGG-1',breed='layers',quantity=50)
        self.production=ProductionRecord.objects.create(user=self.user,branch=self.branch,flock=self.flock,product_type='eggs',quantity=100,unit='eggs',date=date(2026,11,10))
        self.client.force_login(self.user)

    def sale(self, quantity):
        return self.client.post(reverse('revenue-list'),{'buyer_name':'Test buyer','production':self.production.pk,'quantity':quantity,'price_per_unit':'5','date':'2026-11-12'})

    def test_sale_deducts_stock_and_appears_in_production_history(self):
        response=self.sale('30')
        self.assertEqual(response.status_code,201,response.content)
        sale=Revenue.objects.get()
        self.assertEqual((sale.revenue_type,sale.branch_id,sale.flock_id,sale.unit),('eggs',self.branch.pk,self.flock.pk,'eggs'))
        self.assertEqual(sale.total_amount,Decimal('150'))
        self.assertEqual(self.production.available_quantity,70)
        self.production.refresh_from_db();self.assertEqual(self.production.quantity,100)
        stock=self.client.get(reverse('revenue-available-production')).json()
        self.assertEqual(Decimal(stock[0]['available_quantity']),70)
        page=self.client.get(reverse('production_records'))
        self.assertEqual(page.context['records'][0].pk,self.production.pk)
        self.assertNotContains(page,'Production Sales History')

    def test_overselling_and_invalid_values_do_not_create_revenue(self):
        for amount in ('101','0','-1','0.50'):
            self.assertEqual(self.sale(amount).status_code,400)
        self.assertEqual(Revenue.objects.count(),0)
        self.assertEqual(self.production.available_quantity,100)
        self.assertEqual(self.sale('100').status_code,201)
        self.assertEqual(self.client.get(reverse('revenue-available-production')).json(),[])
        self.assertEqual(self.sale('1').status_code,400)

    def test_fractional_egg_order_leaves_stock_unchanged(self):
        order = self.client.post(reverse('revenue-order'), {
            'buyer_name': 'Buyer', 'date': '2026-11-12',
            'items': [{'production': self.production.pk, 'quantity': '0.50', 'price_per_unit': '5'}],
        }, content_type='application/json')
        self.assertEqual(order.status_code, 400)
        self.assertIn('whole number of eggs', order.json()['items']['1']['quantity'][0])
        self.assertEqual(self.production.available_quantity, 100)

    def test_edit_delete_sale_updates_availability_and_protects_production(self):
        self.sale('30');sale=Revenue.objects.get()
        self.assertEqual(self.client.patch(reverse('revenue-detail',args=[sale.pk]),{'quantity':'40'},content_type='application/json').status_code,200)
        self.assertEqual(self.production.available_quantity,60)
        self.assertEqual(self.client.patch(reverse('production-detail',args=[self.production.pk]),{'quantity':'20'},content_type='application/json').status_code,400)
        self.assertEqual(self.client.delete(reverse('production-detail',args=[self.production.pk])).status_code,400)
        self.assertEqual(self.client.delete(reverse('revenue-detail',args=[sale.pk])).status_code,204)
        self.assertEqual(self.production.available_quantity,100)

    def test_owned_active_production_is_required(self):
        self.assertEqual(self.client.post(reverse('revenue-list'),{'quantity':1,'price_per_unit':5,'date':'2026-11-12'}).status_code,400)
        other=get_user_model().objects.create_user(username='production-sales-other',password='password123')
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse('revenue-available-production')).json(),[])
        self.assertEqual(self.sale('1').status_code,400)
        self.client.force_login(self.user)
        self.flock.status='inactive';self.flock.save()
        self.assertEqual(self.client.get(reverse('revenue-available-production')).json(),[])
        self.assertEqual(self.sale('1').status_code,400)

    def test_sale_cannot_predate_production(self):
        response=self.client.post(reverse('revenue-list'),{'buyer_name':'Buyer','production':self.production.pk,'quantity':1,'price_per_unit':5,'date':'2026-11-01'})
        self.assertEqual(response.status_code,400)
        self.assertEqual(self.production.available_quantity,100)

    def test_buyer_details_and_order_are_saved_and_transaction_reference_is_stable(self):
        payload={'production':self.production.pk,'quantity':'2','price_per_unit':'5','date':'2026-11-12',
                 'buyer_name':'Buyer One','buyer_contact':'buyer@example.com','buyer_address':'Main Street','order_number':'ORDER-101','transaction_number':'fake-reference'}
        result=self.client.post(reverse('revenue-list'),payload)
        self.assertEqual(result.status_code,201,result.content)
        self.assertEqual(result.data['buyer_name'],'Buyer One')
        self.assertEqual(result.data['buyer_contact'],'buyer@example.com')
        self.assertEqual(result.data['buyer_address'],'Main Street')
        self.assertEqual(result.data['order_number'],'ORDER-101')
        reference=result.data['transaction_number'];self.assertTrue(reference.startswith('TXN-'))
        detail=reverse('revenue-detail',args=[result.data['id']])
        changed=self.client.patch(detail,{'quantity':'3','transaction_number':'replacement'},content_type='application/json')
        self.assertEqual(changed.status_code,200,changed.content)
        self.assertEqual(changed.data['transaction_number'],reference)
        self.assertEqual(self.production.available_quantity,97)
        another=self.sale('1');self.assertNotEqual(another.data['transaction_number'],reference)
        self.assertTrue(another.data['order_number'].startswith('ORD-'))
        from core.models import TransactionRecord
        self.assertTrue(TransactionRecord.objects.filter(metadata__transaction_number=reference).exists())
        other=get_user_model().objects.create_user(username='buyer-outsider')
        self.client.force_login(other)
        self.assertEqual(self.client.get(detail).status_code,404)

    def test_missing_or_blank_buyer_rejected_without_deducting_stock(self):
        payload={'production':self.production.pk,'quantity':'2','price_per_unit':'5','date':'2026-11-12'}
        for buyer in (None,'','   '):
            data=payload if buyer is None else {**payload,'buyer_name':buyer}
            response=self.client.post(reverse('revenue-list'),data)
            self.assertEqual(response.status_code,400)
            self.assertIn('buyer_name',response.data)
        self.assertEqual(self.production.available_quantity,100)
        self.assertFalse(Revenue.objects.exists())

    def test_broiler_sale_captures_buyer_and_references(self):
        flock=Flock.objects.create(user=self.user,branch=self.branch,flock_id='BROILER',breed='broilers',quantity=10,placement_date=date(2026,9,1))
        batch=ProductionRecord.objects.create(user=self.user,branch=self.branch,flock=flock,product_type='meat',quantity=5,unit='birds',date=date(2026,11,10))
        result=self.client.post(reverse('revenue-list'),{'production':batch.pk,'quantity':'2','price_per_unit':'100','date':'2026-11-12','buyer_name':'Broiler buyer'})
        self.assertEqual(result.status_code,201,result.content)
        self.assertEqual(result.data['revenue_type'],'meat')
        self.assertEqual(result.data['buyer_name'],'Broiler buyer')
        self.assertTrue(result.data['transaction_number'].startswith('TXN-'))
        self.assertEqual(batch.available_quantity,3)

    def test_whole_account_deletion_does_not_break_existing_admin_workflow(self):
        self.assertEqual(self.sale('20').status_code,201)
        self.user.delete()
        self.assertEqual(Revenue.objects.count(),0)
        self.assertEqual(ProductionRecord.objects.count(),0)

    def test_review_and_confirm_legacy_sale_preserves_amount_and_records_audit(self):
        from core.models import TransactionRecord
        sale=Revenue.objects.create(user=self.user,revenue_type='eggs',quantity=20,unit='eggs',price_per_unit=5,date=date(2026,11,12))
        report=self.client.get(reverse('revenue-legacy-production')).json()
        self.assertEqual(report[0]['id'],sale.pk)
        self.assertEqual(report[0]['candidates'][0]['id'],self.production.pk)
        result=self.client.post(reverse('revenue-reconcile',args=[sale.pk]),{'production':self.production.pk})
        self.assertEqual(result.status_code,200,result.content)
        sale.refresh_from_db()
        self.assertEqual(sale.total_amount,100)
        self.assertEqual(sale.quantity,20)
        self.assertEqual(self.production.available_quantity,80)
        self.assertTrue(any('reconciliation' in item.metadata for item in TransactionRecord.objects.all()))
        self.assertEqual(self.client.post(reverse('revenue-reconcile',args=[sale.pk]),{'production':self.production.pk}).status_code,400)

    def test_legacy_conversion_and_other_owner_are_not_guessed(self):
        sale=Revenue.objects.create(user=self.user,revenue_type='eggs',quantity=1,unit='tray',price_per_unit=150,date=date(2026,11,12))
        report=self.client.get(reverse('revenue-legacy-production')).json()
        self.assertEqual(report[0]['candidates'],[])
        self.assertEqual(self.client.post(reverse('revenue-reconcile',args=[sale.pk]),{'production':self.production.pk}).status_code,400)
        other=get_user_model().objects.create_user(username='legacy-other',password='password123')
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse('revenue-legacy-production')).json(),[])
        self.assertEqual(self.client.post(reverse('revenue-reconcile',args=[sale.pk]),{'production':self.production.pk}).status_code,404)

class RevenueOrderTests(TestCase):
    setUp = ProductionSalesTests.setUp

    def order(self, items, **overrides):
        return self.client.post(reverse('revenue-order'), {
            'buyer_name': 'Order buyer', 'buyer_contact': '09123456789',
            'date': '2026-11-12', 'items': items, **overrides,
        }, content_type='application/json')

    def item(self, quantity, production=None):
        return {'production': production or self.production.pk, 'quantity': str(quantity), 'price_per_unit': '5'}

    def test_multiple_items_share_order_and_deduct_cumulative_stock(self):
        response = self.order([self.item(20), self.item(30)])
        self.assertEqual(response.status_code, 201, response.content)
        rows = list(Revenue.objects.order_by('pk'))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].order_number, rows[1].order_number)
        self.assertTrue(rows[0].order_number.startswith('ORD-'))
        self.assertNotEqual(rows[0].transaction_number, rows[1].transaction_number)
        self.assertEqual(self.production.available_quantity, 50)
        self.assertTrue(all(row.buyer_name == 'Order buyer' for row in rows))

    def test_oversold_second_item_rolls_back_whole_order_and_audit(self):
        from core.models import TransactionRecord
        self.production.quantity = 45
        self.production.save(update_fields=['quantity'])
        before = TransactionRecord.objects.count()
        response = self.order([self.item(40), self.item(50)])
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn('Requested 50.00; only 5.00 available', str(response.data['items']['2']))
        self.assertFalse(Revenue.objects.exists())
        self.assertEqual(self.production.available_quantity, 45)
        self.assertEqual(TransactionRecord.objects.count(), before)
        accepted = self.order([self.item(20), self.item(25)])
        self.assertEqual(accepted.status_code, 201)
        self.assertEqual(self.production.available_quantity, 0)
        self.assertIn(self.production.pk, {record.pk for record in
                      self.client.get(reverse('production_records')).context['production_history']})
        first_sale_id = accepted.json()['items'][0]['id']
        receipt = self.client.get(reverse('sales_receipt', args=[first_sale_id]))
        self.assertEqual(receipt.context['total'], Decimal('225.00'))
        dashboard = self.client.get(reverse('dashboard'), {'branch': self.branch.pk, 'month': 11, 'year': 2026})
        self.assertEqual(dashboard.context['metrics']['revenue'], Decimal('225.00'))
        generated = self.client.post('/api/reports/generate/', {
            'report_type': 'monthly', 'branch': self.branch.pk,
            'start_date': '2026-11-01', 'end_date': '2026-11-30',
        }, content_type='application/json')
        self.assertEqual(generated.status_code, 201, generated.content)
        downloaded = self.client.get(f"/api/reports/{generated.json()['id']}/download/")
        workbook = load_workbook(BytesIO(downloaded.content))
        self.assertEqual(workbook['Summary']['A8'].value, 225)

    def test_separate_batches_have_independent_stock_limits(self):
        self.production.quantity = 45
        self.production.save(update_fields=['quantity'])
        second = ProductionRecord.objects.create(
            user=self.user, branch=self.branch, flock=self.flock, product_type='eggs',
            quantity=45, unit='eggs', date=date(2026, 11, 11),
        )
        response = self.order([self.item(45), self.item(45, second.pk)])
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual((self.production.available_quantity, second.available_quantity), (0, 0))

    def test_foreign_production_rolls_back_valid_first_item(self):
        other = get_user_model().objects.create_user(username='order-outsider')
        self.client.force_login(other)
        response = self.order([self.item(1)])
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Revenue.objects.exists())

    def test_empty_items_and_invalid_prices_rejected(self):
        for items in ([], [dict(self.item(1), price_per_unit='-1')], [self.item(0)]):
            self.assertEqual(self.order(items).status_code, 400)
        self.assertFalse(Revenue.objects.exists())
