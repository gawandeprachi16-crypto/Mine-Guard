import os
import secrets
import requests
from flask import Blueprint, request, jsonify
from .models import db, User, log_action
from .utils import jwt_required, current_user, issue_app_session_token

auth_bp = Blueprint("auth", __name__)


def _supabase_config():
    url = os.environ.get("SUPABASE_URL", "").rstrip("/")
    anon_key = os.environ.get("SUPABASE_ANON_KEY", "")
    return url, anon_key


def _app_base_url():
    """Base URL MineGuard is actually being served from, used to build the
    Supabase recovery redirect link.

    MINEGUARD_APP_URL is an optional override (e.g. behind a proxy/load
    balancer where request.host_url wouldn't be the public URL). When unset,
    request.host_url is used instead - it already reflects whatever host/port
    the app is actually being accessed on (e.g. http://localhost:2028/ in
    local dev), so no hardcoded localhost/production URL is needed either
    way.
    """
    override = os.environ.get("MINEGUARD_APP_URL")
    if override:
        return override.rstrip("/")
    return request.host_url.rstrip("/")


def _set_session_cookies(resp, user, provider_token=None):
    """Always sets our own MineGuard-issued session tokens as the
    sb_access_token/sb_refresh_token cookies, regardless of whether this
    login was checked against the local password hash or against Supabase.
    This is what the request-authentication middleware in app.py verifies
    on every subsequent request, so - unlike before - it never depends on
    Supabase being configured or on a raw Supabase token being present.

    provider_token, when given, is the *real* Supabase access token
    returned by a Supabase-checked login. It's stashed in a separate
    HttpOnly cookie solely so /logout can revoke the real Supabase session;
    it is never used for MineGuard's own request authentication.
    """
    access_token = issue_app_session_token(user, "access")
    refresh_token = issue_app_session_token(user, "refresh")
    resp.set_cookie("sb_access_token", access_token, httponly=True, samesite="Lax", secure=request.is_secure)
    resp.set_cookie("sb_refresh_token", refresh_token, httponly=True, samesite="Lax", secure=request.is_secure)
    if provider_token:
        resp.set_cookie("sb_provider_token", provider_token, httponly=True, samesite="Lax", secure=request.is_secure)
    else:
        resp.set_cookie("sb_provider_token", "", expires=0)
    return resp


