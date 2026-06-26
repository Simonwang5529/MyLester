from __future__ import annotations
import pathlib, tempfile, json, pytest
from mypeice.agents.investment.storage import InvestmentStore
from mypeice.agents.investment.world_model_store import WorldModelStore


def _store() -> WorldModelStore:
    d = tempfile.mkdtemp()
    base = InvestmentStore(db_path=pathlib.Path(d) / "test.db")
    return WorldModelStore(store=base)


# ── price_bars_30m ──────────────────────────────────────────────────────────

def test_upsert_bars_stores_rows() -> None:
    s = _store()
    rows = [
        {"bar_time": "2026-05-01T09:30:00", "open": 100.0, "high": 101.0,
         "low": 99.5, "close": 100.5, "volume": 1_000_000},
        {"bar_time": "2026-05-01T10:00:00", "open": 100.5, "high": 102.0,
         "low": 100.0, "close": 101.5, "volume": 800_000},
    ]
    s.upsert_bars("AAPL", rows)
    with s.store.connect() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM price_bars_30m WHERE ticker='AAPL'"
        ).fetchone()[0]
    assert count == 2

def test_upsert_bars_ignores_duplicates() -> None:
    s = _store()
    row = {"bar_time": "2026-05-01T09:30:00", "open": 100.0, "high": 101.0,
           "low": 99.5, "close": 100.5, "volume": 1_000_000}
    s.upsert_bars("AAPL", [row])
    s.upsert_bars("AAPL", [row])
    with s.store.connect() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM price_bars_30m WHERE ticker='AAPL'"
        ).fetchone()[0]
    assert count == 1

def test_latest_bar_time_none_when_empty() -> None:
    s = _store()
    assert s.latest_bar_time("NVDA") is None

def test_latest_bar_time_returns_max() -> None:
    s = _store()
    rows = [
        {"bar_time": "2026-05-01T09:30:00", "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1},
        {"bar_time": "2026-05-02T09:30:00", "open": 2.0, "high": 2.0, "low": 2.0, "close": 2.0, "volume": 1},
    ]
    s.upsert_bars("NVDA", rows)
    assert s.latest_bar_time("NVDA") == "2026-05-02T09:30:00"

def test_get_bars_returns_range() -> None:
    s = _store()
    rows = [
        {"bar_time": f"2026-05-0{i}T09:30:00", "open": float(i), "high": float(i),
         "low": float(i), "close": float(i), "volume": i}
        for i in range(1, 5)
    ]
    s.upsert_bars("QQQ", rows)
    result = s.get_bars("QQQ", from_time="2026-05-02T00:00:00", to_time="2026-05-03T23:59:59")
    assert len(result) == 2
    assert result[0]["bar_time"] == "2026-05-02T09:30:00"

# ── news_log ────────────────────────────────────────────────────────────────

def test_save_news_stores_events() -> None:
    s = _store()
    events = [
        {"ticker": "NVDA", "published_at": "2026-05-01T10:00:00Z",
         "source": "Reuters", "title": "Nvidia beats estimates",
         "direction": "bullish"},
    ]
    s.save_news(events)
    with s.store.connect() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM news_log WHERE ticker='NVDA'"
        ).fetchone()[0]
    assert count == 1

def test_save_news_deduplicates() -> None:
    s = _store()
    event = {"ticker": "AAPL", "published_at": "2026-05-01T10:00:00Z",
              "source": "Bloomberg", "title": "Apple event announced",
              "direction": "neutral"}
    s.save_news([event, event])
    with s.store.connect() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM news_log WHERE ticker='AAPL'"
        ).fetchone()[0]
    assert count == 1

