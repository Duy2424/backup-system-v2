"""Route cua server, moi nhom chuc nang mot Flask blueprint. create_app (server/server.py) dang ky tat ca."""
from server.routes import (
    accounts, agent_api, agents, backups, cloud, jobs, kho, network, notifications, overview, pages, schedules, storage,
)

BLUEPRINTS = (
    pages.bp, accounts.bp, overview.bp, backups.bp, jobs.bp, agents.bp, notifications.bp, kho.bp, schedules.bp,
    network.bp, cloud.bp, agent_api.bp, storage.bp,
)


def register_blueprints(app):
    for bp in BLUEPRINTS:
        app.register_blueprint(bp)
