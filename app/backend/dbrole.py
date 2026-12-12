"""Database role for this deployment: primary (read/write) or standby (read-only).

The standby region does not own the database. It follows the primary's
replica (see entrypoint.sh) and must never write to the database file, or it
would diverge from the replica it is following. This module is the single
place that decides which role is active, so the app, the health check and the
entrypoint cannot disagree.

DB_ROLE=primary (default) is exactly the previous behavior, so the primary
region and local development are unchanged.
"""

import os

PRIMARY = "primary"
STANDBY = "standby"

_VALID = {PRIMARY, STANDBY}


def current_role() -> str:
    """Return the active role. An unrecognised value is a configuration error.

    Failing closed matters here: treating a typo such as "standy" as primary
    would let a standby region write to a database it is only meant to follow.
    """
    raw = os.getenv("DB_ROLE", PRIMARY).strip().lower()
    if raw not in _VALID:
        raise RuntimeError(
            f"Invalid DB_ROLE={raw!r}; expected one of {sorted(_VALID)}. "
            "Refusing to start rather than guess which region owns the database."
        )
    return raw


def is_standby() -> bool:
    return current_role() == STANDBY


# Routes a standby must still answer even though they are not GETs:
# the login flow (cookie only; see routes.users) and health probes. Everything
# else that changes state is refused with 503 by the standby middleware.
STANDBY_ALLOWED_WRITE_PATHS = frozenset(
    {
        "/api/auth/login",  # issues a cookie; no database write
        "/api/auth/logout",  # clears the cookie; revocation is skipped on a standby
    }
)

STANDBY_MESSAGE = (
    "This region is the read-only standby. Writes are accepted only by the "
    "primary region. If the primary is down, an operator must promote this "
    "region first."
)
