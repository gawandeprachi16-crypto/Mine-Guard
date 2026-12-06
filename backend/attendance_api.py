from datetime import datetime
from flask import Blueprint, request, jsonify
from .utils import jwt_required as login_required, current_user
from .models import db, Attendance, User, Mine, log_action, iso_utc
from .utils import roles_required, parse_float, haversine_meters

attendance_bp = Blueprint("attendance", __name__)

MINE_BOUND_ROLES = ("worker", "inspector", "manager", "action_officer")


def _today():
    req_date = request.args.get("date") if request else None
    if req_date:
        try:
            return datetime.strptime(req_date, "%Y-%m-%d").date()
        except ValueError:
            pass
    from datetime import timezone, timedelta
    ist = timezone(timedelta(hours=5, minutes=30))
    return datetime.now(ist).date()


@attendance_bp.get("/today")
@login_required
def today():
    """The current user's own attendance record for today, for the
    "Today's Attendance" card on the worker/inspector/officer dashboard."""
    today_date = _today()
    rec = Attendance.query.filter_by(user_id=current_user.id, date=today_date).first()
    return jsonify({
        "attendance": rec.to_dict() if rec else None,
        "date": today_date.isoformat(),
        "mine_name": current_user.mine.name if current_user.mine else None
    })


@attendance_bp.post("/check-in")
@login_required
def check_in():
    if current_user.role not in MINE_BOUND_ROLES:
        return jsonify({"error": "Attendance check-in isn't applicable to your role"}), 400
    if not current_user.mine_id:
        return jsonify({"error": "Your account has no assigned mine to check in to"}), 400

    data = request.get_json(silent=True) or {}
    lat, lng = parse_float(data.get("lat")), parse_float(data.get("lng"))
    if lat is None or lng is None:
        return jsonify({"error": "GPS location (lat/lng) is required to check in"}), 400

    rec = Attendance.query.filter_by(user_id=current_user.id, date=_today()).first()
    if rec and rec.check_in_time:
        return jsonify({"error": "You've already checked in today"}), 409

    # Geofence check - only enforced when the mine actually has real
    # configured coordinates + radius (set by an admin). Never fabricated:
    # a mine with no geofence configured simply isn't checked, exactly as
    # before this feature existed.
    distance_m = None
    within_geofence = None
    mine = Mine.query.get(current_user.mine_id)
    if mine and mine.latitude is not None and mine.longitude is not None and mine.geofence_radius_m:
        distance_m = haversine_meters(lat, lng, mine.latitude, mine.longitude)
        within_geofence = distance_m <= mine.geofence_radius_m
        if not within_geofence:
            return jsonify({
                "error": f"You are {distance_m:.0f}m from {mine.name}, outside the authorized "
                         f"{mine.geofence_radius_m}m attendance zone.",
                "distance_m": round(distance_m), "geofence_radius_m": mine.geofence_radius_m,
            }), 403

    if not rec:
        rec = Attendance(user_id=current_user.id, mine_id=current_user.mine_id, date=_today())
        db.session.add(rec)

    rec.check_in_time = datetime.utcnow()
    rec.check_in_lat, rec.check_in_lng = lat, lng
    rec.check_in_distance_m = round(distance_m, 1) if distance_m is not None else None
    rec.check_in_within_geofence = within_geofence
    rec.status = "Present"
    db.session.flush()
    log_action(current_user.id, f"Checked in at {rec.mine.name if rec.mine else 'mine'}", "attendance", rec.id)
    db.session.commit()
    return jsonify({"attendance": rec.to_dict()}), 201


@attendance_bp.post("/check-out")
@login_required
def check_out():
    data = request.get_json(silent=True) or {}
    lat, lng = parse_float(data.get("lat")), parse_float(data.get("lng"))
    if lat is None or lng is None:
        return jsonify({"error": "GPS location (lat/lng) is required to check out"}), 400

    rec = Attendance.query.filter_by(user_id=current_user.id, date=_today()).first()
    if not rec or not rec.check_in_time:
        return jsonify({"error": "You haven't checked in today"}), 400
    if rec.check_out_time:
        return jsonify({"error": "You've already checked out today"}), 409

    rec.check_out_time = datetime.utcnow()
    rec.check_out_lat, rec.check_out_lng = lat, lng
    db.session.flush()
    log_action(current_user.id, "Checked out", "attendance", rec.id)
    db.session.commit()
    return jsonify({"attendance": rec.to_dict()})


