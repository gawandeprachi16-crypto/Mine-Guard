"""Regression tests for safe real-email <-> Supabase Auth linking.

Covers the fix to backend/admin_api.py + backend/supabase_admin.py: an
existing employee who has no supabase_uid yet must never be silently
switched onto a randomly generated Supabase password when an Admin assigns
them a real email. See sync_employee_identity() and update_employee().

No real Supabase credentials are used - all Supabase HTTP/admin calls are
mocked via unittest.mock.patch on the backend.supabase_admin helpers.
"""
import unittest
import os
from unittest.mock import patch, MagicMock
from flask import g

from backend.app import create_app
from backend.models import db, User, Mine
from backend.admin_api import update_employee, create_employee


class TestEmployeeEmailLinking(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["MINEGUARD_DATABASE_URL"] = "sqlite:///:memory:"
        os.environ["SUPABASE_URL"] = "https://mockproject.supabase.co"
        os.environ["SUPABASE_ANON_KEY"] = "mock-anon-key"
        os.environ["SUPABASE_SERVICE_ROLE_KEY"] = "mock-service-role-key"

        cls.app = create_app()
        cls.app.config["TESTING"] = True

    def setUp(self):
        # Fixtures below (_make_admin, _make_unlinked_worker, etc.) each
        # INSERT and COMMIT a row with fixed values (e.g. _make_admin's
        # employee_id="ADMIN01"/supabase_uid="mock-admin-uid") - committed
        # rows survive db.session.rollback() in tearDown, so without a full
        # schema reset here, the second test method in this class to call
        # _make_admin() would collide with the first test's still-present
        # row (UNIQUE constraint on users.employee_id/supabase_uid - see
        # backend/models.py). Rebuilding the schema fresh for every test
        # method (rather than once in setUpClass) gives each test a clean
        # database while leaving the production unique constraints
        # completely untouched.
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        mine = Mine(name="Test Mine A")
        db.session.add(mine)
        db.session.commit()
        self.mine_id = mine.id

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    def _make_admin(self):
        admin = User(
            employee_id="ADMIN01",
            name="Site Admin",
            email="admin@mineguard.internal",
            role="admin",
            status="Active",
            supabase_uid="mock-admin-uid",
        )
        admin.set_password("adminpass")
        db.session.add(admin)
        db.session.commit()
        return admin

    def _make_unlinked_worker(self, employee_id="MNE010", email=None):
        """An employee with the classic bug-report shape: local password
        only, no email, no supabase_uid."""
        worker = User(
            employee_id=employee_id,
            name="Ramesh Worker",
            email=email,
            role="worker",
            status="Active",
            mine_id=self.mine_id,
        )
        worker.set_password("worker123")
        db.session.add(worker)
        db.session.commit()
        return worker

    def _make_linked_worker(self, employee_id="MNE011"):
        worker = User(
            employee_id=employee_id,
            name="Linked Worker",
            email="linked.worker@example.com",
            role="worker",
            status="Active",
            mine_id=self.mine_id,
            supabase_uid="existing-sb-uid",
        )
        worker.set_password("originalpw")
        db.session.add(worker)
        db.session.commit()
        return worker

    def _patch_call(self, admin, user_id, body):
        """Invokes the update_employee view function directly (like the
        existing test_worker_cannot_access_admin_endpoint pattern) so we
        don't need to thread session cookies/CSRF through the test client
        just to reach an admin-only JSON endpoint."""
        with self.app.test_request_context(
            f"/api/admin/employees/{user_id}", method="PATCH", json=body
        ):
            g.current_user = admin
            return update_employee(user_id)

    # ---- A. Unlinked employee + email-only update ----------------------
    @patch("backend.supabase_admin.create_user")
    @patch("backend.supabase_admin.find_user_by_email", return_value=None)
    def test_email_only_update_does_not_create_random_password_account(self, mock_find, mock_create):
        admin = self._make_admin()
        worker = self._make_unlinked_worker()

        result = self._patch_call(admin, worker.id, {"email": "ramesh@example.com"})
        response, status = result if isinstance(result, tuple) else (result, 200)

        self.assertEqual(status, 400)
        data = response.get_json()
        self.assertIn("password", data["error"].lower())

        mock_create.assert_not_called()

        db.session.refresh(worker)
        self.assertIsNone(worker.supabase_uid)
        # Local password must be completely untouched by the rejected request.
        self.assertTrue(worker.check_password("worker123"))

    # ---- B. Unlinked employee + email + new password --------------------
    @patch("backend.supabase_admin.create_user")
    @patch("backend.supabase_admin.find_user_by_email", return_value=None)
    def test_email_and_password_creates_and_links_supabase_identity(self, mock_find, mock_create):
        mock_create.return_value = ({"id": "brand-new-sb-uid"}, None)

        admin = self._make_admin()
        worker = self._make_unlinked_worker()

        result = self._patch_call(
            admin, worker.id, {"email": "ramesh@example.com", "password": "NewSecurePass1"}
        )
        response, status = result if isinstance(result, tuple) else (result, 200)

        self.assertEqual(status, 200)
        mock_create.assert_called_once()
        called_password = mock_create.call_args[0][1]
        self.assertEqual(called_password, "NewSecurePass1")

        db.session.refresh(worker)
        self.assertEqual(worker.supabase_uid, "brand-new-sb-uid")
        self.assertTrue(worker.check_password("NewSecurePass1"))

        # And login actually works end-to-end with that password.
        client = self.app.test_client()
        with patch("requests.post") as mock_login_post:
            mock_login_post.return_value.status_code = 200
            mock_login_post.return_value.json.return_value = {
                "access_token": "tok",
                "user": {"id": "brand-new-sb-uid"},
            }
            res = client.post("/api/auth/login", json={
                "employee_id": worker.employee_id,
                "role": "worker",
                "password": "NewSecurePass1",
            })
        self.assertEqual(res.status_code, 200)

    # ---- C. Already-linked employee + email-only update ------------------
    @patch("backend.supabase_admin.update_user", return_value=(True, None))
    def test_linked_employee_email_only_update_preserves_password(self, mock_update):
        admin = self._make_admin()
        worker = self._make_linked_worker()

        result = self._patch_call(admin, worker.id, {"email": "new.address@example.com"})
        response, status = result if isinstance(result, tuple) else (result, 200)
        self.assertEqual(status, 200)

        mock_update.assert_called_once()
        _, kwargs = mock_update.call_args
        self.assertIsNone(kwargs.get("password"))

        db.session.refresh(worker)
        self.assertEqual(worker.email, "new.address@example.com")
        self.assertEqual(worker.supabase_uid, "existing-sb-uid")
        self.assertTrue(worker.check_password("originalpw"))

    # ---- D. Already-linked employee + password change --------------------
    @patch("backend.supabase_admin.update_user", return_value=(True, None))
    def test_linked_employee_password_change_syncs_both_systems(self, mock_update):
        admin = self._make_admin()
        worker = self._make_linked_worker()

        result = self._patch_call(admin, worker.id, {"password": "BrandNewPass9"})
        response, status = result if isinstance(result, tuple) else (result, 200)
        self.assertEqual(status, 200)

        mock_update.assert_called_once()
        _, kwargs = mock_update.call_args
        self.assertEqual(kwargs.get("password"), "BrandNewPass9")

        db.session.refresh(worker)
        self.assertTrue(worker.check_password("BrandNewPass9"))

    # ---- E. Forgot Password with a real registered email ------------------
    def test_forgot_password_real_email_dispatches_recovery(self):
        client = self.app.test_client()
        with self.app.app_context():
            worker = self._make_unlinked_worker(employee_id="MNE012", email="recover.me@example.com")

        with patch("requests.post") as mock_post:
            mock_post.return_value.status_code = 200
            res = client.post("/api/auth/forgot-password", json={"email": "recover.me@example.com"})

        self.assertEqual(res.status_code, 200)
        mock_post.assert_called_once()
        called_url = mock_post.call_args[0][0]
        self.assertIn("/auth/v1/recover", called_url)
        self.assertIn("registered in MineGuard", res.get_json()["message"])

    # ---- F. Duplicate email protection ------------------------------------
    def test_duplicate_email_rejected_on_update(self):
        admin = self._make_admin()
        self._make_linked_worker(employee_id="MNE013")  # owns linked.worker@example.com
        other = self._make_unlinked_worker(employee_id="MNE014")

        result = self._patch_call(admin, other.id, {"email": "linked.worker@example.com"})
        response, status = result if isinstance(result, tuple) else (result, 200)
        self.assertEqual(status, 409)
        self.assertIn("already registered", response.get_json()["error"])

    def test_duplicate_email_rejected_on_create(self):
        admin = self._make_admin()
        self._make_linked_worker(employee_id="MNE015")  # owns linked.worker@example.com

        with self.app.test_request_context(
            "/api/admin/employees",
            method="POST",
            json={
                "employee_id": "MNE016",
                "name": "New Guy",
                "role": "worker",
                "password": "somepass1",
                "email": "linked.worker@example.com",
            },
        ):
            g.current_user = admin
            result = create_employee()
        response, status = result if isinstance(result, tuple) else (result, 200)
        self.assertEqual(status, 409)
        self.assertIn("already registered", response.get_json()["error"])


if __name__ == "__main__":
    unittest.main()
