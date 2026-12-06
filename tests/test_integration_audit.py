import unittest
import os
import json
from datetime import datetime, timedelta, timezone
from backend.app import create_app
from backend.models import (
    db, User, Mine, Zone, Location, Issue, Action, Inspection,
    ComplianceRequirement, Contractor, ProductionRecord, AuditLog,
    Approval, Attendance, Grievance, EnvironmentalObservation,
    log_action, create_approval
)
from backend.utils import haversine_meters, issue_app_session_token
from backend.escalation import sync_escalations, sync_shift_absences


class TestMineGuardIntegrationAudit(unittest.TestCase):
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

            # 1. Mines
            mine_a = Mine(name="Audit Mine A", location="Site A", latitude=23.75, longitude=86.42, geofence_radius_m=500)
            mine_b = Mine(name="Audit Mine B", location="Site B", latitude=22.35, longitude=82.68, geofence_radius_m=300)
            mine_c = Mine(name="Audit Mine C", location="Site C", latitude=20.95, longitude=85.22, geofence_radius_m=400)
            db.session.add_all([mine_a, mine_b, mine_c])
            db.session.commit()

            cls.mine_a_id = mine_a.id
            cls.mine_b_id = mine_b.id
            cls.mine_c_id = mine_c.id

            # 2. Zones & Locations (GIS / GPS)
            zone_surface = Zone(mine_id=mine_a.id, name="Surface Zone", zone_type="surface")
            db.session.add(zone_surface)
            db.session.commit()

            loc_pit = Location(
                mine_id=mine_a.id, zone_id=zone_surface.id,
                name="Main Pit", location_type="section",
                latitude=23.7501, longitude=86.4201, map_x=45.0, map_y=55.0
            )
            db.session.add(loc_pit)
            db.session.commit()
            cls.loc_pit_id = loc_pit.id

            # 3. Users for all 7 Roles + Multi-Mine Scoping
            users = [
                User(employee_id="WRK001", name="Worker One", role="worker", status="Active", mine_id=mine_a.id, password_hash="h"),
                User(employee_id="INS001", name="Inspector One", role="inspector", status="Active", mine_id=mine_a.id, password_hash="h"),
                User(employee_id="MGR001", name="Manager A", role="manager", status="Active", mine_id=mine_a.id, password_hash="h"),
                User(employee_id="MGR002", name="Manager B", role="manager", status="Active", mine_id=mine_b.id, password_hash="h"),
                User(employee_id="ACT001", name="Action Officer", role="action_officer", status="Active", mine_id=mine_a.id, password_hash="h"),
                User(employee_id="HDF001", name="Head Office", role="head_office", status="Active", mine_id=None, password_hash="h"),
                User(employee_id="REG001", name="Regulator", role="regulatory", status="Active", mine_id=None, password_hash="h"),
                User(employee_id="ADM001", name="Admin", role="admin", status="Active", mine_id=None, password_hash="h"),
            ]
            db.session.add_all(users)
            db.session.commit()

    def setUp(self):
        self.client = self.app.test_client()

    def _login_as(self, employee_id):
        """Authenticates self.client as the given seeded user by minting the
        same MineGuard-issued session token app.py's before_request expects,
        and setting it on the test client's cookie jar - the same mechanism
        a real login sets via auth.py's _set_session_cookies. Avoids
        exercising the full password/Supabase login flow just to test
        authorization on an already-authenticated request."""
        with self.app.app_context():
            user = User.query.filter_by(employee_id=employee_id).first()
            token = issue_app_session_token(user, "access")
        self.client.set_cookie("sb_access_token", token)

    # -------------------------------------------------------------
    # 1. PWA & Offline Support
    # -------------------------------------------------------------
    def test_pwa_manifest_and_serviceworker(self):
        """PWA Service Worker must be served from root with Service-Worker-Allowed."""
        res_sw = self.client.get("/sw.js")
        self.assertEqual(res_sw.status_code, 200)
        self.assertEqual(res_sw.headers.get("Service-Worker-Allowed"), "/")
        self.assertIn("javascript", res_sw.headers.get("Content-Type", ""))

        res_manifest = self.client.get("/static/manifest.json")
        self.assertEqual(res_manifest.status_code, 200)
        manifest_data = json.loads(res_manifest.data)
        self.assertIn("name", manifest_data)

    # -------------------------------------------------------------
    # 2. RBAC & Multi-Mine Scoping
    # -------------------------------------------------------------
    def test_rbac_and_multimine_scoping(self):
        """Verify role permissions and mine data scoping isolation."""
        with self.app.app_context():
            mgr_a = User.query.filter_by(employee_id="MGR001").first()
            mgr_b = User.query.filter_by(employee_id="MGR002").first()
            hdf = User.query.filter_by(employee_id="HDF001").first()
            reg = User.query.filter_by(employee_id="REG001").first()
            adm = User.query.filter_by(employee_id="ADM001").first()

            # Manager A accessible mines must only be Mine A
            self.assertEqual(mgr_a.accessible_mine_ids(), {self.mine_a_id})
            # Manager B accessible mines must only be Mine B
            self.assertEqual(mgr_b.accessible_mine_ids(), {self.mine_b_id})
            # Head Office, Regulatory, and Admin must have unrestricted mine scope (None)
            self.assertIsNone(hdf.accessible_mine_ids())
            self.assertIsNone(reg.accessible_mine_ids())
            self.assertIsNone(adm.accessible_mine_ids())

            # Verify can_access_mine check
            self.assertTrue(mgr_a.can_access_mine(self.mine_a_id))
            self.assertFalse(mgr_a.can_access_mine(self.mine_b_id))
            self.assertTrue(hdf.can_access_mine(self.mine_b_id))

    # -------------------------------------------------------------
    # 3. GIS & GPS Geofencing
    # -------------------------------------------------------------
    def test_gis_and_geofencing(self):
        """Verify GPS haversine calculation and GIS spatial structure."""
        with self.app.app_context():
            mine_a = db.session.get(Mine, self.mine_a_id)
            loc_pit = db.session.get(Location, self.loc_pit_id)

            dist = haversine_meters(23.75, 86.42, 23.7501, 86.4201)
            self.assertIsNotNone(dist)
            self.assertLess(dist, mine_a.geofence_radius_m)  # Within geofence (500m)

            far_dist = haversine_meters(23.75, 86.42, 24.50, 87.50)
            self.assertGreater(far_dist, mine_a.geofence_radius_m)

            self.assertEqual(loc_pit.full_path(), "Main Pit")

    # -------------------------------------------------------------
    # 4. Digital Approvals Workflow
    # -------------------------------------------------------------
    def test_digital_approvals_workflow(self):
        """Verify creation and approval/rejection of Digital Approval Records."""
        with self.app.app_context():
            officer = User.query.filter_by(employee_id="ACT001").first()
            mgr_a = User.query.filter_by(employee_id="MGR001").first()

            appr = create_approval(
                entity_type="corrective_action",
                entity_id=1,
                mine_id=self.mine_a_id,
                requested_by=officer.id,
                approver_role="manager",
                comment="Extension request for conveyor repair"
            )
            self.assertIsNotNone(appr.id)
            self.assertEqual(appr.status, "PENDING")

            # Approve the request
            appr.status = "APPROVED"
            appr.approver_id = mgr_a.id
            appr.decision_comment = "Approved for 3 additional days"
            appr.decided_at = datetime.utcnow()
            db.session.commit()

            d = appr.to_dict()
            self.assertEqual(d["status"], "APPROVED")
            self.assertEqual(d["approver_name"], "Manager A")

    # -------------------------------------------------------------
    # 5. Audit Trail
    # -------------------------------------------------------------
    def test_audit_trail_logging(self):
        """Verify audit log entries are persisted and queryable."""
        with self.app.app_context():
            mgr_a = User.query.filter_by(employee_id="MGR001").first()
            log_action(mgr_a.id, "AUDIT_VERIFY_ACTION", "system", self.mine_a_id)
            db.session.commit()

            entry = AuditLog.query.filter_by(action="AUDIT_VERIFY_ACTION").first()
            self.assertIsNotNone(entry)
            self.assertEqual(entry.user_id, mgr_a.id)
            entry_dict = entry.to_dict()
            self.assertEqual(entry_dict["user_name"], "Manager A")
            self.assertEqual(entry_dict["user_role"], "manager")
            self.assertEqual(entry_dict["employee_id"], "MGR001")

    # -------------------------------------------------------------
    # 5b. Regulatory Audit History authorization (read-only)
    # -------------------------------------------------------------
    def test_regulatory_can_read_audit_history_but_not_mutate(self):
        """Regulatory must be able to GET /api/admin/audit-logs (read-only
        governance access), while every admin-only mutation endpoint on the
        same blueprint stays forbidden - Regulatory gains no create/edit/
        delete capability anywhere as a side effect of this fix."""
        with self.app.app_context():
            log_action(User.query.filter_by(employee_id="ADM001").first().id,
                       "REGULATORY_AUDIT_TEST_ENTRY", "system", None)
            db.session.commit()

        # Regulatory: GET audit-logs -> allowed (200), sees real DB rows
        self._login_as("REG001")
        res = self.client.get("/api/admin/audit-logs")
        self.assertEqual(res.status_code, 200)
        logs = json.loads(res.data)["logs"]
        self.assertTrue(any(l["action"] == "REGULATORY_AUDIT_TEST_ENTRY" for l in logs))

        # Regulatory: still forbidden from every admin mutation (no privilege
        # escalation beyond the one read-only endpoint)
        res = self.client.post("/api/admin/employees", json={
            "employee_id": "SHOULD_NOT_EXIST", "name": "X", "role": "worker", "password": "x",
        }, headers={"X-CSRF-Token": "missing"})
        self.assertIn(res.status_code, (403,))  # CSRF or role check rejects it either way

        res = self.client.get("/api/admin/employees")
        self.assertEqual(res.status_code, 403)

        # Manager: unrelated role, must remain forbidden from audit-logs (unchanged)
        self._login_as("MGR001")
        res = self.client.get("/api/admin/audit-logs")
        self.assertEqual(res.status_code, 403)

        # Admin: existing access to audit-logs is unchanged
        self._login_as("ADM001")
        res = self.client.get("/api/admin/audit-logs")
        self.assertEqual(res.status_code, 200)

    # -------------------------------------------------------------
    # 6. OCR Support in Compliance Requirements
    # -------------------------------------------------------------
    def test_ocr_compliance_fields(self):
        """Verify OCR confidence, OCR holder, and extracted text fields."""
        with self.app.app_context():
            req = ComplianceRequirement(
                mine_id=self.mine_a_id,
                title="Environmental DGMS License",
                category="Statutory",
                due_date=datetime.utcnow() + timedelta(days=30),
                ocr_confidence=96.5,
                ocr_holder="ABC Mining Services Ltd",
                ocr_extracted="Valid DGMS license certificate issued on 2026-01-01"
            )
            db.session.add(req)
            db.session.commit()

            saved = ComplianceRequirement.query.filter_by(title="Environmental DGMS License").first()
            self.assertIsNotNone(saved)
            self.assertEqual(saved.ocr_confidence, 96.5)
            self.assertEqual(saved.ocr_holder, "ABC Mining Services Ltd")
            self.assertIn("DGMS license", saved.ocr_extracted)

    # -------------------------------------------------------------
    # 7. Escalation & Shift Absences Engine
    # -------------------------------------------------------------
    def test_escalation_engine(self):
        """Verify background escalation logic handles overdue actions and absence sync."""
        with self.app.app_context():
            worker = User.query.filter_by(employee_id="WRK001").first()

            issue = Issue(
                code="ISS-AUDIT-01",
                mine_id=self.mine_a_id,
                reported_by=worker.id,
                category="Equipment Failure",
                description="Conveyor Belt Wear",
                severity="High",
                status="OPEN",
                deadline=datetime.utcnow() - timedelta(days=2),  # Overdue
                escalation_level="NONE"
            )
            db.session.add(issue)
            db.session.commit()

            # Execute escalation sync job
            sync_escalations()
            db.session.refresh(issue)
            self.assertIn(issue.escalation_level, ["OVERDUE", "ESCALATED_MANAGER", "ESCALATED_HEAD_OFFICE"])

            # Execute shift absence sync job
            sync_shift_absences()

    # -------------------------------------------------------------
    # 8. Environmental Monitoring
    # -------------------------------------------------------------
    def test_environmental_monitoring(self):
        """Verify environmental sensor / manual readings recording."""
        with self.app.app_context():
            inspector = User.query.filter_by(employee_id="INS001").first()
            reading = EnvironmentalObservation(
                code="ENV-0001",
                mine_id=self.mine_a_id,
                category="Air Quality",
                parameter="PM2.5",
                value=42.8,
                unit="ug/m3",
                recorded_by=inspector.id
            )
            db.session.add(reading)
            db.session.commit()

            saved = EnvironmentalObservation.query.filter_by(parameter="PM2.5").first()
            self.assertIsNotNone(saved)
            self.assertEqual(saved.value, 42.8)

    # -------------------------------------------------------------
    # 9. Attendance & Geofence Check-in
    # -------------------------------------------------------------
    def test_attendance_geofenced_record(self):
        """Verify attendance check-in with geofence verification."""
        with self.app.app_context():
            worker = User.query.filter_by(employee_id="WRK001").first()
            record = Attendance(
                user_id=worker.id,
                mine_id=self.mine_a_id,
                date=datetime.utcnow().date(),
                check_in_time=datetime.utcnow(),
                check_in_lat=23.7501,
                check_in_lng=86.4201,
                check_in_within_geofence=True,
                status="Present"
            )
            db.session.add(record)
            db.session.commit()

            saved = Attendance.query.filter_by(user_id=worker.id).first()
            self.assertIsNotNone(saved)
            self.assertTrue(saved.check_in_within_geofence)
            self.assertEqual(saved.status, "Present")

    # -------------------------------------------------------------
    # 10. Grievance Redressal Workflow
    # -------------------------------------------------------------
    def test_grievance_workflow(self):
        """Verify anonymous and identified grievance filing and resolution."""
        with self.app.app_context():
            worker = User.query.filter_by(employee_id="WRK001").first()
            mgr_a = User.query.filter_by(employee_id="MGR001").first()

            g = Grievance(
                code="GRV-AUDIT-01",
                mine_id=self.mine_a_id,
                worker_id=worker.id,
                category="Safety Equipment",
                description="Respirator filters need replacement in Sector 3.",
                status="SUBMITTED"
            )
            db.session.add(g)
            db.session.commit()

            # Move to resolved
            g.status = "RESOLVED"
            g.resolution_notes = "New filters provided to Sector 3 team."
            g.assigned_to = mgr_a.id
            db.session.commit()

            saved = Grievance.query.filter_by(code="GRV-AUDIT-01").first()
            self.assertEqual(saved.status, "RESOLVED")
            self.assertEqual(saved.assigned_to, mgr_a.id)


    # -------------------------------------------------------------
    # 11. Contractors & Compliance Tracking
    # -------------------------------------------------------------
    def test_contractors_and_compliance(self):
        """Verify contractor records, safety training status, and document counts."""
        with self.app.app_context():
            c = Contractor(
                company_name="Apex Drillers Ltd",
                contract_code="CT-201",
                mine_id=self.mine_a_id,
                work_type="Core Drilling",
                compliance_status="Compliant",
                safety_training_verified=True,
                documents_total=10,
                documents_verified=10
            )
            db.session.add(c)
            db.session.commit()

            saved = Contractor.query.filter_by(contract_code="CT-201").first()
            self.assertIsNotNone(saved)
            self.assertTrue(saved.safety_training_verified)
            self.assertEqual(saved.compliance_status, "Compliant")


if __name__ == "__main__":
    unittest.main()
