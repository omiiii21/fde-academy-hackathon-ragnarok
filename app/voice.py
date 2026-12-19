"""Voice STT/TTS helpers matching SliceMatic's Sarvam AI + Deepgram config.

Primary: Sarvam AI (Saarika STT + Bulbul TTS for Hindi/Hinglish/Indian English).
Fallback: Deepgram (Nova-2 STT + Aura English TTS).
Zero-config fallback: OpenRouter audio chat for STT if neither key is set.
"""
import base64
import os
import re
import time
import httpx

SARVAM_STT_URL = "https://api.sarvam.ai/speech-to-text"
SARVAM_TTS_URL = "https://api.sarvam.ai/text-to-speech"
DEEPGRAM_STT_URL = "https://api.deepgram.com/v1/listen"
DEEPGRAM_TTS_URL = "https://api.deepgram.com/v1/speak"
DEEPGRAM_TTS_MODEL_EN = "aura-orion-en"

VOICE_CAP_SECONDS = 180
_MAX_TTS_CHARS = 1500
_voice_sessions: dict[str, float | None] = {}
_http = httpx.Client(
    timeout=60,
    limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
)

_HINGLISH_MARKERS = re.compile(
    r"\b(mera|mere|meri|kya|kitna|katega|agar|hai|hain|nahi|kaise|kab|kyun|kahan|batao|claim mein|pe)\b",
    re.I,
)


def detect_language(text: str) -> str:
    if any("\u0900" <= ch <= "\u097f" for ch in text) or _HINGLISH_MARKERS.search(text):
        return "hi"
    return "en"


def reset_voice_session(session_id: str) -> None:
    _voice_sessions[session_id] = None


def check_and_start_cap(session_id: str) -> bool:
    """Return True if call is still within the 3-minute cap, False if expired."""
    now = time.time()
    started = _voice_sessions.get(session_id)
    if started is None:
        _voice_sessions[session_id] = now
        return True
    return (now - started) <= VOICE_CAP_SECONDS


