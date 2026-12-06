from flask import Blueprint, request, jsonify
from .utils import jwt_required as login_required, current_user
from .models import db, Zone, Location, Issue, Inspection, log_action
from .utils import roles_required

gis_bp = Blueprint("gis", __name__)


@gis_bp.get("/zones")
@login_required
def list_zones():
    mine_id = request.args.get("mine_id", type=int) or current_user.mine_id
    if mine_id and not current_user.can_access_mine(mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403
    if mine_id:
        zones = Zone.query.filter_by(mine_id=mine_id).all()
    else:
        scope = current_user.accessible_mine_ids()
        zones = Zone.query.all() if scope is None else Zone.query.filter(Zone.mine_id.in_(scope)).all()
    return jsonify({"zones": [z.to_dict() for z in zones]})


@gis_bp.post("/zones")
@roles_required("manager", "admin")
def create_zone():
    data = request.get_json(silent=True) or {}
    if not data.get("name"):
        return jsonify({"error": "name is required"}), 400
    mine_id = data.get("mine_id") or current_user.mine_id
    if not current_user.can_access_mine(mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403
    z = Zone(mine_id=mine_id, name=data["name"], zone_type=data.get("zone_type"))
    db.session.add(z)
    db.session.flush()
    log_action(current_user.id, f"Added zone {z.name}", "zone", z.id)
    db.session.commit()
    return jsonify({"zone": z.to_dict()}), 201


@gis_bp.get("/locations")
@login_required
def list_locations():
    mine_id = request.args.get("mine_id", type=int) or current_user.mine_id
    if mine_id and not current_user.can_access_mine(mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403
    if mine_id:
        locations = Location.query.filter_by(mine_id=mine_id).all()
    else:
        scope = current_user.accessible_mine_ids()
        locations = Location.query.all() if scope is None else Location.query.filter(Location.mine_id.in_(scope)).all()
    return jsonify({"locations": [l.to_dict() for l in locations]})


@gis_bp.post("/locations")
@roles_required("manager", "admin")
def create_location():
    data = request.get_json(silent=True) or {}
    if not data.get("name"):
        return jsonify({"error": "name is required"}), 400
    mine_id = data.get("mine_id") or current_user.mine_id
    if not current_user.can_access_mine(mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403
    loc = Location(
        mine_id=mine_id,
        zone_id=data.get("zone_id"),
        parent_location_id=data.get("parent_location_id"),
        name=data["name"],
        location_type=data.get("location_type"),
        latitude=data.get("latitude"),
        longitude=data.get("longitude"),
        map_x=data.get("map_x"),
        map_y=data.get("map_y"),
    )
    db.session.add(loc)
    db.session.flush()
    log_action(current_user.id, f"Added location {loc.name}", "location", loc.id)
    db.session.commit()
    return jsonify({"location": loc.to_dict()}), 201


@gis_bp.get("/map")
@login_required
def map_data():
    """Schematic mine-map feed: every location's coordinates plus the real
    records tied to it (issues, inspections, environmental observations,
    corrective-action evidence), so the frontend can render distinct,
    filterable, click-through markers. map_x/map_y are 0-100 layout
    positions (this is a schematic diagram, not a surveyed site plan, since
    no real mine geometry was supplied) - real GPS lat/lng is carried
    alongside wherever it's known so it can be swapped for an actual
    satellite/topographic basemap later without a schema change.
    Every marker carries a `link` (a frontend hash route) so clicking it
    opens the real record, not a mock popup."""
    from .models import EnvironmentalObservation, Action

    mine_id = request.args.get("mine_id", type=int) or current_user.mine_id
    if not mine_id:
        return jsonify({"error": "mine_id is required"}), 400
    if not current_user.can_access_mine(mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403

    category = request.args.get("category")  # issue / inspection / environmental / action, or None = all
    severity = request.args.get("severity")
    status = request.args.get("status")

    locations = Location.query.filter_by(mine_id=mine_id).all()
    loc_by_id = {l.id: l for l in locations}
    SEV_COLOR = {"High": "red", "Medium": "orange", "Low": "yellow"}

    markers = []

    def loc_pos(loc):
        return {"map_x": loc.map_x if loc and loc.map_x is not None else 50,
                "map_y": loc.map_y if loc and loc.map_y is not None else 35,
                "name": loc.name if loc else "Unmapped", "path": loc.full_path() if loc else None}

    if category in (None, "issue"):
        q = Issue.query.filter_by(mine_id=mine_id).filter(Issue.status != "CLOSED")
        if severity:
            q = q.filter(Issue.severity == severity)
        if status:
            q = q.filter(Issue.status == status)
        for iss in q.all():
            pos = loc_pos(loc_by_id.get(iss.location_id))
            markers.append({
                "record_type": "issue", "id": iss.id, "code": iss.code,
                "label": f"{iss.code} — {iss.category}", "severity": iss.severity, "status": iss.status,
                "marker_color": SEV_COLOR.get(iss.severity, "orange"),
                "latitude": iss.latitude, "longitude": iss.longitude, **pos,
                "link": f"#/issues/{iss.id}",
            })

    if category in (None, "inspection"):
        q = Inspection.query.filter_by(mine_id=mine_id)
        if status:
            q = q.filter(Inspection.status == status)
        for insp in q.order_by(Inspection.inspection_date.desc()).limit(200).all():
            pos = loc_pos(loc_by_id.get(insp.location_id))
            markers.append({
                "record_type": "inspection", "id": insp.id, "code": insp.code,
                "label": f"{insp.code} — Inspection", "status": insp.status,
                "marker_color": "blue" if insp.status != "Verified" else "green",
                "latitude": insp.latitude, "longitude": insp.longitude, **pos,
                "link": f"#/inspections/{insp.id}",
            })

    if category in (None, "environmental"):
        q = EnvironmentalObservation.query.filter_by(mine_id=mine_id)
        for obs in q.order_by(EnvironmentalObservation.id.desc()).limit(200).all():
            pos = loc_pos(loc_by_id.get(obs.location_id))
            color = "red" if obs.within_limits is False else ("green" if obs.within_limits is True else "purple")
            markers.append({
                "record_type": "environmental", "id": obs.id, "code": obs.code,
                "label": f"{obs.code} — {obs.category}", "status": "Breach" if obs.within_limits is False else ("Within Limits" if obs.within_limits else "Not Assessed"),
                "marker_color": color,
                "latitude": obs.latitude, "longitude": obs.longitude, **pos,
                "link": f"#/environment/{obs.id}",
            })

    if category in (None, "action"):
        q = (Action.query.join(Issue, Action.issue_id == Issue.id)
             .filter(Issue.mine_id == mine_id, Action.evidence_lat.isnot(None)))
        if status:
            q = q.filter(Action.status == status)
        for act in q.limit(200).all():
            markers.append({
                "record_type": "action", "id": act.id, "code": act.issue.code if act.issue else None,
                "label": "Corrective action — " + (act.issue.code if act.issue else ""), "status": act.status,
                "marker_color": "teal",
                "latitude": act.evidence_lat, "longitude": act.evidence_lng,
                "map_x": 50, "map_y": 35, "name": "Evidence capture point", "path": None,
                "link": f"#/issues/{act.issue_id}",
            })

    # Unlocated issues (no location_id, no GPS) are still surfaced so nothing
    # gets silently dropped from the map just because it predates the location model.
    unlocated_issues = Issue.query.filter_by(mine_id=mine_id, location_id=None).filter(Issue.status != "CLOSED").all()

    return jsonify({
        "locations": [l.to_dict() for l in locations],
        "markers": markers,
        "unlocated_issues": [i.to_dict() for i in unlocated_issues],
    })

