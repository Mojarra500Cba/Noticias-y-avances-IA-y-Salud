from fastapi.testclient import TestClient

from app.main import app


def test_sources_catalog_and_human_voice_estimate_endpoints() -> None:
    client = TestClient(app)

    health = client.get("/healthz")
    assert health.status_code == 200
    assert health.json()["voice_mode"] == "human_owner_recording"

    sources = client.get("/v1/sources")
    assert sources.status_code == 200
    data = sources.json()
    assert data["count"] >= 19
    ids = {s["id"] for s in data["sources"]}
    assert "pubmed_ncbi" in ids
    assert "aemps_cima_rss" in ids
    assert "anthropic_watch" in ids

    script = " ".join(["palabra"] * 120)
    est = client.post("/v1/voice/estimate", json={"script_text": script})
    assert est.status_code == 200
    body = est.json()
    assert body["tts_enabled"] is False
    assert body["voice_mode"] == "human_owner_recording"
    assert "youtube_short" in body["recommended_formats"]
    assert body["recording_guidelines"]["eu_ai_act_synthetic_voice"] is False
