"""Signed stable Windows channel. No endpoint, public key or ref comes from the Mac."""

import hashlib
import http.client
import json
import re
import ssl
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

REPO = "markl2006/VIOLETT-"
INDEX = f"https://api.github.com/repos/{REPO}/releases?per_page=100"
PREFIX = "lab-agent-v"
VERSION = r"(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){2}"
BUNDLE = "agent.bundle"
MANIFEST = "lab-agent.json"
SIGNATURE = MANIFEST + ".sig"
LIMIT = 128 << 20
IDENTITY = {
    "product": "violett-lab-agent",
    "channel": "stable",
    "platform": "windows-x86_64",
    "schema": 1,
    "supervisor": 1,
    "journal": 1,
    "protocol": 1,
    "python": "3.11",
}


class Refused(Exception):
    """Fixed public reason codes only."""


def check(condition, code="invalid_manifest"):
    if not condition:
        raise Refused(code)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def hex_id(value, size):
    return type(value) is str and len(value) == size and re.fullmatch("[0-9a-f]+", value)


def version(value):
    check(type(value) is str and re.fullmatch(VERSION, value))
    return tuple(map(int, value.split(".")))


def unique(pairs):
    obj = dict(pairs)
    check(len(pairs) == len(obj))
    return obj


def parse(data):
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise Refused("invalid_manifest") from None


@dataclass(frozen=True)
class Release:
    raw: bytes
    signature: bytes
    signer: str
    fields: dict

    @property
    def id(self):
        return digest(self.raw)

    @property
    def offer(self):
        return {
            "id": self.id,
            "signer": self.signer,
            **{k: self.fields[k] for k in ("version", "commit", "min_mac", "protocol", "notes")},
        }

    def fresh(self):
        check(self.fields["issued"] <= time.time() < self.fields["expires"], "release_expired")

    def verify_bundle(self, data):
        check(
            len(data) == self.fields["size"] and digest(data) == self.fields["sha256"],
            "artifact_mismatch",
        )


def verify(public_key, raw, signature):
    # Reuse for an already committed local slot, even after its offer expires.
    check(hex_id(public_key, 64) and int(public_key, 16) != 0, "signing_disabled")
    key = bytes.fromhex(public_key)
    check(len(raw) <= 16384 and len(signature) == 64, "bad_signature")
    try:
        Ed25519PublicKey.from_public_bytes(key).verify(signature, raw)
    except (InvalidSignature, ValueError):
        raise Refused("bad_signature") from None
    obj = parse(raw)
    check(
        type(obj) is dict
        and obj.keys()
        == {
            *IDENTITY,
            "version",
            "min_mac",
            "commit",
            "size",
            "sha256",
            "lock_sha256",
            "project_sha256",
            "issued",
            "expires",
            "notes",
        }
    )
    check(
        all(type(obj[k]) is type(v) and obj[k] == v for k, v in IDENTITY.items()),
        "incompatible_release",
    )
    version(obj["version"])
    check(version(obj["min_mac"]) >= (0, 4, 0), "incompatible_release")
    check(hex_id(obj["commit"], 40))
    check(all(hex_id(obj[k], 64) for k in ("sha256", "lock_sha256", "project_sha256")))
    check(all(type(obj[k]) is int for k in ("size", "issued", "expires")))
    check(0 < obj["size"] <= LIMIT and 0 < obj["expires"] - obj["issued"] <= 30 * 86400)
    notes = obj["notes"]
    check(
        type(notes) is str
        and notes.strip()
        and all(c.isprintable() or c == "\n" for c in notes)
        and len(notes.encode()) <= 2048
    )
    return Release(raw, signature, digest(key), obj)


def get(url, limit):
    """Only called with the fixed index or a locally constructed asset URL."""
    end = time.monotonic() + 120
    for hop in (0, 1):
        parsed = urlsplit(url)
        hosts = (
            {"api.github.com", "github.com"}
            if not hop
            else {
                "release-assets.githubusercontent.com",
                "objects.githubusercontent.com",
            }
        )
        check(
            parsed.scheme == "https"
            and parsed.netloc in hosts
            and not parsed.fragment
            and parsed.path.startswith("/")
            and not parsed.path.startswith("//"),
            "bad_origin",
        )
        conn = http.client.HTTPSConnection(
            parsed.netloc, timeout=15, context=ssl.create_default_context()
        )
        try:
            path = parsed.path + ("?" + parsed.query if parsed.query else "")
            conn.request(
                "GET",
                path,
                headers={"User-Agent": "VIOLETT-Lab-Supervisor/1", "Accept-Encoding": "identity"},
            )
            with conn.getresponse() as response:
                if response.status in (302, 307) and not hop and parsed.netloc == "github.com":
                    url = response.getheader("Location", "")
                    continue
                check(
                    response.status == 200
                    and not response.getheader("Content-Encoding")
                    and response.getheader("Transfer-Encoding") in (None, "chunked"),
                    "feed_unavailable",
                )
                size = response.getheader("Content-Length")
                if size is not None:
                    check(
                        size.isascii()
                        and size.isdecimal()
                        and int(size) <= limit
                        and not response.chunked,
                        "bad_size",
                    )
                data = bytearray()
                while True:
                    block = response.read1(min(65536, limit + 1 - len(data)))
                    check(time.monotonic() < end, "feed_timeout")
                    if not block:
                        break
                    data.extend(block)
                    check(len(data) <= limit, "bad_size")
                check(size is None or int(size) == len(data), "bad_size")
                return bytes(data)
        finally:
            conn.close()
    raise Refused("bad_origin")


def asset(tag, name):
    return f"https://github.com/{REPO}/releases/download/{tag}/{name}"


def discover(public_key):
    entries = parse(get(INDEX, 4 << 20))
    check(type(entries) is list, "feed_unavailable")
    candidates = {}
    for entry in entries:
        if (
            type(entry) is not dict
            or entry.get("draft") is not False
            or entry.get("prerelease") is not False
        ):
            continue
        tag = entry.get("tag_name")
        if type(tag) is str and re.fullmatch(PREFIX + VERSION, tag):
            number = version(tag[len(PREFIX) :])
            check(number not in candidates, "ambiguous_release")
            candidates[number] = entry
    if not candidates:
        return None
    entry = candidates[max(candidates)]
    tag = entry["tag_name"]
    items = entry.get("assets")
    check(
        entry.get("immutable") is True
        and entry.get("published_at")
        and type(items) is list
        and len(items) == 3,
        "unapproved_release",
    )
    for name in (BUNDLE, MANIFEST, SIGNATURE):
        check(
            any(
                type(a) is dict
                and a.get("name") == name
                and a.get("state") == "uploaded"
                and a.get("browser_download_url") == asset(tag, name)
                for a in items
            ),
            "unapproved_release",
        )
    release = verify(public_key, get(asset(tag, MANIFEST), 16384), get(asset(tag, SIGNATURE), 64))
    check(
        tag == PREFIX + release.fields["version"]
        and entry.get("target_commitish") == release.fields["commit"],
        "release_mismatch",
    )
    return release


def download(release):
    release.fresh()
    data = get(asset(PREFIX + release.fields["version"], BUNDLE), release.fields["size"])
    release.verify_bundle(data)
    return data
