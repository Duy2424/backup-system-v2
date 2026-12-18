"""Route cua server theo nhom chuc nang (Flask blueprint); create_app (server/server.py) dang ky tat ca."""
from server.routes import accounts, overview, pages

BLUEPRINTS = (pages.bp, accounts.bp, overview.bp)


def register_blueprints(app):
    for bp in BLUEPRINTS:
        app.register_blueprint(bp)
