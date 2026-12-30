from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional


@dataclass(frozen=True)
class KillSwitchStatus:
    active: bool
    source: str
    reason: str


class KillSwitchGuard:
    """Fail-closed kill switch guard checked pre-flight before any external post.

    If either Redis or PostgreSQL cannot be reached (or raises an exception),
    the guard returns active=True to prevent accidental publishing.
    """

    def __init__(
        self,
        redis_reader: Optional[Callable[[], Optional[bool]]] = None,
        postgres_reader: Optional[Callable[[], Optional[bool]]] = None,
        fail_closed: bool = True,
    ) -> None:
        self._redis_reader = redis_reader
        self._postgres_reader = postgres_reader
        self._fail_closed = fail_closed

    def check(self) -> KillSwitchStatus:
        if self._redis_reader is None and self._postgres_reader is None:
            return KillSwitchStatus(
                active=self._fail_closed,
                source="unconfigured",
                reason="no_state_backends_configured_fail_closed",
            )

        redis_active: Optional[bool] = None
        if self._redis_reader is not None:
            try:
                redis_active = self._redis_reader()
            except Exception as exc:
                if self._fail_closed:
                    return KillSwitchStatus(
                        active=True,
                        source="redis_error",
                        reason=f"redis_unavailable_fail_closed:{type(exc).__name__}",
                    )
        if redis_active is True:
            return KillSwitchStatus(active=True, source="redis", reason="kill_switch_enabled")

        pg_active: Optional[bool] = None
        if self._postgres_reader is not None:
            try:
                pg_active = self._postgres_reader()
            except Exception as exc:
                if self._fail_closed:
                    return KillSwitchStatus(
                        active=True,
                        source="postgres_error",
                        reason=f"postgres_unavailable_fail_closed:{type(exc).__name__}",
                    )
        if pg_active is True:
            return KillSwitchStatus(active=True, source="postgres", reason="kill_switch_enabled")

        if self._fail_closed and (redis_active is None or pg_active is None):
            return KillSwitchStatus(
                active=True,
                source="incomplete_state",
                reason="missing_redis_or_postgres_confirmation_fail_closed",
            )

        return KillSwitchStatus(active=False, source="verified_both", reason="publishing_allowed")
