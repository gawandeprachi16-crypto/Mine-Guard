from datetime import datetime, timezone
from flask_sqlalchemy import SQLAlchemy

from werkzeug.security import generate_password_hash, check_password_hash

db = SQLAlchemy()

def iso_utc(dt):
    """Serializes a naive-UTC datetime (everything in this app is stored via
    datetime.utcnow(), never timezone-aware) as an unambiguous UTC instant -
    i.e. with a trailing 'Z'. This is the one centralized fix for the app's
    timezone handling: without the 'Z', JS's `new Date(...)` on the frontend
    parses the string as browser-LOCAL time instead of UTC, silently
    corrupting every displayed timestamp by the viewer's UTC offset. Every
    to_dict() for a true instant (created_at, check_in_time, deadline, etc.)
    must go through this - never call dt.isoformat() directly on a DateTime
    column. Plain calendar-date columns (Contractor.start_date/end_date,
    ProductionRecord.date, Attendance.date) are NOT instants and should keep
    using dt.isoformat() as-is (no time component, so there's nothing for a
    timezone to shift) - the frontend's fmtDate() has a matching special case
    for those so a due-date typed as "2026-09-10" never rolls to a different
    calendar day because of the IST conversion.
    Display conversion to Asia/Kolkata happens only in the frontend
    (fmtDate/fmtDateTime in app.js) - the backend/DB always stays in UTC."""
    if dt is None:
        return None
    if dt.tzinfo is not None:  # defensive - everything in this app should already be naive-UTC
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt.replace(microsecond=0).isoformat() + "Z"

ROLES = ["worker", "inspector", "manager", "action_officer", "head_office", "regulatory", "admin"]
ISSUE_STATUSES = ["OPEN", "ASSIGNED", "IN_PROGRESS", "COMPLETED", "VERIFICATION", "CLOSED"]
SEVERITIES = ["Low", "Medium", "High"]
ESCALATION_LEVELS = ["NONE", "DUE_SOON", "OVERDUE", "ESCALATED_MANAGER", "ESCALATED_HEAD_OFFICE"]


class Mine(db.Model):
    __tablename__ = "mines"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False, unique=True)
    location = db.Column(db.String(200))
    latitude = db.Column(db.Float)
    longitude = db.Column(db.Float)
    geofence_radius_m = db.Column(db.Integer)  # attendance geofence radius in metres; None = not configured, no enforcement

    def to_dict(self):
        return {"id": self.id, "name": self.name, "location": self.location,
                "latitude": self.latitude, "longitude": self.longitude,
                "geofence_radius_m": self.geofence_radius_m}


