import os
import secrets
import jwt
from flask import Flask, jsonify, request, g
from flask_migrate import Migrate
from dotenv import load_dotenv
from apscheduler.schedulers.background import BackgroundScheduler
from .models import db, User
from .utils import issue_app_session_token, verify_app_session_token

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(BASE_DIR, ".env"))

migrate = Migrate()
_scheduler = None
_DEV_EPHEMERAL_SECRET = None
_PLACEHOLDER_SECRETS = {
    "dev-secret-change-in-production",
    "replace-with-a-long-random-secret",
    "changeme",
    "secret",
}


def _resolve_secret_key(app):
    """Resolve Flask SECRET_KEY without keeping a hardcoded fallback in source.

    In production (MINEGUARD_ENV=production or FLASK_ENV=production), a strong
    MINEGUARD_SECRET (at least 32 characters, non-placeholder) is required.
    In development/testing, if MINEGUARD_SECRET is unset, an ephemeral per-process
    secret is generated at runtime (restarting the process invalidates existing
    sessions).
    """
    global _DEV_EPHEMERAL_SECRET
    env = (os.environ.get("MINEGUARD_ENV") or os.environ.get("FLASK_ENV") or "").strip().lower()
    secret = (os.environ.get("MINEGUARD_SECRET") or "").strip()

    is_valid = bool(secret) and secret.lower() not in _PLACEHOLDER_SECRETS
    if env == "production":
        if not is_valid or len(secret) < 32:
            raise RuntimeError(
                "MINEGUARD_SECRET must be set to a strong random value (at least 32 characters) in production."
            )
        return secret

    if is_valid:
        return secret

    if _DEV_EPHEMERAL_SECRET is None:
        _DEV_EPHEMERAL_SECRET = secrets.token_hex(32)
        app.logger.warning(
            "MINEGUARD_SECRET is not set; using an ephemeral runtime secret for development/testing. "
            "Restarting the server will invalidate existing sessions."
        )
    return _DEV_EPHEMERAL_SECRET


def _start_scheduler(app):
    """Runs escalation + contractor-document-expiry sync every minute in the
    background, instead of only lazily whenever someone happens to load a
    dashboard/issues page."""
    global _scheduler
    if _scheduler is not None:
        return

    if app.debug and os.environ.get("WERKZEUG_RUN_MAIN") != "true":
        return

    from .escalation import sync_escalations, sync_shift_absences

    def _job():
        with app.app_context():
            try:
                sync_escalations()
                sync_shift_absences()
            except Exception:
                db.session.rollback()
                raise

    _scheduler = BackgroundScheduler(daemon=True)
    _scheduler.add_job(_job, "interval", minutes=1, id="escalation_sync", replace_existing=True)
    _scheduler.start()

    import atexit
    atexit.register(lambda: _scheduler.shutdown(wait=False))


def _upload_dir():
    """Single source of truth for the evidence upload folder - read lazily
    (like _database_url() below) rather than snapshotted at module-import
    time, so MINEGUARD_UPLOAD_DIR is honored whenever create_app() runs,
    including when it's set programmatically after this module was first
    imported (e.g. per-test-class isolation in the test suite)."""
    env_upload = os.environ.get("MINEGUARD_UPLOAD_DIR")
    if env_upload:
        return env_upload if os.path.isabs(env_upload) else os.path.abspath(os.path.join(BASE_DIR, env_upload))
    return os.path.abspath(os.path.join(BASE_DIR, "uploads"))


def _database_url():
    """Single source of truth for the DB connection."""
    url = os.environ.get("MINEGUARD_DATABASE_URL")
    if url:
        if url.startswith("postgres://"):
            url = url.replace("postgres://", "postgresql://", 1)
        return url
    return f"sqlite:///{os.path.join(BASE_DIR, 'mineguard.dev.db')}"


