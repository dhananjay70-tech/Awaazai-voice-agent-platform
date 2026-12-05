"""The voice catalogue behind GET /tts/voices and the allowed-voice list it must agree with."""

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.tts.catalogue import DEEPGRAM_AURA2_EN_VOICES, SARVAM_V4_FLASH_VOICES, catalogue_for
from tests.conftest import FakeProvider, make_settings
from tests.stt_fakes import FakeSTTProvider
from tests.tts_fakes import FakeTTSProvider

MODES = {"english", "hindi", "hinglish"}


def sarvam_settings(**overrides) -> Settings:
    return make_settings(tts_provider="sarvam", sarvam_api_key="test-key", **overrides)


def test_sarvam_v4_flash_catalogue_is_complete_and_well_formed():
    catalogue = catalogue_for(sarvam_settings())
    assert catalogue["provider"] == "sarvam"
    assert catalogue["model"] == "bulbul:v4-flash"
    assert catalogue["configured"] is True
    assert catalogue["note"] is None

    voices = catalogue["voices"]
    assert voices[0]["id"] == "default" and voices[0]["is_default"] is True
    assert voices[0]["languages"] == ["english", "hindi", "hinglish"]

    ids = [voice["id"] for voice in voices]
    assert len(ids) == len(set(ids))  # no duplicates
    assert all(isinstance(voice["name"], str) and voice["name"] for voice in voices)
    assert all(voice["provider"] == "sarvam" for voice in voices)
    assert all(set(voice["languages"]) <= MODES for voice in voices)

    documented = {v[0] for v in SARVAM_V4_FLASH_VOICES}
    assert documented <= set(ids)  # every documented v4-flash voice is offered
    # the three pipeline languages are all covered
    covered = {mode for voice in voices for mode in voice["languages"]}
    assert covered == MODES


def test_sarvam_catalogue_reports_not_configured_without_a_key():
    catalogue = catalogue_for(make_settings(tts_provider="sarvam", sarvam_api_key=None))
    assert catalogue["configured"] is False
    assert catalogue["voices"]  # the catalogue is still listed; synthesis is what fails


def test_sarvam_non_v4_model_lists_only_speakers_and_extras():
    catalogue = catalogue_for(sarvam_settings(sarvam_tts_model="bulbul:v3"))
    assert catalogue["model"] == "bulbul:v3"
    assert catalogue["note"]  # honest: no published catalogue for this model
    ids = {voice["id"] for voice in catalogue["voices"]}
    assert "default" in ids
    # v4-flash catalogue voices that are not configured speakers are not claimed for v3
    assert "ishita_en_customer" not in ids and "aayan_hi_conversational" not in ids


def test_deepgram_catalogue_is_english_only():
    catalogue = catalogue_for(make_settings(deepgram_api_key="test-key"))
    assert catalogue["provider"] == "deepgram"
    assert catalogue["configured"] is True
    ids = [voice["id"] for voice in catalogue["voices"]]
    assert {v[0] for v in DEEPGRAM_AURA2_EN_VOICES} <= set(ids)
    non_default = [voice for voice in catalogue["voices"] if voice["id"] != "default"]
    assert all(voice["languages"] == ["english"] for voice in non_default)  # Aura-2 has no Hindi voice
    assert all(voice.get("name") for voice in non_default)


def test_extra_configured_voices_appear_with_inferred_languages():
    catalogue = catalogue_for(sarvam_settings(sarvam_tts_voices="custom_hi_voice, weird_voice"))
    ids = {voice["id"] for voice in catalogue["voices"]}
    assert {"custom_hi_voice", "weird_voice"} <= ids
    by_id = {voice["id"]: voice for voice in catalogue["voices"]}
    assert by_id["custom_hi_voice"]["languages"] == ["hindi"]
    assert set(by_id["weird_voice"]["languages"]) == MODES  # unrecognised: offered under every mode


def test_allowed_voices_cover_the_catalogue():
    settings = sarvam_settings()
    catalogue_ids = {voice["id"] for voice in catalogue_for(settings)["voices"]} - {"default"}
    assert catalogue_ids <= settings.tts_allowed_voices
    deepgram = make_settings(deepgram_api_key="k")
    deepgram_ids = {voice["id"] for voice in catalogue_for(deepgram)["voices"]} - {"default"}
    assert deepgram_ids <= deepgram.tts_allowed_voices


def test_tts_voices_endpoint():
    app = create_app(sarvam_settings(), llm_provider=FakeProvider(), stt_provider=FakeSTTProvider(), tts_provider=FakeTTSProvider())
    with TestClient(app) as client:
        response = client.get("/tts/voices")
    assert response.status_code == 200
    body = response.json()
    assert body["provider"] == "sarvam" and body["configured"] is True
    assert body["voices"][0]["id"] == "default"
    assert "api_key" not in str(body).lower() or "test-key" not in str(body)


def test_tts_voices_endpoint_without_a_key_still_lists_voices():
    app = create_app(make_settings(tts_provider="sarvam", sarvam_api_key=None), llm_provider=FakeProvider(), stt_provider=FakeSTTProvider(), tts_provider=FakeTTSProvider())
    with TestClient(app) as client:
        body = client.get("/tts/voices").json()
    assert body["configured"] is False and len(body["voices"]) > 1


def test_session_accepts_default_and_catalogue_voices():
    app = create_app(sarvam_settings(), llm_provider=FakeProvider(), stt_provider=FakeSTTProvider(), tts_provider=FakeTTSProvider())
    with TestClient(app) as client:
        for voice, expected in (("default", None), ("ishita_en_customer", "ishita_en_customer")):
            response = client.post("/voice/session", json={"session_id": f"sid-{voice[:8]}", "voice": voice})
            assert response.status_code == 200, response.text
            assert response.json()["voice"] == expected


def test_session_still_rejects_unknown_voices():
    app = create_app(sarvam_settings(), llm_provider=FakeProvider(), stt_provider=FakeSTTProvider(), tts_provider=FakeTTSProvider())
    with TestClient(app) as client:
        response = client.post("/voice/session", json={"session_id": "sid-bad-voice", "voice": "not-a-real-voice"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "tts_invalid_voice"