class Zone(db.Model):
    """Top-level spatial grouping within a mine, e.g. North Zone, Processing Zone."""
    __tablename__ = "zones"
    id = db.Column(db.Integer, primary_key=True)
    mine_id = db.Column(db.Integer, db.ForeignKey("mines.id"), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    zone_type = db.Column(db.String(60))  # surface / underground / processing / admin

    mine = db.relationship("Mine", foreign_keys=[mine_id])

    def to_dict(self):
        return {"id": self.id, "mine_id": self.mine_id, "name": self.name, "zone_type": self.zone_type}


class Location(db.Model):
    """A node in the spatial hierarchy: Mine -> Zone -> Section/Facility -> Equipment.
    Self-referencing via parent_location_id so the tree can go as deep as needed.
    map_x / map_y (0-100) place the node on the schematic mine-map SVG; latitude/
    longitude hold real-world GPS if/when it's known."""
    __tablename__ = "locations"
    id = db.Column(db.Integer, primary_key=True)
    mine_id = db.Column(db.Integer, db.ForeignKey("mines.id"), nullable=False)
    zone_id = db.Column(db.Integer, db.ForeignKey("zones.id"))
    parent_location_id = db.Column(db.Integer, db.ForeignKey("locations.id"))
    name = db.Column(db.String(120), nullable=False)
    location_type = db.Column(db.String(60))  # section / facility / equipment / room
    latitude = db.Column(db.Float)
    longitude = db.Column(db.Float)
    map_x = db.Column(db.Float)  # 0-100, schematic map position
    map_y = db.Column(db.Float)

    mine = db.relationship("Mine", foreign_keys=[mine_id])
    zone = db.relationship("Zone", foreign_keys=[zone_id])
    parent = db.relationship("Location", remote_side=[id])

    def to_dict(self):
        return {
            "id": self.id, "mine_id": self.mine_id, "zone_id": self.zone_id,
            "parent_location_id": self.parent_location_id, "name": self.name,
            "location_type": self.location_type, "latitude": self.latitude,
            "longitude": self.longitude, "map_x": self.map_x, "map_y": self.map_y,
            "path": self.full_path(),
        }

    def full_path(self):
        parts = [self.name]
        node = self.parent
        while node is not None:
            parts.append(node.name)
            node = node.parent
        parts.reverse()
        return " / ".join(parts)


class User(db.Model):
    __tablename__ = "users"

    @property
    def is_authenticated(self):
        return True

    @property
    def is_anonymous(self):
        return False

    @property
    def is_active(self):
        return self.status == "Active"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.String(40), unique=True, nullable=False, index=True)
    supabase_uid = db.Column(db.String(36), unique=True, nullable=True, index=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120))
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(30), nullable=False)
    mine_id = db.Column(db.Integer, db.ForeignKey("mines.id"))
    contractor_id = db.Column(db.Integer, db.ForeignKey("contractors.id"))
    department = db.Column(db.String(80))
    status = db.Column(db.String(20), default="Active")  # Active / Inactive
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    mine = db.relationship("Mine", foreign_keys=[mine_id])
    contractor = db.relationship("Contractor", foreign_keys=[contractor_id])


    def set_password(self, raw):
        self.password_hash = generate_password_hash(raw)

    def check_password(self, raw):
        return check_password_hash(self.password_hash, raw)

    def to_dict(self):
        return {
            "id": self.id,
            "employee_id": self.employee_id,
            "name": self.name,
            "email": self.email,
            "role": self.role,
            "mine_id": self.mine_id,
            "mine_name": self.mine.name if self.mine else None,
            "department": self.department,
            "status": self.status,
            "additional_mine_ids": [row.mine_id for row in self.mine_access_rows],
        }

    def accessible_mine_ids(self):
        """Mine IDs this user may see/act on.

        Returns None for head_office, regulatory and admin, meaning
        unrestricted (they see every mine unless a request explicitly filters
        by ?mine_id=). Everyone else is scoped to their primary `mine_id`
        plus any additional mines explicitly granted via `user_mine_access`
        (e.g. a manager who covers two mines, or a regulatory-adjacent
        inspector on loan to another site).
        """
        if self.role in ("head_office", "regulatory", "admin"):
            return None
        ids = {row.mine_id for row in self.mine_access_rows}
        if self.mine_id:
            ids.add(self.mine_id)
        return ids

    def can_access_mine(self, mine_id):
        if mine_id is None:
            return False
        scope = self.accessible_mine_ids()
        return scope is None or mine_id in scope


class UserMineAccess(db.Model):
    """Grants a user visibility/action rights on a mine beyond their primary
    `users.mine_id`. Lets a manager, inspector, or action officer cover more
    than one mine without changing their "home" mine. head_office/regulatory/
    admin don't need rows here - they're unrestricted by role (see
    User.accessible_mine_ids)."""
    __tablename__ = "user_mine_access"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    mine_id = db.Column(db.Integer, db.ForeignKey("mines.id"), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship("User", foreign_keys=[user_id], backref="mine_access_rows")
    mine = db.relationship("Mine", foreign_keys=[mine_id])

    __table_args__ = (db.UniqueConstraint("user_id", "mine_id", name="uq_user_mine_access"),)

    def to_dict(self):
        return {
            "id": self.id, "user_id": self.user_id, "mine_id": self.mine_id,
            "mine_name": self.mine.name if self.mine else None,
        }


class Issue(db.Model):
    __tablename__ = "issues"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20), unique=True, nullable=False)  # ISS-001
    reported_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    mine_id = db.Column(db.Integer, db.ForeignKey("mines.id"), nullable=False)
    location_id = db.Column(db.Integer, db.ForeignKey("locations.id"))
    contractor_id = db.Column(db.Integer, db.ForeignKey("contractors.id"))
    category = db.Column(db.String(40), nullable=False)
    description = db.Column(db.Text, nullable=False)
    severity = db.Column(db.String(20), nullable=False)
    location_text = db.Column(db.String(200))
    latitude = db.Column(db.Float)
    longitude = db.Column(db.Float)
    photo_path = db.Column(db.String(300))
    captured_at = db.Column(db.DateTime)  # timestamp taken from device at capture time
    status = db.Column(db.String(20), default="OPEN")
    assigned_to = db.Column(db.Integer, db.ForeignKey("users.id"))
    deadline = db.Column(db.DateTime)
    escalation_level = db.Column(db.String(30), default="NONE")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    reporter = db.relationship("User", foreign_keys=[reported_by])
    assignee = db.relationship("User", foreign_keys=[assigned_to])
    mine = db.relationship("Mine", foreign_keys=[mine_id])
    location = db.relationship("Location", foreign_keys=[location_id])
    contractor = db.relationship("Contractor", foreign_keys=[contractor_id])
    source_inspection_rel = db.relationship(
        "Inspection",
        primaryjoin="Issue.id == Inspection.issue_id",
        foreign_keys="Inspection.issue_id",
        uselist=False,
        viewonly=True,
    )

    def to_dict(self):
        # An inspection-generated corrective action Issue is linked back from
        # Inspection.issue_id (see inspections_api.assign_inspection_officer).
        # No schema change needed - Issue doesn't need to know about its
        # Inspection at write time, we just look it up here for display.
        source_inspection = self.source_inspection_rel
        return {
            "id": self.id,
            "code": self.code,
            "reported_by": self.reported_by,
            "reporter_name": self.reporter.name if self.reporter else None,
            "reporter_role": self.reporter.role if self.reporter else None,
            "mine_id": self.mine_id,
            "mine_name": self.mine.name if self.mine else None,
            "location_id": self.location_id,
            "location_path": self.location.full_path() if self.location else None,
            "contractor_id": self.contractor_id,
            "contractor_name": self.contractor.company_name if self.contractor else None,
            "category": self.category,
            "description": self.description,
            "severity": self.severity,
            "location_text": self.location_text,
            "latitude": self.latitude,
            "longitude": self.longitude,
            "photo_path": self.photo_path,
            "captured_at": iso_utc(self.captured_at) if self.captured_at else None,
            "status": self.status,
            "assigned_to": self.assigned_to,
            "assignee_name": self.assignee.name if self.assignee else None,
            "deadline": iso_utc(self.deadline) if self.deadline else None,
            "escalation_level": self.escalation_level,
            # "Inspection" only for the corrective-action flow (linked via
            # Inspection.issue_id). A directly-filed report is "Worker
            # Report" or "Inspector Report" based on who actually filed it -
            # inspectors are technically allowed to call POST /issues too
            # (see issues_api.create_issue), even though today's UI only
            # exposes that form to workers.
            "source": (
                "Inspection" if source_inspection
                else "Inspector Report" if self.reporter and self.reporter.role == "inspector"
                else "Worker Report"
            ),
            "inspection_id": source_inspection.id if source_inspection else None,
            "inspection_code": source_inspection.code if source_inspection else None,
            "created_at": iso_utc(self.created_at),
            "updated_at": iso_utc(self.updated_at),
        }


