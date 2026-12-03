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

from .manifest import write_manifest_asset
from .project import Project

SCHEMA_VERSION = 2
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
        if version_row is None:
            connection.close()
            raise StateError("State database schema is missing.")
        if int(version_row["version"]) != SCHEMA_VERSION:
            connection.close()
            raise StateError("State database schema is unsupported.")
    return connection


def _migrate(connection: sqlite3.Connection, from_version: int) -> None:
    """Migrate schema from an older version to SCHEMA_VERSION."""
    if from_version == 1:
        connection.execute(
            "ALTER TABLE attempts ADD COLUMN parent_attempt_id "
            "TEXT REFERENCES attempts(id) ON DELETE SET NULL"
        )
    connection.execute("UPDATE schema_version SET version = ?", (SCHEMA_VERSION,))


def _initialize(connection: sqlite3.Connection) -> None:
    _create_schema(connection)
    version_row = connection.execute("SELECT version FROM schema_version LIMIT 1").fetchone()
    if version_row is None:
        raise StateError("State database schema is missing.")
    if int(version_row["version"]) < SCHEMA_VERSION:
        _migrate(connection, int(version_row["version"]))
    elif int(version_row["version"]) > SCHEMA_VERSION:
        raise StateError("State database schema is newer or unsupported.")


def _create_schema(connection: sqlite3.Connection) -> None:
    statements = [
        "CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)",
        """CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL CHECK (status IN
                ('pending', 'in_progress', 'needs_review', 'done', 'failed')),
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS needs (
            asset_id TEXT PRIMARY KEY,
            spec_hint TEXT NOT NULL DEFAULT '',
            used_by_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS runs (
            id TEXT PRIMARY KEY,
            event TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            details_json TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS claims (
            target_id TEXT PRIMARY KEY CHECK (target_id = 'target'),
            task_id TEXT NOT NULL UNIQUE REFERENCES tasks(id) ON DELETE CASCADE,
            actor TEXT NOT NULL,
            acquired_at TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS approvals (
            id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL REFERENCES tasks(id),
            decision TEXT NOT NULL CHECK (decision IN ('approved', 'rejected')),
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS specs (
            asset_id TEXT PRIMARY KEY,
            subject TEXT NOT NULL DEFAULT '',
            attributes JSON NOT NULL DEFAULT '{}',
            palette TEXT NOT NULL DEFAULT '',
            style_anchor_id TEXT,
            recipe_id TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS recipes (
            recipe_id TEXT PRIMARY KEY,
            asset_type TEXT NOT NULL DEFAULT '',
            prompt_template JSON NOT NULL DEFAULT '{}',
            required_refs JSON NOT NULL DEFAULT '[]',
            model_hint TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS attempts (
            id TEXT PRIMARY KEY,
            parent_attempt_id TEXT REFERENCES attempts(id) ON DELETE SET NULL,
            spec_id TEXT NOT NULL REFERENCES specs(asset_id) ON DELETE CASCADE,
            recipe_id TEXT NOT NULL DEFAULT '',
            model_used TEXT NOT NULL DEFAULT '',
            result_path TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL CHECK (status IN ('pending', 'success', 'failed')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS critiques (
            id TEXT PRIMARY KEY,
            attempt_id TEXT NOT NULL REFERENCES attempts(id) ON DELETE CASCADE,
            checklist JSON NOT NULL DEFAULT '{}',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS ui_reviews (
            id TEXT PRIMARY KEY,
            asset_id TEXT NOT NULL,
            attempt_id TEXT NOT NULL REFERENCES attempts(id) ON DELETE CASCADE,
            mockup_path TEXT NOT NULL DEFAULT '',
            screenshot_path TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL CHECK (status IN
                ('pending', 'needs_review', 'approved', 'rejected')),
            iteration INTEGER NOT NULL DEFAULT 0,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""",
    ]
    for statement in statements:
        connection.execute(statement)
    connection.execute(
        "INSERT OR IGNORE INTO schema_version (version) VALUES (?)",
        (SCHEMA_VERSION,),
    )
    connection.commit()


