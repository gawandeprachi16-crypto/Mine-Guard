from datetime import datetime, timedelta
from collections import defaultdict
from flask import Blueprint, jsonify, request
from sqlalchemy import func, case
from sqlalchemy.orm import selectinload
from .utils import jwt_required as login_required, current_user
from .models import db, Issue, Action, Inspection, Mine, AuditLog, User, ComplianceRequirement
from .escalation import sync_escalations

dashboard_bp = Blueprint("dashboard", __name__)

SEVERITY_SCORE = {"High": 100, "Medium": 60, "Low": 25}


def _scope_issue_query(role):
    q = Issue.query
    if role == "worker":
        q = q.filter(Issue.reported_by == current_user.id)
    elif role == "action_officer":
        q = q.filter(Issue.assigned_to == current_user.id)
    elif role in ("inspector", "manager"):
        q = q.filter(Issue.mine_id.in_(current_user.accessible_mine_ids()))
    # head_office / regulatory / admin: unrestricted
    return q


@dashboard_bp.get("/dashboard")
@login_required
def dashboard():
    sync_escalations(min_interval_seconds=30)
    role = current_user.role
    q = _scope_issue_query(role).options(
        selectinload(Issue.mine),
        selectinload(Issue.reporter),
        selectinload(Issue.assignee),
        selectinload(Issue.location),
        selectinload(Issue.contractor),
        selectinload(Issue.source_inspection_rel),
    )
    mine_id = request.args.get("mine_id", type=int)
    if mine_id:
        if not current_user.can_access_mine(mine_id):
            return jsonify({"error": "Forbidden: outside your mine access"}), 403
        q = q.filter(Issue.mine_id == mine_id)
    all_issues = q.order_by(Issue.created_at.desc()).all()

    open_statuses = ("OPEN", "ASSIGNED", "IN_PROGRESS")
    open_issues = [i for i in all_issues if i.status in open_statuses]
    high_risk = [i for i in all_issues if i.severity == "High" and i.status != "CLOSED"]
    overdue = [i for i in all_issues if i.escalation_level in ("OVERDUE", "ESCALATED_MANAGER", "ESCALATED_HEAD_OFFICE")]
    pending_verification = [i for i in all_issues if i.status == "VERIFICATION"]
    escalated = [i for i in all_issues if i.escalation_level in ("ESCALATED_MANAGER", "ESCALATED_HEAD_OFFICE")]

    today = datetime.utcnow().date()
    days = [today - timedelta(days=n) for n in range(6, -1, -1)]
    new_by_day = {d.isoformat(): 0 for d in days}
    resolved_by_day = {d.isoformat(): 0 for d in days}
    for i in all_issues:
        d = i.created_at.date()
        if d.isoformat() in new_by_day:
            new_by_day[d.isoformat()] += 1
    closed_issues = [i for i in all_issues if i.status == "CLOSED"]
    for i in closed_issues:
        d = i.updated_at.date()
        if d.isoformat() in resolved_by_day:
            resolved_by_day[d.isoformat()] += 1

    requires_attention = []
    for i in sorted(high_risk, key=lambda x: x.created_at, reverse=True)[:3]:
        requires_attention.append({
            "title": f"High priority issue: {i.category}",
            "subtitle": f"{i.mine.name if i.mine else ''} · {i.location_text or ''}",
            "severity": "high", "issue_id": i.id,
        })
    for i in sorted(escalated, key=lambda x: x.deadline)[:3]:
        requires_attention.append({
            "title": f"Escalated: {i.code}" if i.escalation_level == "ESCALATED_MANAGER" else f"Escalated to Head Office: {i.code}",
            "subtitle": f"Deadline was {i.deadline.strftime('%d %b %Y')}",
            "severity": "high", "issue_id": i.id,
        })
    for i in sorted(overdue, key=lambda x: x.deadline)[:3]:
        if i not in escalated:
            requires_attention.append({
                "title": f"Overdue action: {i.code}",
                "subtitle": f"Deadline was {i.deadline.strftime('%d %b %Y')}",
                "severity": "medium", "issue_id": i.id,
            })
    for i in sorted(pending_verification, key=lambda x: x.updated_at)[:3]:
        requires_attention.append({
            "title": f"Awaiting verification: {i.code}", "subtitle": i.category,
            "severity": "high", "issue_id": i.id,
        })

    log_q = AuditLog.query
    if role in ("manager", "inspector"):
        scope = current_user.accessible_mine_ids()
        mine_user_ids = [u.id for u in User.query.filter(User.mine_id.in_(scope)).all()]
        log_q = log_q.filter(AuditLog.user_id.in_(mine_user_ids))
    elif role in ("worker", "action_officer"):
        log_q = log_q.filter(AuditLog.user_id == current_user.id)
    # Compact "Recent Activity" - the full history lives in Audit Trail
    # (admin) / this Issue's own Governance Timeline, not duplicated here.
    activity = (
        log_q.options(selectinload(AuditLog.user).selectinload(User.mine))
        .order_by(AuditLog.timestamp.desc())
        .limit(5)
        .all()
    )

    recent_issues = all_issues[:6]

    # Base response with common data
    response = {
        "counts": {
            "open_issues": len(open_issues),
            "high_risk": len(high_risk),
            "overdue": len(overdue),
            "pending_verification": len(pending_verification),
            "escalated": len(escalated),
            "in_progress": len([i for i in all_issues if i.status == "IN_PROGRESS"]),
        },
        "trend": {
            "labels": [d.strftime("%d %b") for d in days],
            "new_issues": [new_by_day[d.isoformat()] for d in days],
            "resolved": [resolved_by_day[d.isoformat()] for d in days],
        },
        # Compact, actionable summary - not a duplicate of the full Issues
        # table. Top 3 highest-priority items; the full list lives on the
        # Issues page ("View all").
        "requires_attention": requires_attention[:3],
        "recent_issues": [i.to_dict() for i in recent_issues],
        "activity": [a.to_dict() for a in activity],
    }

    # Inspector-specific augmentation (role determined from session, no query param)
    if role == "inspector":
        # Inspections count for accessible mines
        # Inspections count for accessible mines (or all if none)
        mine_ids = current_user.accessible_mine_ids()
        if mine_ids:
            inspector_inspections_q = Inspection.query.filter(Inspection.mine_id.in_(mine_ids))
        else:
            inspector_inspections_q = Inspection.query
        total_inspections = inspector_inspections_q.count()
        # Open findings (issues not closed)
        open_findings = [i for i in all_issues if i.status != "CLOSED"]
        # High‑risk findings (severity High and not closed)
        high_risk_findings = [i for i in all_issues if i.severity == "High" and i.status != "CLOSED"]
        # Pending follow‑up (use pending_verification list as proxy)
        pending_followup = pending_verification
        # Recent inspections (last 5)
        recent_inspections = (
            inspector_inspections_q.order_by(Inspection.inspection_date.desc()).limit(5).all()
        )
        response["inspector_counts"] = {
            "total_inspections": total_inspections,
            "open_findings": len(open_findings),
            "high_risk_findings": len(high_risk_findings),
            "pending_followup": len(pending_followup),
        }
        response["recent_inspections"] = [ins.to_dict() for ins in recent_inspections]
        # Inspector trend: count inspections per day for the last week (real data)
        inspections_by_day = {d.isoformat(): 0 for d in days}
        # Determine mine filter: if user has unrestricted access (None), query all mines.
        mine_ids = current_user.accessible_mine_ids()
        if mine_ids:
            insp_filter = Inspection.mine_id.in_(mine_ids)
        else:
            insp_filter = True  # no filter
        insp_q = Inspection.query.filter(
            insp_filter,
            Inspection.inspection_date >= datetime.combine(days[0], datetime.min.time()),
            Inspection.inspection_date <= datetime.combine(days[-1], datetime.max.time())
        ).all()
        for ins in insp_q:
            day = ins.inspection_date.date()
            iso = day.isoformat()
            if iso in inspections_by_day:
                inspections_by_day[iso] += 1
        response["inspector_trend"] = {
            "labels": [d.strftime("%d %b") for d in days],
            "counts": [inspections_by_day[d.isoformat()] for d in days],
        }

    return jsonify(response)