class Action(db.Model):
    __tablename__ = "actions"
    id = db.Column(db.Integer, primary_key=True)
    issue_id = db.Column(db.Integer, db.ForeignKey("issues.id"), nullable=False)
    assigned_to = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    description = db.Column(db.Text)
    status = db.Column(db.String(20), default="ASSIGNED")
    progress_notes = db.Column(db.Text)
    evidence_path = db.Column(db.String(300))
    evidence_lat = db.Column(db.Float)
    evidence_lng = db.Column(db.Float)
    evidence_captured_at = db.Column(db.DateTime)
    completed_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    issue = db.relationship("Issue", foreign_keys=[issue_id])
    officer = db.relationship("User", foreign_keys=[assigned_to])

    def to_dict(self):
        return {
            "id": self.id,
            "issue_id": self.issue_id,
            "issue_code": self.issue.code if self.issue else None,
            # The deadline itself lives on the linked Issue (set by the
            # Manager at assignment time - see issues_api.assign_issue /
            # inspections_api.assign_inspection_officer), not on Action.
            # Surfaced here too so every Action Officer-facing view (task
            # list, task detail) can show it without a second lookup.
            "deadline": iso_utc(self.issue.deadline) if self.issue and self.issue.deadline else None,
            "assigned_to": self.assigned_to,
            "officer_name": self.officer.name if self.officer else None,
            "description": self.description,
            "status": self.status,
            "progress_notes": self.progress_notes,
            "evidence_path": self.evidence_path,
            "evidence_lat": self.evidence_lat,
            "evidence_lng": self.evidence_lng,
            "evidence_captured_at": iso_utc(self.evidence_captured_at) if self.evidence_captured_at else None,
            "completed_at": iso_utc(self.completed_at) if self.completed_at else None,
            "created_at": iso_utc(self.created_at),
        }