def create_ui_review(
    project: Project,
    asset_id: str,
    attempt_id: str,
    *,
    mockup_path: str = "",
    screenshot_path: str = "",
    actor: str = "local",
) -> dict[str, Any]:
    """Create a UI review session for an attempt.

    A review session groups a candidate attempt with its mockup/screenshot
    so a human can approve or reject it. Returns the new review record.
    """
    attempt = get_attempt(project, attempt_id)
    if attempt is None:
        raise StateError(f"Attempt not found: {attempt_id}")
    if str(attempt["spec_id"]) != asset_id:
        raise StateError(f"Attempt {attempt_id} does not belong to asset {asset_id}")

    review_id = str(uuid.uuid4())
    now = utc_now()
    with _required_connection(project) as connection:
        connection.execute(
            "INSERT INTO ui_reviews "
            "(id, asset_id, attempt_id, mockup_path, screenshot_path, status, "
            "iteration, notes, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, 'pending', 0, ?, ?, ?)",
            (
                review_id,
                asset_id,
                attempt_id,
                mockup_path,
                screenshot_path,
                now,
                now,
                now,
            ),
        )
        _record_event(
            connection,
            "ui_review_created",
            actor,
            {
                "review_id": review_id,
                "asset_id": asset_id,
                "attempt_id": attempt_id,
            },
        )
    return get_ui_review(project, review_id) or {}


def get_ui_review(project: Project, review_id: str) -> dict[str, Any] | None:
    """Fetch a UI review session by ID."""
    connection = connect_state(project, create=False)
    if connection is None:
        return None
    try:
        row = connection.execute("SELECT * FROM ui_reviews WHERE id = ?", (review_id,)).fetchone()
        if row is None:
            return None
        return dict(row)
    finally:
        connection.close()


def list_ui_reviews(project: Project) -> list[dict[str, Any]]:
    """List all UI review sessions."""
    connection = connect_state(project, create=False)
    if connection is None:
        return []
    try:
        return [
            dict(row)
            for row in connection.execute("SELECT * FROM ui_reviews ORDER BY created_at, id")
        ]
    finally:
        connection.close()


def update_ui_review(
    project: Project,
    review_id: str,
    *,
    status: str | None = None,
    iteration: int | None = None,
    notes: str | None = None,
    actor: str = "local",
) -> dict[str, Any] | None:
    """Update a UI review session's status, iteration, or notes."""
    if status is not None and status not in {"pending", "needs_review", "approved", "rejected"}:
        raise StateError(f"Invalid review status: {status}")
    with _required_connection(project) as connection:
        row = connection.execute("SELECT id FROM ui_reviews WHERE id = ?", (review_id,)).fetchone()
        if row is None:
            return None
        updates: list[str] = []
        params: list[Any] = []
        if status is not None:
            updates.append("status = ?")
            params.append(status)
        if iteration is not None:
            updates.append("iteration = ?")
            params.append(iteration)
        if notes is not None:
            updates.append("notes = ?")
            params.append(notes)
        updates.append("updated_at = ?")
        params.append(utc_now())
        params.append(review_id)
        connection.execute(
            f"UPDATE ui_reviews SET {', '.join(updates)} WHERE id = ?",
            tuple(params),
        )
        _record_event(
            connection,
            "ui_review_updated",
            actor,
            {"review_id": review_id, "status": status, "iteration": iteration},
        )
    return get_ui_review(project, review_id)


def record_ui_review_decision(
    project: Project,
    review_id: str,
    decision: str,
    *,
    actor: str = "local",
) -> dict[str, Any]:
    """Approve or reject a UI review and write the result to the manifest.

    On approval, the attempt's result_path asset is recorded in the target
    manifest with approval status and lineage. On rejection, only the review
    status changes.
    """
    if decision not in {"approved", "rejected"}:
        raise StateError("Review decision must be 'approved' or 'rejected'.")
    review = get_ui_review(project, review_id)
    if review is None:
        raise StateError(f"Review not found: {review_id}")
    if review["status"] in {"approved", "rejected"}:
        raise StateError(f"Review {review_id} already {review['status']}.")

    new_status = "approved" if decision == "approved" else "rejected"
    update_ui_review(project, review_id, status=new_status, actor=actor)

    result: dict[str, Any] = {
        "review_id": review_id,
        "decision": decision,
        "actor": actor,
    }

    if decision == "approved":
        attempt = get_attempt(project, str(review["attempt_id"]))
        if attempt is None:
            raise StateError(f"Attempt not found: {review['attempt_id']}")
        result_path = str(attempt["result_path"] or "")
        if not result_path:
            raise StateError("Approved attempt has no result path.")
        asset = {
            "version": 1,
            "origin": "cinderloom",
            "attempt_id": str(attempt["id"]),
            "result_path": result_path,
            "approved_by": actor,
            "approved_at": utc_now(),
            "status": "approved",
        }
        write_manifest_asset(project, str(review["asset_id"]), asset)
        result["manifest_asset_id"] = str(review["asset_id"])
        result["result_path"] = result_path

    return result