def test_get_news_returns_for_ticker() -> None:
    s = _store()
    s.save_news([
        {"ticker": "MSFT", "published_at": "2026-05-01T10:00:00Z",
         "source": "CNBC", "title": "MSFT cloud growth", "direction": "bullish"},
        {"ticker": "GOOGL", "published_at": "2026-05-01T11:00:00Z",
         "source": "WSJ", "title": "Google AI update", "direction": "neutral"},
    ])
    result = s.get_news("MSFT")
    assert len(result) == 1
    assert result[0]["ticker"] == "MSFT"

# ── world_model_analysis ────────────────────────────────────────────────────

def test_save_analysis_returns_id() -> None:
    s = _store()
    analysis_id = s.save_analysis(
        ticker="AAPL", as_of="2026-06-03", stage="anticipation",
        confidence=0.75, decision="add_small",
        dominant_drivers=["pre_event_window"],
        probes={"price_probe": {"above_20dma": True}},
        holding_horizon="swing_core", portfolio_role="core",
    )
    assert analysis_id.startswith("2026-06-03_")
    assert "AAPL" in analysis_id

def test_save_analysis_persisted() -> None:
    s = _store()
    s.save_analysis(
        ticker="NVDA", as_of="2026-06-03", stage="extension",
        confidence=0.6, decision="do_not_chase",
        dominant_drivers=["overextended"],
        probes={}, holding_horizon="long_term", portfolio_role="core",
    )
    rows = s.get_analyses_for_date("2026-06-03")
    assert len(rows) == 1
    assert rows[0]["ticker"] == "NVDA"
    assert rows[0]["stage"] == "extension"

def test_get_unscored_analyses_excludes_scored() -> None:
    s = _store()
    aid = s.save_analysis(
        ticker="AAPL", as_of="2026-06-02", stage="anticipation",
        confidence=0.7, decision="hold",
        dominant_drivers=[], probes={},
        holding_horizon="swing_core", portfolio_role="core",
    )
    unscored = s.get_unscored_analyses(before_date="2026-06-03")
    assert any(r["id"] == aid for r in unscored)
    s.save_outcome(analysis_id=aid, evaluated_at="2026-06-03",
                   stage_then="anticipation", stage_now="confirmation",
                   outcome="confirmed", delta_price_pct=2.5, notes="")
    unscored_after = s.get_unscored_analyses(before_date="2026-06-03")
    assert not any(r["id"] == aid for r in unscored_after)

# ── stage_outcomes ──────────────────────────────────────────────────────────

def test_save_outcome_stored() -> None:
    s = _store()
    aid = s.save_analysis(
        ticker="MSFT", as_of="2026-06-02", stage="anticipation",
        confidence=0.8, decision="add",
        dominant_drivers=["pre_event_window"], probes={},
        holding_horizon="swing_core", portfolio_role="core",
    )
    s.save_outcome(
        analysis_id=aid, evaluated_at="2026-06-03",
        stage_then="anticipation", stage_now="confirmation",
        outcome="confirmed", delta_price_pct=3.1, notes="catalyst hit",
    )
    with s.store.connect() as conn:
        row = conn.execute(
            "SELECT * FROM stage_outcomes WHERE analysis_id=?", (aid,)
        ).fetchone()
    assert row is not None
    assert row["outcome"] == "confirmed"
    assert abs(row["delta_price_pct"] - 3.1) < 0.01

def test_get_recent_outcomes() -> None:
    s = _store()
    aid = s.save_analysis(
        ticker="TSLA", as_of="2026-06-02", stage="repair",
        confidence=0.4, decision="hold",
        dominant_drivers=[], probes={},
        holding_horizon="long_term", portfolio_role="core",
    )
    s.save_outcome(
        analysis_id=aid, evaluated_at="2026-06-03",
        stage_then="repair", stage_now="repair",
        outcome="drifted", delta_price_pct=-1.2, notes="",
    )
    outcomes = s.get_recent_outcomes(days=7)
    assert len(outcomes) >= 1
    assert outcomes[0]["ticker"] == "TSLA"


# ── interpreted_events ──────────────────────────────────────────────────────