class Inspection(db.Model):
    __tablename__ = "inspections"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20), unique=True, nullable=False)  # INS-001
    inspector_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    mine_id = db.Column(db.Integer, db.ForeignKey("mines.id"), nullable=False)
    location_id = db.Column(db.Integer, db.ForeignKey("locations.id"))
    findings = db.Column(db.Text, nullable=False)
    location_text = db.Column(db.String(200))
    latitude = db.Column(db.Float)
    longitude = db.Column(db.Float)
    photo_path = db.Column(db.String(300))
    # Pending -> (Assigned, once a corrective action is required and an Action
    # Officer is linked via `issue_id`) -> Verified. When no corrective action
    # is required, Pending -> Verified directly, unchanged from before.
    status = db.Column(db.String(20), default="Pending")
    inspection_date = db.Column(db.DateTime, default=datetime.utcnow)
    # Set only when a Manager determines the finding needs corrective action.
    # Points at a real Issue so the existing Issue -> Action -> Action
    # Officer workflow (assignment, progress, evidence, verify/reject) is
    # reused as-is rather than duplicated for inspections.
    issue_id = db.Column(db.Integer, db.ForeignKey("issues.id"), nullable=True)

    inspector = db.relationship("User", foreign_keys=[inspector_id])
    mine = db.relationship("Mine", foreign_keys=[mine_id])
    location = db.relationship("Location", foreign_keys=[location_id])
    issue = db.relationship("Issue", foreign_keys=[issue_id])

    def to_dict(self):
        action = None
        if self.issue_id and self.issue:
            action = Action.query.filter_by(issue_id=self.issue_id).order_by(Action.id.desc()).first()
        return {
            "id": self.id,
            "code": self.code,
            "inspector_id": self.inspector_id,
            "inspector_name": self.inspector.name if self.inspector else None,
            "inspector_employee_id": self.inspector.employee_id if self.inspector else None,
            "inspector_role": self.inspector.role if self.inspector else None,
            "mine_id": self.mine_id,
            "mine_name": self.mine.name if self.mine else None,
            "location_id": self.location_id,
            "location_path": self.location.full_path() if self.location else None,
            "findings": self.findings,
            "location_text": self.location_text,
            "latitude": self.latitude,
            "longitude": self.longitude,
            "photo_path": self.photo_path,
            "status": self.status,
            "inspection_date": iso_utc(self.inspection_date),
            "issue_id": self.issue_id,
            "issue_code": self.issue.code if self.issue else None,
            "issue_status": self.issue.status if self.issue else None,
            "corrective_action": {
                "assigned_officer_id": self.issue.assigned_to,
                "assigned_officer_name": self.issue.assignee.name if self.issue.assignee else None,
                "deadline": iso_utc(self.issue.deadline) if self.issue.deadline else None,
                "action_status": action.status if action else None,
                "evidence_path": action.evidence_path if action else None,
            } if self.issue else None,
        }


class AuditLog(db.Model):
    __tablename__ = "audit_logs"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    action = db.Column(db.String(300), nullable=False)
    entity_type = db.Column(db.String(40))
    entity_id = db.Column(db.Integer)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship("User", foreign_keys=[user_id])

    def to_dict(self):
        return {
            "id": self.id,
            "user_id": self.user_id,
            "user_name": self.user.name if self.user else "System",
            "user_role": self.user.role if self.user else None,
            "employee_id": self.user.employee_id if self.user else None,
            "mine_name": self.user.mine.name if self.user and self.user.mine else None,
            "action": self.action,
            "entity_type": self.entity_type,
            "entity_id": self.entity_id,
            "timestamp": iso_utc(self.timestamp),
        }


def log_action(user_id, action, entity_type=None, entity_id=None):
    entry = AuditLog(user_id=user_id, action=action, entity_type=entity_type, entity_id=entity_id)
    db.session.add(entry)


class Notification(db.Model):
    __tablename__ = "notifications"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    message = db.Column(db.String(300), nullable=False)
    entity_type = db.Column(db.String(40))
    entity_id = db.Column(db.Integer)
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {
            "id": self.id, "message": self.message, "entity_type": self.entity_type,
            "entity_id": self.entity_id, "is_read": self.is_read,
            "created_at": iso_utc(self.created_at),
        }


def notify(user_id, message, entity_type=None, entity_id=None):
    if not user_id:
        return
    db.session.add(Notification(user_id=user_id, message=message, entity_type=entity_type, entity_id=entity_id))


def notify_role(role, message, mine_id=None, entity_type=None, entity_id=None):
    """Notifies every active user of `role`. If mine_id is given, only users
    scoped to that mine are notified: primary mine_id match, no mine_id at all
    (head_office/regulatory/admin, who aren't mine-bound), or an explicit
    grant via UserMineAccess (a manager/inspector covering multiple mines)."""
    q = User.query.filter_by(role=role, status="Active")
    if mine_id:
        granted_user_ids = [row.user_id for row in UserMineAccess.query.filter_by(mine_id=mine_id).all()]
        conditions = [User.mine_id == mine_id, User.mine_id.is_(None)]
        if granted_user_ids:
            conditions.append(User.id.in_(granted_user_ids))
        q = q.filter(db.or_(*conditions))
    for u in q.all():
        notify(u.id, message, entity_type, entity_id)