@dashboard_bp.get("/mines")
@login_required
def list_mines():
    scope = current_user.accessible_mine_ids()
    mines = Mine.query.all() if scope is None else Mine.query.filter(Mine.id.in_(scope)).all()
    if not mines:
        return jsonify({"mines": []})

    mine_ids = [m.id for m in mines]
    issue_rows = (
        db.session.query(
            Issue.mine_id,
            func.count(Issue.id),
            func.coalesce(func.sum(case((Issue.status != "CLOSED", 1), else_=0)), 0),
            func.coalesce(func.sum(case((db.and_(Issue.severity == "High", Issue.status != "CLOSED"), 1), else_=0)), 0),
            func.coalesce(func.sum(case((Issue.escalation_level.in_(("OVERDUE", "ESCALATED_MANAGER", "ESCALATED_HEAD_OFFICE")), 1), else_=0)), 0),
            func.coalesce(func.sum(case((Issue.status == "CLOSED", 1), else_=0)), 0),
        )
        .filter(Issue.mine_id.in_(mine_ids))
        .group_by(Issue.mine_id)
        .all()
    )
    issue_stats = {
        mid: (int(total), int(open_c), int(high_c), int(over_c), int(closed_c))
        for mid, total, open_c, high_c, over_c, closed_c in issue_rows
    }

    comp_rows = (
        db.session.query(
            ComplianceRequirement.mine_id,
            func.count(ComplianceRequirement.id),
            func.coalesce(func.sum(case((ComplianceRequirement.status == "Compliant", 1), else_=0)), 0),
        )
        .filter(ComplianceRequirement.mine_id.in_(mine_ids))
        .group_by(ComplianceRequirement.mine_id)
        .all()
    )
    comp_stats = {mid: (int(total), int(compliant)) for mid, total, compliant in comp_rows}

    result = []
    for m in mines:
        total, open_count, high_risk, overdue, closed = issue_stats.get(m.id, (0, 0, 0, 0, 0))
        performance = round((closed / total) * 100) if total else 100

        req_total, compliant = comp_stats.get(m.id, (0, 0))
        compliance_pct = round((compliant / req_total) * 100) if req_total else 100

        result.append({
            **m.to_dict(),
            "open_issues": open_count, "high_risk": high_risk, "overdue": overdue,
            "total_issues": total, "performance_pct": performance, "compliance_pct": compliance_pct,
        })
    return jsonify({"mines": result})


