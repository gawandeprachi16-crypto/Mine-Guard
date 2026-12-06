"""
Part 4 — Clean demo/transactional data.

Resets MineGuard's operational/transactional records to zero so the
workflow can be tested from a clean slate, WITHOUT touching identity,
auth, RBAC, or configuration data.

WHAT THIS CLEARS (the "core" set — always cleared when --confirm is passed)
-----------------------------------------------------------------------
These are named explicitly in the stabilization brief and/or required by
its post-cleanup verification checklist:

    - EnvironmentalObservation   (must go before Inspection/Compliance -
                                   it has FKs to both)
    - Action                     ("Corrective Actions" - has an FK to Issue)
    - Inspection                 (has an FK to Issue)
    - Issue
    - Grievance
    - Notification               ("Transactional Notifications")
    - ProductionRecord           ("Demo Production Records")
    - AuditLog rows whose entity_type is one of the above
      ("issue", "inspection", "action", "environmental", "grievance",
      "production") - i.e. audit history *about* the deleted transactions.

AuditLog rows with entity_type in {"auth", "user", "mine", "location",
"zone", "shift"} are NEVER touched by this script, at any settings - that
is the login/user-management/config audit trail, not demo-transaction
history, and the brief is explicit that auth/RBAC history must survive.

WHAT THIS NEVER TOUCHES, EVER
------------------------------
Users (incl. passwords/supabase_uid), Mines, Zones, Locations, Contractors,
Shifts, UserMineAccess grants, DB schema/migration history. This script
contains no DELETE statement that targets users/mines/zones/locations/
contractors/shifts/user_mine_access under any flag combination.

WHAT'S AMBIGUOUS AND THEREFORE **OFF BY DEFAULT**
--------------------------------------------------
The brief's explicit clear-list does not name these, and its verification
checklist does not require them to be zero, but they are plausibly
"transactional" too. Each has its own opt-in flag so a real decision gets
made about it instead of a script silently guessing either way:

    --include-attendance      Attendance (check-in/out history)
    --include-compliance      ComplianceRequirement (this one leans
                               toward *configuration* - a mine's ongoing
                               statutory obligations - rather than a demo
                               transaction, so think twice before opting
                               in; its rows carry title/due_date/category
                               that a fresh mine setup would otherwise
                               have to re-enter from scratch)
    --include-approvals       Approval (workflow approval requests)
    --include-contractor-docs ContractorDocument (compliance certs/
                               licenses uploaded per contractor - also
                               leans toward configuration, not demo data)

USAGE
-----
    # 1. Dry run (default) - reports counts, deletes nothing:
    python3 -m backend.cleanup_demo_data

    # 2. Actually delete the core set:
    python3 -m backend.cleanup_demo_data --confirm

    # 3. Actually delete the core set plus attendance history:
    python3 -m backend.cleanup_demo_data --confirm --include-attendance

    # 4. Also remove now-orphaned evidence files from disk (only files
    #    that no surviving record of ANY kind - including tables this
    #    script didn't clear - still references):
    python3 -m backend.cleanup_demo_data --confirm --delete-orphan-evidence-files

Everything runs inside one DB transaction: if any step raises, the whole
run is rolled back and nothing is committed.
"""
import argparse
import os
import sys

from flask import current_app

from .app import create_app
from .models import (
    db, Action, Inspection, Issue, Grievance, Notification, ProductionRecord,
    EnvironmentalObservation, AuditLog, Attendance, Approval,
    ComplianceRequirement, ContractorDocument,
)
from .utils import normalize_evidence_filename

# entity_type values (see backend/models.py log_action() call sites) that
# belong to the CORE always-cleared tables above.
CORE_AUDIT_ENTITY_TYPES = ["issue", "inspection", "action", "environmental", "grievance", "production"]

# entity_type values for each ambiguous/optional table, only removed from
# AuditLog when that table's own flag is also passed.
AMBIGUOUS_AUDIT_ENTITY_TYPES = {
    "attendance": "attendance",
    "compliance": "compliance",
    "approvals": "approval",
    "contractor_docs": "contractor",
}

