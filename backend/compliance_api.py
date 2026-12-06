import re
from datetime import datetime
from flask import Blueprint, request, jsonify, current_app
from .utils import jwt_required as login_required, current_user
from .models import db, ComplianceRequirement, log_action, create_approval, notify_role
from .utils import roles_required, save_evidence_file, parse_datetime

compliance_bp = Blueprint("compliance", __name__)


def _refresh_status(req):
    """Derives Pending/Due Soon/Overdue from the due date unless already marked
    Compliant, or currently awaiting Head Office approval (see upload_document)."""
    if req.status in ("Compliant", "Under Review"):
        return
    now = datetime.utcnow()
    if req.due_date < now:
        req.status = "Overdue"
    elif (req.due_date - now).days <= 7:
        req.status = "Due Soon"
    else:
        req.status = "Pending"


@compliance_bp.get("")
@login_required
def list_requirements():
    q = ComplianceRequirement.query
    if current_user.role in ("manager", "inspector"):
        q = q.filter(ComplianceRequirement.mine_id.in_(current_user.accessible_mine_ids()))
    mine_id = request.args.get("mine_id", type=int)
    if mine_id:
        if not current_user.can_access_mine(mine_id):
            return jsonify({"error": "Forbidden: outside your mine access"}), 403
        q = q.filter(ComplianceRequirement.mine_id == mine_id)
    reqs = q.order_by(ComplianceRequirement.due_date).all()
    for r in reqs:
        _refresh_status(r)
    db.session.commit()
    return jsonify({"requirements": [r.to_dict() for r in reqs]})


@compliance_bp.post("")
@roles_required("manager")
def create_requirement():
    data = request.get_json(silent=True) or {}
    required = ["title", "due_date"]
    missing = [f for f in required if not data.get(f)]
    if missing:
        return jsonify({"error": f"Missing fields: {', '.join(missing)}"}), 400
    mine_id = data.get("mine_id") or current_user.mine_id
    if not current_user.can_access_mine(mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403
    req = ComplianceRequirement(
        mine_id=mine_id,
        title=data["title"],
        category=data.get("category"),
        due_date=parse_datetime(data["due_date"]),
        responsible_user_id=data.get("responsible_user_id"),
    )
    db.session.add(req)
    db.session.flush()
    log_action(current_user.id, f"Added compliance requirement: {req.title}", "compliance", req.id)
    db.session.commit()
    return jsonify({"requirement": req.to_dict()}), 201


@compliance_bp.post("/<int:req_id>/document")
@roles_required("manager")
def upload_document(req_id):
    """Uploads a certificate/document and runs OCR to extract certificate number,
    mine reference and expiry date, updating the compliance record automatically."""
    req = ComplianceRequirement.query.get_or_404(req_id)
    if not current_user.can_access_mine(req.mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403
    file = request.files.get("document")
    if not file:
        return jsonify({"error": "document file is required"}), 400
    try:
        path = save_evidence_file(file, prefix="CERT")
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    req.evidence_path = path
    extracted_text, fields, confidence = _run_ocr(current_app.config["UPLOAD_FOLDER"] + "/" + path)
    req.ocr_extracted = extracted_text
    req.ocr_confidence = confidence
    if fields.get("certificate_no"):
        req.certificate_no = fields["certificate_no"]
    if fields.get("valid_until"):
        req.due_date = fields["valid_until"]
    if fields.get("holder"):
        req.ocr_holder = fields["holder"]
    req.status = "Under Review"

    log_action(current_user.id, f"Uploaded document for {req.title} (OCR {'succeeded' if extracted_text else 'found no text'}, confidence {confidence if confidence is not None else 'n/a'})", "compliance", req.id)
    db.session.flush()
    appr = create_approval(
        entity_type="compliance", entity_id=req.id, mine_id=req.mine_id,
        requested_by=current_user.id, approver_role="head_office",
        comment=f"Evidence uploaded for {req.title}" + (" — low OCR confidence, manual verification recommended" if confidence is not None and confidence < 60 else ""),
    )
    notify_role("head_office", f"Compliance submission awaiting approval: {req.title}", mine_id=req.mine_id, entity_type="approval", entity_id=appr.id)
    db.session.commit()
    return jsonify({
        "requirement": req.to_dict(), "approval": appr.to_dict(),
        "ocr_fields": fields, "ocr_text_preview": (extracted_text or "")[:400], "ocr_confidence": confidence,
    })


def _run_ocr(filepath):
    """Best-effort OCR: extracts raw text with pytesseract, then pulls out a
    certificate number, expiry date, and holder name with simple regex, plus
    an overall confidence score (mean per-word confidence from Tesseract's
    own output - never a fabricated number). Returns ('', {}, None) if OCR
    isn't available or the file isn't an image/PDF - this never blocks the
    upload itself, it only skips the auto-fill."""
    text = ""
    confidences = []
    try:
        import pytesseract
        if filepath.lower().endswith(".pdf"):
            from pdf2image import convert_from_path
            pages = convert_from_path(filepath, dpi=200)[:3]
        else:
            from PIL import Image
            pages = [Image.open(filepath)]
        for page in pages:
            text += "\n" + pytesseract.image_to_string(page)
            try:
                data = pytesseract.image_to_data(page, output_type=pytesseract.Output.DICT)
                confidences += [int(c) for c in data.get("conf", []) if str(c).lstrip("-").isdigit() and int(c) >= 0]
            except Exception:
                pass
    except Exception:
        return "", {}, None

    confidence = round(sum(confidences) / len(confidences), 1) if confidences else None

    fields = {}
    # Prefer a strong structural match (e.g. CERT-2026-1024) over keyword-adjacent
    # text, since OCR frequently mangles the word "Certificate" itself but tends
    # to get the alphanumeric code right.
    strong_match = re.search(r"\b([A-Z]{2,8}-\d{2,4}-\d{2,8})\b", text)
    if strong_match:
        fields["certificate_no"] = strong_match.group(1)
    else:
        cert_match = re.search(r"(certificate|cert)\D{0,10}?([A-Z0-9][A-Z0-9\-\/]{3,})", text, re.IGNORECASE)
        if cert_match:
            fields["certificate_no"] = cert_match.group(2)

    date_match = re.search(r"(valid\s*until|expiry|expires?)\D{0,10}?(\d{1,2}[\/\-]\d{1,2}[\/\-]\d{2,4})", text, re.IGNORECASE)
    if date_match:
        raw = date_match.group(2).replace("-", "/")
        for fmt in ("%d/%m/%Y", "%d/%m/%y", "%m/%d/%Y"):
            try:
                fields["valid_until"] = datetime.strptime(raw, fmt)
                break
            except ValueError:
                continue

    holder_match = re.search(r"(issued\s*to|holder|m/s\.?)\s*[:\-]?\s*([A-Za-z0-9&.,' \-]{4,80})", text, re.IGNORECASE)
    if holder_match:
        fields["holder"] = holder_match.group(2).strip(" .,-")

    return text, fields, confidence

