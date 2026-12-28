import os
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.hashers import check_password
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from business.models import Branch
from menu.models import Extra, MenuItem

from .models import Device, DeviceSession, StaffHelp, User


class SignInTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            "ama", password="waakye-and-shito", branch=Branch.objects.get(), role="owner"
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

    def test_a_password_is_only_for_the_owner(self):
        self.user.role = User.Role.CASHIER
        self.user.save()
        self.assertIn("Only the owner", str(self.sign_in().data))

    def test_only_the_owner_reaches_admin(self):
        self.user.role = User.Role.CASHIER
        self.user.save()
        self.client.force_login(self.user)
        self.assertEqual(self.client.get("/admin/").status_code, 302)
        self.user.role = User.Role.OWNER
        self.user.save()
        self.assertEqual(self.client.get("/admin/people/user/add/").status_code, 200)
        self.user.role = User.Role.CASHIER
        self.user.save()
        self.assertEqual(self.client.get("/admin/").status_code, 302)


class PinTests(TestCase):
    """Approving a device, then signing in on it with a name and a PIN."""

    def setUp(self):
        self.branch = Branch.objects.get()
        self.owner = self.person("boss", "owner")
        self.yaw = self.person("yaw", "cashier", "2468")
        self.kwame = self.person("kwame", "kitchen", "1357")
        self.efua = self.person("efua", "manager", "8642")
        self.efua.set_pin("482913")
        self.efua.save()
        self.device = self.approve()

    def person(self, name, role, pin=None):
        user = User(username=name, first_name=name.title(), role=role, branch=self.branch)
        user.set_password("long-enough-pw")
        if pin:
            user.set_sign_in_pin(pin)
        user.save()
        return user

    def call(self, method, path, data=None, **headers):
        return getattr(APIClient(), method)(f"/api/{path}", data, format="json", headers=headers)

    def approve(self, by=None, kind="till"):
        response = self.call(
            "post",
            "devices",
            {"name": "Front till", "kind": kind, "branch": self.branch.pk},
            Authorization=f"Bearer {DeviceSession.start(by or self.owner)}",
        )
        return response.data.get("token")

    def on_device(self, path="", data=None, device=None):
        method = "post" if data else "get"
        headers = {"Authorization": f"Device {device or self.device}"}
        return self.call(method, f"device{path}", data, **headers)

    def sign_in(self, pin="2468", user=None, device=None):
        return self.on_device("/sign-in", {"user": (user or self.yaw).pk, "pin": pin}, device)

    def start(self, token):
        return self.call("get", "start", Authorization=f"Bearer {token}").status_code

    def help(self, action=None, manager_pin="482913", user=None, **more):
        data = {"manager": self.efua.pk, "managerPin": manager_pin, "user": (user or self.yaw).pk}
        return self.on_device("/help", data | ({"action": action} if action else {}) | more)

    def test_only_the_owner_approves_a_device(self):
        self.assertIsNone(self.approve(by=self.efua))
        self.assertEqual(Device.objects.get().approved_by, self.owner)
        self.assertNotEqual(Device.objects.get().token_hash, self.device)

    def test_a_device_shows_staff_but_never_the_owner_or_any_pin(self):
        response = self.on_device()
        self.assertEqual([p["name"] for p in response.data["staff"]], ["Efua", "Kwame", "Yaw"])
        self.assertEqual([p["name"] for p in response.data["managers"]], ["Efua"])
        self.assertNotIn(self.yaw.sign_in_pin, str(response.data))
        kitchen = self.on_device(device=self.approve(kind="kitchen"))
        self.assertEqual([p["name"] for p in kitchen.data["staff"]], ["Efua", "Kwame"])

    def test_people_get_different_pictures(self):
        pictures = User.objects.values_list("picture", flat=True)
        self.assertEqual(len(set(pictures)), 4)

    def test_signs_in_with_a_pin(self):
        response = self.sign_in()
        self.assertEqual(response.data["user"]["name"], "Yaw")
        self.assertEqual(self.start(response.data["token"]), 200)

    def test_a_pin_is_useless_without_an_approved_device(self):
        for headers in ({}, {"Authorization": "Device made-up"}):
            data = {"user": self.yaw.pk, "pin": "2468"}
            self.assertEqual(self.call("post", "device/sign-in", data, **headers).status_code, 401)
        # Someone signed in isn't a device either.
        token = self.sign_in().data["token"]
        response = self.call("get", "device", Authorization=f"Bearer {token}")
        self.assertEqual(response.status_code, 401)
        # Nor does a sign-in from before devices needed approval still work.
        self.assertEqual(self.start(DeviceSession.start(self.yaw)), 401)
        # Nor does a device alone reach any sales.
        response = self.call("get", "orders", Authorization=f"Device {self.device}")
        self.assertEqual(response.status_code, 401)

    def test_removing_a_device_signs_people_out_there_at_once(self):
        token = self.sign_in().data["token"]
        Device.objects.update(is_active=False)
        self.assertEqual(self.start(token), 401)
        self.assertEqual(self.on_device().status_code, 401)
        self.assertEqual(self.sign_in().status_code, 401)

    def test_nobody_signs_in_from_another_branch_or_as_the_owner(self):
        self.assertEqual(self.sign_in(user=self.owner).status_code, 400)
        User.objects.filter(pk=self.yaw.pk).update(branch=Branch.objects.create(name="Osu"))
        self.assertEqual(self.sign_in().status_code, 400)

    def test_five_wrong_pins_lock_only_that_person_until_a_manager_helps(self):
        self.assertIn("4 tries left", str(self.sign_in("0000").data))
        for _ in range(3):
            last = self.sign_in("0000")
        self.assertIn("1 try left", str(last.data))
        self.assertIn("Locked", str(self.sign_in("0000").data))
        self.assertIn("Locked", str(self.sign_in().data))
        self.assertEqual(self.sign_in("1357", self.kwame).status_code, 200)

        self.assertEqual(self.help("unlock").status_code, 200)
        self.assertEqual(self.sign_in().status_code, 200)
        record = StaffHelp.objects.get()
        self.assertEqual((record.person, record.manager), (self.yaw, self.efua))

    def test_a_right_pin_clears_earlier_mistakes(self):
        for _ in range(2):
            for _ in range(4):
                self.sign_in("0000")
            self.assertEqual(self.sign_in().status_code, 200)

    def test_a_manager_sets_a_new_pin_which_ends_the_old_one(self):
        token = self.sign_in().data["token"]
        for easy in ("1111", "1234", "9876", "12", "12a4"):
            self.assertEqual(self.help("new_pin", newPin=easy).status_code, 400)
        self.assertEqual(self.help("new_pin", newPin="5937").status_code, 200)
        self.assertEqual(self.start(token), 401)
        self.assertEqual(self.sign_in().status_code, 400)
        self.assertEqual(self.sign_in("5937").status_code, 200)

    def test_help_needs_the_managers_own_pin(self):
        self.assertEqual(self.help().status_code, 200)
        for _ in range(5):
            self.assertIn("wrong", str(self.help("unlock", "000000").data))
        self.assertIn("Too many", str(self.help("unlock").data))
        self.assertEqual(StaffHelp.objects.count(), 0)

    def test_someone_without_a_pin_is_sent_to_a_manager(self):
        ama = self.person("ama", "cashier")
        self.assertIn("Ask a manager", str(self.sign_in("2468", ama).data))
        self.assertEqual(self.help("new_pin", user=ama, newPin="2580").status_code, 200)
        self.assertEqual(self.sign_in("2580", ama).status_code, 200)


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
        self.assertContains(
            self.client.post(page, form | {"new_pin": "", "new_sign_in_pin": "4321"}), "Too easy"
        )
        pins = {"new_pin": "482913", "new_sign_in_pin": "2468"}
        self.assertEqual(self.client.post(page, form | pins).status_code, 302)
        manager.refresh_from_db()
        self.assertTrue(check_password("482913", manager.pin))
        self.assertTrue(check_password("2468", manager.sign_in_pin))

    def test_owner_adds_staff_without_a_password(self):
        self.client.force_login(User.objects.create_superuser("boss", password="long-enough-pw"))
        page = "/admin/people/user/add/"
        form = {
            "username": "yaw",
            "first_name": "Yaw",
            "role": "cashier",
            "new_sign_in_pin": "2468",
        }
        form |= {"usable_password": "false", "branch": Branch.objects.get().pk}
        self.assertEqual(self.client.post(page, form).status_code, 302)
        yaw = User.objects.get(username="yaw")
        self.assertTrue(check_password("2468", yaw.sign_in_pin))
        self.assertFalse(yaw.has_usable_password())

    def test_owner_unlocks_someone(self):
        self.client.force_login(User.objects.create_superuser("boss", password="long-enough-pw"))
        yaw = User.objects.create_user("yaw", pin_locked=True, failed_sign_ins=5)
        page = f"/admin/people/user/{yaw.pk}/change/"
        form = {"username": "yaw", "role": "cashier", "is_active": "on"}
        self.assertEqual(self.client.post(page, form).status_code, 302)
        yaw.refresh_from_db()
        self.assertEqual((yaw.pin_locked, yaw.failed_sign_ins), (False, 0))

    def test_devices_and_pin_changes_open_in_admin(self):
        self.client.force_login(User.objects.create_superuser("boss", password="long-enough-pw"))
        for name in ("device", "staffhelp"):
            self.assertEqual(self.client.get(f"/admin/people/{name}/").status_code, 200)

    @override_settings(DEBUG=True)
    def test_sample_data_is_added_once(self):
        for _ in range(2):
            call_command("seed_demo", stdout=StringIO())
        self.assertEqual((User.objects.count(), MenuItem.objects.count()), (4, 10))
        waakye = MenuItem.objects.get(name="Waakye")
        self.assertEqual((Extra.objects.count(), waakye.extras.count()), (8, 6))

    @override_settings(DEBUG=True)
    def test_sample_extras_join_a_menu_that_is_already_there(self):
        call_command("seed_demo", stdout=StringIO())
        Extra.objects.all().delete()
        call_command("seed_demo", stdout=StringIO())
        self.assertEqual(MenuItem.objects.get(name="Waakye").extras.count(), 6)