def test_save_interpreted_event_returns_id() -> None:
    s = _store()
    eid, was_inserted = s.save_interpreted_event(
        as_of="2026-06-03",
        event_type="earnings",
        affected_tickers=["NVDA"],
        direction="bullish",
        confidence="high",
        time_horizon="1-2d",
        money_type="institutional",
        expected_mechanism="gap_up",
        invalidators=["price fails to hold above event-day high"],
        source_title="NVDA beats Q2 estimates",
        source_url="",
        raw_json={"ticker": "NVDA", "title": "NVDA beats Q2 estimates"},
    )
    assert len(eid) == 16
    assert was_inserted is True


def test_save_interpreted_event_deduplicates() -> None:
    s = _store()
    kwargs = dict(
        as_of="2026-06-03", event_type="earnings", affected_tickers=["NVDA"],
        direction="bullish", confidence="high", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="gap_up",
        invalidators=[], source_title="NVDA beats", source_url="", raw_json={},
    )
    id1, inserted1 = s.save_interpreted_event(**kwargs)
    id2, inserted2 = s.save_interpreted_event(**kwargs)
    assert id1 == id2
    assert inserted1 is True
    assert inserted2 is False
    with s.store.connect() as conn:
        count = conn.execute("SELECT COUNT(*) FROM interpreted_events").fetchone()[0]
    assert count == 1


def test_get_events_for_tickers_filters_correctly() -> None:
    s = _store()
    s.save_interpreted_event(
        as_of="2026-06-03", event_type="earnings", affected_tickers=["NVDA", "QQQ"],
        direction="bullish", confidence="high", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="gap_up",
        invalidators=[], source_title="NVDA beats", source_url="", raw_json={},
    )
    s.save_interpreted_event(
        as_of="2026-06-03", event_type="macro_rates", affected_tickers=["QQQ"],
        direction="bearish", confidence="medium", time_horizon="1-2w",
        money_type="institutional", expected_mechanism="drift_down",
        invalidators=[], source_title="Fed hikes", source_url="", raw_json={},
    )
    nvda_events = s.get_events_for_tickers(["NVDA"], as_of="2026-06-03")
    assert len(nvda_events) == 1
    assert nvda_events[0]["event_type"] == "earnings"

    qqq_events = s.get_events_for_tickers(["QQQ"], as_of="2026-06-03")
    assert len(qqq_events) == 2


def test_get_events_for_tickers_decodes_json_fields() -> None:
    s = _store()
    s.save_interpreted_event(
        as_of="2026-06-03", event_type="regulation", affected_tickers=["GOOGL"],
        direction="bearish", confidence="medium", time_horizon="1-3m",
        money_type="institutional", expected_mechanism="drift_down",
        invalidators=["ruling reversed", "DOJ drops case"],
        source_title="Google antitrust ruling", source_url="", raw_json={"x": 1},
    )
    events = s.get_events_for_tickers(["GOOGL"], as_of="2026-06-03")
    assert isinstance(events[0]["affected_tickers"], list)
    assert "GOOGL" in events[0]["affected_tickers"]
    assert isinstance(events[0]["invalidators"], list)
    assert len(events[0]["invalidators"]) == 2


def test_get_events_for_date() -> None:
    s = _store()
    s.save_interpreted_event(
        as_of="2026-06-02", event_type="earnings", affected_tickers=["MSFT"],
        direction="bullish", confidence="high", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="gap_up",
        invalidators=[], source_title="MSFT beats", source_url="", raw_json={},
    )
    s.save_interpreted_event(
        as_of="2026-06-03", event_type="earnings", affected_tickers=["AAPL"],
        direction="bullish", confidence="high", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="gap_up",
        invalidators=[], source_title="AAPL beats", source_url="", raw_json={},
    )
    june2 = s.get_events_for_date("2026-06-02")
    assert len(june2) == 1
    assert june2[0]["affected_tickers"] == ["MSFT"]


