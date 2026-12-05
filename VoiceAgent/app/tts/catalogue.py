"""Voice catalogue for the configured TTS provider.

The voice IDs below are the providers' documented catalogues (docs.sarvam.ai Bulbul v4 Flash;
developers.deepgram.com Aura-2), snapshotted on 2026-12-05. Provider rosters change over time: an
ID the provider no longer knows fails honestly at synthesis time (the provider rejects it), it is
never silently substituted. Only voices usable with this service's three language modes
(english, hindi, hinglish) are listed.
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.config import Settings

# (voice_id, speaker name, style, language mode) — Sarvam Bulbul v4 Flash, hi/en/enhi personas only.
SARVAM_V4_FLASH_VOICES: tuple[tuple[str, str, str, str], ...] = (
    ("aayan_hi_conversational", "Aayan", "conversational", "hindi"),
    ("amit_hi_conversational", "Amit", "conversational", "hindi"),
    ("ashutosh_hi_conversational", "Ashutosh", "conversational", "hindi"),
    ("kabir_hi_conversational", "Kabir", "conversational", "hindi"),
    ("kavya_hi_conversational", "Kavya", "conversational", "hindi"),
    ("manan_hi_conversational", "Manan", "conversational", "hindi"),
    ("rahul_hi_conversational", "Rahul", "conversational", "hindi"),
    ("sumit_hi_conversational", "Sumit", "conversational", "hindi"),
    ("aditya_hi_conversational", "Aditya", "conversational", "hindi"),
    ("aditya_hi_sales", "Aditya", "sales", "hindi"),
    ("anand_hi_documentary", "Anand", "documentary", "hindi"),
    ("anand_hi_news", "Anand", "news", "hindi"),
    ("aparna_hi_customer", "Aparna", "customer", "hindi"),
    ("aparna_hi_kyc", "Aparna", "kyc", "hindi"),
    ("ashok_hi_character", "Ashok", "character", "hindi"),
    ("ashok_hi_news", "Ashok", "news", "hindi"),
    ("chhavi_hi_kids", "Chhavi", "kids", "hindi"),
    ("ishita_hi_ads", "Ishita", "ads", "hindi"),
    ("ishita_hi_edtech", "Ishita", "edtech", "hindi"),
    ("ishita_hi_banking", "Ishita", "banking", "hindi"),
    ("ishita_hi_ads_informal", "Ishita", "ads informal", "hindi"),
    ("ishita_hi_devotional", "Ishita", "devotional", "hindi"),
    ("ishita_hi_numbers", "Ishita", "numbers", "hindi"),
    ("ishita_hi_social", "Ishita", "social", "hindi"),
    ("kunal_hi_kids", "Kunal", "kids", "hindi"),
    ("mahesh_hi_documentary", "Mahesh", "documentary", "hindi"),
    ("mani_hi_devotional", "Mani", "devotional", "hindi"),
    ("mani_hi_conversational", "Mani", "conversational", "hindi"),
    ("mohit_hi_conversational", "Mohit", "conversational", "hindi"),
    ("nachiket_hi_devotional", "Nachiket", "devotional", "hindi"),
    ("priya_hi_recovery", "Priya", "recovery", "hindi"),
    ("ratan_hi_latenight", "Ratan", "latenight", "hindi"),
    ("ratan_hi_customer_expressive", "Ratan", "customer expressive", "hindi"),
    ("ratan_hi_documentary", "Ratan", "documentary", "hindi"),
    ("ratan_hi_devotional", "Ratan", "devotional", "hindi"),
    ("ratan_hi_recovery", "Ratan", "recovery", "hindi"),
    ("ratan_hi_social", "Ratan", "social", "hindi"),
    ("ratan_hi_sports", "Ratan", "sports", "hindi"),
    ("ratan_hi_latenight_warm", "Ratan", "latenight warm", "hindi"),
    ("rehan_hi_social", "Rehan", "social", "hindi"),
    ("ritu_hi_customer_utility", "Ritu", "customer utility", "hindi"),
    ("ritu_hi_kids", "Ritu", "kids", "hindi"),
    ("ritu_hi_conversation", "Ritu", "conversation", "hindi"),
    ("ritu_hi_customer", "Ritu", "customer", "hindi"),
    ("ritu_hi_edtech", "Ritu", "edtech", "hindi"),
    ("ritu_hi_ads_formal", "Ritu", "ads formal", "hindi"),
    ("ritu_hi_banking", "Ritu", "banking", "hindi"),
    ("ritu_hi_ads_informal", "Ritu", "ads informal", "hindi"),
    ("ritu_hi_insurance", "Ritu", "insurance", "hindi"),
    ("ritu_hi_edtech_bot", "Ritu", "edtech bot", "hindi"),
    ("ritu_hi_medical", "Ritu", "medical", "hindi"),
    ("ritu_hi_sales", "Ritu", "sales", "hindi"),
    ("ritu_hi_reels", "Ritu", "reels", "hindi"),
    ("ritu_hi_social", "Ritu", "social", "hindi"),
    ("ritu_hi_customer_warm", "Ritu", "customer warm", "hindi"),
    ("ritu_hi_social_lively", "Ritu", "social lively", "hindi"),
    ("roopa_hi_companion", "Roopa", "companion", "hindi"),
    ("roopa_hi_narration", "Roopa", "narration", "hindi"),
    ("roopa_hi_recovery", "Roopa", "recovery", "hindi"),
    ("roopa_hi_market", "Roopa", "market", "hindi"),
    ("roopa_hi_conversational", "Roopa", "conversational", "hindi"),
    ("sanchita_hi_assistant", "Sanchita", "assistant", "hindi"),
    ("sanchita_hi_edtech", "Sanchita", "edtech", "hindi"),
    ("sanchita_hi_banking", "Sanchita", "banking", "hindi"),
    ("sanchita_hi_feedback", "Sanchita", "feedback", "hindi"),
    ("sanchita_hi_ads_formal", "Sanchita", "ads formal", "hindi"),
    ("sanchita_hi_ads_informal", "Sanchita", "ads informal", "hindi"),
    ("sanchita_hi_interview", "Sanchita", "interview", "hindi"),
    ("sanchita_hi_romantic", "Sanchita", "romantic", "hindi"),
    ("sanchita_hi_market", "Sanchita", "market", "hindi"),
    ("sanchita_hi_social", "Sanchita", "social", "hindi"),
    ("sanchita_hi_kyc", "Sanchita", "kyc", "hindi"),
    ("sarika_hi_conversation", "Sarika", "conversation", "hindi"),
    ("shalini_hi_companion", "Shalini", "companion", "hindi"),
    ("shalini_hi_social", "Shalini", "social", "hindi"),
    ("shreya_hi_conversational", "Shreya", "conversational", "hindi"),
    ("shreya_hi_news", "Shreya", "news", "hindi"),
    ("shruti_hi_edtech", "Shruti", "edtech", "hindi"),
    ("shubh_hi_customer", "Shubh", "customer", "hindi"),
    ("shubh_hi_ecomm", "Shubh", "ecomm", "hindi"),
    ("shubh_hi_stories_mixed", "Shubh", "stories mixed", "hindi"),
    ("shubh_hi_devotional", "Shubh", "devotional", "hindi"),
    ("shubh_hi_ads", "Shubh", "ads", "hindi"),
    ("shubh_hi_recovery", "Shubh", "recovery", "hindi"),
    ("shubh_hi_stories_dramatic", "Shubh", "stories dramatic", "hindi"),
    ("simran_hi_assistant", "Simran", "assistant", "hindi"),
    ("simran_hi_narration", "Simran", "narration", "hindi"),
    ("simran_hi_automobile", "Simran", "automobile", "hindi"),
    ("simran_hi_conversation", "Simran", "conversation", "hindi"),
    ("simran_hi_news_breaking", "Simran", "news breaking", "hindi"),
    ("simran_hi_social_energetic", "Simran", "social energetic", "hindi"),
    ("simran_hi_social_excited", "Simran", "social excited", "hindi"),
    ("simran_hi_latenight", "Simran", "latenight", "hindi"),
    ("simran_hi_news", "Simran", "news", "hindi"),
    ("simran_hi_recovery", "Simran", "recovery", "hindi"),
    ("simran_hi_sales", "Simran", "sales", "hindi"),
    ("suchitra_hi_ecomm", "Suchitra", "ecomm", "hindi"),
    ("suhani_hi_social", "Suhani", "social", "hindi"),
    ("sunny_hi_ads", "Sunny", "ads", "hindi"),
    ("sunny_hi_reels", "Sunny", "reels", "hindi"),
    ("tarun_hi_conversational", "Tarun", "conversational", "hindi"),
    ("tarun_hi_sales", "Tarun", "sales", "hindi"),
    ("chaitra_hi_customer", "Chaitra", "customer", "hindi"),
    ("shilpa_hi_narration", "Shilpa", "narration", "hindi"),
    ("tanya_hi_narration", "Tanya", "narration", "hindi"),
    ("aarti_hi_customer", "Aarti", "customer", "hindi"),
    ("advait_hi_character", "Advait", "character", "hindi"),
    ("aryaman_hi_ads", "Aryaman", "ads", "hindi"),
    ("chirag_hi_social", "Chirag", "social", "hindi"),
    ("girish_hi_devotional", "Girish", "devotional", "hindi"),
    ("mukul_hi_ads", "Mukul", "ads", "hindi"),
    ("mukul_hi_suspense", "Mukul", "suspense", "hindi"),
    ("suman_hi_companion", "Suman", "companion", "hindi"),
    ("vaibhav_hi_social", "Vaibhav", "social", "hindi"),
    ("vandana_hi_ecomm", "Vandana", "ecomm", "hindi"),
    ("vipul_hi_social", "Vipul", "social", "hindi"),
    ("aditi_en_stories", "Aditi", "stories", "english"),
    ("aparna_en_companion", "Aparna", "companion", "english"),
    ("aparna_en_edtech", "Aparna", "edtech", "english"),
    ("ashwin_en_sports", "Ashwin", "sports", "english"),
    ("ashwin_en_sports_energetic", "Ashwin", "sports energetic", "english"),
    ("chandrika_en_stories", "Chandrika", "stories", "english"),
    ("dev_en_recovery", "Dev", "recovery", "english"),
    ("dev_en_conversational", "Dev", "conversational", "english"),
    ("deven_en_conversation", "Deven", "conversation", "english"),
    ("ishita_en_customer", "Ishita", "customer", "english"),
    ("ishita_en_medical", "Ishita", "medical", "english"),
    ("ishita_en_numbers", "Ishita", "numbers", "english"),
    ("ishita_en_social", "Ishita", "social", "english"),
    ("ishita_en_stories", "Ishita", "stories", "english"),
    ("kalpit_en_edtech", "Kalpit", "edtech", "english"),
    ("nachiket_en_ads", "Nachiket", "ads", "english"),
    ("neha_en_customer", "Neha", "customer", "english"),
    ("neha_en_latenight", "Neha", "latenight", "english"),
    ("nupur_en_kids", "Nupur", "kids", "english"),
    ("ojas_en_social", "Ojas", "social", "english"),
    ("ritu_en_edtech", "Ritu", "edtech", "english"),
    ("ritu_en_latenight", "Ritu", "latenight", "english"),
    ("ritu_en_medical", "Ritu", "medical", "english"),
    ("ritu_en_reels", "Ritu", "reels", "english"),
    ("rohan_en_recovery", "Rohan", "recovery", "english"),
    ("roopa_en_conversational", "Roopa", "conversational", "english"),
    ("rustom_en_suspense", "Rustom", "suspense", "english"),
    ("sanchita_en_companion", "Sanchita", "companion", "english"),
    ("sanchita_en_insurance", "Sanchita", "insurance", "english"),
    ("sanchita_en_recovery", "Sanchita", "recovery", "english"),
    ("sanchita_en_market", "Sanchita", "market", "english"),
    ("sanchita_en_social", "Sanchita", "social", "english"),
    ("shabana_en_edtech", "Shabana", "edtech", "english"),
    ("shalini_en_companion", "Shalini", "companion", "english"),
    ("shalini_en_customer", "Shalini", "customer", "english"),
    ("shubh_en_narration", "Shubh", "narration", "english"),
    ("shubh_en_numbers", "Shubh", "numbers", "english"),
    ("shubh_en_ads", "Shubh", "ads", "english"),
    ("shubh_en_recovery", "Shubh", "recovery", "english"),
    ("shubh_en_audiobook", "Shubh", "audiobook", "english"),
    ("shubh_en_narration_gentle", "Shubh", "narration gentle", "english"),
    ("shubh_en_sports", "Shubh", "sports", "english"),
    ("simran_en_narration", "Simran", "narration", "english"),
    ("simran_en_automobile", "Simran", "automobile", "english"),
    ("simran_en_conversation", "Simran", "conversation", "english"),
    ("simran_en_customer", "Simran", "customer", "english"),
    ("simran_en_edtech", "Simran", "edtech", "english"),
    ("simran_en_edtech_bot", "Simran", "edtech bot", "english"),
    ("simran_en_sales", "Simran", "sales", "english"),
    ("simran_en_recovery", "Simran", "recovery", "english"),
    ("simran_en_ads", "Simran", "ads", "english"),
    ("simran_en_therapist", "Simran", "therapist", "english"),
    ("sunny_en_social", "Sunny", "social", "english"),
    ("varun_en_ads", "Varun", "ads", "english"),
    ("varun_en_suspense", "Varun", "suspense", "english"),
    ("zarina_en_conversation", "Zarina", "conversation", "english"),
    ("amelia_en_conversational", "Amelia", "conversational", "english"),
    ("sophia_en_conversational", "Sophia", "conversational", "english"),
    ("girish_en_documentary", "Girish", "documentary", "english"),
    ("girish_en_devotional", "Girish", "devotional", "english"),
    ("payal_en_edtech", "Payal", "edtech", "english"),
    ("sarang_en_narration", "Sarang", "narration", "english"),
    ("ishita_enhi_companion", "Ishita", "companion", "hinglish"),
    ("ishita_enhi_customer", "Ishita", "customer", "hinglish"),
    ("ishita_enhi_customer_expressive", "Ishita", "customer expressive", "hinglish"),
    ("sanchita_enhi_companion", "Sanchita", "companion", "hinglish"),
    ("shalini_enhi_companion", "Shalini", "companion", "hinglish"),
    ("shalini_enhi_customer", "Shalini", "customer", "hinglish"),
    ("shubh_enhi_companion", "Shubh", "companion", "hinglish"),
    ("shubh_enhi_ads", "Shubh", "ads", "hinglish"),
    ("shubh_enhi_banking", "Shubh", "banking", "hinglish"),
    ("simran_enhi_companion", "Simran", "companion", "hinglish"),
    ("simran_enhi_customer", "Simran", "customer", "hinglish"),
    ("simran_enhi_banking_expressive", "Simran", "banking expressive", "hinglish"),
    ("sunny_enhi_customer", "Sunny", "customer", "hinglish"),
)

# Aura-2 English voices: (id, name, gender, age, accent, characteristics). Deepgram publishes no Hindi
# voice, so every entry serves the "english" mode; other Aura-2 languages are not offered here.
DEEPGRAM_AURA2_EN_VOICES: tuple[tuple[str, str, str, str, str, str], ...] = (
    ("aura-2-thalia-en", "Thalia", "feminine", "Adult", "American", "Clear, Confident, Energetic, Enthusiastic"),
    ("aura-2-andromeda-en", "Andromeda", "feminine", "Adult", "American", "Casual, Expressive, Comfortable"),
    ("aura-2-helena-en", "Helena", "feminine", "Adult", "American", "Caring, Natural, Positive, Friendly, Raspy"),
    ("aura-2-apollo-en", "Apollo", "masculine", "Adult", "American", "Confident, Comfortable, Casual"),
    ("aura-2-arcas-en", "Arcas", "masculine", "Adult", "American", "Natural, Smooth, Clear, Comfortable"),
    ("aura-2-aries-en", "Aries", "masculine", "Adult", "American", "Warm, Energetic, Caring"),
    ("aura-2-amalthea-en", "Amalthea", "feminine", "Young Adult", "Filipino", "Engaging, Natural, Cheerful"),
    ("aura-2-asteria-en", "Asteria", "feminine", "Adult", "American", "Clear, Confident, Knowledgeable, Energetic"),
    ("aura-2-athena-en", "Athena", "feminine", "Mature", "American", "Calm, Smooth, Professional"),
    ("aura-2-atlas-en", "Atlas", "masculine", "Mature", "American", "Enthusiastic, Confident, Approachable, Friendly"),
    ("aura-2-aurora-en", "Aurora", "feminine", "Adult", "American", "Cheerful, Expressive, Energetic"),
    ("aura-2-callista-en", "Callista", "feminine", "Adult", "American", "Clear, Energetic, Professional, Smooth"),
    ("aura-2-cora-en", "Cora", "feminine", "Adult", "American", "Smooth, Melodic, Caring"),
    ("aura-2-cordelia-en", "Cordelia", "feminine", "Young Adult", "American", "Approachable, Warm, Polite"),
    ("aura-2-delia-en", "Delia", "feminine", "Young Adult", "American", "Casual, Friendly, Cheerful, Breathy"),
    ("aura-2-draco-en", "Draco", "masculine", "Adult", "British", "Warm, Approachable, Trustworthy, Baritone"),
    ("aura-2-electra-en", "Electra", "feminine", "Adult", "American", "Professional, Engaging, Knowledgeable"),
    ("aura-2-harmonia-en", "Harmonia", "feminine", "Adult", "American", "Empathetic, Clear, Calm, Confident"),
    ("aura-2-hera-en", "Hera", "feminine", "Adult", "American", "Smooth, Warm, Professional"),
    ("aura-2-hermes-en", "Hermes", "masculine", "Adult", "American", "Expressive, Engaging, Professional"),
    ("aura-2-hyperion-en", "Hyperion", "masculine", "Adult", "Australian", "Caring, Warm, Empathetic"),
    ("aura-2-iris-en", "Iris", "feminine", "Young Adult", "American", "Cheerful, Positive, Approachable"),
    ("aura-2-janus-en", "Janus", "feminine", "Adult", "American", "Southern, Smooth, Trustworthy"),
    ("aura-2-juno-en", "Juno", "feminine", "Adult", "American", "Natural, Engaging, Melodic, Breathy"),
    ("aura-2-jupiter-en", "Jupiter", "masculine", "Adult", "American", "Expressive, Knowledgeable, Baritone"),
    ("aura-2-luna-en", "Luna", "feminine", "Young Adult", "American", "Friendly, Natural, Engaging"),
    ("aura-2-mars-en", "Mars", "masculine", "Adult", "American", "Smooth, Patient, Trustworthy, Baritone"),
    ("aura-2-minerva-en", "Minerva", "feminine", "Adult", "American", "Positive, Friendly, Natural"),
    ("aura-2-neptune-en", "Neptune", "masculine", "Adult", "American", "Professional, Patient, Polite"),
    ("aura-2-odysseus-en", "Odysseus", "masculine", "Adult", "American", "Calm, Smooth, Comfortable, Professional"),
    ("aura-2-ophelia-en", "Ophelia", "feminine", "Adult", "American", "Expressive, Enthusiastic, Cheerful"),
    ("aura-2-orion-en", "Orion", "masculine", "Adult", "American", "Approachable, Comfortable, Calm, Polite"),
    ("aura-2-orpheus-en", "Orpheus", "masculine", "Adult", "American", "Professional, Clear, Confident, Trustworthy"),
    ("aura-2-pandora-en", "Pandora", "feminine", "Adult", "British", "Smooth, Calm, Melodic, Breathy"),
    ("aura-2-phoebe-en", "Phoebe", "feminine", "Adult", "American", "Energetic, Warm, Casual"),
    ("aura-2-pluto-en", "Pluto", "masculine", "Adult", "American", "Smooth, Calm, Empathetic, Baritone"),
    ("aura-2-saturn-en", "Saturn", "masculine", "Adult", "American", "Knowledgeable, Confident, Baritone"),
    ("aura-2-selene-en", "Selene", "feminine", "Adult", "American", "Expressive, Engaging, Energetic"),
    ("aura-2-theia-en", "Theia", "feminine", "Adult", "Australian", "Expressive, Polite, Sincere"),
    ("aura-2-vesta-en", "Vesta", "feminine", "Adult", "American", "Natural, Expressive, Patient, Empathetic"),
    ("aura-2-zeus-en", "Zeus", "masculine", "Adult", "American", "Deep, Trustworthy, Smooth"),
)


def _extra_languages(voice_id: str) -> list[str]:
    """Best-effort language modes for an operator-configured extra voice (SARVAM_TTS_VOICES / DEEPGRAM_TTS_VOICES).

    Sarvam ids look like `name_lang_style` (`_enhi_` = code-mixed, `_hi_` = Hindi, `_en_` = English); Deepgram Aura
    ids end in `-<lang>` (`-en` = English). Anything unrecognised is offered under every mode.
    """
    for tag, mode in (("_enhi_", "hinglish"), ("_hi_", "hindi"), ("_en_", "english")):
        if tag in voice_id:
            return [mode]
    if voice_id.endswith("-en"):
        return ["english"]
    return ["english", "hindi", "hinglish"]


def catalogue_for(settings: Settings) -> dict:
    """The voice catalogue of the configured TTS provider, for GET /tts/voices.

    `voices` entries: {id, name, provider, languages, gender?, style?, accent?, characteristics?}. The synthetic
    "default" entry selects the provider's own default voice for the session language (never an invented voice).
    """
    provider_name = settings.tts_provider
    configured = (
        settings.sarvam_api_key is not None
        if provider_name == "sarvam"
        else settings.deepgram_api_key is not None
    )
    voices: list[dict] = []
    seen: set[str] = set()
    model: str | None = None
    note: str | None = None

    def add(voice_id: str, name: str, languages: list[str], **extra) -> None:
        if voice_id in seen:
            return
        seen.add(voice_id)
        voices.append({"id": voice_id, "name": name, "provider": provider_name, "languages": languages, **extra})

    if provider_name == "sarvam":
        model = settings.sarvam_tts_model
        if model == "bulbul:v4-flash":
            for vid, name, style, mode in SARVAM_V4_FLASH_VOICES:
                add(vid, name, [mode], style=style, gender=None)
        else:
            note = f"No published catalogue for {model}; only the configured default speakers and SARVAM_TTS_VOICES are listed."
        for vid in settings.sarvam_default_speakers.values():
            add(vid, vid, _extra_languages(vid), style=None, gender=None)
        for vid in settings.tts_voice_list:
            add(vid, vid, _extra_languages(vid), style=None, gender=None)
    else:
        model = settings.deepgram_tts_model
        for vid, name, gender, age, accent, chars in DEEPGRAM_AURA2_EN_VOICES:
            add(vid, name, ["english"], gender=gender, age=age, accent=accent, characteristics=chars)
        if model not in seen:
            add(model, model, _extra_languages(model), gender=None)
        for vid in settings.tts_voice_list:
            add(vid, vid, _extra_languages(vid), gender=None)

    voices.insert(0, {
        "id": "default", "name": "Provider default", "provider": provider_name,
        "languages": ["english", "hindi", "hinglish"], "style": None, "gender": None,
        "is_default": True,
    })
    return {"provider": provider_name, "model": model, "configured": configured, "voices": voices, "note": note}
