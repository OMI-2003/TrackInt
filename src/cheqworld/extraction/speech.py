"""Speech-to-text for voice notes and the sound of videos (approved by Omar 16 Nov 2026).

Model: OpenAI Whisper large-v3-turbo, CTranslate2 conversion
`deepdml/faster-whisper-large-v3-turbo-ct2` (MIT, rev 4df90f7), run with faster-whisper on the
CPU (int8) from Local-Tools/models/faster-whisper-large-v3-turbo; nothing is downloaded here.
Chosen 16 Nov 2026 over small / medium / large-v3 on Hindi + English voice notes
(docs/MODELS.md): Hindi 11% letters wrong, English 3%, about 8 s per note.

- Language is chosen between Hindi and English only (Whisper sometimes writes Hindi in Urdu
  script); Urdu probability counts towards Hindi.
- Only the first STT_MAX_SECONDS of a recording are transcribed.
- The transcript is labelled machine transcription; low-confidence transcripts are shown to
  moderators but not used by the rules. The original audio/video is always kept.
"""

import logging
import math
import threading
from pathlib import Path
from typing import Any

from cheqworld.config import Settings
from cheqworld.schemas.records import ExtractionResult

log = logging.getLogger(__name__)

METHOD = "stt_whisper"
MODEL_NAME = "openai/whisper-large-v3-turbo (deepdml ct2 @4df90f7)"
SAMPLE_RATE = 16_000
_lock = threading.Lock()
_cache: dict[str, Any] = {}


def decode_audio(path: Path, max_seconds: float) -> "Any":
    """Audio track -> mono 16 kHz float32 (PyAV; works for voice notes and videos)."""
    import av
    import numpy as np

    limit = int(max_seconds * SAMPLE_RATE)
    chunks, total = [], 0
    with av.open(str(path), mode="r") as container:
        if not container.streams.audio:
            raise ValueError("no audio track")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
        for frame in container.decode(audio=0):
            for out in resampler.resample(frame):
                data = out.to_ndarray().reshape(-1)
                chunks.append(data)
                total += len(data)
            if total >= limit:
                break
        else:
            chunks += [o.to_ndarray().reshape(-1) for o in resampler.resample(None)]
    if not chunks:
        raise ValueError("empty audio")
    return (np.concatenate(chunks)[:limit].astype(np.float32) / 32768.0), total > limit


def _model(settings: Settings):
    key = str(settings.stt_model_path)
    if key not in _cache:
        from faster_whisper import WhisperModel

        _cache[key] = WhisperModel(key, device="cpu", compute_type="int8",
                                   cpu_threads=settings.stt_threads)
        log.info("Speech-to-text model loaded: %s", MODEL_NAME)
    return _cache[key]


def word_list(settings: Settings, language: str) -> str | None:
    """Hazard and place words for Whisper in this language, or None (file missing or broken:
    transcribed as before)."""
    try:
        import yaml

        words = yaml.safe_load((settings.config_dir / "speech_words.yaml").read_text("utf-8"))
        return str(words.get(language) or "").strip() or None
    except Exception:  # noqa: BLE001 - a word list must never stop a transcription
        log.warning("speech_words.yaml could not be read; transcribing without a word list")
        return None


def copied_word_list(text: str, words: str | None, run: int = 4) -> bool:
    """True when the transcript repeats `run` items of the word list in a row (Whisper copying
    its prompt on silent or noisy audio; review 15 Dec 2026)."""
    import re

    if not words:
        return False
    items = [w.strip().lower() for w in words.split(",") if w.strip()]
    low = text.lower()
    for k in range(len(items) - run + 1):
        if re.search(r"[\s,.;।-]*".join(map(re.escape, items[k:k + run])), low):
            return True
    return False


def transcribe(path: Path, settings: Settings) -> ExtractionResult:
    try:
        audio, cut = decode_audio(path, settings.stt_max_seconds)
    except Exception as exc:  # noqa: BLE001 - unreadable/odd files must not stop the worker
        return ExtractionResult(status="failed", method=METHOD,
                                message=f"Could not read the audio ({exc.__class__.__name__}: "
                                        f"{str(exc)[:80]}).")
    try:
        model = _model(settings)
        with _lock:  # one transcription at a time: the model is shared and CPU-heavy
            _, _, probs = model.detect_language(audio)
            p = dict(probs)
            language = "hi" if p.get("hi", 0) + p.get("ur", 0) >= p.get("en", 0) else "en"
            # Hazard and place words first (config/speech_words.yaml, 15 Dec 2026).
            prompt_words = word_list(settings, language)
            segments, _ = model.transcribe(audio, language=language, beam_size=5,
                                           vad_filter=True, initial_prompt=prompt_words)
            segments = list(segments)
    except Exception as exc:  # noqa: BLE001 - a broken model must not stop the worker
        log.exception("Speech-to-text failed")
        return ExtractionResult(status="failed", method=METHOD,
                                message=f"Speech-to-text failed ({exc.__class__.__name__}).")
    text = " ".join(s.text.strip() for s in segments).strip()
    if not text:
        return ExtractionResult(status="ok", method=METHOD, text="", confidence=None,
                                message="No speech found in the recording.")
    words = sum(len(s.text.split()) for s in segments) or 1
    confidence = round(math.exp(sum(s.avg_logprob * len(s.text.split()) for s in segments)
                                / words), 3)
    lang_name = {"hi": "Hindi", "en": "English"}[language]
    note = f" Only the first {settings.stt_max_seconds:.0f} s were transcribed." if cut else ""
    if copied_word_list(text, prompt_words):
        return ExtractionResult(status="low_confidence", method=METHOD, text=text,
                                confidence=confidence,
                                message="The transcript repeats the hazard word list Whisper "
                                        "was given (often on silent or noisy audio): shown to "
                                        "moderators, not used by the rules. Listen to the "
                                        f"original.{note}")
    if confidence < settings.stt_min_confidence:
        return ExtractionResult(status="low_confidence", method=METHOD, text=text,
                                confidence=confidence,
                                message=f"Machine transcription ({lang_name}) with low "
                                        f"confidence: shown to moderators, not used by the "
                                        f"rules. Listen to the original.{note}")
    return ExtractionResult(status="ok", method=METHOD, text=text, confidence=confidence,
                            message=f"Machine transcription ({lang_name}); spelling of names "
                                    f"may be wrong. Listen to the original.{note}")