def run_ui_loop(
    project: Project,
    review_id: str,
    *,
    screenshot_path: str,
    mockup_path: str,
    critique_fn: Any,
    max_iterations: int = 3,
    actor: str = "local",
) -> dict[str, Any]:
    """Run a bounded UI-vs-mockup critique loop.

    Critiques the supplied screenshot against the mockup using critique_fn.
    On failure, increments the review iteration and records a revision event.
    Stops when the critique passes, the iteration cap is reached, or the
    review is already decided. Returns the final loop state; callers decide
    approval at the human checkpoint.
    """
    review = get_ui_review(project, review_id)
    if review is None:
        raise StateError(f"Review not found: {review_id}")
    if review["status"] in {"approved", "rejected"}:
        raise StateError(f"Review {review_id} already {review['status']}.")

    current_screenshot = screenshot_path
    iteration = int(review["iteration"] or 0)
    attempts: list[dict[str, Any]] = []

    while iteration < max_iterations:
        result = critique_fn(current_screenshot, mockup_path)
        attempts.append(
            {
                "iteration": iteration,
                "screenshot_path": current_screenshot,
                "mockup_path": mockup_path,
                "critique": result,
            }
        )
        if result.get("all_passed"):
            update_ui_review(
                project,
                review_id,
                iteration=iteration,
                notes="UI loop passed critique at iteration " + str(iteration),
                actor=actor,
            )
            return {
                "review_id": review_id,
                "status": "passed",
                "iteration": iteration,
                "attempts": attempts,
                "human_checkpoint": True,
            }
        iteration += 1
        update_ui_review(
            project,
            review_id,
            iteration=iteration,
            notes="UI loop iteration " + str(iteration) + " failed critique",
            actor=actor,
        )

    update_ui_review(
        project,
        review_id,
        iteration=iteration,
        notes="UI loop reached iteration cap " + str(max_iterations),
        actor=actor,
    )
    return {
        "review_id": review_id,
        "status": "capped",
        "iteration": iteration,
        "attempts": attempts,
        "human_checkpoint": True,
    }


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
    *,
    refs: dict[str, Any] | None = None,
    parent_attempt_id: str | None = None,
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
            "(id, parent_attempt_id, spec_id, recipe_id, model_used, "
            "result_path, status, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                attempt_id,
                parent_attempt_id,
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
            "parent_attempt_id": parent_attempt_id,
            "created_at": now,
            "updated_at": now,
        }
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def upsert_spec(
    project: Project,
    asset_id: str,
    *,
    subject: str = "",
    attributes: dict[str, Any] | None = None,
    palette: str = "",
    style_anchor_id: str | None = None,
    recipe_id: str = "",
    actor: str = "local",
) -> dict[str, Any]:
    """Create or update an asset spec record.

    Specs are the structured source of truth for one asset. Updating a spec
    merges fields without silently dropping previously set values.
    """
    if attributes is None:
        attributes = {}
    now = utc_now()
    with _required_connection(project) as connection:
        row = connection.execute("SELECT * FROM specs WHERE asset_id = ?", (asset_id,)).fetchone()
        if row is None:
            connection.execute(
                "INSERT INTO specs "
                "(asset_id, subject, attributes, palette, style_anchor_id, "
                "recipe_id, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    asset_id,
                    subject,
                    json.dumps(attributes, sort_keys=True),
                    palette,
                    style_anchor_id,
                    recipe_id,
                    now,
                    now,
                ),
            )
            _record_event(
                connection,
                "spec_created",
                actor,
                {"asset_id": asset_id, "recipe_id": recipe_id},
            )
        else:
            old_attributes = json.loads(str(row["attributes"] or "{}"))
            merged_attributes = {**old_attributes, **attributes}
            connection.execute(
                "UPDATE specs "
                "SET subject = ?, attributes = ?, palette = ?, "
                "style_anchor_id = ?, recipe_id = ?, updated_at = ? "
                "WHERE asset_id = ?",
                (
                    subject or str(row["subject"] or ""),
                    json.dumps(merged_attributes, sort_keys=True),
                    palette or str(row["palette"] or ""),
                    style_anchor_id if style_anchor_id is not None else row["style_anchor_id"],
                    recipe_id or str(row["recipe_id"] or ""),
                    now,
                    asset_id,
                ),
            )
            _record_event(
                connection,
                "spec_updated",
                actor,
                {"asset_id": asset_id, "recipe_id": recipe_id},
            )
    spec = get_spec(project, asset_id)
    if spec is None:
        raise StateError(f"Spec not found after upsert: {asset_id}")
    return spec


