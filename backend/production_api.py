from datetime import datetime, timedelta
from flask import Blueprint, request, jsonify
from .utils import jwt_required as login_required, current_user
from .models import db, ProductionRecord, log_action

production_bp = Blueprint("production", __name__)


def _parse_date(s):
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


@production_bp.get("")
@login_required
def list_production():
    q = ProductionRecord.query
    mine_id = request.args.get("mine_id", type=int)
    scope = current_user.accessible_mine_ids()
    if scope is not None:
        q = q.filter(ProductionRecord.mine_id.in_(scope))
        if mine_id:
            q = q.filter_by(mine_id=mine_id)
    elif mine_id:
        q = q.filter_by(mine_id=mine_id)
    records = q.order_by(ProductionRecord.date.desc()).limit(60).all()
    return jsonify({"records": [r.to_dict() for r in records]})


@production_bp.get("/summary")
@login_required
def summary():
    """Today's figures and month-to-date totals, computed on the fly - nothing cached
    or hardcoded. Scoped to the manager's mine, or aggregated across all mines for
    head office / regulatory / admin."""
    mine_id = request.args.get("mine_id", type=int)
    scope = current_user.accessible_mine_ids()
    if mine_id and not current_user.can_access_mine(mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403
    if not mine_id and scope is not None and len(scope) == 1:
        mine_id = next(iter(scope))  # the common single-mine case: pick it implicitly

    q = ProductionRecord.query
    if mine_id:
        q = q.filter_by(mine_id=mine_id)
    elif scope is not None:
        q = q.filter(ProductionRecord.mine_id.in_(scope))

    today = datetime.utcnow().date()
    today_rec = q.filter_by(date=today).first() if mine_id else None
    month_start = today.replace(day=1)
    month_records = q.filter(ProductionRecord.date >= month_start, ProductionRecord.date <= today).all()

    month_target = sum(r.target_tonnes for r in month_records)
    month_actual = sum(r.actual_tonnes for r in month_records)

    trend_start = today - timedelta(days=29)
    trend_records = ProductionRecord.query.filter(ProductionRecord.date >= trend_start)
    if mine_id:
        trend_records = trend_records.filter_by(mine_id=mine_id)
    elif scope is not None:
        trend_records = trend_records.filter(ProductionRecord.mine_id.in_(scope))
    trend_records = trend_records.order_by(ProductionRecord.date).all()

    return jsonify({
        "today": today_rec.to_dict() if today_rec else None,
        "month_target": month_target,
        "month_actual": month_actual,
        "month_achievement_pct": round((month_actual / month_target) * 100, 1) if month_target else 0,
        "trend": [r.to_dict() for r in trend_records],
    })


@production_bp.post("")
@login_required
def log_production():
    if current_user.role not in ("manager", "admin"):
        return jsonify({"error": "Only Mine Managers can log production figures"}), 403
    data = request.get_json(silent=True) or {}
    date = _parse_date(data.get("date")) or datetime.utcnow().date()
    if not data.get("target_tonnes") or data.get("actual_tonnes") is None:
        return jsonify({"error": "target_tonnes and actual_tonnes are required"}), 400
    mine_id = data.get("mine_id") or current_user.mine_id
    if not current_user.can_access_mine(mine_id):
        return jsonify({"error": "Forbidden: outside your mine access"}), 403

    rec = ProductionRecord.query.filter_by(mine_id=mine_id, date=date).first()
    if rec:
        rec.target_tonnes = float(data["target_tonnes"])
        rec.actual_tonnes = float(data["actual_tonnes"])
    else:
        rec = ProductionRecord(
            mine_id=mine_id, date=date,
            target_tonnes=float(data["target_tonnes"]), actual_tonnes=float(data["actual_tonnes"]),
            reported_by=current_user.id,
        )
        db.session.add(rec)
    db.session.flush()
    log_action(current_user.id, f"Logged production for {date.isoformat()}: {data['actual_tonnes']}T / {data['target_tonnes']}T", "production", rec.id)
    db.session.commit()
    return jsonify({"record": rec.to_dict()}), 201