def create_app():
    app = Flask(
        __name__,
        template_folder=os.path.join(BASE_DIR, "templates"),
        static_folder=os.path.join(BASE_DIR, "static"),
    )
    db_url = _database_url()
    engine_options = {"pool_pre_ping": True}
    if db_url.startswith("postgresql"):
        engine_options.update({
            "pool_size": 10,
            "max_overflow": 10,
            "pool_recycle": 180,
        })

    app.config["SECRET_KEY"] = _resolve_secret_key(app)
    app.config["SQLALCHEMY_DATABASE_URI"] = db_url
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    app.config["SQLALCHEMY_ENGINE_OPTIONS"] = engine_options
    app.config["UPLOAD_FOLDER"] = _upload_dir()
    app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024

    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    db.init_app(app)
    migrate.init_app(app, db)

    @app.before_request
    def authenticate_and_csrf():
        g.current_user = None

        if request.method == "OPTIONS":
            return

        # CSRF Protection: check state-changing methods
        if request.method in ["POST", "PUT", "PATCH", "DELETE"]:
            cookie_csrf = request.cookies.get("csrf_token")
            header_csrf = request.headers.get("X-CSRF-Token")

            # Public unauthenticated endpoints that might be called without prior session cookie
            if request.endpoint in ["auth.login", "auth.forgot_password", "auth.reset_password"]:
                # If cookie is present, validate header; if first-time visit, allow
                if cookie_csrf and header_csrf != cookie_csrf:
                    return jsonify({"error": "CSRF token invalid"}), 403
            else:
                if not cookie_csrf or not header_csrf or cookie_csrf != header_csrf:
                    return jsonify({"error": "CSRF token missing or invalid"}), 403

        # Exclude public or static routes from auth extraction. Evidence
        # files ("views.uploaded_file") deliberately are NOT in this list -
        # they carry the same mine-scoped/RBAC data as the records that
        # reference them (issue/inspection/action/etc. photos), so the route
        # authenticates like any other and additionally checks mine access
        # in views.py.
        if request.endpoint in [
            "auth.login",
            "auth.forgot_password",
            "auth.reset_password",
            "views.reset_password_page",
            "views.service_worker",
            "static"
        ]:
            return

        # Extract the MineGuard app session token from its HttpOnly cookie
        # (or Bearer header, for API/mobile clients). This token is always
        # one *we* issued at login (see auth.py / utils.issue_app_session_token)
        # - it is never a raw Supabase token, so verifying it never depends
        # on Supabase being configured or reachable.
        token = request.cookies.get("sb_access_token")
        if not token and request.headers.get("Authorization"):
            auth_h = request.headers.get("Authorization")
            if auth_h.startswith("Bearer "):
                token = auth_h[7:]

        if not token:
            return

        payload = None
        try:
            payload = verify_app_session_token(token, expected_type="access")
        except jwt.ExpiredSignatureError:
            refresh_tok = request.cookies.get("sb_refresh_token")
            if refresh_tok:
                try:
                    refresh_payload = verify_app_session_token(refresh_tok, expected_type="refresh")
                    refreshed_user = User.query.filter_by(id=int(refresh_payload["sub"]), status="Active").first()
                    if refreshed_user:
                        new_access = issue_app_session_token(refreshed_user, "access")
                        new_refresh = issue_app_session_token(refreshed_user, "refresh")
                        request.environ["mineguard_new_tokens"] = {
                            "access_token": new_access,
                            "refresh_token": new_refresh,
                        }
                        payload = verify_app_session_token(new_access, expected_type="access")
                except Exception as e:
                    app.logger.warning(f"Session refresh failed: {e}")
        except Exception as e:
            app.logger.warning(f"Session token verification failed: {e}")

        if payload:
            sub = payload.get("sub")
            if sub:
                from sqlalchemy.orm import selectinload
                user = (
                    User.query.options(
                        selectinload(User.mine),
                        selectinload(User.mine_access_rows),
                    )
                    .filter_by(id=int(sub), status="Active")
                    .first()
                )
                if user:
                    g.current_user = user

    @app.after_request
    def attach_tokens_and_csrf(response):
        # Refresh session cookies if refreshed during this request
        new_tokens = request.environ.get("mineguard_new_tokens")
        if new_tokens:
            response.set_cookie(
                "sb_access_token",
                new_tokens["access_token"],
                httponly=True,
                samesite="Lax",
                secure=request.is_secure
            )
            if "refresh_token" in new_tokens:
                response.set_cookie(
                    "sb_refresh_token",
                    new_tokens["refresh_token"],
                    httponly=True,
                    samesite="Lax",
                    secure=request.is_secure
                )

        # Ensure CSRF token cookie is set for the browser.
        #
        # IMPORTANT: only issue one here if this response isn't *already*
        # setting one itself (e.g. auth.login / auth.me, which mint a
        # csrf_token cookie and return its exact value in the JSON body so
        # the client knows what to echo back in X-CSRF-Token). Checking
        # request.cookies alone is not enough - that only tells us whether
        # the *incoming* request had a csrf_token cookie, not whether the
        # response we're about to send is already setting one. Without this
        # guard, a fresh login would get two conflicting Set-Cookie:
        # csrf_token headers (one from the view, one generated here with a
        # different random value); the browser keeps whichever is last, and
        # it silently stops matching the token the JSON body told the
        # client to send - so the very next authenticated POST/PUT/PATCH/
        # DELETE fails CSRF validation even though the client did everything
        # right.
        already_setting_csrf_cookie = any(
            cookie_header.split("=", 1)[0].strip() == "csrf_token"
            for cookie_header in response.headers.getlist("Set-Cookie")
        )
        if not request.cookies.get("csrf_token") and not already_setting_csrf_cookie:
            token = secrets.token_hex(32)
            response.set_cookie("csrf_token", token, httponly=False, samesite="Lax", secure=request.is_secure)

        return response

    from .auth import auth_bp
    from .issues_api import issues_bp
    from .actions_api import actions_bp
    from .inspections_api import inspections_bp
    from .dashboard_api import dashboard_bp
    from .admin_api import admin_bp
    from .notifications_api import notifications_bp
    from .compliance_api import compliance_bp
    from .contractors_api import contractors_bp
    from .production_api import production_bp
    from .gis_api import gis_bp
    from .attendance_api import attendance_bp
    from .grievances_api import grievances_bp
    from .environmental_api import environmental_bp
    from .approvals_api import approvals_bp
    from .reports_api import reports_bp
    from .views import views_bp

    app.register_blueprint(views_bp)
    app.register_blueprint(auth_bp, url_prefix="/api/auth")
    app.register_blueprint(issues_bp, url_prefix="/api/issues")
    app.register_blueprint(actions_bp, url_prefix="/api/actions")
    app.register_blueprint(inspections_bp, url_prefix="/api/inspections")
    app.register_blueprint(dashboard_bp, url_prefix="/api")
    app.register_blueprint(admin_bp, url_prefix="/api/admin")
    app.register_blueprint(notifications_bp, url_prefix="/api/notifications")
    app.register_blueprint(compliance_bp, url_prefix="/api/compliance")
    app.register_blueprint(contractors_bp, url_prefix="/api/contractors")
    app.register_blueprint(production_bp, url_prefix="/api/production")
    app.register_blueprint(gis_bp, url_prefix="/api/gis")
    app.register_blueprint(attendance_bp, url_prefix="/api/attendance")
    app.register_blueprint(grievances_bp, url_prefix="/api/grievances")
    app.register_blueprint(environmental_bp, url_prefix="/api/environmental")
    app.register_blueprint(approvals_bp, url_prefix="/api/approvals")
    app.register_blueprint(reports_bp, url_prefix="/api/reports")

    _start_scheduler(app)

    return app


if __name__ == "__main__":
    app = create_app()
    app.run(host="0.0.0.0", port=4046, debug=True)
