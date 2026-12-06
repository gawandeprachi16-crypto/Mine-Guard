from datetime import datetime
from flask import Blueprint, request, jsonify
from sqlalchemy.orm import selectinload
from .utils import jwt_required as login_required, current_user
from .models import db, Inspection, Issue, Action, User, log_action, create_approval, notify
from .utils import roles_required, save_evidence_file, parse_required_coordinates, parse_datetime, next_code

inspections_bp = Blueprint("inspections", __name__)


@inspections_bp.post("")
@roles_required("inspector")
def create_inspection():
    form = request.form
    findings = form.get("findings")
    location_text = form.get("location_text")
    if not findings:
        return jsonify({"error": "findings is required"}), 400

    # Geolocation is mandatory for inspections - see PART 1 of the
    # stabilization brief. Authoritative backend check; never trusts the
    # frontend alone.
    lat, lng, geo_error = parse_required_coordinates(form)
    if geo_error:
        return jsonify({"error": geo_error}), 400

    photo_path = None
    file = request.files.get("evidence")
    if file:
        try:
            photo_path = save_evidence_file(file, prefix="INS")
        except ValueError as e:
            return jsonify({"error": str(e)}), 400

    inspection = Inspection(
        code=next_code(Inspection, "INS"),
        inspector_id=current_user.id,
        mine_id=current_user.mine_id,
        location_id=form.get("location_id") or None,
        findings=findings,
        location_text=location_text,
        latitude=lat,
        longitude=lng,
        photo_path=photo_path,
        inspection_date=parse_datetime(form.get("captured_at")) or datetime.utcnow(),
    )
    db.session.add(inspection)
    db.session.flush()
    log_action(current_user.id, f"Recorded inspection {inspection.code}", "inspection", inspection.id)
    db.session.commit()
    return jsonify({"inspection": inspection.to_dict()}), 201


@inspections_bp.get("")
@login_required
def list_inspections():
    q = Inspection.query.options(
        selectinload(Inspection.inspector),
        selectinload(Inspection.mine),
        selectinload(Inspection.location),
        selectinload(Inspection.issue).selectinload(Issue.assignee),
    )
    if current_user.role == "inspector":
        q = q.filter(Inspection.inspector_id == current_user.id)
    elif current_user.role == "manager":
        q = q.filter(Inspection.mine_id.in_(current_user.accessible_mine_ids()))
    mine_id = request.args.get("mine_id", type=int)
    if mine_id:
        q = q.filter(Inspection.mine_id == mine_id)
    inspections = q.order_by(Inspection.inspection_date.desc()).all()
    return jsonify({"inspections": [i.to_dict() for i in inspections]})


def _can_view_inspection(user, inspection):
    if user.role == "inspector":
        return inspection.inspector_id == user.id
    return user.can_access_mine(inspection.mine_id)


@inspections_bp.get("/<int:inspection_id>")
@login_required
def get_inspection(inspection_id):
    inspection = Inspection.query.get_or_404(inspection_id)
    if not _can_view_inspection(current_user, inspection):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403
    return jsonify({"inspection": inspection.to_dict()})


@inspections_bp.post("/<int:inspection_id>/assign")
@roles_required("manager")
def assign_inspection_officer(inspection_id):
    """Manager review step: the finding requires corrective action, so an
    Action Officer is assigned. This does not invent a second assignment
    system - it creates a real Issue + Action (the same models/workflow used
    for worker-reported issues) and links it back to the inspection, so the
    officer's task shows up through the existing Action Officer workflow
    unchanged."""
    inspection = Inspection.query.get_or_404(inspection_id)
    if not current_user.can_access_mine(inspection.mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403
    if inspection.status == "Verified":
        return jsonify({"error": "Inspection is already verified"}), 400
    if inspection.issue_id:
        return jsonify({"error": "A corrective action is already linked to this inspection"}), 400

    data = request.get_json(silent=True) or {}
    officer_id = data.get("assigned_to")
    deadline = parse_datetime(data.get("deadline"))
    instruction = (data.get("instruction") or "").strip() or inspection.findings

    officer = User.query.get(officer_id)
    if not officer or officer.role != "action_officer":
        return jsonify({"error": "assigned_to must be a valid action officer"}), 400
    if not current_user.can_access_mine(officer.mine_id):
        return jsonify({"error": "assigned_to must be an officer within your mine access"}), 400

    # Reuse the existing Issue -> Action architecture: the inspection finding
    # becomes a real Issue (same table/workflow as a worker/inspector report),
    # so nothing about the Issue -> Action Officer workflow changes.
    issue = Issue(
        code=next_code(Issue, "ISS"),
        reported_by=inspection.inspector_id,
        mine_id=inspection.mine_id,
        location_id=inspection.location_id,
        category="Inspection Finding",
        description=inspection.findings,
        severity="Medium",
        location_text=inspection.location_text,
        latitude=inspection.latitude,
        longitude=inspection.longitude,
        photo_path=inspection.photo_path,
        captured_at=inspection.inspection_date,
        status="ASSIGNED",
        assigned_to=officer.id,
        deadline=deadline,
    )
    db.session.add(issue)
    db.session.flush()

    action = Action(
        issue_id=issue.id,
        assigned_to=officer.id,
        description=instruction,
        status="ASSIGNED",
    )
    db.session.add(action)

    inspection.issue_id = issue.id
    inspection.status = "Assigned"

    log_action(current_user.id, f"Reviewed inspection {inspection.code}: corrective action required", "inspection", inspection.id)
    log_action(current_user.id, f"Created corrective action {issue.code} from inspection {inspection.code}", "issue", issue.id)
    log_action(current_user.id, f"Assigned {officer.name} as Action Officer for inspection {inspection.code}", "inspection", inspection.id)
    notify(officer.id, f"You've been assigned corrective action {issue.code} from inspection {inspection.code}", "issue", issue.id)
    db.session.commit()
    return jsonify({"inspection": inspection.to_dict()})


@inspections_bp.post("/<int:inspection_id>/verify")
@roles_required("manager")
def verify_inspection(inspection_id):
    inspection = Inspection.query.get_or_404(inspection_id)
    if not current_user.can_access_mine(inspection.mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403
    if inspection.issue_id:
        return jsonify({
            "error": "This inspection requires corrective action. Verify it from the linked "
                     "corrective action once the Action Officer's evidence has been reviewed."
        }), 400
    log_action(current_user.id, f"Reviewed inspection {inspection.code}: no corrective action required", "inspection", inspection.id)
    inspection.status = "Verified"
    log_action(current_user.id, f"Verified inspection {inspection.code}", "inspection", inspection.id)
    create_approval(
        entity_type="inspection", entity_id=inspection.id, mine_id=inspection.mine_id,
        requested_by=inspection.inspector_id, auto_decide="APPROVED", decided_by=current_user.id,
    )
    db.session.commit()
    return jsonify({"inspection": inspection.to_dict()})

