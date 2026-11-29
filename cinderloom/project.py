"""Project configuration and target resolution."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import tomli as tomllib

CONFIG_NAME = "cinderloom.toml"
DEFAULT_MODEL = "openrouter/unspecified"
ASSET_ID_PATTERN = r"[a-zA-Z0-9][a-zA-Z0-9._-]*"


class ProjectError(ValueError):
    """Invalid or unusable project configuration."""


@dataclass(frozen=True)
class Project:
    root: Path
    permission_mode: str
    default_model: str
    models: dict[str, Any]
    checks: tuple[dict[str, Any], ...]
    asset_reference_pattern: str


def resolve_target(target: str | Path | None = None) -> Path:
    """Resolve an explicitly selected target or CINDERLOOM_PROJECT; never guess cwd."""
    value = target if target is not None else os.environ.get("CINDERLOOM_PROJECT")
    if value is None or not str(value).strip():
        raise ProjectError("Select a target with --project or CINDERLOOM_PROJECT.")
    path = Path(value).expanduser().resolve()
    if not path.is_dir():
        raise ProjectError(f"Target directory does not exist: {path}")
    return path


def load_project(target: str | Path | None = None) -> Project:
    root = resolve_target(target)
    config_path = root / CONFIG_NAME
    if not config_path.is_file():
        raise ProjectError(f"Missing {CONFIG_NAME} in target: {root}")
    try:
        data = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ProjectError(f"Cannot read {config_path}: {exc}") from exc

    project = data.get("project", {})
    if not isinstance(project, dict):
        raise ProjectError("[project] must be a TOML table.")
    project_table = cast(dict[str, Any], project)
    mode = project_table.get("permission_mode", "read-only")
    if not isinstance(mode, str) or mode not in {"read-only", "trusted"}:
        raise ProjectError("project.permission_mode must be 'read-only' or 'trusted'.")
    pattern = project_table.get("asset_reference_pattern", ASSET_ID_PATTERN)
    if not isinstance(pattern, str):
        raise ProjectError("project.asset_reference_pattern must be a string.")
    try:
        re.compile(pattern)
    except (re.error, TypeError) as exc:
        raise ProjectError(f"Invalid project.asset_reference_pattern: {exc}") from exc

    models = data.get("models", {})
    if not isinstance(models, dict):
        raise ProjectError("[models] must be a TOML table.")
    models = cast(dict[str, Any], models)
    step_models = models.get("steps", {})
    if not isinstance(step_models, dict):
        raise ProjectError("[models.steps] must be a TOML table.")
    step_models = cast(dict[str, Any], step_models)
    if any(
        not isinstance(value, str) or not value.strip()
        for value in [models.get("default", DEFAULT_MODEL), *step_models.values()]
    ):
        raise ProjectError("Model assignments must be non-empty strings.")
    checks_value: object = data.get("checks", [])
    if not isinstance(checks_value, list):
        raise ProjectError("Checks must be declared as [[checks]] tables.")
    raw_checks = cast(list[object], checks_value)
    checks: list[dict[str, Any]] = []
    for index, check_value in enumerate(raw_checks):
        if not isinstance(check_value, dict):
            raise ProjectError("Checks must be declared as [[checks]] tables.")
        check = cast(dict[str, Any], check_value)
        checks.append(check)
        argv = check.get("argv")
        if argv is not None:
            if not isinstance(argv, list):
                raise ProjectError(f"checks[{index}].argv must be a non-empty array of strings.")
            argv_items = cast(list[object], argv)
            if not argv_items or any(not isinstance(item, str) or not item for item in argv_items):
                raise ProjectError(f"checks[{index}].argv must be a non-empty array of strings.")
    default_model = models.get("default", DEFAULT_MODEL)
    return Project(
        root=root,
        permission_mode=mode,
        default_model=default_model,
        models=models,
        checks=tuple(checks),
        asset_reference_pattern=pattern,
    )


def model_for_step(project: Project, step: str, override: str | None = None) -> str:
    """Resolve explicit override, per-step assignment, then project default."""
    if override:
        return override
    step_models = project.models.get("steps", {})
    return step_models.get(step) or project.default_model


def validate_config_paths(project: Project) -> list[str]:
    """Return errors for configured check cwd paths escaping the target or missing."""
    errors: list[str] = []
    for index, check in enumerate(project.checks):
        cwd = check.get("cwd", ".")
        if not isinstance(cwd, str) or not cwd:
            errors.append(f"checks[{index}].cwd must be a non-empty path string")
            continue
        candidate = (project.root / cwd).resolve()
        try:
            candidate.relative_to(project.root)
        except ValueError:
            errors.append(f"checks[{index}].cwd escapes target: {cwd}")
            continue
        if not candidate.is_dir():
            errors.append(f"checks[{index}].cwd does not exist: {cwd}")
    return errors
