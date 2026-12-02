from alphalytica.dashboard.build import build


def test_dashboard_builds_self_contained():
    path = build()
    html = open(path).read()
    assert "<script" in html and "<script src=" not in html
    for needle in ("Likely too early", "Conditional scenario laboratory", "data-mode=\"public\""):
        assert needle in html
    assert "cdn" not in html.lower()