def test_get_recent_interpreted_events_returns_all_recent_tickers() -> None:
    s = _store()
    s.save_interpreted_event(
        as_of="2026-06-01", event_type="earnings", affected_tickers=["OLD"],
        direction="bullish", confidence="high", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="gap_up",
        invalidators=[], source_title="old event", source_url="", raw_json={},
    )
    s.save_interpreted_event(
        as_of="2026-06-05", event_type="earnings", affected_tickers=["SMLL", "QQQ"],
        direction="bullish", confidence="high", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="gap_up",
        invalidators=[], source_title="small-name event", source_url="", raw_json={},
    )
    events = s.get_recent_interpreted_events(days=2, as_of="2026-06-05")
    tickers = {ticker for event in events for ticker in event["affected_tickers"]}
    assert "SMLL" in tickers
    assert "OLD" not in tickers


# ── world_model_analysis: interpreted_event_ids ─────────────────────────────

def test_save_analysis_with_event_ids() -> None:
    s = _store()
    eid, _ = s.save_interpreted_event(
        as_of="2026-06-03", event_type="earnings", affected_tickers=["NVDA"],
        direction="bullish", confidence="high", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="gap_up",
        invalidators=[], source_title="NVDA beats", source_url="", raw_json={},
    )
    aid = s.save_analysis(
        ticker="NVDA", as_of="2026-06-03", stage="anticipation",
        confidence=0.8, decision="add_small",
        dominant_drivers=["pre_event_window"],
        probes={}, holding_horizon="swing_core", portfolio_role="core",
        interpreted_event_ids=[eid],
    )
    rows = s.get_analyses_for_date("2026-06-03")
    assert len(rows) == 1
    assert rows[0]["interpreted_event_ids"] == [eid]


def test_save_analysis_without_event_ids_defaults_empty() -> None:
    s = _store()
    s.save_analysis(
        ticker="MSFT", as_of="2026-06-03", stage="neutral",
        confidence=0.5, decision="hold",
        dominant_drivers=[], probes={},
        holding_horizon="long_term", portfolio_role="core",
    )
    rows = s.get_analyses_for_date("2026-06-03")
    assert rows[0]["interpreted_event_ids"] == []


def test_get_unscored_analyses_includes_event_ids() -> None:
    s = _store()
    eid, _ = s.save_interpreted_event(
        as_of="2026-06-02", event_type="macro_rates", affected_tickers=["QQQ"],
        direction="bearish", confidence="medium", time_horizon="1-2w",
        money_type="institutional", expected_mechanism="sector_rotation",
        invalidators=[], source_title="Fed hikes", source_url="", raw_json={},
    )
    s.save_analysis(
        ticker="QQQ", as_of="2026-06-02", stage="repair",
        confidence=0.4, decision="hold",
        dominant_drivers=["macro_headwind"], probes={},
        holding_horizon="long_term", portfolio_role="core",
        interpreted_event_ids=[eid],
    )
    unscored = s.get_unscored_analyses(before_date="2026-06-03")
    assert len(unscored) == 1
    assert unscored[0]["interpreted_event_ids"] == [eid]


# ── stage_outcomes: expanded fields ─────────────────────────────────────────

def test_save_outcome_with_expanded_fields() -> None:
    s = _store()
    aid = s.save_analysis(
        ticker="NVDA", as_of="2026-06-02", stage="anticipation",
        confidence=0.8, decision="add",
        dominant_drivers=["pre_event_window"], probes={},
        holding_horizon="swing_core", portfolio_role="core",
    )
    s.save_outcome(
        analysis_id=aid, evaluated_at="2026-06-03",
        stage_then="anticipation", stage_now="confirmation",
        outcome="confirmed", delta_price_pct=4.2, notes="",
        event_judgment_correct=True, pnl_if_acted=4.2, invalidator_triggered=False,
    )
    with s.store.connect() as conn:
        row = conn.execute(
            "SELECT * FROM stage_outcomes WHERE analysis_id=?", (aid,)
        ).fetchone()
    assert row["event_judgment_correct"] == 1
    assert abs(row["pnl_if_acted"] - 4.2) < 0.01
    assert row["invalidator_triggered"] == 0


