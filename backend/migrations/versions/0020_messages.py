"""Messages: a note from one person to others that does not hang on a task.

Three new tables (threads, their texts, the people in each thread), two
nullable columns on `notifications` so a row can be about a message, and one
flag on `users`. Additions only: no table is rebuilt and no row is changed.

`users.message_email_chosen` is 0 until a person saves their email kinds on a
form that offers the message kinds. Until then the message kinds count as on,
also for somebody who saved a shorter list before messages existed.

SQLite keeps each step at once, so a break in the middle leaves the steps done
so far. Every step checks first, and the next start finishes the rest.

Way back: the pre-deploy backup together with the code before 0020 (README,
"Going back"). The old code does not start on a database at 0020.

Revision ID: 0020
Revises: 0019
"""

from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None

STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS message_threads (
        id INTEGER NOT NULL,
        subject VARCHAR(200) NOT NULL,
        subject_hidden BOOLEAN DEFAULT 0 NOT NULL,
        needs_answer BOOLEAN DEFAULT 0 NOT NULL,
        to_all BOOLEAN DEFAULT 0 NOT NULL,
        author_id INTEGER NOT NULL,
        actor_kind VARCHAR(6) NOT NULL,
        agent_name VARCHAR(80),
        task_id INTEGER,
        replies_count INTEGER NOT NULL,
        last_at DATETIME NOT NULL,
        created_at DATETIME NOT NULL,
        closed_at DATETIME,
        PRIMARY KEY (id),
        FOREIGN KEY(author_id) REFERENCES users (id),
        FOREIGN KEY(task_id) REFERENCES tasks (id)
    )""",
    "CREATE INDEX IF NOT EXISTS ix_message_threads_author_id ON message_threads (author_id)",
    "CREATE INDEX IF NOT EXISTS ix_message_threads_last_at ON message_threads (last_at)",
    """CREATE TABLE IF NOT EXISTS message_texts (
        id INTEGER NOT NULL,
        thread_id INTEGER NOT NULL,
        author_id INTEGER NOT NULL,
        actor_kind VARCHAR(6) NOT NULL,
        agent_name VARCHAR(80),
        body TEXT NOT NULL,
        created_at DATETIME NOT NULL,
        edited_at DATETIME,
        hidden_at DATETIME,
        hidden_by_id INTEGER,
        PRIMARY KEY (id),
        FOREIGN KEY(thread_id) REFERENCES message_threads (id),
        FOREIGN KEY(author_id) REFERENCES users (id),
        FOREIGN KEY(hidden_by_id) REFERENCES users (id)
    )""",
    "CREATE INDEX IF NOT EXISTS ix_message_texts_thread_id ON message_texts (thread_id)",
    "CREATE INDEX IF NOT EXISTS ix_message_texts_author_id ON message_texts (author_id)",
    """CREATE TABLE IF NOT EXISTS message_people (
        thread_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        is_sender BOOLEAN DEFAULT 0 NOT NULL,
        read_at DATETIME,
        last_read_text_id INTEGER DEFAULT 0 NOT NULL,
        answered_at DATETIME,
        answered_agent VARCHAR(80),
        PRIMARY KEY (thread_id, user_id),
        FOREIGN KEY(thread_id) REFERENCES message_threads (id),
        FOREIGN KEY(user_id) REFERENCES users (id)
    )""",
    "CREATE INDEX IF NOT EXISTS ix_message_people_user_id ON message_people (user_id)",
)

COLUMNS = (
    ("notifications", "message_thread_id", "INTEGER REFERENCES message_threads (id)"),
    ("notifications", "message_text_id", "INTEGER REFERENCES message_texts (id)"),
    ("users", "message_email_chosen", "BOOLEAN DEFAULT 0 NOT NULL"),
)


def upgrade() -> None:
    for sql in STATEMENTS:
        op.execute(sql)
    bind = op.get_bind()
    for table, column, kind in COLUMNS:
        if column not in {row[1] for row in bind.exec_driver_sql(f"PRAGMA table_info({table})")}:
            op.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
    op.execute("CREATE INDEX IF NOT EXISTS ix_notifications_message_thread_id ON notifications (message_thread_id)")


def downgrade() -> None:
    raise RuntimeError("Restore the pre-deploy backup to go back before 0020.")
