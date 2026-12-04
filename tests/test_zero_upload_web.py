"""Security & zero-upload architecture tests for the client-side browser observatory (`web/`)."""

from __future__ import annotations

import re
from pathlib import Path

WEB_DIR = Path(__file__).resolve().parents[1] / "web"

FORBIDDEN_PATTERNS = [
    re.compile(r"""(?i)\bmethod\s*:\s*['"](?:POST|PUT|PATCH)['"]"""),
    re.compile(r"""(?i)\.open\s*\(\s*['"](?:POST|PUT|PATCH)['"]"""),
    re.compile(r"""\bnavigator\s*\.\s*sendBeacon\s*\("""),
    re.compile(r"""\bnew\s+WebSocket\s*\("""),
    re.compile(r"""(?i)<form\b[^>]*method\s*=\s*['"]post['"]"""),
    re.compile(r"""(?i)<script\b[^>]*src\s*=\s*['"]https?://"""),
]


def test_web_observatory_strictly_enforces_zero_upload_csp_and_no_exfil_sinks() -> None:
    index_html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    app_js = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    # Strict CSP meta tag present
    assert 'http-equiv="Content-Security-Policy"' in index_html
    assert "form-action 'none'" in index_html
    assert "script-src 'self'" in index_html
    assert "connect-src 'self' https://rekor.sigstore.dev" in index_html

    # Zero inline script blocks in index.html
    assert not re.search(r"(?i)<script(?![^>]*\bsrc=)[^>]*>", index_html)

    # Zero mutating / exfiltration network sinks in HTML or JS
    for pat in FORBIDDEN_PATTERNS:
        assert not pat.search(index_html), f"Forbidden pattern {pat.pattern} found in index.html"
        assert not pat.search(app_js), f"Forbidden pattern {pat.pattern} found in app.js"
