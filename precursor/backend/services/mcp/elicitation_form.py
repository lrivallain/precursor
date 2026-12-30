"""The form of an MCP elicitation: read the server's schema, check the user's answer.

MCP limits a form to a flat object of primitives (string, number, integer,
boolean, single and multi-select enums). Anything else is refused before a card
shows (``parse_form`` returns ``None``), and the answer is checked against the
fields on the server side whatever the page sent.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from precursor.backend.schemas.elicitation import (
    ElicitationField,
    ElicitationOption,
    FieldValue,
)

MAX_FIELDS = 20
MAX_TEXT = 200
_FORMATS = {"email", "uri", "date", "date-time"}
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


def _text(value: Any, limit: int = MAX_TEXT) -> str | None:
    return value[:limit] if isinstance(value, str) and value else None


def _options(prop: dict[str, Any]) -> list[ElicitationOption] | None:
    """The choices of an enum schema (``enum`` + ``enumNames``, or ``oneOf``/``anyOf`` consts)."""
    titled = prop.get("oneOf") or prop.get("anyOf")
    if isinstance(titled, list):
        options = []
        for item in titled:
            if not isinstance(item, dict) or not isinstance(item.get("const"), str):
                return None
            options.append(
                ElicitationOption(
                    value=item["const"], title=_text(item.get("title")) or item["const"]
                )
            )
        return options or None
    values = prop.get("enum")
    if not isinstance(values, list) or not values or not all(isinstance(v, str) for v in values):
        return None
    names = prop.get("enumNames")
    if not isinstance(names, list) or len(names) != len(values):
        names = values
    return [
        ElicitationOption(value=v, title=_text(n) or v) for v, n in zip(values, names, strict=True)
    ]


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _field(name: str, prop: Any, required: bool) -> ElicitationField | None:
    if not isinstance(prop, dict):
        return None
    base: dict[str, Any] = {
        "name": name,
        "title": _text(prop.get("title")) or name,
        "description": _text(prop.get("description"), 500),
        "required": required,
    }
    kind = prop.get("type")
    default = prop.get("default")
    if kind == "array":
        items = prop.get("items")
        options = _options(items) if isinstance(items, dict) else None
        if options is None:
            return None
        offered = {o.value for o in options}
        chosen = [v for v in default if v in offered] if isinstance(default, list) else None
        return ElicitationField(
            **base,
            type="multi_enum",
            options=options,
            default=chosen,
            min_items=_int(prop.get("minItems")),
            max_items=_int(prop.get("maxItems")),
        )
    if kind == "string":
        if "enum" in prop or "oneOf" in prop or "anyOf" in prop:
            options = _options(prop)
            if options is None:
                return None
            ok = isinstance(default, str) and any(o.value == default for o in options)
            return ElicitationField(
                **base, type="enum", options=options, default=default if ok else None
            )
        fmt = prop.get("format")
        return ElicitationField(
            **base,
            type="string",
            format=fmt if fmt in _FORMATS else None,
            default=default if isinstance(default, str) else None,
            min_length=_int(prop.get("minLength")),
            max_length=_int(prop.get("maxLength")),
        )
    if kind in ("number", "integer"):
        number = _number(default)
        if kind == "integer" and number is not None:
            number = int(number) if number.is_integer() else None
        return ElicitationField(
            **base,
            type=kind,
            default=number,
            minimum=_number(prop.get("minimum")),
            maximum=_number(prop.get("maximum")),
        )
    if kind == "boolean":
        return ElicitationField(
            **base, type="boolean", default=default if isinstance(default, bool) else None
        )
    return None


def parse_form(schema: Any) -> list[ElicitationField] | None:
    """The fields of a flat elicitation schema, or ``None`` if it isn't one."""
    if not isinstance(schema, dict) or schema.get("type", "object") != "object":
        return None
    properties = schema.get("properties")
    if not isinstance(properties, dict) or len(properties) > MAX_FIELDS:
        return None
    required = schema.get("required") or []
    if not isinstance(required, list):
        return None
    fields = []
    for name, prop in properties.items():
        field = _field(str(name), prop, name in required)
        if field is None:
            return None
        fields.append(field)
    return fields


def _check_string(field: ElicitationField, value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field.title} must be text.")
    if field.min_length is not None and len(value) < field.min_length:
        raise ValueError(f"{field.title} needs at least {field.min_length} characters.")
    if field.max_length is not None and len(value) > field.max_length:
        raise ValueError(f"{field.title} takes at most {field.max_length} characters.")
    if field.format == "email" and not _EMAIL.fullmatch(value):
        raise ValueError(f"{field.title} must be an email address.")
    if field.format == "uri" and not re.match(r"[A-Za-z][A-Za-z0-9+.-]*:", value):
        raise ValueError(f"{field.title} must be a URI.")
    try:
        if field.format == "date":
            date.fromisoformat(value)
        elif field.format == "date-time":
            datetime.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{field.title} must be a {field.format}.") from None
    return value


def _check_number(field: ElicitationField, value: Any) -> int | float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{field.title} must be a number.")
    number: int | float = value
    if field.type == "integer":
        if isinstance(value, float) and not value.is_integer():
            raise ValueError(f"{field.title} must be a whole number.")
        number = int(value)
    if field.minimum is not None and number < field.minimum:
        raise ValueError(f"{field.title} must be at least {field.minimum:g}.")
    if field.maximum is not None and number > field.maximum:
        raise ValueError(f"{field.title} must be at most {field.maximum:g}.")
    return number


def _check_choices(field: ElicitationField, value: Any) -> list[str]:
    allowed = {o.value for o in field.options}
    if not isinstance(value, list) or not all(isinstance(v, str) and v in allowed for v in value):
        raise ValueError(f"{field.title} must be a list of the offered choices.")
    chosen = list(dict.fromkeys(value))
    if field.min_items is not None and len(chosen) < field.min_items:
        raise ValueError(f"{field.title} needs at least {field.min_items} choices.")
    if field.max_items is not None and len(chosen) > field.max_items:
        raise ValueError(f"{field.title} takes at most {field.max_items} choices.")
    return chosen


def _check(field: ElicitationField, value: Any) -> FieldValue:
    if field.type == "string":
        return _check_string(field, value)
    if field.type in ("number", "integer"):
        return _check_number(field, value)
    if field.type == "boolean":
        if not isinstance(value, bool):
            raise ValueError(f"{field.title} must be true or false.")
        return value
    if field.type == "enum":
        if not isinstance(value, str) or value not in {o.value for o in field.options}:
            raise ValueError(f"{field.title} must be one of the offered choices.")
        return value
    return _check_choices(field, value)


def check_content(
    fields: list[ElicitationField], content: dict[str, Any] | None
) -> dict[str, FieldValue]:
    """The answer to send, keeping only known fields; ``ValueError`` names the first problem."""
    content = content or {}
    unknown = set(content) - {f.name for f in fields}
    if unknown:
        raise ValueError(f"Unknown field: {sorted(unknown)[0]}.")
    checked: dict[str, FieldValue] = {}
    for field in fields:
        value = content.get(field.name)
        # Required means present, not nonempty: a required field's "" or [] is an
        # answer, checked like any other; an optional one's is no answer.
        if value is None or (not field.required and value in ("", [])):
            if field.required:
                raise ValueError(f"{field.title} is required.")
            continue
        checked[field.name] = _check(field, value)
    return checked