@auth_bp.post("/login")
def login():
    data = request.get_json(silent=True) or {}
    employee_id = (data.get("employee_id") or "").strip()
    role = (data.get("role") or "").strip()
    password = data.get("password") or ""

    if not employee_id or not role or not password:
        return jsonify({"error": "Please complete all required fields."}), 400

    # 1. Lookup user in MineGuard database by employee_id
    user = User.query.filter_by(employee_id=employee_id).first()
    if not user:
        log_action(None, "LOGIN_FAILED", "auth", None)
        db.session.commit()
        return jsonify({"error": "Invalid Employee ID, role, or password."}), 401

    # 2. Check active status
    if user.status != "Active":
        log_action(user.id, "LOGIN_INACTIVE_ACCOUNT", "auth", user.id)
        db.session.commit()
        return jsonify({"error": "This account is not active. Contact your administrator."}), 403

    # 3. Verify selected role matches stored database role
    if (user.role or "").strip().lower() != (role or "").strip().lower():
        log_action(user.id, "LOGIN_ROLE_MISMATCH", "auth", user.id)
        db.session.commit()
        return jsonify({"error": "The selected role does not match this account."}), 401

    # 4. Verify the password. Whether that happens against Supabase Auth or
    # against the local MineGuard password hash depends on *this specific
    # user*, not just on whether Supabase is configured server-wide: only a
    # user who actually has a real email linked to a Supabase Auth identity
    # (user.supabase_uid set) can be checked against Supabase. Everyone else
    # (e.g. an account with no real email yet) is checked locally - there is
    # no Supabase identity to check them against.
    supabase_url, anon_key = _supabase_config()
    provider_token = None

    use_supabase = bool(user.supabase_uid and user.email and supabase_url and anon_key)

    if use_supabase:
        try:
            r = requests.post(
                f"{supabase_url}/auth/v1/token?grant_type=password",
                json={"email": user.email, "password": password},
                headers={"apikey": anon_key, "Content-Type": "application/json"},
                timeout=10
            )
        except Exception:
            return jsonify({"error": "Could not connect to authentication service."}), 503

        if r.status_code != 200:
            log_action(user.id, "LOGIN_FAILED", "auth", user.id)
            db.session.commit()
            return jsonify({"error": "Invalid Employee ID, role, or password."}), 401

        token_data = r.json()
        sub = token_data.get("user", {}).get("id")

        # Verify returned Supabase UID matches MineGuard user record
        if not sub or sub != user.supabase_uid:
            log_action(user.id, "SUPABASE_UID_MISMATCH", "auth", user.id)
            db.session.commit()
            return jsonify({"error": "Invalid Employee ID, role, or password."}), 401

        provider_token = token_data.get("access_token")
    else:
        if not user.check_password(password):
            log_action(user.id, "LOGIN_FAILED", "auth", user.id)
            db.session.commit()
            return jsonify({"error": "Invalid Employee ID, role, or password."}), 401

    # 5. Audit login success
    log_action(user.id, "LOGIN_SUCCESS", "auth", user.id)
    db.session.commit()

    # 6. Establish the MineGuard app session (see _set_session_cookies) and
    # issue a CSRF token.
    csrf_token = secrets.token_hex(32)
    resp = jsonify({"user": user.to_dict(), "csrf_token": csrf_token})
    _set_session_cookies(resp, user, provider_token=provider_token)
    resp.set_cookie("csrf_token", csrf_token, httponly=False, samesite="Lax", secure=request.is_secure)

    return resp


@auth_bp.post("/logout")
@jwt_required
def logout():
    # Best-effort revocation of the *real* Supabase session, if this login
    # was Supabase-checked (sb_provider_token only exists in that case - see
    # _set_session_cookies). sb_access_token itself is a MineGuard-issued
    # token and was never a valid Supabase token to send here.
    provider_token = request.cookies.get("sb_provider_token")
    if provider_token:
        supabase_url, anon_key = _supabase_config()
        if supabase_url and anon_key:
            try:
                requests.post(
                    f"{supabase_url}/auth/v1/logout",
                    headers={"apikey": anon_key, "Authorization": f"Bearer {provider_token}"},
                    timeout=5
                )
            except Exception:
                pass

    if current_user:
        log_action(current_user.id, "LOGOUT", "auth", current_user.id)
        db.session.commit()

    resp = jsonify({"success": True})
    resp.set_cookie("sb_access_token", "", expires=0)
    resp.set_cookie("sb_refresh_token", "", expires=0)
    resp.set_cookie("sb_provider_token", "", expires=0)
    resp.set_cookie("csrf_token", "", expires=0)
    return resp


@auth_bp.get("/me")
def me():
    if current_user:
        csrf_token = request.cookies.get("csrf_token") or secrets.token_hex(32)
        resp = jsonify({"user": current_user.to_dict()})
        if not request.cookies.get("csrf_token"):
            resp.set_cookie("csrf_token", csrf_token, httponly=False, samesite="Lax", secure=request.is_secure)
        return resp
    return jsonify({"user": None})