def test_save_outcome_expanded_fields_default_to_null() -> None:
    s = _store()
    aid = s.save_analysis(
        ticker="MSFT", as_of="2026-06-02", stage="neutral",
        confidence=0.5, decision="hold",
        dominant_drivers=[], probes={},
        holding_horizon="long_term", portfolio_role="core",
    )
    s.save_outcome(
        analysis_id=aid, evaluated_at="2026-06-03",
        stage_then="neutral", stage_now="neutral",
        outcome="confirmed", delta_price_pct=0.5, notes="",
    )
    with s.store.connect() as conn:
        row = conn.execute(
            "SELECT * FROM stage_outcomes WHERE analysis_id=?", (aid,)
        ).fetchone()
    assert row["event_judgment_correct"] is None
    assert row["pnl_if_acted"] is None
    assert row["invalidator_triggered"] is None


def test_get_recent_outcomes_includes_expanded_fields() -> None:
    s = _store()
    aid = s.save_analysis(
        ticker="TSLA", as_of="2026-06-02", stage="extension",
        confidence=0.6, decision="do_not_chase",
        dominant_drivers=[], probes={},
        holding_horizon="long_term", portfolio_role="core",
    )
    s.save_outcome(
        analysis_id=aid, evaluated_at="2026-06-03",
        stage_then="extension", stage_now="exhaustion",
        outcome="invalidated", delta_price_pct=-2.1, notes="",
        event_judgment_correct=False, pnl_if_acted=None, invalidator_triggered=None,
    )
    outcomes = s.get_recent_outcomes(days=7)
    assert len(outcomes) == 1
    assert outcomes[0]["event_judgment_correct"] == 0
    assert outcomes[0]["pnl_if_acted"] is None


# ── raw_observations ─────────────────────────────────────────────────────────

def test_save_observation_stores_row() -> None:
    s = _store()
    s.save_observation(
        source_type="news",
        ticker="NVDA",
        published_at="2026-06-03T09:00:00Z",
        source="Reuters",
        title="NVDA beats estimates",
        url="https://reuters.com/nvda",
        author="",
        raw_text="",
        summary="",
        tickers_mentioned=["NVDA"],
        credibility_score=0.8,
        sentiment="bullish",
        raw_json={"ticker": "NVDA"},
    )
    with s.store.connect() as conn:
        count = conn.execute("SELECT COUNT(*) FROM raw_observations").fetchone()[0]
    assert count == 1


def test_save_observation_deduplicates() -> None:
    s = _store()
    kwargs = dict(
        source_type="news",
        ticker="AAPL",
        published_at="2026-06-03T09:00:00Z",
        source="Bloomberg",
        title="Apple event announced",
        url="",
        author="",
        raw_text="",
        summary="",
        tickers_mentioned=["AAPL"],
        credibility_score=0.7,
        sentiment="neutral",
        raw_json={},
    )
    s.save_observation(**kwargs)
    s.save_observation(**kwargs)
    with s.store.connect() as conn:
        count = conn.execute("SELECT COUNT(*) FROM raw_observations").fetchone()[0]
    assert count == 1


