# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.

"""Verify the signed user id that OpenProject puts on the widget's page.

The browser cannot send an OpenProject API token, so OpenProject signs
``<user_id>.<expires_at>`` with ``ADAPTIVE_UI_SHARED_SECRET`` (HMAC-SHA256, hex)
and the widget passes ``<user_id>.<expires_at>.<signature>`` to ``POST /session``.
The signing side is ``OpenProject::AdaptiveIntentWidget::UserAssertion``.
"""

import hashlib
import hmac
import time

from adaptive_ui_service.app.core import exceptions


def sign(user_id: int, expires_at: int, secret: str) -> str:
    payload = f"{user_id}.{expires_at}"
    signature = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{signature}"


def verify(assertion: str, secret: str, now: float | None = None) -> int:
    """Return the user id, or raise UserAssertionError."""
    if not secret:
        raise exceptions.UserAssertionError(
            "Widget sign-in is not configured: set ADAPTIVE_UI_SHARED_SECRET"
        )
    user_id, _, rest = assertion.partition(".")
    expires_at, _, _signature = rest.partition(".")
    if not (user_id.isdigit() and expires_at.isdigit()):
        raise exceptions.UserAssertionError()
    expected = sign(int(user_id), int(expires_at), secret)
    if not hmac.compare_digest(expected.encode(), assertion.encode()):
        raise exceptions.UserAssertionError()
    if int(expires_at) < (time.time() if now is None else now):
        raise exceptions.UserAssertionError("The page's sign-in has expired; reload it")
    return int(user_id)
