from datetime import timedelta

from sqlalchemy import func, select

from nyc_pulse.db import ServiceAlertLine
from nyc_pulse.fetcher.service_alerts import parse_service_alerts
from nyc_pulse.web.alerts import active_alerts, importance, with_badges
from tests.conftest import ALERTS_TIME, alerts_fixture, save_alerts_fixture


def test_parse_service_alerts():
    feed_timestamp, alerts = parse_service_alerts(alerts_fixture())
    by_id = {a.id: a for a in alerts}

    assert feed_timestamp == ALERTS_TIME
    assert len(alerts) == 9
    delay = by_id["lmm:alert:281102:26"]
    assert delay.alert_type == "Delays"
    assert delay.lines == ["2"]
    assert delay.title.startswith("[2] trains are running with delays")
    assert "<" not in delay.title  # the plain English text, not the HTML version
    assert delay.periods[0][1] is None  # no end: until further notice


def test_express_variants_map_to_their_line():
    _, alerts = parse_service_alerts(alerts_fixture())
    sixes = next(a for a in alerts if a.id == "lmm:planned_work:36923")
    assert sixes.lines == ["6"]


def test_only_alerts_active_now_are_shown(session_factory):
    save_alerts_fixture(session_factory)
    with session_factory() as session:
        active = active_alerts(session, ALERTS_TIME)
        for_d = active_alerts(session, ALERTS_TIME, line="D")

    ids = [a.id for a in active]
    assert len(active) == 5  # 4 others are planned for later
    assert "lmm:planned_work:37094" not in ids  # J work next weekend
    assert [a.alert_type for a in active[:2]] == ["Delays", "Delays"]  # most serious first
    assert {a.id for a in for_d} == {"lmm:planned_work:36538", "lmm:planned_work:36532"}


def test_stale_alerts_feed_shows_nothing(session_factory):
    save_alerts_fixture(session_factory)
    with session_factory() as session:
        assert active_alerts(session, ALERTS_TIME + timedelta(hours=1)) == []


def test_saving_again_replaces_lines_instead_of_adding(session_factory):
    def count_lines():
        with session_factory() as session:
            return session.scalar(select(func.count()).select_from(ServiceAlertLine))

    save_alerts_fixture(session_factory)
    first = count_lines()
    save_alerts_fixture(session_factory, ALERTS_TIME + timedelta(minutes=2))
    assert first == 9 and count_lines() == first


def test_importance_order():
    assert importance("Planned - Part Suspended") < importance("Delays") < importance("Planned - Reroute")
    assert importance("Station Notice") == 9


def test_badges_in_alert_text_are_ours_and_html_is_escaped():
    html = str(with_badges("No [A] trains, take the [shuttle bus icon] <script>"))
    assert 'class="badge badge-inline line-A"' in html and ">A</span>" in html
    assert "style=" not in html  # colors come from /line-colors.css (our CSP blocks inline styles)
    assert "shuttle bus" in html and "[" not in html
    assert "<script>" not in html and "&lt;script&gt;" in html
