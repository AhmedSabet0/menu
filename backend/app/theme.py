"""Turn three brand colours into a full, readable palette for the customer menu."""
import re

HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
FONTS = {"modern": "Inter", "elegant": "Playfair Display", "script": "Kaushan Script"}


def is_hex(value) -> bool:
    return isinstance(value, str) and bool(HEX.match(value))


def _rgb(c: str) -> tuple[int, int, int]:
    return int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16)


def mix(a: str, b: str, t: float) -> str:
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(_rgb(a), _rgb(b)))


def luminance(c: str) -> float:
    ch = [(v / 255 / 12.92) if v / 255 <= 0.03928 else ((v / 255 + 0.055) / 1.055) ** 2.4 for v in _rgb(c)]
    return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2]


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def ensure(color: str, surfaces: list[str], ratio: float) -> str:
    """Nudge a colour towards black or white until it is readable on every surface."""
    def score(c: str) -> float:
        return min(contrast(c, s) for s in surfaces)

    options = [mix(color, target, step / 20) for step in range(21) for target in ("#000000", "#ffffff")]
    return next((c for c in options if score(c) >= ratio), None) or max(options, key=score)


def derive(bg: str, primary: str, accent: str) -> dict:
    dark = luminance(bg) < 0.18
    card = mix(bg, "#ffffff", 0.05 if dark else 0.7)
    ink = ensure(mix(bg, "#ffffff", 0.93) if dark else mix(primary, "#000000", 0.78), [bg, card], 9)
    main = ensure(primary, [bg, card], 1.4)  # fill colour; its text is on_primary
    return {
        "theme": "dark" if dark else "light",
        "bg": bg,
        "card": card,
        "ink": ink,
        "muted": ensure(mix(ink, bg, 0.42), [bg, card], 4.5),
        "line": mix(bg, ink, 0.13),
        "field": mix(card, "#ffffff", 0.04 if dark else 0.6),
        "soft": mix(bg, ink, 0.07),
        "selected": mix(card, main, 0.1),
        "chip": "rgba({},{},{},.88)".format(*_rgb(card)),
        "primary": main,
        "on_primary": max(("#ffffff", "#14110f"), key=lambda c: contrast(c, main)),
        "heading_color": ensure(primary, [bg, card], 4.5),
        "accent": ensure(accent, [bg, card], 4.5),
        "qr_color": ensure(primary, ["#ffffff"], 7),
        "source_colors": {"bg": bg, "primary": primary, "accent": accent},
    }
