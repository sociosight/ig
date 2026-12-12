"""Sanitize Pydantic validation errors against the submitted output schema."""

import re
from itertools import islice
from typing import get_args

from pydantic import ValidationError
from pydantic_core import ErrorType

from ig_core.text import TextValidationIssue

_ERROR_TYPES = frozenset(get_args(ErrorType))
_FIELD_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_-]{0,63}")
_MAX_ISSUES = 16
_MAX_LOCATION_DEPTH = 8
_MAX_INDEX = 4095


def _children(nodes: list[dict], segment: str | int, definitions: dict) -> list[dict]:
    pending = nodes.copy()
    visited: set[int] = set()
    children = []
    while pending:
        node = pending.pop()
        if id(node) in visited:
            continue
        visited.add(id(node))
        ref = node.get("$ref", "")
        if ref.startswith("#/$defs/") and (target := definitions.get(ref.removeprefix("#/$defs/"))) is not None:
            pending.append(target)
        pending.extend(node.get("anyOf", ()))
        if type(segment) is str:
            child = node.get("properties", {}).get(segment)
        else:
            child = node.get("items") if node.get("type") == "array" else None
        if isinstance(child, dict):
            children.append(child)
    return children


def _location(location: tuple, schema: dict) -> tuple[str | int, ...]:
    nodes = [schema]
    definitions = schema.get("$defs", {})
    safe: list[str | int] = []
    for segment in location[:_MAX_LOCATION_DEPTH]:
        if type(segment) is str and not _FIELD_NAME.fullmatch(segment):
            break
        if type(segment) is int and not 0 <= segment <= _MAX_INDEX:
            break
        nodes = _children(nodes, segment, definitions)
        if not nodes:
            break
        safe.append(segment)
    return tuple(safe)


def validation_details(error: ValidationError, schema: dict) -> tuple[bool, tuple[TextValidationIssue, ...]]:
    try:
        issues = error.errors(include_url=False, include_context=False, include_input=False)
        if any(issue["type"] == "json_invalid" and not issue["loc"] for issue in issues):
            return True, ()
        return False, tuple(
            TextValidationIssue(
                location=_location(issue["loc"], schema),
                type=issue["type"] if issue["type"] in _ERROR_TYPES else "custom_error",
            )
            for issue in islice(issues, _MAX_ISSUES)
        )
    except Exception:
        # A custom validator or schema hook can make issue extraction fail.
        return False, ()