class ComplianceRequirement(db.Model):
    """A statutory/compliance obligation tracked to a due date, evidence, and history
    (history lives in AuditLog, filtered by entity_type='compliance')."""
    __tablename__ = "compliance_requirements"
    id = db.Column(db.Integer, primary_key=True)
    mine_id = db.Column(db.Integer, db.ForeignKey("mines.id"), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    category = db.Column(db.String(60))  # Safety / Environmental / Labour / Production
    due_date = db.Column(db.DateTime, nullable=False)
    status = db.Column(db.String(20), default="Pending")  # Pending / Compliant / Overdue / Due Soon
    responsible_user_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    evidence_path = db.Column(db.String(300))
    certificate_no = db.Column(db.String(80))
    ocr_extracted = db.Column(db.Text)  # raw OCR text kept for audit purposes
    ocr_confidence = db.Column(db.Float)  # 0-100, average OCR word confidence; None = not yet scanned
    ocr_holder = db.Column(db.String(200))  # best-effort extracted holder/entity name
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    mine = db.relationship("Mine", foreign_keys=[mine_id])
    responsible = db.relationship("User", foreign_keys=[responsible_user_id])

    def to_dict(self):
        return {
            "id": self.id, "mine_id": self.mine_id, "mine_name": self.mine.name if self.mine else None,
            "title": self.title, "category": self.category,
            "due_date": iso_utc(self.due_date) if self.due_date else None,
            "status": self.status,
            "responsible_user_id": self.responsible_user_id,
            "responsible_name": self.responsible.name if self.responsible else None,
            "evidence_path": self.evidence_path, "certificate_no": self.certificate_no,
            "ocr_extracted": self.ocr_extracted, "ocr_confidence": self.ocr_confidence, "ocr_holder": self.ocr_holder,
            "manual_verification_required": self.ocr_confidence is not None and self.ocr_confidence < 60,
            "created_at": iso_utc(self.created_at),
        }


class Contractor(db.Model):
    __tablename__ = "contractors"
    id = db.Column(db.Integer, primary_key=True)
    company_name = db.Column(db.String(160), nullable=False)
    contract_code = db.Column(db.String(40), unique=True, nullable=False)
    mine_id = db.Column(db.Integer, db.ForeignKey("mines.id"), nullable=False)
    work_type = db.Column(db.String(120))
    start_date = db.Column(db.Date)
    end_date = db.Column(db.Date)
    compliance_status = db.Column(db.String(20), default="Pending")  # Compliant / Pending / Non-Compliant
    safety_training_verified = db.Column(db.Boolean, default=False)
    documents_total = db.Column(db.Integer, default=0)
    documents_verified = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    mine = db.relationship("Mine", foreign_keys=[mine_id])

    def to_dict(self):
        return {
            "id": self.id, "company_name": self.company_name, "contract_code": self.contract_code,
            "mine_id": self.mine_id, "mine_name": self.mine.name if self.mine else None,
            "work_type": self.work_type,
            "start_date": self.start_date.isoformat() if self.start_date else None,
            "end_date": self.end_date.isoformat() if self.end_date else None,
            "compliance_status": self.compliance_status,
            "safety_training_verified": self.safety_training_verified,
            "documents_total": self.documents_total, "documents_verified": self.documents_verified,
            "is_active": (self.end_date is None or self.end_date >= datetime.utcnow().date()),
        }


class ProductionRecord(db.Model):
    __tablename__ = "production_records"
    id = db.Column(db.Integer, primary_key=True)
    mine_id = db.Column(db.Integer, db.ForeignKey("mines.id"), nullable=False)
    date = db.Column(db.Date, nullable=False)
    target_tonnes = db.Column(db.Float, nullable=False)
    actual_tonnes = db.Column(db.Float, nullable=False)
    reported_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    mine = db.relationship("Mine", foreign_keys=[mine_id])
    reporter = db.relationship("User", foreign_keys=[reported_by])

    __table_args__ = (db.UniqueConstraint("mine_id", "date", name="uq_production_mine_date"),)

    def to_dict(self):
        pct = round((self.actual_tonnes / self.target_tonnes) * 100, 1) if self.target_tonnes else 0
        return {
            "id": self.id, "mine_id": self.mine_id, "mine_name": self.mine.name if self.mine else None,
            "date": self.date.isoformat(), "target_tonnes": self.target_tonnes,
            "actual_tonnes": self.actual_tonnes, "achievement_pct": pct,
            "reported_by_name": self.reporter.name if self.reporter else None,
        }


class Attendance(db.Model):
    """Worker/inspector/officer daily attendance: GPS + timestamped check-in
    and check-out, one record per user per date. Feeds the manager's
    workforce-attendance view and links field activity (issues, inspections)
    back to "who was actually on-site" for governance/audit purposes."""
    __tablename__ = "attendance"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    mine_id = db.Column(db.Integer, db.ForeignKey("mines.id"), nullable=False)
    date = db.Column(db.Date, nullable=False, default=lambda: datetime.utcnow().date())
    shift = db.Column(db.String(30), default="General Shift")

    check_in_time = db.Column(db.DateTime)
    check_in_lat = db.Column(db.Float)
    check_in_lng = db.Column(db.Float)
    check_in_distance_m = db.Column(db.Float)          # distance from mine's configured geofence center, if any
    check_in_within_geofence = db.Column(db.Boolean)    # None = geofence not configured for this mine, so not evaluated
    check_out_time = db.Column(db.DateTime)
    check_out_lat = db.Column(db.Float)
    check_out_lng = db.Column(db.Float)
    shift_id = db.Column(db.Integer, db.ForeignKey("shifts.id"))  # optional link to a configured Shift, for auto-absence

    # Present / Absent / On Leave / Not Checked In. Set to "Present" on
    # check-in; "Absent"/"On Leave" are set explicitly by a manager/admin for
    # workers who never checked in, so the workforce summary has a real
    # figure for every employee rather than just silence.
    status = db.Column(db.String(20), default="Not Checked In")
    marked_by = db.Column(db.Integer, db.ForeignKey("users.id"))  # set when a manager marks Absent/On Leave
    auto_marked = db.Column(db.Boolean, default=False)  # True when the background scheduler marked this Absent

    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user = db.relationship("User", foreign_keys=[user_id])
    mine = db.relationship("Mine", foreign_keys=[mine_id])

    __table_args__ = (db.UniqueConstraint("user_id", "date", name="uq_attendance_user_date"),)

    def to_dict(self):
        duration_minutes = None
        if self.check_in_time and self.check_out_time:
            duration_minutes = round((self.check_out_time - self.check_in_time).total_seconds() / 60)
        return {
            "id": self.id,
            "user_id": self.user_id,
            "employee_id": self.user.employee_id if self.user else None,
            "employee_name": self.user.name if self.user else None,
            "department": self.user.department if self.user else None,
            "mine_id": self.mine_id,
            "mine_name": self.mine.name if self.mine else None,
            "date": self.date.isoformat(),
            "shift": self.shift,
            "check_in_time": iso_utc(self.check_in_time) if self.check_in_time else None,
            "check_in_gps": ( {"type": "Point", "coordinates": [self.check_in_lng, self.check_in_lat]} if self.check_in_lat is not None and self.check_in_lng is not None else None ),
            "check_in_distance_m": self.check_in_distance_m,
            "check_in_within_geofence": self.check_in_within_geofence,
            "check_out_time": iso_utc(self.check_out_time) if self.check_out_time else None,
            "check_out_gps": bool(self.check_out_lat and self.check_out_lng),
            "duration_minutes": duration_minutes,
            "status": self.status,
            "auto_marked": self.auto_marked,
        }


class Grievance(db.Model):
    """Worker grievance handling, per the PS's governance scope beyond safety
    issues: workplace/labour grievances with their own review -> investigate
    -> resolve workflow, entirely separate from the issue/corrective-action
    pipeline (a grievance isn't a safety defect on a piece of equipment)."""
    __tablename__ = "grievances"
    STATUSES = ["SUBMITTED", "REVIEWED", "ASSIGNED", "UNDER_INVESTIGATION", "RESOLUTION_PROPOSED", "RESOLVED", "CLOSED"]

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20), unique=True, nullable=False)
    worker_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    mine_id = db.Column(db.Integer, db.ForeignKey("mines.id"), nullable=False)

    category = db.Column(db.String(40), nullable=False)  # Workplace / Safety / Wages / Harassment / Facilities / Other
    description = db.Column(db.Text, nullable=False)
    evidence_path = db.Column(db.String(255))
    latitude = db.Column(db.Float)
    longitude = db.Column(db.Float)
    captured_at = db.Column(db.DateTime)

    priority = db.Column(db.String(10), default="Medium")  # set at review
    status = db.Column(db.String(30), default="SUBMITTED", nullable=False)
    assigned_to = db.Column(db.Integer, db.ForeignKey("users.id"))
    resolution_notes = db.Column(db.Text)

    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    worker = db.relationship("User", foreign_keys=[worker_id])
    mine = db.relationship("Mine", foreign_keys=[mine_id])
    assignee = db.relationship("User", foreign_keys=[assigned_to])

    def to_dict(self):
        return {
            "id": self.id, "code": self.code,
            "worker_id": self.worker_id, "worker_name": self.worker.name if self.worker else None,
            "mine_id": self.mine_id, "mine_name": self.mine.name if self.mine else None,
            "category": self.category, "description": self.description,
            "evidence_path": self.evidence_path,
            "latitude": self.latitude, "longitude": self.longitude,
            "captured_at": iso_utc(self.captured_at) if self.captured_at else None,
            "priority": self.priority, "status": self.status,
            "assigned_to": self.assigned_to, "assignee_name": self.assignee.name if self.assignee else None,
            "resolution_notes": self.resolution_notes,
            "created_at": iso_utc(self.created_at) if self.created_at else None,
            "updated_at": iso_utc(self.updated_at) if self.updated_at else None,
        }


