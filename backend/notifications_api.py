from flask import Blueprint, jsonify
from .utils import jwt_required as login_required, current_user
from .models import db, Notification
from .escalation import sync_escalations

notifications_bp = Blueprint("notifications", __name__)


@notifications_bp.get("")
@login_required
def list_notifications():
    sync_escalations(min_interval_seconds=30)
    items = Notification.query.filter_by(user_id=current_user.id).order_by(Notification.created_at.desc()).limit(30).all()
    unread = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()
    return jsonify({"notifications": [n.to_dict() for n in items], "unread_count": unread})


@notifications_bp.post("/<int:notif_id>/read")
@login_required
def mark_read(notif_id):
    n = Notification.query.get_or_404(notif_id)
    if n.user_id != current_user.id:
        return jsonify({"error": "Forbidden"}), 403
    n.is_read = True
    db.session.commit()
    return jsonify({"notification": n.to_dict()})


@notifications_bp.post("/read-all")
@login_required
def mark_all_read():
    Notification.query.filter_by(user_id=current_user.id, is_read=False).update({"is_read": True})
    db.session.commit()
    return jsonify({"ok": True})

