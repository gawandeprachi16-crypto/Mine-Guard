import unittest
import os
import shutil
import tempfile
from unittest.mock import patch
from backend.app import create_app
from backend.models import db, User, Mine, Issue


class TestWorkerEvidenceLegacyPaths(unittest.TestCase):
    """Regression coverage for the "Worker evidence shows Evidence
    unavailable" bug: legacy Issue.photo_path values that aren't already a
    bare filename (a directory prefix, or Windows-style backslashes) must
    still resolve through GET /uploads/<filename>, without ever touching the
    database. See backend/views.py:_evidence_owner and
    backend/utils.py:normalize_evidence_filename.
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
                employee_id="MNE001", name="Worker A", email="workera@mineguard.internal",
                password_hash="testhash", role="worker", status="Active",
                mine_id=mine_a.id, supabase_uid="mock-worker-a-uid",
            )
            worker_b = User(
                employee_id="MNE002", name="Worker B", email="workerb@mineguard.internal",
                password_hash="testhash", role="worker", status="Active",
                mine_id=mine_b.id, supabase_uid="mock-worker-b-uid",
            )
            db.session.add_all([worker_a, worker_b])
            db.session.commit()
            cls.mine_a_id = mine_a.id
            cls.mine_b_id = mine_b.id

            def _mkissue(code, photo_path):
                issue = Issue(
                    code=code, reported_by=worker_a.id, mine_id=mine_a.id,
                    category="Safety", description="test", severity="High",
                    photo_path=photo_path, status="OPEN",
                )
                db.session.add(issue)
                return issue

            # 1. Already-bare filename (current, correct format).
            _mkissue("ISS-BARE", "evidence_bare.jpg")
            # 2. Legacy Unix-style directory-prefixed path.
            _mkissue("ISS-UNIX", "uploads/evidence_unix.jpg")
            # 3. Legacy Windows-style backslashed path.
            _mkissue("ISS-WIN", "uploads\\evidence_win.jpg")
            # An Issue whose photo_path points at a file that was never
            # actually written to disk (data problem, not a path-format one).
            _mkissue("ISS-GONE", "evidence_gone.jpg")
            db.session.commit()

        # Physical files only exist under their bare names - exactly what a
        # correct fix must resolve every one of the three DB formats above
        # to. ISS-GONE's file is deliberately never created.
        for bare_name in ("evidence_bare.jpg", "evidence_unix.jpg", "evidence_win.jpg"):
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

    def test_bare_filename_resolves(self):
        """1. filename.jpg - the current, correct format - still works."""
        client = self.app.test_client()
        self._login(client, "MNE001", "worker", "mock-worker-a-uid")
        res = client.get("/uploads/evidence_bare.jpg")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data, b"fake-jpeg-bytes")

    def test_legacy_unix_prefixed_path_resolves(self):
        """2. DB stores 'uploads/filename.jpg' - the exact-match lookup
        misses, but the normalized fallback must still find it."""
        client = self.app.test_client()
        self._login(client, "MNE001", "worker", "mock-worker-a-uid")
        res = client.get("/uploads/evidence_unix.jpg")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data, b"fake-jpeg-bytes")

    def test_legacy_windows_backslash_path_resolves(self):
        """3. DB stores 'uploads\\\\filename.jpg' (Windows-style)."""
        client = self.app.test_client()
        self._login(client, "MNE001", "worker", "mock-worker-a-uid")
        res = client.get("/uploads/evidence_win.jpg")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data, b"fake-jpeg-bytes")

    def test_missing_evidence_returns_404(self):
        """4. A filename with no matching record, and a record whose file
        was never actually written to disk, both cleanly 404 (never a
        raw 500/traceback) - the frontend renders this as "Evidence
        unavailable"."""
        client = self.app.test_client()
        self._login(client, "MNE001", "worker", "mock-worker-a-uid")

        res_unknown = client.get("/uploads/no_such_file_at_all.jpg")
        self.assertEqual(res_unknown.status_code, 404)

        res_gone = client.get("/uploads/evidence_gone.jpg")
        self.assertEqual(res_gone.status_code, 404)

    def test_other_mine_worker_cannot_access_evidence(self):
        """5. A user with no relationship to Mine A (not the reporter, not
        assigned, no mine access grant) cannot fetch Mine A's evidence -
        including via the legacy-path fallback."""
        client = self.app.test_client()
        self._login(client, "MNE002", "worker", "mock-worker-b-uid")

        for filename in ("evidence_bare.jpg", "evidence_unix.jpg", "evidence_win.jpg"):
            res = client.get(f"/uploads/{filename}")
            self.assertEqual(res.status_code, 404, f"{filename} should not be accessible to Mine B's worker")

    def test_unauthenticated_request_returns_404(self):
        """No session at all is also a 404, not a redirect/401 (see
        uploaded_file()'s existing "never confirm existence" behavior)."""
        client = self.app.test_client()
        res = client.get("/uploads/evidence_bare.jpg")
        self.assertEqual(res.status_code, 404)


if __name__ == "__main__":
    unittest.main()
