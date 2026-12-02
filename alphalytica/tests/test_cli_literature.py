import yaml

from alphalytica.cli import main
from alphalytica.paths import ROOT


def test_cli_verify_clean():
    assert main(["verify"]) == 0


def test_literature_db_flags_unverified_entries():
    d = yaml.safe_load(open(ROOT / "data" / "literature" / "literature.yaml"))
    assert len(d) >= 50
    ids = [e["id"] for e in d]
    assert len(ids) == len(set(ids))
    for e in d:
        assert {"authors", "year", "title", "findings", "limitations", "support", "architecture"} <= set(e)
        assert e["verified"] is False  # compiled from model knowledge; must stay flagged until checked
