from pathlib import Path

from fastapi.testclient import TestClient

from app.audio import build_loudnorm_command, normalize_human_voiceover
from app.carousel import SlideInput, render_carousel_slide_svg
from app.main import app
from app.storyboard import StoryboardRequest
from app.subtitles import build_proportional_cues, render_srt, render_vtt


def test_audio_loudnorm_command_and_dry_run() -> None:
    cmd = build_loudnorm_command(Path("/in/owner.wav"), Path("/out/norm.wav"))
    assert "loudnorm=I=-14.0:TP=-1.5:LRA=11" in cmd
    assert "48000" in cmd

    res = normalize_human_voiceover(Path("/in/owner.wav"), Path("/out/norm.wav"), execute=False)
    assert res.ok is False
    assert res.target_lufs == -14.0


def test_subtitles_srt_and_vtt_timing() -> None:
    cues = build_proportional_cues(
        "Estudio clínico revisado por pares con muestra amplia y resultados claros.",
        total_duration_seconds=24.0,
        max_words_per_cue=5,
    )
    assert len(cues) >= 2
    assert cues[0].start_seconds == 0.0
    assert cues[-1].end_seconds == 24.0

    srt = render_srt(cues)
    vtt = render_vtt(cues)
    assert "-->" in srt and "," in srt
    assert vtt.startswith("WEBVTT")


def test_svg_carousel_escapes_xml_and_shows_preprint_cintillo() -> None:
    svg = render_carousel_slide_svg(
        SlideInput(
            slide_number=1,
            eyebrow="Evidencia",
            headline="IA & Salud <test>",
            body="Resultado verificado con n=120.",
            badge="PREPRINT · PENDIENTE DE REVISIÓN POR PARES",
        ),
        total_slides=6,
    )
    assert 'width="1080" height="1350"' in svg
    assert "IA &amp; Salud &lt;test&gt;" in svg
    assert "PREPRINT" in svg
    assert "#7c2d12" in svg


def test_storyboard_package_api_and_eu_ai_act_metadata() -> None:
    client = TestClient(app)
    health = client.get("/healthz")
    assert health.status_code == 200
    assert health.json()["voice_mode"] == "human_owner_recording"

    payload = StoryboardRequest(
        story_id="story-demo-1",
        platform="instagram",
        format="carousel_4_5",
        title="Validación de IA médica",
        script_text="Presentamos los resultados y limitaciones clave del estudio.",
        duration_seconds=28.5,
        cintillos=["PREPRINT · PENDIENTE DE REVISIÓN POR PARES"],
        slides=[
            SlideInput(
                slide_number=1,
                eyebrow="Claves",
                headline="IA médica",
                body="Datos verificables.",
                badge="PREPRINT · PENDIENTE DE REVISIÓN POR PARES",
            )
        ],
        uses_ai_visuals=False,
        human_voiceover_sha256="abc123",
    )
    resp = client.post("/v1/storyboard/build", json=payload.model_dump())
    assert resp.status_code == 200
    body = resp.json()
    assert body["resolution"] == "1080x1350"
    assert body["eu_ai_act_art50"]["synthetic_voice"] is False
    assert body["eu_ai_act_art50"]["disclosure_required"] is False
    assert body["license_record"]["audio_license"] == "human_owner_original_recording"
    assert len(body["carousel_svgs"]) == 1
    assert "newsroom/" in body["r2_key_prefix"]
