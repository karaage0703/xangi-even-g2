"""Workspace state shared by the managed runtime and the Even AI bridge."""

import json
import tempfile
import uuid
from pathlib import Path


def read_agent_id(path: Path | None, fallback: str) -> str:
    if path is None:
        return fallback
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return fallback
    agent_id = settings.get("agentId") if isinstance(settings, dict) else None
    if not isinstance(agent_id, str):
        raise ValueError("Invalid Even AI settings")
    return agent_id


def even_ai_reset_file(session_file: Path) -> Path:
    return session_file.with_name(f"{session_file.stem}.reset{session_file.suffix}")


def even_ai_session_generation(session_file: Path) -> str:
    try:
        value = json.loads(even_ai_reset_file(session_file).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ""
    generation = value.get("generation") if isinstance(value, dict) else None
    if not isinstance(generation, str) or not generation:
        raise ValueError("Invalid Even AI conversation reset")
    return generation


def request_even_ai_new_session(session_file: Path) -> str:
    generation = uuid.uuid4().hex
    write_json(even_ai_reset_file(session_file), {"generation": generation})
    return generation


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as file:
            temp_path = Path(file.name)
            json.dump(value, file, ensure_ascii=False)
        temp_path.replace(path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
