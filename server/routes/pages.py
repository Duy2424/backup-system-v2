"""Trang web (giao dien quan tri chay tren trinh duyet) va /api/ping de kiem tra server con song."""
from flask import Blueprint, jsonify, render_template

from shared import config, database

bp = Blueprint("pages", __name__)


@bp.get("/")
def index():
    return render_template("app.html", version=config.VERSION)


@bp.get("/api/ping")
def api_ping():
    return jsonify({"ok": True, "time": database.now_iso(), "version": config.VERSION})