# model -> the column(s) on it that hold an evidence filename, used for the
# optional orphan-file sweep. Every one of these stores a bare filename
# (see utils.save_evidence_file / normalize_evidence_filename) resolved
# under app.config["UPLOAD_FOLDER"].
EVIDENCE_COLUMNS = {
    Issue: ["photo_path"],
    Action: ["evidence_path"],
    Inspection: ["photo_path"],
    Grievance: ["evidence_path"],
    EnvironmentalObservation: ["evidence_path"],
    ComplianceRequirement: ["evidence_path"],
    ContractorDocument: ["file_path"],
}


def _count(model, **filters):
    q = model.query
    if filters:
        q = q.filter_by(**filters)
    return q.count()


def _collect_evidence_filenames(model, columns):
    """All non-null evidence filenames currently stored on `model`, across
    every row (regardless of whether this run will delete those rows) -
    used both to know what a delete-set is about to orphan and, later, to
    confirm nothing else still needs that file."""
    names = set()
    for row in model.query.all():
        for col in columns:
            val = getattr(row, col, None)
            if val:
                names.add(normalize_evidence_filename(val))
    return names


def plan(include_attendance, include_compliance, include_approvals, include_contractor_docs):
    """Returns an ordered list of (label, model, filter_kwargs) describing
    exactly what would be deleted, in FK-safe (children-before-parents)
    order. Building this as a single ordered plan - rather than deleting
    ad hoc - is what makes the dry run and the real run guaranteed to
    match."""
    steps = [
        ("Environmental observations", EnvironmentalObservation, {}),
        ("Corrective actions", Action, {}),
        ("Inspections", Inspection, {}),
        ("Issues", Issue, {}),
        ("Grievances", Grievance, {}),
        ("Transactional notifications", Notification, {}),
        ("Production records", ProductionRecord, {}),
    ]
    if include_attendance:
        steps.append(("Attendance records [OPTIONAL]", Attendance, {}))
    if include_approvals:
        steps.append(("Approvals [OPTIONAL]", Approval, {}))
    if include_contractor_docs:
        steps.append(("Contractor documents [OPTIONAL]", ContractorDocument, {}))
    if include_compliance:
        # After EnvironmentalObservation (already scheduled above), which
        # is the only table with an FK into compliance_requirements.
        steps.append(("Compliance requirements [OPTIONAL]", ComplianceRequirement, {}))

    audit_entity_types = list(CORE_AUDIT_ENTITY_TYPES)
    if include_attendance:
        audit_entity_types.append(AMBIGUOUS_AUDIT_ENTITY_TYPES["attendance"])
    if include_compliance:
        audit_entity_types.append(AMBIGUOUS_AUDIT_ENTITY_TYPES["compliance"])
    if include_approvals:
        audit_entity_types.append(AMBIGUOUS_AUDIT_ENTITY_TYPES["approvals"])
    if include_contractor_docs:
        audit_entity_types.append(AMBIGUOUS_AUDIT_ENTITY_TYPES["contractor_docs"])

    steps.append((
        f"Audit-log entries for the above ({', '.join(audit_entity_types)})",
        AuditLog,
        {"entity_type_in": audit_entity_types},
    ))
    return steps


def _delete_step(label, model, filters, dry_run):
    if "entity_type_in" in filters:
        q = model.query.filter(model.entity_type.in_(filters["entity_type_in"]))
    else:
        q = model.query.filter_by(**filters) if filters else model.query
    count = q.count()
    print(f"  {'[DRY RUN] would delete' if dry_run else 'Deleting'} {count:>6} row(s) - {label}")
    if not dry_run and count:
        q.delete(synchronize_session=False)
    return count


