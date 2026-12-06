from datetime import datetime
from flask import Blueprint, request, jsonify
from .utils import jwt_required as login_required, current_user
from .models import db, Grievance, User, log_action, notify, notify_role, create_approval
from .utils import roles_required, save_evidence_file, parse_required_coordinates, parse_datetime, next_code

grievances_bp = Blueprint("grievances", __name__)

MINE_BOUND_ROLES = ("worker", "inspector", "manager", "action_officer")


def _can_view(user, g):
    if user.role == "worker":
        return g.worker_id == user.id
    if user.role == "action_officer":
        return g.assigned_to == user.id
    return user.can_access_mine(g.mine_id)


@grievances_bp.post("")
@login_required
def submit_grievance():
    """Any mine-bound employee (not just workers - inspectors/officers can
    also raise a workplace grievance) submits one, with optional evidence
    and mandatory GPS, exactly like an issue report."""
    if current_user.role not in MINE_BOUND_ROLES:
        return jsonify({"error": "Grievance submission isn't applicable to your role"}), 400
    if not current_user.mine_id:
        return jsonify({"error": "Your account has no assigned mine"}), 400

    data = request.form if request.content_type and "multipart" in request.content_type else (request.get_json(silent=True) or {})
    category = (data.get("category") or "").strip()
    description = (data.get("description") or "").strip()
    if not category or not description:
        return jsonify({"error": "category and description are required"}), 400

    # Geolocation is mandatory for grievances - see PART 1 of the
    # stabilization brief. Authoritative backend check; never trusts the
    # frontend alone.
    lat, lng, geo_error = parse_required_coordinates(data)
    if geo_error:
        return jsonify({"error": geo_error}), 400

    evidence_path = None
    if request.files.get("evidence"):
        try:
            evidence_path = save_evidence_file(request.files["evidence"], prefix="GRV")
        except ValueError as e:
            return jsonify({"error": str(e)}), 400

    g = Grievance(
        code=next_code(Grievance, "GRV"),
        worker_id=current_user.id, mine_id=current_user.mine_id,
        category=category, description=description, evidence_path=evidence_path,
        latitude=lat, longitude=lng,
        captured_at=parse_datetime(data.get("captured_at")) or datetime.utcnow(),
        status="SUBMITTED",
    )
    db.session.add(g)
    db.session.flush()
    log_action(current_user.id, f"Submitted grievance {g.code}", "grievance", g.id)
    notify_role("manager", f"New grievance {g.code} submitted", mine_id=g.mine_id, entity_type="grievance", entity_id=g.id)
    db.session.commit()
    return jsonify({"grievance": g.to_dict()}), 201


@grievances_bp.get("")
@login_required
def list_grievances():
    q = Grievance.query
    if current_user.role == "worker":
        q = q.filter(Grievance.worker_id == current_user.id)
    elif current_user.role == "action_officer":
        q = q.filter(Grievance.assigned_to == current_user.id)
    else:
        scope = current_user.accessible_mine_ids()
        if scope is not None:
            q = q.filter(Grievance.mine_id.in_(scope))

    status = request.args.get("status")
    if status:
        q = q.filter(Grievance.status == status)
    mine_id = request.args.get("mine_id", type=int)
    if mine_id:
        if not current_user.can_access_mine(mine_id):
            return jsonify({"error": "Forbidden: outside your mine access"}), 403
        q = q.filter(Grievance.mine_id == mine_id)

    grievances = q.order_by(Grievance.id.desc()).all()
    return jsonify({"grievances": [g.to_dict() for g in grievances]})


@grievances_bp.get("/<int:gid>")
@login_required
def get_grievance(gid):
    g = Grievance.query.get_or_404(gid)
    if not _can_view(current_user, g):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403
    return jsonify({"grievance": g.to_dict()})


