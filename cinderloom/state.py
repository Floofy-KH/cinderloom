"""SQLite-backed operational state for tasks, needs, claims, and audit events."""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, cast

from .project import Project

SCHEMA_VERSION = 1
TASK_STATUSES = {"pending", "in_progress", "needs_review", "done", "failed"}
TRANSITIONS: dict[str, set[str]] = {
    "pending": {"in_progress", "failed"},
    "in_progress": {"pending", "needs_review", "failed"},
    "needs_review": {"in_progress", "done", "failed"},
    "done": set(),
    "failed": {"pending", "in_progress"},
}

SPEC_STATUSES = {"draft", "approved", "rejected"}


class StateError(ValueError):
    """A requested state operation is invalid or conflicts with existing state."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def state_path(project: Project) -> Path:
    return project.root / ".cinderloom" / "state.sqlite3"


def connect_state(project: Project, *, create: bool = True) -> sqlite3.Connection | None:
    """Open state, initializing its versioned schema only for write operations."""
    path = state_path(project)
    if not create and not path.is_file():
        return None
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=5.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    if create:
        _initialize(connection)
    else:
        version_row = connection.execute("SELECT version FROM schema_version LIMIT 1").fetchone()
        if version_row is None or version_row["version"] != SCHEMA_VERSION:
            connection.close()
            raise StateError("State database schema is missing or unsupported.")
    return connection


def _initialize(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS schema_version (
            version INTEGER NOT NULL
        );
        INSERT INTO schema_version (version)
            SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM schema_version);
        CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL CHECK (status IN
                ('pending', 'in_progress', 'needs_review', 'done', 'failed')),
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS needs (
            asset_id TEXT PRIMARY KEY,
            spec_hint TEXT NOT NULL DEFAULT '',
            used_by_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS runs (
            id TEXT PRIMARY KEY,
            event TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            details_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS claims (
            target_id TEXT PRIMARY KEY CHECK (target_id = 'target'),
            task_id TEXT NOT NULL UNIQUE REFERENCES tasks(id) ON DELETE CASCADE,
            actor TEXT NOT NULL,
            acquired_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS approvals (
            id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL REFERENCES tasks(id),
            decision TEXT NOT NULL CHECK (decision IN ('approved', 'rejected')),
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS specs (
            asset_id TEXT PRIMARY KEY,
            subject TEXT NOT NULL DEFAULT '',
            attributes JSON NOT NULL DEFAULT '{}',
            palette TEXT NOT NULL DEFAULT '',
            style_anchor_id TEXT,
            recipe_id TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS recipes (
            recipe_id TEXT PRIMARY KEY,
            asset_type TEXT NOT NULL DEFAULT '',
            prompt_template JSON NOT NULL DEFAULT '{}',
            required_refs JSON NOT NULL DEFAULT '[]',
            model_hint TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS attempts (
            id TEXT PRIMARY KEY,
            spec_id TEXT NOT NULL REFERENCES specs(asset_id) ON DELETE CASCADE,
            recipe_id TEXT NOT NULL DEFAULT '',
            model_used TEXT NOT NULL DEFAULT '',
            result_path TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL CHECK (status IN ('pending', 'success', 'failed')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS critiques (
            id TEXT PRIMARY KEY,
            attempt_id TEXT NOT NULL REFERENCES attempts(id) ON DELETE CASCADE,
            checklist JSON NOT NULL DEFAULT '{}',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        COMMIT;
        """
    )
    version = connection.execute("SELECT version FROM schema_version LIMIT 1").fetchone()
    if version is None or version[0] != SCHEMA_VERSION:
        raise StateError("State database schema is newer or unsupported.")


def _record_event(
    connection: sqlite3.Connection, event: str, actor: str, details: dict[str, Any]
) -> None:
    connection.execute(
        "INSERT INTO runs (id, event, actor, created_at, details_json) VALUES (?, ?, ?, ?, ?)",
        (str(uuid.uuid4()), event, actor, utc_now(), json.dumps(details, sort_keys=True)),
    )


