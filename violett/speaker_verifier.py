"""
speaker_verifier.py — Neural Primary Speaker Isolation for VIOLETT.

Uses a Resemblyzer VoiceEncoder (GE2E LSTM network) running on CUDA
to extract 256-dimensional L2-normalized voice embeddings.
Compares incoming speech turns against the enrolled voiceprint (Mark)
using cosine similarity. In crowded environments or noisy rooms with
secondary talkers, background voices are rejected (similarity < threshold)
preventing false triggers and preserving conversational privacy.
"""

import os
import logging
import numpy as np
import torch
from typing import Tuple, Optional
from violett.paths import MODELS_DIR

logger = logging.getLogger("violett.speaker_verifier")

VOICEPRINT_PATH = MODELS_DIR / "mark_voiceprint.npy"
DEFAULT_THRESHOLD = 0.55  # Cosine similarity threshold for primary speaker match


class SpeakerVerifier:
    _instance: Optional["SpeakerVerifier"] = None

    def __init__(self, device: Optional[str] = None):
        if device is None:
            self.device = "cuda" if torch.cuda.is_available() else "cpu"
        else:
            self.device = device

        self._encoder = None
        self._voiceprint: Optional[np.ndarray] = None
        self.threshold = float(os.getenv("VIOLETT_SPEAKER_THRESHOLD", DEFAULT_THRESHOLD))
        self.enabled = os.getenv("VIOLETT_SPEAKER_ISOLATION", "true").lower() in ("true", "1", "yes")
        self._load_voiceprint()

    @classmethod
    def get_instance(cls) -> "SpeakerVerifier":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def release_gpu_encoder(cls) -> None:
        """Drop the resident GPU encoder while retaining enrollment and speaker settings."""
        verifier = cls._instance
        if verifier is not None and verifier._encoder is not None and torch.device(verifier.device).type == "cuda":
            verifier._encoder = None

    @property
    def encoder(self):
        if self._encoder is None:
            from resemblyzer import VoiceEncoder
            logger.info(f"Loading VoiceEncoder on {self.device}...")
            self._encoder = VoiceEncoder(device=self.device)
            logger.info("VoiceEncoder loaded successfully.")
        return self._encoder

    def _load_voiceprint(self):
        if VOICEPRINT_PATH.exists():
            try:
                self._voiceprint = np.load(str(VOICEPRINT_PATH))
                norm = float(np.linalg.norm(self._voiceprint))
                if norm > 1e-6:
                    self._voiceprint /= norm
                logger.info(f"Loaded enrolled voiceprint from {VOICEPRINT_PATH} (dim: {self._voiceprint.shape})")
            except Exception as e:
                logger.error(f"Failed to load voiceprint: {e}")
                self._voiceprint = None
        else:
            logger.info(f"No enrolled voiceprint found at {VOICEPRINT_PATH}. Voice isolation in open/standby mode.")

    def is_enrolled(self) -> bool:
        return self._voiceprint is not None

    def enroll(self, audio_float32: np.ndarray, sample_rate: int = 16000) -> Tuple[bool, str]:
        """
        Enrolls Mark's voiceprint from 16kHz float32 audio.
        Requires at least 0.8 seconds of clean speech.
        """
        if len(audio_float32) < int(sample_rate * 0.8):
            return False, "Audio too short (require at least 0.8s of clean speech)."

        try:
            emb = self.encoder.embed_utterance(audio_float32)
            norm = float(np.linalg.norm(emb))
            if norm > 1e-6:
                emb = emb / norm
            VOICEPRINT_PATH.parent.mkdir(parents=True, exist_ok=True)
            np.save(str(VOICEPRINT_PATH), emb)
            self._voiceprint = emb
            logger.info(f"Successfully enrolled voiceprint to {VOICEPRINT_PATH}")
            return True, "Voiceprint enrolled successfully."
        except Exception as e:
            logger.error(f"Enrollment error: {e}")
            return False, str(e)

    def append_enrollment(self, audio_float32: np.ndarray, sample_rate: int = 16000) -> Tuple[bool, str]:
        """
        Updates Mark's voiceprint centroid with an additional confirmed utterance.
        """
        if len(audio_float32) < int(sample_rate * 0.8):
            return False, "Audio too short."

        try:
            new_emb = self.encoder.embed_utterance(audio_float32)
            norm = float(np.linalg.norm(new_emb))
            if norm > 1e-6:
                new_emb = new_emb / norm
            if self._voiceprint is not None:
                updated = 0.80 * self._voiceprint + 0.20 * new_emb
                up_norm = float(np.linalg.norm(updated))
                if up_norm > 1e-6:
                    updated /= up_norm
                self._voiceprint = updated
            else:
                self._voiceprint = new_emb
            np.save(str(VOICEPRINT_PATH), self._voiceprint)
            return True, "Voiceprint updated."
        except Exception as e:
            return False, str(e)

    def reset_voiceprint(self):
        self._voiceprint = None
        if VOICEPRINT_PATH.exists():
            try:
                VOICEPRINT_PATH.unlink()
                logger.info("Deleted enrolled voiceprint.")
            except Exception as e:
                logger.error(f"Error removing voiceprint: {e}")

    def verify(self, audio_float32: np.ndarray, sample_rate: int = 16000, threshold: Optional[float] = None) -> Tuple[bool, float]:
        """
        Verifies whether the speech segment belongs to Mark.
        Returns (is_verified, cosine_similarity).
        If no voiceprint is enrolled or isolation is disabled, returns (True, 1.0).
        """
        if not self.enabled or self._voiceprint is None:
            return True, 1.0

        if len(audio_float32) < int(sample_rate * 0.4):
            # Short monosyllabic utterance ("yes", "no"), give benefit of doubt if enrolled
            return True, 0.70

        try:
            emb = self.encoder.embed_utterance(audio_float32)
            norm = float(np.linalg.norm(emb))
            if norm > 1e-6:
                emb = emb / norm
            similarity = float(np.dot(self._voiceprint, emb))
            th = threshold if threshold is not None else self.threshold
            is_match = similarity >= th
            return is_match, similarity
        except Exception as e:
            logger.error(f"Speaker verification error: {e}")
            return True, 0.50
