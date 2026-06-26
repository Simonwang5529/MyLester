from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path


def _price_map(base: float, start: date, days: int, daily_move: float = 0.001) -> dict[date, float]:
    result = {}
    price = base
    for i in range(days):
        price = round(price * (1 + daily_move), 4)
        result[start + timedelta(days=i)] = price
    return result


# ── first_price_on_or_after ────────────────────────────────────────────────────

def test_first_price_on_or_after_exact_match():
    from mypeice.agents.investment.experience_backfill import first_price_on_or_after
    prices = {date(2024, 3, 15): 100.0, date(2024, 3, 16): 101.0}
    assert first_price_on_or_after(prices, date(2024, 3, 15)) == 100.0


def test_first_price_on_or_after_skips_weekend():
    from mypeice.agents.investment.experience_backfill import first_price_on_or_after
    # No price on Sat/Sun, first available is Monday
    prices = {date(2024, 3, 18): 102.0}  # Monday
    assert first_price_on_or_after(prices, date(2024, 3, 16)) == 102.0  # Saturday


def test_first_price_on_or_after_returns_none_when_no_forward_price():
    from mypeice.agents.investment.experience_backfill import first_price_on_or_after
    prices = {date(2024, 3, 14): 99.0}  # only a PAST price
    assert first_price_on_or_after(prices, date(2024, 3, 15)) is None


def test_first_price_on_or_after_never_returns_past_date():
    from mypeice.agents.investment.experience_backfill import first_price_on_or_after
    prices = {date(2024, 3, 14): 90.0, date(2024, 3, 17): 105.0}
    result = first_price_on_or_after(prices, date(2024, 3, 15))
    assert result == 105.0, "Must not return price from before target date"


# ── compute_row_outcomes ──────────────────────────────────────────────────────

def test_compute_row_outcomes_correct_alpha():
    from mypeice.agents.investment.experience_backfill import compute_row_outcomes
    start = date(2024, 1, 2)
    # Ticker: +1% per day; Benchmark: +0.5% per day
    ticker_prices  = _price_map(100.0, start, 30, daily_move=0.01)
    bench_prices   = _price_map(100.0, start, 30, daily_move=0.005)
    result = compute_row_outcomes(start, ticker_prices, bench_prices)
    assert result is not None
    assert result["future_20d_alpha"] is not None
    # Ticker at day 20 ≈ 100 * 1.01^20 ≈ 122.02; bench ≈ 100 * 1.005^20 ≈ 110.49
    # Alpha ≈ (122.02/100 - 1) - (110.49/100 - 1) = 0.2202 - 0.1049 ≈ 0.115
    assert result["future_20d_alpha"] > 0.05


def test_compute_row_outcomes_returns_none_without_entry_price():
    from mypeice.agents.investment.experience_backfill import compute_row_outcomes
    start = date(2024, 1, 2)
    empty: dict[date, float] = {}
    bench = _price_map(100.0, start, 30)
    assert compute_row_outcomes(start, empty, bench) is None


def test_compute_row_outcomes_returns_none_when_no_20d_exit():
    from mypeice.agents.investment.experience_backfill import compute_row_outcomes
    start = date(2024, 1, 2)
    # Only 5 days of prices — not enough for 20d exit
    ticker = {start + timedelta(days=i): 100.0 + i for i in range(5)}
    bench  = {start + timedelta(days=i): 100.0 + i for i in range(5)}
    assert compute_row_outcomes(start, ticker, bench) is None


# ── bulk_update_outcomes ──────────────────────────────────────────────────────

