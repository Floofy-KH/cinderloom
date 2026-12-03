"""Stage 4 tests: UI review sessions and approvals (offline-first).

Covers review CRUD, approve→manifest write-back, rejection flow, and
iteration cap semantics. No network, no credentials required.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from cinderloom.cli import main
from cinderloom.fake_provider import critique_image as fake_critique_image
from cinderloom.fake_provider import generate_image as fake_generate_image
from cinderloom.project import Project, load_project
from cinderloom.state import (
    StateError,
    complete_attempt,
    connect_state,
    create_ui_review,
    generate_asset_pipeline,
    get_ui_review,
    list_ui_reviews,
    record_ui_review_decision,
    revise_asset_pipeline,
    try_generate_attempt,
    update_ui_review,
    upsert_spec,
)


def make_project(path: Path, *, trusted: bool = True) -> Project:
    path.mkdir(parents=True, exist_ok=True)
    mode = "trusted" if trusted else "read-only"
    (path / "cinderloom.toml").write_text(
        f'[project]\npermission_mode = "{mode}"\n', encoding="utf-8"
    )
    (path / "assets").mkdir(exist_ok=True)
    (path / "assets/manifest.json").write_text('{"version": 1, "assets": {}}\n', encoding="utf-8")
    return load_project(path)


def insert_recipe(conn, recipe_id: str = "recipe-1") -> None:
    conn.execute(
        "INSERT INTO recipes "
        "(recipe_id, asset_type, prompt_template, required_refs, model_hint, "
        "created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            recipe_id,
            "sprite",
            '{"template": "Draw {subject}"}',
            "[]",
            "test-model",
            "t0",
            "t0",
        ),
    )
    conn.commit()


def _create_attempt(
    project: Project, conn, asset_id: str, recipe_id: str = "recipe-1"
) -> dict[str, Any]:
    spec: dict[str, Any] = {
        "asset_id": asset_id,
        "subject": asset_id,
        "attributes": {},
        "palette": "",
        "style_anchor_id": "",
        "recipe_id": recipe_id,
    }
    upsert_spec(
        project,
        asset_id=asset_id,
        subject=asset_id,
        attributes={},
        palette="",
        style_anchor_id="",
        recipe_id=recipe_id,
        actor="agent-a",
    )
    return try_generate_attempt(
        project,
        asset_id=asset_id,
        spec=spec,
        recipe_id=recipe_id,
        actor="agent-a",
    )


# ── ui_reviews CRUD ──────────────────────────────────────────────────────


def test_create_and_get_ui_review(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    conn = connect_state(project)
    insert_recipe(conn)
    attempt = _create_attempt(project, conn, "hero.png")
    conn.close()

    review = create_ui_review(
        project,
        asset_id="hero.png",
        attempt_id=str(attempt["id"]),
        mockup_path="mockups/hero.png",
        screenshot_path="screenshots/hero.png",
        actor="agent-a",
    )
    assert review["id"]
    assert review["asset_id"] == "hero.png"
    assert review["attempt_id"] == str(attempt["id"])
    assert review["mockup_path"] == "mockups/hero.png"
    assert review["screenshot_path"] == "screenshots/hero.png"
    assert review["status"] == "pending"
    assert review["iteration"] == 0

    fetched = get_ui_review(project, str(review["id"]))
    assert fetched is not None
    assert fetched["status"] == "pending"


def test_create_ui_review_unknown_attempt_raises(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    with pytest.raises(StateError, match="Attempt not found"):
        create_ui_review(
            project,
            asset_id="hero.png",
            attempt_id="does-not-exist",
            actor="agent-a",
        )


def test_create_ui_review_wrong_asset_raises(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    conn = connect_state(project)
    insert_recipe(conn)
    attempt = _create_attempt(project, conn, "hero.png")
    conn.close()

    with pytest.raises(StateError, match="does not belong to asset"):
        create_ui_review(
            project,
            asset_id="other.png",
            attempt_id=str(attempt["id"]),
            actor="agent-a",
        )


def test_list_ui_reviews(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    conn = connect_state(project)
    insert_recipe(conn)
    attempt = _create_attempt(project, conn, "hero.png")
    conn.close()

    create_ui_review(project, "hero.png", str(attempt["id"]), actor="agent-a")
    create_ui_review(project, "hero.png", str(attempt["id"]), actor="agent-b")

    reviews = list_ui_reviews(project)
    assert len(reviews) == 2


def test_update_ui_review(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    conn = connect_state(project)
    insert_recipe(conn)
    attempt = _create_attempt(project, conn, "hero.png")
    conn.close()

    review = create_ui_review(project, "hero.png", str(attempt["id"]), actor="agent-a")

    updated = update_ui_review(
        project,
        str(review["id"]),
        status="needs_review",
        iteration=1,
        notes="looks good, tweak palette",
        actor="agent-a",
    )
    assert updated is not None
    assert updated["status"] == "needs_review"
    assert updated["iteration"] == 1
    assert updated["notes"] == "looks good, tweak palette"


def test_update_ui_review_invalid_status_raises(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    conn = connect_state(project)
    insert_recipe(conn)
    attempt = _create_attempt(project, conn, "hero.png")
    conn.close()

    review = create_ui_review(project, "hero.png", str(attempt["id"]), actor="agent-a")

    with pytest.raises(StateError, match="Invalid review status"):
        update_ui_review(project, str(review["id"]), status="bogus")


def test_approve_review_writes_manifest(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    conn = connect_state(project)
    insert_recipe(conn)
    attempt = _create_attempt(project, conn, "hero.png")
    complete_attempt(
        project,
        str(attempt["id"]),
        result_path="outputs/hero.png",
        status="success",
        actor="agent-a",
    )
    conn.close()

    review = create_ui_review(project, "hero.png", str(attempt["id"]), actor="agent-a")

    decision = record_ui_review_decision(project, str(review["id"]), "approved", actor="human")
    assert decision["decision"] == "approved"
    assert decision["manifest_asset_id"] == "hero.png"
    assert decision["result_path"] == "outputs/hero.png"

    manifest = json.loads((project.root / "assets" / "manifest.json").read_text(encoding="utf-8"))
    asset = manifest["assets"]["hero.png"]
    assert asset["status"] == "approved"
    assert asset["attempt_id"] == str(attempt["id"])
    assert asset["approved_by"] == "human"


def test_reject_review_no_manifest(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    conn = connect_state(project)
    insert_recipe(conn)
    attempt = _create_attempt(project, conn, "hero.png")
    conn.close()

    review = create_ui_review(project, "hero.png", str(attempt["id"]), actor="agent-a")

    decision = record_ui_review_decision(project, str(review["id"]), "rejected", actor="human")
    assert decision["decision"] == "rejected"
    assert "manifest_asset_id" not in decision

    review_after = get_ui_review(project, str(review["id"]))
    assert review_after is not None
    assert review_after["status"] == "rejected"


def test_decide_already_decided_raises(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    conn = connect_state(project)
    insert_recipe(conn)
    attempt = _create_attempt(project, conn, "hero.png")
    conn.close()

    complete_attempt(
        project,
        str(attempt["id"]),
        result_path="outputs/hero.png",
        status="success",
        actor="agent-a",
    )
    review = create_ui_review(project, "hero.png", str(attempt["id"]), actor="agent-a")
    record_ui_review_decision(project, str(review["id"]), "approved", actor="human")

    with pytest.raises(StateError, match="already approved"):
        record_ui_review_decision(project, str(review["id"]), "rejected", actor="human")


# ── CLI wiring ───────────────────────────────────────────────────────────


def test_cli_review_list(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    code = main(["review", "--project", str(project.root), "list"])
    assert code == 0


def test_cli_review_create(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    conn = connect_state(project)
    insert_recipe(conn)
    attempt = _create_attempt(project, conn, "hero.png")
    complete_attempt(
        project,
        str(attempt["id"]),
        result_path="outputs/hero.png",
        status="success",
        actor="agent-a",
    )
    conn.close()

    code = main(
        [
            "review",
            "--project",
            str(project.root),
            "create",
            "--asset-id",
            "hero.png",
            "--attempt-id",
            str(attempt["id"]),
            "--mockup-path",
            "mockups/hero.png",
        ]
    )
    assert code == 0


# ── UI-vs-mockup loop helpers ────────────────────────────────────────────


def _build_full_pipeline_result(
    project: Project,
    asset_id: str,
    recipe_id: str = "recipe-1",
) -> dict[str, Any]:
    """Run generate → critique end to end using the fake provider."""
    output_path = project.root / ".cinderloom" / "outputs" / f"{asset_id}.png"
    return generate_asset_pipeline(
        project,
        asset_id=asset_id,
        recipe_id=recipe_id,
        generate_fn=fake_generate_image,
        critique_fn=fake_critique_image,
        output_path=output_path,
        actor="agent-a",
    )


def test_generate_to_critique_pipeline_end_to_end(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    conn = connect_state(project)
    insert_recipe(conn)
    conn.close()

    result = _build_full_pipeline_result(project, "hero.png")

    assert result["attempt"]["status"] == "success"
    assert "image_metadata" in result
    assert "critique" in result
    assert "revision" in result
    assert result["revision"]["revision_cap"] == 2


def test_revision_depth_increments(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    conn = connect_state(project)
    insert_recipe(conn)
    conn.close()

    result1 = _build_full_pipeline_result(project, "hero.png")
    assert result1["revision"]["revision_count"] == 0

    result2 = revise_asset_pipeline(
        project,
        previous_attempt_id=str(result1["attempt"]["id"]),
        generate_fn=fake_generate_image,
        critique_fn=fake_critique_image,
        output_path=project.root / ".cinderloom" / "outputs" / "hero-rev1.png",
        actor="agent-a",
    )
    assert result2["revision"]["revision_count"] == 1

    result3 = revise_asset_pipeline(
        project,
        previous_attempt_id=str(result2["attempt"]["id"]),
        generate_fn=fake_generate_image,
        critique_fn=fake_critique_image,
        output_path=project.root / ".cinderloom" / "outputs" / "hero-rev2.png",
        actor="agent-a",
    )
    assert result3["revision"]["revision_count"] == 2
    assert result3["revision"]["can_revise"] is False
