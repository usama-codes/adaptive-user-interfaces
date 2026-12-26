# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

from collections.abc import AsyncIterator
from datetime import timedelta

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from adaptive_ui_service.app.core.database import create_sessionmaker
from adaptive_ui_service.app.core.dependencies import get_db_session
from adaptive_ui_service.app.core.session import SessionStore, get_session_store
from adaptive_ui_service.app.db.models import Conversation, ConversationMessage
from adaptive_ui_service.app.main import app
from adaptive_ui_service.app.services import conversation_service
from adaptive_ui_service.tests.postgres import requires_postgres

pytestmark = [requires_postgres, pytest.mark.asyncio]

USER_A = 31
USER_B = 32
PROJECT_ID = 7
PAGE = "/projects/demo/work_packages"


@pytest.fixture
def session_store() -> SessionStore:
    return SessionStore()


@pytest_asyncio.fixture
async def client(
    db_engine: AsyncEngine, session_store: SessionStore
) -> AsyncIterator[httpx.AsyncClient]:
    sessionmaker = create_sessionmaker(db_engine)

    async def test_db_session():
        async with sessionmaker() as db_session:
            yield db_session

    app.dependency_overrides[get_db_session] = test_db_session
    app.dependency_overrides[get_session_store] = lambda: session_store
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def alice(session_store: SessionStore) -> str:
    return session_store.create_session(
        user_id=USER_A, project_id=PROJECT_ID
    ).session_id


@pytest.fixture
def bob(session_store: SessionStore) -> str:
    return session_store.create_session(user_id=USER_B, project_id=None).session_id


async def start(
    client: httpx.AsyncClient, session_id: str, *messages: tuple[str, str]
) -> str:
    response = await client.post(
        "/conversations",
        json={"session_id": session_id, "project_id": PROJECT_ID, "page_path": PAGE},
    )
    assert response.status_code == 201
    conversation_id = response.json()["conversation_id"]
    for sender, text in messages:
        added = await client.post(
            f"/conversations/{conversation_id}/messages",
            json={"session_id": session_id, "sender": sender, "text": text},
        )
        assert added.status_code == 201
    return conversation_id


async def count_messages(engine: AsyncEngine) -> int:
    async with create_sessionmaker(engine)() as db:
        return await db.scalar(select(func.count()).select_from(ConversationMessage))


