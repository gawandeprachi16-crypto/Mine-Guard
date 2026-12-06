import os
import uuid
import math
import secrets
from functools import wraps
from datetime import datetime, timezone, timedelta
from flask import request, jsonify, current_app, g
from werkzeug.local import LocalProxy
import jwt
from jwt import PyJWKClient
import requests

current_user = LocalProxy(lambda: getattr(g, "current_user", None))

# --- MineGuard-issued app session tokens -----------------------------------
#
# The browser session cookie ("sb_access_token"/"sb_refresh_token") always
# holds a token *we* mint and verify with our own SECRET_KEY - never a raw
# Supabase token. Supabase is only used, per-user, to check a password (when
# that user has a real email linked to a Supabase Auth identity) or to send
# a recovery email. Login authenticates the credential; the session itself
# is always a MineGuard-issued token so that verifying it never depends on
# whether Supabase is configured or reachable. This is what actually keeps
# a user logged in after a successful /login response - see auth.py.

APP_SESSION_ACCESS_TTL = timedelta(hours=12)
APP_SESSION_REFRESH_TTL = timedelta(days=7)


def issue_app_session_token(user, token_type="access"):
    ttl = APP_SESSION_ACCESS_TTL if token_type == "access" else APP_SESSION_REFRESH_TTL
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user.id),
        "eid": user.employee_id,
        "typ": token_type,
        "iat": now,
        "exp": now + ttl,
    }
    return jwt.encode(payload, current_app.config["SECRET_KEY"], algorithm="HS256")


def verify_app_session_token(token, expected_type="access"):
    """Verifies a MineGuard-issued session token. Raises on invalid/expired
    tokens; returns the decoded payload on success."""
    payload = jwt.decode(
        token,
        current_app.config["SECRET_KEY"],
        algorithms=["HS256"],
        options={"require": ["exp", "sub", "typ"]},
    )
    if payload.get("typ") != expected_type:
        raise jwt.InvalidTokenError("Unexpected token type")
    return payload

_jwks_client = None


def get_jwks_client(refresh=False):
    global _jwks_client
    if _jwks_client is None or refresh:
        supabase_url = os.environ.get("SUPABASE_URL", "").rstrip("/")
        if supabase_url:
            url = f"{supabase_url}/auth/v1/.well-known/jwks.json"
            _jwks_client = PyJWKClient(url, cache_jwk_set=True, lifespan=3600)
    return _jwks_client


def verify_supabase_jwt(token):
    """Verifies Supabase JWT using public JWKS and asymmetric ES256 (with RS256/HS256 fallback).
    Handles dynamic kid header, key rotation, standard claims validation."""
    client = get_jwks_client()
    if not client:
        raise ValueError("Supabase URL not configured")

    try:
        signing_key = client.get_signing_key_from_jwt(token)
    except Exception:
        # Handle key rotation by forcing a refresh of JWKS
        client = get_jwks_client(refresh=True)
        signing_key = client.get_signing_key_from_jwt(token)

    return jwt.decode(
        token,
        signing_key.key,
        algorithms=["ES256", "RS256", "HS256"],
        audience="authenticated",
        leeway=60,
        options={"require": ["exp", "sub"]}
    )


def refresh_supabase_session(refresh_token):
    """Refreshes a Supabase session using the refresh token."""
    supabase_url = os.environ.get("SUPABASE_URL", "").rstrip("/")
    anon_key = os.environ.get("SUPABASE_ANON_KEY", "")
    if not supabase_url or not anon_key:
        return None

    url = f"{supabase_url}/auth/v1/token?grant_type=refresh_token"
    headers = {"apikey": anon_key, "Content-Type": "application/json"}
    try:
        r = requests.post(url, json={"refresh_token": refresh_token}, headers=headers, timeout=10)
        if r.status_code == 200:
            return r.json()
    except Exception as e:
        current_app.logger.warning(f"Error refreshing Supabase token: {e}")
    return None


def jwt_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not current_user:
            return jsonify({"error": "Not authenticated"}), 401
        return fn(*args, **kwargs)
    return wrapper


ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "mp4", "mov", "webm", "pdf"}