def test_get_observations_for_ticker() -> None:
    s = _store()
    s.save_observation(
        source_type="sec_filing", ticker="MSFT",
        published_at="2026-06-03T10:00:00Z", source="SEC",
        title="MSFT 10-Q filing", url="", author="",
        raw_text="", summary="", tickers_mentioned=["MSFT"],
        credibility_score=1.0, sentiment="neutral", raw_json={},
    )
    s.save_observation(
        source_type="news", ticker="GOOGL",
        published_at="2026-06-03T10:00:00Z", source="WSJ",
        title="Google AI news", url="", author="",
        raw_text="", summary="", tickers_mentioned=["GOOGL"],
        credibility_score=0.6, sentiment="neutral", raw_json={},
    )
    result = s.get_observations("MSFT")
    assert len(result) == 1
    assert result[0]["source_type"] == "sec_filing"
    assert result[0]["tickers_mentioned"] == ["MSFT"]


def test_get_observations_for_tickers_groups_and_limits() -> None:
    s = _store()
    for idx in range(3):
        s.save_observation(
            source_type="news",
            ticker="NVDA",
            published_at=f"2026-06-0{idx + 1}T10:00:00Z",
            source="Reuters",
            title=f"NVDA headline {idx}",
            url="",
            author="",
            raw_text="",
            summary="",
            tickers_mentioned=["NVDA"],
            credibility_score=0.8,
            sentiment="neutral",
            raw_json={},
        )
    s.save_observation(
        source_type="news",
        ticker="AMD",
        published_at="2026-06-03T10:00:00Z",
        source="Reuters",
        title="AMD headline",
        url="",
        author="",
        raw_text="",
        summary="",
        tickers_mentioned=["AMD"],
        credibility_score=0.8,
        sentiment="neutral",
        raw_json={},
    )

    grouped = s.get_observations_for_tickers(["NVDA", "AMD"], limit=2)

    assert len(grouped["NVDA"]) == 2
    assert grouped["NVDA"][0]["title"] == "NVDA headline 2"
    assert len(grouped["AMD"]) == 1


def test_save_news_syncs_raw_observations() -> None:
    s = _store()
    s.save_news([
        {
            "ticker": "NVDA",
            "published_at": "2026-06-03T09:00:00Z",
            "source": "Reuters",
            "title": "NVDA beats estimates",
            "direction": "bullish",
        }
    ])
    observations = s.get_observations("NVDA")
    assert len(observations) == 1
    assert observations[0]["source_type"] == "news"


# ── price_bars_cache ─────────────────────────────────────────────────────────

def test_upsert_bars_cache_stores_with_provider() -> None:
    s = _store()
    rows = [{
        "bar_time": "2026-05-01T09:30:00",
        "open": 100.0,
        "high": 101.0,
        "low": 99.5,
        "close": 100.5,
        "volume": 1_000_000,
    }]
    s.upsert_bars("NVDA", rows, provider="yfinance", feed="delayed")
    with s.store.connect() as conn:
        row = conn.execute(
            "SELECT * FROM price_bars_cache WHERE ticker='NVDA'"
        ).fetchone()
    assert row["provider"] == "yfinance"
    assert row["feed"] == "delayed"


# ── world_model_analysis: evidence package ──────────────────────────────────

def test_save_analysis_with_evidence_package() -> None:
    s = _store()
    eid, _ = s.save_interpreted_event(
        as_of="2026-06-03", event_type="earnings", affected_tickers=["NVDA"],
        direction="bullish", confidence="high", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="gap_up",
        invalidators=[], source_title="NVDA beats", source_url="", raw_json={},
    )
    s.save_analysis(
        ticker="NVDA", as_of="2026-06-03", stage="anticipation",
        confidence=0.8, decision="add_small",
        dominant_drivers=["pre_event_window"], probes={},
        holding_horizon="swing_core", portfolio_role="core",
        interpreted_event_ids=[eid],
        evidence_strength="strong",
        missing_probes=["options_expected_move", "capital_flow"],
        contra_evidence=["macro_headwind_rate_hike"],
        allowed_action="add_small",
    )
    rows = s.get_analyses_for_date("2026-06-03")
    assert len(rows) == 1
    row = rows[0]
    assert row["evidence_strength"] == "strong"
    assert row["missing_probes"] == ["options_expected_move", "capital_flow"]
    assert row["contra_evidence"] == ["macro_headwind_rate_hike"]
    assert row["allowed_action"] == "add_small"


