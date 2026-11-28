"""Build docs/report.pdf from REPORT.md, with ARCHITECTURE.md and TESTING.md as appendices.

Mermaid diagrams are rendered to PNG through the public mermaid.ink service and cached in
docs/diagrams/, so later builds work offline.

    pip install markdown xhtml2pdf
    python scripts/build_report.py
"""
from __future__ import annotations

import base64
import hashlib
import re
import urllib.request
from pathlib import Path

import markdown
from xhtml2pdf import pisa

DOCS = Path(__file__).resolve().parents[1] / "docs"
DIAGRAMS = DOCS / "diagrams"
MERMAID = re.compile(r"```mermaid\n(.*?)```", re.S)

CSS = """
@page { size: A4; margin: 1.6cm 1.5cm; @frame footer { -pdf-frame-content: footer; bottom: 0.6cm; height: 0.6cm; } }
body { font-family: Helvetica; font-size: 9.5pt; line-height: 1.35; color: #1a1a1a; }
h1 { font-size: 18pt; color: #0b3d6b; border-bottom: 1.5px solid #0b3d6b; padding-bottom: 3px; }
h2 { font-size: 13pt; color: #0b3d6b; margin-top: 14px; }
h3 { font-size: 11pt; color: #333; }
code { font-family: Courier; font-size: 8.5pt; background: #f2f2f2; }
pre { font-family: Courier; font-size: 7.5pt; background: #f4f6f8; border: 0.5px solid #ccd; padding: 5px; }
table { border-collapse: collapse; width: 100%; margin: 4px 0 8px 0; }
th { background: #e3ebf3; font-weight: bold; }
th, td { border: 0.5px solid #9aa; padding: 3px; font-size: 8pt; vertical-align: top; }
blockquote { color: #8a5a00; background: #fff7e0; padding: 4px; border-left: 3px solid #e0a000; }
.pb { page-break-before: always; }
img { zoom: 60%; }
"""


def render_mermaid(src: str) -> str:
    """Return a relative PNG path for a Mermaid diagram (cached by content hash)."""
    DIAGRAMS.mkdir(exist_ok=True)
    name = hashlib.sha1(src.encode()).hexdigest()[:10] + ".png"
    out = DIAGRAMS / name
    if not out.exists():
        code = base64.urlsafe_b64encode(src.encode()).decode()
        req = urllib.request.Request(f"https://mermaid.ink/img/{code}?type=png&bgColor=FFFFFF&width=1400",
                                     headers={"User-Agent": "Mozilla/5.0"})
        out.write_bytes(urllib.request.urlopen(req, timeout=60).read())
    return str(out)


def md_to_html(text: str) -> str:
    # notes meant for the Markdown editions only
    text = re.sub(r"^> Draft for the PDF submission.*?\n(?:>.*\n)*", "", text, flags=re.M)
    text = re.sub(r"^Diagrams use Mermaid.*?\n(?:\S.*\n)*", "", text, flags=re.M)
    text = MERMAID.sub(lambda m: f"\n\n![diagram]({render_mermaid(m.group(1))})\n\n", text)
    # the built-in PDF font (Helvetica) has no glyphs for these
    for k, v in {"→": "->", "←": "<-", "≤": "<=", "≥": ">=", "≈": "~", "✓": "yes"}.items():
        text = text.replace(k, v)
    # links to sibling docs point at the appendices inside the PDF
    text = re.sub(r"\]\((?:docs/)?(ARCHITECTURE|TESTING|FEATURE_SPEC)\.md\)", r"](#\1)", text)
    return markdown.markdown(text, extensions=["tables", "fenced_code", "sane_lists"])


def main() -> None:
    parts = [md_to_html((DOCS / "REPORT.md").read_text(encoding="utf-8"))]
    for i, name in enumerate(["FEATURE_SPEC", "ARCHITECTURE", "TESTING"], start=1):
        body = md_to_html((DOCS / f"{name}.md").read_text(encoding="utf-8"))
        parts.append(f'<div class="pb"><a name="{name}"></a><p><b>Appendix {chr(64 + i)}</b></p>{body}</div>')
    html = (f"<html><head><meta charset='utf-8'><style>{CSS}</style></head><body>{''.join(parts)}"
            "<div id='footer' style='text-align:right;font-size:7pt;color:#888'>Drone Security Analyst Agent"
            " &middot; page <pdf:pagenumber/></div></body></html>")
    out = DOCS / "report.pdf"
    with out.open("wb") as fh:
        result = pisa.CreatePDF(html, dest=fh, encoding="utf-8")
    if result.err:
        raise SystemExit(f"PDF build failed with {result.err} error(s)")
    print(f"Wrote {out} ({out.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
