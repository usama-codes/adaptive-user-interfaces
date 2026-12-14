# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Create versions, diffs and audit_log tables.

Revision ID: 0001_diff_store_schema
Revises:
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_diff_store_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "versions",
        sa.Column(
            "version_id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("version_id", name="versions_pkey"),
        sa.UniqueConstraint(
            "version_id", "user_id", "project_id", name="uq_versions_scope"
        ),
        sa.ForeignKeyConstraint(
            ["parent_id", "user_id", "project_id"],
            ["versions.version_id", "versions.user_id", "versions.project_id"],
            name="fk_versions_parent_same_scope",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "parent_id IS NULL OR parent_id <> version_id",
            name="ck_versions_not_own_parent",
        ),
    )
    op.create_index(
        "uq_versions_one_active_per_scope",
        "versions",
        ["user_id", "project_id"],
        unique=True,
        postgresql_where=sa.text("is_active"),
    )
    op.create_index(
        "ix_versions_scope_created_at",
        "versions",
        ["user_id", "project_id", "created_at"],
    )

    op.create_table(
        "diffs",
        sa.Column(
            "diff_id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("diff_id", name="diffs_pkey"),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["versions.version_id"],
            name="diffs_version_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(payload) = 'object'", name="ck_diffs_payload_is_object"
        ),
    )
    op.create_index("ix_diffs_version_id", "diffs", ["version_id"])

    op.create_table(
        "audit_log",
        sa.Column(
            "audit_id", sa.BigInteger(), sa.Identity(always=True), nullable=False
        ),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=True),
        sa.Column(
            "timestamp",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("audit_id", name="audit_log_pkey"),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["versions.version_id"],
            name="audit_log_version_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("action <> ''", name="ck_audit_log_action_not_empty"),
    )
    op.create_index(
        "ix_audit_log_scope_timestamp",
        "audit_log",
        ["user_id", "project_id", "timestamp"],
    )


def downgrade() -> None:
    op.drop_table("audit_log")
    op.drop_table("diffs")
    op.drop_table("versions")
