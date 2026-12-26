# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Conversations with the assistant, per user (T7.11).

Every query is scoped to the user, so another user's conversation reads as missing.
"""

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from adaptive_ui_service.app.core import exceptions
from adaptive_ui_service.app.db.models import Conversation, ConversationMessage

RETENTION = timedelta(days=90)
MAX_CONVERSATIONS_LISTED = 200
MAX_MESSAGES = 500
TITLE_LENGTH = 120


def title_from(text: str) -> str:
    line = " ".join(text.split())
    if len(line) <= TITLE_LENGTH:
        return line
    return line[: TITLE_LENGTH - 1].rstrip() + "…"


async def purge_expired(db: AsyncSession, *, now: datetime | None = None) -> int:
    """Deletes every user's conversations that were not used for RETENTION."""
    cutoff = (now or datetime.now().astimezone()) - RETENTION
    result = await db.execute(
        delete(Conversation).where(Conversation.updated_at < cutoff)
    )
    await db.commit()
    return result.rowcount or 0


async def list_conversations(db: AsyncSession, *, user_id: int) -> list[Conversation]:
    await purge_expired(db)
    result = await db.scalars(
        select(Conversation)
        .where(Conversation.user_id == user_id)
        .order_by(Conversation.updated_at.desc(), Conversation.created_at.desc())
        .limit(MAX_CONVERSATIONS_LISTED)
    )
    return list(result)


async def create_conversation(
    db: AsyncSession, *, user_id: int, project_id: int | None, page_path: str
) -> Conversation:
    conversation = Conversation(
        user_id=user_id, project_id=project_id, page_path=page_path
    )
    db.add(conversation)
    await db.commit()
    await db.refresh(conversation)
    return conversation


async def get_conversation(
    db: AsyncSession, *, user_id: int, conversation_id: uuid.UUID
) -> Conversation:
    conversation = await db.scalar(
        select(Conversation).where(
            Conversation.conversation_id == conversation_id,
            Conversation.user_id == user_id,
        )
    )
    if conversation is None:
        raise exceptions.ConversationNotFoundError()
    return conversation


async def list_messages(
    db: AsyncSession, conversation: Conversation
) -> list[ConversationMessage]:
    result = await db.scalars(
        select(ConversationMessage)
        .where(ConversationMessage.conversation_id == conversation.conversation_id)
        .order_by(ConversationMessage.message_id)
    )
    return list(result)


async def add_message(
    db: AsyncSession,
    *,
    user_id: int,
    conversation_id: uuid.UUID,
    sender: str,
    text: str,
    change: dict[str, Any] | None = None,
) -> ConversationMessage:
    conversation = await get_conversation(
        db, user_id=user_id, conversation_id=conversation_id
    )
    count = await db.scalar(
        select(func.count())
        .select_from(ConversationMessage)
        .where(ConversationMessage.conversation_id == conversation_id)
    )
    if (count or 0) >= MAX_MESSAGES:
        raise exceptions.ConversationFullError()

    message = ConversationMessage(
        conversation_id=conversation_id, sender=sender, text=text, change=change
    )
    db.add(message)
    if conversation.title is None and sender == "user":
        conversation.title = title_from(text)
    conversation.updated_at = func.now()
    await db.commit()
    await db.refresh(message)
    return message


async def rename_conversation(
    db: AsyncSession, *, user_id: int, conversation_id: uuid.UUID, title: str
) -> Conversation:
    conversation = await get_conversation(
        db, user_id=user_id, conversation_id=conversation_id
    )
    conversation.title = title_from(title)
    await db.commit()
    await db.refresh(conversation)
    return conversation


async def delete_conversation(
    db: AsyncSession, *, user_id: int, conversation_id: uuid.UUID
) -> None:
    result = await db.execute(
        delete(Conversation).where(
            Conversation.conversation_id == conversation_id,
            Conversation.user_id == user_id,
        )
    )
    await db.commit()
    if not result.rowcount:
        raise exceptions.ConversationNotFoundError()


async def delete_all_conversations(db: AsyncSession, *, user_id: int) -> int:
    result = await db.execute(
        delete(Conversation).where(Conversation.user_id == user_id)
    )
    await db.commit()
    return result.rowcount or 0