def get_spec(project: Project, asset_id: str) -> dict[str, Any] | None:
    """Fetch a spec record by asset ID."""
    connection = connect_state(project, create=False)
    if connection is None:
        return None
    try:
        row = connection.execute("SELECT * FROM specs WHERE asset_id = ?", (asset_id,)).fetchone()
        if row is None:
            return None
        spec = dict(row)
        spec["attributes"] = json.loads(str(spec["attributes"] or "{}"))
        return spec
    finally:
        connection.close()


def list_specs(project: Project) -> list[dict[str, Any]]:
    """List all spec records."""
    connection = connect_state(project, create=False)
    if connection is None:
        return []
    try:
        result: list[dict[str, Any]] = []
        for row in connection.execute("SELECT * FROM specs ORDER BY asset_id"):
            item = dict(row)
            item["attributes"] = json.loads(str(item["attributes"] or "{}"))
            result.append(item)
        return result
    finally:
        connection.close()


def complete_attempt(
    project: Project,
    attempt_id: str,
    *,
    result_path: str,
    status: str = "success",
    actor: str = "local",
) -> dict[str, Any] | None:
    """Record the generation result path and status for an attempt."""
    if status not in {"pending", "success", "failed"}:
        raise StateError(f"Unknown attempt status: {status}")
    with _required_connection(project) as connection:
        row = connection.execute("SELECT id FROM attempts WHERE id = ?", (attempt_id,)).fetchone()
        if row is None:
            return None
        connection.execute(
            "UPDATE attempts SET result_path = ?, status = ?, updated_at = ? WHERE id = ?",
            (result_path, status, utc_now(), attempt_id),
        )
        _record_event(
            connection,
            "attempt_completed",
            actor,
            {"attempt_id": attempt_id, "result_path": result_path, "status": status},
        )
    return get_attempt(project, attempt_id)


def get_attempt(project: Project, attempt_id: str) -> dict[str, Any] | None:
    """Fetch an attempt record by ID."""
    connection = connect_state(project, create=False)
    if connection is None:
        return None
    try:
        row = connection.execute("SELECT * FROM attempts WHERE id = ?", (attempt_id,)).fetchone()
        if row is None:
            return None
        return dict(row)
    finally:
        connection.close()


def list_attempts(project: Project) -> list[dict[str, Any]]:
    """List all attempt records."""
    connection = connect_state(project, create=False)
    if connection is None:
        return []
    try:
        return [
            dict(row)
            for row in connection.execute("SELECT * FROM attempts ORDER BY created_at, id")
        ]
    finally:
        connection.close()


def record_critique(
    project: Project,
    attempt_id: str,
    *,
    checklist: list[dict[str, Any]],
    notes: str = "",
    actor: str = "local",
) -> dict[str, Any] | None:
    """Record checklist critique results for an attempt."""
    with _required_connection(project) as connection:
        row = connection.execute("SELECT id FROM attempts WHERE id = ?", (attempt_id,)).fetchone()
        if row is None:
            return None
        existing = connection.execute(
            "SELECT id FROM critiques WHERE attempt_id = ?", (attempt_id,)
        ).fetchone()
        if existing is not None:
            raise StateError(f"Critique already exists for attempt {attempt_id}")
        critique_id = str(uuid.uuid4())
        now = utc_now()
        connection.execute(
            "INSERT INTO critiques "
            "(id, attempt_id, checklist, notes, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                critique_id,
                attempt_id,
                json.dumps(checklist, sort_keys=True),
                notes,
                now,
                now,
            ),
        )
        _record_event(
            connection,
            "critique_recorded",
            actor,
            {
                "critique_id": critique_id,
                "attempt_id": attempt_id,
                "all_passed": all(bool(entry.get("passed", False)) for entry in checklist),
            },
        )
    return get_critique(project, attempt_id)


