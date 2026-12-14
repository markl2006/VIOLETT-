"""Confirmed, reversible vault draft operations for the voice dashboard."""

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass
from collections import deque
from pathlib import Path
from uuid import uuid4

import main


def recent_draft_actions(limit: int = 5) -> list[dict]:
    """Read successful and unsuccessful draft decisions from Iris's action log."""
    actions = deque(maxlen=limit)
    try:
        log = open(main.ACTIONS_LOG_FILE, encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return []
    with log:
        for line in log:
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if not isinstance(record, dict) or record.get("tool") != "write_file":
                continue
            args = record.get("input", {})
            if not isinstance(args, dict) or args.get("operation") not in ("create", "undo"):
                continue
            path = args.get("path", "")
            if not isinstance(path, str) or not re.fullmatch(r"Violett/Drafts/[^/\\]+\.md", path):
                continue
            outcome = record.get("outcome")
            if outcome not in ("success", "declined", "expired", "error"):
                continue
            actions.append({
                "timestamp": record.get("timestamp", ""),
                "operation": args["operation"],
                "path": path,
                "outcome": outcome,
                "result": record.get("result", ""),
            })
    return list(reversed(actions))


def describe_recent_action(action: dict) -> str:
    title = Path(action["path"]).stem
    operation = "create" if action["operation"] == "create" else "undo"
    if action["outcome"] == "success":
        return f"I created the draft {title}." if operation == "create" else f"I moved the draft {title} to Retired."
    return {
        "declined": f"The request to {operation} {title} was canceled.",
        "expired": f"The request to {operation} {title} expired.",
        "error": f"The request to {operation} {title} failed.",
    }[action["outcome"]]


@dataclass(frozen=True)
class DraftAction:
    id: str
    kind: str
    path: Path
    vault: Path
    content: str
    digest: str
    expires: float

    def preview(self):
        relative = self.path.relative_to(self.vault).as_posix()
        if self.kind == "create":
            description = main.describe_action("write_file", {"path": relative, "content": self.content})
        else:
            description = f"Move {relative} to Violett/Drafts/Retired."
        return {"id": self.id, "description": description, "content": self.content}


def prepare_draft(title: str, body: str) -> DraftAction:
    if not re.fullmatch(r"[\w][\w -]{0,69}", title) or Path(f"{title}.md").is_reserved():
        raise ValueError("Use a title up to 70 characters with letters, numbers, spaces, or hyphens.")
    if not body or len(body) > 1200:
        raise ValueError("The draft needs between 1 and 1,200 characters of text.")
    configured = main.get_vault_path()
    if not configured:
        raise ValueError("I couldn't open the configured vault.")
    vault = Path(configured).resolve()
    draft_folder = vault / "Violett" / "Drafts"
    path = draft_folder / f"{title}.md"
    if draft_folder.resolve() != draft_folder:
        raise ValueError("The drafts folder must be a regular directory inside your vault.")
    if path.exists() or path.is_symlink():
        raise ValueError("A draft with that title already exists.")
    content = f"# {title}\n\n{body}\n"
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    return DraftAction(uuid4().hex, "create", path, vault, content, digest, time.monotonic() + 300)


def prepare_undo(draft: DraftAction) -> DraftAction:
    return DraftAction(uuid4().hex, "undo", draft.path, draft.vault, "", draft.digest, time.monotonic() + 300)


def resolve_draft(action: DraftAction, approved: bool) -> tuple[str, bool]:
    path = action.path
    args = {"path": path.relative_to(action.vault).as_posix(), "operation": action.kind}
    tier = main.TOOL_TIERS.get("write_file", "sensitive")
    if not approved or time.monotonic() > action.expires:
        expired = approved
        main.log_action("write_file", tier, args, "expired" if expired else "declined")
        return ("That action expired." if expired else "Action canceled."), False
    try:
        configured = main.get_vault_path()
        if not configured or Path(configured).resolve() != action.vault:
            raise ValueError("The configured vault changed. Request the action again.")
        directory = action.vault / "Violett" / "Drafts"
        if path.parent != directory or directory.resolve() != directory or path.is_symlink():
            raise ValueError("The draft path is no longer valid.")
        if action.kind == "create":
            directory.mkdir(parents=True, exist_ok=True)
            with path.open("x", encoding="utf-8", newline="\n") as draft:
                draft.write(action.content)
            result = f"Created {path.stem} in Violett/Drafts."
        else:
            if hashlib.sha256(path.read_bytes()).hexdigest() != action.digest:
                raise ValueError("The draft has changed since creation. I left it in place.")
            retired = directory / "Retired"
            if retired.resolve() != retired:
                raise ValueError("The retired drafts folder is invalid.")
            retired.mkdir(exist_ok=True)
            destination = retired / f"{path.stem}-{action.id[:12]}.md"
            os.rename(path, destination)
            result = f"Moved {path.stem} to Retired. The draft can be recovered there."
    except ValueError as exc:
        result = str(exc)
        main.log_action("write_file", tier, args, "error", result)
        return result, False
    except FileExistsError:
        result = "A draft with that title already exists."
        main.log_action("write_file", tier, args, "error", result)
        return result, False
    except OSError:
        result = "I couldn't complete the draft action."
        main.log_action("write_file", tier, args, "error", result)
        return result, False
    main.log_action("write_file", tier, args, "success", result)
    return result, True
