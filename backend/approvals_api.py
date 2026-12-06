from datetime import datetime
from flask import Blueprint, request, jsonify
from .utils import jwt_required as login_required, current_user
from .models import db, Approval, Issue, Inspection, Grievance, ComplianceRequirement, create_approval, log_action, notify, notify_role

approvals_bp = Blueprint("approvals", __name__)

# Which decider role(s) an approval of each entity_type expects, and how to
# look up the mine_id for a given entity so scoping can be enforced
# consistently no matter which module the approval came from.
ENTITY_LOOKUP = {
    "compliance": (ComplianceRequirement, ("manager",)),
    "corrective_action": (Issue, ("manager",)),
    "inspection": (Inspection, ("manager",)),
    "grievance": (Grievance, ("manager",)),
}
DECIDER_ROLES = ("manager", "head_office", "admin")


@approvals_bp.post("")
@login_required
def request_approval():
    """Manual approval request (e.g. a manager requesting Head Office
    sign-off on a governance action). Most approvals in this system are
    created automatically by the workflow itself (compliance submission,
    corrective-action verification, etc.) - this endpoint covers the rest.
    Regulatory is read-only and never requests or decides an approval."""
    if current_user.role == "regulatory":
        return jsonify({"error": "Regulatory access is read-only"}), 403
    data = request.get_json(silent=True) or {}
    entity_type = data.get("entity_type")
    entity_id = data.get("entity_id")
    if entity_type not in Approval.ENTITY_TYPES:
        return jsonify({"error": f"entity_type must be one of {Approval.ENTITY_TYPES}"}), 400

    model, _ = ENTITY_LOOKUP.get(entity_type, (None, None))
    entity = model.query.get(entity_id) if model else None
    if not entity:
        return jsonify({"error": "entity_id does not exist for this entity_type"}), 400
    mine_id = getattr(entity, "mine_id", None)
    if not mine_id or not current_user.can_access_mine(mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403

    appr = create_approval(
        entity_type=entity_type, entity_id=entity_id, mine_id=mine_id,
        requested_by=current_user.id, approver_role=data.get("approver_role"),
        comment=(data.get("comment") or "").strip() or None,
    )
    log_action(current_user.id, f"Requested approval for {entity_type} #{entity_id}", "approval", appr.id)
    notify_role(appr.approver_role or "manager", f"Approval requested for {entity_type} #{entity_id}", mine_id=mine_id, entity_type="approval", entity_id=appr.id)
    db.session.commit()
    return jsonify({"approval": appr.to_dict()}), 201


@approvals_bp.get("")
@login_required
def list_approvals():
    q = Approval.query
    scope = current_user.accessible_mine_ids()
    if scope is not None:
        q = q.filter(Approval.mine_id.in_(scope))
    status = request.args.get("status")
    if status:
        q = q.filter(Approval.status == status)
    entity_type = request.args.get("entity_type")
    if entity_type:
        q = q.filter(Approval.entity_type == entity_type)
    mine_id = request.args.get("mine_id", type=int)
    if mine_id:
        if not current_user.can_access_mine(mine_id):
            return jsonify({"error": "Forbidden: outside your mine access"}), 403
        q = q.filter(Approval.mine_id == mine_id)
    approvals = q.order_by(Approval.id.desc()).all()
    return jsonify({"approvals": [a.to_dict() for a in approvals]})


@approvals_bp.get("/<int:aid>")
@login_required
def get_approval(aid):
    appr = Approval.query.get_or_404(aid)
    if not current_user.can_access_mine(appr.mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403
    return jsonify({"approval": appr.to_dict()})


@approvals_bp.post("/<int:aid>/decide")
@login_required
def decide_approval(aid):
    if current_user.role not in DECIDER_ROLES:
        return jsonify({"error": "Forbidden: your role cannot decide approvals"}), 403
    appr = Approval.query.get_or_404(aid)
    if not current_user.can_access_mine(appr.mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403
    if appr.approver_role and appr.approver_role != current_user.role and current_user.role != "admin":
        return jsonify({"error": f"This approval requires a {appr.approver_role} decision"}), 403
    if appr.status != "PENDING":
        return jsonify({"error": f"Already decided ({appr.status})"}), 400

    data = request.get_json(silent=True) or {}
    decision = data.get("decision")
    if decision not in ("APPROVED", "REJECTED", "REWORK_REQUIRED"):
        return jsonify({"error": "decision must be APPROVED, REJECTED or REWORK_REQUIRED"}), 400

    appr.status = decision
    appr.approver_id = current_user.id
    appr.decision_comment = (data.get("comment") or "").strip() or None
    appr.decided_at = datetime.utcnow()
    db.session.flush()
    log_action(current_user.id, f"{decision} approval for {appr.entity_type} #{appr.entity_id}", "approval", appr.id)
    notify(appr.requested_by, f"Your {appr.entity_type} approval request was {decision.replace('_', ' ').lower()}", "approval", appr.id)

    # A rejected/rework compliance submission returns to Pending rather than
    # staying silently "Under Review" or becoming Compliant behind the scenes.
    if appr.entity_type == "compliance" and decision != "APPROVED":
        req = ComplianceRequirement.query.get(appr.entity_id)
        if req and req.status == "Under Review":
            req.status = "Pending"
    elif appr.entity_type == "compliance" and decision == "APPROVED":
        req = ComplianceRequirement.query.get(appr.entity_id)
        if req:
            req.status = "Compliant"

    db.session.commit()
    return jsonify({"approval": appr.to_dict()})

