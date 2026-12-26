# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from adaptive_ui_service.app.core.dependencies import get_db_session
from adaptive_ui_service.app.core.session import (
    SessionStore,
    get_session_store,
    require_session,
)
from adaptive_ui_service.app.services import conversation_service

router = APIRouter(prefix="/conversations", tags=["conversations"])

PAGE_PATH = r"^/[^\s]{0,2047}$"


class ConversationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1)
    project_id: int | None = Field(default=None, ge=1)
    page_path: str = Field(pattern=PAGE_PATH)


class ChangeCard(BaseModel):
    """What a message reports as applied; only names and ids, never page data."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    version_id: uuid.UUID | None = None


class MessageCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1)
    sender: Literal["user", "assistant"]
    text: str = Field(min_length=1, max_length=4000)
    change: ChangeCard | None = None


class RenameRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1)
    title: str = Field(min_length=1, max_length=conversation_service.TITLE_LENGTH)


class ConversationSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    conversation_id: uuid.UUID
    title: str | None
    project_id: int | None
    page_path: str
    created_at: datetime
    updated_at: datetime


class MessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    message_id: int
    sender: Literal["user", "assistant"]
    text: str
    change: ChangeCard | None
    created_at: datetime


class ConversationListResponse(BaseModel):
    conversations: list[ConversationSummary]


class ConversationResponse(ConversationSummary):
    messages: list[MessageResponse]


@router.get("", response_model=ConversationListResponse)
async def list_conversations(
    request: Request,
    session_id: str = Query(min_length=1),
    session_store: SessionStore = Depends(get_session_store),
    db: AsyncSession = Depends(get_db_session),
) -> ConversationListResponse:
    session = require_session(session_store, session_id)
    request.state.session_id = session_id
    conversations = await conversation_service.list_conversations(
        db, user_id=session.user_id
    )
    return ConversationListResponse(
        conversations=[
            ConversationSummary.model_validate(item) for item in conversations
        ]
    )


@router.post(
    "", status_code=status.HTTP_201_CREATED, response_model=ConversationSummary
)
async def create_conversation(
    body: ConversationCreateRequest,
    request: Request,
    session_store: SessionStore = Depends(get_session_store),
    db: AsyncSession = Depends(get_db_session),
) -> ConversationSummary:
    session = require_session(session_store, body.session_id)
    request.state.session_id = body.session_id
    conversation = await conversation_service.create_conversation(
        db,
        user_id=session.user_id,
        project_id=body.project_id,
        page_path=body.page_path,
    )
    logger.bind(
        session_id=body.session_id,
        user_id=session.user_id,
        project_id=body.project_id,
        conversation_id=str(conversation.conversation_id),
    ).info("conversation_created")
    return ConversationSummary.model_validate(conversation)


@router.get("/{conversation_id}", response_model=ConversationResponse)
async def read_conversation(
    conversation_id: uuid.UUID,
    request: Request,
    session_id: str = Query(min_length=1),
    session_store: SessionStore = Depends(get_session_store),
    db: AsyncSession = Depends(get_db_session),
) -> ConversationResponse:
    session = require_session(session_store, session_id)
    request.state.session_id = session_id
    conversation = await conversation_service.get_conversation(
        db, user_id=session.user_id, conversation_id=conversation_id
    )
    messages = await conversation_service.list_messages(db, conversation)
    return ConversationResponse(
        **ConversationSummary.model_validate(conversation).model_dump(),
        messages=[MessageResponse.model_validate(message) for message in messages],
    )


@router.post(
    "/{conversation_id}/messages",
    status_code=status.HTTP_201_CREATED,
    response_model=MessageResponse,
)
async def add_message(
    conversation_id: uuid.UUID,
    body: MessageCreateRequest,
    request: Request,
    session_store: SessionStore = Depends(get_session_store),
    db: AsyncSession = Depends(get_db_session),
) -> MessageResponse:
    session = require_session(session_store, body.session_id)
    request.state.session_id = body.session_id
    message = await conversation_service.add_message(
        db,
        user_id=session.user_id,
        conversation_id=conversation_id,
        sender=body.sender,
        text=body.text,
        change=body.change.model_dump(mode="json") if body.change else None,
    )
    return MessageResponse.model_validate(message)


@router.patch("/{conversation_id}", response_model=ConversationSummary)
async def rename_conversation(
    conversation_id: uuid.UUID,
    body: RenameRequest,
    request: Request,
    session_store: SessionStore = Depends(get_session_store),
    db: AsyncSession = Depends(get_db_session),
) -> ConversationSummary:
    session = require_session(session_store, body.session_id)
    request.state.session_id = body.session_id
    conversation = await conversation_service.rename_conversation(
        db,
        user_id=session.user_id,
        conversation_id=conversation_id,
        title=body.title,
    )
    return ConversationSummary.model_validate(conversation)


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(
    conversation_id: uuid.UUID,
    request: Request,
    session_id: str = Query(min_length=1),
    session_store: SessionStore = Depends(get_session_store),
    db: AsyncSession = Depends(get_db_session),
) -> Response:
    session = require_session(session_store, session_id)
    request.state.session_id = session_id
    await conversation_service.delete_conversation(
        db, user_id=session.user_id, conversation_id=conversation_id
    )
    logger.bind(
        session_id=session_id,
        user_id=session.user_id,
        conversation_id=str(conversation_id),
    ).info("conversation_deleted")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def delete_all_conversations(
    request: Request,
    session_id: str = Query(min_length=1),
    session_store: SessionStore = Depends(get_session_store),
    db: AsyncSession = Depends(get_db_session),
) -> Response:
    session = require_session(session_store, session_id)
    request.state.session_id = session_id
    deleted = await conversation_service.delete_all_conversations(
        db, user_id=session.user_id
    )
    logger.bind(session_id=session_id, user_id=session.user_id, deleted=deleted).info(
        "conversations_deleted"
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
