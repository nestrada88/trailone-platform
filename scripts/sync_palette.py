#!/usr/bin/env python3
"""Generate/check the UI CSS from the TrailOne palette files.

Authority: brand/visual-identity/color/trailone.palette.json in
nestrada88/trailone-brand-context (main 76b62aa, SHA-256 9b146dca...e554).
frontend/brand/trailone.palette.json must be a byte-identical copy; its
source images T1001-T1004 and their hashes live in that repository.

1. brand/trailone.palette.json (approved, immutable) -> src/palette.css
2. brand/trailone.ui-palette.json (Forest Dusk scheme)  -> src/ui-palette.css
   Every UI token must reproduce from its declared base-color mix, and every
   declared WCAG contrast requirement must hold.

Usage: python scripts/sync_palette.py [--check]
"""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BRAND = ROOT / "frontend" / "brand"
SOURCE = BRAND / "trailone.palette.json"
EXPECTED_SOURCE_HASH = "9b146dca89cf77d107d7efe48c9cb786738c6fdf9fbd57f1a2f470b0e2d8e554"
OUTPUT = ROOT / "frontend" / "src" / "palette.css"
UI_SOURCE = BRAND / "trailone.ui-palette.json"
UI_OUTPUT = ROOT / "frontend" / "src" / "ui-palette.css"
UI_TOKENS = ["bg", "surface", "surface_alt", "field", "text", "text_2", "border", "divider",
             "primary", "primary_hover", "on_primary", "accent", "focus", "selected"]


class PaletteError(Exception):
    pass


def _hash_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _check_pin(path: Path, actual: str) -> None:
    pin = path.with_name(path.name + ".sha256")
    if not pin.exists() or pin.read_text().split()[0] != actual:
        raise PaletteError(f"{pin.name} does not match {path.name} ({actual})")


def _channels(hex_value: str) -> list:
    return [int(hex_value[i:i + 2], 16) for i in (1, 3, 5)]


def _linear(c: int) -> float:
    x = c / 255
    return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4


def _encode(v: float) -> int:
    x = 12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055
    return max(0, min(255, round(255 * x)))


def mix(a: str, b: str, t: float) -> str:
    pa, pb = _channels(a), _channels(b)
    return "#" + "".join(f"{_encode((1 - t) * _linear(x) + t * _linear(y)):02X}" for x, y in zip(pa, pb))


def luminance(hex_value: str) -> float:
    r, g, b = (_linear(c) for c in _channels(hex_value))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def brand_css() -> tuple:
    actual = _hash_file(SOURCE)
    if actual != EXPECTED_SOURCE_HASH:
        raise PaletteError(f"canonical palette checksum mismatch: {actual}")
    _check_pin(SOURCE, actual)
    spec = json.loads(SOURCE.read_text("utf-8"))
    if spec.get("version") != "1.0.0" or spec.get("status") != "APPROVED":
        raise PaletteError("unexpected palette status/version")
    colors = spec["colors"]
    expected = ["forest", "mountain", "mountain_dark", "sage", "ochre", "sandstone", "ivory", "canvas"]
    if list(colors) != expected:
        raise PaletteError("unexpected canonical token inventory")
    for token in expected:
        hex_value = colors[token]["hex"]
        if hex_value.upper() != hex_value or _channels(hex_value) != list(colors[token]["rgb"]):
            raise PaletteError(f"invalid HEX/RGB at {token}")
    lines = ["/* GENERATED FILE — DO NOT EDIT. Source: brand/trailone.palette.json v1.0.0. */", ":root {"]
    lines += [f"  --trailone-{key.replace('_', '-')}: {colors[key]['hex']};" for key in expected]
    lines += ["}", ""]
    return "\n".join(lines), {key: colors[key]["hex"] for key in expected}


def ui_css(base: dict) -> str:
    _check_pin(UI_SOURCE, _hash_file(UI_SOURCE))
    spec = json.loads(UI_SOURCE.read_text("utf-8"))
    if spec.get("id") != "forest-dusk" or spec["base_palette"]["sha256"] != EXPECTED_SOURCE_HASH:
        raise PaletteError("UI scheme id or base palette reference mismatch")
    tokens = spec["tokens"]
    if list(tokens) != UI_TOKENS:
        raise PaletteError("unexpected UI token inventory")
    for name, token in tokens.items():
        src = token["from"]
        derived = base[src[0]] if len(src) == 1 else mix(base[src[0]], base[src[1]], src[2])
        if token["hex"] != derived:
            raise PaletteError(f"UI token {name}: declared {token['hex']}, derivation gives {derived}")
    for fg, bg, minimum in spec["contrast_requirements"]:
        ratio = contrast(tokens[fg]["hex"], tokens[bg]["hex"])
        if ratio + 1e-9 < minimum:
            raise PaletteError(f"contrast {fg} on {bg} = {ratio:.2f}, required {minimum}")
    scheme = spec["id"]
    lines = [f"/* GENERATED FILE — DO NOT EDIT. Source: brand/trailone.ui-palette.json "
             f"({spec['name']} v{spec['version']}, {spec['status']}). */", ":root {"]
    lines += [f"  --{scheme}-{name.replace('_', '-')}: {token['hex']};" for name, token in tokens.items()]
    lines += ["}", ""]
    return "\n".join(lines)


def main() -> int:
    try:
        brand_text, base = brand_css()
        outputs = {OUTPUT: brand_text, UI_OUTPUT: ui_css(base)}
    except PaletteError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if "--check" in sys.argv:
        stale = [p for p, text in outputs.items() if not p.exists() or p.read_text("utf-8") != text]
        for path in stale:
            print(f"ERROR: {path.relative_to(ROOT)} is not synchronized", file=sys.stderr)
        if stale:
            return 1
        print("PASS: palettes, derivations, contrast requirements and generated CSS match")
        return 0
    for path, text in outputs.items():
        path.write_text(text, "utf-8", newline="\n")
        print(f"Generated {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
