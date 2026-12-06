from flask import Blueprint, request, jsonify
from .utils import current_user
from .models import db, User, Mine, AuditLog, ROLES, log_action, UserMineAccess
from .utils import roles_required, parse_float
from . import supabase_admin

admin_bp = Blueprint("admin", __name__)


@admin_bp.get("/employees")
@roles_required("admin")
def list_employees():
    users = User.query.order_by(User.id).all()
    return jsonify({"employees": [u.to_dict() for u in users], "roles": ROLES})


@admin_bp.post("/employees")
@roles_required("admin")
def create_employee():
    data = request.get_json(silent=True) or {}
    required = ["employee_id", "name", "role", "password"]
    missing = [f for f in required if not data.get(f)]
    if missing:
        return jsonify({"error": f"Missing fields: {', '.join(missing)}"}), 400
    if data["role"] not in ROLES:
        return jsonify({"error": f"role must be one of {ROLES}"}), 400
    if User.query.filter_by(employee_id=data["employee_id"]).first():
        return jsonify({"error": "employee_id already exists"}), 409

    email = (data.get("email") or "").strip() or None
    if email and User.query.filter(User.email.isnot(None)).filter(db.func.lower(User.email) == email.lower()).first():
        return jsonify({"error": "That email address is already registered to another employee."}), 409

    user = User(
        employee_id=data["employee_id"],
        name=data["name"],
        email=email,
        role=data["role"],
        mine_id=data.get("mine_id"),
        contractor_id=data.get("contractor_id"),
        department=data.get("department"),
        status="Active",
    )
    user.set_password(data["password"])
    db.session.add(user)
    db.session.flush()

    supabase_warning = supabase_admin.sync_employee_identity(user, new_password=data["password"])

    log_action(current_user.id, f"Created employee {user.employee_id} ({user.name})", "user", user.id)
    db.session.commit()
    result = {"employee": user.to_dict()}
    if supabase_warning:
        result["warning"] = supabase_warning
    return jsonify(result), 201


@admin_bp.patch("/employees/<int:user_id>")
@roles_required("admin")
def update_employee(user_id):
    user = User.query.get_or_404(user_id)
    data = request.get_json(silent=True) or {}

    if "email" in data:
        new_email = (data.get("email") or "").strip() or None
        if new_email and (
            User.query.filter(User.id != user.id)
            .filter(User.email.isnot(None))
            .filter(db.func.lower(User.email) == new_email.lower())
            .first()
        ):
            return jsonify({"error": "That email address is already registered to another employee."}), 409
        data = dict(data)
        data["email"] = new_email

    email_changed = "email" in data and data["email"] != user.email
    new_password = data.get("password") or None

    # First-time Supabase linking (no supabase_uid yet, but a real email is
    # about to be set) requires the admin to explicitly set a password in
    # this same request. Without one, the old behavior silently generated a
    # random Supabase password while the local MineGuard password stayed
    # unchanged - locking the employee out of email-based login. Reject
    # up front, before anything is mutated, rather than saving a partial
    # state and only warning about it afterwards.
    final_email = data["email"] if "email" in data else user.email
    would_sync = bool(final_email) and (email_changed or bool(new_password))
    if would_sync and not user.supabase_uid and not new_password:
        return jsonify({
            "error": (
                "This employee doesn't have a Supabase login yet. To link a real email address, also set a "
                "password for them in this request - it will become both their MineGuard and Supabase password."
            )
        }), 400

    for field in ("name", "email", "role", "mine_id", "contractor_id", "department", "status"):
        if field in data:
            setattr(user, field, data[field])

    if new_password:
        user.set_password(new_password)

    supabase_warning = None
    if user.email and (email_changed or new_password):
        supabase_warning = supabase_admin.sync_employee_identity(user, new_password=new_password)

    log_action(current_user.id, f"Updated employee {user.employee_id}", "user", user.id)
    db.session.commit()
    result = {"employee": user.to_dict()}
    if supabase_warning:
        result["warning"] = supabase_warning
    return jsonify(result)


