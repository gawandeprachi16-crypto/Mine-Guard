import unittest
import os
import json
from unittest.mock import patch, MagicMock
from backend.app import create_app
from backend.models import db, User, Mine


class TestMineGuardAuth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Configure app for testing with local SQLite database
        os.environ["MINEGUARD_DATABASE_URL"] = "sqlite:///:memory:"
        os.environ["SUPABASE_URL"] = "https://mockproject.supabase.co"
        os.environ["SUPABASE_ANON_KEY"] = "mock-anon-key"
        os.environ["SUPABASE_SERVICE_ROLE_KEY"] = "mock-service-role-key"

        cls.app = create_app()
        cls.app.config["TESTING"] = True

        with cls.app.app_context():
            db.create_all()

            # Seed test users
            mine = Mine(name="Test Mine A")
            db.session.add(mine)
            db.session.commit()

            # Active worker
            worker = User(
                employee_id="MNE001",
                name="Worker One",
                email="worker1@mineguard.internal",
                password_hash="testhash",
                role="worker",
                status="Active",
                mine_id=mine.id,
                supabase_uid="mock-worker-sb-uid-1"
            )
            # Active manager
            manager = User(
                employee_id="MNE003",
                name="Manager One",
                email="manager1@mineguard.internal",
                password_hash="testhash",
                role="manager",
                status="Active",
                mine_id=mine.id,
                supabase_uid="mock-manager-sb-uid-3"
            )
            # Inactive user
            inactive = User(
                employee_id="MNE999",
                name="Inactive User",
                email="inactive@mineguard.internal",
                password_hash="testhash",
                role="worker",
                status="Inactive",
                mine_id=mine.id,
                supabase_uid="mock-inactive-sb-uid"
            )
            db.session.add_all([worker, manager, inactive])
            db.session.commit()

    def setUp(self):
        self.client = self.app.test_client()

    def test_unknown_employee_id_rejected(self):
        """Unknown employee_id must return 401."""
        res = self.client.post("/api/auth/login", json={
            "employee_id": "NONEXISTENT",
            "role": "worker",
            "password": "anypassword"
        })
        self.assertEqual(res.status_code, 401)
        data = res.get_json()
        self.assertIn("error", data)
        self.assertIn("Invalid Employee ID", data["error"])

    def test_inactive_account_rejected(self):
        """Inactive user account must be rejected with 403."""
        res = self.client.post("/api/auth/login", json={
            "employee_id": "MNE999",
            "role": "worker",
            "password": "anypassword"
        })
        self.assertEqual(res.status_code, 403)
        data = res.get_json()
        self.assertIn("This account is not active", data["error"])

    def test_role_mismatch_rejected(self):
        """Selected role does not match stored database role -> reject 401."""
        # MNE003 is 'manager', but user selects 'worker'
        res = self.client.post("/api/auth/login", json={
            "employee_id": "MNE003",
            "role": "worker",
            "password": "correctpassword"
        })
        self.assertEqual(res.status_code, 401)
        data = res.get_json()
        self.assertEqual(data["error"], "The selected role does not match this account.")

    @patch("requests.post")
    def test_supabase_auth_success_with_matching_uid(self, mock_post):
        """Valid credentials + correct role + matching Supabase UID -> login succeeds."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "access_token": "mock.jwt.token",
            "refresh_token": "mock.refresh.token",
            "user": {"id": "mock-worker-sb-uid-1"}
        }
        mock_post.return_value = mock_response

        res = self.client.post("/api/auth/login", json={
            "employee_id": "MNE001",
            "role": "worker",
            "password": "worker123"
        })
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data["user"]["employee_id"], "MNE001")
        self.assertEqual(data["user"]["role"], "worker")
        self.assertIn("csrf_token", data)

        # Check cookies set
        set_cookies = res.headers.getlist("Set-Cookie")
        cookie_names = [c.split("=")[0] for c in set_cookies]
        self.assertTrue(any("sb_access_token" in c for c in cookie_names))
        self.assertTrue(any("sb_refresh_token" in c for c in cookie_names))
        self.assertTrue(any("csrf_token" in c for c in cookie_names))


    @patch("requests.post")
    def test_supabase_uid_mismatch_rejected(self, mock_post):
        """If returned Supabase UID differs from stored supabase_uid -> reject 401."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "access_token": "mock.jwt.token",
            "refresh_token": "mock.refresh.token",
            "user": {"id": "different-supabase-uid"}
        }
        mock_post.return_value = mock_response

        res = self.client.post("/api/auth/login", json={
            "employee_id": "MNE001",
            "role": "worker",
            "password": "worker123"
        })
        self.assertEqual(res.status_code, 401)
        data = res.get_json()
        self.assertEqual(data["error"], "Invalid Employee ID, role, or password.")

    def test_me_unauthenticated_returns_null(self):
        """Unauthenticated GET /api/auth/me returns user: null."""
        res = self.client.get("/api/auth/me")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertIsNone(data["user"])

    def test_csrf_protection_rejects_missing_token(self):
        """Protected POST endpoints reject requests missing CSRF token."""
        # Set a csrf cookie in the client
        self.client.set_cookie("csrf_token", "valid-csrf-token")
        # Send POST to a state-changing API without X-CSRF-Token header
        res = self.client.post("/api/issues", json={"title": "Test"})
        self.assertEqual(res.status_code, 403)
        data = res.get_json()
        self.assertIn("CSRF", data["error"])

    def test_forgot_password_synthetic_account(self):
        """Synthetic accounts (@mineguard.internal) return clear notice."""
        res = self.client.post("/api/auth/forgot-password", json={
            "email": "mne001@mineguard.internal"
        })
        self.assertEqual(res.status_code, 400)
        data = res.get_json()
        self.assertIn("administrator", data["error"].lower())

    def test_worker_cannot_access_admin_endpoint(self):
        """Worker role cannot access admin-only endpoint."""
        from flask import g
        with self.app.test_request_context("/api/admin/employees"):
            worker = User.query.filter_by(employee_id="MNE001").first()
            g.current_user = worker
            from backend.admin_api import list_employees
            res, status = list_employees()
            self.assertEqual(status, 403)

    @patch("requests.post")
    def test_forgot_password_sends_correct_redirect_to(self, mock_post):
        """The recovery email link must point back at this app (whatever
        host/port it's actually being served from), not some other origin -
        this is the root-cause fix for the localhost:3000 redirect."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {}
        mock_post.return_value = mock_response

        # Deliberately NOT a @mineguard.internal address: forgot_password()
        # correctly rejects those synthetic-account addresses before ever
        # reaching the redirect_to construction this test is actually about
        # (see test_forgot_password_synthetic_account, which covers that
        # rejection). forgot_password() never looks up whether the email
        # belongs to a real user - it works off the raw input for privacy
        # reasons (it must not reveal whether an email is registered) - so
        # any non-synthetic address exercises the code path under test here.
        res = self.client.post("/api/auth/forgot-password", json={
            "email": "worker1@realmail.example.com"
        })
        self.assertEqual(res.status_code, 200)

        self.assertTrue(mock_post.called)
        _, kwargs = mock_post.call_args
        self.assertIn("redirect_to", kwargs.get("params", {}))
        redirect_to = kwargs["params"]["redirect_to"]
        self.assertTrue(redirect_to.endswith("/reset-password"))
        # Must resolve to wherever the app is actually being served from in
        # this request, not a hardcoded/unrelated origin.
        self.assertIn(self.app.config.get("SERVER_NAME") or "localhost", redirect_to)

    @patch("requests.put")
    def test_reset_password_missing_token_rejected(self, mock_put):
        """No access_token in the request -> reject before ever calling Supabase."""
        res = self.client.post("/api/auth/reset-password", json={
            "password": "brandnewpassword123"
        })
        self.assertEqual(res.status_code, 400)
        self.assertFalse(mock_put.called)

    @patch("requests.put")
    def test_reset_password_expired_token_rejected(self, mock_put):
        """Supabase rejecting the recovery access_token (expired/used) surfaces
        a clean error instead of a generic failure."""
        mock_response = MagicMock()
        mock_response.status_code = 401
        mock_response.json.return_value = {"msg": "Token has expired or is invalid"}
        mock_put.return_value = mock_response

        res = self.client.post("/api/auth/reset-password", json={
            "access_token": "expired-recovery-token",
            "password": "brandnewpassword123"
        })
        self.assertEqual(res.status_code, 400)
        data = res.get_json()
        self.assertIn("expired", data["error"].lower())

    @patch("requests.put")
    def test_reset_password_success_updates_local_hash(self, mock_put):
        """A valid recovery access_token updates the Supabase password (via
        Supabase's own validation of the token) and keeps the local
        MineGuard password hash in sync for that user."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "id": "mock-worker-sb-uid-1",
            "email": "worker1@mineguard.internal"
        }
        mock_put.return_value = mock_response

        # This test class's setUp() does not push an app context (unlike
        # TestEmployeeEmailLinking/TestWorkerPass) - only self.client calls
        # implicitly get one via their request context. A bare query here
        # needs its own explicit context, same as the verification block
        # below.
        with self.app.app_context():
            old_hash = User.query.filter_by(employee_id="MNE001").first().password_hash

        res = self.client.post("/api/auth/reset-password", json={
            "access_token": "valid-recovery-token",
            "password": "brandnewpassword123"
        })
        self.assertEqual(res.status_code, 200)

        with self.app.app_context():
            worker = User.query.filter_by(employee_id="MNE001").first()
            self.assertNotEqual(worker.password_hash, old_hash)
            self.assertTrue(worker.check_password("brandnewpassword123"))




if __name__ == "__main__":
    unittest.main()
