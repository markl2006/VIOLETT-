"""Credential-scoped facts about configured capabilities and observed performance."""

from collections import Counter
from dataclasses import dataclass

from .actions import ActionGateway
from .planning import Route
from .routing import ModelRouter
from .types import Budget, Status, UserContext
from .work import TERMINAL, Job


@dataclass(frozen=True)
class SelfModel:
    accepting: bool
    budget: Budget
    permissions: tuple[tuple[str, tuple[str, ...], str], ...]
    configured_local_models: tuple[tuple[str, str, int | None], ...]
    active: tuple[tuple[str, Status], ...]
    observed_providers: tuple[str, ...]
    model_rounds: int
    reported_rounds: int
    provider_ns: int
    verified_steps: int
    errors: dict[str, int]
    successful_turns: int
    limitations: tuple[str, ...]
    exploration_configured: bool
    foreground_busy: bool
    research_busy: bool


def snapshot(
    user: UserContext,
    board: list[Job],
    actions: ActionGateway,
    router: ModelRouter,
    budget: Budget,
    *,
    closed: bool,
    exploration: bool = False,
    foreground_busy: bool = False,
    research_busy: bool = False,
) -> SelfModel:
    if any(job.uid != user.uid for job in board):
        raise PermissionError("Mixed account telemetry")
    limitations = [
        "Configuration does not establish server or GPU availability.",
        "Verified tools do not certify all conversational claims.",
    ]
    if not any(j.metrics.reported_rounds for j in board):
        limitations.append("No provider token counts observed.")
    return SelfModel(
        not closed,
        budget,
        actions.permissions(user),
        router.local_models(),
        tuple((j.id, j.status) for j in board if j.status not in TERMINAL),
        tuple(sorted({j.provider for j in board if j.provider})),
        sum(j.metrics.model_rounds for j in board),
        sum(j.metrics.reported_rounds for j in board),
        sum(j.metrics.provider_ns for j in board),
        sum(len(j.results) for j in board),
        dict(Counter(j.error for j in board if j.error)),
        sum(
            j.status is Status.SUCCEEDED and j.plan.route is not Route.INVESTIGATION for j in board
        ),
        tuple(limitations),
        exploration,
        foreground_busy,
        research_busy,
    )
