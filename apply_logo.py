#!/usr/bin/env python3
"""Pasang logo Steward ke dashboard.

Pakai (dari root project steward):
    python apply_logo.py                      # patch src/steward/dashboard.py
    python apply_logo.py path/ke/dashboard.py

Yang dilakukan:
  1. Menambah favicon (SVG data-URI) di <head>
  2. Mengganti ikon perisai kecil di sidebar dengan logo Steward
Skrip aman dijalankan ulang (idempotent) dan membuat backup dashboard.py.bak.
"""
import shutil, sys, urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
target = Path(sys.argv[1] if len(sys.argv) > 1 else "src/steward/dashboard.py")
if not target.exists():
    sys.exit(f"Tidak ketemu: {target}")

svg = " ".join((HERE / "steward-app-icon.svg").read_text().split())
data_uri = "data:image/svg+xml," + urllib.parse.quote(svg, safe="/:=,() ")
data_uri = data_uri.replace(" ", "%20")

FAVICON = f'<link rel="icon" type="image/svg+xml" href="{data_uri}">'
OLD_TITLE = "<title>Steward · Operations</title>"
OLD_MARK = '<span class="brand-mark"><svg class="icon" aria-hidden="true"><use href="#i-shield"></use></svg></span>'
NEW_MARK = f'<span class="brand-mark brand-logo" role="img" aria-label="Steward logo">{svg.replace("<svg ", "<svg width=\"38\" height=\"38\" ", 1)}</span>'
OLD_CSS = ".brand-mark .icon{width:21px;height:21px;stroke-width:2}"
NEW_CSS = OLD_CSS + "@@NL@@" + ".brand-logo{background:none!important;box-shadow:none!important;border-radius:0}.brand-logo svg{display:block;width:38px;height:38px}"

text = target.read_bytes().decode("utf-8")  # newline asli (CRLF) dipertahankan
NL = "\r\n" if "\r\n" in text else "\n"
if "brand-logo" in text:
    sys.exit("Logo sudah terpasang, tidak ada yang diubah.")
for old in (OLD_TITLE, OLD_MARK, OLD_CSS):
    if old not in text:
        sys.exit(f"Pola tidak ditemukan, dashboard.py mungkin sudah berubah:\n  {old[:60]}...")

shutil.copy(target, str(target) + ".bak")
NEW_CSS = NEW_CSS.replace("@@NL@@", NL)
text = text.replace(OLD_TITLE, OLD_TITLE + NL + FAVICON, 1)
text = text.replace(OLD_MARK, NEW_MARK, 1)
text = text.replace(OLD_CSS, NEW_CSS, 1)
target.write_bytes(text.encode("utf-8"))
print(f"OK: logo terpasang di {target} (backup: {target}.bak)")
