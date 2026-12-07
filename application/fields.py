from __future__ import annotations

import re
from typing import Any


def adapter_for(settings: dict[str, Any], application: dict[str, Any]) -> dict[str, Any]:
    adapter = next((item for item in settings["adapters"] if item["id"] == application["adapter"]), None)
    if adapter is None:
        raise ValueError(f"Application {application['id']} has no available adapter.")
    return adapter


def validate_fields(values: Any, definitions: list[dict[str, Any]]) -> dict[str, str]:
    if not isinstance(values, dict):
        raise ValueError("Input fields must be an object.")
    definitions = [item for item in definitions if item["type"] != "zip"]
    allowed = {item["name"] for item in definitions}
    if set(values) - allowed:
        raise ValueError("Unexpected input field.")
    validated = {}
    for definition in definitions:
        name = definition["name"]
        value = values.get(name, "")
        if not isinstance(value, str):
            raise ValueError(f"{definition['label']} must be text.")
        value = value.strip() if definition["type"] != "textarea" else value
        if len(value) > definition["max_length"]:
            raise ValueError(f"{definition['label']} is too long.")
        if definition["required"] and not value.strip():
            raise ValueError(f"{definition['label']} is required.")
        if definition["type"] == "datetime" and value:
            match = re.fullmatch(r"(\d{4}/\d{1,2}/\d{1,2})\s+(\d{1,2}:\d{1,2})", value.strip())
            if match:
                value = f"{match.group(1)} {match.group(2)}:00"
        validated[name] = value
    return validated


def validate_file_fields(values: Any, definitions: list[dict[str, Any]]) -> None:
    if not isinstance(values, dict):
        raise ValueError("File fields must be an object.")
    file_definitions = {item["name"]: item for item in definitions if item["type"] == "zip"}
    if set(values) - file_definitions.keys():
        raise ValueError("Unexpected file field.")
    for name, definition in file_definitions.items():
        if definition["required"] and name not in values:
            raise ValueError(f"{definition['label']} is required.")
