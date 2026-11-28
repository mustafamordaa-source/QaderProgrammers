"""Claude login sharing: accounts, holds, relayed login emails, audit.

Five new tables; nothing existing changes. Way back: restore the pre-deploy
backup (or drop the five tables; nothing else references them).

Revision ID: 0014
Revises: 0013
"""

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

STATEMENTS = (
    """CREATE TABLE claude_accounts (
        id INTEGER NOT NULL,
        name VARCHAR(20) NOT NULL,
        label VARCHAR(120),
        visibility VARCHAR(10) NOT NULL,
        sort INTEGER NOT NULL,
        is_active BOOLEAN NOT NULL,
        session_pct INTEGER,
        session_resets_at DATETIME,
        weekly_pct INTEGER,
        weekly_resets_at DATETIME,
        logins JSON NOT NULL,
        status_at DATETIME,
        last_relayed_at DATETIME,
        created_at DATETIME NOT NULL,
        PRIMARY KEY (id),
        UNIQUE (name)
    )""",
    """CREATE TABLE claude_relay_state (
        id INTEGER NOT NULL,
        heartbeat_at DATETIME,
        silent_alerted_at DATETIME,
        alerts JSON NOT NULL,
        team_visible BOOLEAN DEFAULT 0 NOT NULL,
        PRIMARY KEY (id)
    )""",
    """CREATE TABLE claude_holds (
        id INTEGER NOT NULL,
        account_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        started_at DATETIME NOT NULL,
        ends_at DATETIME NOT NULL,
        released_at DATETIME,
        hidden BOOLEAN NOT NULL,
        signed_in_at DATETIME,
        code_at DATETIME,
        revealed_at DATETIME,
        PRIMARY KEY (id),
        FOREIGN KEY(account_id) REFERENCES claude_accounts (id),
        FOREIGN KEY(user_id) REFERENCES users (id)
    )""",
    "CREATE INDEX ix_claude_holds_account_id ON claude_holds (account_id)",
    """CREATE TABLE claude_login_items (
        id INTEGER NOT NULL,
        message_id VARCHAR(255) NOT NULL,
        account_id INTEGER,
        kind VARCHAR(20) NOT NULL,
        code VARCHAR(20),
        link TEXT,
        subject VARCHAR(255),
        requester VARCHAR(255),
        received_at DATETIME NOT NULL,
        created_at DATETIME NOT NULL,
        hold_id INTEGER,
        PRIMARY KEY (id),
        UNIQUE (message_id),
        FOREIGN KEY(account_id) REFERENCES claude_accounts (id),
        FOREIGN KEY(hold_id) REFERENCES claude_holds (id)
    )""",
    "CREATE INDEX ix_claude_login_items_account_id ON claude_login_items (account_id)",
    """CREATE TABLE claude_audit (
        id INTEGER NOT NULL,
        account_id INTEGER,
        user_id INTEGER NOT NULL,
        action VARCHAR(20) NOT NULL,
        item_id INTEGER,
        at DATETIME NOT NULL,
        PRIMARY KEY (id),
        FOREIGN KEY(account_id) REFERENCES claude_accounts (id),
        FOREIGN KEY(user_id) REFERENCES users (id)
    )""",
)


def upgrade() -> None:
    for sql in STATEMENTS:
        op.execute(sql)


def downgrade() -> None:
    raise RuntimeError("Restore the pre-deploy backup to go back before 0014.")
