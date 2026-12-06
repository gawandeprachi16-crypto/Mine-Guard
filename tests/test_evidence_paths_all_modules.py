import unittest
import os
import shutil
import tempfile
from unittest.mock import patch
from backend.app import create_app
from backend.models import db, User, Mine, Grievance


class TestEvidenceLegacyPathsAllModules(unittest.TestCase):
    """Regression coverage proving the legacy-path normalization fallback in
    backend/views.py::_find_evidence_record is generalized across every
    evidence-bearing model, not just Issue.photo_path (see
    tests/test_worker_evidence_paths.py for the original Issue-only
    coverage). Grievance.evidence_path is used here as the representative
    "other module" case.
    """

    @classmethod
    def setUpClass(cls):
        cls.upload_dir = tempfile.mkdtemp(prefix="mineguard_test_uploads_")
        cls._prev_upload_dir_env = os.environ.get("MINEGUARD_UPLOAD_DIR")
        os.environ["MINEGUARD_DATABASE_URL"] = "sqlite:///:memory:"
        os.environ["MINEGUARD_UPLOAD_DIR"] = cls.upload_dir
        os.environ["SUPABASE_URL"] = "https://mockproject.supabase.co"
        os.environ["SUPABASE_ANON_KEY"] = "mock-anon-key"
        os.environ["SUPABASE_SERVICE_ROLE_KEY"] = "mock-service-role-key"

        cls.app = create_app()
        cls.app.config["TESTING"] = True

        with cls.app.app_context():
            db.create_all()

            mine_a = Mine(name="Test Mine A")
            mine_b = Mine(name="Test Mine B")
            db.session.add_all([mine_a, mine_b])
            db.session.commit()

            worker_a = User(
                employee_id="MNE010", name="Worker A2", email="workera2@mineguard.internal",
                password_hash="testhash", role="worker", status="Active",
                mine_id=mine_a.id, supabase_uid="mock-worker-a2-uid",
            )
            worker_b = User(
                employee_id="MNE011", name="Worker B2", email="workerb2@mineguard.internal",
                password_hash="testhash", role="worker", status="Active",
                mine_id=mine_b.id, supabase_uid="mock-worker-b2-uid",
            )
            db.session.add_all([worker_a, worker_b])
            db.session.commit()

            def _mkgrievance(code, evidence_path):
                g = Grievance(
                    code=code, worker_id=worker_a.id, mine_id=mine_a.id,
                    category="Workplace", description="test", evidence_path=evidence_path,
                    status="SUBMITTED",
                )
                db.session.add(g)
                return g

            _mkgrievance("GRV-BARE", "grv_bare.jpg")
            _mkgrievance("GRV-UNIX", "uploads/grv_unix.jpg")
            _mkgrievance("GRV-WIN", "uploads\\grv_win.jpg")
            db.session.commit()

        for bare_name in ("grv_bare.jpg", "grv_unix.jpg", "grv_win.jpg"):
            with open(os.path.join(cls.upload_dir, bare_name), "wb") as f:
                f.write(b"fake-jpeg-bytes")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.upload_dir, ignore_errors=True)
        if cls._prev_upload_dir_env is None:
            os.environ.pop("MINEGUARD_UPLOAD_DIR", None)
        else:
            os.environ["MINEGUARD_UPLOAD_DIR"] = cls._prev_upload_dir_env

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()

    def tearDown(self):
        self.ctx.pop()

    def _login(self, client, employee_id, role, uid):
        with patch("requests.post") as mock_post:
            mock_post.return_value.status_code = 200
            mock_post.return_value.json.return_value = {
                "access_token": "mock-provider-token",
                "refresh_token": "mock-provider-refresh",
                "user": {"id": uid},
            }
            res = client.post("/api/auth/login", json={
                "employee_id": employee_id, "role": role, "password": "correctpassword",
            })
            self.assertEqual(res.status_code, 200, f"Login failed: {res.get_json()}")

    def test_grievance_bare_filename_resolves(self):
        client = self.app.test_client()
        self._login(client, "MNE010", "worker", "mock-worker-a2-uid")
        res = client.get("/uploads/grv_bare.jpg")
        self.assertEqual(res.status_code, 200)

    def test_grievance_legacy_unix_prefixed_path_resolves(self):
        client = self.app.test_client()
        self._login(client, "MNE010", "worker", "mock-worker-a2-uid")
        res = client.get("/uploads/grv_unix.jpg")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data, b"fake-jpeg-bytes")

    def test_grievance_legacy_windows_backslash_path_resolves(self):
        client = self.app.test_client()
        self._login(client, "MNE010", "worker", "mock-worker-a2-uid")
        res = client.get("/uploads/grv_win.jpg")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data, b"fake-jpeg-bytes")

    def test_other_mine_worker_cannot_access_grievance_evidence(self):
        client = self.app.test_client()
        self._login(client, "MNE011", "worker", "mock-worker-b2-uid")
        for filename in ("grv_bare.jpg", "grv_unix.jpg", "grv_win.jpg"):
            res = client.get(f"/uploads/{filename}")
            self.assertEqual(res.status_code, 404, f"{filename} should not be accessible to Mine B's worker")


if __name__ == "__main__":
    unittest.main()
