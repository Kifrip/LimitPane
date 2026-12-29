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


def tr(key, *args):
    original = english[key]
    template = translations.get(key, original)
    # Reject broken translations before substitution. Never parse inserted text again.
    if ("%" in TOKEN.sub("", template)
            or {m[1] for m in TOKEN.finditer(template) if m[1]} != {str(i + 1) for i in range(len(args))}):
        template = original
    return TOKEN.sub(lambda m: str(args[int(m[1]) - 1]) if m[1] else "%", template)
