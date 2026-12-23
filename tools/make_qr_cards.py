"""Build printable, branded QR table cards (A4 PDF, 4 cards per page).

Usage:
    python tools/make_qr_cards.py backend/app/seeds/lecafecrochet.json \
        --base-url https://qr.example.com --out qr-cards.pdf

Needs: qrcode[pil], Google Chrome / Chromium (headless print to PDF).
Table tokens are read from seeds/private/<same file name> (ignored by git), so the
printed cards match the tables created by `python -m app.import_menu`. Without that
file, print the cards from the app instead: Admin > Tables & QR.
"""
import argparse
import base64
import io
import json
import shutil
import subprocess
import tempfile
from html import escape
from pathlib import Path

import qrcode

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "backend" / "app" / "static"


def hex_rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def qr_data_uri(url: str, color: str) -> str:
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_Q, box_size=20, border=1)
    qr.add_data(url)
    # Plain square modules: the most reliable to scan with any phone camera
    img = qr.make_image(fill_color=hex_rgb(color), back_color=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def file_uri(rel_url: str | None) -> str:
    """Map /static/... URLs from the seed to local files."""
    if not rel_url:
        return ""
    return (STATIC / rel_url.removeprefix("/static/")).as_uri()


def build_html(seed: dict, base_url: str) -> str:
    t = seed["tenant"]
    b = t.get("branding", {})
    p, a, bg = b.get("primary", "#0d3b2e"), b.get("accent", "#b8935a"), b.get("bg", "#f6f1e6")
    ink = b.get("ink", p) if b.get("theme") == "dark" else p
    qr_color = b.get("qr_color", p)
    title = b.get("card_title", p)
    head_font = b.get("heading_font", "Playfair Display")
    logo = file_uri(b.get("logo_wide_url") or b.get("logo_url"))
    bg_img = file_uri(b.get("background_url"))
    overlay = "linear-gradient(rgba(10,10,10,.82), rgba(10,10,10,.9)), " if b.get("theme") == "dark" else ""
    en = json.loads((STATIC / "i18n" / "en.json").read_text(encoding="utf-8"))
    ar = json.loads((STATIC / "i18n" / "ar.json").read_text(encoding="utf-8"))
    fonts = (STATIC / "css" / "fonts.css").read_text().replace("url(/static/", f"url({STATIC.as_uri()}/")

    cards = []
    for tbl in seed["tables"]:
        url = f"{base_url.rstrip('/')}/m/{tbl['token']}"
        cards.append(f"""
        <div class="card">
          {f'<img class="logo" src="{logo}">' if logo else ''}
          {'' if b.get('hide_name') else f'<div class="name">{escape(t["name"])}</div>'}
          <div class="tag">{escape(b.get('tagline', ''))}</div>
          <div class="qr"><img src="{qr_data_uri(url, qr_color)}"></div>
          <div class="tlabel">{escape(en['table'])} · {escape(ar['table'])}</div>
          <div class="tnum">{escape(tbl['number'])}</div>
          <div class="cta">{escape(en['scan_to_order'])}</div>
          <div class="cta ar">{escape(ar['scan_to_order'])}</div>
          {f'<div class="ig">@{escape(b["instagram"])}</div>' if b.get('instagram') else ''}
        </div>""")

    pages = ["".join(cards[i:i + 4]) for i in range(0, len(cards), 4)]
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
{fonts}
@page {{ size: A4; margin: 0; }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; font-family: Inter, Tajawal, sans-serif; }}
.page {{ width: 210mm; height: 297mm; display: grid; grid-template-columns: 1fr 1fr; grid-template-rows: 1fr 1fr;
  page-break-after: always; }}
.card {{ position: relative; display: flex; flex-direction: column; align-items: center; justify-content: center;
  text-align: center; padding: 8mm 8mm; color: {ink};
  background: {overlay}url('{bg_img}') center/cover, {bg};
  outline: 0.2mm dashed #c9c1ae; outline-offset: -0.1mm; }}
.card::before {{ content: ""; position: absolute; inset: 5mm; border: 0.5mm solid {a}; border-radius: 3mm; pointer-events: none; }}
.logo {{ height: {b.get("card_logo_height", "10mm")}; margin-bottom: 2.5mm; }}
.name {{ font: 700 7.4mm/1.05 "{head_font}", "Playfair Display", serif; letter-spacing: .2mm; color: {title}; }}
.tag {{ font: italic 500 4mm "Playfair Display", serif; color: {a}; margin-top: .6mm; }}
.qr {{ margin: 4.5mm 0 3.5mm; padding: 2.4mm; background: #fff; border-radius: 3.5mm;
  box-shadow: 0 0 0 0.45mm {a}; }}
.qr img {{ width: 46mm; height: 46mm; display: block; }}
.tlabel {{ font: 600 2.9mm Inter, Tajawal, sans-serif; letter-spacing: .9mm; text-transform: uppercase; color: {a}; }}
.tnum {{ font: 700 13mm/1 "Playfair Display", serif; margin: .3mm 0 2.2mm; color: {title}; }}
.cta {{ font: 600 3.3mm Inter, sans-serif; }}
.cta.ar {{ font: 700 3.6mm Tajawal, sans-serif; direction: rtl; margin-top: .6mm; }}
.ig {{ font: 500 2.6mm Inter, sans-serif; color: {a}; margin-top: 2.2mm; letter-spacing: .3mm; }}
</style></head><body>{"".join(f'<div class="page">{pg}</div>' for pg in pages)}</body></html>"""


def load_seed(path: Path) -> dict:
    seed = json.loads(path.read_text(encoding="utf-8"))
    private = path.parent / "private" / path.name
    tokens = json.loads(private.read_text(encoding="utf-8")).get("table_tokens", {}) if private.is_file() else {}
    for t in seed["tables"]:
        t["token"] = t.get("token") or tokens.get(str(t["number"]))
    missing = [t["number"] for t in seed["tables"] if not t["token"]]
    if missing:
        raise SystemExit(f"No token for tables {', '.join(missing)}. Add them to {private}, "
                         "or print the cards from the app: Admin > Tables & QR")
    return seed


def find_chrome() -> str:
    for name in ("google-chrome", "chromium", "chromium-browser", "chrome"):
        path = shutil.which(name)
        if path:
            return path
    raise SystemExit("Chrome/Chromium not found")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("seed")
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--out", default="qr-cards.pdf")
    args = ap.parse_args()
    seed = load_seed(Path(args.seed))
    with tempfile.TemporaryDirectory() as tmp:
        html = Path(tmp) / "cards.html"
        html.write_text(build_html(seed, args.base_url), encoding="utf-8")
        out = Path(args.out).resolve()
        subprocess.run([find_chrome(), "--headless=new", "--no-sandbox", "--disable-gpu",
                        "--allow-file-access-from-files", "--no-pdf-header-footer",
                        f"--print-to-pdf={out}", html.as_uri()], check=True, capture_output=True)
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
