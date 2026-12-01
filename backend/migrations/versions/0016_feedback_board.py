"""Feedback board: posts, votes, comments, the hidden-from-the-team switch,
and notifications about a post.

Four new tables and `tasks.from_feedback_id`. A notification could only be
about a task; it can now be about a feedback post instead, so
`notifications.task_id` becomes nullable and `notifications.feedback_id` is
added. SQLite cannot change a column to nullable in place: the table is built
again under a new name, every row is copied with its id, the old table is
dropped and the new one takes its name. All four indexes are made again. The
table has no triggers and no other table points at it.

The board starts hidden (`feedback_settings.team_visible` = 0).

No data is dropped. Way back: restore the pre-deploy backup.

Revision ID: 0016
Revises: 0015
"""

from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

NOTIFICATION_COLUMNS = (
    "id, user_id, task_id, comment_id, kind, actor_id, actor_kind, agent_name, for_agent, text, "
    "created_at, read_at, email_state, email_attempts, emailed_at, email_error"
)

STATEMENTS = (
    """CREATE TABLE feedback (
        id INTEGER NOT NULL,
        title VARCHAR(200) NOT NULL,
        body TEXT,
        type VARCHAR(10) NOT NULL,
        status VARCHAR(9) NOT NULL,
        status_reason TEXT,
        area_id INTEGER,
        for_user_id INTEGER,
        author_id INTEGER NOT NULL,
        actor_kind VARCHAR(6) NOT NULL,
        agent_name VARCHAR(80),
        duplicate_of_id INTEGER,
        task_id INTEGER,
        votes_count INTEGER NOT NULL,
        comments_count INTEGER NOT NULL,
        last_reply_at DATETIME,
        created_at DATETIME NOT NULL,
        updated_at DATETIME NOT NULL,
        PRIMARY KEY (id),
        FOREIGN KEY(area_id) REFERENCES areas_list (id),
        FOREIGN KEY(for_user_id) REFERENCES users (id),
        FOREIGN KEY(author_id) REFERENCES users (id),
        FOREIGN KEY(duplicate_of_id) REFERENCES feedback (id),
        FOREIGN KEY(task_id) REFERENCES tasks (id)
    )""",
    "CREATE INDEX ix_feedback_status ON feedback (status)",
    "CREATE INDEX ix_feedback_author_id ON feedback (author_id)",
    """CREATE TABLE feedback_votes (
        feedback_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        created_at DATETIME NOT NULL,
        PRIMARY KEY (feedback_id, user_id),
        FOREIGN KEY(feedback_id) REFERENCES feedback (id),
        FOREIGN KEY(user_id) REFERENCES users (id)
    )""",
    """CREATE TABLE feedback_comments (
        id INTEGER NOT NULL,
        feedback_id INTEGER NOT NULL,
        author_id INTEGER NOT NULL,
        actor_kind VARCHAR(6) NOT NULL,
        agent_name VARCHAR(80),
        body TEXT NOT NULL,
        created_at DATETIME NOT NULL,
        PRIMARY KEY (id),
        FOREIGN KEY(feedback_id) REFERENCES feedback (id),
        FOREIGN KEY(author_id) REFERENCES users (id)
    )""",
    "CREATE INDEX ix_feedback_comments_feedback_id ON feedback_comments (feedback_id)",
    """CREATE TABLE feedback_settings (
        id INTEGER NOT NULL,
        team_visible BOOLEAN DEFAULT 0 NOT NULL,
        PRIMARY KEY (id)
    )""",
    "INSERT INTO feedback_settings (id, team_visible) VALUES (1, 0)",
    "ALTER TABLE tasks ADD COLUMN from_feedback_id INTEGER",
    # notifications: task_id nullable, feedback_id added (see the note above).
    """CREATE TABLE notifications_new (
        id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        task_id INTEGER,
        feedback_id INTEGER,
        comment_id INTEGER,
        kind VARCHAR(20) NOT NULL,
        actor_id INTEGER,
        actor_kind VARCHAR(6) NOT NULL,
        agent_name VARCHAR(80),
        for_agent VARCHAR(80),
        text TEXT,
        created_at DATETIME NOT NULL,
        read_at DATETIME,
        email_state VARCHAR(8) NOT NULL,
        email_attempts INTEGER NOT NULL,
        emailed_at DATETIME,
        email_error VARCHAR(300),
        PRIMARY KEY (id),
        FOREIGN KEY(user_id) REFERENCES users (id),
        FOREIGN KEY(task_id) REFERENCES tasks (id),
        FOREIGN KEY(feedback_id) REFERENCES feedback (id),
        FOREIGN KEY(comment_id) REFERENCES comments (id),
        FOREIGN KEY(actor_id) REFERENCES users (id)
    )""",
    f"INSERT INTO notifications_new ({NOTIFICATION_COLUMNS}) SELECT {NOTIFICATION_COLUMNS} FROM notifications",
)

AFTER_COPY = (
    "DROP TABLE notifications",
    "ALTER TABLE notifications_new RENAME TO notifications",
    "CREATE INDEX ix_notifications_user_id ON notifications (user_id)",
    "CREATE INDEX ix_notifications_created_at ON notifications (created_at)",
    "CREATE INDEX ix_notifications_email_state ON notifications (email_state)",
    "CREATE INDEX ix_notifications_user_for_agent ON notifications (user_id, for_agent)",
    "CREATE INDEX ix_notifications_feedback_id ON notifications (feedback_id)",
)


def upgrade() -> None:
    bind = op.get_bind()
    # Check first, before anything changes: the rebuild copies the columns it
    # knows. A column or trigger this file does not know about would be lost.
    have = {row[1] for row in bind.exec_driver_sql("PRAGMA table_info(notifications)")}
    want = {c.strip() for c in NOTIFICATION_COLUMNS.split(",")}
    if have != want:
        raise RuntimeError(f"notifications has unexpected columns: {sorted(have ^ want)}")
    triggers = bind.exec_driver_sql(
        "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'notifications'"
    ).all()
    if triggers:
        raise RuntimeError(f"notifications has triggers this migration would drop: {triggers}")
    for sql in STATEMENTS:
        op.execute(sql)
    # Never drop the old table unless every row reached the new one.
    old = bind.exec_driver_sql("SELECT COUNT(*), COALESCE(MAX(id), 0) FROM notifications").one()
    new = bind.exec_driver_sql("SELECT COUNT(*), COALESCE(MAX(id), 0) FROM notifications_new").one()
    if tuple(old) != tuple(new):
        raise RuntimeError(f"notifications copy does not match: old {tuple(old)}, new {tuple(new)}")
    for sql in AFTER_COPY:
        op.execute(sql)


def downgrade() -> None:
    raise RuntimeError("Restore the pre-deploy backup to go back before 0016.")
