from datetime import datetime, date, timedelta
from flask import Blueprint, request, jsonify
from .utils import jwt_required as login_required, current_user
from .models import (
    db, Issue, Inspection, ComplianceRequirement, EnvironmentalObservation,
    Attendance, Contractor, ContractorDocument, ProductionRecord, User, Action,
    log_action,
)

reports_bp = Blueprint("reports", __name__)

REPORT_TYPES = [
    "compliance", "inspections", "violations", "environmental",
    "attendance", "contractors", "production", "governance_summary",
]


def _period(args):
    """Reporting period from ?start=&end= (YYYY-MM-DD), defaulting to the
    trailing 30 days so a report always has a concrete, real (never
    fabricated) window attached to it."""
    end = args.get("end")
    start = args.get("start")
    end_d = datetime.strptime(end, "%Y-%m-%d").date() if end else date.today()
    start_d = datetime.strptime(start, "%Y-%m-%d").date() if start else (end_d - timedelta(days=30))
    return start_d, end_d


def _scoped_mine_id():
    """Resolves and validates ?mine_id= against the caller's actual access.
    Returns None only when the caller is unrestricted AND didn't pick one
    (i.e. an org-wide report), never as a way to silently skip the check."""
    mine_id = request.args.get("mine_id", type=int)
    if mine_id:
        if not current_user.can_access_mine(mine_id):
            return None, jsonify({"error": "Forbidden: outside your mine access"}), 403
        return mine_id, None, None
    scope = current_user.accessible_mine_ids()
    if scope is not None and len(scope) == 1:
        return next(iter(scope)), None, None
    return None, None, None  # org-wide (unrestricted role) or ambiguous multi-mine (caller must pick one for scoped reports)


def _meta(mine_id, start_d, end_d):
    from .models import Mine
    mine = Mine.query.get(mine_id) if mine_id else None
    return {
        "mine_id": mine_id, "mine_name": mine.name if mine else "All accessible mines",
        "period_start": start_d.isoformat(), "period_end": end_d.isoformat(),
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "generated_by": current_user.name,
    }


@reports_bp.get("/compliance")
@login_required
def compliance_report():
    mine_id, err, code = _scoped_mine_id()
    if err:
        return err, code
    start_d, end_d = _period(request.args)
    q = ComplianceRequirement.query.filter(ComplianceRequirement.due_date >= start_d, ComplianceRequirement.due_date <= end_d)
    scope = current_user.accessible_mine_ids()
    if mine_id:
        q = q.filter_by(mine_id=mine_id)
    elif scope is not None:
        q = q.filter(ComplianceRequirement.mine_id.in_(scope))
    reqs = q.order_by(ComplianceRequirement.due_date).all()
    overdue = [r for r in reqs if r.status == "Overdue"]
    return jsonify({
        "meta": _meta(mine_id, start_d, end_d),
        "summary": {"total": len(reqs), "compliant": len([r for r in reqs if r.status == "Compliant"]),
                    "overdue": len(overdue), "under_review": len([r for r in reqs if r.status == "Under Review"])},
        "requirements": [r.to_dict() for r in reqs],
    })


@reports_bp.get("/inspections")
@login_required
def inspection_report():
    mine_id, err, code = _scoped_mine_id()
    if err:
        return err, code
    start_d, end_d = _period(request.args)
    q = Inspection.query.filter(Inspection.inspection_date >= start_d, Inspection.inspection_date <= end_d + timedelta(days=1))
    scope = current_user.accessible_mine_ids()
    if mine_id:
        q = q.filter_by(mine_id=mine_id)
    elif scope is not None:
        q = q.filter(Inspection.mine_id.in_(scope))
    inspections = q.order_by(Inspection.inspection_date.desc()).all()
    return jsonify({
        "meta": _meta(mine_id, start_d, end_d),
        "summary": {"total": len(inspections), "verified": len([i for i in inspections if i.status == "Verified"])},
        "inspections": [i.to_dict() for i in inspections],
    })


@reports_bp.get("/violations")
@login_required
def violation_report():
    mine_id, err, code = _scoped_mine_id()
    if err:
        return err, code
    start_d, end_d = _period(request.args)
    q = Issue.query.filter(Issue.created_at >= start_d, Issue.created_at <= end_d + timedelta(days=1))
    scope = current_user.accessible_mine_ids()
    if mine_id:
        q = q.filter_by(mine_id=mine_id)
    elif scope is not None:
        q = q.filter(Issue.mine_id.in_(scope))
    issues = q.order_by(Issue.created_at.desc()).all()
    rows = []
    for i in issues:
        action = Action.query.filter_by(issue_id=i.id).order_by(Action.id.desc()).first()
        row = i.to_dict()
        row["corrective_action_status"] = action.status if action else None
        rows.append(row)
    return jsonify({
        "meta": _meta(mine_id, start_d, end_d),
        "summary": {"total": len(issues), "high_severity": len([i for i in issues if i.severity == "High"]),
                    "closed": len([i for i in issues if i.status == "CLOSED"]), "open": len([i for i in issues if i.status != "CLOSED"])},
        "issues": rows,
    })


