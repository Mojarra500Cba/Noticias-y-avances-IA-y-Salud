from fastapi.testclient import TestClient

from app.kill_switch import KillSwitchGuard
from app.main import app


def test_healthz_and_fail_closed_kill_switch_endpoint() -> None:
    client = TestClient(app)
    health = client.get("/healthz")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    ks = client.get("/v1/kill-switch/status")
    assert ks.status_code == 200
    assert ks.json()["active"] is True


def test_kill_switch_guard_fail_closed_behaviors() -> None:
    # Both confirm inactive -> allowed
    guard_ok = KillSwitchGuard(
        redis_reader=lambda: False,
        postgres_reader=lambda: False,
        fail_closed=True,
    )
    assert guard_ok.check().active is False

    # Redis throws -> blocked (fail-closed)
    def _boom() -> bool:
        raise RuntimeError("connection lost")

    guard_redis_down = KillSwitchGuard(
        redis_reader=_boom,
        postgres_reader=lambda: False,
        fail_closed=True,
    )
    res = guard_redis_down.check()
    assert res.active is True
    assert res.source == "redis_error"

    # Postgres reports active -> blocked
    guard_pg_on = KillSwitchGuard(
        redis_reader=lambda: False,
        postgres_reader=lambda: True,
        fail_closed=True,
    )
    assert guard_pg_on.check().active is True
    assert guard_pg_on.check().source == "postgres"
