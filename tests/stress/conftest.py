"""High-pressure tests (concurrency, fault injection, fuzzing). Slow, so they only run on demand:

    BKS_STRESS=1 python -m pytest tests/stress -q          (new random seed every run)
    BKS_STRESS=1 BKS_STRESS_SEED=123 python -m pytest ...  (replay a failing run)

Everything stays inside pytest's temp dirs and 127.0.0.1; S3 is mocked (moto), nothing touches the network
configuration, firewall or services of the machine.
"""
import os
import random
import zlib

import pytest

from shared import config

STRESS = os.environ.get("BKS_STRESS") == "1"
collect_ignore_glob = [] if STRESS else ["test_*.py"]

_SEED = int(os.environ.get("BKS_STRESS_SEED") or random.SystemRandom().randrange(1, 1 << 30))


def pytest_report_header():
    return f"stress seed: {_SEED} (replay with BKS_STRESS_SEED={_SEED})" if STRESS else None


@pytest.fixture()
def env(env, monkeypatch):
    """Same as the normal tests, but behind the web server used in production."""
    from server.server import web_server
    from tests.stress._util import WebServer
    web = WebServer(web_server(env.app, "127.0.0.1", 0))
    env.url = web.url
    monkeypatch.setattr(config, "SERVER_URL", web.url)
    yield env
    web.close()


@pytest.fixture()
def rng(request):
    """Per-test RNG: different every run, reproducible with BKS_STRESS_SEED."""
    seed = _SEED ^ zlib.crc32(request.node.name.encode())
    print(f"\n[{request.node.name}] seed={_SEED}")
    return random.Random(seed)
