import os
from flask import Blueprint, render_template, send_from_directory, current_app, abort
from werkzeug.utils import secure_filename
from .utils import current_user, normalize_evidence_filename

views_bp = Blueprint("views", __name__)


@views_bp.get("/")
def index():
    if current_user:
        return render_template("app.html", user=current_user)
    return render_template("login.html")


@views_bp.get("/reset-password")
def reset_password_page():
    """Landing page for a Supabase recovery email link (see
    auth.forgot_password's redirect_to and auth.reset_password). Supabase
    appends the recovery access_token as a URL hash fragment, which never
    reaches the server - so this route just serves the page shell; the page
    itself reads location.hash and calls /api/auth/reset-password."""
    return render_template("reset_password.html")


@views_bp.get("/sw.js")
def service_worker():
    """Served from the root path (not /static/sw.js) so its default scope covers
    the whole app - a service worker's scope is capped at the directory it's
    served from unless the server sends Service-Worker-Allowed, so this is the
    simplest way to let it control '/' and every hash route under it."""
    resp = send_from_directory(current_app.static_folder, "sw.js")
    resp.headers["Service-Worker-Allowed"] = "/"
    resp.headers["Content-Type"] = "application/javascript"
    return resp


def _find_evidence_record(model, field_name, filename):
    """Returns the first `model` row whose `field_name` column resolves to
    `filename`, checking every evidence-bearing model the exact same way.

    Every *new* write already goes through save_evidence_file(), which only
    ever returns a bare filename - so the indexed exact-match lookup below
    is the only query that runs for current-format data, in every module.

    Some rows predate that guarantee, though (a directory prefix like
    "uploads/x.jpg", or a Windows-style "uploads\\x.jpg"), and that legacy
    shape isn't specific to any one module - it was just never checked for
    outside of Issue.photo_path. The fallback normalizes each remaining
    candidate the same way save_evidence_file() and the frontend's
    renderEvidence() already do, and runs identically for all seven
    evidence fields below. It never writes anything back to the database -
    this only affects how a request is resolved to a record, never the
    stored value itself.
    """
    column = getattr(model, field_name)
    record = model.query.filter(column == filename).first()
    if record:
        return record
    for candidate in model.query.filter(column.isnot(None), column != filename).all():
        if normalize_evidence_filename(getattr(candidate, field_name)) == filename:
            return candidate
    return None


def _evidence_owner(filename):
    """Resolves a bare evidence filename to (mine_id, owner_user_ids) by
    checking every model that actually stores an evidence/photo/document
    path - the exhaustive set already used by save_evidence_file() callers:
    Issue, Inspection, Action, ComplianceRequirement, EnvironmentalObservation,
    Grievance, ContractorDocument. owner_user_ids mirrors each module's own
    existing view-authorization rule (_can_view_issue, _can_view_inspection,
    grievances_api._can_view, etc.) so this never grants access beyond what
    that record's own detail page already allows, and never restricts below
    it either. Returns (None, set()) if the filename isn't referenced by any
    of them - an evidence file only has meaning in relation to the record
    that references it, so an unreferenced file has nothing to authorize
    against and is treated as not found.
    """
    from .models import (
        Issue, Inspection, Action, ComplianceRequirement,
        EnvironmentalObservation, Grievance, ContractorDocument,
    )

    issue = _find_evidence_record(Issue, "photo_path", filename)
    if issue:
        return issue.mine_id, {issue.reported_by, issue.assigned_to}

    inspection = _find_evidence_record(Inspection, "photo_path", filename)
    if inspection:
        return inspection.mine_id, {inspection.inspector_id}

    action = _find_evidence_record(Action, "evidence_path", filename)
    if action:
        return (action.issue.mine_id if action.issue else None), {action.assigned_to}

    comp = _find_evidence_record(ComplianceRequirement, "evidence_path", filename)
    if comp:
        return comp.mine_id, {comp.responsible_user_id}

    env = _find_evidence_record(EnvironmentalObservation, "evidence_path", filename)
    if env:
        return env.mine_id, {env.recorded_by, env.assessed_by}

    grievance = _find_evidence_record(Grievance, "evidence_path", filename)
    if grievance:
        return grievance.mine_id, {grievance.worker_id, grievance.assigned_to}

    cdoc = _find_evidence_record(ContractorDocument, "file_path", filename)
    if cdoc:
        return (cdoc.contractor.mine_id if cdoc.contractor else None), {cdoc.uploaded_by}

    return None, set()


@views_bp.get("/uploads/<path:filename>")
def uploaded_file(filename):
    """Serves an uploaded evidence file. Requires the same authenticated
    session every other API route requires (see app.py's before_request -
    this endpoint used to be explicitly exempted from it, which meant any
    evidence photo/video/document was fetchable by anyone with or guessing
    the URL, logged in or not). Beyond authentication, access is scoped to
    whichever record the file belongs to: an unrestricted role (head_office/
    regulatory/admin), the user who owns that record, or a user whose mine
    access covers that record's mine.

    A 404 (never 401/403) is returned for every rejection - a missing file,
    an unrecognized filename, and an access-denied case are all
    indistinguishable from the outside, so this never confirms to an
    unauthorized caller that a given evidence file exists."""
    if not current_user:
        abort(404)

    # secure_filename() strips directory separators/".." traversal attempts
    # and unsafe characters. send_from_directory() already guards against
    # path traversal on its own, but every stored filename is a plain
    # "PREFIX_yyyymmdd_HHMMSS_hex.ext" (see utils.save_evidence_file), so a
    # request that doesn't survive secure_filename() unchanged was never a
    # real stored filename to begin with and is rejected outright.
    safe_name = secure_filename(filename)
    if not safe_name or safe_name != filename:
        abort(404)

    mine_id, owner_user_ids = _evidence_owner(safe_name)
    if mine_id is None and not owner_user_ids:
        abort(404)  # not referenced by any known evidence-bearing record

    allowed = (
        current_user.accessible_mine_ids() is None  # head_office/regulatory/admin
        or current_user.id in owner_user_ids
        or (mine_id is not None and current_user.can_access_mine(mine_id))
    )
    if not allowed:
        abort(404)

    full_path = os.path.join(current_app.config["UPLOAD_FOLDER"], safe_name)
    if not os.path.isfile(full_path):
        abort(404)

    return send_from_directory(current_app.config["UPLOAD_FOLDER"], safe_name)


