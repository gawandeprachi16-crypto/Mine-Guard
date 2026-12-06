"""
Run this to check DB connection, see existing users, and seed if needed.
Usage: .venv\\Scripts\\python.exe check_and_seed.py

Initial passwords are read from MINEGUARD_SEED_PASSWORD or entered
interactively via getpass if no users exist yet.
"""
import getpass
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from backend.app import create_app
from backend.models import db, User, Mine


def _resolve_seed_password():
    pw = (os.environ.get("MINEGUARD_SEED_PASSWORD") or "").strip()
    if not pw and sys.stdin.isatty():
        pw = getpass.getpass("Enter initial password for newly seeded accounts (min 8 chars): ").strip()
    if len(pw) < 8:
        print("ERROR: Set MINEGUARD_SEED_PASSWORD (min 8 chars) or run interactively to seed accounts.")
        sys.exit(1)
    return pw


app = create_app()

with app.app_context():
    # --- 1. Test DB connection ---
    try:
        db.engine.connect()
        print("Database connected OK!")
    except Exception as e:
        print(f"DB connection FAILED: {e}")
        sys.exit(1)

    # --- 2. Check existing users ---
    try:
        users = User.query.all()
        print(f"\nUsers in database: {len(users)}")
        for u in users:
            print(f"   - {u.employee_id} | {u.role} | {u.status}")
    except Exception as e:
        print(f"Could not read users: {e}")
        print("Tables might be missing. Run: flask --app backend.app:create_app db upgrade")
        sys.exit(1)

    # --- 3. Seed if no users ---
    if len(users) == 0:
        print("\nNo users found. Seeding now...")
        seed_password = _resolve_seed_password()

        # Create mines
        if not Mine.query.first():
            mines = [
                Mine(name="Mine A", location="Jharia Coalfield, Jharkhand"),
                Mine(name="Mine B", location="Korba Coalfield, Chhattisgarh"),
                Mine(name="Mine C", location="Talcher Coalfield, Odisha"),
            ]
            db.session.add_all(mines)
            db.session.commit()
            print("   Mines created")

        mine_a = Mine.query.filter_by(name="Mine A").first()

        accounts = [
            dict(employee_id="MNE001", name="Suresh Yadav",        role="worker",         mine=mine_a),
            dict(employee_id="MNE002", name="Amit Verma",          role="inspector",      mine=mine_a),
            dict(employee_id="MNE003", name="Rahul Singh",         role="manager",        mine=mine_a),
            dict(employee_id="MNE004", name="Rakesh Kumar",        role="action_officer", mine=mine_a),
            dict(employee_id="MNE005", name="Priya Sharma",        role="head_office",    mine=None),
            dict(employee_id="REG001", name="Dr. Meena Iyer",      role="regulatory",     mine=None),
            dict(employee_id="ADMIN01", name="System Administrator", role="admin",        mine=None),
        ]

        for acc in accounts:
            u = User(
                employee_id=acc["employee_id"],
                name=acc["name"],
                role=acc["role"],
                department="General",
                mine_id=acc["mine"].id if acc["mine"] else None,
                status="Active",
            )
            u.set_password(seed_password)
            db.session.add(u)
            print(f"   Created: {acc['employee_id']} -> {acc['role']}")

        db.session.commit()
        print("\nSeeding complete! Sign in using your configured bootstrap password.")

    else:
        print("\nUsers already exist — seeding not needed.")
