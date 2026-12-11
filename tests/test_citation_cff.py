"""CITATION.cff must carry the CFF 1.2.0 required keys and the pinned metadata."""

from pathlib import Path

CFF = Path(__file__).resolve().parent.parent / "CITATION.cff"


def _top_level_scalars() -> dict[str, str]:
    out: dict[str, str] = {}
    for line in CFF.read_text(encoding="utf-8").splitlines():
        if line and not line[0].isspace() and ":" in line and not line.startswith("#"):
            key, _, value = line.partition(":")
            out[key.strip()] = value.strip().strip('"')
    return out


def test_required_keys_cff_1_2_0():
    keys = _top_level_scalars()
    for required in ("cff-version", "message", "title", "authors"):
        assert required in keys, required
    assert keys["cff-version"] == "1.2.0"


def test_pinned_metadata():
    keys = _top_level_scalars()
    assert keys["license"] == "Apache-2.0"
    assert keys["repository-code"] == "https://github.com/espressolee/nocheat-action"
    text = CFF.read_text(encoding="utf-8")
    assert "family-names: Lee" in text and "given-names: Junhyung" in text