def get_critique(project: Project, attempt_id: str) -> dict[str, Any] | None:
    """Fetch the critique record for an attempt."""
    connection = connect_state(project, create=False)
    if connection is None:
        return None
    try:
        row = connection.execute(
            "SELECT * FROM critiques WHERE attempt_id = ?", (attempt_id,)
        ).fetchone()
        if row is None:
            return None
        critique = dict(row)
        critique["checklist"] = json.loads(str(critique["checklist"] or "{}"))
        return critique
    finally:
        connection.close()


def list_critiques(project: Project) -> list[dict[str, Any]]:
    """List all critique records."""
    connection = connect_state(project, create=False)
    if connection is None:
        return []
    try:
        result: list[dict[str, Any]] = []
        for row in connection.execute("SELECT * FROM critiques ORDER BY created_at, id"):
            item = dict(row)
            item["checklist"] = json.loads(str(item["checklist"] or "{}"))
            result.append(item)
        return result
    finally:
        connection.close()


def revision_cap_for(project: Project, step: str) -> int:
    """Return the revision cap for a pipeline step.

    Stage 3a uses a fixed cap of 2 revisions (initial attempt plus up to two
    revise cycles). Future stages may read this from project config.
    """
    if step not in {"generate", "critique"}:
        raise StateError(f"Unknown pipeline step: {step}")
    return 2


def revision_count_for_attempt(project: Project, attempt_id: str) -> int:
    """Count direct revision attempts (children) of a given attempt.

    Returns the number of attempts whose parent_attempt_id points to attempt_id.
    """
    connection = connect_state(project, create=False)
    if connection is None:
        return 0
    try:
        row = connection.execute("SELECT id FROM attempts WHERE id = ?", (attempt_id,)).fetchone()
        if row is None:
            return 0
        count = connection.execute(
            "SELECT COUNT(*) FROM attempts WHERE parent_attempt_id = ?",
            (attempt_id,),
        ).fetchone()[0]
        return int(count)
    finally:
        connection.close()


def revision_depth_for_attempt(project: Project, attempt_id: str) -> int:
    """Count ancestor attempts up the parent_attempt_id chain (revision depth).

    A root attempt returns 0; its first revision returns 1; the next returns 2;
    and so on. Used to enforce the revision cap per attempt lineage.
    """
    connection = connect_state(project, create=False)
    if connection is None:
        return 0
    try:
        count = 0
        current_id = attempt_id
        while True:
            row = connection.execute(
                "SELECT parent_attempt_id FROM attempts WHERE id = ?",
                (current_id,),
            ).fetchone()
            if row is None:
                break
            parent_id = row[0]
            if parent_id is None:
                break
            count += 1
            current_id = parent_id
        return int(count)
    finally:
        connection.close()


def _spec_items_from_spec(spec: dict[str, Any]) -> list[dict[str, Any]]:
    """Build checklist spec items from a spec record."""
    items: list[dict[str, Any]] = []
    items.append(
        {
            "id": "subject",
            "description": f"Subject: {spec.get('subject', '')}",
        }
    )
    palette = str(spec.get("palette", ""))
    if palette:
        items.append({"id": "palette", "description": f"Palette: {palette}"})
    attributes = spec.get("attributes", {})
    if isinstance(attributes, dict):
        for key, value in cast("dict[str, Any]", attributes).items():
            items.append({"id": f"attr:{key}", "description": f"Attribute {key}: {value}"})
    if not items:
        items.append({"id": "default", "description": "Generated image matches spec"})
    return items


