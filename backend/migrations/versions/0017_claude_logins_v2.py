"""Claude logins v2: the account's sign-in email and the Fable weekly limit.

Adds three nullable columns to `claude_accounts`; existing rows keep NULL (no
email, Fable usage unknown). No data is dropped. Way back: restore the
pre-deploy backup.

Revision ID: 0017
Revises: 0016
"""

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE claude_accounts ADD COLUMN email VARCHAR(255)")
    op.execute("ALTER TABLE claude_accounts ADD COLUMN fable_pct INTEGER")
    op.execute("ALTER TABLE claude_accounts ADD COLUMN fable_resets_at DATETIME")


def downgrade() -> None:
    raise RuntimeError("Restore the pre-deploy backup to go back before 0017.")
