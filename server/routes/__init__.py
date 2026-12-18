"""Route cua server theo nhom chuc nang (Flask blueprint); create_app (server/server.py) dang ky tat ca."""
from server.routes import (
    accounts, agents, backups, cloud, jobs, kho, network, notifications, overview, pages, schedules,
)

BLUEPRINTS = (
    pages.bp, accounts.bp, overview.bp, backups.bp, jobs.bp, agents.bp, notifications.bp, kho.bp, schedules.bp,
    network.bp, cloud.bp,
)


def register_blueprints(app):
    for bp in BLUEPRINTS:
        app.register_blueprint(bp)