def roles_required(*roles):
    def decorator(fn):
        @wraps(fn)
        @jwt_required
        def wrapper(*args, **kwargs):
            if current_user.role not in roles and current_user.role != "admin":
                return jsonify({"error": "Forbidden: insufficient role"}), 403
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def normalize_evidence_filename(path):
    """Reduces a stored evidence path to the bare filename /uploads/<filename>
    actually serves. save_evidence_file() below already returns a bare name
    for every *new* record, so this is a no-op in the normal case - it only
    matters for legacy rows (in any evidence-bearing model - Issue,
    Inspection, Action, ComplianceRequirement, EnvironmentalObservation,
    Grievance, ContractorDocument) created before that was guaranteed (a
    directory prefix like "uploads/x.jpg" or a Windows-style "uploads\\x.jpg"),
    and as a defensive guarantee against any future caller that isn't as
    careful. Used by views.py's _find_evidence_record() for every one of
    those models, and mirrors the exact same normalization the frontend's
    renderEvidence() already applies defensively on read.
    """
    if not path:
        return path
    return str(path).replace("\\", "/").split("/")[-1]


def save_evidence_file(file_storage, prefix="EVD"):
    filename = file_storage.filename or ""
    # allowed_file() already existed but was never actually called here, so
    # any extension (or none at all - "." not in filename would previously
    # raise an unhandled IndexError from the bare rsplit below) was silently
    # accepted and written to disk. Every caller already wraps this in
    # try/except ValueError expecting exactly this validation, so raising
    # here is completing existing behavior, not introducing new callers.
    if not allowed_file(filename):
        raise ValueError(
            f"Unsupported or missing file extension. Allowed types: {', '.join(sorted(ALLOWED_EXTENSIONS))}"
        )
    ext = filename.rsplit(".", 1)[1].lower()
    unique_name = f"{prefix}_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}.{ext}"
    # Defensive: the folder is created once at app startup (see app.py), but
    # some hosts reset local/ephemeral disk under a running process. Re-
    # asserting it here means a save never fails just because the directory
    # itself went missing after startup.
    os.makedirs(current_app.config["UPLOAD_FOLDER"], exist_ok=True)
    dest = os.path.join(current_app.config["UPLOAD_FOLDER"], unique_name)
    file_storage.save(dest)
    return unique_name


def parse_float(val):
    try:
        return float(val) if val not in (None, "") else None
    except (ValueError, TypeError):
        return None


def parse_required_coordinates(data):
    """Authoritative backend check for field-reporting endpoints where
    geolocation is mandatory (issue reports, inspections, environmental
    observations, grievances). Never trusts frontend validation alone.

    Returns (lat, lng, None) once both values are present and within valid
    WGS84 ranges. Otherwise returns (None, None, error_message) so the
    caller can reject the request with a 4xx - this never substitutes a
    default, mine, or otherwise fabricated coordinate."""
    lat = parse_float(data.get("latitude"))
    lng = parse_float(data.get("longitude"))
    if lat is None or lng is None or not (-90 <= lat <= 90) or not (-180 <= lng <= 180):
        return None, None, "A valid device location (latitude and longitude) is required to submit this report."
    return lat, lng, None


def parse_datetime(val):
    if not val:
        return None
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(val, fmt)
        except ValueError:
            pass
    return None


def next_code(model, prefix):
    # Base the next code on the highest existing numeric suffix for this
    # prefix, not on row count -- deleted rows would otherwise cause a
    # previously-used code to be regenerated (unique constraint violation).
    # Note: intentionally no .with_for_update() here -- PostgreSQL rejects
    # FOR UPDATE combined with aggregate functions (e.g. MAX()); ordering
    # by code descending and taking the first row avoids that entirely.
    matching_code = (
        model.query
        .filter(model.code.like(f"{prefix}-%"))
        .order_by(model.code.desc())
        .with_entities(model.code)
        .first()
    )

    next_num = 1

    if matching_code:
        try:
            next_num = int(matching_code[0].rsplit("-", 1)[-1]) + 1
        except (ValueError, IndexError):
            next_num = 1

    return f"{prefix}-{next_num:04d}"


def haversine_meters(lat1, lng1, lat2, lng2):
    """Returns great-circle distance between two (lat, lng) points in metres."""
    if None in (lat1, lng1, lat2, lng2):
        return None
    r = 6371000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lng2 - lng1)
    a = (math.sin(delta_phi / 2.0) ** 2
         + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2.0) ** 2)
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return r * c
