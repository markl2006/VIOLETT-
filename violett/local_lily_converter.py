"""Direct Kokoro synthesis for Violett's local voice, in 24 kHz mono PCM."""

import asyncio
import math
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from fractions import Fraction
import numpy as np
import onnxruntime as ort
from scipy.signal import lfilter, resample_poly
from typing import Tuple
from kokoro_onnx import Kokoro

from violett.paths import MODELS_DIR

_LILY_ENGINE = None
_LILY_ENGINE_LOCK = threading.Lock()
_VOICE_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="violett-voice")
DEFAULT_LOCAL_VOICE = "Lily (5080 Local)"
DEFAULT_LOCAL_SPEED = 1.25
DEFAULT_PITCH = 2.0
HEART_NICOLE_VOICE = "heart_nicole"
KOKORO_VOICE = HEART_NICOLE_VOICE
VIOLETT_EXPANSION = "Voices in our lives echo through time"
KOKORO_VOICES = frozenset(("af_bella", "af_heart", "af_nicole", "af_sky", "af_sarah", HEART_NICOLE_VOICE))
_SENTENCE_END = re.compile(r'(?<!\.)\.(?!\.)[!?]*?(?=\s|$)|[!?]+(?=\s|$)')
_ELLIPSIS = re.compile(r"(?:…+|\.(?:\s*\.){2,})")
_CALTECH = re.compile(r"\bcal[- ]?tech\b", re.I)
_PROFESSOR_TITLE = re.compile(r"\bprof\.(?=\s+[^\W\d_])", re.I)
_MOTTO = re.compile(r"\bvoices[,\s]+in[,\s]+our[,\s]+lives[,\s]+echo[,\s]+through[,\s]+time\b", re.I)
_ABBREVIATIONS = ("e.g.", "i.e.", "dr.", "mr.", "ms.", "vs.", "etc.", "prof.")
_REASSURING_ENDING = re.compile(r"""\b(?:together|right here)[.!?…"”']*$""", re.I)
_OPEN_INVITATION = re.compile(r"what(?:['’]s| is) on your mind(?:, Mark)?\?", re.I)
_DIRECT_GREETING = re.compile(r"(?:hi|hey|hello),? Mark[.!]?", re.I)
_TRAILING_ADDRESS = re.compile(r",\s+(Mark[.!?]?)$", re.I)
_CELEBRATION = re.compile(
    r"^(?:congratulations\b|(?:nice|great) (?:work|job)\b|you did it\b|"
    r"(?:that['’]s|that is) (?:great news|wonderful news|exciting)\b)",
    re.I,
)
_SHARED_WIN = re.compile(
    r"\b(?:i (?:got the job|passed (?:my|the) (?:test|exam)|won|got accepted)|we (?:won|did it)|"
    r"(?:i|we) finally (?:did it|finished|got (?:it|this) working)|i have good news)\b", re.I
)
_SHARED_SETBACK = re.compile(
    r"\b(?:i (?:failed|lost my job|feel (?:stuck|overwhelmed|frustrated))|"
    r"(?:rough|hard|long) day|(?:i'm|i’m|i am) (?:stuck|overwhelmed|frustrated))\b", re.I
)


def conversation_delivery(user_text: str) -> str:
    """Use clear cues from the current turn to choose a delivery."""
    win = bool(_SHARED_WIN.search(user_text))
    setback = bool(_SHARED_SETBACK.search(user_text))
    if win == setback:
        return "neutral"
    return "upbeat" if win else "supportive"
_GENTLE_LANDING = re.compile(r"""\b(?:together|right here|one step at a time)[.…"”']*$""", re.I)
_PRIMARY_STRESS = "\u02c8"
_SECONDARY_STRESS = "\u02cc"


def spoken_sentences(text: str):
    """Yield complete sentences and the position after each sentence."""
    start = 0
    for boundary in _SENTENCE_END.finditer(text):
        end = boundary.end()
        sentence = text[start:end].strip()
        if sentence.lower().endswith(_ABBREVIATIONS):
            continue
        if end == len(text) and re.search(r"\d\.$", sentence):
            continue
        start = end
        if sentence:
            yield sentence, end


