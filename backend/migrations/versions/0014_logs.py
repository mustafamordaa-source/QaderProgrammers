"""Platform logs: `users.logs_access` (on for every existing row) lets a lead
switch one account's log reading off, and `log_queries` records every read.

Adds one column and one table. Way back: restore the pre-deploy backup.

Revision ID: 0014
Revises: 0013
"""

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE users ADD COLUMN logs_access BOOLEAN NOT NULL DEFAULT 1")
    op.execute(
        """CREATE TABLE log_queries (
        id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        actor_kind VARCHAR(6) NOT NULL,
        agent_name VARCHAR(80),
        token_id INTEGER,
        env VARCHAR(10) NOT NULL,
        params JSON NOT NULL,
        line_count INTEGER NOT NULL,
        outcome VARCHAR(8) NOT NULL,
        duration_ms INTEGER NOT NULL,
        created_at DATETIME NOT NULL,
        PRIMARY KEY (id),
        FOREIGN KEY(user_id) REFERENCES users (id),
        FOREIGN KEY(token_id) REFERENCES api_tokens (id)
    )"""
    )
    op.execute("CREATE INDEX ix_log_queries_user_id ON log_queries (user_id)")
    op.execute("CREATE INDEX ix_log_queries_created_at ON log_queries (created_at)")


def downgrade() -> None:
    raise RuntimeError("Restore the pre-deploy backup to go back before 0014.")