@grievances_bp.post("/<int:gid>/review")
@roles_required("manager")
def review_grievance(gid):
    g = Grievance.query.get_or_404(gid)
    if not current_user.can_access_mine(g.mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403
    if g.status != "SUBMITTED":
        return jsonify({"error": f"Can only review from SUBMITTED (currently {g.status})"}), 400

    data = request.get_json(silent=True) or {}
    priority = data.get("priority") or "Medium"
    if priority not in ("Low", "Medium", "High"):
        return jsonify({"error": "priority must be Low, Medium or High"}), 400

    g.priority = priority
    g.status = "REVIEWED"
    db.session.flush()
    log_action(current_user.id, f"Reviewed grievance {g.code} (priority: {priority})", "grievance", g.id)
    notify(g.worker_id, f"Your grievance {g.code} has been reviewed", "grievance", g.id)
    db.session.commit()
    return jsonify({"grievance": g.to_dict()})


@grievances_bp.post("/<int:gid>/assign")
@roles_required("manager")
def assign_grievance(gid):
    g = Grievance.query.get_or_404(gid)
    if not current_user.can_access_mine(g.mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403
    if g.status != "REVIEWED":
        return jsonify({"error": f"Can only assign from REVIEWED (currently {g.status})"}), 400

    data = request.get_json(silent=True) or {}
    officer = User.query.get(data.get("assigned_to"))
    if not officer or officer.role not in ("action_officer", "manager", "inspector"):
        return jsonify({"error": "assigned_to must be a valid officer/manager/inspector"}), 400
    if not current_user.can_access_mine(officer.mine_id):
        return jsonify({"error": "assigned_to must be within your mine access"}), 400

    g.assigned_to = officer.id
    g.status = "ASSIGNED"
    db.session.flush()
    log_action(current_user.id, f"Assigned grievance {g.code} to {officer.name}", "grievance", g.id)
    notify(officer.id, f"Grievance {g.code} assigned to you", "grievance", g.id)
    notify(g.worker_id, f"Your grievance {g.code} has been assigned for investigation", "grievance", g.id)
    db.session.commit()
    return jsonify({"grievance": g.to_dict()})


@grievances_bp.post("/<int:gid>/start-investigation")
@login_required
def start_investigation(gid):
    g = Grievance.query.get_or_404(gid)
    if current_user.id != g.assigned_to and current_user.role not in ("manager", "admin"):
        return jsonify({"error": "Only the assigned officer or a manager can do this"}), 403
    if g.status != "ASSIGNED":
        return jsonify({"error": f"Can only start investigation from ASSIGNED (currently {g.status})"}), 400

    g.status = "UNDER_INVESTIGATION"
    db.session.flush()
    log_action(current_user.id, f"Started investigation on grievance {g.code}", "grievance", g.id)
    notify(g.worker_id, f"Investigation started on your grievance {g.code}", "grievance", g.id)
    db.session.commit()
    return jsonify({"grievance": g.to_dict()})


@grievances_bp.post("/<int:gid>/propose-resolution")
@login_required
def propose_resolution(gid):
    g = Grievance.query.get_or_404(gid)
    if current_user.id != g.assigned_to and current_user.role not in ("manager", "admin"):
        return jsonify({"error": "Only the assigned officer or a manager can do this"}), 403
    if g.status != "UNDER_INVESTIGATION":
        return jsonify({"error": f"Can only propose resolution from UNDER_INVESTIGATION (currently {g.status})"}), 400

    data = request.get_json(silent=True) or {}
    notes = (data.get("resolution_notes") or "").strip()
    if not notes:
        return jsonify({"error": "resolution_notes is required"}), 400

    g.resolution_notes = notes
    g.status = "RESOLUTION_PROPOSED"
    db.session.flush()
    log_action(current_user.id, f"Proposed resolution for grievance {g.code}", "grievance", g.id)
    notify_role("manager", f"Resolution proposed for grievance {g.code}", mine_id=g.mine_id, entity_type="grievance", entity_id=g.id)
    db.session.commit()
    return jsonify({"grievance": g.to_dict()})


@grievances_bp.post("/<int:gid>/resolve")
@roles_required("manager")
def resolve_grievance(gid):
    g = Grievance.query.get_or_404(gid)
    if not current_user.can_access_mine(g.mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403
    if g.status != "RESOLUTION_PROPOSED":
        return jsonify({"error": f"Can only resolve from RESOLUTION_PROPOSED (currently {g.status})"}), 400

    data = request.get_json(silent=True) or {}
    comment = (data.get("comment") or "").strip()
    if comment:
        g.resolution_notes = f"{g.resolution_notes}\n\nManager decision: {comment}"
    g.status = "RESOLVED"
    db.session.flush()
    log_action(current_user.id, f"Resolved grievance {g.code}", "grievance", g.id)
    create_approval(
        entity_type="grievance", entity_id=g.id, mine_id=g.mine_id,
        requested_by=(g.assigned_to or g.worker_id), auto_decide="APPROVED", decided_by=current_user.id,
        decision_comment=comment or None,
    )
    notify(g.worker_id, f"Your grievance {g.code} has been resolved", "grievance", g.id)
    db.session.commit()
    return jsonify({"grievance": g.to_dict()})


@grievances_bp.post("/<int:gid>/close")
@roles_required("manager")
def close_grievance(gid):
    g = Grievance.query.get_or_404(gid)
    if not current_user.can_access_mine(g.mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403
    if g.status != "RESOLVED":
        return jsonify({"error": f"Can only close from RESOLVED (currently {g.status})"}), 400

    g.status = "CLOSED"
    db.session.flush()
    log_action(current_user.id, f"Closed grievance {g.code}", "grievance", g.id)
    notify(g.worker_id, f"Your grievance {g.code} is now closed", "grievance", g.id)
    db.session.commit()
    return jsonify({"grievance": g.to_dict()})