class EnvironmentalObservation(db.Model):
    """Field-recorded environmental monitoring entry (air/water/dust/waste),
    per the PS's environmental-monitoring scope. Deliberately NOT a live IoT
    sensor feed - a field officer records a measurement/observation with
    evidence, GPS and a timestamp, same discipline as an issue report. Can
    optionally link to the compliance requirement it evidences and/or the
    inspection during which it was taken, so it isn't an isolated record."""
    __tablename__ = "environmental_observations"
    CATEGORIES = ["Air Quality", "Water Monitoring", "Dust Monitoring", "Waste Management", "Environmental Compliance"]

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20), unique=True, nullable=False)
    mine_id = db.Column(db.Integer, db.ForeignKey("mines.id"), nullable=False)
    location_id = db.Column(db.Integer, db.ForeignKey("locations.id"))
    recorded_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)

    category = db.Column(db.String(40), nullable=False)
    parameter = db.Column(db.String(60))     # e.g. "PM10", "pH", "Noise Level"
    value = db.Column(db.Float)
    unit = db.Column(db.String(20))          # e.g. "µg/m³", "dB", "pH"
    notes = db.Column(db.Text)
    evidence_path = db.Column(db.String(255))
    latitude = db.Column(db.Float)
    longitude = db.Column(db.Float)
    captured_at = db.Column(db.DateTime)

    # Manually assessed by an inspector/manager against the applicable limit -
    # None means "not yet assessed", never fabricated from a made-up threshold.
    within_limits = db.Column(db.Boolean)
    assessed_by = db.Column(db.Integer, db.ForeignKey("users.id"))

    compliance_requirement_id = db.Column(db.Integer, db.ForeignKey("compliance_requirements.id"))
    inspection_id = db.Column(db.Integer, db.ForeignKey("inspections.id"))

    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    mine = db.relationship("Mine", foreign_keys=[mine_id])
    location = db.relationship("Location", foreign_keys=[location_id])
    recorder = db.relationship("User", foreign_keys=[recorded_by])
    assessor = db.relationship("User", foreign_keys=[assessed_by])
    compliance_requirement = db.relationship("ComplianceRequirement", foreign_keys=[compliance_requirement_id])
    inspection = db.relationship("Inspection", foreign_keys=[inspection_id])

    def to_dict(self):
        return {
            "id": self.id, "code": self.code,
            "mine_id": self.mine_id, "mine_name": self.mine.name if self.mine else None,
            "location_id": self.location_id, "location_name": self.location.name if self.location else None,
            "recorded_by": self.recorded_by, "recorded_by_name": self.recorder.name if self.recorder else None,
            "category": self.category, "parameter": self.parameter, "value": self.value, "unit": self.unit,
            "notes": self.notes, "evidence_path": self.evidence_path,
            "latitude": self.latitude, "longitude": self.longitude,
            "captured_at": iso_utc(self.captured_at) if self.captured_at else None,
            "within_limits": self.within_limits,
            "assessed_by": self.assessed_by, "assessed_by_name": self.assessor.name if self.assessor else None,
            "compliance_requirement_id": self.compliance_requirement_id,
            "compliance_requirement_title": self.compliance_requirement.title if self.compliance_requirement else None,
            "inspection_id": self.inspection_id,
            "inspection_code": self.inspection.code if self.inspection else None,
            "created_at": iso_utc(self.created_at),
        }