def create_task(
    project: Project, title: str, description: str = "", actor: str = "local"
) -> dict[str, Any]:
    if not title.strip():
        raise StateError("Task title must not be empty.")
    task_id = str(uuid.uuid4())
    now = utc_now()
    with _required_connection(project) as connection:
        connection.execute(
            "INSERT INTO tasks VALUES (?, ?, ?, 'pending', ?, ?, ?)",
            (task_id, title.strip(), description, actor, now, now),
        )
        _record_event(connection, "task_created", actor, {"task_id": task_id})
    return get_task(project, task_id) or {}


def get_task(project: Project, task_id: str) -> dict[str, Any] | None:
    connection = connect_state(project, create=False)
    if connection is None:
        return None
    try:
        row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            return None
        task = dict(row)
        task["approvals"] = [
            dict(approval)
            for approval in connection.execute(
                "SELECT * FROM approvals WHERE task_id = ? ORDER BY rowid",
                (task_id,),
            )
        ]
        return task
    finally:
        connection.close()


def list_tasks(project: Project) -> list[dict[str, Any]]:
    connection = connect_state(project, create=False)
    if connection is None:
        return []
    try:
        rows = connection.execute("SELECT id FROM tasks ORDER BY created_at, id")
        task_ids = [str(row["id"]) for row in rows]
        return [task for task_id in task_ids if (task := get_task(project, task_id)) is not None]
    finally:
        connection.close()


