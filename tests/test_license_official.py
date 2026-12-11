"""LICENSE must equal the official Apache-2.0 text, ignoring only whitespace.

The one permitted difference is the appendix copyright line, which the license
tells the licensor to fill in. The reference file is the unmodified download of
https://www.apache.org/licenses/LICENSE-2.0.txt
(sha256 cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30).
"""

import hashlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
OFFICIAL = HERE / "fixtures" / "apache-2.0.txt"
LICENSE = HERE.parent / "LICENSE"

OFFICIAL_SHA256 = "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30"
PLACEHOLDER = "Copyright [yyyy] [name of copyright owner]"
FILLED = "Copyright 2026 Junhyung Lee"


def _norm(text: str) -> str:
    return " ".join(text.split())


def test_reference_is_the_official_download():
    assert hashlib.sha256(OFFICIAL.read_bytes()).hexdigest() == OFFICIAL_SHA256


def test_license_matches_official_text_ignoring_whitespace():
    official = OFFICIAL.read_text(encoding="utf-8")
    assert PLACEHOLDER in official
    expected = _norm(official.replace(PLACEHOLDER, FILLED))
    actual = _norm(LICENSE.read_text(encoding="utf-8"))
    assert actual == expected
