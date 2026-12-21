"""Learn validates its feature flags, then uses the regular model and chat pipeline."""
import asyncio
import importlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException
from starlette.requests import Request
from neveai.utils import guided_learning as policy

USER = SimpleNamespace(id="test-learner", role="user")
ADMIN = SimpleNamespace(id="test-admin", role="admin")
CONFIG = SimpleNamespace(USER_PERMISSIONS={"features": {"guided_learning": False}})


@pytest.mark.parametrize("other", ["stable_diffusion", "video_generation", "music_generation", "model3d_generation",
                                    "file_generation", "web_search", "deep_search", "code_interpreter"])
def test_ambiguous_features_are_rejected_before_dispatch(other):
    with pytest.raises(HTTPException) as error:
        policy.learning_request({"features": {"guided_learning": True, other: True}}, CONFIG, ADMIN)
    assert error.value.status_code == 400


@pytest.mark.parametrize("extra", [{"model": "neve-media/video_generation"}, {"tool_ids": ["example"]},
                                    {"tool_servers": [{}]}, {"skill_ids": ["example"]}, {"terminal_id": "test"}])
def test_no_tools_or_media_identity_in_tutor(extra):
    with pytest.raises(HTTPException):
        policy.learning_request({"features": {"guided_learning": True}, **extra}, CONFIG, ADMIN)
    assert not policy.learning_request(extra, CONFIG, USER)


def test_permission_and_request_only_identity(monkeypatch):
    permission = Mock(return_value=False)
    monkeypatch.setattr("neveai.utils.access_control.has_permission", permission)
    with pytest.raises(HTTPException) as e:
        policy.learning_request({"features": {"guided_learning": True}}, CONFIG, USER)
    assert e.value.status_code == 403
    permission.assert_called_once_with(USER.id, "features.guided_learning", CONFIG.USER_PERMISSIONS)
    with pytest.raises(HTTPException):
        policy.learning_request({"model": policy.LEGACY_LEARNING_MODEL_ID}, CONFIG, ADMIN)


def test_learning_uses_selected_model_and_normal_parameters(monkeypatch):
    main = importlib.import_module("neveai.main")
    model = {"id": "local/test", "owned_by": "llamacpp"}
    request = Request({"type": "http", "headers": [], "app": SimpleNamespace(state=SimpleNamespace(
        config=CONFIG, MODELS={model["id"]: model}))}, receive=AsyncMock(return_value={
            "type": "http.request", "body": b"", "more_body": False}))
    async def payload(req, form, user, metadata, target):
        assert target is model and form["model"] == model["id"] and metadata["features"]["guided_learning"]
        assert form["params"] == {"reasoning_mode": "quick", "temperature": 0.3}
        return form, metadata, []
    monkeypatch.setattr(main.Models, "get_model_by_id", lambda _: None)
    monkeypatch.setattr(main, "check_model_access", lambda *_: None)
    monkeypatch.setattr(main, "process_chat_payload", payload)
    handler = AsyncMock(return_value={"model": model["id"]})
    monkeypatch.setattr(main, "chat_completion_handler", handler)
    monkeypatch.setattr(main, "build_chat_response_context", lambda *_: {})
    monkeypatch.setattr(main, "process_chat_response", AsyncMock(return_value="ok"))
    result = asyncio.run(main.chat_completion(request, {"model": model["id"], "messages": [],
        "features": {"guided_learning": True}, "params": {"reasoning_mode": "quick", "temperature": 0.3}}, ADMIN))
    assert result == "ok"
    handler.assert_awaited_once()
