from datetime import datetime
from flask import Blueprint, request, jsonify
from .utils import jwt_required as login_required, current_user
from .models import db, EnvironmentalObservation, ComplianceRequirement, Inspection, log_action, notify_role
from .utils import roles_required, save_evidence_file, parse_float, parse_required_coordinates, parse_datetime, next_code

environmental_bp = Blueprint("environmental", __name__)

MINE_BOUND_ROLES = ("worker", "inspector", "manager", "action_officer")


@environmental_bp.post("")
@login_required
def record_observation():
    """A field officer (worker/inspector/manager) records an environmental
    measurement/observation - not a live IoT feed. Optionally linked to the
    compliance requirement it evidences and/or the inspection it was taken
    during."""
    if current_user.role not in MINE_BOUND_ROLES:
        return jsonify({"error": "Recording an observation isn't applicable to your role"}), 400
    if not current_user.mine_id:
        return jsonify({"error": "Your account has no assigned mine"}), 400

    data = request.form if request.content_type and "multipart" in request.content_type else (request.get_json(silent=True) or {})
    category = (data.get("category") or "").strip()
    if category not in EnvironmentalObservation.CATEGORIES:
        return jsonify({"error": f"category must be one of {EnvironmentalObservation.CATEGORIES}"}), 400

    compliance_id = data.get("compliance_requirement_id") or None
    if compliance_id:
        req = ComplianceRequirement.query.get(compliance_id)
        if not req or not current_user.can_access_mine(req.mine_id):
            return jsonify({"error": "Invalid compliance_requirement_id"}), 400

    inspection_id = data.get("inspection_id") or None
    if inspection_id:
        insp = Inspection.query.get(inspection_id)
        if not insp or not current_user.can_access_mine(insp.mine_id):
            return jsonify({"error": "Invalid inspection_id"}), 400

    # Geolocation is mandatory for environmental observations - see PART 1
    # of the stabilization brief. Authoritative backend check; never
    # trusts the frontend alone.
    lat, lng, geo_error = parse_required_coordinates(data)
    if geo_error:
        return jsonify({"error": geo_error}), 400

    evidence_path = None
    if request.files.get("evidence"):
        try:
            evidence_path = save_evidence_file(request.files["evidence"], prefix="ENV")
        except ValueError as e:
            return jsonify({"error": str(e)}), 400

    obs = EnvironmentalObservation(
        code=next_code(EnvironmentalObservation, "ENV"),
        mine_id=current_user.mine_id, recorded_by=current_user.id,
        location_id=data.get("location_id") or None,
        category=category, parameter=(data.get("parameter") or "").strip() or None,
        value=parse_float(data.get("value")), unit=(data.get("unit") or "").strip() or None,
        notes=(data.get("notes") or "").strip() or None,
        evidence_path=evidence_path,
        latitude=lat, longitude=lng,
        captured_at=parse_datetime(data.get("captured_at")) or datetime.utcnow(),
        compliance_requirement_id=compliance_id, inspection_id=inspection_id,
    )
    db.session.add(obs)
    db.session.flush()
    log_action(current_user.id, f"Recorded environmental observation {obs.code} ({category})", "environmental", obs.id)
    if category in ("Waste Management", "Environmental Compliance") or (obs.within_limits is False):
        notify_role("manager", f"New environmental observation {obs.code} recorded", mine_id=obs.mine_id, entity_type="environmental", entity_id=obs.id)
    db.session.commit()
    return jsonify({"observation": obs.to_dict()}), 201


@environmental_bp.get("")
@login_required
def list_observations():
    q = EnvironmentalObservation.query
    scope = current_user.accessible_mine_ids()
    if scope is not None:
        q = q.filter(EnvironmentalObservation.mine_id.in_(scope))

    mine_id = request.args.get("mine_id", type=int)
    if mine_id:
        if not current_user.can_access_mine(mine_id):
            return jsonify({"error": "Forbidden: outside your mine access"}), 403
        q = q.filter(EnvironmentalObservation.mine_id == mine_id)
    category = request.args.get("category")
    if category:
        q = q.filter(EnvironmentalObservation.category == category)

    obs = q.order_by(EnvironmentalObservation.id.desc()).all()
    return jsonify({"observations": [o.to_dict() for o in obs]})


@environmental_bp.get("/<int:oid>")
@login_required
def get_observation(oid):
    obs = EnvironmentalObservation.query.get_or_404(oid)
    if not current_user.can_access_mine(obs.mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403
    return jsonify({"observation": obs.to_dict()})


@environmental_bp.post("/<int:oid>/assess")
@roles_required("manager", "inspector")
def assess_observation(oid):
    """Manager/inspector records whether the measurement was within the
    applicable limit. Never auto-computed against a fabricated threshold -
    a person makes and signs off this call, same as a compliance review."""
    obs = EnvironmentalObservation.query.get_or_404(oid)
    if not current_user.can_access_mine(obs.mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403

    data = request.get_json(silent=True) or {}
    if "within_limits" not in data or data["within_limits"] not in (True, False):
        return jsonify({"error": "within_limits (true/false) is required"}), 400

    obs.within_limits = data["within_limits"]
    obs.assessed_by = current_user.id
    db.session.flush()
    log_action(current_user.id, f"Assessed environmental observation {obs.code} as {'within limits' if obs.within_limits else 'a breach'}", "environmental", obs.id)
    if not obs.within_limits:
        notify_role("manager", f"Environmental breach recorded on {obs.code}", mine_id=obs.mine_id, entity_type="environmental", entity_id=obs.id)
    db.session.commit()
    return jsonify({"observation": obs.to_dict()})

