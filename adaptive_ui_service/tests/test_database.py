# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from adaptive_ui_service.app.core.database import create_engine, create_sessionmaker
from adaptive_ui_service.app.core.dependencies import get_db_session


def test_get_db_session_yields_session_from_app_state() -> None:
    engine = create_engine("postgresql+asyncpg://user:pass@localhost:1/unused")
    app = FastAPI()
    app.state.db_sessionmaker = create_sessionmaker(engine)

    @app.get("/probe")
    async def probe(session: AsyncSession = Depends(get_db_session)) -> dict:
        return {
            "is_session": isinstance(session, AsyncSession),
            "bound_to_engine": session.bind is engine,
        }

    response = TestClient(app).get("/probe")

    assert response.json() == {"is_session": True, "bound_to_engine": True}
