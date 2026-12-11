"""Agent fleet view: one row per push of the run mode and the registered seats
(POST /claude/fleet), kept for a day.

One new table; nothing existing changes. Way back: restore the pre-deploy
backup, or drop the table (nothing references it).

Revision ID: 0019
Revises: 0018
"""

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

STATEMENTS = (
    """CREATE TABLE claude_fleet_snapshots (
        id INTEGER NOT NULL,
        received_at DATETIME NOT NULL,
        sent_at DATETIME,
        mode JSON NOT NULL,
        seats JSON NOT NULL,
        unregistered INTEGER NOT NULL,
        PRIMARY KEY (id)
    )""",
    "CREATE INDEX ix_claude_fleet_snapshots_received_at ON claude_fleet_snapshots (received_at)",
)


def upgrade() -> None:
    for sql in STATEMENTS:
        op.execute(sql)


def downgrade() -> None:
    raise RuntimeError("Restore the pre-deploy backup to go back before 0019.")