@auth_bp.post("/forgot-password")
def forgot_password():
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip()
    if not email:
        return jsonify({"error": "Email is required."}), 400

    if "@mineguard.internal" in email.lower():
        return jsonify({
            "error": "For accounts with no real registered email, password resets are managed directly by your system administrator."
        }), 400

    supabase_url, anon_key = _supabase_config()
    if not supabase_url or not anon_key:
        # No email transport is configured at all - saying "sent" here would
        # be a lie, so tell the user plainly instead of pretending it worked.
        return jsonify({
            "error": "Password recovery email is not available on this server right now. Please contact your Administrator."
        }), 503

    # Look up user if exists for audit logging
    user = User.query.filter_by(email=email).first()
    log_action(user.id if user else None, "PASSWORD_RESET_REQUESTED", "auth", user.id if user else None)
    db.session.commit()

    # redirect_to tells Supabase where the recovery link in the email should
    # point. Without it, Supabase falls back to the Site URL configured in
    # the Supabase project dashboard - which is what was sending users to
    # localhost:3000 regardless of what port MineGuard is actually running
    # on. This must also be added to that project's "Redirect URLs" allow
    # list in the Supabase dashboard, or Supabase will reject it and fall
    # back to the same misconfigured default.
    redirect_to = f"{_app_base_url()}/reset-password"

    try:
        requests.post(
            f"{supabase_url}/auth/v1/recover",
            params={"redirect_to": redirect_to},
            json={"email": email},
            headers={"apikey": anon_key, "Content-Type": "application/json"},
            timeout=10
        )
    except Exception:
        pass

    # Never reveal whether an email exists in the system (Supabase's own
    # /recover endpoint is likewise silent about unknown emails).
    return jsonify({"message": "If this email is registered in MineGuard, a recovery email has been dispatched."})


@auth_bp.post("/reset-password")
def reset_password():
    """Completes the recovery flow started by /forgot-password.

    The MineGuard reset-password page (templates/reset_password.html) reads
    the access_token Supabase places in the URL hash fragment after the user
    clicks their recovery email link, and posts it here along with the new
    password. There is no MineGuard app session at this point (the user
    isn't logged in) - the access_token *is* the proof of identity, and its
    validity/expiry is checked by Supabase itself in the call below, not by
    this app. This never bypasses Supabase's own recovery validation.
    """
    data = request.get_json(silent=True) or {}
    access_token = (data.get("access_token") or "").strip()
    new_password = data.get("password") or ""

    if not access_token:
        return jsonify({"error": "Missing or invalid recovery token. Please request a new recovery link."}), 400
    if not new_password:
        return jsonify({"error": "Please enter a new password."}), 400

    supabase_url, anon_key = _supabase_config()
    if not supabase_url or not anon_key:
        return jsonify({"error": "Password recovery is not available on this server right now. Please contact your Administrator."}), 503

    # Ask Supabase itself to update the password for the identity behind this
    # recovery access_token. Supabase is the one validating that the token is
    # a real, unexpired recovery session before it honors this - the same
    # existing Supabase Auth architecture already used for login.
    try:
        r = requests.put(
            f"{supabase_url}/auth/v1/user",
            json={"password": new_password},
            headers={
                "apikey": anon_key,
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            timeout=10
        )
    except Exception:
        return jsonify({"error": "Could not connect to authentication service."}), 503

    if r.status_code != 200:
        try:
            err = r.json().get("msg") or r.json().get("error_description") or r.json().get("error") or ""
        except Exception:
            err = ""
        if "expired" in err.lower() or "invalid" in err.lower() or r.status_code in (401, 403):
            return jsonify({"error": "This recovery link has expired or was already used. Please request a new one."}), 400
        return jsonify({"error": err or "Could not update your password. Please request a new recovery link."}), 400

    supabase_user = r.json()
    supabase_uid = supabase_user.get("id")
    supabase_email = (supabase_user.get("email") or "").strip()

    # Keep MineGuard's own local password hash (used for non-Supabase logins,
    # see login() above) in sync with the Supabase Auth password that was
    # just set, exactly like admin_api.py already does when an admin changes
    # an employee's password.
    user = None
    if supabase_uid:
        user = User.query.filter_by(supabase_uid=supabase_uid).first()
    if not user and supabase_email:
        user = User.query.filter_by(email=supabase_email).first()

    if user:
        user.set_password(new_password)
        log_action(user.id, "PASSWORD_RESET_COMPLETED", "auth", user.id)
        db.session.commit()

    return jsonify({"message": "Your password has been updated. You can now sign in with your new password."})