@reports_bp.get("/environmental")
@login_required
def environmental_report():
    mine_id, err, code = _scoped_mine_id()
    if err:
        return err, code
    start_d, end_d = _period(request.args)
    q = EnvironmentalObservation.query.filter(EnvironmentalObservation.captured_at >= start_d, EnvironmentalObservation.captured_at <= end_d + timedelta(days=1))
    scope = current_user.accessible_mine_ids()
    if mine_id:
        q = q.filter_by(mine_id=mine_id)
    elif scope is not None:
        q = q.filter(EnvironmentalObservation.mine_id.in_(scope))
    obs = q.order_by(EnvironmentalObservation.captured_at.desc()).all()
    return jsonify({
        "meta": _meta(mine_id, start_d, end_d),
        "summary": {"total": len(obs), "breaches": len([o for o in obs if o.within_limits is False]),
                    "not_assessed": len([o for o in obs if o.within_limits is None])},
        "observations": [o.to_dict() for o in obs],
    })


@reports_bp.get("/attendance")
@login_required
def attendance_report():
    mine_id, err, code = _scoped_mine_id()
    if err:
        return err, code
    start_d, end_d = _period(request.args)
    q = Attendance.query.filter(Attendance.date >= start_d, Attendance.date <= end_d)
    scope = current_user.accessible_mine_ids()
    if mine_id:
        q = q.filter_by(mine_id=mine_id)
    elif scope is not None:
        q = q.filter(Attendance.mine_id.in_(scope))
    department = request.args.get("department")
    records = q.all()
    if department:
        records = [r for r in records if r.user and r.user.department == department]
    counts = {"Present": 0, "Absent": 0, "On Leave": 0, "Not Checked In": 0}
    for r in records:
        counts[r.status] = counts.get(r.status, 0) + 1
    return jsonify({
        "meta": _meta(mine_id, start_d, end_d),
        "summary": {"total_records": len(records), **{k.lower().replace(" ", "_"): v for k, v in counts.items()}},
        "records": [r.to_dict() for r in records],
    })


@reports_bp.get("/contractors")
@login_required
def contractor_report():
    mine_id, err, code = _scoped_mine_id()
    if err:
        return err, code
    start_d, end_d = _period(request.args)
    q = Contractor.query
    scope = current_user.accessible_mine_ids()
    if mine_id:
        q = q.filter_by(mine_id=mine_id)
    elif scope is not None:
        q = q.filter(Contractor.mine_id.in_(scope))
    contractors = q.all()
    rows = []
    for c in contractors:
        docs = ContractorDocument.query.filter_by(contractor_id=c.id).all()
        open_issues = Issue.query.filter_by(contractor_id=c.id).filter(Issue.status != "CLOSED").count()
        row = c.to_dict()
        row["document_count"] = len(docs)
        row["expired_documents"] = len([d for d in docs if d.expiry_date and d.expiry_date < date.today()])
        row["open_issues"] = open_issues
        rows.append(row)
    return jsonify({"meta": _meta(mine_id, start_d, end_d), "summary": {"total": len(rows)}, "contractors": rows})


@reports_bp.get("/production")
@login_required
def production_report():
    mine_id, err, code = _scoped_mine_id()
    if err:
        return err, code
    start_d, end_d = _period(request.args)
    q = ProductionRecord.query.filter(ProductionRecord.date >= start_d, ProductionRecord.date <= end_d)
    scope = current_user.accessible_mine_ids()
    if mine_id:
        q = q.filter_by(mine_id=mine_id)
    elif scope is not None:
        q = q.filter(ProductionRecord.mine_id.in_(scope))
    records = q.order_by(ProductionRecord.date).all()
    total_target = sum(r.target_tonnes for r in records)
    total_actual = sum(r.actual_tonnes for r in records)
    return jsonify({
        "meta": _meta(mine_id, start_d, end_d),
        "summary": {
            "total_target_tonnes": total_target, "total_actual_tonnes": total_actual,
            "variance_pct": round((total_actual - total_target) / total_target * 100, 1) if total_target else None,
        },
        "records": [r.to_dict() for r in records],
    })


@reports_bp.get("/governance_summary")
@login_required
def governance_summary_report():
    """Combines the major indicators from every module for one mine/period -
    every number below is a live count from the queries above, not a
    hardcoded rollup."""
    mine_id, err, code = _scoped_mine_id()
    if err:
        return err, code
    start_d, end_d = _period(request.args)
    scope = current_user.accessible_mine_ids()

    def scoped(model, date_field):
        q = model.query.filter(date_field >= start_d, date_field <= end_d + timedelta(days=1))
        if mine_id:
            q = q.filter_by(mine_id=mine_id)
        elif scope is not None:
            q = q.filter(model.mine_id.in_(scope))
        return q

    issues = scoped(Issue, Issue.created_at).all()
    inspections = scoped(Inspection, Inspection.inspection_date).all()
    envs = scoped(EnvironmentalObservation, EnvironmentalObservation.captured_at).all()
    comp_q = ComplianceRequirement.query
    if mine_id:
        comp_q = comp_q.filter_by(mine_id=mine_id)
    elif scope is not None:
        comp_q = comp_q.filter(ComplianceRequirement.mine_id.in_(scope))
    compliance = comp_q.all()

    return jsonify({
        "meta": _meta(mine_id, start_d, end_d),
        "issues": {"total": len(issues), "open": len([i for i in issues if i.status != "CLOSED"]), "high_severity": len([i for i in issues if i.severity == "High"])},
        "inspections": {"total": len(inspections), "verified": len([i for i in inspections if i.status == "Verified"])},
        "compliance": {"total": len(compliance), "compliant": len([c for c in compliance if c.status == "Compliant"]), "overdue": len([c for c in compliance if c.status == "Overdue"])},
        "environmental": {"total": len(envs), "breaches": len([e for e in envs if e.within_limits is False])},
    })

