"""Read the panel's Apple strings catalogs. Only widget.main reads preferences."""

import json
import re
import subprocess
from pathlib import Path

RESOURCES = Path(__file__).resolve().parent / "widget" / "Resources"
TOKEN = re.compile(r"%%|%([1-9][0-9]*)\$@")


def read_catalog(code):
    path = RESOURCES / f"{code}.lproj" / "Localizable.strings"
    raw = subprocess.check_output(
        ["/usr/bin/plutil", "-convert", "json", "-o", "-", "--", str(path)],
        timeout=5, stderr=subprocess.DEVNULL,
    )
    return {k: v for k, v in json.loads(raw).items()
            if k.startswith("collector_") and isinstance(v, str) and v}


english = read_catalog("en")
language = "en"
translations = {}


def configure():
    global language, translations
    language, translations = "en", {}
    try:
        code = subprocess.check_output(
            ["/usr/bin/defaults", "read", "local.agent-usage.panel", "resolvedLanguage"],
            text=True, timeout=2, stderr=subprocess.DEVNULL,
        ).strip()
        if code != "en" and re.fullmatch(r"[a-z]{2,3}(?:-[a-zA-Z0-9]{2,8})*", code):
            translations = read_catalog(code)
            language = code
    except (OSError, ValueError, subprocess.SubprocessError, AttributeError):
        pass  # Missing preference or unavailable translation.


class Message(str):
    """Keep normal text for notifications and the catalog lookup for the panel."""

    def __new__(cls, text, lookup):
        value = super().__new__(cls, text)
        value.lookup = lookup
        return value

    @classmethod
    def formatted(cls, text, key, args):
        return cls(text, [key, *(arg.lookup if isinstance(arg, cls) else str(arg) for arg in args)])


def tr(key, *args):
    original = english[key]
    template = translations.get(key, original)
    # Reject broken translations before substitution. Never parse inserted text again.
    if ("%" in TOKEN.sub("", template)
            or {m[1] for m in TOKEN.finditer(template) if m[1]} != {str(i + 1) for i in range(len(args))}):
        template = original
    text = TOKEN.sub(lambda m: str(args[int(m[1]) - 1]) if m[1] else "%", template)
    return Message.formatted(text, key, args)


def joined(parts, separator=" · "):
    parts = [part for part in parts if part]
    return Message.formatted(separator.join(parts), separator, parts)


def restore(lookup):
    """Resolve saved messages from the news cache or prediction log. Quotes stay literal."""
    if isinstance(lookup, str):
        return lookup
    if not isinstance(lookup, list) or not lookup or not isinstance(lookup[0], str):
        raise ValueError("Invalid message lookup")
    key, *args = lookup
    values = [restore(arg) for arg in args]
    if key in (" · ", ", "):
        return joined(values, key)
    return tr(key, *values)


def snapshot(data):
    """Add optional lookups next to display strings, leaving numeric histories alone."""
    def annotate(row):
        if isinstance(row, list):
            return [annotate(value) for value in row]
        if not isinstance(row, dict):
            return row
        result = {key: annotate(value) for key, value in row.items()}
        messages = {key: value.lookup for key, value in row.items() if isinstance(value, Message)}
        if messages:
            result["messages"] = messages
        return result

    display = {key: data[key] for key in ("subs", "copilot", "warning", "news", "predictions") if key in data}
    return data | annotate(display)