@admin_bp.post("/employees/<int:user_id>/mine-access")
@roles_required("admin")
def grant_mine_access(user_id):
    """Grants a user (manager, inspector, action officer, worker) visibility/
    action rights on an additional mine beyond their primary mine_id. Not
    needed for head_office/regulatory/admin - those roles are unrestricted
    regardless of this table (see User.accessible_mine_ids)."""
    user = User.query.get_or_404(user_id)
    data = request.get_json(silent=True) or {}
    mine_id = data.get("mine_id")
    mine = Mine.query.get(mine_id) if mine_id else None
    if not mine:
        return jsonify({"error": "A valid mine_id is required"}), 400
    if user.mine_id == mine.id or UserMineAccess.query.filter_by(user_id=user.id, mine_id=mine.id).first():
        return jsonify({"error": "User already has access to that mine"}), 409

    grant = UserMineAccess(user_id=user.id, mine_id=mine.id)
    db.session.add(grant)
    db.session.flush()
    log_action(current_user.id, f"Granted {user.employee_id} access to mine {mine.name}", "user", user.id)
    db.session.commit()
    return jsonify({"employee": user.to_dict()}), 201


@admin_bp.delete("/employees/<int:user_id>/mine-access/<int:mine_id>")
@roles_required("admin")
def revoke_mine_access(user_id, mine_id):
    user = User.query.get_or_404(user_id)
    grant = UserMineAccess.query.filter_by(user_id=user_id, mine_id=mine_id).first()
    if not grant:
        return jsonify({"error": "No such grant"}), 404
    mine_name = grant.mine.name if grant.mine else str(mine_id)
    db.session.delete(grant)
    log_action(current_user.id, f"Revoked {user.employee_id} access to mine {mine_name}", "user", user.id)
    db.session.commit()
    return jsonify({"employee": user.to_dict()})


@admin_bp.get("/mines")
@roles_required("admin")
def list_mines():
    mines = Mine.query.all()
    return jsonify({"mines": [m.to_dict() for m in mines]})


@admin_bp.post("/mines")
@roles_required("admin")
def create_mine():
    data = request.get_json(silent=True) or {}
    if not data.get("name"):
        return jsonify({"error": "name is required"}), 400
    mine = Mine(name=data["name"], location=data.get("location"))
    db.session.add(mine)
    db.session.flush()
    log_action(current_user.id, f"Added mine {mine.name}", "mine", mine.id)
    db.session.commit()
    return jsonify({"mine": mine.to_dict()}), 201


@admin_bp.patch("/mines/<int:mine_id>")
@roles_required("admin")
def update_mine(mine_id):
    """Configures a mine's real coordinates and attendance geofence radius.
    Never invented - an admin enters the actual surveyed/GPS coordinates.
    Leaving latitude/longitude/geofence_radius_m unset means no geofence
    enforcement for that mine, same as before this feature existed."""
    mine = Mine.query.get_or_404(mine_id)
    data = request.get_json(silent=True) or {}
    for field in ("name", "location"):
        if field in data:
            setattr(mine, field, data[field])
    for field in ("latitude", "longitude"):
        if field in data:
            setattr(mine, field, parse_float(data[field]))
    if "geofence_radius_m" in data:
        mine.geofence_radius_m = int(data["geofence_radius_m"]) if data["geofence_radius_m"] not in (None, "") else None
    log_action(current_user.id, f"Updated mine {mine.name} configuration", "mine", mine.id)
    db.session.commit()
    return jsonify({"mine": mine.to_dict()})


@admin_bp.get("/audit-logs")
@roles_required("admin", "regulatory")
def audit_logs():
    """Read-only for both Admin and Regulatory. Regulatory is a mine-
    unrestricted role by design (see User.accessible_mine_ids /
    UserMineAccess docstring) - the same as Admin and Head Office - so no
    additional mine/scope filter is applied here beyond what Admin already
    saw. There is no corresponding POST/PATCH/DELETE route on this
    blueprint for audit logs, so granting this GET only ever adds read
    access - it cannot grant Regulatory (or anyone else) the ability to
    create, edit, or delete audit log entries."""
    logs = AuditLog.query.order_by(AuditLog.timestamp.desc()).limit(200).all()
    return jsonify({"logs": [l.to_dict() for l in logs]})

