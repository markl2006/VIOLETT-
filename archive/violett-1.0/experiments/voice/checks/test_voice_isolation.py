"""
test_voice_isolation.py — Verifies Voice Isolation, Silero Neural VAD & Speaker Verification
"""

import os
import sys
import time
import json
import base64
import numpy as np
import soundfile as sf
import torch

from violett.speaker_verifier import SpeakerVerifier, VOICEPRINT_PATH
from violett.local_s2s_engine import get_silero_vad, get_whisper, LocalS2SSession


def test_silero_vad_noise_immunity():
    print("\n--- Test 1: Silero Neural VAD Noise Immunity ---")
    vad = get_silero_vad()

    # 1. Pure silence
    silence = torch.zeros(512, dtype=torch.float32)
    p_silence = vad(silence, 16000).item()
    print(f"Silence speech prob: {p_silence:.5f}")
    assert p_silence < 0.10, "Silence exceeded 0.10 threshold!"

    # 2. Simulated ambient noise (white noise + transients)
    noise = (torch.rand(512, dtype=torch.float32) - 0.5) * 0.15
    p_noise = vad(noise, 16000).item()
    print(f"Ambient noise speech prob: {p_noise:.5f}")
    assert p_noise < 0.35, "Ambient noise exceeded speech threshold!"

    # 3. Real speech sample (from experiments/voice/samples/lily_sample.wav)
    audio, sr = sf.read("experiments/voice/samples/lily_sample.wav")
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    if sr != 16000:
        from scipy.signal import resample_poly
        audio = resample_poly(audio, 16000, sr)

    speech_probs = []
    for i in range(0, min(len(audio) - 512, 16000 * 2), 512):
        chunk_t = torch.from_numpy(audio[i : i + 512].astype(np.float32))
        speech_probs.append(vad(chunk_t, 16000).item())

    max_p = max(speech_probs)
    speech_frame_ratio = sum(1 for p in speech_probs if p > 0.80) / len(speech_probs)
    print(f"Human speech max prob: {max_p:.5f}, frame ratio > 0.80: {speech_frame_ratio:.2f}")
    assert max_p > 0.95, f"Real speech peak fell below 0.95 ({max_p})!"
    assert speech_frame_ratio > 0.50, f"Speech frame ratio fell below 0.50 ({speech_frame_ratio})!"
    print("✓ Silero Neural VAD correctly distinguishes voice from noise!")


def test_speaker_verification_isolation():
    print("\n--- Test 2: Primary Speaker Verification (Mark Voice Isolation) ---")
    # Back up existing real voiceprint if present
    backup_data = None
    if os.path.exists(VOICEPRINT_PATH):
        backup_data = np.load(VOICEPRINT_PATH)

    sv = SpeakerVerifier.get_instance()

    # Load simulated primary user audio (Lily sample as simulated Mark voiceprint)
    audio_mark, sr = sf.read("experiments/voice/samples/lily_sample.wav")
    if audio_mark.ndim > 1: audio_mark = audio_mark.mean(axis=1)
    if sr != 16000:
        from scipy.signal import resample_poly
        audio_mark = resample_poly(audio_mark, 16000, sr)
    audio_mark = audio_mark.astype(np.float32)

    # Enroll Mark
    ok, msg = sv.enroll(audio_mark, 16000)
    assert ok, f"Enrollment failed: {msg}"
    assert sv.is_enrolled(), "Voiceprint not marked as enrolled!"
    print(f"Mark enrolled successfully. Voiceprint path: {VOICEPRINT_PATH.name}")

    # Load another sample from same speaker
    audio_mark2, sr = sf.read("experiments/voice/samples/lily_audition.wav")
    if audio_mark2.ndim > 1: audio_mark2 = audio_mark2.mean(axis=1)
    if sr != 16000:
        from scipy.signal import resample_poly
        audio_mark2 = resample_poly(audio_mark2, 16000, sr)
    audio_mark2 = audio_mark2.astype(np.float32)

    is_mark, sim_mark = sv.verify(audio_mark2, 16000)
    print(f"Primary speaker verification: match={is_mark}, similarity={sim_mark:.4f} (threshold={sv.threshold})")
    assert is_mark, f"Primary speaker should match! similarity={sim_mark}"

    # Load secondary / background talker (Zara sample)
    audio_secondary, sr = sf.read("experiments/voice/samples/zara_sample.wav")
    if audio_secondary.ndim > 1: audio_secondary = audio_secondary.mean(axis=1)
    if sr != 16000:
        from scipy.signal import resample_poly
        audio_secondary = resample_poly(audio_secondary, 16000, sr)
    audio_secondary = audio_secondary.astype(np.float32)

    is_secondary, sim_secondary = sv.verify(audio_secondary, 16000)
    print(f"Secondary background talker: match={is_secondary}, similarity={sim_secondary:.4f}")
    assert not is_secondary, f"Secondary talker should be REJECTED! similarity={sim_secondary}"
    print("✓ Speaker verification isolates primary speaker and rejects background chatter!")

    # Clean up test voiceprint or restore backup
    sv.reset_voiceprint()
    if backup_data is not None:
        np.save(VOICEPRINT_PATH, backup_data)
        sv._voiceprint = backup_data
        print("✓ Restored Mark's original enrolled voiceprint.")
    else:
        print("✓ Reset voiceprint returns to standby mode.")


def test_whisper_hallucination_gate():
    print("\n--- Test 3: Whisper Hallucination Filter Gate ---")
    whisper = get_whisper()
    # Feed 1.5s of low amplitude noise
    noise_audio = (np.random.randn(24000) * 0.005).astype(np.float32)
    segments, info = whisper.transcribe(
        noise_audio,
        beam_size=1,
        condition_on_previous_text=False,
        no_speech_threshold=0.6,
        log_prob_threshold=-1.0,
    )
    text = " ".join(s.text for s in segments).strip()
    no_speech = getattr(info, "no_speech_prob", 0.0)
    print(f"Noise transcription result: '{text}', no_speech_prob={no_speech:.3f}")
    # Verify that either text is empty or no_speech_prob is high
    norm_lower = text.lower().strip()
    norm_clean = "".join(c for c in norm_lower if c.isalnum() or c.isspace()).strip()
    HALLUCINATION_BLACKLIST = {
        "you", "thank you", "thank you very much",
        "thanks for watching", "bye", "goodbye", "okay", "so",
        "subtitles by", "translated by", "mbc", "amaraorg",
        "silence", "music", "",
    }
    is_blocked = (
        not text
        or no_speech > 0.50
        or norm_clean in HALLUCINATION_BLACKLIST
        or len(norm_clean) < 2
    )
    print(f"Hallucination gate test passed? {is_blocked}")
    assert is_blocked, f"Expected hallucination to be blocked! Got: '{text}'"
    print("✓ Whisper hallucination gate blocks noise hallucinations.")


if __name__ == "__main__":
    test_silero_vad_noise_immunity()
    test_speaker_verification_isolation()
    test_whisper_hallucination_gate()
    print("\n" + "=" * 60)
    print("✨ ALL VOICE ISOLATION & NOISE REJECTION TESTS PASSED!")
    print("=" * 60)
