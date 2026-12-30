"""Generate all app icon assets from packaging/assets/logo-source.png.

Usage: python packaging/assets/make_icons.py
Produces:
  app/static/img/logo-256.png   header / general
  app/static/img/logo-48.png    header display size
  app/static/img/logo-512.png   apple-touch / high-res
  app/static/img/favicon.ico    16+32+48 multi-size
  packaging/assets/logo.png     full-res copy for the README
"""
from __future__ import annotations

import pathlib

from PIL import Image

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent
src_path = HERE / "logo-source.png"
out_dir = ROOT / "app" / "static" / "img"
out_dir.mkdir(parents=True, exist_ok=True)

if not src_path.exists():
    raise SystemExit(f"missing {src_path} — save the source logo there first")

img = Image.open(src_path).convert("RGBA")
w, h = img.size
side = min(w, h)
left = (w - side) // 2
top = (h - side) // 2
img = img.crop((left, top, left + side, top + side))

for size in (256, 48, 512):
    img.resize((size, size), Image.LANCZOS).save(out_dir / f"logo-{size}.png")

img.resize((48, 48), Image.LANCZOS).save(
    out_dir / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)]
)
img.save(HERE / "logo.png")
print("icons written to", out_dir, "+", HERE / "logo.png")
