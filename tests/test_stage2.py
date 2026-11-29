import asyncio
import json
import os
from pathlib import Path
from typing import cast

import pytest

from cinderloom.cli import main
from cinderloom.manifest import read_manifest, write_manifest_asset
from cinderloom.mcp_server import create_server
from cinderloom.project import Project, load_project
from cinderloom.state import (
    StateError,
    claim_task,
    create_task,
    declare_need,
    export_runs,
    get_task,
    list_needs,
    list_tasks,
    record_approval,
    release_task,
    transition_task,
)


def make_project(path: Path, *, trusted: bool = True) -> Project:
    path.mkdir(parents=True, exist_ok=True)
    mode = "trusted" if trusted else "read-only"
    (path / "cinderloom.toml").write_text(
        f'[project]\npermission_mode = "{mode}"\n',
        encoding="utf-8",
    )
    (path / "assets").mkdir(exist_ok=True)
    (path / "assets/manifest.json").write_text('{"version": 1, "assets": {}}\n', encoding="utf-8")
    return load_project(path)


def test_task_persistence_transitions_claims_and_failure_release(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    task = create_task(project, "Build HUD", "Draw the status bar", actor="agent-a")
    task_id = task["id"]
    assert task["status"] == "pending"
    persisted_task = get_task(load_project(project.root), task_id)
    assert persisted_task is not None
    assert persisted_task["title"] == "Build HUD"
    assert len(list_tasks(project)) == 1

    with pytest.raises(StateError, match="Invalid task transition"):
        transition_task(project, task_id, "done")
    transition_task(project, task_id, "in_progress")
    claim_task(project, task_id, "agent-a")
    with pytest.raises(StateError, match="already claimed"):
        claim_task(project, task_id, "agent-b")
    other_task_id = create_task(project, "Build menu")["id"]
    with pytest.raises(StateError, match="Target is already claimed"):
        claim_task(project, other_task_id, "agent-b")
    transition_task(project, task_id, "failed")
    failed_task = get_task(project, task_id)
    assert failed_task is not None
    assert failed_task["status"] == "failed"
    assert release_task(project, task_id, "agent-a")["released"] is False
    transition_task(project, task_id, "pending")
    pending_task = get_task(project, task_id)
    assert pending_task is not None
    assert pending_task["status"] == "pending"
    assert any('"event": "task_claimed"' in line for line in export_runs(project))


def test_approval_is_explicit_and_drives_review_state(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    task_id = create_task(project, "Review concept")["id"]
    with pytest.raises(StateError, match="needs_review"):
        record_approval(project, task_id, "approved")
    transition_task(project, task_id, "in_progress")
    transition_task(project, task_id, "needs_review")
    approval = record_approval(project, task_id, "approved", actor="owner")
    assert approval["decision"] == "approved"
    approved_task = get_task(project, task_id)
    assert approved_task is not None
    assert approved_task["status"] == "done"
    assert record_approval(project, task_id, "approved", actor="owner")["id"] == approval["id"]


def test_rejection_returns_task_to_work_and_conflict_is_blocked(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    task_id = create_task(project, "Review art")["id"]
    transition_task(project, task_id, "in_progress")
    transition_task(project, task_id, "needs_review")
    record_approval(project, task_id, "rejected", actor="owner")
    rejected_task = get_task(project, task_id)
    assert rejected_task is not None
    assert rejected_task["status"] == "in_progress"
    transition_task(project, task_id, "needs_review")
    record_approval(project, task_id, "approved", actor="owner")
    task = get_task(project, task_id)
    assert task is not None
    assert task["status"] == "done"
    approvals = cast(list[dict[str, str]], task["approvals"])
    assert [item["decision"] for item in approvals] == ["rejected", "approved"]


def test_needs_are_curated_and_deduplicated(tmp_path: Path) -> None:
    project = make_project(tmp_path / "game")
    first = declare_need(project, "player.courier.idle", "courier", ["src/player.ts"])
    second = declare_need(project, "player.courier.idle", "ignored hint", ["src/hud.ts"])
    assert first["spec_hint"] == second["spec_hint"] == "courier"
    assert second["used_by"] == ["src/hud.ts", "src/player.ts"]
    assert len(list_needs(project)) == 1


def test_manifest_idempotence_and_atomic_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = make_project(tmp_path / "game")
    asset = {"path": "assets/generated/player.png", "status": "candidate"}
    first = write_manifest_asset(project, "player.courier.idle", asset)
    second = write_manifest_asset(project, "player.courier.idle", asset)
    assert first == second == read_manifest(project)

    manifest_path = project.root / "assets" / "manifest.json"
    manifest_path.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="version 1 JSON object"):
        read_manifest(project)
    manifest_path.write_bytes(b"\xff")
    with pytest.raises(ValueError, match="Cannot read target manifest"):
        read_manifest(project)
    manifest_path.write_text(json.dumps(first), encoding="utf-8")

    import cinderloom.manifest as manifest_module

    original_replace = manifest_module.os.replace
    calls = 0

    def flaky_replace(source: str | os.PathLike[str], destination: str | os.PathLike[str]) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("temporary failure")
        original_replace(source, destination)

    monkeypatch.setattr(manifest_module.os, "replace", flaky_replace)
    updated = write_manifest_asset(project, "enemy.drone.idle", {"status": "missing"}, retries=2)
    assert calls == 2
    assert "player.courier.idle" in updated["assets"]
    assert "enemy.drone.idle" in updated["assets"]
    assert not list((project.root / "assets").glob("*.tmp"))


def test_cli_and_mcp_writable_surfaces_follow_permission_mode(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    readonly = make_project(tmp_path / "readonly", trusted=False)
    tools = {tool.name for tool in asyncio.run(create_server(readonly).list_tools())}
    assert "tasks" in tools and "needs" in tools
    assert "task_create" not in tools and "need_declare" not in tools

    trusted_path = tmp_path / "trusted"
    make_project(trusted_path)
    assert main(["task", "create", "--project", str(trusted_path), "--title", "Implement"]) == 0
    created = json.loads(capsys.readouterr().out)
    assert created["status"] == "pending"
    assert (
        main(
            [
                "needs",
                "declare",
                "--project",
                str(trusted_path),
                "--id",
                "player.courier.idle",
                "--used-by",
                "src/player.ts",
            ]
        )
        == 0
    )
    declared = json.loads(capsys.readouterr().out)
    assert declared["asset_id"] == "player.courier.idle"
    assert main(["task", "create", "--project", str(readonly.root), "--title", "Forbidden"]) == 2
    assert "requires permission_mode" in capsys.readouterr().err
