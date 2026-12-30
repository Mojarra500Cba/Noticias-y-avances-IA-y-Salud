from __future__ import annotations

import io
from pathlib import Path

from fastapi.testclient import TestClient

from app.editorial_store import InMemoryEditorialStore
from app.main import app
from app.telegram_kill import TelegramChat, TelegramMessage, TelegramUpdate, handle_telegram_command


def test_editorial_panel_served_and_policies_independent() -> None:
    client = TestClient(app)

    panel_resp = client.get("/panel/")
    assert panel_resp.status_code == 200
    assert "Panel Editorial de Control" in panel_resp.text
    assert 'name="color-scheme" content="light dark"' in panel_resp.text

    # Initial state: kill switch active, both auto-publish flags false
    pol = client.get("/v1/policies").json()
    assert pol["global_auto_publish_kill_switch"] is True
    assert pol["tech_auto_publish_enabled"] is False
    assert pol["medical_auto_publish_enabled"] is False

    # Enable tech auto-publish without affecting medical
    updated = client.put(
        "/v1/policies",
        json={"tech_auto_publish_enabled": True, "actor": "test_editor"},
    )
    assert updated.status_code == 200
    assert updated.json()["tech_auto_publish_enabled"] is True
    assert updated.json()["medical_auto_publish_enabled"] is False

    # Restore clean default
    client.put("/v1/policies", json={"tech_auto_publish_enabled": False, "actor": "test_reset"})


def test_cannot_approve_blocked_viral_story_and_can_approve_verified_with_human() -> None:
    client = TestClient(app)
    stories = client.get("/v1/stories").json()["stories"]
    blocked = next(s for s in stories if s["editorial_state"] == "discarded")
    valid_med = next(
        s for s in stories if s["domain"] == "ai_medicine" and s["risk_level"] == "HIGH"
    )

    bad_transition = client.post(
        f"/v1/stories/{blocked['story_id']}/transition",
        json={"target_state": "approved_for_publish", "actor": "owner_editor"},
    )
    assert bad_transition.status_code == 409

    ok_transition = client.post(
        f"/v1/stories/{valid_med['story_id']}/transition",
        json={"target_state": "approved_for_publish", "actor": "owner_editor"},
    )
    assert ok_transition.status_code == 200
    assert ok_transition.json()["story"]["approved_by"] == "owner_editor"


def test_voiceover_upload_validates_extension_and_records_human_flag(tmp_path: Path) -> None:
    client = TestClient(app)
    stories = client.get("/v1/stories").json()["stories"]
    target_id = stories[0]["story_id"]

    # Reject non-audio executable extension
    bad = client.post(
        f"/v1/stories/{target_id}/voiceover",
        files={"file": ("malware.exe", io.BytesIO(b"MZ1234"), "application/octet-stream")},
        data={"uploaded_by": "owner"},
    )
    assert bad.status_code == 400
    assert "unsupported_audio_extension" in bad.json()["detail"]

    # Accept valid audio file
    from app import main as main_mod

    original_dir = main_mod.settings.voiceover_upload_dir
    main_mod.settings.voiceover_upload_dir = str(tmp_path)
    try:
        good = client.post(
            f"/v1/stories/{target_id}/voiceover",
            files={"file": ("locucion_01.wav", io.BytesIO(b"RIFF0000WAVE"), "audio/wav")},
            data={"uploaded_by": "owner"},
        )
        assert good.status_code == 200
        vo = good.json()["story"]["voiceover"]
        assert vo["eu_ai_act_synthetic_voice"] is False
        assert len(vo["sha256"]) == 64
        assert Path(vo["stored_path"]).exists()
    finally:
        main_mod.settings.voiceover_upload_dir = original_dir


def test_telegram_kill_switch_allowlist_and_commands() -> None:
    store = InMemoryEditorialStore(initial_kill_switch=False, seed_samples=False)

    unauth = handle_telegram_command(
        TelegramUpdate(message=TelegramMessage(chat=TelegramChat(id=999), text="/kill")),
        store=store,
        allowed_chat_id="12345",
    )
    assert unauth["ok"] is False
    assert store.get_kill_switch() is False

    kill_res = handle_telegram_command(
        TelegramUpdate(message=TelegramMessage(chat=TelegramChat(id=12345), text="/kill")),
        store=store,
        allowed_chat_id="12345",
    )
    assert kill_res["ok"] is True
    assert store.get_kill_switch() is True

    status_res = handle_telegram_command(
        TelegramUpdate(message=TelegramMessage(chat=TelegramChat(id=12345), text="/status")),
        store=store,
        allowed_chat_id="12345",
    )
    assert status_res["kill_switch"] is True
