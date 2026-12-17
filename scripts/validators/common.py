"""Shared helpers and YAML/JSON parsing utilities for repository validators."""

from __future__ import annotations

import json
import re
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parent.parent.parent
MANAGER_FIELDS = {"aliases", "display", "repo", "ref", "setup", "susfs", "susfs_ref", "notes", "apk"}


class ValidationError(Exception):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValidationError(message)


def rel_label(path: Path, root: Path | None = None) -> str:
    base = root or DEFAULT_ROOT
    return str(path.relative_to(base)) if path.is_relative_to(base) else str(path)


def read_json(path: Path, root: Path | None = None) -> dict:
    label = rel_label(path, root)
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(f"Unable to read valid JSON from {label}: {exc}") from exc
    require(isinstance(value, dict), f"{label} must contain a JSON object")
    return value


def read_env(path: Path, root: Path | None = None) -> dict[str, str]:
    base = root or DEFAULT_ROOT
    values: dict[str, str] = {}
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        loc = f"{rel_label(path, base)}:{number}"
        require(bool(re.fullmatch(r"[A-Z][A-Z0-9_]*", key)), f"Invalid env key at {loc}")
        require(key not in values, f"Duplicate env key '{key}' at {loc}")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        require(not any(c in value for c in "\x00\n\r\t"), f"Control character in {key} at {loc}")
        values[key] = value
    return values


def section_inputs(text: str, section: str, label: str) -> list[str]:
    """Names of the inputs declared under `on.<section>` (workflow_dispatch or workflow_call)."""
    match = re.search(
        rf"(?ms)^  {section}:[ \t]*(?:#[^\n]*)?\n    inputs:[ \t]*(?:#[^\n]*)?\n(.*?)(?=^ {{0,4}}\S|\Z)",
        text,
    )
    require(match is not None, f"{label} must declare {section} inputs")
    return re.findall(r"(?m)^      ([A-Za-z_][A-Za-z0-9_-]*):[ \t]*(?:#[^\n]*)?$", match.group(1))


def workflow_choice_options(text: str, input_name: str) -> list[str]:
    match = re.search(
        r"(?ms)^  workflow_dispatch:[ \t]*(?:#[^\n]*)?\n    inputs:[ \t]*(?:#[^\n]*)?\n(.*?)(?=^ {0,4}\S|\Z)",
        text,
    )
    in_lines = match.group(1).splitlines() if match else text.splitlines()
    start = None
    for index, line in enumerate(in_lines):
        if re.match(rf"^      {re.escape(input_name)}:[ \t]*(?:#.*)?$", line):
            start = index
            break
    require(start is not None, f"Workflow is missing input '{input_name}'")
    end = len(in_lines)
    for index in range(start + 1, len(in_lines)):
        line = in_lines[index]
        if re.match(r"^      [A-Za-z0-9_-]+:[ \t]*(?:#.*)?$", line) or (line.strip() and not line.startswith("      ")):
            end = index
            break
    section = in_lines[start:end]
    type_choice = any(re.match(r"^        type:[ \t]*choice[ \t]*(?:#.*)?$", line) for line in section)
    if not type_choice:
        return []
    options_at = next((i for i, line in enumerate(section) if re.match(r"^        options:[ \t]*(?:#.*)?$", line)), None)
    require(options_at is not None, f"Choice input '{input_name}' has no options list")
    result: list[str] = []
    for line in section[options_at + 1:]:
        match_opt = re.match(r"^          -[ \t]+(.+?)[ \t]*$", line)
        if match_opt:
            raw_val = match_opt.group(1).strip()
            if len(raw_val) >= 2 and raw_val[0] in {'"', "'"}:
                quote = raw_val[0]
                end_q = raw_val.find(quote, 1)
                val = raw_val[1:end_q] if end_q != -1 else raw_val.strip(quote)
            else:
                val = re.sub(r"[ \t]+#.*$", "", raw_val).strip()
            if val:
                result.append(val)
        elif line.strip() and not line.startswith("          "):
            break
    return result
