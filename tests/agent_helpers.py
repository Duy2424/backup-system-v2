"""
Dang ky may cho test. API cua agent chi nhan khoa rieng cua may (X-Agent-Id + X-Agent-Key) - may dang ky bang MA DANG
KY (dk_..., quan tri tao o app: May tram > Them may); token tai khoan khong con dung cho agent.
"""
import platform
import uuid

import requests

from shared import database


def make_code(user, uses=1, hours=24, note="test"):
    """Ma dang ky cho tai khoan `user` (nhu bam Them may > Tao ma dang ky). Chi tra ma - CSDL chi giu SHA-256."""
    return database.create_enroll_token(user["id"], hours, uses, note, "test")[1]


def enroll(url, user, host, code=None, uid=None):
    """Dang ky 1 may qua API that -> (header khoa may, agent_id)."""
    uid = uid or str(uuid.uuid4())
    r = requests.post(f"{url}/api/agents/enroll", headers={"X-Enroll-Token": code or make_code(user)},
                      json={"agent_uid": uid, "hostname": host, "version": "test", "engine": "v1"}, timeout=10)
    assert r.status_code == 201, r.text
    d = r.json()
    return {"X-Agent-Id": uid, "X-Agent-Key": d["agent_key"]}, d["agent_id"]


def enrolled_identity(env, host=None, user=None, path=None):
    """agent.identity.Identity da dang ky (file danh tinh trong thu muc tam cua test) - dung cho agent.ServerApi.
    host mac dinh = ten may (nhu agent that khong dat AGENT_NAME)."""
    from agent.identity import Identity, code_fingerprint
    ident = Identity(str(path or env.tmp / f"identity-{uuid.uuid4().hex[:8]}.json"))
    code = make_code(user or env.admin)
    _h, _aid = enroll(env.url, user or env.admin, host or platform.node(), code, uid=ident.agent_uid)
    ident.agent_key, ident.agent_id, ident.server = _h["X-Agent-Key"], _aid, env.url
    ident.enrolled_with = code_fingerprint(code)
    ident.save()
    return ident


def agent_api(env, host=None, user=None):
    """agent.ServerApi cua 1 may da dang ky."""
    import agent.agent as A
    return A.ServerApi(env.url, enrolled_identity(env, host, user))


def agent_user(env, user=None, host=None):
    """user dict cho perform_backup / perform_restore (v1 .bkup): gui / tai file bang khoa rieng cua 1 may."""
    u = dict(user or env.admin)
    h, _aid = enroll(env.url, u, host or platform.node())
    u["_auth_headers"] = h
    return u
