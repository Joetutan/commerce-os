"""add checkout_url and expires_at fields to payments

Revision ID: 239d52a7c059
Revises: 1d7df775cfc4
Create Date: 2026-12-04 09:25:25.066090

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "239d52a7c059"
down_revision: str | Sequence[str] | None = "1d7df775cfc4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # Nullable so existing payment rows remain valid. `checkout_url` is the
    # hosted page returned on reuse; `expires_at` is the provider's expiry.
    op.add_column("payments", sa.Column("checkout_url", sa.Text(), nullable=True))
    op.add_column(
        "payments", sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    """Downgrade schema."""
    # Drop the session-reuse fields added above.
    op.drop_column("payments", "expires_at")
    op.drop_column("payments", "checkout_url")
