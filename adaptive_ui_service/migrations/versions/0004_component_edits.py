# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Create component_edits.

Revision ID: 0004_component_edits
Revises: 0003_library_components
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_component_edits"
down_revision: str | None = "0003_library_components"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "component_edits",
        sa.Column(
            "edit_id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("work_package_id", sa.BigInteger(), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("field", sa.String(length=64), nullable=True),
        sa.Column("old_value", postgresql.JSONB(), nullable=True),
        sa.Column("new_value", postgresql.JSONB(), nullable=True),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("component_id", sa.String(length=48), nullable=False),
        sa.Column("reverses_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("edit_id", name="component_edits_pkey"),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["versions.version_id"],
            name="fk_component_edits_version",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reverses_id"],
            ["component_edits.edit_id"],
            name="fk_component_edits_reverses",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'done', 'refused', 'conflict', 'unconfirmed')",
            name="ck_component_edits_status",
        ),
    )
    op.create_index(
        "ix_component_edits_user_created_at",
        "component_edits",
        ["user_id", "created_at"],
    )
    op.create_index(
        "uq_component_edits_one_reversal",
        "component_edits",
        ["reverses_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('pending', 'done')"),
    )


def downgrade() -> None:
    op.drop_table("component_edits")
