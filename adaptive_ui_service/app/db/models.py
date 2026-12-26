# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    REAL,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Version(Base):
    __tablename__ = "versions"

    version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, server_default=text("gen_random_uuid()")
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    user_id: Mapped[int] = mapped_column(BigInteger)
    project_id: Mapped[int] = mapped_column(BigInteger)
    is_active: Mapped[bool] = mapped_column(server_default=false())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        # Target of the composite parent FK below.
        UniqueConstraint(
            "version_id", "user_id", "project_id", name="uq_versions_scope"
        ),
        ForeignKeyConstraint(
            ["parent_id", "user_id", "project_id"],
            ["versions.version_id", "versions.user_id", "versions.project_id"],
            name="fk_versions_parent_same_scope",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "parent_id IS NULL OR parent_id <> version_id",
            name="ck_versions_not_own_parent",
        ),
        Index(
            "uq_versions_one_active_per_scope",
            "user_id",
            "project_id",
            unique=True,
            postgresql_where=text("is_active"),
        ),
        Index("ix_versions_scope_created_at", "user_id", "project_id", "created_at"),
    )


class Diff(Base):
    __tablename__ = "diffs"

    diff_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, server_default=text("gen_random_uuid()")
    )
    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("versions.version_id", ondelete="RESTRICT"), index=True
    )
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "jsonb_typeof(payload) = 'object'", name="ck_diffs_payload_is_object"
        ),
    )


class AuditLog(Base):
    __tablename__ = "audit_log"

    audit_id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(BigInteger)
    project_id: Mapped[int] = mapped_column(BigInteger)
    action: Mapped[str] = mapped_column(String(64))
    version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("versions.version_id", ondelete="RESTRICT")
    )
    timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("action <> ''", name="ck_audit_log_action_not_empty"),
        Index("ix_audit_log_scope_timestamp", "user_id", "project_id", "timestamp"),
    )


class SuggestionEventCount(Base):
    """How often suggestions from one signal type and capability met each
    outcome (T5.5). Only counts: no user, session, page or table contents."""

    __tablename__ = "suggestion_event_counts"

    # "" when the signal matched no manifest capability.
    capability_id: Mapped[str] = mapped_column(String(128))
    signal_type: Mapped[str] = mapped_column(String(32))
    outcome: Mapped[str] = mapped_column(String(16))
    count: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))

    __table_args__ = (
        PrimaryKeyConstraint(
            "capability_id",
            "signal_type",
            "outcome",
            name="suggestion_event_counts_pkey",
        ),
        CheckConstraint(
            "outcome IN ('shown', 'accepted', 'not_now', 'stopped')",
            name="ck_suggestion_event_counts_outcome",
        ),
        CheckConstraint("count >= 0", name="ck_suggestion_event_counts_count"),
    )


class LibraryComponent(Base):
    """A component the user accepted, with the request that made it (T6.3)."""

    __tablename__ = "library_components"

    component_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[int] = mapped_column(BigInteger)
    # A hash of the page and the request, which can be too long to index.
    request_key: Mapped[str] = mapped_column(String(64))
    request_text: Mapped[str] = mapped_column(Text)
    # Where the user was when they asked, not where the component goes.
    page: Mapped[str | None] = mapped_column(String(32))
    spec: Mapped[dict[str, Any]] = mapped_column(JSONB)
    embedding: Mapped[list[float] | None] = mapped_column(ARRAY(REAL))
    embedding_model: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "user_id", "request_key", name="uq_library_components_request"
        ),
        CheckConstraint(
            "jsonb_typeof(spec) = 'object'",
            name="ck_library_components_spec_is_object",
        ),
        CheckConstraint(
            "(embedding IS NULL) = (embedding_model IS NULL)",
            name="ck_library_components_embedding_has_model",
        ),
        Index("ix_library_components_user_updated_at", "user_id", "updated_at"),
    )


class ComponentEdit(Base):
    """One edit of project data made through a component, or its reversal (T7.4).

    The row is written before OpenProject is called, so ``pending`` means the
    service stopped before it learned the outcome.
    """

    __tablename__ = "component_edits"

    edit_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[int] = mapped_column(BigInteger)
    project_id: Mapped[int] = mapped_column(BigInteger)
    work_package_id: Mapped[int] = mapped_column(BigInteger)
    action: Mapped[str] = mapped_column(String(32))
    # Null for an edit that creates something: a time entry or a comment.
    field: Mapped[str | None] = mapped_column(String(64))
    old_value: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True))
    new_value: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True))
    # The stored change that added the component; its spec never changes.
    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(
            "versions.version_id",
            name="fk_component_edits_version",
            ondelete="RESTRICT",
        )
    )
    component_id: Mapped[str] = mapped_column(String(48))
    reverses_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "component_edits.edit_id",
            name="fk_component_edits_reverses",
            ondelete="RESTRICT",
        )
    )
    status: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'done', 'refused', 'conflict', 'unconfirmed')",
            name="ck_component_edits_status",
        ),
        Index("ix_component_edits_user_created_at", "user_id", "created_at"),
        Index(
            "uq_component_edits_one_reversal",
            "reverses_id",
            unique=True,
            postgresql_where=text("status IN ('pending', 'done')"),
        ),
    )


class Conversation(Base):
    """A chat with the assistant, kept so it can be found again from any tab,
    project or device (T7.11)."""

    __tablename__ = "conversations"

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[int] = mapped_column(BigInteger)
    # Null on pages outside a project, such as My page.
    project_id: Mapped[int | None] = mapped_column(BigInteger)
    # The URL path the conversation started on, for "Go to page".
    page_path: Mapped[str] = mapped_column(String(2048))
    # The first request, until the user renames it.
    title: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "page_path LIKE '/%'", name="ck_conversations_page_path_is_path"
        ),
        Index("ix_conversations_user_updated_at", "user_id", "updated_at"),
    )


class ConversationMessage(Base):
    __tablename__ = "conversation_messages"

    message_id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), primary_key=True
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(
            "conversations.conversation_id",
            name="fk_conversation_messages_conversation",
            ondelete="CASCADE",
        )
    )
    sender: Mapped[str] = mapped_column(String(16))
    text: Mapped[str] = mapped_column(Text)
    # The change the message reports as applied, shown as a card on the Assistant page.
    change: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "sender IN ('user', 'assistant')", name="ck_conversation_messages_sender"
        ),
        CheckConstraint(
            "change IS NULL OR jsonb_typeof(change) = 'object'",
            name="ck_conversation_messages_change_is_object",
        ),
        Index(
            "ix_conversation_messages_conversation",
            "conversation_id",
            "message_id",
        ),
    )
