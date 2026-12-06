"""Backend-only Supabase Auth admin operations.

Everything here uses the Supabase SERVICE ROLE key and must never run
anywhere the frontend can reach it - it is only ever imported by
admin_api.py (server-side employee registry) and migrate_to_supabase_auth.py.

This module exists to keep a MineGuard employee's real email in sync with a
Supabase Auth identity (for password-recovery emails), without creating
duplicate Supabase users when an admin edits an existing employee.
"""
import os
import requests

_TIMEOUT = 10


def _config():
    url = os.environ.get("SUPABASE_URL", "").rstrip("/")
    service_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
    return url, service_key


def is_configured():
    url, service_key = _config()
    return bool(url and service_key)


def _headers(service_key):
    return {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
        "Content-Type": "application/json",
    }


def find_user_by_email(email):
    """Looks up an existing Supabase Auth user by email. Returns the
    Supabase user dict, or None if not found / not configured / on error."""
    url, service_key = _config()
    if not url or not service_key or not email:
        return None
    try:
        r = requests.get(
            f"{url}/auth/v1/admin/users",
            params={"page": 1, "per_page": 1000},
            headers=_headers(service_key),
            timeout=_TIMEOUT,
        )
        if r.status_code == 200:
            for u in r.json().get("users", []):
                if (u.get("email") or "").lower() == email.lower():
                    return u
    except Exception:
        pass
    return None


def create_user(email, password, metadata=None):
    """Creates a new, pre-confirmed Supabase Auth user. Returns the created
    user dict, or (None, error_message) tuple-ish via return None on failure
    with the caller checking is_configured() separately for cause."""
    url, service_key = _config()
    if not url or not service_key:
        return None, "Supabase is not configured on this server."
    payload = {
        "email": email,
        "password": password,
        "email_confirm": True,
        "user_metadata": metadata or {},
    }
    try:
        r = requests.post(
            f"{url}/auth/v1/admin/users", json=payload, headers=_headers(service_key), timeout=_TIMEOUT
        )
        if r.status_code in (200, 201):
            return r.json(), None
        try:
            err = r.json().get("msg") or r.json().get("error_description") or r.text
        except Exception:
            err = r.text
        return None, f"Supabase rejected the new account: {err}"
    except Exception as e:
        return None, f"Could not reach Supabase: {e}"


def update_user(supabase_uid, *, email=None, password=None, metadata=None):
    """Updates an existing Supabase Auth user's email/password/metadata.
    Returns (True, None) on success or (False, error_message) on failure."""
    url, service_key = _config()
    if not url or not service_key:
        return False, "Supabase is not configured on this server."
    payload = {}
    if email is not None:
        payload["email"] = email
    if password is not None:
        payload["password"] = password
    if metadata is not None:
        payload["user_metadata"] = metadata
    if not payload:
        return True, None
    try:
        r = requests.put(
            f"{url}/auth/v1/admin/users/{supabase_uid}",
            json=payload,
            headers=_headers(service_key),
            timeout=_TIMEOUT,
        )
        if r.status_code == 200:
            return True, None
        try:
            err = r.json().get("msg") or r.json().get("error_description") or r.text
        except Exception:
            err = r.text
        return False, f"Supabase rejected the update: {err}"
    except Exception as e:
        return False, f"Could not reach Supabase: {e}"


def sync_employee_identity(user, new_password=None):
    """Ensures `user` (a MineGuard User row, not yet committed) has a
    Supabase Auth identity consistent with its current .email, creating or
    updating it as needed - and never creating a second Supabase user for
    an employee that already has one (checked via user.supabase_uid first,
    then by looking the email up in Supabase before creating).

    Mutates user.supabase_uid in place when a new link is made. The caller
    is still responsible for db.session.commit().

    Returns a warning string to surface to the admin, or None if everything
    is fine (including the normal case of a user with no real email, which
    is not an error - they simply won't have Supabase-backed login/recovery
    until an email is assigned).

    First-time linking (user.supabase_uid not yet set) NEVER invents a
    password. The whole point of this function is that the employee's
    MineGuard local password and their Supabase Auth password must be the
    *same, admin-chosen* password - a randomly generated one would silently
    strand them with a working local password and an unusable/unknown
    Supabase one. If no explicit new_password is supplied for a first-time
    link, no Supabase identity is created or linked here; the caller
    (admin_api.py) is expected to have already validated this case and
    surfaced it to the admin, but this function refuses on its own too as a
    second line of defense regardless of caller.
    """
    if not user.email:
        return None

    if not is_configured():
        return "This employee's email was saved, but Supabase is not configured on this server, so Supabase-based login and password recovery will not work for them yet."

    email = user.email.strip()

    if user.supabase_uid:
        # Already linked: an email-only update must never touch the
        # Supabase password. update_user() only includes "password" in the
        # payload it sends when new_password is not None, so passing
        # new_password straight through here already does the right thing
        # for both the email-only case (password left alone) and the
        # password-change case (both systems updated together).
        ok, err = update_user(
            user.supabase_uid,
            email=email,
            password=new_password,
            metadata={"employee_id": user.employee_id, "name": user.name, "role": user.role},
        )
        if not ok:
            return f"Employee saved, but could not sync the email/password change to Supabase Auth: {err}"
        return None

    # Not yet linked. This is a first-time email link, so an explicit,
    # admin-chosen password is required - never fall back to a random one.
    if not new_password:
        return (
            "Employee's email was saved, but no Supabase Auth login was created because this is the first "
            "time a real email has been linked for this employee and no password was provided. Set a "
            "password for this employee to enable their email-based login and password recovery."
        )

    existing = find_user_by_email(email)
    if existing:
        user.supabase_uid = existing.get("id")
        update_user(user.supabase_uid, password=new_password)
        return None

    sb_user, err = create_user(
        email,
        new_password,
        metadata={"employee_id": user.employee_id, "name": user.name, "role": user.role},
    )
    if not sb_user:
        return f"Employee saved, but could not create a Supabase Auth account for this email: {err}"
    user.supabase_uid = sb_user.get("id")
    return None
