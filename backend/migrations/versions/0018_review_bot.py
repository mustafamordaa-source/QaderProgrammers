"""Review bot: `users.can_review` lets an admin turn a bot account into a
reviewer that approves or sends back agent work in review and sets queue tags,
and `api_tokens.review_sides` limits each of its tokens to some task sides.

Adds two columns; existing rows keep false and NULL, which means no review
rights. No data is dropped. Way back: restore the pre-deploy backup.

Revision ID: 0018
Revises: 0017
"""

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE users ADD COLUMN can_review BOOLEAN NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE api_tokens ADD COLUMN review_sides JSON")


def downgrade() -> None:
    raise RuntimeError("Restore the pre-deploy backup to go back before 0018.")
