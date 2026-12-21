"""/api/ping de kiem tra server con song."""
from flask import Blueprint, jsonify

from shared import config, database

bp = Blueprint("pages", __name__)


@bp.get("/api/ping")
def api_ping():
    return jsonify({"ok": True, "time": database.now_iso(), "version": config.VERSION})
