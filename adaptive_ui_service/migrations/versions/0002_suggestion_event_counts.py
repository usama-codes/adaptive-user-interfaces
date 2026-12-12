# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Create suggestion_event_counts.

Revision ID: 0002_suggestion_event_counts
Revises: 0001_diff_store_schema
Create Date: 2026-12-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_suggestion_event_counts"
down_revision: str | None = "0001_diff_store_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "suggestion_event_counts",
        sa.Column("capability_id", sa.String(length=128), nullable=False),
        sa.Column("signal_type", sa.String(length=32), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column(
            "count", sa.BigInteger(), server_default=sa.text("0"), nullable=False
        ),
        sa.PrimaryKeyConstraint(
            "capability_id",
            "signal_type",
            "outcome",
            name="suggestion_event_counts_pkey",
        ),
        sa.CheckConstraint(
            "outcome IN ('shown', 'accepted', 'not_now', 'stopped')",
            name="ck_suggestion_event_counts_outcome",
        ),
        sa.CheckConstraint("count >= 0", name="ck_suggestion_event_counts_count"),
    )


def downgrade() -> None:
    op.drop_table("suggestion_event_counts")