def sarvam_transcribe(audio: bytes, content_type: str = "audio/webm", filename: str = "audio.webm") -> tuple[str, str]:
    key = os.environ.get("SARVAM_API_KEY", "").strip()
    if not key:
        raise RuntimeError("SARVAM_API_KEY missing")
    ctype = (content_type or "audio/webm").split(";")[0].strip()
    model = os.environ.get("SARVAM_STT_MODEL", "saarika:v2.5").strip() or "saarika:v2.5"
    resp = _http.post(
        SARVAM_STT_URL,
        headers={"api-subscription-key": key},
        files={"file": (filename, audio, ctype)},
        data={"model": model, "language_code": "unknown"},
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Sarvam STT {resp.status_code}: {resp.text[:300]}")
    body = resp.json()
    return body.get("transcript", ""), body.get("language_code", "")


def deepgram_transcribe(audio: bytes, content_type: str = "audio/webm") -> tuple[str, float]:
    key = os.environ.get("DEEPGRAM_API_KEY", "").strip()
    if not key:
        raise RuntimeError("DEEPGRAM_API_KEY missing")
    ctype = (content_type or "audio/webm").split(";")[0].strip()
    resp = _http.post(
        DEEPGRAM_STT_URL,
        params={"model": "nova-2", "language": "multi", "smart_format": "true"},
        content=audio,
        headers={"Authorization": f"Token {key}", "Content-Type": ctype},
    )
    resp.raise_for_status()
    alt = resp.json()["results"]["channels"][0]["alternatives"][0]
    return alt.get("transcript", ""), float(alt.get("confidence", 0.0))


def openrouter_transcribe(audio: bytes, filename: str = "audio.webm") -> str:
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    model = os.environ.get("AUDIO_CHAT_MODEL", "google/gemini-helium").strip()
    if not key or not model:
        raise RuntimeError("OPENROUTER_API_KEY missing")
    from openai import OpenAI

    fmt = filename.rsplit(".", 1)[-1].lower() if "." in filename else "webm"
    if fmt not in {"wav", "mp3", "webm", "ogg", "m4a", "flac"}:
        fmt = "webm"
    client = OpenAI(base_url="https://openrouter.ai/api/v1", api_key=key, timeout=45)
    b64 = base64.b64encode(audio).decode("ascii")
    resp = client.chat.completions.create(
        model=model,
        temperature=0,
        max_tokens=1024,
        messages=[{
            "role": "user",
            "content": [
                {"type": "text", "text": "Transcribe the user's spoken question verbatim. Output only the transcript text."},
                {"type": "input_audio", "input_audio": {"data": b64, "format": fmt}},
            ],
        }],
    )
    return (resp.choices[0].message.content or "").strip()


def transcribe_audio(audio: bytes, content_type: str = "audio/webm", filename: str = "audio.webm") -> tuple[str, str]:
    if os.environ.get("SARVAM_API_KEY", "").strip():
        try:
            text, _ = sarvam_transcribe(audio, content_type, filename)
            return text, "sarvam"
        except Exception:
            pass
    if os.environ.get("DEEPGRAM_API_KEY", "").strip():
        try:
            text, _ = deepgram_transcribe(audio, content_type)
            return text, "deepgram"
        except Exception:
            pass
    text = openrouter_transcribe(audio, filename)
    return text, "openrouter"


def _clean_for_tts(text: str) -> str:
    clean = re.sub(r"[*_`#]+", "", text)
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean[:_MAX_TTS_CHARS]


def sarvam_synthesize(text: str, language_code: str = "en-IN") -> bytes:
    key = os.environ.get("SARVAM_API_KEY", "").strip()
    if not key:
        raise RuntimeError("SARVAM_API_KEY missing")
    model = os.environ.get("SARVAM_MODEL", "bulbul:v3").strip() or "bulbul:v3"
    if model == "bulbul:v2":
        model = "bulbul:v3"
    speaker = (
        os.environ.get("SARVAM_V3_SPEAKER", "").strip()
        or os.environ.get("SARVAM_SPEAKER", "kavya").strip()
        or "kavya"
    )
    pace = float(os.environ.get("SARVAM_PACE", "1.18"))
    resp = _http.post(
        SARVAM_TTS_URL,
        headers={"api-subscription-key": key, "Content-Type": "application/json"},
        json={
            "inputs": [_clean_for_tts(text)],
            "target_language_code": language_code,
            "speaker": speaker,
            "model": model,
            "pace": pace,
            "enable_preprocessing": True,
            "speech_sample_rate": 22050,
        },
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Sarvam TTS {resp.status_code}: {resp.text[:300]}")
    audios = resp.json().get("audios") or []
    if not audios:
        raise RuntimeError("Sarvam returned no audio")
    return base64.b64decode(audios[0])


def deepgram_synthesize(text: str) -> bytes:
    key = os.environ.get("DEEPGRAM_API_KEY", "").strip()
    if not key:
        raise RuntimeError("DEEPGRAM_API_KEY missing")
    resp = _http.post(
        DEEPGRAM_TTS_URL,
        params={"model": DEEPGRAM_TTS_MODEL_EN},
        json={"text": text[:_MAX_TTS_CHARS]},
        headers={"Authorization": f"Token {key}", "Content-Type": "application/json"},
    )
    resp.raise_for_status()
    return resp.content


def synthesize_speech(text: str, language: str = "en") -> tuple[bytes, str] | tuple[None, None]:
    lang = "hi" if (language == "hi" or detect_language(text) == "hi") else "en"
    lang_code = "hi-IN" if lang == "hi" else "en-IN"
    if os.environ.get("SARVAM_API_KEY", "").strip():
        try:
            return sarvam_synthesize(text, language_code=lang_code), "audio/wav"
        except Exception:
            pass
    if os.environ.get("DEEPGRAM_API_KEY", "").strip():
        try:
            return deepgram_synthesize(text), "audio/mpeg"
        except Exception:
            pass
    return None, None
