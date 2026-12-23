"""Read-only approval probe and bounded Ollama stops for a full Phase 1 run."""

import asyncio

import httpx

from benchmarks.diagnostics import _models, model_details
from benchmarks.local_models import _metadata
from benchmarks.phase_1_adapter.evaluate import benchmark_provider
from violett.prime.routing import ModelError

from .contracts import ADAPTER_CONTEXT, Config, Row, canonical_tag, require

_URL = "http://127.0.0.1:11434"
_PROBE_ERRORS = (
    ModelError,
    httpx.HTTPError,
    TimeoutError,
    KeyError,
    ValueError,
    TypeError,
    AttributeError,
)


def approved_pair(config: Config) -> dict[str, str]:
    require(
        config.candidate_model is not None and config.candidate_digest is not None,
        "unapproved_candidate",
    )
    return approved_pins(config)


def approved_pins(config: Config) -> dict[str, str]:
    """All configured local pins, including an optional single-candidate approval."""
    pins = {config.model: config.digest}
    if config.candidate_model and config.candidate_digest:
        pins[canonical_tag(config.candidate_model)] = config.candidate_digest
    for row in config.family_approvals() or ():
        pins[row["tag"]] = row["digest"]
    return pins


async def verify_pins(client: httpx.AsyncClient, pins: dict[str, str]) -> None:
    tags = _models(await _metadata(client, "tags"))
    for tag, digest in pins.items():
        if [row["digest"] for row in tags if row["name"] == tag] != [digest]:
            raise ModelError("digest_mismatch")


async def stop_models(*tags: str) -> None:
    """Use the local ollama stop RPC only for the approved tags. Never evict a bystander."""
    try:
        async with (
            asyncio.timeout(15),
            httpx.AsyncClient(
                base_url=_URL, trust_env=False, follow_redirects=False, timeout=15
            ) as client,
        ):
            for tag in tags:
                reply = await _metadata(
                    client, "generate", model=tag, keep_alive=0, stream=False, think=False
                )
                if reply.get("done") is not True:
                    raise ModelError("residency_not_cleared")
            for _ in range(50):
                if not _models(await _metadata(client, "ps")):
                    return
                await asyncio.sleep(0.1)
    except _PROBE_ERRORS:
        raise ModelError("residency_not_cleared") from None
    raise ModelError("residency_not_cleared")


async def probe_pair(pins: dict[str, str], *, clear: bool = False) -> dict[str, Row]:
    """Verify every pin before stopping and bind cold metadata to subsequent arms."""
    identities = {}
    try:
        async with httpx.AsyncClient(
            base_url=_URL, trust_env=False, follow_redirects=False
        ) as client:
            if clear:
                await verify_pins(client, pins)
                await stop_models(*pins)
            await verify_pins(client, pins)
            for tag, digest in pins.items():
                provider = benchmark_provider(tag)
                info = await _metadata(
                    client, "show", model=tag, options={"num_ctx": ADAPTER_CONTEXT}
                )
                if not isinstance(info.get("template"), str) or not info["template"].strip():
                    raise ModelError("model_identity_mismatch")
                details = model_details(info, provider, "Q4_K_M")
                serving = info.get("serving_context_length")
                if serving is not None and (type(serving) is not int or serving < ADAPTER_CONTEXT):
                    raise ModelError("model_identity_mismatch")
                identities[tag] = {**details, "digest": digest}
            # Approval pins the blobs. Adapters must also retain the base chat template.
            if len({model["template_sha256"] for model in identities.values()}) != 1:
                raise ModelError("model_identity_mismatch")
            if (
                len(pins) > 2
                and len({model["advertised_context"] for model in identities.values()}) != 1
            ):
                raise ModelError("model_identity_mismatch")
    except _PROBE_ERRORS as exc:
        if isinstance(exc, ModelError) and exc.code == "residency_not_cleared":
            raise
        raise ModelError("model_identity_mismatch") from None
    return identities


def identity_status(approved: Config) -> str:
    """Read-only identity probe for local configuration or authenticated health."""
    if approved.candidate_model is None and not approved.candidate_models_by_family:
        return "unapproved_candidate"

    async def check() -> None:
        async with asyncio.timeout(3):
            await probe_pair(approved_pins(approved))

    try:
        asyncio.run(check())
    except (TimeoutError, ModelError):
        return "model_identity_mismatch"
    return "verified" if approved.candidate_model else "unapproved_candidate"
