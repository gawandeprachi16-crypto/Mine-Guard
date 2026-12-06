import unittest
import io
import os
import json
from unittest.mock import patch
from datetime import datetime
from backend.app import create_app
from backend.models import db, User, Mine, Issue, Attendance, Grievance, Action, AuditLog


class TestWorkerPass(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["MINEGUARD_DATABASE_URL"] = "sqlite:///:memory:"
        os.environ["SUPABASE_URL"] = "https://mockproject.supabase.co"
        os.environ["SUPABASE_ANON_KEY"] = "mock-anon-key"
        os.environ["SUPABASE_SERVICE_ROLE_KEY"] = "mock-service-role-key"

        cls.app = create_app()
        cls.app.config["TESTING"] = True

        with cls.app.app_context():
            db.create_all()

            mine = Mine(name="Test Mine A", latitude=20.7620, longitude=76.6506, geofence_radius_m=500)
            db.session.add(mine)
            db.session.commit()

            worker = User(
                employee_id="MNE001",
                name="Suresh Yadav",
                email="worker1@mineguard.internal",
                password_hash="testhash",
                role="worker",
                status="Active",
                mine_id=mine.id,
                supabase_uid="mock-worker-uid-1"
            )
            manager = User(
                employee_id="MNE003",
                name="Manager One",
                email="manager1@mineguard.internal",
                password_hash="testhash",
                role="manager",
                status="Active",
                mine_id=mine.id,
                supabase_uid="mock-manager-uid-3"
            )
            db.session.add_all([worker, manager])
            db.session.commit()
            cls.mine_id = mine.id

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()

    def tearDown(self):
        self.ctx.pop()

    def _login(self, client, employee_id, role, uid):
        """Logs in for real and lets the test client hold onto whatever
        session cookie /login actually issues. Deliberately does NOT patch
        the session-verification function - a previous version of this test
        did, which meant every "authenticated" request below was verified
        against a mocked-out check rather than the real one. That's exactly
        the kind of gap that let a broken session (the real login response
        was never actually re-verifiable on the next request) go unnoticed:
        every test still passed because verification itself was faked."""
        with patch("requests.post") as mock_post:
            mock_post.return_value.status_code = 200
            mock_post.return_value.json.return_value = {
                "access_token": "mock-provider-token",
                "refresh_token": "mock-provider-refresh",
                "user": {"id": uid}
            }
            res = client.post("/api/auth/login", json={
                "employee_id": employee_id,
                "role": role,
                "password": "correctpassword"
            })
            self.assertEqual(res.status_code, 200, f"Login failed: {res.get_json()}")
            csrf_token = res.get_json().get("csrf_token")
            # NOTE: no manual cookie-setting here - the test client already
            # captured whatever Set-Cookie the real /login response sent.
            return csrf_token

    def test_worker_dashboard_api_counts_and_issues(self):
        """Worker dashboard returns scoped counts and recent issues."""
        client = self.app.test_client()
        csrf = self._login(client, "MNE001", "worker", "mock-worker-uid-1")
        res = client.get("/api/dashboard")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertIn("counts", data)
        self.assertIn("recent_issues", data)
        self.assertIn("trend", data)
        self.assertIn("requires_attention", data)

    def test_session_actually_persists_after_login(self):
        """Regression test for the real root cause: a successful /login
        response must leave the browser able to make an authenticated
        request immediately afterwards (e.g. GET /api/auth/me), using
        nothing but the cookies /login itself set."""
        client = self.app.test_client()
        self._login(client, "MNE001", "worker", "mock-worker-uid-1")
        res = client.get("/api/auth/me")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertIsNotNone(data["user"])
        self.assertEqual(data["user"]["employee_id"], "MNE001")

    def test_worker_report_issue_and_evidence_flow(self):
        """Worker reports issue with photo, Manager views and downloads exact evidence."""
        client_worker = self.app.test_client()
        csrf_worker = self._login(client_worker, "MNE001", "worker", "mock-worker-uid-1")

        img_bytes = b"\xFF\xD8\xFF\xE0\x00\x10JFIF\x00\x01\x01\x01\x00`\x00`\x00\x00\xFF\xDB\x00C\x00\x08\x06\x06\x07\x06\x05\x08\x07\x07\x07\t\t\x08\n\x0c\x14\r\x0c\x0b\x0b\x0c\x19\x12\x13\x0f\x14\x1d\x1a\x1f\x1e\x1d\x1a\x1c\x1c $.' \",#\x1c\x1c(7),01444\x1f'9=82<.342\xFF\xC0\x00\x0b\x08\x00\x01\x00\x01\x01\x01\x11\x00\xFF\xC4\x00\x1f\x00\x00\x01\x05\x01\x01\x01\x01\x01\x01\x00\x00\x00\x00\x00\x00\x00\x00\x01\x02\x03\x04\x05\x06\x07\x08\t\n\x0b\xFF\xDA\x00\x08\x01\x01\x00\x00?\x00\xbf\x00\xFF\xD9"

        post_data = {
            "category": "Safety",
            "severity": "High",
            "description": "Loose boulder near pit haul road",
            "location_text": "Mine A - Haul Road North",
            "latitude": "20.7620",
            "longitude": "76.6506",
            "captured_at": "2026-09-09T16:00:00",
            "evidence": (io.BytesIO(img_bytes), "haul_road_hazard.jpg", "image/jpeg")
        }

        res = client_worker.post("/api/issues", data=post_data, headers={"X-CSRF-Token": csrf_worker}, content_type="multipart/form-data")
        self.assertEqual(res.status_code, 201)
        issue = res.get_json()["issue"]
        issue_id = issue["id"]
        photo_path = issue["photo_path"]
        self.assertIsNotNone(photo_path)
        self.assertEqual(issue["status"], "OPEN")
        self.assertIsNone(issue["assigned_to"])

        # Manager views issue
        client_mgr = self.app.test_client()
        csrf_mgr = self._login(client_mgr, "MNE003", "manager", "mock-manager-uid-3")
        res_mgr = client_mgr.get(f"/api/issues/{issue_id}")
        self.assertEqual(res_mgr.status_code, 200)
        mgr_issue = res_mgr.get_json()["issue"]
        self.assertEqual(mgr_issue["photo_path"], photo_path)

        # Retrieve evidence via /uploads/<photo_path>
        res_file = client_mgr.get(f"/uploads/{photo_path}")
        self.assertEqual(res_file.status_code, 200)
        self.assertEqual(len(res_file.data), len(img_bytes))

    def test_worker_attendance_security(self):
        """Worker attendance is strictly self-scoped and cannot mark others."""
        client = self.app.test_client()
        csrf_worker = self._login(client, "MNE001", "worker", "mock-worker-uid-1")

        # Worker cannot mark attendance for another employee
        res_illegal = client.post("/api/attendance/mark", json={
            "user_id": 2,
            "status": "Present"
        }, headers={"X-CSRF-Token": csrf_worker})
        self.assertEqual(res_illegal.status_code, 403)

        # Worker can check in for self with GPS
        res_checkin = client.post("/api/attendance/check-in", json={
            "lat": 20.7620,
            "lng": 76.6506
        }, headers={"X-CSRF-Token": csrf_worker})
        self.assertIn(res_checkin.status_code, (201, 409))

        # Today's attendance endpoint returns record
        res_today = client.get("/api/attendance/today")
        self.assertEqual(res_today.status_code, 200)
        self.assertIn("attendance", res_today.get_json())

    def test_worker_grievance_submission(self):
        """Worker can submit a grievance with real GPS."""
        client = self.app.test_client()
        csrf_worker = self._login(client, "MNE001", "worker", "mock-worker-uid-1")
        res = client.post("/api/grievances", json={
            "category": "Safety Equipment",
            "description": "Safety boots replacement request",
            "is_anonymous": False,
            "latitude": 20.7620,
            "longitude": 76.6506
        }, headers={"X-CSRF-Token": csrf_worker})
        self.assertEqual(res.status_code, 201)
        data = res.get_json()["grievance"]
        self.assertEqual(data["category"], "Safety Equipment")
        self.assertEqual(data["status"], "SUBMITTED")


if __name__ == "__main__":
    unittest.main()
