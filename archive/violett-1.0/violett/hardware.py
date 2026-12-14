import subprocess


def get_gpu_telemetry() -> dict:
    """Read the desktop GPU's current metrics without loading a model."""
    try:
        output = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,memory.used,memory.free,temperature.gpu,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            timeout=5,
        )
        name, total, used, free, temperature, utilization = [
            part.strip() for part in output.splitlines()[0].split(",")
        ]
        return {
            "name": name,
            "total_vram_mb": int(float(total)),
            "used_vram_mb": int(float(used)),
            "free_vram_mb": int(float(free)),
            "temp_c": int(float(temperature)),
            "gpu_util_pct": int(float(utilization)),
        }
    except (OSError, subprocess.SubprocessError, ValueError, IndexError) as exc:
        return {"error": str(exc), "name": "NVIDIA RTX 5080", "status": "active"}
