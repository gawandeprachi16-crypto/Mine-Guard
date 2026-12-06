import os
import secrets
import sys
import requests
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)

load_dotenv(os.path.join(BASE_DIR, ".env"))

from backend.app import create_app
from backend.models import db, User


def run_migration(dry_run=True):
    app = create_app()
    with app.app_context():
        supabase_url = os.environ.get("SUPABASE_URL", "").rstrip("/")
        service_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")

        if not supabase_url or not service_key:
            print("ERROR: SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be configured in .env")
            return

        from sqlalchemy import inspect
        insp = inspect(db.engine)
        columns = [c["name"] for c in insp.get_columns("users")]
        if "supabase_uid" not in columns:
            print("NOTE: The 'supabase_uid' column does not exist on table 'users' yet.")
            print("Please run 'flask db upgrade' to apply the Alembic migration before executing this script.")
            return

        users = User.query.all()
        print(f"Total MineGuard registered users: {len(users)}")

        headers = {
            "apikey": service_key,
            "Authorization": f"Bearer {service_key}",
            "Content-Type": "application/json",
        }

        # Fetch existing users in Supabase to prevent duplicates
        existing_supabase_users = {}
        try:
            r = requests.get(f"{supabase_url}/auth/v1/admin/users?page=1&per_page=1000", headers=headers, timeout=10)
            if r.status_code == 200:
                user_list = r.json().get("users", [])
                for u in user_list:
                    if u.get("email"):
                        existing_supabase_users[u["email"].lower()] = u["id"]
        except Exception as e:
            print(f"Warning: could not query existing Supabase users: {e}")

        created_count = 0
        linked_count = 0
        skipped_count = 0

        for user in users:
            email = (user.email or f"{user.employee_id.lower()}@mineguard.internal").lower()

            if user.supabase_uid:
                print(f"[{user.employee_id}] Already linked with supabase_uid. Skipping.")
                skipped_count += 1
                continue

            if dry_run:
                print(f"[{user.employee_id}] [DRY RUN] Would provision or link email: {email}")
                continue

            # Check if user already exists in Supabase
            if email in existing_supabase_users:
                sb_uid = existing_supabase_users[email]
                user.supabase_uid = sb_uid
                db.session.commit()
                print(f"[{user.employee_id}] Linked existing Supabase user {sb_uid}")
                linked_count += 1
                continue

            # Create new user in Supabase Auth with a cryptographically random temporary password.
            # Never log or print the generated password; users should reset via /forgot-password or Admin UI.
            temp_password = secrets.token_urlsafe(24)
            payload = {
                "email": email,
                "password": temp_password,
                "email_confirm": True,
                "user_metadata": {
                    "employee_id": user.employee_id,
                    "name": user.name,
                    "role": user.role,
                },
            }

            try:
                r = requests.post(f"{supabase_url}/auth/v1/admin/users", json=payload, headers=headers, timeout=10)
                if r.status_code in (200, 201):
                    data = r.json()
                    user.supabase_uid = data.get("id")
                    db.session.commit()
                    print(f"[{user.employee_id}] Successfully created and linked Supabase user.")
                    created_count += 1
                else:
                    print(f"[{user.employee_id}] Error creating Supabase user: {r.status_code}")
            except Exception as e:
                print(f"[{user.employee_id}] Request exception: {e}")

        print("\nProvisioning Summary:")
        print(f"  Dry Run: {dry_run}")
        print(f"  Skipped (already linked): {skipped_count}")
        print(f"  Existing linked: {linked_count}")
        print(f"  Newly created: {created_count}")
        if created_count > 0:
            print("  Note: Newly created Supabase accounts use a random temporary password; set passwords via Admin UI or /forgot-password.")


if __name__ == "__main__":
    print("==================================================")
    print("MineGuard -> Supabase Auth Provisioning Utility")
    print("==================================================")
    print("This utility provisions existing MineGuard users into Supabase Auth.")
    print("It does NOT run automatically at server startup.\n")

    if len(sys.argv) > 1 and sys.argv[1] == "--execute":
        run_migration(dry_run=False)
    else:
        run_migration(dry_run=True)
        print("\nTo execute this migration against Supabase, run:")
        print("  python backend/migrate_to_supabase_auth.py --execute")
