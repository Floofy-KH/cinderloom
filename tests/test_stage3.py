"""Stage 3a tests: spec/attempt/critique CRUD, fake provider, generate→critique pipeline.

Uses an in-memory fake provider (no network, no credentials) to drive the
generate → critique → revise flow end to end against SQLite state.
"""

from __future__ import annotations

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
    get_attempt,
    get_critique,
    get_spec,
    list_critiques,
    list_specs,
    record_critique,
    revise_asset_pipeline,
    revision_depth_for_attempt,
    try_generate_attempt,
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
        (recipe_id, "sprite", '{"template": "Draw {subject}"}', "[]", "test-model", "t0", "t0"),
    )
    conn.commit()


# ── spec CRUD ──────────────────────────────────────────────────────────────


def test_upsert_get_list_specs(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    spec = upsert_spec(
        project,
        asset_id="hero.png",
        subject="hero sprite",
        attributes={"hair": "red", "eyes": "blue"},
        palette="#ff0000,#0000ff",
        style_anchor_id="anchor-1",
        recipe_id="recipe-1",
        actor="agent-a",
    )
    assert spec["asset_id"] == "hero.png"
    assert spec["subject"] == "hero sprite"
    assert spec["attributes"] == {"hair": "red", "eyes": "blue"}
    assert spec["palette"] == "#ff0000,#0000ff"
    assert spec["style_anchor_id"] == "anchor-1"
    assert spec["recipe_id"] == "recipe-1"

    # Retrieve
    fetched = get_spec(project, "hero.png")
    assert fetched is not None
    assert fetched["subject"] == "hero sprite"
    assert fetched["attributes"] == {"hair": "red", "eyes": "blue"}

    # List
    specs = list_specs(project)
    assert len(specs) == 1
    assert specs[0]["asset_id"] == "hero.png"

    # Upsert again merges attributes
    updated = upsert_spec(
        project,
        asset_id="hero.png",
        subject="hero sprite v2",
        attributes={"outfit": "cape"},
        palette="#ff0000,#0000ff",
        style_anchor_id="anchor-1",
        recipe_id="recipe-1",
        actor="agent-a",
    )
    assert updated["subject"] == "hero sprite v2"
    merged = updated["attributes"]
    assert merged == {"hair": "red", "eyes": "blue", "outfit": "cape"}
    # Only one spec record exists
    assert len(list_specs(project)) == 1


def test_get_spec_unknown_returns_none(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    assert get_spec(project, "missing.png") is None


# ── attempt CRUD ───────────────────────────────────────────────────────────


def test_try_and_complete_attempt(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    from cinderloom.state import connect_state

    conn = connect_state(project)
    insert_recipe(conn)
    conn.close()

    upsert_spec(
        project,
        asset_id="hero.png",
        subject="hero sprite",
        attributes={},
        palette="",
        style_anchor_id="",
        recipe_id="recipe-1",
        actor="agent-a",
    )

    attempt = try_generate_attempt(
        project,
        "hero.png",
        {"asset_id": "hero.png", "subject": "hero sprite"},
        "recipe-1",
        actor="agent-a",
    )
    assert attempt["spec_id"] == "hero.png"
    assert attempt["recipe_id"] == "recipe-1"
    assert attempt["status"] == "pending"
    assert attempt["model"] == "test-model"
    assert attempt["parent_attempt_id"] is None

    completed = complete_attempt(
        project, attempt["id"], result_path="/tmp/out.png", status="success", actor="agent-a"
    )
    assert completed["result_path"] == "/tmp/out.png"
    assert completed["status"] == "success"

    fetched = get_attempt(project, attempt["id"])
    assert fetched is not None
    assert fetched["status"] == "success"
    assert fetched["result_path"] == "/tmp/out.png"


def test_attempt_with_parent_link(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    from cinderloom.state import connect_state

    conn = connect_state(project)
    insert_recipe(conn)
    conn.close()

    upsert_spec(
        project,
        asset_id="hero.png",
        subject="hero sprite",
        attributes={},
        palette="",
        style_anchor_id="",
        recipe_id="recipe-1",
        actor="agent-a",
    )
    first = try_generate_attempt(
        project, "hero.png", {"asset_id": "hero.png"}, "recipe-1", actor="agent-a"
    )
    revision = try_generate_attempt(
        project,
        "hero.png",
        {"asset_id": "hero.png", "subject": "hero sprite revised"},
        "recipe-1",
        parent_attempt_id=first["id"],
        actor="agent-a",
    )
    assert revision["parent_attempt_id"] == first["id"]
    assert revision_depth_for_attempt(project, first["id"]) == 0
    assert revision_depth_for_attempt(project, revision["id"]) == 1


def test_get_attempt_unknown_returns_none(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    assert get_attempt(project, "missing-id") is None


# ── critique CRUD ──────────────────────────────────────────────────────────


def test_record_and_list_critiques(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    from cinderloom.state import connect_state

    conn = connect_state(project)
    insert_recipe(conn)
    conn.close()

    upsert_spec(
        project,
        asset_id="hero.png",
        subject="hero sprite",
        attributes={},
        palette="",
        style_anchor_id="",
        recipe_id="recipe-1",
        actor="agent-a",
    )
    attempt = try_generate_attempt(
        project, "hero.png", {"asset_id": "hero.png"}, "recipe-1", actor="agent-a"
    )

    critique = record_critique(
        project,
        attempt["id"],
        checklist=[{"id": "attr:hair", "description": "hair is red", "passed": True}],
        notes="looks good",
        actor="agent-a",
    )
    assert critique["attempt_id"] == attempt["id"]
    assert critique["checklist"] == [
        {"id": "attr:hair", "description": "hair is red", "passed": True}
    ]
    assert critique["notes"] == "looks good"

    fetched = get_critique(project, attempt["id"])
    assert fetched is not None
    assert fetched["notes"] == "looks good"

    critiques = list_critiques(project)
    assert len(critiques) == 1
    assert critiques[0]["attempt_id"] == attempt["id"]


# ── fake provider ──────────────────────────────────────────────────────────


def test_fake_provider_is_deterministic(tmp_path: Path) -> None:
    output = tmp_path / "out.png"
    meta1 = fake_generate_image("Draw a hero", {}, output)
    meta2 = fake_generate_image("Draw a hero", {}, tmp_path / "out2.png")
    assert meta1["width"] == 64
    assert meta1["height"] == 64
    assert meta1["format"] == "png"
    assert meta1["mode"] == "RGBA"
    assert meta1["prompt_hash"] == meta2["prompt_hash"]

    output_bytes = output.read_bytes()
    assert output_bytes.startswith(b"\x89PNG\r\n\x1a\n")

    crit1 = fake_critique_image(output, [{"id": "a", "description": "desc a"}])
    crit2 = fake_critique_image(output, [{"id": "a", "description": "desc a"}])
    assert crit1 == crit2
    assert "image_hash" in crit1
    assert "checklist" in crit1
    assert "all_passed" in crit1


# ── generate → critique pipeline ─────────────────────────────────────────


def test_generate_asset_pipeline_runs_end_to_end(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    from cinderloom.state import connect_state

    conn = connect_state(project)
    insert_recipe(conn)
    conn.close()

    result = revise_or_generate(
        project,
        asset_id="hero.png",
        recipe_id="recipe-1",
        subject="hero sprite",
        attributes={"hair": "red"},
    )

    assert "attempt" in result
    assert "prompt" in result
    assert "image_metadata" in result
    assert "critique" in result
    assert "revision" in result
    assert result["attempt"]["spec_id"] == "hero.png"
    assert result["attempt"]["status"] == "success"
    assert result["image_metadata"]["format"] == "png"
    assert result["critique"]["all_passed"] is True or result["critique"]["all_passed"] is False
    assert result["revision"]["revision_cap"] == 2
    assert result["revision"]["revision_count"] == 0


def test_pipeline_uses_revision_cap_handoff(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    from cinderloom.state import connect_state

    conn = connect_state(project)
    insert_recipe(conn)
    conn.close()

    # First attempt
    result1 = revise_or_generate(
        project,
        asset_id="hero.png",
        recipe_id="recipe-1",
        subject="hero sprite",
        attributes={"hair": "red"},
    )
    assert result1["revision"]["revision_count"] == 0

    # Revision from previous attempt
    result2 = revise_asset_pipeline(
        project,
        previous_attempt_id=result1["attempt"]["id"],
        generate_fn=fake_generate_image,
        critique_fn=fake_critique_image,
        output_path=project.root / ".cinderloom" / "outputs" / "hero-rev1.png",
        actor="agent-a",
    )
    assert result2["attempt"]["parent_attempt_id"] == result1["attempt"]["id"]
    assert result2["revision"]["revision_count"] == 1

    # Second revision hits cap
    result3 = revise_asset_pipeline(
        project,
        previous_attempt_id=result2["attempt"]["id"],
        generate_fn=fake_generate_image,
        critique_fn=fake_critique_image,
        output_path=project.root / ".cinderloom" / "outputs" / "hero-rev2.png",
        actor="agent-a",
    )
    assert result3["revision"]["can_revise"] is False
    assert result3["revision"]["revision_count"] == 2


def test_pipeline_all_passed_can_not_revise(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    from cinderloom.state import connect_state

    conn = connect_state(project)
    insert_recipe(conn)
    conn.close()

    result = revise_or_generate(
        project,
        asset_id="hero.png",
        recipe_id="recipe-1",
        subject="hero sprite",
        attributes={"hair": "red"},
    )
    if result["critique"]["all_passed"]:
        assert result["revision"]["can_revise"] is False


def test_unknown_recipe_raises(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    with pytest.raises(StateError, match="Recipe not found"):
        revise_or_generate(
            project,
            asset_id="hero.png",
            recipe_id="missing-recipe",
            subject="hero sprite",
            attributes={},
        )


# ── CLI wiring ─────────────────────────────────────────────────────────────


def test_cli_generate_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_project(tmp_path / "game")
    from cinderloom.state import connect_state

    conn = connect_state(project)
    insert_recipe(conn)
    conn.close()

    code = main(
        [
            "generate",
            "--project",
            str(project.root),
            "--asset-id",
            "hero.png",
            "--recipe-id",
            "recipe-1",
        ]
    )
    assert code == 0
    output = project.root / ".cinderloom" / "outputs" / "hero.png.png"
    assert output.exists()


def test_cli_attempts_list(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    code = main(["attempts", "--project", str(project.root), "list"])
    assert code == 0


def test_cli_critiques_list(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    code = main(["critiques", "--project", str(project.root), "list"])
    assert code == 0


# ── helper ─────────────────────────────────────────────────────────────────


def revise_or_generate(
    project: Project,
    *,
    asset_id: str,
    recipe_id: str,
    subject: str,
    attributes: dict[str, Any],
) -> dict[str, Any]:
    """Run generate_asset_pipeline with a spec built from args."""
    from cinderloom.state import generate_asset_pipeline

    output_path = project.root / ".cinderloom" / "outputs" / f"{asset_id}.png"
    return generate_asset_pipeline(
        project,
        asset_id=asset_id,
        recipe_id=recipe_id,
        generate_fn=fake_generate_image,
        critique_fn=fake_critique_image,
        spec={
            "asset_id": asset_id,
            "subject": subject,
            "attributes": attributes,
            "palette": "",
            "style_anchor_id": "",
            "recipe_id": recipe_id,
        },
        output_path=output_path,
        actor="agent-a",
    )