def transition_task(
    project: Project, task_id: str, status: str, actor: str = "local"
) -> dict[str, Any]:
    if status not in TASK_STATUSES:
        raise StateError(f"Unknown task status: {status}")
    with _required_connection(project) as connection:
        row = connection.execute("SELECT status FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise StateError(f"Task not found: {task_id}")
        current = str(row["status"])
        if current != status:
            if status not in TRANSITIONS[current]:
                raise StateError(f"Invalid task transition: {current} -> {status}")
            connection.execute(
                "UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?",
                (status, utc_now(), task_id),
            )
            _record_event(
                connection,
                "task_transition",
                actor,
                {"task_id": task_id, "from": current, "to": status},
            )
            if status == "failed":
                connection.execute(
                    "DELETE FROM claims WHERE target_id = 'target' AND task_id = ?", (task_id,)
                )
    return get_task(project, task_id) or {}


def claim_task(project: Project, task_id: str, actor: str = "local") -> dict[str, Any]:
    with _required_connection(project) as connection:
        task = connection.execute("SELECT id FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if task is None:
            raise StateError(f"Task not found: {task_id}")
        existing = connection.execute(
            "SELECT actor, task_id FROM claims WHERE target_id = 'target'"
        ).fetchone()
        if existing:
            if existing["task_id"] == task_id and existing["actor"] == actor:
                return {"task_id": task_id, "actor": actor, "claimed": True}
            if existing["task_id"] == task_id:
                raise StateError(f"Task is already claimed by {existing['actor']}.")
            raise StateError(
                f"Target is already claimed for task {existing['task_id']} by {existing['actor']}."
            )
        connection.execute(
            "INSERT INTO claims VALUES ('target', ?, ?, ?)", (task_id, actor, utc_now())
        )
        _record_event(connection, "task_claimed", actor, {"task_id": task_id})
    return {"task_id": task_id, "actor": actor, "claimed": True}


def release_task(project: Project, task_id: str, actor: str = "local") -> dict[str, Any]:
    with _required_connection(project) as connection:
        existing = connection.execute(
            "SELECT actor FROM claims WHERE target_id = 'target' AND task_id = ?", (task_id,)
        ).fetchone()
        if existing is None:
            return {"task_id": task_id, "released": False}
        if existing["actor"] != actor:
            raise StateError(f"Task claim is held by {existing['actor']}.")
        connection.execute(
            "DELETE FROM claims WHERE target_id = 'target' AND task_id = ?", (task_id,)
        )
        _record_event(connection, "task_released", actor, {"task_id": task_id})
    return {"task_id": task_id, "released": True}


def declare_need(
    project: Project,
    asset_id: str,
    spec_hint: str = "",
    used_by: list[str] | None = None,
    actor: str = "local",
) -> dict[str, Any]:
    usages = sorted(set(used_by or []))
    now = utc_now()
    with _required_connection(project) as connection:
        row = connection.execute("SELECT * FROM needs WHERE asset_id = ?", (asset_id,)).fetchone()
        if row:
            old_usages = set(cast(list[str], json.loads(row["used_by_json"])))
            combined = sorted(old_usages | set(usages))
            chosen_hint = str(row["spec_hint"]) or spec_hint
            connection.execute(
                "UPDATE needs SET spec_hint = ?, used_by_json = ?, updated_at = ? "
                "WHERE asset_id = ?",
                (chosen_hint, json.dumps(combined), now, asset_id),
            )
        else:
            chosen_hint = spec_hint
            combined = usages
            connection.execute(
                "INSERT INTO needs VALUES (?, ?, ?, ?, ?)",
                (asset_id, chosen_hint, json.dumps(combined), now, now),
            )
        _record_event(connection, "need_declared", actor, {"asset_id": asset_id})
    return {"asset_id": asset_id, "spec_hint": chosen_hint, "used_by": combined}


def list_needs(project: Project) -> list[dict[str, Any]]:
    connection = connect_state(project, create=False)
    if connection is None:
        return []
    try:
        result: list[dict[str, Any]] = []
        for row in connection.execute("SELECT * FROM needs ORDER BY asset_id"):
            item: dict[str, Any] = dict(row)
            item["used_by"] = cast(list[str], json.loads(item.pop("used_by_json")))
            result.append(item)
        return result
    finally:
        connection.close()


def record_approval(
    project: Project, task_id: str, decision: str, actor: str = "local"
) -> dict[str, Any]:
    if decision not in {"approved", "rejected"}:
        raise StateError("Approval decision must be 'approved' or 'rejected'.")
    destination = "done" if decision == "approved" else "in_progress"
    with _required_connection(project) as connection:
        task = connection.execute("SELECT status FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if task is None:
            raise StateError(f"Task not found: {task_id}")
        if task["status"] != "needs_review":
            existing = connection.execute(
                "SELECT * FROM approvals WHERE task_id = ? AND decision = ? "
                "ORDER BY created_at DESC, id DESC LIMIT 1",
                (task_id, decision),
            ).fetchone()
            if existing and task["status"] == destination:
                return dict(existing)
            raise StateError("Task must be in needs_review before approval or rejection.")
        approval_id = str(uuid.uuid4())
        now = utc_now()
        connection.execute(
            "INSERT INTO approvals VALUES (?, ?, ?, ?, ?)",
            (approval_id, task_id, decision, actor, now),
        )
        connection.execute(
            "UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?",
            (destination, now, task_id),
        )
        _record_event(
            connection, f"task_{decision}", actor, {"task_id": task_id, "approval_id": approval_id}
        )
    return {
        "id": approval_id,
        "task_id": task_id,
        "decision": decision,
        "actor": actor,
        "created_at": now,
    }


def export_runs(project: Project) -> list[str]:
    connection = connect_state(project, create=False)
    if connection is None:
        return []
    try:
        lines: list[str] = []
        for row in connection.execute("SELECT * FROM runs ORDER BY created_at, id"):
            item = dict(row)
            item["details"] = json.loads(item.pop("details_json"))
            lines.append(json.dumps(item, sort_keys=True))
        return lines
    finally:
        connection.close()


def fetch_recipe(project: Project, recipe_id: str) -> dict[str, Any] | None:
    """Load a recipe by ID. Returns None if not found."""
    connection = connect_state(project, create=False)
    if connection is None:
        return None
    try:
        row = connection.execute(
            "SELECT * FROM recipes WHERE recipe_id = ?", (recipe_id,)
        ).fetchone()
        if row is None:
            return None
        return dict(row)
    finally:
        connection.close()


def list_recipes(project: Project, asset_type: str | None = None) -> list[dict[str, Any]]:
    """List recipes, optionally filtered by asset_type."""
    connection = connect_state(project, create=False)
    if connection is None:
        return []
    try:
        if asset_type:
            rows = connection.execute(
                "SELECT * FROM recipes WHERE asset_type = ? ORDER BY recipe_id", (asset_type,)
            ).fetchall()
        else:
            rows = connection.execute("SELECT * FROM recipes ORDER BY recipe_id").fetchall()
        return [dict(row) for row in rows]
    finally:
        connection.close()


def compile_prompt(recipe: dict[str, Any], spec: dict[str, Any], refs: dict[str, Any]) -> str:
    """Compile a prompt from a recipe template, spec data, and reference images.

    The recipe prompt_template uses Python format-style placeholders:
    - {subject}, {palette}, {pose}, etc. from the spec
    - {ref_identity}, {ref_pose}, etc. for references
    - {model_hint} from the recipe

    refs is a dict mapping reference role keys to their image data or IDs.
    """
    import json as _json

    template: str = recipe.get("prompt_template", "")
    # Start with the base template
    prompt = template

    # Interpolate spec fields
    subject = spec.get("subject", "")
    palette = spec.get("palette", "") or ""
    prompt = prompt.replace("{subject}", subject)
    prompt = prompt.replace("{palette}", palette)

    # Interpolate recipe hint
    model_hint = recipe.get("model_hint", "") or ""
    prompt = prompt.replace("{model_hint}", model_hint)

    # Handle required_refs - build reference strings
    required_refs = _json.loads(recipe.get("required_refs", "[]"))
    # refs parameter maps role keys to actual ref data
    for ref_spec in required_refs:
        ref_role = ref_spec.get("role", "")
        # Look up reference by role in the refs dict
        if ref_role in refs:
            ref_id = str(refs[ref_role])
            # Replace placeholder like {ref_identity} with the ref ID
            placeholder = "{" + ref_role + "}"
            prompt = prompt.replace(placeholder, ref_id)

    return prompt


def try_generate_attempt(
    project: Project,
    asset_id: str,
    spec: dict[str, Any],
    recipe_id: str,
    refs: dict[str, Any] | None = None,
    actor: str = "local",
) -> dict[str, Any]:
    """Prepare a new attempt record and return it.

    This does NOT call any generation provider - it just records the attempt
    in the state DB so the caller can fill in result_path later.
    """
    from .project import model_for_step

    recipe = fetch_recipe(project, recipe_id)
    if recipe is None:
        raise StateError(f"Recipe not found: {recipe_id}")

    # Resolve model: explicit override -> recipe hint -> project default
    model = model_for_step(project, "generate", recipe.get("model_hint", ""))

    now = utc_now()
    attempt_id = str(uuid.uuid4())
    spec_id = spec.get("asset_id", asset_id)

    connection = connect_state(project, create=True)
    if connection is None:
        raise StateError("Could not open project state.")

    try:
        connection.execute(
            "INSERT INTO attempts "
            "(id, spec_id, recipe_id, model_used, result_path, status, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                attempt_id,
                spec_id,
                recipe_id,
                model,
                "",  # result_path - filled in later
                "pending",  # status
                now,  # created_at
                now,  # updated_at
            ),
        )
        _record_event(
            connection,
            "attempt_created",
            actor,
            {
                "attempt_id": attempt_id,
                "spec_id": spec_id,
                "recipe_id": recipe_id,
                "model": model,
            },
        )
        connection.commit()

        return {
            "id": attempt_id,
            "spec_id": spec_id,
            "recipe_id": recipe_id,
            "model": model,
            "result_path": "",
            "status": "pending",
            "created_at": now,
            "updated_at": now,
        }
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


@contextmanager
def _required_connection(project: Project) -> Generator[sqlite3.Connection, None, None]:
    connection = connect_state(project)
    if connection is None:
        raise StateError("Could not open project state.")
    try:
        connection.execute("BEGIN IMMEDIATE")
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