@attendance_bp.get("/mine")
@roles_required("manager", "head_office", "regulatory")
def workforce_attendance():
    """Manager/Head Office/Regulatory workforce view: today's Present /
    Absent / On Leave / Not Checked In counts plus a Mine -> Department ->
    Employee breakdown, scoped to the roles/mines the viewer can access."""
    scope = current_user.accessible_mine_ids()
    q = User.query.filter(User.role.in_(MINE_BOUND_ROLES), User.status == "Active")
    if scope is not None:
        q = q.filter(User.mine_id.in_(scope))

    mine_id = request.args.get("mine_id", type=int)
    if mine_id:
        if not current_user.can_access_mine(mine_id):
            return jsonify({"error": "Forbidden: outside your mine access"}), 403
        q = q.filter(User.mine_id == mine_id)

    department = request.args.get("department")
    if department:
        q = q.filter(User.department == department)

    employees = q.all()
    today_records = {
        a.user_id: a for a in Attendance.query.filter(
            Attendance.date == _today(), Attendance.user_id.in_([e.id for e in employees])
        ).all()
    } if employees else {}

    rows = []
    counts = {"Present": 0, "Absent": 0, "On Leave": 0, "Not Checked In": 0}
    for e in employees:
        rec = today_records.get(e.id)
        status = rec.status if rec else "Not Checked In"
        counts[status] = counts.get(status, 0) + 1
        rows.append({
            "user_id": e.id, "employee_id": e.employee_id, "name": e.name,
            "role": e.role, "department": e.department, "mine_id": e.mine_id, "mine_name": e.mine.name if e.mine else None,
            "shift": rec.shift if rec else "General Shift",
            "check_in_time": iso_utc(rec.check_in_time) if rec and rec.check_in_time else None,
            "check_out_time": iso_utc(rec.check_out_time) if rec and rec.check_out_time else None,
            "status": status,
        })

    return jsonify({
        "summary": {
            "present": counts["Present"], "absent": counts["Absent"],
            "on_leave": counts["On Leave"], "not_checked_in": counts["Not Checked In"],
            "total": len(employees),
        },
        "employees": rows,
    })


@attendance_bp.post("/mark")
@roles_required("manager", "admin")
def mark_attendance():
    """Lets a manager/admin record Absent or On Leave for an employee who
    won't be self-checking-in (as opposed to Present, which can only come
    from the employee's own GPS check-in)."""
    data = request.get_json(silent=True) or {}
    user_id = data.get("user_id")
    status = data.get("status")
    if status not in ("Absent", "On Leave"):
        return jsonify({"error": "status must be 'Absent' or 'On Leave'"}), 400

    employee = User.query.get(user_id)
    if not employee or employee.role not in MINE_BOUND_ROLES:
        return jsonify({"error": "A valid mine-bound employee is required"}), 400
    if not current_user.can_access_mine(employee.mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403

    date = datetime.utcnow().date()
    rec = Attendance.query.filter_by(user_id=employee.id, date=date).first()
    if rec and rec.check_in_time:
        return jsonify({"error": "This employee already checked in today"}), 409
    if not rec:
        rec = Attendance(user_id=employee.id, mine_id=employee.mine_id, date=date)
        db.session.add(rec)
    rec.status = status
    rec.marked_by = current_user.id
    db.session.flush()
    log_action(current_user.id, f"Marked {employee.employee_id} as {status}", "attendance", rec.id)
    db.session.commit()
    return jsonify({"attendance": rec.to_dict()})


@attendance_bp.post("/<int:attendance_id>/correct")
@roles_required("manager", "admin")
def correct_attendance(attendance_id):
    """Lets a manager/admin correct an existing attendance record (e.g. a
    mis-recorded status) with a mandatory reason - the correction itself is
    audited, and the reason is kept on the record rather than silently
    overwriting history."""
    rec = Attendance.query.get_or_404(attendance_id)
    if not current_user.can_access_mine(rec.mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403

    data = request.get_json(silent=True) or {}
    new_status = data.get("status")
    reason = (data.get("reason") or "").strip()
    if new_status not in ("Present", "Absent", "On Leave", "Not Checked In"):
        return jsonify({"error": "Invalid status"}), 400
    if not reason:
        return jsonify({"error": "A reason is required to correct an attendance record"}), 400

    old_status = rec.status
    rec.status = new_status
    rec.marked_by = current_user.id
    db.session.flush()
    log_action(current_user.id, f"Corrected attendance for {rec.user.employee_id if rec.user else rec.user_id} from {old_status} to {new_status}: {reason}", "attendance", rec.id)
    db.session.commit()
    return jsonify({"attendance": rec.to_dict()})


@attendance_bp.get("/shifts")
@login_required
def list_shifts():
    from .models import Shift
    q = Shift.query
    scope = current_user.accessible_mine_ids()
    if scope is not None:
        q = q.filter(Shift.mine_id.in_(scope))
    mine_id = request.args.get("mine_id", type=int)
    if mine_id:
        if not current_user.can_access_mine(mine_id):
            return jsonify({"error": "Forbidden: outside your mine access"}), 403
        q = q.filter_by(mine_id=mine_id)
    return jsonify({"shifts": [s.to_dict() for s in q.all()]})


@attendance_bp.post("/shifts")
@roles_required("manager")
def create_shift():
    """Configures a mine's shift (start/end/grace) so the background
    scheduler can auto-mark Absent for anyone who never checks in. No shift
    configured for a mine means no auto-absence for it - never defaulted."""
    from .models import Shift
    data = request.get_json(silent=True) or {}
    mine_id = data.get("mine_id") or current_user.mine_id
    if not mine_id or not current_user.can_access_mine(mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403
    try:
        start_time = datetime.strptime(data.get("start_time", ""), "%H:%M").time()
        end_time = datetime.strptime(data.get("end_time", ""), "%H:%M").time()
    except ValueError:
        return jsonify({"error": "start_time/end_time must be 'HH:MM' (IST wall-clock)"}), 400

    shift = Shift(
        mine_id=mine_id, name=(data.get("name") or "General Shift").strip(),
        start_time=start_time, end_time=end_time,
        grace_minutes=int(data.get("grace_minutes", 15)),
    )
    db.session.add(shift)
    db.session.flush()
    log_action(current_user.id, f"Configured shift {shift.name} for mine #{mine_id}", "shift", shift.id)
    db.session.commit()
    return jsonify({"shift": shift.to_dict()}), 201

