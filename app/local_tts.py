"""Optional local Kokoro-82M neural TTS engine (100% on-device / local server, zero cloud audio).

Inspired by DDIA Tutor's narration pipeline:
- Auto-discovers installed Kokoro ONNX weights (`kokoro-v1.0.onnx` + `voices-v1.0.bin`) and a local
  Python runtime with `kokoro_onnx` (either the active interpreter or an explicitly configured /
  sibling local runtime), failing cleanly to `available=False` on hosts without local weights
  (such as lightweight cloud containers) so the browser falls back to smart local voices.
- Applies DDIA Tutor's studio audio mastering: active-speech RMS leveling (-19.5 dBFS), soft tanh
  peak limiter, and 5ms cosine edge fades to eliminate digital clicks and robotic harshness.
- Strictly enforces speech safety (length cap + zero unmasked phones, emails, or secret tokens)
  before synthesizing a single sample.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

MODEL_FILE = "kokoro-v1.0.onnx"
VOICES_FILE = "voices-v1.0.bin"
DEFAULT_VOICE = "af_heart"

VOICE_CATALOG: tuple[dict[str, Any], ...] = (
    {"id": "af_heart", "label": "ARIA · Heart (Warm)", "lang": "en-us", "speed": 0.98},
    {"id": "af_bella", "label": "Bella (Expressive)", "lang": "en-us", "speed": 0.97},
    {"id": "bf_emma", "label": "Emma (British)", "lang": "en-gb", "speed": 0.96},
    {"id": "bm_george", "label": "George (British)", "lang": "en-gb", "speed": 0.96},
    {"id": "am_michael", "label": "Michael (Clear)", "lang": "en-us", "speed": 0.97},
)
VOICE_BY_ID: dict[str, dict[str, Any]] = {v["id"]: v for v in VOICE_CATALOG}

MAX_SPEECH_CHARS = 800
_EMAIL_RE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)
_SECRET_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{16,}|bearer\s+[A-Za-z0-9._-]{16,}"
    r"|api[_-]?key\s*[:=]\s*\S+|password\s*[:=]\s*\S+)\b",
    re.I,
)
# Matches unmasked phone-like digit runs (10+ digits, optionally prefixed by +91 / spaces / dashes),
# while ignoring policy/claim/survey record IDs and masked ****1234 strings.
_RECORD_ID_RE = re.compile(r"\b(?:CL|SV|IN|LS-PC|LS-SELF|CU|ST|MG|PA)[A-Z0-9-]*\d+\b", re.I)
_PHONE_RE = re.compile(r"(?:\+?\d[\d\s-]{8,}\d)")


def check_speech_safety(text: str) -> tuple[bool, str]:
    """Mirror voice-core.mjs speechDecision() privacy & length guardrails on the server."""
    clean = " ".join((text or "").split()).strip()
    if not clean:
        return False, "empty"
    if len(clean) > MAX_SPEECH_CHARS:
        return False, "too_long"
    if _EMAIL_RE.search(clean):
        return False, "contains_email"
    if _SECRET_RE.search(clean):
        return False, "contains_secret"
    scrubbed = _RECORD_ID_RE.sub(" ", clean)
    for m in _PHONE_RE.finditer(scrubbed):
        digits = re.sub(r"\D", "", m.group(0))
        if len(digits) >= 10:
            return False, "contains_phone"
    return True, "ok"


# Persistent local worker script executed over private stdin/stdout JSON lines (never touches disk).
_WORKER_SCRIPT = r"""
import base64, io, json, sys, wave
from pathlib import Path
import numpy as np
from kokoro_onnx import Kokoro

TARGET_ACTIVE_RMS = 10 ** (-19.5 / 20)
ACTIVE_THRESHOLD = 10 ** (-45.0 / 20)
PEAK_KNEE = 10 ** (-2.0 / 20)
PEAK_CEILING = 10 ** (-0.5 / 20)
MAX_GAIN = 10 ** (5.0 / 20)
MIN_GAIN = 10 ** (-6.0 / 20)
FADE_SECONDS = 0.005