def test_save_analysis_evidence_defaults() -> None:
    s = _store()
    s.save_analysis(
        ticker="MSFT", as_of="2026-06-03", stage="neutral",
        confidence=0.5, decision="hold",
        dominant_drivers=[], probes={},
        holding_horizon="long_term", portfolio_role="core",
    )
    rows = s.get_analyses_for_date("2026-06-03")
    row = rows[0]
    assert row["evidence_strength"] == "insufficient"
    assert row["missing_probes"] == []
    assert row["contra_evidence"] == []
    assert row["allowed_action"] == "validate_first"


def test_get_unscored_analyses_includes_evidence_fields() -> None:
    s = _store()
    s.save_analysis(
        ticker="AAPL", as_of="2026-06-02", stage="confirmation",
        confidence=0.7, decision="hold",
        dominant_drivers=[], probes={},
        holding_horizon="long_term", portfolio_role="core",
        evidence_strength="moderate",
        allowed_action="hold",
    )
    unscored = s.get_unscored_analyses(before_date="2026-06-04")
    assert len(unscored) == 1
    assert unscored[0]["evidence_strength"] == "moderate"
    assert unscored[0]["allowed_action"] == "hold"


# ── sympathy_edges ───────────────────────────────────────────────────────────

def test_save_sympathy_edge_stores_row() -> None:
    s = _store()
    edge_id = s.save_sympathy_edge(
        source_ticker="AVGO", affected_ticker="MRVL",
        mechanism="custom_silicon_and_networking_peer", confidence=0.92,
        as_of="2026-06-03", directness_score=0.92,
        themes=["ai_custom_silicon", "networking"],
        read_through="Direct read-through from AVGO custom AI silicon demand.",
        source_event_id=None,
    )
    assert isinstance(edge_id, str) and len(edge_id) == 16
    edges = s.get_sympathy_edges("AVGO", as_of="2026-06-03")
    assert edges[0]["affected_ticker"] == "MRVL"
    assert edges[0]["themes"] == ["ai_custom_silicon", "networking"]


def test_save_sympathy_edge_deduplicates() -> None:
    s = _store()
    kwargs = dict(
        source_ticker="AVGO", affected_ticker="CRDO",
        mechanism="ai_connectivity_peer", confidence=0.86, as_of="2026-06-03",
        directness_score=0.86, themes=["networking"],
        read_through="High-beta AI connectivity peer.", source_event_id=None,
    )
    id1 = s.save_sympathy_edge(**kwargs)
    id2 = s.save_sympathy_edge(**kwargs)
    assert id1 == id2
    with s.store.connect() as conn:
        count = conn.execute("SELECT COUNT(*) FROM sympathy_edges").fetchone()[0]
    assert count == 1


def test_get_sympathy_edges_returns_affected_tickers() -> None:
    s = _store()
    for affected, mechanism in [("MRVL", "custom_silicon_peer"), ("CRDO", "connectivity_peer")]:
        s.save_sympathy_edge(
            source_ticker="AVGO", affected_ticker=affected,
            mechanism=mechanism, confidence=0.85, as_of="2026-06-03",
            directness_score=0.85, themes=["networking"],
            read_through=f"{affected} read-through", source_event_id=None,
        )
    edges = s.get_sympathy_edges("AVGO", as_of="2026-06-03")
    assert len(edges) == 2
    affected_set = {edge["affected_ticker"] for edge in edges}
    assert "MRVL" in affected_set and "CRDO" in affected_set


# ── compressed_facts ────────────────────────────────────────────────────────