def heart_nicole_cadence(text: str, sentence_index: int, delivery: str = "neutral") -> tuple[float, int]:
    """Keep a quick opening, then give short thoughts more room."""
    if _MOTTO.search(text):
        return 1.0, 185
    if _DIRECT_GREETING.fullmatch(text):
        return 0.97, 175
    if delivery != "supportive" and _CELEBRATION.search(text):
        return 1.06, 155
    if sentence_index == 0:
        return 1.0, 235
    if text.endswith("?"):
        return 0.97, 210
    words = len(text.split())
    if words <= 4:
        return 0.93, 150
    if words >= 7:
        return 1.04, 170
    return 1.0, 180


def _soften_lead_in(phonemes: str) -> str:
    """Let the last stressed word carry the reassurance."""
    words = phonemes.split(" ")
    if len(words) < 2 or _PRIMARY_STRESS not in words[-1]:
        return phonemes
    for index in range(max(0, len(words) - 4), len(words) - 1):
        words[index] = words[index].replace(_PRIMARY_STRESS, _SECONDARY_STRESS)
    return " ".join(words)


def _soften_ending(audio: np.ndarray, sample_rate: int) -> None:
    """Ease the last voiced part of a reassuring statement down by 3.5 dB."""
    frame = max(1, sample_rate // 100)
    usable = len(audio) // frame * frame
    if not usable:
        return
    rms = np.sqrt(np.mean(audio[:usable].reshape(-1, frame) ** 2, axis=1))
    voiced = np.flatnonzero(rms > rms.max() * 0.035)
    if not voiced.size:
        return
    end = (voiced[-1] + 1) * frame
    start = max(0, end - int(sample_rate * 0.36))
    ramp = 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, end - start))
    audio[start:end] *= 10 ** (-3.5 * ramp / 20)
    audio[end:] *= 10 ** (-3.5 / 20)


def voice_tuning(voice: str, pitch: float | str) -> tuple[str, float]:
    if not isinstance(voice, str) or voice not in KOKORO_VOICES:
        voice = KOKORO_VOICE
    try:
        pitch = float(pitch)
    except (TypeError, ValueError):
        pitch = DEFAULT_PITCH
    if not math.isfinite(pitch):
        pitch = DEFAULT_PITCH
    return voice, max(-3.0, min(4.0, pitch))

_PAST_TIME = re.compile(
    r"\b(?:yesterday|last (?:night|week|month|year)|\w+ ago|earlier today)\b(?!['’]s\b)", re.I
)
_PRESENT_TIME = re.compile(r"\b(?:every|each) (?:day|morning|night|week)\b", re.I)
_BASE_FORM = re.compile(
    r"\b(?:to|will|shall|would|should|could|can|may|might|must|do|did|don't|didn't|"
    r"let me|i'll|you'll|he'll|she'll|we'll|they'll)\s+(?:(?:not|never|just|only|always)\s+)*$",
    re.I,
)


def _speech_text(text: str) -> str:
    """Give the phonemizer clearer compounds, pauses and tense cues."""
    text = re.sub(r"(?im)^\s*(?:sources?|dashboard|links?)\s*:\s*(?=https?://)", "", text)
    text = re.sub(r"https?://[^\s<>\"”]+", "", text, flags=re.I).strip()
    text = _ELLIPSIS.sub(
        lambda mark: "," if text[:mark.start()].strip() and text[mark.end():].strip() else "",
        text,
    ).strip()
    if not any(character.isalnum() for character in text):
        return ""
    # Speak a closing name as part of an ongoing thought instead of taking
    # the full comma pause. Short greetings keep their own cadence.
    if len(text.split()) > 4:
        text = _TRAILING_ADDRESS.sub(r" \1", text)
    text = re.sub(r"\bviolett\b", "Violet", text, flags=re.I)
    text = _PROFESSOR_TITLE.sub("Professor", text)
    text = _MOTTO.sub(VIOLETT_EXPANSION, text)
    text = re.sub(r"\bcountryside\b", "country-side", text, flags=re.I)
    text = re.sub(r"\s*[—–]\s*", ", ", text)
    clauses = re.split(r"([,;.!?]+)", text)
    for index in range(0, len(clauses), 2):
        clause = clauses[index]
        reads = list(re.finditer(r"\bread\b", clause, flags=re.I))
        # Preserve the tokenizer's judgement for mixed or ambiguous contexts.
        leading_time = index >= 2 and _PAST_TIME.fullmatch(clauses[index - 2].strip())
        if len(reads) != 1 or not (_PAST_TIME.search(clause) or leading_time) or _PRESENT_TIME.search(clause):
            continue
        word = reads[0]
        before = clause[:word.start()]
        if before.strip() and not _BASE_FORM.search(before.replace("’", "'")):
            clauses[index] = before + "red" + clause[word.end():]
    return "".join(clauses)