def run(confirm, include_attendance, include_compliance, include_approvals,
        include_contractor_docs, delete_orphan_evidence_files):
    dry_run = not confirm
    steps = plan(include_attendance, include_compliance, include_approvals, include_contractor_docs)

    print("=" * 70)
    print("MineGuard demo/transactional data cleanup")
    print("Mode:", "DRY RUN (no changes will be made)" if dry_run else "LIVE - CHANGES WILL BE COMMITTED")
    print("=" * 70)

    if not any([include_attendance, include_compliance, include_approvals, include_contractor_docs]):
        print("(No optional tables selected - only the core transactional set below.)")
    print()

    # Snapshot evidence filenames still referenced by the *ambiguous* tables
    # that are NOT being cleared this run, so the orphan sweep never removes
    # a file a retained record still needs.
    upload_folder = None
    filenames_before = {}
    if delete_orphan_evidence_files:
        upload_folder = current_app.config["UPLOAD_FOLDER"]
        for model, cols in EVIDENCE_COLUMNS.items():
            filenames_before[model] = _collect_evidence_filenames(model, cols)

    total = 0
    try:
        for label, model, filters in steps:
            total += _delete_step(label, model, filters, dry_run)

        if dry_run:
            print()
            print(f"TOTAL rows that would be deleted: {total}")
            print("Nothing was changed. Re-run with --confirm to apply.")
            db.session.rollback()
            return 0

        db.session.commit()
        print()
        print(f"TOTAL rows deleted: {total}")

    except Exception:
        db.session.rollback()
        print()
        print("ERROR — an exception occurred, the transaction was rolled back, NOTHING was committed.")
        raise

    # --- Verification against the brief's checklist -----------------------
    print()
    print("Post-cleanup verification:")
    checks = [
        ("Issues", Issue),
        ("Inspections", Inspection),
        ("Corrective actions", Action),
        ("Environmental observations", EnvironmentalObservation),
        ("Grievances", Grievance),
        ("Transactional notifications", Notification),
    ]
    all_zero = True
    for label, model in checks:
        c = _count(model)
        all_zero = all_zero and (c == 0)
        print(f"  {label}: {c}")
    print("  ->", "ALL CLEAR (0 across the board)" if all_zero else "NOT all zero - investigate before proceeding")

    # --- Optional orphaned-evidence-file sweep -----------------------------
    if delete_orphan_evidence_files:
        print()
        print("Orphaned evidence file sweep:")
        still_referenced = set()
        for model, cols in EVIDENCE_COLUMNS.items():
            still_referenced |= _collect_evidence_filenames(model, cols)

        removed, kept_missing = 0, 0
        try:
            on_disk = set(os.listdir(upload_folder))
        except FileNotFoundError:
            on_disk = set()

        # Only ever consider files that existed before this run and are not
        # referenced by ANY evidence-bearing row (deleted or retained,
        # across every model - not just the ones this run touched).
        candidate_files = set()
        for names in filenames_before.values():
            candidate_files |= names

        for fname in sorted(candidate_files):
            if fname in still_referenced:
                continue  # a retained record still needs it
            if fname not in on_disk:
                continue  # already missing - nothing to remove
            path = os.path.join(upload_folder, fname)
            # Defensive: never follow the name outside the upload folder.
            if os.path.dirname(os.path.abspath(path)) != os.path.abspath(upload_folder):
                continue
            os.remove(path)
            removed += 1
        print(f"  Removed {removed} orphaned file(s) from {upload_folder}")
    else:
        print()
        print("(Evidence files on disk were left untouched - pass --delete-orphan-evidence-files to sweep them.)")

    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--confirm", action="store_true",
                         help="Actually delete. Without this flag, only a dry-run report is printed.")
    parser.add_argument("--include-attendance", action="store_true")
    parser.add_argument("--include-compliance", action="store_true")
    parser.add_argument("--include-approvals", action="store_true")
    parser.add_argument("--include-contractor-docs", action="store_true")
    parser.add_argument("--delete-orphan-evidence-files", action="store_true",
                         help="After DB cleanup, remove upload files no remaining record of any kind references.")
    args = parser.parse_args()

    app = create_app()
    with app.app_context():
        return run(
            confirm=args.confirm,
            include_attendance=args.include_attendance,
            include_compliance=args.include_compliance,
            include_approvals=args.include_approvals,
            include_contractor_docs=args.include_contractor_docs,
            delete_orphan_evidence_files=args.delete_orphan_evidence_files,
        )


if __name__ == "__main__":
    sys.exit(main())
