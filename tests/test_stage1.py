import json
from pathlib import Path

import pytest

from cinderloom.cli import main
from cinderloom.mcp_server import create_server
from cinderloom.project import ProjectError, load_project, model_for_step

FIXTURE = Path(__file__).parents[1] / "fixtures" / "typescript-html-target"


def test_fixture_doctor_and_project_cli(capsys):
    assert main(["doctor", "--project", str(FIXTURE)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["target"] == str(FIXTURE.resolve())
    assert report["permission_mode"] == "read-only"
    assert report["offline"]["ok"] is True

    assert main(["project", "--project", str(FIXTURE)]) == 0
    assert json.loads(capsys.readouterr().out)["permission_mode"] == "read-only"


def test_doctor_online_reports_presence_without_disclosing_key(tmp_path, monkeypatch, capsys):
    target = tmp_path / "game"
    target.mkdir()
    (target / "cinderloom.toml").write_text(
        '[project]\npermission_mode="read-only"\n', encoding="utf-8"
    )
    monkeypatch.delenv("CINDERLOOM_OPENAI_KEY", raising=False)
    assert main(["doctor", "--project", str(target)]) == 0
    assert json.loads(capsys.readouterr().out)["offline"]["ok"] is True
    assert main(["doctor", "--project", str(target), "--online"]) == 0
    assert json.loads(capsys.readouterr().out)["online"]["key_configured"] is False

    secret = "test-secret-value"
    monkeypatch.setenv("CINDERLOOM_OPENAI_KEY", secret)
    assert main(["doctor", "--project", str(target), "--online"]) == 0
    output = capsys.readouterr().out
    assert secret not in output
    assert json.loads(output)["online"]["key_configured"] is True


def test_target_is_mandatory_and_invalid_paths_fail(tmp_path):
    with pytest.raises(ProjectError, match="Select a target"):
        load_project(None)
    with pytest.raises(ProjectError, match="does not exist"):
        load_project(tmp_path / "missing")


def test_init_is_idempotent_and_preserves_user_file(tmp_path, capsys):
    target = tmp_path / "new-game"
    target.mkdir()
    (target / "memory").mkdir()
    (target / "memory" / "concept.md").write_text("my concept", encoding="utf-8")
    assert main(["init", "--project", str(target)]) == 0
    first = json.loads(capsys.readouterr().out)
    assert "memory/concept.md" not in first["created"]
    assert not (target / ".gitignore").exists()
    assert "CINDERLOOM.md" in first["created"]
    guide = (target / "CINDERLOOM.md").read_text(encoding="utf-8")
    assert str(target.resolve()) in guide
    assert '"mcp", "--project"' in guide
    assert any("will not edit .gitignore" in warning for warning in first["warnings"])
    assert (target / "memory" / "concept.md").read_text(encoding="utf-8") == "my concept"
    (target / "AGENTS.md").write_text("user agent instructions", encoding="utf-8")
    assert main(["init", "--project", str(target)]) == 0
    capsys.readouterr()
    assert (target / "AGENTS.md").read_text(encoding="utf-8") == "user agent instructions"
    (target / "CINDERLOOM.md").write_text("user-edited instructions", encoding="utf-8")
    assert main(["init", "--project", str(target)]) == 0
    second = json.loads(capsys.readouterr().out)
    assert second["created"] == []
    assert (target / "CINDERLOOM.md").read_text(encoding="utf-8") == "user-edited instructions"


def test_init_creates_actionable_cinderloom_guidance(tmp_path, capsys):
    target = tmp_path / "agent-game"
    target.mkdir()

    assert main(["init", "--project", str(target)]) == 0
    capsys.readouterr()

    guide = (target / "CINDERLOOM.md").read_text(encoding="utf-8")
    assert "tracks declared asset needs and development tasks" in guide
    assert "use `need_declare`" in guide
    assert "not currently exposed through MCP" in guide
    assert "does not read these notes into generation" in guide
    assert not (target / "AGENTS.md").exists()


def test_setup_guide_explains_first_time_agent_bootstrap():
    setup = Path(__file__).parents[1] / "SETUP.md"
    guide = setup.read_text(encoding="utf-8")
    assert "absolute path to the game project" in guide
    assert "project_info" in guide
    assert "permission_mode" in guide
    assert "Do not claim success until the connection is active." in guide
    assert "existing agent-instructions file" in guide
    assert "activate the installed Cinderloom skill" in guide
    assert "CINDERLOOM.md" in guide
    assert "If skill support is unavailable" in guide
    skill = setup.parent / "skills" / "cinderloom" / "SKILL.md"
    assert skill.is_file()
    assert "Before using Cinderloom" in skill.read_text(encoding="utf-8")


def test_model_precedence_and_path_escape_detection(tmp_path):
    target = tmp_path / "game"
    target.mkdir()
    (target / "cinderloom.toml").write_text(
        '[project]\npermission_mode="trusted"\n'
        '[models]\ndefault="vendor/default"\n'
        '[models.steps]\ncritique="vendor/critic"\n'
        '[[checks]]\nname="unsafe"\nargv=["echo"]\ncwd="../outside"\n',
        encoding="utf-8",
    )
    project = load_project(target)
    assert model_for_step(project, "generate", "vendor/override") == "vendor/override"
    assert model_for_step(project, "critique") == "vendor/critic"
    assert model_for_step(project, "generate") == "vendor/default"
    from cinderloom.project import validate_config_paths

    assert "escapes target" in validate_config_paths(project)[0]


def test_mcp_tools_are_filtered_by_permission_mode(tmp_path):
    target = tmp_path / "game"
    target.mkdir()
    config = target / "cinderloom.toml"
    config.write_text('[project]\npermission_mode="read-only"\n', encoding="utf-8")
    readonly = create_server(load_project(target))
    assert "init_target" not in readonly._tool_manager._tools
    assert "doctor" in readonly._tool_manager._tools

    config.write_text('[project]\npermission_mode="trusted"\n', encoding="utf-8")
    trusted = create_server(load_project(target))
    assert "init_target" in trusted._tool_manager._tools
    assert trusted._tool_manager._tools["init_target"].parameters["properties"] == {}
