"""Shared paths for runtime code and machine-local state."""

from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = PROJECT_ROOT / "models"
VOICE_SAMPLES_DIR = PROJECT_ROOT / "experiments" / "voice" / "samples"
STATE_DIR = PROJECT_ROOT / "state"
IRIS_STATE_DIR = STATE_DIR / "iris"
TTS_CACHE_DIR = STATE_DIR / "cache" / "tts"


def iris_runtime_path(filename: str) -> str:
    """Find an existing Iris record, using the state directory for new records."""
    path = IRIS_STATE_DIR / filename
    legacy = PROJECT_ROOT / filename
    if not path.exists() and legacy.exists():
        return str(legacy)
    IRIS_STATE_DIR.mkdir(parents=True, exist_ok=True)
    return str(path)
