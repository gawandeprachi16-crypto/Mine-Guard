from datetime import datetime
from flask import Blueprint, request, jsonify
from sqlalchemy.orm import selectinload
from .utils import jwt_required as login_required, current_user
from .models import db, Issue, Action, User, Inspection, log_action, notify, iso_utc, create_approval
from .utils import roles_required, save_evidence_file, normalize_evidence_filename, parse_required_coordinates, parse_datetime, next_code
from .escalation import sync_escalations

issues_bp = Blueprint("issues", __name__)


@issues_bp.post("")
@login_required
def create_issue():
    """Worker or Inspector reports a new issue. Accepts multipart/form-data
    so a photo/video captured on-device plus GPS coordinates can be attached."""
    if current_user.role not in ("worker", "inspector"):
        return jsonify({"error": "Only workers and inspectors can report issues"}), 403
    if not current_user.mine_id:
        return jsonify({"error": "Your account has no assigned mine"}), 400
    form = request.form
    category = form.get("category")
    description = form.get("description")
    severity = form.get("severity")
    location_text = form.get("location_text")

    if not category or not description or not severity:
        return jsonify({"error": "category, description and severity are required"}), 400

    # Geolocation is mandatory for worker/inspector issue reports - see
    # PART 1 of the stabilization brief. The frontend already blocks
    # submission without it, but that alone is never trusted; this is the
    # authoritative check.
    lat, lng, geo_error = parse_required_coordinates(form)
    if geo_error:
        return jsonify({"error": geo_error}), 400

    photo_path = None
    file = request.files.get("evidence")
    if file:
        try:
            # save_evidence_file() already returns a bare filename; the
            # normalize here is a defensive guarantee (not a behavior
            # change) that Issue.photo_path can never regress into storing
            # a directory-prefixed or backslashed path for a new record -
            # see backend/utils.py:normalize_evidence_filename and
            # backend/views.py's _evidence_owner for the legacy-data side
            # of this fix.
            photo_path = normalize_evidence_filename(save_evidence_file(file, prefix="ISS"))
        except ValueError as e:
            return jsonify({"error": str(e)}), 400

    issue = Issue(
        code=next_code(Issue, "ISS"),
        reported_by=current_user.id,
        mine_id=current_user.mine_id,
        location_id=form.get("location_id") or None,
        contractor_id=form.get("contractor_id") or current_user.contractor_id,
        category=category,
        description=description,
        severity=severity,
        location_text=location_text,
        latitude=lat,
        longitude=lng,
        photo_path=photo_path,
        captured_at=parse_datetime(form.get("captured_at")) or datetime.utcnow(),
        status="OPEN",
    )
    db.session.add(issue)
    db.session.flush()
    log_action(current_user.id, f"Reported issue {issue.code}", "issue", issue.id)
    db.session.commit()
    return jsonify({"issue": issue.to_dict()}), 201


@issues_bp.get("")
@login_required
def list_issues():
    sync_escalations(min_interval_seconds=30)
    q = Issue.query.options(
        selectinload(Issue.mine),
        selectinload(Issue.reporter),
        selectinload(Issue.assignee),
        selectinload(Issue.location),
        selectinload(Issue.contractor),
        selectinload(Issue.source_inspection_rel),
    )
    role = current_user.role

    # Scope by role: workers only see their own reports; mine-bound roles see
    # every mine they have access to (primary + any granted via
    # user_mine_access); head_office/regulatory/admin see everything
    # (optionally filtered by ?mine_id=)
    if role == "worker":
        q = q.filter(Issue.reported_by == current_user.id)
    elif role == "action_officer":
        q = q.filter(Issue.assigned_to == current_user.id)
    elif role in ("inspector", "manager"):
        scope = current_user.accessible_mine_ids()
        q = q.filter(Issue.mine_id.in_(scope))
    # head_office / regulatory / admin: unrestricted unless filtered below

    mine_id = request.args.get("mine_id", type=int)
    if mine_id:
        q = q.filter(Issue.mine_id == mine_id)
    status = request.args.get("status")
    if status:
        q = q.filter(Issue.status == status)
    severity = request.args.get("severity")
    if severity:
        q = q.filter(Issue.severity == severity)

    issues = q.order_by(Issue.created_at.desc()).all()
    return jsonify({"issues": [i.to_dict() for i in issues]})


def _can_view_issue(user, issue):
    if user.role == "worker":
        return issue.reported_by == user.id
    if user.role == "action_officer":
        return issue.assigned_to == user.id
    return user.can_access_mine(issue.mine_id)


@issues_bp.get("/<int:issue_id>")
@login_required
def get_issue(issue_id):
    issue = Issue.query.get_or_404(issue_id)
    if not _can_view_issue(current_user, issue):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403
    action = Action.query.filter_by(issue_id=issue_id).order_by(Action.id.desc()).first()
    data = issue.to_dict()
    data["action"] = action.to_dict() if action else None
    return jsonify({"issue": data})


@issues_bp.get("/officers/available")
@roles_required("manager")
def available_officers():
    """Action officers in any mine the manager has access to, for the assignment dropdown."""
    scope = current_user.accessible_mine_ids()
    q = User.query.filter_by(role="action_officer", status="Active")
    if scope is not None:
        q = q.filter(User.mine_id.in_(scope))
    return jsonify({"officers": [o.to_dict() for o in q.all()]})