def _compliance_impact(mine_id, category):
    """Overdue/non-compliant statutory requirements in the same mine and category
    push the compliance-impact sub-score up - a real link between the Issue and
    Compliance modules rather than a made-up number."""
    reqs = ComplianceRequirement.query.filter_by(mine_id=mine_id).all()
    if category:
        reqs = [r for r in reqs if r.category == category] or reqs
    if not reqs:
        return 50.0  # neutral baseline when there's no compliance data to compare against
    bad = len([r for r in reqs if r.status in ("Overdue", "Pending")])
    return round((bad / len(reqs)) * 100, 1)


@dashboard_bp.get("/risk")
@login_required
def risk_overview():
    """Transparent, explainable risk engine — every score is computed live from
    real Issue/Compliance records, never hardcoded:

        Severity              -> 40%
        Previous occurrences  -> 25%
        Overdue status        -> 20%
        Compliance impact     -> 15%

    Bands: 0-25 LOW, 26-50 MODERATE, 51-75 HIGH, 76-100 CRITICAL.
    """
    sync_escalations(min_interval_seconds=30)
    role = current_user.role
    q = Issue.query.options(selectinload(Issue.mine))
    if role in ("manager", "inspector"):
        q = q.filter(Issue.mine_id.in_(current_user.accessible_mine_ids()))
    mine_id = request.args.get("mine_id", type=int)
    if mine_id:
        if not current_user.can_access_mine(mine_id):
            return jsonify({"error": "Forbidden: outside your mine access"}), 403
        q = q.filter(Issue.mine_id == mine_id)
    issues = q.all()

    groups = defaultdict(list)
    for i in issues:
        key = (i.mine.name if i.mine else "Unknown", i.mine_id, i.location_text or "Unspecified", i.category)
        groups[key].append(i)

    areas = []
    for (mine_name, mine_id_key, location, category), group in groups.items():
        freq = len(group)
        unresolved = [i for i in group if i.status != "CLOSED"]
        overdue_n = len([i for i in group if i.escalation_level in ("OVERDUE", "ESCALATED_MANAGER", "ESCALATED_HEAD_OFFICE")])

        severity_score = sum(SEVERITY_SCORE.get(i.severity, 25) for i in group) / freq
        occurrence_score = min(100, freq * 20)
        overdue_score = min(100, (overdue_n / len(unresolved)) * 100) if unresolved else 0
        compliance_score = _compliance_impact(mine_id_key, category)

        score = round(
            severity_score * 0.40 +
            occurrence_score * 0.25 +
            overdue_score * 0.20 +
            compliance_score * 0.15, 1
        )

        if score >= 76:
            level = "CRITICAL"
        elif score >= 51:
            level = "HIGH"
        elif score >= 26:
            level = "MODERATE"
        else:
            level = "LOW"

        reason_bits = []
        if freq > 1:
            reason_bits.append(f"{freq} issues recorded")
        if unresolved:
            reason_bits.append(f"{len(unresolved)} unresolved")
        if overdue_n:
            reason_bits.append(f"{overdue_n} overdue")
        reason = ", ".join(reason_bits) if reason_bits else "Isolated report, no pattern yet"

        areas.append({
            "mine": mine_name, "location": location, "category": category,
            "risk_level": level, "score": score,
            "severity_component": round(severity_score, 1),
            "occurrence_component": round(occurrence_score, 1),
            "overdue_component": round(overdue_score, 1),
            "compliance_component": round(compliance_score, 1),
            "frequency": freq, "unresolved": len(unresolved),
            "reason": reason,
        })

    areas.sort(key=lambda a: a["score"], reverse=True)

    # Trend anomaly: compare this calendar month's issue count per mine against the
    # average of the previous 3 months. Flags an early-warning alert if it's
    # meaningfully higher - a simple, explainable stand-in for anomaly detection.
    alerts = []
    now = datetime.utcnow()
    this_month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    scope = current_user.accessible_mine_ids()
    mines_scope = Mine.query.all() if scope is None else Mine.query.filter(Mine.id.in_(scope)).all()
    for m in mines_scope:
        this_month = Issue.query.filter(Issue.mine_id == m.id, Issue.created_at >= this_month_start).count()
        prev_counts = []
        for k in range(1, 4):
            start = (this_month_start - timedelta(days=1)).replace(day=1)
            for _ in range(k - 1):
                start = (start - timedelta(days=1)).replace(day=1)
            end = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
            prev_counts.append(Issue.query.filter(Issue.mine_id == m.id, Issue.created_at >= start, Issue.created_at < end).count())
        avg_prev = sum(prev_counts) / len(prev_counts) if prev_counts else 0
        if avg_prev >= 2 and this_month > avg_prev * 1.5:
            alerts.append({
                "mine": m.name,
                "message": f"Issues in {m.name} this month ({this_month}) are running well above the recent average ({avg_prev:.1f}/month).",
            })

    # ---- Recurring-failure detection & predictive early-warning layer ----
    # Explainable, rule-based, computed only from records that already exist -
    # never a fake ML score. Each pattern names the real records behind it; a
    # signal is skipped (not guessed at) when there isn't enough history to
    # say anything reliable, per the module-level insufficient_data_note below.
    from .models import ComplianceRequirement, Inspection, EnvironmentalObservation, ProductionRecord

    PREVENTIVE_ACTION = {
        "Safety": "Reinforce toolbox talks / PPE compliance checks at this location.",
        "Equipment": "Schedule preventive maintenance before the next shift cycle.",
        "Environment": "Review dust/discharge control measures and re-test.",
        "Environmental": "Review dust/discharge control measures and re-test.",
        "Labour": "Review shift staffing and workload at this location.",
        "Compliance": "Prioritise renewal of the overdue statutory item(s).",
    }

    def _action_for(cat):
        return PREVENTIVE_ACTION.get(cat, "Flag for manager review at the next inspection cycle.")

    recurring_patterns = []
    signal_record_count = len(issues)

    # 1. Compliance requirements currently Overdue, per mine — a systemic signal
    # (several overdue at once), not one isolated lapse.
    comp_q = ComplianceRequirement.query.filter_by(status="Overdue")
    if scope is not None:
        comp_q = comp_q.filter(ComplianceRequirement.mine_id.in_(scope))
    overdue_reqs = comp_q.all()
    signal_record_count += len(overdue_reqs)
    overdue_by_mine = defaultdict(list)
    for req in overdue_reqs:
        overdue_by_mine[req.mine_id].append(req)
    for mid, reqs in overdue_by_mine.items():
        if len(reqs) >= 2:
            mine = Mine.query.get(mid)
            recurring_patterns.append({
                "type": "compliance_overdue", "mine": mine.name if mine else None,
                "pattern": f"{len(reqs)} statutory requirements are simultaneously overdue at {mine.name if mine else 'this mine'}.",
                "affected": [r.title for r in reqs],
                "recommended_action": _action_for("Compliance"),
            })

    # 2. Locations with repeated inspection attention (3+ inspections in the
    # last 90 days) — the location kept coming up, not a one-off visit.
    since = datetime.utcnow() - timedelta(days=90)
    insp_q = Inspection.query.filter(Inspection.inspection_date >= since, Inspection.location_id.isnot(None))
    if scope is not None:
        insp_q = insp_q.filter(Inspection.mine_id.in_(scope))
    recent_inspections = insp_q.all()
    signal_record_count += len(recent_inspections)
    insp_groups = defaultdict(list)
    for insp in recent_inspections:
        insp_groups[(insp.mine_id, insp.location_id)].append(insp)
    for (mid, lid), group in insp_groups.items():
        if len(group) >= 3:
            mine = Mine.query.get(mid)
            loc = group[0].location
            recurring_patterns.append({
                "type": "recurring_inspection_attention", "mine": mine.name if mine else None,
                "pattern": f"{loc.name if loc else 'This location'} has been inspected {len(group)} times in the last 90 days.",
                "affected": [i.code for i in group],
                "recommended_action": "Investigate whether a recurring root cause is being repeatedly patched rather than fixed.",
            })

    # 3. Environmental observations repeatedly assessed as a breach, per mine+category.
    env_q = EnvironmentalObservation.query.filter_by(within_limits=False)
    if scope is not None:
        env_q = env_q.filter(EnvironmentalObservation.mine_id.in_(scope))
    breaches = env_q.all()
    signal_record_count += len(breaches)
    env_groups = defaultdict(list)
    for obs in breaches:
        env_groups[(obs.mine_id, obs.category)].append(obs)
    for (mid, cat), group in env_groups.items():
        if len(group) >= 2:
            mine = Mine.query.get(mid)
            recurring_patterns.append({
                "type": "environmental_breach", "mine": mine.name if mine else None,
                "pattern": f"{cat} has been assessed as a breach {len(group)} times at {mine.name if mine else 'this mine'}.",
                "affected": [o.code for o in group],
                "recommended_action": _action_for("Environmental"),
            })

    # 4. Rising high-severity share, per mine (this month vs the trailing
    # 3-month average) — separate from the plain issue-count alert above,
    # since a mine's overall issue COUNT can be flat while its SEVERITY mix
    # worsens. Skipped for a mine with under 3 prior high-severity issues -
    # not enough history to call it a trend rather than noise.
    for m in mines_scope:
        this_month_high = Issue.query.filter(Issue.mine_id == m.id, Issue.created_at >= this_month_start, Issue.severity == "High").count()
        prev_high = []
        for k in range(1, 4):
            start = (this_month_start - timedelta(days=1)).replace(day=1)
            for _ in range(k - 1):
                start = (start - timedelta(days=1)).replace(day=1)
            end = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
            prev_high.append(Issue.query.filter(Issue.mine_id == m.id, Issue.created_at >= start, Issue.created_at < end, Issue.severity == "High").count())
        total_prev_high = sum(prev_high)
        if total_prev_high < 3:
            continue
        avg_prev_high = total_prev_high / len(prev_high)
        if this_month_high > avg_prev_high * 1.5 and this_month_high >= 2:
            recurring_patterns.append({
                "type": "rising_high_severity", "mine": m.name,
                "pattern": f"High-severity issues at {m.name} this month ({this_month_high}) are running above the recent average ({avg_prev_high:.1f}/month).",
                "affected": [], "recommended_action": _action_for("Safety"),
            })

    # 5. Production anomaly — same trend-comparison method as the issue alert
    # above, applied to actual-vs-recent-average production. Skipped for a
    # mine with under 7 production records — too little history either way.
    for m in mines_scope:
        recent_records = ProductionRecord.query.filter_by(mine_id=m.id).order_by(ProductionRecord.date.desc()).limit(30).all()
        signal_record_count += len(recent_records)
        if len(recent_records) < 7:
            continue
        avg_actual = sum(r.actual_tonnes for r in recent_records) / len(recent_records)
        latest = recent_records[0]
        if avg_actual > 0 and latest.actual_tonnes < avg_actual * 0.6:
            recurring_patterns.append({
                "type": "production_anomaly", "mine": m.name,
                "pattern": f"Production at {m.name} on {latest.date.isoformat()} ({latest.actual_tonnes:.0f}t) is well below its recent 30-day average ({avg_actual:.0f}t).",
                "affected": [], "recommended_action": "Check for equipment downtime, staffing shortfall, or an unreported operational issue.",
            })

    insufficient_data_note = (
        "Insufficient historical data for reliable prediction — recurring-pattern "
        "and early-warning detection improve as more issues, inspections, "
        "compliance, environmental and production records accumulate."
        if signal_record_count < 8 else None
    )

    return jsonify({
        "areas": areas, "alerts": alerts,
        "recurring_patterns": recurring_patterns,
        "insufficient_data_note": insufficient_data_note,
    })

