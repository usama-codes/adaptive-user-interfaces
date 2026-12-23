# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Create library_components.

Revision ID: 0003_library_components
Revises: 0002_suggestion_event_counts
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_library_components"
down_revision: str | None = "0002_suggestion_event_counts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "library_components",
        sa.Column(
            "component_id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("request_key", sa.String(length=64), nullable=False),
        sa.Column("request_text", sa.Text(), nullable=False),
        sa.Column("page", sa.String(length=32), nullable=True),
        sa.Column("spec", postgresql.JSONB(), nullable=False),
        sa.Column("embedding", postgresql.ARRAY(sa.REAL()), nullable=True),
        sa.Column("embedding_model", sa.String(length=128), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("component_id", name="library_components_pkey"),
        sa.UniqueConstraint(
            "user_id", "request_key", name="uq_library_components_request"
        ),
        sa.CheckConstraint(
            "jsonb_typeof(spec) = 'object'",
            name="ck_library_components_spec_is_object",
        ),
        sa.CheckConstraint(
            "(embedding IS NULL) = (embedding_model IS NULL)",
            name="ck_library_components_embedding_has_model",
        ),
    )
    op.create_index(
        "ix_library_components_user_updated_at",
        "library_components",
        ["user_id", "updated_at"],
    )


def downgrade() -> None:
    op.drop_table("library_components")