@issues_bp.post("/<int:issue_id>/assign")
@roles_required("manager")
def assign_issue(issue_id):
    issue = Issue.query.get_or_404(issue_id)
    if not current_user.can_access_mine(issue.mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403

    data = request.get_json(silent=True) or {}
    officer_id = data.get("assigned_to")
    deadline = parse_datetime(data.get("deadline"))
    description = data.get("description") or issue.description

    officer = User.query.get(officer_id)
    if not officer or officer.role != "action_officer":
        return jsonify({"error": "assigned_to must be a valid action officer"}), 400
    if not current_user.can_access_mine(officer.mine_id):
        return jsonify({"error": "assigned_to must be an officer within your mine access"}), 400

    issue.assigned_to = officer.id
    issue.deadline = deadline
    issue.status = "ASSIGNED"

    action = Action(
        issue_id=issue.id,
        assigned_to=officer.id,
        description=description,
        status="ASSIGNED",
    )
    db.session.add(action)
    log_action(current_user.id, f"Assigned {issue.code} to {officer.name}", "issue", issue.id)
    notify(officer.id, f"You've been assigned {issue.code}: {issue.category}", "issue", issue.id)
    db.session.commit()
    return jsonify({"issue": issue.to_dict(), "action": action.to_dict()})


@issues_bp.post("/<int:issue_id>/verify")
@roles_required("manager")
def verify_issue(issue_id):
    issue = Issue.query.get_or_404(issue_id)
    if not current_user.can_access_mine(issue.mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403
    if issue.status != "VERIFICATION":
        return jsonify({"error": "Issue is not awaiting verification"}), 400

    action = Action.query.filter_by(issue_id=issue.id).order_by(Action.id.desc()).first()
    issue.status = "CLOSED"
    if action:
        action.status = "CLOSED"
    log_action(current_user.id, f"Verified and closed {issue.code}", "issue", issue.id)
    create_approval(
        entity_type="corrective_action", entity_id=issue.id, mine_id=issue.mine_id,
        requested_by=(action.assigned_to if action else issue.reported_by),
        auto_decide="APPROVED", decided_by=current_user.id,
        decision_comment="Verified and closed",
    )
    notify(issue.reported_by, f"Your report {issue.code} has been verified and closed.", "issue", issue.id)

    # If this issue is the corrective action for an inspection finding, close
    # the loop on the inspection too so it doesn't sit "Assigned" forever
    # once its corrective action is actually done. No separate approval is
    # created here - the inspection's outcome now simply follows the
    # corrective action's own (already-created) approval record above.
    inspection = Inspection.query.filter_by(issue_id=issue.id).first()
    if inspection and inspection.status != "Verified":
        inspection.status = "Verified"
        log_action(current_user.id, f"Verified inspection {inspection.code} (corrective action {issue.code} closed)", "inspection", inspection.id)

    db.session.commit()
    return jsonify({"issue": issue.to_dict()})


@issues_bp.post("/<int:issue_id>/reject")
@roles_required("manager")
def reject_issue(issue_id):
    """The missing other half of verification: sends the corrective action
    back for rework instead of closing it. Reuses IN_PROGRESS as the resumed
    working status (there's no separate REWORK stepper state in the UI) so
    the officer's task view picks it straight back up."""
    issue = Issue.query.get_or_404(issue_id)
    if not current_user.can_access_mine(issue.mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403
    if issue.status != "VERIFICATION":
        return jsonify({"error": "Issue is not awaiting verification"}), 400

    data = request.get_json(silent=True) or {}
    comment = (data.get("comment") or "").strip()
    if not comment:
        return jsonify({"error": "A comment explaining the rework is required"}), 400

    action = Action.query.filter_by(issue_id=issue.id).order_by(Action.id.desc()).first()
    issue.status = "IN_PROGRESS"
    if action:
        action.status = "IN_PROGRESS"
    log_action(current_user.id, f"Rejected verification of {issue.code}, sent for rework: {comment}", "issue", issue.id)
    create_approval(
        entity_type="corrective_action", entity_id=issue.id, mine_id=issue.mine_id,
        requested_by=(action.assigned_to if action else issue.reported_by),
        auto_decide="REWORK_REQUIRED", decided_by=current_user.id, decision_comment=comment,
    )
    if action:
        notify(action.assigned_to, f"{issue.code} was sent back for rework: {comment}", "issue", issue.id)
    db.session.commit()
    return jsonify({"issue": issue.to_dict()})


@issues_bp.get("/<int:issue_id>/timeline")
@login_required
def issue_timeline(issue_id):
    issue = Issue.query.get_or_404(issue_id)
    if not _can_view_issue(current_user, issue):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403
    action = Action.query.filter_by(issue_id=issue.id).order_by(Action.id.desc()).first()

    events = [{"label": "Reported", "at": iso_utc(issue.created_at), "by": issue.reporter.name if issue.reporter else None}]
    if issue.status not in ("OPEN",):
        events.append({"label": "Assigned", "at": iso_utc(issue.updated_at), "by": None})
    if action:
        if action.status in ("IN_PROGRESS", "COMPLETED", "VERIFICATION", "CLOSED"):
            events.append({"label": "In Progress", "at": iso_utc(action.created_at), "by": action.officer.name if action.officer else None})
        if action.completed_at:
            events.append({"label": "Action Completed", "at": iso_utc(action.completed_at), "by": action.officer.name if action.officer else None})
        if action.evidence_path:
            events.append({"label": "Evidence Submitted", "at": iso_utc(action.evidence_captured_at) if action.evidence_captured_at else iso_utc(action.created_at), "by": action.officer.name if action.officer else None})
        if action.status == "CLOSED":
            events.append({"label": "Verified & Closed", "at": iso_utc(issue.updated_at), "by": None})
    return jsonify({"events": events, "current_status": issue.status})