def master_audio(audio, sr=24000):
    if len(audio) == 0:
        return audio
    audio = np.asarray(audio, dtype=np.float32)
    peak = float(np.max(np.abs(audio)))
    if peak <= 1e-5:
        return audio
    active = audio[np.abs(audio) > ACTIVE_THRESHOLD]
    sample_set = active if len(active) >= 240 else audio
    rms = float(np.sqrt(np.mean(np.square(sample_set, dtype=np.float64))))
    if rms <= 1e-5:
        return audio
    gain = max(MIN_GAIN, min(MAX_GAIN, TARGET_ACTIVE_RMS / rms))
    out = audio * np.float32(gain)
    mag = np.abs(out)
    over = mag > PEAK_KNEE
    if np.any(over):
        headroom = PEAK_CEILING - PEAK_KNEE
        shaped = PEAK_KNEE + headroom * np.tanh((mag[over] - PEAK_KNEE) / headroom)
        out = out.copy()
        out[over] = np.sign(out[over]) * shaped
    fade_len = min(int(sr * FADE_SECONDS), len(out) // 4)
    if fade_len > 1:
        ramp = 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, fade_len, dtype=np.float32)))
        out = out.copy()
        out[:fade_len] *= ramp
        out[-fade_len:] *= ramp[::-1]
    return out

def to_wav_bytes(samples, sr):
    pcm = np.clip(samples, -1.0, 1.0)
    int16 = (pcm * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sr))
        wf.writeframes(int16.tobytes())
    return buf.getvalue()

models_dir = Path(sys.argv[1])
engine = Kokoro(str(models_dir / "kokoro-v1.0.onnx"), str(models_dir / "voices-v1.0.bin"))
# Prime ONNX graph once so user requests synthesize in ~0.8-1.2s
try:
    engine.create("Ready.", voice="af_heart", speed=0.98, lang="en-us")
except Exception:
    pass
sys.stdout.write(json.dumps({"ready": True}) + "\n")
sys.stdout.flush()

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        req = json.loads(line)
        text = str(req["text"])
        voice = str(req.get("voice") or "af_heart")
        lang = str(req.get("lang") or "en-us")
        speed = float(req.get("speed") or 0.98)
        if hasattr(engine, "create_timed"):
            samples, sr, _ = engine.create_timed(
                text, voice=voice, lang=lang, speed=speed, sentence_pause=0.20, clause_pause=0.07
            )
        else:
            samples, sr = engine.create(text, voice=voice, lang=lang, speed=speed)
        wav = to_wav_bytes(master_audio(samples, sr), sr)
        sys.stdout.write(json.dumps({"ok": True, "sr": int(sr), "wav_b64": base64.b64encode(wav).decode("ascii")}) + "\n")
    except Exception as exc:
        sys.stdout.write(json.dumps({"ok": False, "error": type(exc).__name__}) + "\n")
    sys.stdout.flush()
