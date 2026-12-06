"""
Escalation engine.

Runs both ways: an APScheduler background job (backend/app.py) calls
`sync_escalations()` every minute, and it's also still called lazily any
time issues are listed or the dashboard is loaded - so escalation state is
always current regardless of which path triggered it. It checks every open
issue with a deadline against the current time and advances its
`escalation_level` forward through the pipeline below. Each transition is written
to the database exactly once (idempotent - it never re-fires for a level already
reached) and creates both an audit log entry and a notification.

    ON TIME -> DUE SOON (within 1 day of deadline)
            -> OVERDUE (deadline passed)
            -> ESCALATED TO MANAGER (1 day overdue)
            -> ESCALATED TO HEAD OFFICE (3 days overdue)
"""
import time
from datetime import datetime, timedelta
from flask import current_app
from .models import db, Issue, log_action, notify, notify_role

LEVEL_ORDER = ["NONE", "DUE_SOON", "OVERDUE", "ESCALATED_MANAGER", "ESCALATED_HEAD_OFFICE"]
_last_sync_ts = 0.0


def _level_index(level):
    return LEVEL_ORDER.index(level) if level in LEVEL_ORDER else 0


def _target_level(issue, now):
    if not issue.deadline:
        return "NONE"
    overdue_by = now - issue.deadline
    if overdue_by >= timedelta(days=3):
        return "ESCALATED_HEAD_OFFICE"
    if overdue_by >= timedelta(days=1):
        return "ESCALATED_MANAGER"
    if overdue_by >= timedelta(0):
        return "OVERDUE"
    if issue.deadline - now <= timedelta(days=1):
        return "DUE_SOON"
    return "NONE"


def sync_escalations(min_interval_seconds=0):
    """Advances escalation_level for every unresolved issue with a deadline.
    Returns the number of issues that changed level (for logging/testing)."""
    global _last_sync_ts
    if min_interval_seconds and not (current_app and current_app.testing):
        now_mono = time.monotonic()
        if now_mono - _last_sync_ts < min_interval_seconds:
            return 0
    _last_sync_ts = time.monotonic()

    now = datetime.utcnow()
    open_issues = Issue.query.filter(
        Issue.status.notin_(["CLOSED"]),
        Issue.deadline.isnot(None),
    ).all()

    changed = 0
    for issue in open_issues:
        target = _target_level(issue, now)
        if _level_index(target) > _level_index(issue.escalation_level or "NONE"):
            issue.escalation_level = target
            changed += 1
            if target == "DUE_SOON":
                msg = f"{issue.code} is due within 24 hours."
                log_action(None, f"Reminder issued for {issue.code} (due soon)", "issue", issue.id)
                if issue.assigned_to:
                    notify(issue.assigned_to, msg, "issue", issue.id)
            elif target == "OVERDUE":
                msg = f"{issue.code} has passed its deadline."
                log_action(None, f"{issue.code} marked OVERDUE", "issue", issue.id)
                if issue.assigned_to:
                    notify(issue.assigned_to, msg, "issue", issue.id)
            elif target == "ESCALATED_MANAGER":
                msg = f"{issue.code} is overdue and has been escalated to the Mine Manager."
                log_action(None, f"{issue.code} escalated to Mine Manager", "issue", issue.id)
                notify_role("manager", msg, mine_id=issue.mine_id, entity_type="issue", entity_id=issue.id)
            elif target == "ESCALATED_HEAD_OFFICE":
                msg = f"{issue.code} remains unresolved 3+ days past deadline and has been escalated to Head Office."
                log_action(None, f"{issue.code} escalated to Head Office", "issue", issue.id)
                notify_role("head_office", msg, entity_type="issue", entity_id=issue.id)

    if changed:
        db.session.commit()

    changed += sync_contractor_document_expiry()
    return changed


def sync_contractor_document_expiry():
    """Notifies the mine manager once (idempotent, via expiry_notified) when a
    contractor compliance document is within 14 days of expiry or already
    expired. Never invents an expiry date - only documents where one was
    actually recorded are considered."""
    from .models import ContractorDocument

    soon = datetime.utcnow().date() + timedelta(days=14)
    due = ContractorDocument.query.filter(
        ContractorDocument.expiry_notified.isnot(True),
        ContractorDocument.expiry_date.isnot(None),
        ContractorDocument.expiry_date <= soon,
    ).all()

    changed = 0
    for doc in due:
        c = doc.contractor
        if not c:
            continue
        status = "has expired" if doc.expiry_date < datetime.utcnow().date() else "expires soon"
        msg = f"{doc.doc_type} for contractor {c.contract_code} {status} ({doc.expiry_date.isoformat()})."
        notify_role("manager", msg, mine_id=c.mine_id, entity_type="contractor", entity_id=c.id)
        log_action(None, f"Contractor document expiry notice: {msg}", "contractor", c.id)
        doc.expiry_notified = True
        changed += 1

    if changed:
        db.session.commit()
    return changed


IST_OFFSET = timedelta(hours=5, minutes=30)  # Asia/Kolkata is a fixed offset, no DST


def sync_shift_absences():
    """Auto-marks Absent for any mine-bound employee who hasn't checked in
    (and hasn't already been given a status - e.g. an approved On Leave
    entry from a manager) once their mine's configured shift start time plus
    grace period has passed, in IST wall-clock time. A mine with no Shift
    configured is never touched - no default/fabricated shift is assumed."""
    from .models import Shift, User, Attendance

    now_ist = datetime.utcnow() + IST_OFFSET
    today = now_ist.date()
    changed = 0

    shifts = Shift.query.filter_by(active=True).all()
    for shift in shifts:
        cutoff = (datetime.combine(today, shift.start_time) + timedelta(minutes=shift.grace_minutes))
        if now_ist < cutoff:
            continue  # grace period hasn't elapsed yet for this shift today

        employees = User.query.filter(
            User.mine_id == shift.mine_id, User.status == "Active",
            User.role.in_(("worker", "inspector", "manager", "action_officer")),
        ).all()
        existing = {a.user_id: a for a in Attendance.query.filter_by(mine_id=shift.mine_id, date=today).all()}

        for emp in employees:
            rec = existing.get(emp.id)
            if rec and rec.status != "Not Checked In":
                continue  # already Present/Absent/On Leave - manual or already handled
            if not rec:
                rec = Attendance(user_id=emp.id, mine_id=shift.mine_id, date=today, shift_id=shift.id)
                db.session.add(rec)
            rec.status = "Absent"
            rec.auto_marked = True
            rec.shift_id = shift.id
            log_action(None, f"Auto-marked {emp.employee_id} Absent ({shift.name} grace period elapsed, no check-in)", "attendance", rec.id if rec.id else None)
            notify_role("manager", f"{emp.name} was auto-marked Absent for {shift.name} (no check-in after grace period)", mine_id=shift.mine_id, entity_type="attendance", entity_id=rec.id if rec.id else None)
            changed += 1

    if changed:
        db.session.commit()
    return changed