def test_bulk_update_outcomes_writes_correctly(tmp_path: Path):
    from mypeice.agents.investment.experience_backfill import bulk_update_outcomes
    from mypeice.agents.investment.storage import InvestmentStore
    store = InvestmentStore(tmp_path / "bu_test.sqlite3")
    with store.connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS experience_replay (
                id TEXT PRIMARY KEY, timestamp TEXT NOT NULL, as_of TEXT NOT NULL,
                generated_at TEXT NOT NULL, ticker TEXT NOT NULL, source TEXT NOT NULL,
                benchmark TEXT NOT NULL, context_key TEXT NOT NULL, regime TEXT NOT NULL,
                rotation_alignment INTEGER NOT NULL, extension_score REAL, sector_flow REAL,
                relative_strength REAL, entry_rank INTEGER, entry_score REAL,
                decision TEXT NOT NULL, return_pct REAL, alpha_pct REAL,
                future_5d_alpha REAL, future_10d_alpha REAL, future_20d_alpha REAL
            )
        """)
        conn.execute(
            "INSERT INTO experience_replay VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("id1", "2024-01-01T00:00:00Z", "2024-01-01", "2024-01-01T00:00:00Z",
             "NVDA", "test", "QQQ", "ctx", "RiskOn", 1, 50.0, 50.0, 50.0,
             1, 70.0, "buy", None, None, None, None, None),
        )

    n = bulk_update_outcomes(store, [
        {"id": "id1", "return_pct": 0.05, "alpha_pct": 0.03,
         "future_5d_alpha": 0.01, "future_10d_alpha": 0.02, "future_20d_alpha": 0.03}
    ])
    assert n == 1
    with store.connect() as conn:
        row = conn.execute(
            "SELECT future_20d_alpha, return_pct FROM experience_replay WHERE id='id1'"
        ).fetchone()
    assert abs(row[0] - 0.03) < 1e-6
    assert abs(row[1] - 0.05) < 1e-6


def test_bulk_update_outcomes_idempotent(tmp_path: Path):
    from mypeice.agents.investment.experience_backfill import bulk_update_outcomes
    from mypeice.agents.investment.storage import InvestmentStore
    store = InvestmentStore(tmp_path / "idem.sqlite3")
    with store.connect() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS experience_replay (
            id TEXT PRIMARY KEY, timestamp TEXT NOT NULL, as_of TEXT NOT NULL,
            generated_at TEXT NOT NULL, ticker TEXT NOT NULL, source TEXT NOT NULL,
            benchmark TEXT NOT NULL, context_key TEXT NOT NULL, regime TEXT NOT NULL,
            rotation_alignment INTEGER NOT NULL, extension_score REAL, sector_flow REAL,
            relative_strength REAL, entry_rank INTEGER, entry_score REAL,
            decision TEXT NOT NULL, return_pct REAL, alpha_pct REAL,
            future_5d_alpha REAL, future_10d_alpha REAL, future_20d_alpha REAL)""")
        conn.execute("INSERT INTO experience_replay VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("id1","2024-01-01T00:00:00Z","2024-01-01","2024-01-01T00:00:00Z","NVDA","t","QQQ",
             "ctx","RiskOn",1,50.0,50.0,50.0,1,70.0,"buy",None,None,None,None,None))

    update = {"id": "id1", "return_pct": 0.05, "alpha_pct": 0.03,
              "future_5d_alpha": 0.01, "future_10d_alpha": 0.02, "future_20d_alpha": 0.03}
    bulk_update_outcomes(store, [update])
    bulk_update_outcomes(store, [update])  # second call — must not change value
    with store.connect() as conn:
        row = conn.execute("SELECT future_20d_alpha FROM experience_replay WHERE id='id1'").fetchone()
    assert abs(row[0] - 0.03) < 1e-6


# ── run_backfill orchestrator ─────────────────────────────────────────────────

class _FakePriceProvider:
    def __init__(self, series: dict[str, dict[date, float]]) -> None:
        self._series = series

    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict]:
        prices = self._series.get(ticker.upper(), {})
        start = date.fromisoformat(start_date)
        end   = date.fromisoformat(end_date)
        return [
            {"date": d.isoformat(), "close": p}
            for d, p in sorted(prices.items())
            if start <= d <= end
        ]