class Approval(db.Model):
    """Explicit digital-approval record, separate from (and layered on top
    of) each workflow's own status machine. A workflow still drives its own
    state (e.g. Issue.status, ComplianceRequirement.status) - this table
    exists so every approval decision has one consistent, queryable,
    auditable shape (who requested it, who decided, when, why) regardless
    of which module it came from, rather than that information living only
    as scattered fields/audit-log text per module."""
    __tablename__ = "approvals"
    STATUSES = ["PENDING", "APPROVED", "REJECTED", "REWORK_REQUIRED"]
    ENTITY_TYPES = ["compliance", "corrective_action", "inspection", "grievance", "report"]

    id = db.Column(db.Integer, primary_key=True)
    entity_type = db.Column(db.String(30), nullable=False)
    entity_id = db.Column(db.Integer, nullable=False)
    mine_id = db.Column(db.Integer, db.ForeignKey("mines.id"), nullable=False)

    requested_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    approver_role = db.Column(db.String(20))       # role expected/allowed to decide, e.g. "head_office"
    approver_id = db.Column(db.Integer, db.ForeignKey("users.id"))  # who actually decided

    status = db.Column(db.String(20), default="PENDING", nullable=False)
    comment = db.Column(db.Text)             # requester's note
    decision_comment = db.Column(db.Text)    # approver's note

    requested_at = db.Column(db.DateTime, default=datetime.utcnow)
    decided_at = db.Column(db.DateTime)

    mine = db.relationship("Mine", foreign_keys=[mine_id])
    requester = db.relationship("User", foreign_keys=[requested_by])
    approver = db.relationship("User", foreign_keys=[approver_id])

    def to_dict(self):
        return {
            "id": self.id, "entity_type": self.entity_type, "entity_id": self.entity_id,
            "mine_id": self.mine_id, "mine_name": self.mine.name if self.mine else None,
            "requested_by": self.requested_by, "requested_by_name": self.requester.name if self.requester else None,
            "approver_role": self.approver_role,
            "approver_id": self.approver_id, "approver_name": self.approver.name if self.approver else None,
            "status": self.status, "comment": self.comment, "decision_comment": self.decision_comment,
            "requested_at": iso_utc(self.requested_at) if self.requested_at else None,
            "decided_at": iso_utc(self.decided_at) if self.decided_at else None,
        }


