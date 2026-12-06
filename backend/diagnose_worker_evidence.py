"""
Diagnostic (and optional repair) for the "Worker Issue evidence shows
Evidence unavailable" problem.

WHY THIS SCRIPT EXISTS
-----------------------
The full Worker Issue evidence pipeline (upload -> save_evidence_file() ->
Issue.photo_path -> API -> Issue Detail -> renderEvidence() ->
GET /uploads/<filename>) was traced end-to-end in the current codebase and
is correct: save_evidence_file() always writes a bare, already-safe
filename like "ISS_20260912_143022_a1b2c3d4.jpg" (see backend/utils.py),
and every place that reads Issue.photo_path uses that same bare filename.

The one place a *stored* value could legitimately fail to load is
views.py's `/uploads/<filename>` route, which - correctly, for security -
rejects any request where `secure_filename(filename) != filename` (see
that file's comments). If a given Issue's `photo_path` in the database is
NOT already a bare filename - e.g. it still has a directory prefix
("uploads/xyz.jpg"), backslashes, or characters `secure_filename()` would
normalize away - every request for it will silently 404, and the frontend
correctly (by design) renders that as "Evidence unavailable" rather than a
broken image icon. This is the most plausible remaining explanation for
reports like ISS-0001, and it only affects *stored data*, not code, so it
can't be caught by py_compile/node --check.

This script finds any Issue whose stored photo_path isn't already a bare,
`secure_filename()`-stable filename, and (only with --fix) rewrites the DB
column to the normalized bare filename - the exact same normalization
already used defensively in the frontend's renderEvidence(). It never
touches the file on disk, never invents/downloads/generates a file, and
never touches Inspection or Action evidence (out of scope for this bug -
Inspection evidence is already working and was intentionally left alone).

USAGE
-----
    python3 -m backend.diagnose_worker_evidence            # report only
    python3 -m backend.diagnose_worker_evidence --fix       # normalize DB paths
"""
import argparse
import os
from werkzeug.utils import secure_filename
from .app import create_app
from .models import db, Issue


def _normalize(path):
    """Mirrors static/js/app.js's renderEvidence() normalization exactly:
    take the last path segment after splitting on both '/' and '\\'."""
    return str(path).replace("\\", "/").split("/")[-1] if path else None


def run(fix=False):
    app = create_app()
    with app.app_context():
        upload_dir = app.config["UPLOAD_FOLDER"]
        issues = Issue.query.filter(Issue.photo_path.isnot(None)).order_by(Issue.id).all()

        if not issues:
            print("No Issues have a photo_path set - nothing to check.")
            return

        clean, needs_normalize, missing_on_disk = [], [], []

        for issue in issues:
            raw = issue.photo_path
            normalized = _normalize(raw)
            safe = secure_filename(normalized) if normalized else None

            if normalized != raw:
                needs_normalize.append((issue, raw, normalized))
            elif safe != normalized:
                # Bare filename, but not something /uploads/ would ever
                # serve as-is (would still 404). Can't safely auto-fix this
                # one (don't know what the "correct" name was), just flag it.
                missing_on_disk.append((issue, raw, "not a safe/servable filename"))
                continue
            else:
                clean.append(issue)

            check_name = safe or normalized
            if check_name and not os.path.isfile(os.path.join(upload_dir, check_name)):
                missing_on_disk.append((issue, raw, f"file not found on disk at {upload_dir}"))

        print(f"Checked {len(issues)} Issue(s) with photo_path set.")
        print(f"  OK (bare, servable, file present):        {len(clean)}")
        print(f"  Stored path needs normalizing:             {len(needs_normalize)}")
        print(f"  File missing from disk / unfixable name:   {len(missing_on_disk)}")

        if needs_normalize:
            print("\nIssues with a non-bare photo_path (fixable):")
            for issue, raw, normalized in needs_normalize:
                print(f"  {issue.code}: {raw!r} -> {normalized!r}")

        if missing_on_disk:
            print("\nIssues whose evidence file cannot be served even after normalizing")
            print("(this means the actual file is gone / was never saved - a data problem,")
            print(" not something any code change can fix):")
            for issue, raw, reason in missing_on_disk:
                print(f"  {issue.code}: {raw!r} - {reason}")

        if fix and needs_normalize:
            for issue, raw, normalized in needs_normalize:
                issue.photo_path = normalized
            db.session.commit()
            print(f"\n--fix applied: normalized photo_path for {len(needs_normalize)} Issue(s).")
        elif needs_normalize:
            print("\nRun again with --fix to normalize the paths above (DB column only;")
            print("no files are moved, created, or deleted).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fix", action="store_true", help="Normalize non-bare photo_path values in the DB.")
    args = parser.parse_args()
    run(fix=args.fix)