def test_save_compressed_fact_returns_id() -> None:
    s = _store()
    fact_id = s.save_compressed_fact(
        as_of="2026-06-04",
        fact_type="single_name_shock",
        title="AVGO-specific reset, not broad AI unwind",
        summary="AVGO fell 14% on earnings miss; NVDA flat and QQQ risk-on.",
        affected_tickers=["AVGO", "NVDA", "QQQ"],
        evidence_event_ids=[],
        evidence_observation_ids=[],
        price_evidence={"AVGO": -14.0, "NVDA": 0.2, "QQQ": 0.5},
        confidence="moderate",
        materiality="high",
        market_channel="price",
    )
    assert isinstance(fact_id, str) and len(fact_id) == 16

def test_save_compressed_fact_deduplicates() -> None:
    s = _store()
    kwargs = dict(
        as_of="2026-06-04",
        fact_type="single_name_shock",
        title="AVGO-specific reset",
        summary="Test",
        affected_tickers=["AVGO"],
        evidence_event_ids=[],
        evidence_observation_ids=[],
        price_evidence={},
        confidence="low",
        materiality="low",
        market_channel="price",
    )
    id1 = s.save_compressed_fact(**kwargs)
    id2 = s.save_compressed_fact(**kwargs)
    assert id1 == id2

def test_get_compressed_facts_for_date() -> None:
    s = _store()
    s.save_compressed_fact(
        as_of="2026-06-04",
        fact_type="sector_dispersion",
        title="Software holds leadership",
        summary="IGV flat while SMH -3%",
        affected_tickers=["IGV", "SMH"],
        evidence_event_ids=[],
        evidence_observation_ids=[],
        price_evidence={"IGV": 0.0, "SMH": -3.0},
        confidence="high",
        materiality="high",
        market_channel="rs",
    )
    facts = s.get_compressed_facts_for_date("2026-06-04")
    assert len(facts) == 1
    assert facts[0]["title"] == "Software holds leadership"
    assert "IGV" in facts[0]["affected_tickers"]


def test_compressed_facts_sort_high_materiality_first() -> None:
    s = _store()
    for materiality, title in [("medium", "Medium fact"), ("high", "High fact"), ("low", "Low fact")]:
        s.save_compressed_fact(
            as_of="2026-06-04",
            fact_type="sector_dispersion",
            title=title,
            summary="Test",
            affected_tickers=["NVDA"],
            evidence_event_ids=[],
            evidence_observation_ids=[],
            price_evidence={},
            confidence="high",
            materiality=materiality,
            market_channel="rs",
        )
    facts = s.get_compressed_facts_for_date("2026-06-04")
    assert [f["materiality"] for f in facts] == ["high", "medium", "low"]


# ── rs_snapshots ────────────────────────────────────────────────────────────

def test_save_rs_snapshot_returns_row_count() -> None:
    s = _store()
    rows = [
        {"ticker": "NVDA", "rs_1d": 2.1, "rs_5d": 4.3, "rs_score": 72.0,
         "rs_status": "strong", "change_pct": 3.0, "rank": 1, "percentile": 95.0},
        {"ticker": "AVGO", "rs_1d": -5.2, "rs_5d": -8.0, "rs_score": 22.0,
         "rs_status": "rejected", "change_pct": -6.0, "rank": 10, "percentile": 5.0},
    ]
    saved = s.save_rs_snapshots("2026-06-04", "QQQ", rows)
    assert saved == 2

def test_get_rs_snapshot_for_date() -> None:
    s = _store()
    rows = [
        {"ticker": "NVDA", "rs_1d": 2.1, "rs_5d": 4.3, "rs_score": 72.0,
         "rs_status": "strong", "change_pct": 3.0, "rank": 1, "percentile": 95.0},
    ]
    s.save_rs_snapshots("2026-06-04", "QQQ", rows)
    snaps = s.get_rs_snapshots_for_date("2026-06-04")
    assert len(snaps) == 1
    assert snaps[0]["ticker"] == "NVDA"
    assert snaps[0]["rs_status"] == "strong"