class LocalLilyEngine:
    def __init__(self):
        # Initialize Kokoro ONNX StyleTTS2 session with 8 threads
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 8
        onnx_path = os.path.join(MODELS_DIR, "kokoro", "kokoro-v1.0.onnx")
        bin_path = os.path.join(MODELS_DIR, "kokoro", "voices-v1.0.bin")
        sess = ort.InferenceSession(onnx_path, sess_options=opts, providers=["CPUExecutionProvider"])
        self.kokoro = Kokoro.from_session(sess, bin_path)

        self.heart_nicole_style = (
            np.float32(0.60) * self.kokoro.get_voice_style("af_heart")
            + np.float32(0.40) * self.kokoro.get_voice_style("af_nicole")
        )
        self._synthesis_lock = threading.Lock()

        # Pre-warm Kokoro / espeak so the first user turn has zero initialization penalty
        try:
            self.synthesize("Hello, I'm Violett.")
        except Exception:
            pass

    def synthesize(
        self,
        text: str,
        speed: float = DEFAULT_LOCAL_SPEED,
        profile: str = "default",
        pause_ms: int = 0,
        *,
        voice: str = KOKORO_VOICE,
        pitch: float = DEFAULT_PITCH,
    ) -> Tuple[bytes, int]:
        """Synthesize at the requested pace and soften waveform boundaries."""
        clean_text = text.strip()
        if not clean_text:
            return b"", 24000

        # Strip asterisks, stage directions, markdown artifacts
        clean_text = re.sub(r"\*[^*]*\*", "", clean_text).strip()
        clean_text = re.sub(r"[#*_~`]", "", clean_text).strip()
        clean_text = _speech_text(clean_text)
        if not clean_text:
            return b"", 24000

        voice, pitch = voice_tuning(voice, pitch)
        ratio = Fraction(2 ** (pitch / 12)).limit_denominator(128)
        # Compensate for the resampling rate before synthesis so pace remains
        # independently adjustable when the waveform is shifted in pitch.
        kokoro_speed = min(2.0, max(0.5, speed / float(ratio)))
        style = self.heart_nicole_style if voice == HEART_NICOLE_VOICE else voice
        gentle_landing = voice == HEART_NICOLE_VOICE and bool(_GENTLE_LANDING.search(clean_text))

        # Generate pure 24kHz audio directly via StyleTTS2 neural network
        with self._synthesis_lock:
            is_phonemes = False
            has_caltech = bool(_CALTECH.search(clean_text))
            has_motto = bool(_MOTTO.search(clean_text))
            if has_caltech:
                clean_text = _CALTECH.sub("Cal-tech", clean_text)
            if voice == HEART_NICOLE_VOICE:
                if _OPEN_INVITATION.fullmatch(clean_text):
                    first, separator, rest = self.kokoro.tokenizer.phonemize(clean_text).partition(" ")
                    clean_text = first.replace(_SECONDARY_STRESS, _PRIMARY_STRESS, 1) + separator + rest
                    is_phonemes = True
                elif _DIRECT_GREETING.fullmatch(clean_text):
                    greeting, separator, name = self.kokoro.tokenizer.phonemize(clean_text).rpartition(" ")
                    clean_text = greeting + separator + name.replace(_PRIMARY_STRESS, _SECONDARY_STRESS)
                    is_phonemes = True
                elif _REASSURING_ENDING.search(clean_text):
                    clean_text = _soften_lead_in(self.kokoro.tokenizer.phonemize(clean_text))
                    is_phonemes = True
            if has_caltech or has_motto:
                if not is_phonemes:
                    clean_text = self.kokoro.tokenizer.phonemize(clean_text)
                is_phonemes = True
                if has_caltech:
                    clean_text = clean_text.replace("kˈæltˈɛk", "kˈæltˌɛk")
                if has_motto:
                    clean_text = clean_text.replace("lˈaɪvz ˈɛkoʊ θɹuː tˈaɪm", "lˌaɪvz ˌɛkoʊ θɹuː tˈaɪm")
            audio_np, sr = self.kokoro.create(
                clean_text, voice=style,
                speed=kokoro_speed, lang="en-us", is_phonemes=is_phonemes,
            )

        if len(audio_np) == 0:
            return b"", 24000
        if ratio != 1:
            audio_np = resample_poly(audio_np, ratio.denominator, ratio.numerator)

        # Blend in a gentle treble roll-off to soften sharp consonants while
        # preserving their attack and intelligibility at the faster pace.
        is_blend = voice == HEART_NICOLE_VOICE
        cutoff, mix, gain = (4200, 0.36, 0.84) if is_blend else (4800, 0.28, 0.88)
        coefficient = np.float32(np.exp(-2 * np.pi * cutoff / sr))
        softened = lfilter([np.float32(1) - coefficient], [np.float32(1), -coefficient], audio_np)
        audio_np = np.float32(gain) * (
            np.float32(1 - mix) * audio_np + np.float32(mix) * softened
        )

        # 1. First syllable protection: smooth 4ms raised-cosine ramp-in from exact 0.0
        # Completely eliminates any DC onset click or attack transient pop
        fade_in_len = min(len(audio_np) // 4, int(0.004 * sr))
        if fade_in_len > 0:
            fade_in = 0.5 * (1.0 - np.cos(np.linspace(0, np.pi, fade_in_len)))
            audio_np[:fade_in_len] *= fade_in

        # 2. Last syllable protection: smooth 8ms raised-cosine ramp-out to exact 0.0
        # Preserves natural room acoustic decay without ever abruptly cutting off consonants
        fade_out_len = min(len(audio_np) // 4, int(0.008 * sr))
        if fade_out_len > 0:
            fade_out = 0.5 * (1.0 + np.cos(np.linspace(0, np.pi, fade_out_len)))
            audio_np[-fade_out_len:] *= fade_out

        # Keep headroom without boosting quiet phrases and their residual noise.
        peak = float(np.max(np.abs(audio_np)))
        mastered = audio_np * (0.90 / peak) if peak > 0.90 else audio_np
        if gentle_landing:
            _soften_ending(mastered, sr)

        # 4. Natural breath pause between sentences (audiobook cadence)
        if pause_ms > 0:
            pause_samples = int(pause_ms * sr / 1000)
            pause_buf = np.zeros(pause_samples, dtype=np.float32)
            mastered = np.concatenate([mastered, pause_buf])

        pcm_16bit = (mastered * 32767.0).astype(np.int16).tobytes()
        return pcm_16bit, sr


def get_lily_engine() -> LocalLilyEngine:
    global _LILY_ENGINE
    with _LILY_ENGINE_LOCK:
        if _LILY_ENGINE is None:
            _LILY_ENGINE = LocalLilyEngine()
        return _LILY_ENGINE


async def synthesize_local_voice(
    text: str, *, speed: float = DEFAULT_LOCAL_SPEED, pause_ms: int = 0,
    voice: str = KOKORO_VOICE, pitch: float = DEFAULT_PITCH, sentence_index: int | None = None,
    delivery: str = "neutral",
) -> Tuple[bytes, int]:
    """Keep Kokoro and its thread-local phonemizer off the audio event loop."""
    loop = asyncio.get_running_loop()
    if voice == HEART_NICOLE_VOICE and sentence_index is not None:
        pace_factor, sentence_pause = heart_nicole_cadence(text, sentence_index, delivery)
        speed *= pace_factor
        if _DIRECT_GREETING.fullmatch(text):
            pitch += 0.5
        elif delivery != "supportive" and _CELEBRATION.search(text):
            pitch += 0.75
        elif sentence_index < 2 and delivery == "supportive":
            speed *= 0.94
            pitch -= 0.55
        elif sentence_index < 2 and delivery == "upbeat" and not text.endswith("?"):
            speed *= 1.03
            pitch += 0.6
        if pause_ms:
            pause_ms = sentence_pause
    return await loop.run_in_executor(
        _VOICE_EXECUTOR, partial(_synthesize_local_voice, text, speed, pause_ms, voice, pitch)
    )


def _synthesize_local_voice(
    text: str, speed: float, pause_ms: int, voice: str, pitch: float,
) -> Tuple[bytes, int]:
    return get_lily_engine().synthesize(text, speed=speed, pause_ms=pause_ms, voice=voice, pitch=pitch)