def create_approval(entity_type, entity_id, mine_id, requested_by, approver_role=None, comment=None,
                     auto_decide=None, decided_by=None, decision_comment=None):
    """Creates an Approval record. If auto_decide is given ("APPROVED" etc.),
    the record is created already decided - used by call sites where the
    decision and the request happen in the same action (e.g. a manager's
    single verify/reject click), so there's still one consistent approval
    record even though there was no separate review step."""
    appr = Approval(
        entity_type=entity_type, entity_id=entity_id, mine_id=mine_id,
        requested_by=requested_by, approver_role=approver_role, comment=comment,
    )
    if auto_decide:
        appr.status = auto_decide
        appr.approver_id = decided_by
        appr.decision_comment = decision_comment
        appr.decided_at = datetime.utcnow()
    db.session.add(appr)
    db.session.flush()
    return appr


class ContractorDocument(db.Model):
    """A real, listable compliance document for a contractor (certificate,
    licence, insurance, safety-training record, etc.), with an actual expiry
    date so expiring/expired documents can generate real notifications -
    the previous documents_total/documents_verified counters on Contractor
    had no expiry concept at all and are left in place unchanged."""
    __tablename__ = "contractor_documents"
    id = db.Column(db.Integer, primary_key=True)
    contractor_id = db.Column(db.Integer, db.ForeignKey("contractors.id"), nullable=False)
    doc_type = db.Column(db.String(80), nullable=False)  # e.g. "Safety Training Certificate", "Insurance", "Work Permit"
    file_path = db.Column(db.String(300), nullable=False)
    expiry_date = db.Column(db.Date)
    uploaded_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    uploaded_at = db.Column(db.DateTime, default=datetime.utcnow)
    expiry_notified = db.Column(db.Boolean, default=False)  # idempotency guard, mirrors escalation.py's pattern

    contractor = db.relationship("Contractor", foreign_keys=[contractor_id])

    uploader = db.relationship("User", foreign_keys=[uploaded_by])

    def to_dict(self):
        return {
            "id": self.id, "contractor_id": self.contractor_id,
            "doc_type": self.doc_type, "file_path": self.file_path,
            "expiry_date": self.expiry_date.isoformat() if self.expiry_date else None,
            "uploaded_by": self.uploaded_by, "uploaded_by_name": self.uploader.name if self.uploader else None,
            "uploaded_at": iso_utc(self.uploaded_at) if self.uploaded_at else None,
        }


class Shift(db.Model):
    """A mine's configured work shift (start/end/grace), used only for
    automatic absence marking. No shift means no auto-absence for that mine -
    never inferred/defaulted, since a fabricated shift time would produce
    fabricated absence records."""
    __tablename__ = "shifts"
    id = db.Column(db.Integer, primary_key=True)
    mine_id = db.Column(db.Integer, db.ForeignKey("mines.id"), nullable=False)
    name = db.Column(db.String(40), nullable=False, default="General Shift")
    start_time = db.Column(db.Time, nullable=False)   # IST wall-clock time
    end_time = db.Column(db.Time, nullable=False)
    grace_minutes = db.Column(db.Integer, nullable=False, default=15)
    active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    mine = db.relationship("Mine", foreign_keys=[mine_id])

    def to_dict(self):
        return {
            "id": self.id, "mine_id": self.mine_id, "mine_name": self.mine.name if self.mine else None,
            "name": self.name, "start_time": self.start_time.strftime("%H:%M") if self.start_time else None,
            "end_time": self.end_time.strftime("%H:%M") if self.end_time else None,
            "grace_minutes": self.grace_minutes, "active": self.active,
        }