def _insert_rows(store, rows: list[dict]) -> None:
    with store.connect() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS experience_replay (
            id TEXT PRIMARY KEY, timestamp TEXT NOT NULL, as_of TEXT NOT NULL,
            generated_at TEXT NOT NULL, ticker TEXT NOT NULL, source TEXT NOT NULL,
            benchmark TEXT NOT NULL, context_key TEXT NOT NULL, regime TEXT NOT NULL,
            rotation_alignment INTEGER NOT NULL, extension_score REAL, sector_flow REAL,
            relative_strength REAL, entry_rank INTEGER, entry_score REAL,
            decision TEXT NOT NULL, return_pct REAL, alpha_pct REAL,
            future_5d_alpha REAL, future_10d_alpha REAL, future_20d_alpha REAL)""")
        for row in rows:
            conn.execute("INSERT INTO experience_replay VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                row["id"], "2024-01-01T00:00:00Z", row["as_of"], "2024-01-01T00:00:00Z",
                row["ticker"], "test", "QQQ", "ctx|RotationAlignment|Low|Medium|Mixed",
                "RiskOn", 1, 50.0, 50.0, 50.0, 1, 70.0, "buy",
                None, None, None, None, None,
            ))


def test_run_backfill_labels_eligible_rows(tmp_path: Path):
    from mypeice.agents.investment.experience_backfill import run_backfill
    from mypeice.agents.investment.storage import InvestmentStore
    store = InvestmentStore(tmp_path / "run_test.sqlite3")

    start = date(2024, 1, 2)
    rows = [
        {"id": f"id{i}", "ticker": "NVDA", "as_of": (start + timedelta(days=i)).isoformat()}
        for i in range(3)
    ]
    _insert_rows(store, rows)

    # Build price series spanning all needed dates
    prices = _price_map(100.0, start, 60, daily_move=0.005)
    provider = _FakePriceProvider({"NVDA": prices, "QQQ": prices})

    result = run_backfill(
        store=store,
        price_provider=provider,
        benchmark="QQQ",
        min_forward_days=0,  # no age gate — label all
        dry_run=False,
    )

    assert result["labeled"] == 3
    assert result["skipped"] == 0
    with store.connect() as conn:
        labeled_count = conn.execute(
            "SELECT COUNT(*) FROM experience_replay WHERE future_20d_alpha IS NOT NULL"
        ).fetchone()[0]
    assert labeled_count == 3


def test_run_backfill_dry_run_writes_nothing(tmp_path: Path):
    from mypeice.agents.investment.experience_backfill import run_backfill
    from mypeice.agents.investment.storage import InvestmentStore
    store = InvestmentStore(tmp_path / "dry.sqlite3")
    rows = [{"id": "id1", "ticker": "MSFT", "as_of": "2024-01-02"}]
    _insert_rows(store, rows)
    prices = _price_map(100.0, date(2024, 1, 2), 60)
    provider = _FakePriceProvider({"MSFT": prices, "QQQ": prices})

    result = run_backfill(store=store, price_provider=provider, benchmark="QQQ",
                          min_forward_days=0, dry_run=True)

    assert result["dry_run"] is True
    with store.connect() as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM experience_replay WHERE future_20d_alpha IS NOT NULL"
        ).fetchone()[0]
    assert n == 0, "dry_run must write nothing to DB"


def test_run_backfill_skips_rows_without_prices(tmp_path: Path):
    from mypeice.agents.investment.experience_backfill import run_backfill
    from mypeice.agents.investment.storage import InvestmentStore
    store = InvestmentStore(tmp_path / "skip.sqlite3")
    rows = [{"id": "id1", "ticker": "UNKNOWN", "as_of": "2024-01-02"}]
    _insert_rows(store, rows)
    provider = _FakePriceProvider({"QQQ": _price_map(100.0, date(2024, 1, 2), 60)})

    result = run_backfill(store=store, price_provider=provider, benchmark="QQQ",
                          min_forward_days=0, dry_run=False)
    assert result["skipped"] >= 1
