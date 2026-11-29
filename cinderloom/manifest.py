"""Small, atomic helpers for the target's version-1 asset manifest."""

from __future__ import annotations

import json
import os
import time
import uuid
from collections.abc import Generator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any, cast

from .project import Project


class ManifestError(ValueError):
    """The target manifest is invalid or cannot be updated safely."""


def _manifest_path(project: Project) -> Path:
    path = project.root / "assets" / "manifest.json"
    try:
        path.resolve().relative_to(project.root)
    except ValueError as exc:
        raise ManifestError("Manifest path escapes the selected target.") from exc
    return path


@contextmanager
def _manifest_lock(path: Path, timeout: float = 5.0) -> Generator[None, None, None]:
    lock_path = path.with_name(f".{path.name}.lock")
    deadline = time.monotonic() + timeout
    descriptor: int | None = None
    while descriptor is None:
        try:
            descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            if time.monotonic() >= deadline:
                raise ManifestError("Timed out waiting for the manifest lock.") from None
            time.sleep(0.05)
    try:
        os.write(descriptor, f"{os.getpid()}\n".encode("ascii"))
        yield
    finally:
        os.close(descriptor)
        with suppress(FileNotFoundError):
            lock_path.unlink()


def read_manifest(project: Project) -> dict[str, Any]:
    path = _manifest_path(project)
    if not path.exists():
        return {"version": 1, "assets": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ManifestError(f"Cannot read target manifest: {exc}") from exc
    if not isinstance(data, dict):
        raise ManifestError("Target manifest must be a version 1 JSON object.")
    manifest = cast(dict[str, Any], data)
    if manifest.get("version") != 1:
        raise ManifestError("Target manifest must be a version 1 JSON object.")
    if not isinstance(manifest.get("assets"), dict):
        raise ManifestError("Target manifest 'assets' must be a JSON object.")
    return manifest


def write_manifest_asset(
    project: Project, asset_id: str, asset: dict[str, Any], *, retries: int = 3
) -> dict[str, Any]:
    """Idempotently add/update one asset using a lock and atomic replacement."""
    path = _manifest_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    last_error: OSError | None = None
    for attempt in range(retries):
        temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with _manifest_lock(path):
                manifest = read_manifest(project)
                if manifest["assets"].get(asset_id) == asset:
                    return manifest
                manifest["assets"][asset_id] = asset
                payload = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
                temporary.write_text(payload, encoding="utf-8")
                os.replace(temporary, path)
                return manifest
        except OSError as exc:
            last_error = exc
            if attempt + 1 == retries:
                break
            time.sleep(0.05 * (attempt + 1))
        finally:
            with suppress(FileNotFoundError):
                temporary.unlink()
    if last_error:
        raise ManifestError(f"Cannot write target manifest: {last_error}") from last_error
    raise ManifestError("Could not write target manifest.")