async def test_a_conversation_keeps_its_project_page_title_and_messages(
    client: httpx.AsyncClient, alice: str
) -> None:
    conversation_id = await start(
        client,
        alice,
        ("assistant", "Hello! I'm your OpenProject assistant."),
        ("user", "Hide   the author\ncolumn"),
        ("assistant", "Done: Hide the Author column."),
        ("user", "Sort by due date"),
    )
    card = await client.post(
        f"/conversations/{conversation_id}/messages",
        json={
            "session_id": alice,
            "sender": "assistant",
            "text": "Done: Sort by due date (version 0d3c7a2e).",
            "change": {
                "name": "Sort by due date",
                "version_id": "0d3c7a2e-0000-4000-8000-000000000000",
            },
        },
    )
    assert card.status_code == 201

    response = await client.get(
        f"/conversations/{conversation_id}", params={"session_id": alice}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["title"] == "Hide the author column"
    assert body["project_id"] == PROJECT_ID
    assert body["page_path"] == PAGE
    assert [m["sender"] for m in body["messages"]] == [
        "assistant",
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    assert body["messages"][-1]["change"] == {
        "name": "Sort by due date",
        "version_id": "0d3c7a2e-0000-4000-8000-000000000000",
    }


async def test_the_list_holds_only_the_users_own_newest_first(
    client: httpx.AsyncClient, alice: str, bob: str
) -> None:
    first = await start(client, alice, ("user", "Hide the author column"))
    second = await start(client, alice, ("user", "Show the overdue items"))
    await start(client, bob, ("user", "Bob's request"))
    await client.post(
        f"/conversations/{first}/messages",
        json={"session_id": alice, "sender": "user", "text": "And sort it"},
    )

    response = await client.get("/conversations", params={"session_id": alice})

    assert response.status_code == 200
    listed = response.json()["conversations"]
    assert [item["conversation_id"] for item in listed] == [first, second]
    assert all(item["page_path"] == PAGE for item in listed)


@pytest.mark.parametrize(
    "request_as_bob",
    [
        lambda c, cid, bob: c.get(f"/conversations/{cid}", params={"session_id": bob}),
        lambda c, cid, bob: c.post(
            f"/conversations/{cid}/messages",
            json={"session_id": bob, "sender": "user", "text": "Mine now"},
        ),
        lambda c, cid, bob: c.patch(
            f"/conversations/{cid}", json={"session_id": bob, "title": "Mine now"}
        ),
        lambda c, cid, bob: c.delete(
            f"/conversations/{cid}", params={"session_id": bob}
        ),
    ],
    ids=["read", "add a message", "rename", "delete"],
)
async def test_another_user_cannot_reach_a_conversation(
    client: httpx.AsyncClient, alice: str, bob: str, request_as_bob
) -> None:
    conversation_id = await start(client, alice, ("user", "Hide the author column"))

    response = await request_as_bob(client, conversation_id, bob)

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "CONVERSATION_NOT_FOUND"
    kept = await client.get(
        f"/conversations/{conversation_id}", params={"session_id": alice}
    )
    assert kept.json()["title"] == "Hide the author column"
    assert len(kept.json()["messages"]) == 1


async def test_deleting_a_conversation_removes_its_messages(
    client: httpx.AsyncClient, alice: str, db_engine: AsyncEngine
) -> None:
    deleted = await start(client, alice, ("user", "One"), ("assistant", "Two"))
    kept = await start(client, alice, ("user", "Three"))
    assert await count_messages(db_engine) == 3

    response = await client.delete(
        f"/conversations/{deleted}", params={"session_id": alice}
    )

    assert response.status_code == 204
    assert await count_messages(db_engine) == 1
    gone = await client.get(f"/conversations/{deleted}", params={"session_id": alice})
    assert gone.status_code == 404
    listed = await client.get("/conversations", params={"session_id": alice})
    assert [c["conversation_id"] for c in listed.json()["conversations"]] == [kept]


async def test_delete_all_removes_only_the_users_own(
    client: httpx.AsyncClient, alice: str, bob: str, db_engine: AsyncEngine
) -> None:
    await start(client, alice, ("user", "One"))
    await start(client, alice, ("user", "Two"))
    bobs = await start(client, bob, ("user", "Bob's"))

    response = await client.delete("/conversations", params={"session_id": alice})

    assert response.status_code == 204
    mine = await client.get("/conversations", params={"session_id": alice})
    assert mine.json()["conversations"] == []
    theirs = await client.get("/conversations", params={"session_id": bob})
    assert [c["conversation_id"] for c in theirs.json()["conversations"]] == [bobs]
    assert await count_messages(db_engine) == 1


async def test_a_rename_replaces_the_title(
    client: httpx.AsyncClient, alice: str
) -> None:
    conversation_id = await start(client, alice, ("user", "Hide the author column"))

    response = await client.patch(
        f"/conversations/{conversation_id}",
        json={"session_id": alice, "title": "Table setup"},
    )
    await client.post(
        f"/conversations/{conversation_id}/messages",
        json={"session_id": alice, "sender": "user", "text": "Another request"},
    )

    assert response.status_code == 200
    read = await client.get(
        f"/conversations/{conversation_id}", params={"session_id": alice}
    )
    assert read.json()["title"] == "Table setup"


async def test_conversations_unused_for_the_retention_period_are_deleted(
    client: httpx.AsyncClient, alice: str, bob: str, db_engine: AsyncEngine
) -> None:
    old = await start(client, alice, ("user", "Old"))
    recent = await start(client, alice, ("user", "Recent"))
    bobs_old = await start(client, bob, ("user", "Bob's old"))
    async with create_sessionmaker(db_engine)() as db:
        await db.execute(
            update(Conversation)
            .where(Conversation.conversation_id.in_([old, bobs_old]))
            .values(
                updated_at=func.now()
                - conversation_service.RETENTION
                - timedelta(minutes=1)
            )
        )
        await db.commit()

    response = await client.get("/conversations", params={"session_id": alice})

    assert [c["conversation_id"] for c in response.json()["conversations"]] == [recent]
    assert await count_messages(db_engine) == 1


async def test_a_full_conversation_takes_no_more_messages(
    client: httpx.AsyncClient, alice: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(conversation_service, "MAX_MESSAGES", 2)
    conversation_id = await start(client, alice, ("user", "One"), ("assistant", "Two"))

    response = await client.post(
        f"/conversations/{conversation_id}/messages",
        json={"session_id": alice, "sender": "user", "text": "Three"},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "CONVERSATION_FULL"


@pytest.mark.parametrize(
    "body",
    [
        {"page_path": "projects/demo"},
        {"page_path": "/projects/demo work"},
        {"page_path": PAGE, "title": "Not allowed"},
    ],
)
async def test_a_conversation_needs_a_page_path(
    client: httpx.AsyncClient, alice: str, body: dict
) -> None:
    response = await client.post("/conversations", json={"session_id": alice, **body})

    assert response.status_code == 422


async def test_a_message_carries_only_a_change_name_and_version(
    client: httpx.AsyncClient, alice: str
) -> None:
    conversation_id = await start(client, alice)

    response = await client.post(
        f"/conversations/{conversation_id}/messages",
        json={
            "session_id": alice,
            "sender": "assistant",
            "text": "Done.",
            "change": {"name": "Hide", "spec": {"rows": ["salary"]}},
        },
    )

    assert response.status_code == 422


async def test_an_unknown_session_reaches_nothing(client: httpx.AsyncClient) -> None:
    response = await client.get("/conversations", params={"session_id": "missing"})

    assert response.status_code == 401
