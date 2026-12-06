from datetime import datetime
from flask import Blueprint, request, jsonify
from .utils import jwt_required as login_required, current_user
from .models import db, Action, Issue, log_action, notify_role
from .utils import roles_required, save_evidence_file, parse_float, parse_datetime

actions_bp = Blueprint("actions", __name__)


def _own_action_or_404(action_id):
    action = Action.query.get_or_404(action_id)
    if current_user.role == "action_officer" and action.assigned_to != current_user.id:
        return None
    return action


@actions_bp.get("/my")
@roles_required("action_officer")
def my_actions():
    actions = Action.query.filter_by(assigned_to=current_user.id).order_by(Action.created_at.desc()).all()
    return jsonify({"actions": [a.to_dict() for a in actions]})


@actions_bp.get("/<int:action_id>")
@login_required
def get_action(action_id):
    action = _own_action_or_404(action_id)
    if action is None:
        return jsonify({"error": "Forbidden"}), 403
    return jsonify({"action": action.to_dict()})


@actions_bp.post("/<int:action_id>/start")
@roles_required("action_officer")
def start_action(action_id):
    action = _own_action_or_404(action_id)
    if action is None:
        return jsonify({"error": "Forbidden"}), 403
    if action.status != "ASSIGNED":
        return jsonify({"error": f"Cannot start from status {action.status}"}), 400
    action.status = "IN_PROGRESS"
    action.issue.status = "IN_PROGRESS"
    log_action(current_user.id, f"Started work on {action.issue.code}", "action", action.id)
    db.session.commit()
    return jsonify({"action": action.to_dict()})


@actions_bp.post("/<int:action_id>/progress")
@roles_required("action_officer")
def update_progress(action_id):
    action = _own_action_or_404(action_id)
    if action is None:
        return jsonify({"error": "Forbidden"}), 403
    if action.status not in ("IN_PROGRESS",):
        return jsonify({"error": f"Cannot update progress from status {action.status}"}), 400
    data = request.get_json(silent=True) or {}
    notes = data.get("notes", "").strip()
    if not notes:
        return jsonify({"error": "notes is required"}), 400
    action.progress_notes = ((action.progress_notes + "\n") if action.progress_notes else "") + notes
    log_action(current_user.id, f"Updated progress on {action.issue.code}", "action", action.id)
    db.session.commit()
    return jsonify({"action": action.to_dict()})


@actions_bp.post("/<int:action_id>/evidence")
@roles_required("action_officer")
def upload_evidence(action_id):
    """Uploads completion evidence with GPS + capture timestamp, marks action COMPLETED."""
    action = _own_action_or_404(action_id)
    if action is None:
        return jsonify({"error": "Forbidden"}), 403
    if action.status != "IN_PROGRESS":
        return jsonify({"error": f"Cannot upload evidence from status {action.status}"}), 400

    file = request.files.get("evidence")
    if not file:
        return jsonify({"error": "evidence file is required"}), 400
    try:
        path = save_evidence_file(file, prefix="ACT")
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    action.evidence_path = path
    action.evidence_lat = parse_float(request.form.get("latitude"))
    action.evidence_lng = parse_float(request.form.get("longitude"))
    action.evidence_captured_at = parse_datetime(request.form.get("captured_at")) or datetime.utcnow()
    action.status = "COMPLETED"
    action.completed_at = datetime.utcnow()
    action.issue.status = "COMPLETED"
    log_action(current_user.id, f"Uploaded evidence for {action.issue.code}", "action", action.id)
    db.session.commit()
    return jsonify({"action": action.to_dict()})


@actions_bp.post("/<int:action_id>/submit")
@roles_required("action_officer")
def submit_for_verification(action_id):
    action = _own_action_or_404(action_id)
    if action is None:
        return jsonify({"error": "Forbidden"}), 403
    if action.status != "COMPLETED":
        return jsonify({"error": "Upload evidence before submitting for verification"}), 400
    action.status = "VERIFICATION"
    action.issue.status = "VERIFICATION"
    log_action(current_user.id, f"Submitted {action.issue.code} for verification", "action", action.id)
    notify_role("manager", f"{action.issue.code} evidence submitted — awaiting your verification.", mine_id=action.issue.mine_id, entity_type="issue", entity_id=action.issue.id)
    db.session.commit()
    return jsonify({"action": action.to_dict()})