"""


def _find_models_dir() -> Path | None:
    if os.environ.get("ARIA_LOCAL_TTS", "1").strip().lower() in ("0", "false", "off", "no"):
        return None
    candidates: list[Path] = []
    env_dir = (os.environ.get("ARIA_KOKORO_MODELS_DIR") or "").strip()
    if env_dir:
        candidates.append(Path(env_dir).expanduser())
    home = Path.home()
    candidates.extend([
        home / "Library" / "Application Support" / "DDIA Tutor" / "Models" / "narration",
        home / "Workspace" / "Projects" / "DDIATutor" / ".build" / "narration-model",
    ])
    for d in candidates:
        if (d / MODEL_FILE).is_file() and (d / VOICES_FILE).is_file():
            return d
    return None


def _find_kokoro_python() -> str | None:
    candidates: list[str] = []
    env_py = (os.environ.get("ARIA_KOKORO_PYTHON") or "").strip()
    if env_py:
        candidates.append(str(Path(env_py).expanduser()))
    candidates.append(sys.executable)
    home = Path.home()
    candidates.extend([
        str(home / "Workspace" / "Projects" / "DDIATutor" / ".build" / "narration-runtime" / "bin" / "python"),
        "/Applications/DDIA Tutor.app/Contents/Resources/Runtime/python/bin/python3",
    ])
    seen: set[str] = set()
    for py in candidates:
        if not py or py in seen or not Path(py).is_file():
            continue
        seen.add(py)
        try:
            probe = subprocess.run(
                [py, "-c", "import kokoro_onnx, numpy"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=4.0,
                check=False,
            )
            if probe.returncode == 0:
                return py
        except Exception:
            continue
    return None


class LocalKokoroTts:
    """Warm, thread-safe local Kokoro-82M synthesizer with bounded in-memory LRU cache."""

    def __init__(self, models_dir: Path | None = None, python_bin: str | None = None, *, cache_size: int = 32):
        self._models_dir = models_dir
        self._python_bin = python_bin
        self._cache_size = cache_size
        self._cache: OrderedDict[str, bytes] = OrderedDict()
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._ready = False
        self._failed = False

    @classmethod
    def auto(cls) -> "LocalKokoroTts":
        if "PYTEST_CURRENT_TEST" in os.environ and os.environ.get("ARIA_LOCAL_TTS") != "1":
            return cls(None, None)
        models = _find_models_dir()
        py = _find_kokoro_python() if models else None
        inst = cls(models, py)
        if inst.available:
            # Warm the ONNX runtime asynchronously so the first voice turn is already fast.
            threading.Thread(target=inst._ensure_worker, name="aria-kokoro-warmup", daemon=True).start()
        return inst

    @property
    def available(self) -> bool:
        return bool(self._models_dir and self._python_bin and not self._failed)

    def status(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "ready": self._ready,
            "engine": "kokoro-onnx" if self.available else None,
            "default_voice": DEFAULT_VOICE,
            "voices": list(VOICE_CATALOG) if self.available else [],
        }

    def _ensure_worker(self) -> bool:
        with self._lock:
            if not self.available:
                return False
            if self._proc is not None and self._proc.poll() is None and self._ready:
                return True
            self._close_locked()
            try:
                proc = subprocess.Popen(
                    [str(self._python_bin), "-c", _WORKER_SCRIPT, str(self._models_dir)],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    bufsize=1,
                )
                ready_line = proc.stdout.readline() if proc.stdout else ""
                info = json.loads(ready_line) if ready_line.strip() else {}
                if proc.poll() is None and info.get("ready"):
                    self._proc = proc
                    self._ready = True
                    return True
                proc.kill()
            except Exception:
                self._failed = True
            return False

    def _close_locked(self) -> None:
        self._ready = False
        if self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=1.0)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None

    def synthesize(self, text: str, voice: str = DEFAULT_VOICE) -> bytes:
        ok, reason = check_speech_safety(text)
        if not ok:
            raise ValueError(f"speech_blocked:{reason}")
        if not self.available:
            raise RuntimeError("local_tts_unavailable")
        spec = VOICE_BY_ID.get(voice) or VOICE_BY_ID[DEFAULT_VOICE]
        clean = " ".join(text.split()).strip()
        key = hashlib.sha256(f"{spec['id']}\0{clean}".encode("utf-8")).hexdigest()

        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                self._cache.move_to_end(key)
                return cached

        if not self._ensure_worker():
            raise RuntimeError("local_tts_worker_failed")

        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                self._cache.move_to_end(key)
                return cached
            proc = self._proc
            if proc is None or proc.poll() is not None or not proc.stdin or not proc.stdout:
                raise RuntimeError("local_tts_worker_stopped")
            payload = {
                "text": clean,
                "voice": spec["id"],
                "lang": spec["lang"],
                "speed": spec["speed"],
            }
            proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            proc.stdin.flush()
            resp_line = proc.stdout.readline()
            if not resp_line:
                self._close_locked()
                raise RuntimeError("local_tts_worker_eof")
            resp = json.loads(resp_line)
            if not resp.get("ok") or not resp.get("wav_b64"):
                raise RuntimeError(f"local_tts_error:{resp.get('error', 'unknown')}")
            wav = base64.b64decode(resp["wav_b64"])
            self._cache[key] = wav
            self._cache.move_to_end(key)
            while len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
            return wav
