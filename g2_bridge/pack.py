"""Build a private Even Hub package for a specific Violett tailnet origin."""

import argparse
import html
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


SDK_VERSION = "0.0.16"
CLI_VERSION = "0.2.0"
SOURCE = Path(__file__).resolve().parent


def tailnet_origin(value: str) -> str:
    if not re.fullmatch(r"https://[a-z0-9-]+\.[a-z0-9.-]+\.ts\.net/?", value.lower()):
        raise argparse.ArgumentTypeError("Use the private HTTPS origin from Tailscale Serve.")
    return value.lower().rstrip("/")


def pack(origin: str, output: Path, cache: Path) -> None:
    origin = tailnet_origin(origin)
    sdk = cache / "index.js"
    cli = cache / f"cli-{CLI_VERSION}" / "main.js"
    if not sdk.is_file() or not cli.is_file():
        raise FileNotFoundError(f"Even Hub SDK {SDK_VERSION} and CLI {CLI_VERSION} are required in {cache}.")
    if output.exists():
        raise FileExistsError(f"{output} already exists.")
    manifest = {
        "package_id": "com.violett.g2",
        "edition": "202601",
        "name": "Violett",
        "version": "0.1.0",
        "min_sdk_version": SDK_VERSION,
        "entrypoint": "index.html",
        "permissions": [
            {"name": "network", "desc": "Connects to your private Violett hub.", "whitelist": [origin]},
            {"name": "g2-microphone", "desc": "Captures voice input when you enable the glasses microphone."},
        ],
        "supported_languages": ["en"],
    }
    with tempfile.TemporaryDirectory(prefix="violett-evenhub-") as build:
        root = Path(build)
        assets = root / "dist"
        assets.mkdir()
        webpage = (SOURCE / "mobile_app.html").read_text(encoding="utf-8")
        marker = '<meta name="violett-hub" content="">'
        if marker not in webpage:
            raise ValueError("The G2 page has no hub configuration marker.")
        (assets / "index.html").write_text(
            webpage.replace(marker, f'<meta name="violett-hub" content="{html.escape(origin, quote=True)}">', 1),
            encoding="utf-8",
        )
        shutil.copyfile(sdk, assets / "sdk.js")
        if (cache / "LICENSE").is_file():
            shutil.copyfile(cache / "LICENSE", assets / "SDK-LICENSE")
        app = root / "app.json"
        app.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        staged = root / "violett.ehpk"
        subprocess.run(
            ["node", str(cli), "pack", str(app), str(assets), "-o", str(staged), "--sdk-ver", SDK_VERSION],
            check=True,
        )
        with staged.open("rb") as source, output.open("xb") as destination:
            shutil.copyfileobj(source, destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hub", type=tailnet_origin, required=True)
    parser.add_argument("--output", type=Path, default=Path("violett.ehpk"))
    parser.add_argument(
        "--cache", type=Path,
        default=Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "Violett" / "evenhub",
    )
    options = parser.parse_args()
    pack(options.hub, options.output, options.cache)
