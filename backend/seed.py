"""
Bootstraps the system with the minimum data required for it to be usable:
- Mine records (the organisational structure the app is built around)
- One login account per role, added to the Mine Employee Registry.

There is no public sign-up screen by design (per the spec: only authorised
mine personnel may access the system), so *some* account has to exist before
anyone can log in. These are real, functional accounts stored in the same
users table as any account an admin creates later - not mock/demo records
layered on top of the app. No Issues, Actions or Inspections are seeded;
all of that is created for real as people use the system.

Initial passwords are never hardcoded in source control. Provide
MINEGUARD_SEED_PASSWORD in the environment or enter it interactively via
getpass when prompted.
"""
import getpass
import os
import sys
from .app import create_app
from .models import db, User, Mine


def _resolve_seed_password():
    pw = (os.environ.get("MINEGUARD_SEED_PASSWORD") or "").strip()
    if not pw and sys.stdin.isatty():
        pw = getpass.getpass("Enter initial password for newly seeded accounts (min 8 chars): ").strip()
    if len(pw) < 8:
        raise SystemExit(
            "ERROR: A bootstrap password of at least 8 characters is required. "
            "Set MINEGUARD_SEED_PASSWORD or run interactively."
        )
    return pw


def seed_all():
    app = create_app()

    with app.app_context():
        # Schema is owned by Alembic migrations (see /migrations). Run
        # `flask db upgrade` before this script in a fresh environment;
        # create_all() here is just a safety net for a brand-new SQLite
        # dev database that hasn't been migrated yet.
        db.create_all()

        if not Mine.query.first():
            mines = [
                Mine(name="Mine A", location="Jharia Coalfield, Jharkhand"),
                Mine(name="Mine B", location="Korba Coalfield, Chhattisgarh"),
                Mine(name="Mine C", location="Talcher Coalfield, Odisha"),
            ]
            db.session.add_all(mines)
            db.session.commit()
            print("Seeded mines:", [m.name for m in mines])

        mine_a = Mine.query.filter_by(name="Mine A").first()
        mine_b = Mine.query.filter_by(name="Mine B").first()
        mine_c = Mine.query.filter_by(name="Mine C").first()

        accounts = [
            dict(employee_id="MNE001", name="Suresh Yadav", role="worker", department="Field Operations", mine=mine_a),
            dict(employee_id="MNE002", name="Amit Verma", role="inspector", department="Safety", mine=mine_a),
            dict(employee_id="MNE003", name="Rahul Singh", role="manager", department="Management", mine=mine_a),
            dict(employee_id="MNE004", name="Rakesh Kumar", role="action_officer", department="Maintenance", mine=mine_a),
            dict(employee_id="MNE005", name="Priya Sharma", role="head_office", department="Corporate", mine=None),
            dict(employee_id="REG001", name="Dr. Meena Iyer", role="regulatory", department="DGMS", mine=None),
            dict(employee_id="ADMIN01", name="System Administrator", role="admin", department="IT", mine=None),
            # Mine B
            dict(employee_id="MNB001", name="Ravi Nair", role="worker", department="Field Operations", mine=mine_b),
            dict(employee_id="MNB003", name="Sunita Rao", role="manager", department="Management", mine=mine_b),
            dict(employee_id="MNB004", name="Vikram Das", role="action_officer", department="Maintenance", mine=mine_b),
            # Mine C
            dict(employee_id="MNC001", name="Anita Kujur", role="worker", department="Field Operations", mine=mine_c),
            dict(employee_id="MNC003", name="Deepak Patra", role="manager", department="Management", mine=mine_c),
        ]

        missing_accounts = [
            acc for acc in accounts
            if not User.query.filter_by(employee_id=acc["employee_id"]).first()
        ]
        if not missing_accounts:
            print("All bootstrap accounts already exist.")
            return

        seed_password = _resolve_seed_password()
        for acc in missing_accounts:
            u = User(
                employee_id=acc["employee_id"],
                name=acc["name"],
                role=acc["role"],
                department=acc["department"],
                mine_id=acc["mine"].id if acc["mine"] else None,
                status="Active",
            )
            u.set_password(seed_password)
            db.session.add(u)
            print(f"Created login: {acc['employee_id']} -> {acc['role']} ({acc['mine'].name if acc['mine'] else 'no mine'})")

        db.session.commit()
        print("\nSeed complete. Update individual user passwords via the Admin panel or password recovery.")


if __name__ == "__main__":
    seed_all()
