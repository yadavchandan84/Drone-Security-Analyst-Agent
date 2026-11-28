"""Documentation page: report, spec, architecture (with diagrams), testing, README, PDF download."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
MERMAID = re.compile(r"```mermaid\n(.*?)```", re.S)
PAGES = {
    "Report": DOCS / "REPORT.md",
    "Feature spec": DOCS / "FEATURE_SPEC.md",
    "Architecture & design": DOCS / "ARCHITECTURE.md",
    "Testing": DOCS / "TESTING.md",
    "README (setup & running)": ROOT / "README.md",
    "Demo script": DOCS / "DEMO_SCRIPT.md",
}

st.set_page_config(page_title="Documentation Â· Drone Security Analyst Agent", page_icon="ðŸ“„", layout="wide")


def clean(text: str) -> str:
    """Drop notes meant for editing the Markdown files."""
    text = re.sub(r"^> Draft for the PDF submission.*?\n(?:>.*\n)*", "", text, flags=re.M)
    text = re.sub(r"^Diagrams use Mermaid.*?\n(?:\S.*\n)*", "", text, flags=re.M)
    # links to sibling .md files do not resolve in the app; keep the text only
    return re.sub(r"\[([^\]]+)\]\((?:docs/)?[A-Z_]+\.md[^)]*\)", r"**\1**", text)


def render(path: Path) -> None:
    text = clean(path.read_text(encoding="utf-8"))
    pos = 0
    for m in MERMAID.finditer(text):
        st.markdown(text[pos:m.start()])
        png = DOCS / "diagrams" / (hashlib.sha1(m.group(1).encode()).hexdigest()[:10] + ".png")
        if png.exists():
            st.image(str(png), width="stretch")
        else:
            st.code(m.group(1), language="mermaid")
        pos = m.end()
    st.markdown(text[pos:])


with st.sidebar:
    st.header("ðŸ“„ Documentation")
    choice = st.radio("Document", list(PAGES), label_visibility="collapsed")
    pdf = DOCS / "report.pdf"
    if pdf.exists():
        st.download_button("â¬‡ Download full report (PDF)", pdf.read_bytes(), file_name="Drone_Security_Analyst_Agent_Report.pdf",
                           mime="application/pdf", width="stretch")
    st.caption("The live dashboard is on the main page (sidebar â†’ app).")

render(PAGES[choice])