def generate_asset_pipeline(
    project: Project,
    *,
    asset_id: str,
    recipe_id: str,
    generate_fn: Any,
    critique_fn: Any,
    spec: dict[str, Any] | None = None,
    output_path: Path | None = None,
    parent_attempt_id: str | None = None,
    actor: str = "local",
) -> dict[str, Any]:
    """Run generate → critique → revise within a revision cap.

    Steps:
    1. Upsert the spec for the asset (or use the provided spec).
    2. Create an attempt record.
    3. Compile the prompt from recipe + spec.
    4. Call generate_fn to render the candidate.
    5. Complete the attempt with the result path.
    6. Build spec items from the spec.
    7. Call critique_fn to score each spec item.
    8. Record the critique.
    9. If not all passed and revision cap allows, create a revision attempt.

    Returns a dict with attempt, critique, and revision info.
    """
    if spec is None:
        spec = {
            "asset_id": asset_id,
            "subject": asset_id,
            "attributes": {},
            "palette": "",
            "style_anchor_id": "",
            "recipe_id": recipe_id,
        }

    upsert_spec(
        project,
        asset_id,
        subject=str(spec.get("subject", asset_id)),
        attributes=spec.get("attributes", {}),
        palette=str(spec.get("palette", "")),
        style_anchor_id=spec.get("style_anchor_id"),
        recipe_id=recipe_id,
        actor=actor,
    )

    attempt = try_generate_attempt(
        project,
        asset_id,
        spec,
        recipe_id,
        parent_attempt_id=parent_attempt_id,
        actor=actor,
    )

    recipe = fetch_recipe(project, recipe_id)
    if recipe is None:
        raise StateError(f"Recipe not found: {recipe_id}")

    refs: dict[str, Any] = {}
    prompt = compile_prompt(recipe, spec, refs) if recipe else f"Generate {asset_id}"

    generated = generate_fn(prompt, refs, output_path) if output_path else generate_fn(prompt, refs)

    result_path = str(generated.get("result_path", ""))
    complete_attempt(
        project,
        attempt["id"],
        result_path=result_path,
        status="success",
        actor=actor,
    )
    attempt = cast("dict[str, Any]", get_attempt(project, attempt["id"]))

    spec_items = _spec_items_from_spec(spec)
    critique_result = critique_fn(result_path, spec_items)

    record_critique(
        project,
        attempt["id"],
        checklist=critique_result.get("checklist", []),
        notes=str(critique_result.get("notes", "")),
        actor=actor,
    )

    all_passed = bool(critique_result.get("all_passed", False))
    revision_cap = revision_cap_for(project, "generate")
    current_count = revision_depth_for_attempt(project, attempt["id"])

    revision_info: dict[str, Any] = {
        "all_passed": all_passed,
        "revision_cap": revision_cap,
        "revision_count": current_count,
        "can_revise": (not all_passed) and current_count < revision_cap,
    }

    return {
        "attempt": attempt,
        "prompt": prompt,
        "image_metadata": generated,
        "critique": critique_result,
        "revision": revision_info,
    }


def revise_asset_pipeline(
    project: Project,
    *,
    previous_attempt_id: str,
    generate_fn: Any,
    critique_fn: Any,
    spec_updates: dict[str, Any] | None = None,
    output_path: Path | None = None,
    actor: str = "local",
) -> dict[str, Any]:
    """Create a revision attempt from a previous attempt.

    Fetches the previous attempt's spec, applies spec_updates, creates a new
    attempt with parent_attempt_id pointing to the previous one, then runs
    generate → critique.
    """
    previous = get_attempt(project, previous_attempt_id)
    if previous is None:
        raise StateError(f"Attempt not found: {previous_attempt_id}")

    spec_record = get_spec(project, str(previous["spec_id"]))
    if spec_record is None:
        raise StateError(f"Spec not found for attempt {previous_attempt_id}")

    asset_id = str(previous["spec_id"])
    recipe_id = str(previous["recipe_id"])

    merged_spec = dict(spec_record)
    if spec_updates:
        merged_spec.update(spec_updates)
        merged_spec["updated_at"] = utc_now()

    return generate_asset_pipeline(
        project,
        asset_id=asset_id,
        recipe_id=recipe_id,
        generate_fn=generate_fn,
        critique_fn=critique_fn,
        spec=merged_spec,
        output_path=output_path,
        parent_attempt_id=previous_attempt_id,
        actor=actor,
    )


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
