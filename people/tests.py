import os
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.hashers import check_password
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from business.models import Branch
from menu.models import MenuItem

from .models import DeviceSession, User


class SignInTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            "ama", password="waakye-and-shito", branch=Branch.objects.get()
        )
        self.client = APIClient()

    def sign_in(self, password="waakye-and-shito"):
        return self.client.post(
            "/api/sign-in", {"username": "ama", "password": password}, format="json"
        )

    def start(self, token):
        return self.client.get("/api/start", headers={"Authorization": f"Bearer {token}"})

    def test_signs_in_and_out(self):
        token = self.sign_in().data["token"]
        self.assertEqual(self.start(token).status_code, 200)
        self.assertNotIn(token, DeviceSession.objects.get().token_hash)
        self.client.post("/api/sign-out", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(self.start(token).status_code, 401)

    def test_nothing_is_open_without_signing_in(self):
        for path in ("start", "orders"):
            self.assertEqual(self.client.get(f"/api/{path}").status_code, 401)

    def test_switching_someone_off_ends_access_at_once(self):
        token = self.sign_in().data["token"]
        User.objects.update(is_active=False)
        self.assertEqual(self.start(token).status_code, 401)
        self.assertEqual(self.sign_in().status_code, 400)

    def test_new_password_signs_every_device_out(self):
        token = self.sign_in().data["token"]
        self.user.set_password("a-different-one")
        self.user.save()
        self.assertEqual(self.start(token).status_code, 401)

    def test_expired_session_is_refused(self):
        token = self.sign_in().data["token"]
        DeviceSession.objects.update(expires_at=timezone.now())
        self.assertEqual(self.start(token).status_code, 401)

    def test_locks_after_five_wrong_passwords(self):
        for _ in range(5):
            self.assertEqual(self.sign_in("wrong").status_code, 400)
        self.assertIn("Too many", str(self.sign_in().data))
        User.objects.update(locked_until=timezone.now())
        self.assertEqual(self.sign_in().status_code, 200)

    def test_only_the_owner_reaches_admin(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get("/admin/").status_code, 302)
        self.user.role = User.Role.OWNER
        self.user.save()
        self.assertEqual(self.client.get("/admin/people/user/add/").status_code, 200)
        self.user.role = User.Role.CASHIER
        self.user.save()
        self.assertEqual(self.client.get("/admin/").status_code, 302)


class OwnerTests(TestCase):
    @patch.dict(os.environ, {"OWNER_USERNAME": "boss", "OWNER_PASSWORD": "long-enough-pw"})
    def test_creates_one_owner_once(self):
        for _ in range(2):
            call_command("create_owner", stdout=StringIO())
        owner = User.objects.get()
        self.assertTrue(owner.is_superuser and owner.branch and owner.role == "owner")

    def test_owner_sets_a_managers_pin(self):
        self.client.force_login(User.objects.create_superuser("boss", password="long-enough-pw"))
        manager = User.objects.create_user("efua", password="x", role="manager")
        page = f"/admin/people/user/{manager.pk}/change/"
        form = {"username": "efua", "role": "manager", "is_active": "on", "new_pin": "12ab"}
        self.assertContains(self.client.post(page, form), "Use exactly 6 digits.")
        self.assertEqual(self.client.post(page, form | {"new_pin": "482913"}).status_code, 302)
        manager.refresh_from_db()
        self.assertTrue(check_password("482913", manager.pin))

    @override_settings(DEBUG=True)
    def test_sample_data_is_added_once(self):
        for _ in range(2):
            call_command("seed_demo", stdout=StringIO())
        self.assertEqual((User.objects.count(), MenuItem.objects.count()), (4, 10))
