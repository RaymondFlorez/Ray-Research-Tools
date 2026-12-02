import json

import pytest

from alphalytica.forecast import ledger


def test_append_only_and_tamper_detection(tmp_path):
    p = tmp_path / "f.jsonl"
    ledger.append(dict(forecast_id="a", series="s", value=0.1), p)
    ledger.append(dict(forecast_id="b", series="s", value=0.2, parent_id="a"), p)
    assert ledger.verify(p) == []
    with pytest.raises(ValueError):
        ledger.append(dict(forecast_id="a", series="s", value=0.9), p)  # no silent overwrite
    lines = p.read_text().splitlines()
    rec = json.loads(lines[0])
    rec["value"] = 0.5
    lines[0] = json.dumps(rec, sort_keys=True)
    p.write_text("\n".join(lines) + "\n")
    probs = ledger.verify(p)
    assert any("altered" in x for x in probs)
    with pytest.raises(RuntimeError):
        ledger.append(dict(forecast_id="c", series="s"), p)


def test_repository_ledger_verifies():
    assert ledger.verify() == []
