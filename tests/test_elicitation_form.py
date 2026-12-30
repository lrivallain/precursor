"""Reading an MCP elicitation schema and checking the answer (lrivallain/precursor#730)."""

from __future__ import annotations

from typing import Any

import pytest

from precursor.backend.services.mcp.elicitation_form import check_content, parse_form

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "email": {"type": "string", "format": "email", "title": "Email"},
        "name": {"type": "string", "minLength": 2, "maxLength": 5, "default": "Ann"},
        "count": {"type": "integer", "minimum": 1, "maximum": 3, "default": 2},
        "ratio": {"type": "number"},
        "ok": {"type": "boolean", "default": True},
        "color": {"type": "string", "enum": ["r", "g"], "enumNames": ["Red", "Green"]},
        "size": {"type": "string", "oneOf": [{"const": "s", "title": "Small"}]},
        "tags": {
            "type": "array",
            "items": {"type": "string", "enum": ["a", "b", "c"]},
            "maxItems": 2,
        },
        "day": {"type": "string", "format": "date"},
    },
    "required": ["email", "count"],
}


def test_reads_every_flat_field() -> None:
    fields = parse_form(SCHEMA)
    assert fields is not None
    by_name = {f.name: f for f in fields}
    assert [f.type for f in fields] == [
        "string",
        "string",
        "integer",
        "number",
        "boolean",
        "enum",
        "enum",
        "multi_enum",
        "string",
    ]
    assert by_name["email"].required and by_name["email"].format == "email"
    assert by_name["name"].default == "Ann" and by_name["name"].max_length == 5
    assert by_name["count"].default == 2 and by_name["count"].maximum == 3
    assert [(o.value, o.title) for o in by_name["color"].options] == [("r", "Red"), ("g", "Green")]
    assert by_name["size"].options[0].title == "Small"
    assert by_name["tags"].max_items == 2 and by_name["color"].title == "color"


@pytest.mark.parametrize(
    "schema",
    [
        None,
        {"type": "array"},
        {"type": "object", "properties": {"a": {"type": "object"}}},
        {"type": "object", "properties": {"a": {"type": "string", "enum": [1, 2]}}},
        {"type": "object", "properties": {"a": {"type": "array", "items": {"type": "string"}}}},
        {"type": "object", "properties": {str(i): {"type": "boolean"} for i in range(21)}},
    ],
)
def test_refuses_what_it_cannot_show(schema: Any) -> None:
    assert parse_form(schema) is None


def test_a_multi_select_default_keeps_only_offered_choices() -> None:
    schema = {
        "type": "object",
        "properties": {
            "tags": {"type": "array", "items": {"enum": ["a", "b"]}, "default": ["a", "zz"]}
        },
    }
    fields = parse_form(schema)
    assert fields is not None and fields[0].default == ["a"]


def test_a_required_field_takes_an_empty_answer_where_the_schema_allows_it() -> None:
    schema = {
        "type": "object",
        "properties": {
            "text": {"type": "string"},
            "short": {"type": "string", "minLength": 1},
            "tags": {"type": "array", "items": {"enum": ["a"]}},
            "pick": {"type": "string", "enum": ["a"]},
        },
        "required": ["text", "short", "tags", "pick"],
    }
    fields = parse_form(schema)
    assert fields is not None
    answer = {"text": "", "short": "x", "tags": [], "pick": "a"}
    assert check_content(fields, answer) == answer
    with pytest.raises(ValueError, match="at least 1"):
        check_content(fields, {**answer, "short": ""})
    with pytest.raises(ValueError, match="offered choices"):
        check_content(fields, {**answer, "pick": ""})
    with pytest.raises(ValueError, match="text is required"):
        check_content(fields, {k: v for k, v in answer.items() if k != "text"})


def test_checks_and_keeps_only_known_values() -> None:
    fields = parse_form(SCHEMA)
    assert fields is not None
    content = {
        "email": "a@b.co",
        "count": 3.0,
        "ok": False,
        "color": "g",
        "tags": ["a", "a", "b"],
        "day": "2026-12-30",
        "name": "",
    }
    assert check_content(fields, content) == {
        "email": "a@b.co",
        "count": 3,
        "ok": False,
        "color": "g",
        "tags": ["a", "b"],
        "day": "2026-12-30",
    }


@pytest.mark.parametrize(
    ("content", "error"),
    [
        ({"count": 1}, "Email is required"),
        ({"email": "nope", "count": 1}, "email address"),
        ({"email": "a@b.co", "count": 4}, "at most 3"),
        ({"email": "a@b.co", "count": 1.5}, "whole number"),
        ({"email": "a@b.co", "count": True}, "number"),
        ({"email": "a@b.co", "count": 1, "name": "toolong"}, "at most 5"),
        ({"email": "a@b.co", "count": 1, "color": "x"}, "offered choices"),
        ({"email": "a@b.co", "count": 1, "tags": ["a", "b", "c"]}, "at most 2"),
        ({"email": "a@b.co", "count": 1, "day": "30/12"}, "date"),
        ({"email": "a@b.co", "count": 1, "extra": 1}, "Unknown field"),
    ],
)
def test_names_the_first_problem(content: dict[str, Any], error: str) -> None:
    fields = parse_form(SCHEMA)
    assert fields is not None
    with pytest.raises(ValueError, match=error):
        check_content(fields, content)
