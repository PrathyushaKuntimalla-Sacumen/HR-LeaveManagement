"""Application configuration.

Values are read from environment variables so the app can run unchanged in
tests, local development, and a future container. No third-party settings
library is used: the surface is small enough that a dataclass is clearer.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

APP_TITLE = "LeaveFlow"
APP_VERSION = "0.1.0"
APP_DESCRIPTION = """
HR API for requesting and approving leave.

**Identity.** Every endpoint (except the docs) expects the header
`X-Employee-Id` with an employee id. The role is looked up server-side from
that employee record; a client-supplied role is never trusted.

**Leave requests are never physically deleted.** The `D` in leave-request CRUD
is implemented as cancellation (`POST /leave-requests/{id}/cancel`), so request
history is preserved. Employees may cancel only their own PENDING request
before its start date.
"""

#: Default SQLite file used by the development server and seed script.
DEFAULT_DATABASE_URL = "sqlite:///./leaveflow.db"


@dataclass(frozen=True)
class Settings:
    database_url: str = DEFAULT_DATABASE_URL
    sql_busy_timeout_ms: int = 5000

    @classmethod
    def load(cls) -> "Settings":
        """Build settings from the environment, falling back to defaults."""
        return cls(
            database_url=os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL),
            sql_busy_timeout_ms=int(
                os.environ.get("SQL_BUSY_TIMEOUT_MS", "5000")
            ),
        )
