from datetime import timedelta
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from laboratory.models import ServiceGroup, Test
from laboratory.service_group_codes import plan_unique_service_group_codes


class ServiceGroupCodePlanTests(TestCase):
    def test_first_owner_keeps_the_digit_and_the_duplicate_takes_the_next_free_one(self):
        start = timezone.now()
        groups = [
            SimpleNamespace(pk=1, name='Haematology', code='1', created_at=start),
            SimpleNamespace(pk=2, name='Chemistry', code='2', created_at=start + timedelta(minutes=1)),
            SimpleNamespace(pk=3, name='Immunology', code='2', created_at=start + timedelta(minutes=2)),
            SimpleNamespace(pk=4, name='Microbiology', code='4', created_at=start + timedelta(minutes=3)),
        ]
        changes = plan_unique_service_group_codes(groups)
        self.assertEqual(changes, {3: '3'})

    def test_duplicate_skips_a_digit_that_another_group_already_owns(self):
        start = timezone.now()
        groups = [
            SimpleNamespace(pk=1, name='First two', code='2', created_at=start),
            SimpleNamespace(pk=2, name='Second two', code='2', created_at=start + timedelta(minutes=1)),
            SimpleNamespace(pk=3, name='Three', code='3', created_at=start + timedelta(minutes=2)),
        ]
        changes = plan_unique_service_group_codes(groups)
        self.assertEqual(changes, {2: '1'})


class ServiceGroupCodeCatalogTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.admin = user_model.objects.create_superuser(
            username='groups.admin', email='groups.admin@example.test', password='A-long-unique-password-2026!',
        )
        self.client.force_login(self.admin)
        self.chemistry = ServiceGroup.objects.create(name='Chemistry', code='2', is_active=True)
        self.haematology = ServiceGroup.objects.create(name='Haematology', code='1', is_active=True)

    def test_page_lists_digits_in_order_and_blocks_a_duplicate(self):
        page = self.client.get('/catalog/service-groups/')
        self.assertContains(page, 'each digit must be unique')
        body = page.content.decode()
        self.assertLess(body.find('>1<'), body.find('>2<'))

        blocked = self.client.post('/catalog/service-groups/', {
            'action': 'create', 'name': 'Immunology', 'code': '2',
            'is_active': 'on', 'is_active_submitted': '1',
        }, follow=True)
        self.assertContains(blocked, 'Digit 2 is already used by Chemistry')
        self.assertFalse(ServiceGroup.objects.filter(name='Immunology').exists())

        moved = self.client.post('/catalog/service-groups/', {
            'action': 'update', 'group': str(self.haematology.pk),
            'name': 'Haematology', 'code': '2', 'is_active': 'on',
        }, follow=True)
        self.assertContains(moved, 'Digit 2 is already used by Chemistry')
        self.haematology.refresh_from_db()
        self.assertEqual(self.haematology.code, '1')

    def test_changing_a_free_digit_updates_linked_tests(self):
        assay = Test.objects.create(
            code='FBC', name='Full blood count', department='HAEMATOLOGY',
            department_code='1', service_group=self.haematology,
        )
        self.assertEqual(assay.service_group_code, '1')
        saved = self.client.post('/catalog/service-groups/', {
            'action': 'update', 'group': str(self.haematology.pk),
            'name': 'Haematology', 'code': '5', 'is_active': 'on',
        })
        self.assertEqual(saved.status_code, 302)
        self.haematology.refresh_from_db()
        assay.refresh_from_db()
        self.assertEqual(self.haematology.code, '5')
        self.assertEqual(assay.service_group_code, '5')

    def test_database_rejects_a_second_group_with_the_same_digit(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ServiceGroup.objects.create(name='Serology', code='2')
