"""
local_f5_tts.py - High-Performance Local Zero-Shot Voice Cloning for VIOLETT
Runs F5-TTS natively on NVIDIA GeForce RTX 5080 (Blackwell sm_120) with CUDA 12.8.
Clones Lily (Cartesia) 100% offline with zero cloud API dependencies.
"""

import os
import sys
import time
import logging
from typing import Generator, Optional
import numpy as np

# Configure logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("LocalF5TTS")

# Safe monkey-patch for torchaudio to use soundfile instead of requiring torchcodec DLLs
try:
    import soundfile as sf
    import torch
    import torchaudio

    # Disable cuDNN convolution backend to prevent Windows DLL version collisions with Faster-Whisper/ONNX
    if hasattr(torch, "backends") and hasattr(torch.backends, "cudnn"):
        torch.backends.cudnn.enabled = False

    def _soundfile_load(uri, *args, **kwargs):
        data, sr = sf.read(uri, dtype="float32")
        if data.ndim == 1:
            tensor = torch.from_numpy(data).unsqueeze(0)
        else:
            tensor = torch.from_numpy(data.T)
        return tensor, sr

    torchaudio.load = _soundfile_load
except Exception as e:
    logger.warning(f"Could not monkey-patch torchaudio.load: {e}")

# Base reference audio and transcript
from violett.paths import VOICE_SAMPLES_DIR

DEFAULT_REF_WAV = str(VOICE_SAMPLES_DIR / "lily_ref_10s.wav")
DEFAULT_REF_TEXT = "Hey Mark, I am Lily, your executive AI assistant right here on your RTX 5080."
TARGET_SAMPLE_RATE = 24000
CHUNK_BYTES = 2400  # 1200 int16 samples = 50ms chunks at 24kHz


class LocalF5TTSEngine:
    _instance: Optional["LocalF5TTSEngine"] = None

    @classmethod
    def get_instance(cls) -> "LocalF5TTSEngine":
        if cls._instance is None:
            cls._instance = LocalF5TTSEngine()
        return cls._instance

    def __init__(
        self,
        ref_wav: str = DEFAULT_REF_WAV,
        ref_text: str = DEFAULT_REF_TEXT,
        device: str = "cuda" if torch.cuda.is_available() else "cpu",
    ):
        self.ref_wav = ref_wav
        self.ref_text = ref_text
        self.device = device
        self._f5 = None
        self._initialized = False

    def initialize(self):
        """Warm up and load the F5-TTS model onto GPU."""
        if self._initialized:
            return

        t0 = time.time()
        logger.info(f"Loading F5-TTS model onto {self.device}...")
        from f5_tts.api import F5TTS

        self._f5 = F5TTS(device=self.device)

        # Pre-warm with a tiny generation to compile CUDA kernels and cache reference embedding
        if os.path.exists(self.ref_wav):
            logger.info("Warming up F5-TTS with reference voice cache...")
            try:
                _ = self._f5.infer(
                    ref_file=self.ref_wav,
                    ref_text=self.ref_text,
                    gen_text="Ready.",
                    nfe_step=8,
                )
            except Exception as e:
                logger.warning(f"Warmup inference warning: {e}")

        self._initialized = True
        logger.info(f"F5-TTS engine ready in {time.time() - t0:.2f}s on {self.device}.")

    def synthesize_to_pcm(
        self,
        text: str,
        nfe_step: int = 16,
        speed: float = 1.0,
    ) -> bytes:
        """
        Synthesize text into raw 24kHz 16-bit PCM bytes.
        """
        if not self._initialized:
            self.initialize()

        cleaned_text = text.strip()
        if not cleaned_text:
            return b""

        # Run inference
        wav, sr, _ = self._f5.infer(
            ref_file=self.ref_wav,
            ref_text=self.ref_text,
            gen_text=cleaned_text,
            nfe_step=nfe_step,
            speed=speed,
        )

        # Convert float32 array (-1.0 to 1.0) to int16 PCM
        audio_norm = np.clip(wav, -1.0, 1.0)
        pcm_data = (audio_norm * 32767).astype(np.int16)
        return pcm_data.tobytes()

    def stream_speech(
        self,
        text: str,
        nfe_step: int = 16,
        speed: float = 1.0,
        chunk_size: int = CHUNK_BYTES,
    ) -> Generator[bytes, None, None]:
        """
        Synthesizes text and streams 2,400-byte 16-bit PCM chunks.
        """
        pcm_bytes = self.synthesize_to_pcm(text, nfe_step=nfe_step, speed=speed)
        total_len = len(pcm_bytes)

        # Ensure byte length is even (16-bit)
        if total_len % 2 != 0:
            pcm_bytes = pcm_bytes[: total_len - 1]
            total_len -= 1

        for offset in range(0, total_len, chunk_size):
            chunk = pcm_bytes[offset : offset + chunk_size]
            # If the final chunk is not a multiple of chunk_size, pad with silence to keep exact 2400-byte frames
            if len(chunk) < chunk_size:
                chunk = chunk + b"\x00" * (chunk_size - len(chunk))
            yield chunk


if __name__ == "__main__":
    print("Testing LocalF5TTSEngine...")
    engine = LocalF5TTSEngine.get_instance()
    engine.initialize()

    test_sentence = "Good evening Mark. Local zero shot voice cloning is online and running natively on your RTX 5080."
    t0 = time.time()
    chunks = list(engine.stream_speech(test_sentence, nfe_step=16))
    t1 = time.time()

    total_bytes = sum(len(c) for c in chunks)
    duration_s = (total_bytes / 2) / TARGET_SAMPLE_RATE
    print(f"Generated {total_bytes} bytes ({duration_s:.2f}s of audio) in {t1 - t0:.2f}s.")
    print(f"Chunks: {len(chunks)}, All 2400 bytes: {all(len(c) == CHUNK_BYTES for c in chunks)}")

    # Save to wav for audio inspection
    all_pcm = b"".join(chunks)
    audio_int16 = np.frombuffer(all_pcm, dtype=np.int16)
    audio_float = audio_int16.astype(np.float32) / 32767.0
    sf.write("experiments/voice/samples/lily_local_f5_verified.wav", audio_float, TARGET_SAMPLE_RATE)
    print("Saved sample to experiments/voice/samples/lily_local_f5_verified.wav")
