from datetime import datetime
from flask import Blueprint, request, jsonify
from .utils import jwt_required as login_required, current_user
from .models import db, Contractor, log_action
from .utils import roles_required, next_code, parse_float

contractors_bp = Blueprint("contractors", __name__)


def _parse_date(s):
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None


@contractors_bp.get("")
@login_required
def list_contractors():
    q = Contractor.query
    if current_user.role in ("manager", "inspector"):
        q = q.filter(Contractor.mine_id.in_(current_user.accessible_mine_ids()))
    mine_id = request.args.get("mine_id", type=int)
    if mine_id:
        if not current_user.can_access_mine(mine_id):
            return jsonify({"error": "Forbidden: outside your mine access"}), 403
        q = q.filter(Contractor.mine_id == mine_id)
    contractors = q.order_by(Contractor.created_at.desc()).all()
    return jsonify({"contractors": [c.to_dict() for c in contractors]})


@contractors_bp.post("")
@roles_required("manager")
def create_contractor():
    data = request.get_json(silent=True) or {}
    required = ["company_name", "contract_code", "work_type"]
    missing = [f for f in required if not data.get(f)]
    if missing:
        return jsonify({"error": f"Missing fields: {', '.join(missing)}"}), 400
    if Contractor.query.filter_by(contract_code=data["contract_code"]).first():
        return jsonify({"error": "contract_code already exists"}), 409
    mine_id = data.get("mine_id") or current_user.mine_id
    if not current_user.can_access_mine(mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403

    c = Contractor(
        company_name=data["company_name"],
        contract_code=data["contract_code"],
        mine_id=mine_id,
        work_type=data["work_type"],
        start_date=_parse_date(data.get("start_date")),
        end_date=_parse_date(data.get("end_date")),
        documents_total=int(data.get("documents_total") or 0),
        documents_verified=int(data.get("documents_verified") or 0),
        safety_training_verified=bool(data.get("safety_training_verified")),
    )
    c.compliance_status = "Compliant" if (c.documents_total and c.documents_verified >= c.documents_total and c.safety_training_verified) else "Pending"
    db.session.add(c)
    db.session.flush()
    log_action(current_user.id, f"Added contractor {c.company_name} ({c.contract_code})", "contractor", c.id)
    db.session.commit()
    return jsonify({"contractor": c.to_dict()}), 201


@contractors_bp.patch("/<int:contractor_id>")
@roles_required("manager")
def update_contractor(contractor_id):
    c = Contractor.query.get_or_404(contractor_id)
    if not current_user.can_access_mine(c.mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403
    data = request.get_json(silent=True) or {}
    for field in ("work_type", "compliance_status", "safety_training_verified", "documents_total", "documents_verified"):
        if field in data:
            setattr(c, field, data[field])
    for field in ("start_date", "end_date"):
        if field in data:
            setattr(c, field, _parse_date(data[field]))
    log_action(current_user.id, f"Updated contractor {c.contract_code}", "contractor", c.id)
    db.session.commit()
    return jsonify({"contractor": c.to_dict()})


@contractors_bp.get("/<int:contractor_id>")
@login_required
def get_contractor(contractor_id):
    """Aggregate contractor view: the contract itself, its linked workers,
    their attendance today, open issues traced to this contractor, and its
    compliance documents - so a manager can actually understand contractor
    compliance from real linked records instead of an isolated page."""
    from .models import User, Attendance, Issue, ContractorDocument
    from datetime import datetime as _dt

    c = Contractor.query.get_or_404(contractor_id)
    if not current_user.can_access_mine(c.mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403

    workers = User.query.filter_by(contractor_id=c.id).all()
    today = _dt.utcnow().date()
    today_attendance = {a.user_id: a.status for a in Attendance.query.filter(
        Attendance.date == today, Attendance.user_id.in_([w.id for w in workers])
    ).all()} if workers else {}

    open_issues = Issue.query.filter_by(contractor_id=c.id).filter(Issue.status != "CLOSED").order_by(Issue.created_at.desc()).all()
    documents = ContractorDocument.query.filter_by(contractor_id=c.id).order_by(ContractorDocument.uploaded_at.desc()).all()

    data = c.to_dict()
    data["workers"] = [{**w.to_dict(), "attendance_today": today_attendance.get(w.id, "Not Checked In")} for w in workers]
    data["open_issues"] = [i.to_dict() for i in open_issues]
    data["documents"] = [d.to_dict() for d in documents]
    return jsonify({"contractor": data})


@contractors_bp.get("/<int:contractor_id>/documents")
@login_required
def list_contractor_documents(contractor_id):
    from .models import ContractorDocument
    c = Contractor.query.get_or_404(contractor_id)
    if not current_user.can_access_mine(c.mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403
    docs = ContractorDocument.query.filter_by(contractor_id=c.id).order_by(ContractorDocument.uploaded_at.desc()).all()
    return jsonify({"documents": [d.to_dict() for d in docs]})


@contractors_bp.post("/<int:contractor_id>/documents")
@roles_required("manager")
def upload_contractor_document(contractor_id):
    from .models import ContractorDocument
    from .utils import save_evidence_file

    c = Contractor.query.get_or_404(contractor_id)
    if not current_user.can_access_mine(c.mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403

    doc_type = (request.form.get("doc_type") or "").strip()
    if not doc_type:
        return jsonify({"error": "doc_type is required"}), 400
    file = request.files.get("document")
    if not file:
        return jsonify({"error": "document file is required"}), 400
    try:
        path = save_evidence_file(file, prefix="CDOC")
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    doc = ContractorDocument(
        contractor_id=c.id, doc_type=doc_type, file_path=path,
        expiry_date=_parse_date(request.form.get("expiry_date")), uploaded_by=current_user.id,
    )
    db.session.add(doc)
    c.documents_total = (c.documents_total or 0) + 1
    log_action(current_user.id, f"Uploaded {doc_type} for contractor {c.contract_code}", "contractor", c.id)
    db.session.commit()
    return jsonify({"document": doc.to_dict(), "contractor": c.to_dict()}), 201

