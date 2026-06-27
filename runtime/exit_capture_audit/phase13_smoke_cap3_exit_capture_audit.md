# Phase13 Exit Capture Audit

- Source: `/Users/simonwang/Desktop/MYPEICE/runtime/lester_engine_backtests/20260505_around10_to_20260616_30m_vwap_only/smoke_2026-05-05_cap3/phase13_artifact_shadow_replay_report.json`
- Sell/trim events: 18
- Audited events: 18
- Coverage: 1.0
- Interpretation: Median capture is high overall, but hard-stop exits are the weak pocket; inspect entry failure and stop placement before widening trailing globally.

## Summary

```json
{
  "count": 18,
  "max": 0.9986,
  "mean": 0.9137,
  "median": 0.933182,
  "min": 0.683116
}
```

## By Trigger

```json
{
  "hard_stop": {
    "count": 5,
    "max": 0.871298,
    "mean": 0.805302,
    "median": 0.828801,
    "min": 0.683116
  },
  "profit_protection": {
    "count": 4,
    "max": 0.9986,
    "mean": 0.919372,
    "median": 0.898934,
    "min": 0.881017
  },
  "time_stop": {
    "count": 8,
    "max": 0.9986,
    "mean": 0.981774,
    "median": 0.985451,
    "min": 0.951914
  },
  "trailing_stop": {
    "count": 1,
    "max": 0.888418,
    "mean": 0.888418,
    "median": 0.888418,
    "min": 0.888418
  }
}
```

## Profit Trim Runner Audit

```json
{
  "ledger_semantics_warning": null,
  "ledger_semantics_warning_count": 0,
  "rows": [
    {
      "entry_date": "2026-05-05",
      "entry_quantity": 3,
      "entry_trade_id": "3b09d0f9-d712-4cdc-9e24-e20f7ceece0b",
      "exit_size_pct": 0.5,
      "exit_trigger": "profit_protection",
      "expected_trim_quantity": 1,
      "final_exit_after_trim": {
        "exit_date": "2026-05-12",
        "exit_price": 718.752528,
        "exit_trigger": "trailing_stop",
        "realized_pnl": 165.085708,
        "realized_return": 0.129742
      },
      "ledger_semantics_warning": false,
      "quantity_matches_expected": true,
      "recorded_sell_quantity": 1,
      "residual_pct_after_expected_trim": 0.666667,
      "residual_quantity_after_expected_trim": 2,
      "ticker": "MU",
      "trim_capture_ratio": 0.883419,
      "trim_date": "2026-05-08",
      "trim_peak_return_during_hold": 0.271633,
      "trim_price": 714.708276,
      "trim_realized_return": 0.123385,
      "trim_trade_id": "622eff5d-8387-4c35-bbdc-130a8e2136ad"
    },
    {
      "entry_date": "2026-05-08",
      "entry_quantity": 7,
      "entry_trade_id": "7120c438-cd85-4b87-8308-71408363ccf1",
      "exit_size_pct": 0.5,
      "exit_trigger": "profit_protection",
      "expected_trim_quantity": 3,
      "final_exit_after_trim": null,
      "ledger_semantics_warning": false,
      "quantity_matches_expected": true,
      "recorded_sell_quantity": 3,
      "residual_pct_after_expected_trim": 0.571429,
      "residual_quantity_after_expected_trim": 4,
      "ticker": "DDOG",
      "trim_capture_ratio": 0.91445,
      "trim_date": "2026-05-21",
      "trim_peak_return_during_hold": 0.233975,
      "trim_price": 218.443838,
      "trim_realized_return": 0.128408,
      "trim_trade_id": "b648c9c6-c001-4c43-81a6-11d0d57410f5"
    },
    {
      "entry_date": "2026-05-08",
      "entry_quantity": 7,
      "entry_trade_id": "7120c438-cd85-4b87-8308-71408363ccf1",
      "exit_size_pct": 0.5,
      "exit_trigger": "time_stop",
      "expected_trim_quantity": 3,
      "final_exit_after_trim": null,
      "ledger_semantics_warning": false,
      "quantity_matches_expected": false,
      "recorded_sell_quantity": 2,
      "residual_pct_after_expected_trim": 0.571429,
      "residual_quantity_after_expected_trim": 4,
      "ticker": "DDOG",
      "trim_capture_ratio": 0.987418,
      "trim_date": "2026-05-29",
      "trim_peak_return_during_hold": 0.233975,
      "trim_price": 235.87439,
      "trim_realized_return": 0.218449,
      "trim_trade_id": "88d4e172-cf55-473a-959a-1f6e66786c88"
    },
    {
      "entry_date": "2026-05-08",
      "entry_quantity": 7,
      "entry_trade_id": "7120c438-cd85-4b87-8308-71408363ccf1",
      "exit_size_pct": 0.5,
      "exit_trigger": "time_stop",
      "expected_trim_quantity": 3,
      "final_exit_after_trim": null,
      "ledger_semantics_warning": false,
      "quantity_matches_expected": false,
      "recorded_sell_quantity": 1,
      "residual_pct_after_expected_trim": 0.571429,
      "residual_quantity_after_expected_trim": 4,
      "ticker": "DDOG",
      "trim_capture_ratio": 0.994964,
      "trim_date": "2026-05-29",
      "trim_peak_return_during_hold": 0.233975,
      "trim_price": 237.676885,
      "trim_realized_return": 0.22776,
      "trim_trade_id": "db169748-59be-4ea9-aacf-cf78d918504b"
    },
    {
      "entry_date": "2026-05-08",
      "entry_quantity": 7,
      "entry_trade_id": "7120c438-cd85-4b87-8308-71408363ccf1",
      "exit_size_pct": 0.5,
      "exit_trigger": "time_stop",
      "expected_trim_quantity": 3,
      "final_exit_after_trim": null,
      "ledger_semantics_warning": false,
      "quantity_matches_expected": false,
      "recorded_sell_quantity": 1,
      "residual_pct_after_expected_trim": 0.571429,
      "residual_quantity_after_expected_trim": 4,
      "ticker": "DDOG",
      "trim_capture_ratio": 0.9986,
      "trim_date": "2026-05-29",
      "trim_peak_return_during_hold": 0.233975,
      "trim_price": 238.545616,
      "trim_realized_return": 0.232248,
      "trim_trade_id": "3018624f-8293-4c18-83f8-fe84becefd37"
    },
    {
      "entry_date": "2026-05-29",
      "entry_quantity": 5,
      "entry_trade_id": "67d8096a-aa9e-4513-8eab-4785e75e24f8",
      "exit_size_pct": 0.5,
      "exit_trigger": "profit_protection",
      "expected_trim_quantity": 2,
      "final_exit_after_trim": {
        "exit_date": "2026-06-03",
        "exit_price": 246.734219,
        "exit_trigger": "hard_stop",
        "realized_pnl": -12.620014,
        "realized_return": -0.016764
      },
      "ledger_semantics_warning": false,
      "quantity_matches_expected": true,
      "recorded_sell_quantity": 2,
      "residual_pct_after_expected_trim": 0.6,
      "residual_quantity_after_expected_trim": 3,
      "ticker": "SNOW",
      "trim_capture_ratio": 0.9986,
      "trim_date": "2026-06-01",
      "trim_peak_return_during_hold": 0.128473,
      "trim_price": 282.783633,
      "trim_realized_return": 0.126893,
      "trim_trade_id": "f1e3a009-6480-4027-91e7-6d038a04a7cb"
    },
    {
      "entry_date": "2026-05-19",
      "entry_quantity": 21,
      "entry_trade_id": "f92f4df4-8089-4266-bbc9-79ed2f25a6ee",
      "exit_size_pct": 0.5,
      "exit_trigger": "time_stop",
      "expected_trim_quantity": 10,
      "final_exit_after_trim": {
        "exit_date": "2026-06-09",
        "exit_price": 71.060368,
        "exit_trigger": "time_stop",
        "realized_pnl": 2.946101,
        "realized_return": 0.021168
      },
      "ledger_semantics_warning": false,
      "quantity_matches_expected": true,
      "recorded_sell_quantity": 10,
      "residual_pct_after_expected_trim": 0.52381,
      "residual_quantity_after_expected_trim": 11,
      "ticker": "TMDX",
      "trim_capture_ratio": 0.9986,
      "trim_date": "2026-06-09",
      "trim_peak_return_during_hold": 0.072753,
      "trim_price": 74.54548,
      "trim_realized_return": 0.071251,
      "trim_trade_id": "d066ee7a-d9f9-405a-8355-6122ed046481"
    },
    {
      "entry_date": "2026-05-19",
      "entry_quantity": 21,
      "entry_trade_id": "f92f4df4-8089-4266-bbc9-79ed2f25a6ee",
      "exit_size_pct": 0.5,
      "exit_trigger": "time_stop",
      "expected_trim_quantity": 10,
      "final_exit_after_trim": {
        "exit_date": "2026-06-09",
        "exit_price": 71.060368,
        "exit_trigger": "time_stop",
        "realized_pnl": 2.946101,
        "realized_return": 0.021168
      },
      "ledger_semantics_warning": false,
      "quantity_matches_expected": false,
      "recorded_sell_quantity": 5,
      "residual_pct_after_expected_trim": 0.52381,
      "residual_quantity_after_expected_trim": 11,
      "ticker": "TMDX",
      "trim_capture_ratio": 0.983484,
      "trim_date": "2026-06-09",
      "trim_peak_return_during_hold": 0.072753,
      "trim_price": 73.417109,
      "trim_realized_return": 0.055036,
      "trim_trade_id": "303c16a7-dc91-4f63-955e-c9a50ed5a9ba"
    },
    {
      "entry_date": "2026-05-19",
      "entry_quantity": 21,
      "entry_trade_id": "f92f4df4-8089-4266-bbc9-79ed2f25a6ee",
      "exit_size_pct": 0.5,
      "exit_trigger": "time_stop",
      "expected_trim_quantity": 10,
      "final_exit_after_trim": {
        "exit_date": "2026-06-09",
        "exit_price": 71.060368,
        "exit_trigger": "time_stop",
        "realized_pnl": 2.946101,
        "realized_return": 0.021168
      },
      "ledger_semantics_warning": false,
      "quantity_matches_expected": false,
      "recorded_sell_quantity": 3,
      "residual_pct_after_expected_trim": 0.52381,
      "residual_quantity_after_expected_trim": 11,
      "ticker": "TMDX",
      "trim_capture_ratio": 0.979872,
      "trim_date": "2026-06-09",
      "trim_peak_return_during_hold": 0.072753,
      "trim_price": 73.147479,
      "trim_realized_return": 0.051161,
      "trim_trade_id": "710cb1cd-080a-453c-ad46-cc68b0254581"
    },
    {
      "entry_date": "2026-05-19",
      "entry_quantity": 21,
      "entry_trade_id": "f92f4df4-8089-4266-bbc9-79ed2f25a6ee",
      "exit_size_pct": 0.5,
      "exit_trigger": "time_stop",
      "expected_trim_quantity": 10,
      "final_exit_after_trim": {
        "exit_date": "2026-06-09",
        "exit_price": 71.060368,
        "exit_trigger": "time_stop",
        "realized_pnl": 2.946101,
        "realized_return": 0.021168
      },
      "ledger_semantics_warning": false,
      "quantity_matches_expected": false,
      "recorded_sell_quantity": 1,
      "residual_pct_after_expected_trim": 0.52381,
      "residual_quantity_after_expected_trim": 11,
      "ticker": "TMDX",
      "trim_capture_ratio": 0.959338,
      "trim_date": "2026-06-09",
      "trim_peak_return_during_hold": 0.072753,
      "trim_price": 71.614614,
      "trim_realized_return": 0.029133,
      "trim_trade_id": "2b618d7c-5bae-47dc-90a9-f6aa65e9f782"
    },
    {
      "entry_date": "2026-06-05",
      "entry_quantity": 20,
      "entry_trade_id": "b8edc6ac-5dce-40e0-8888-5ccdfff51ac3",
      "exit_size_pct": 0.5,
      "exit_trigger": "profit_protection",
      "expected_trim_quantity": 10,
      "final_exit_after_trim": null,
      "ledger_semantics_warning": false,
      "quantity_matches_expected": true,
      "recorded_sell_quantity": 10,
      "residual_pct_after_expected_trim": 0.5,
      "residual_quantity_after_expected_trim": 10,
      "ticker": "CAVA",
      "trim_capture_ratio": 0.881017,
      "trim_date": "2026-06-10",
      "trim_peak_return_during_hold": 0.273873,
      "trim_price": 81.256163,
      "trim_realized_return": 0.122304,
      "trim_trade_id": "63f0c49c-88bb-4d0c-b259-183c447b9fa7"
    }
  ],
  "summary": {
    "final_exit_after_trim_count": 6,
    "residual_pct_after_expected_trim": {
      "count": 11,
      "max": 0.666667,
      "mean": 0.558875,
      "median": 0.571429,
      "min": 0.5
    },
    "trim_capture_ratio": {
      "count": 11,
      "max": 0.9986,
      "mean": 0.961797,
      "median": 0.983484,
      "min": 0.881017
    }
  },
  "trim_count": 11
}
```

## Hard Stop Review

```json
{
  "capture_summary": {
    "count": 5,
    "max": 0.871298,
    "mean": 0.805302,
    "median": 0.828801,
    "min": 0.683116
  },
  "count": 5,
  "interpretation": "Hard-stop exits have low peak capture; this points to failed entries or loose initial-stop distance, not a trailing-width problem.",
  "realized_return_summary": {
    "count": 5,
    "max": -0.016764,
    "mean": -0.143477,
    "median": -0.152833,
    "min": -0.258335
  },
  "worst_rows": [
    {
      "entry_date": "2026-05-18",
      "entry_price": 175.231056,
      "exit_capture_ratio": 0.683116,
      "exit_date": "2026-05-27",
      "exit_giveback_from_peak": 0.316884,
      "exit_price": 129.962807,
      "holding_days": 6,
      "max_adverse_excursion": -0.257295,
      "max_price_during_hold": 190.25,
      "peak_return_during_hold": 0.085709,
      "realized_return": -0.258335,
      "ticker": "ZS"
    },
    {
      "entry_date": "2026-05-06",
      "entry_price": 57.370213,
      "exit_capture_ratio": 0.783653,
      "exit_date": "2026-05-18",
      "exit_giveback_from_peak": 0.216347,
      "exit_price": 48.602149,
      "holding_days": 8,
      "max_adverse_excursion": -0.151645,
      "max_price_during_hold": 62.02,
      "peak_return_during_hold": 0.081049,
      "realized_return": -0.152833,
      "ticker": "IREN"
    },
    {
      "entry_date": "2026-05-13",
      "entry_price": 409.763054,
      "exit_capture_ratio": 0.828801,
      "exit_date": "2026-05-19",
      "exit_giveback_from_peak": 0.171199,
      "exit_price": 341.121937,
      "holding_days": 4,
      "max_adverse_excursion": -0.166347,
      "max_price_during_hold": 411.585,
      "peak_return_during_hold": 0.004446,
      "realized_return": -0.167514,
      "ticker": "COHR"
    },
    {
      "entry_date": "2026-05-27",
      "entry_price": 32.855923,
      "exit_capture_ratio": 0.85964,
      "exit_date": "2026-06-11",
      "exit_giveback_from_peak": 0.14036,
      "exit_price": 28.849522,
      "holding_days": 11,
      "max_adverse_excursion": -0.120706,
      "max_price_during_hold": 33.56,
      "peak_return_during_hold": 0.021429,
      "realized_return": -0.121938,
      "ticker": "BEAM"
    },
    {
      "entry_date": "2026-05-29",
      "entry_price": 250.94089,
      "exit_capture_ratio": 0.871298,
      "exit_date": "2026-06-03",
      "exit_giveback_from_peak": 0.128702,
      "exit_price": 246.734219,
      "holding_days": 3,
      "max_adverse_excursion": -0.015625,
      "max_price_during_hold": 283.18,
      "peak_return_during_hold": 0.128473,
      "realized_return": -0.016764,
      "ticker": "SNOW"
    }
  ]
}
```

## Hard Stop Failure Audit

```json
{
  "by_deployment_class": {
    "CORE_DEPLOYABLE": 1,
    "EXTENDED_ALPHA_QUALIFIED": 4
  },
  "by_failure_type": {
    "failed_without_favorable_excursion": 1,
    "roundtrip_from_winner": 3,
    "small_pop_then_failed": 1
  },
  "by_holding_bucket": {
    "0_3d": 1,
    "4_7d": 2,
    "gt_7d": 2
  },
  "by_universe_tier": {
    "CORE": 1,
    "EXTENDED": 4
  },
  "count": 5,
  "entry_score_summary": {
    "count": 5,
    "max": 100.0,
    "mean": 89.89556,
    "median": 96.8375,
    "min": 74.8002
  },
  "initial_stop_distance_summary": {
    "count": 5,
    "max": 0.152571,
    "mean": 0.115265,
    "median": 0.120372,
    "min": 0.061314
  },
  "interpretation": "Hard-stop failures include many roundtrips from prior winners; test earlier protection or partial trim before changing entry filters.",
  "peak_return_summary": {
    "count": 5,
    "max": 0.128473,
    "mean": 0.064221,
    "median": 0.081049,
    "min": 0.004446
  },
  "rows": [
    {
      "candidate_window_age_days": 1,
      "candidate_window_tier": "fresh",
      "daily_selected": true,
      "deployment_class": "EXTENDED_ALPHA_QUALIFIED",
      "entry_date": "2026-05-18",
      "entry_price": 175.231056,
      "entry_rank": 1,
      "entry_score": 74.8002,
      "entry_state": "constructive",
      "execution_tier": "initial_probe",
      "exit_capture_ratio": 0.683116,
      "exit_date": "2026-05-27",
      "exit_giveback_from_peak": 0.316884,
      "failure_type": "roundtrip_from_winner",
      "holding_bucket": "4_7d",
      "holding_days": 6,
      "initial_stop_distance_pct": -0.097277,
      "matched_entry_trade_id": "93225044-f57c-4913-8949-8b564ba2d246",
      "max_adverse_excursion": -0.257295,
      "peak_return_during_hold": 0.085709,
      "realized_return": -0.258335,
      "setup_maturity_label": null,
      "setup_maturity_stage": null,
      "stop_price": 158.1851,
      "ticker": "ZS",
      "universe_tier": "EXTENDED"
    },
    {
      "candidate_window_age_days": 2,
      "candidate_window_tier": "fresh",
      "daily_selected": true,
      "deployment_class": "EXTENDED_ALPHA_QUALIFIED",
      "entry_date": "2026-05-06",
      "entry_price": 57.370213,
      "entry_rank": 1,
      "entry_score": 97.8174,
      "entry_state": "constructive",
      "execution_tier": "initial_probe",
      "exit_capture_ratio": 0.783653,
      "exit_date": "2026-05-18",
      "exit_giveback_from_peak": 0.216347,
      "failure_type": "roundtrip_from_winner",
      "holding_bucket": "gt_7d",
      "holding_days": 8,
      "initial_stop_distance_pct": -0.14479,
      "matched_entry_trade_id": "a53e6a9c-3e04-433d-b8ce-682509dd892f",
      "max_adverse_excursion": -0.151645,
      "peak_return_during_hold": 0.081049,
      "realized_return": -0.152833,
      "setup_maturity_label": null,
      "setup_maturity_stage": null,
      "stop_price": 49.0636,
      "ticker": "IREN",
      "universe_tier": "EXTENDED"
    },
    {
      "candidate_window_age_days": 1,
      "candidate_window_tier": "fresh",
      "daily_selected": true,
      "deployment_class": "EXTENDED_ALPHA_QUALIFIED",
      "entry_date": "2026-05-29",
      "entry_price": 250.94089,
      "entry_rank": 2,
      "entry_score": 100.0,
      "entry_state": "constructive",
      "execution_tier": "initial_probe",
      "exit_capture_ratio": 0.871298,
      "exit_date": "2026-06-03",
      "exit_giveback_from_peak": 0.128702,
      "failure_type": "roundtrip_from_winner",
      "holding_bucket": "0_3d",
      "holding_days": 3,
      "initial_stop_distance_pct": -0.061314,
      "matched_entry_trade_id": "67d8096a-aa9e-4513-8eab-4785e75e24f8",
      "max_adverse_excursion": -0.015625,
      "peak_return_during_hold": 0.128473,
      "realized_return": -0.016764,
      "setup_maturity_label": null,
      "setup_maturity_stage": null,
      "stop_price": 235.5546,
      "ticker": "SNOW",
      "universe_tier": "EXTENDED"
    },
    {
      "candidate_window_age_days": 2,
      "candidate_window_tier": "fresh",
      "daily_selected": true,
      "deployment_class": "CORE_DEPLOYABLE",
      "entry_date": "2026-05-13",
      "entry_price": 409.763054,
      "entry_rank": 2,
      "entry_score": 96.8375,
      "entry_state": "constructive",
      "execution_tier": "initial_probe",
      "exit_capture_ratio": 0.828801,
      "exit_date": "2026-05-19",
      "exit_giveback_from_peak": 0.171199,
      "failure_type": "failed_without_favorable_excursion",
      "holding_bucket": "4_7d",
      "holding_days": 4,
      "initial_stop_distance_pct": -0.152571,
      "matched_entry_trade_id": "f8fbe854-5d93-405d-ac1e-4b06349b823e",
      "max_adverse_excursion": -0.166347,
      "peak_return_during_hold": 0.004446,
      "realized_return": -0.167514,
      "setup_maturity_label": null,
      "setup_maturity_stage": null,
      "stop_price": 347.245,
      "ticker": "COHR",
      "universe_tier": "CORE"
    },
    {
      "candidate_window_age_days": 0,
      "candidate_window_tier": "fresh",
      "daily_selected": true,
      "deployment_class": "EXTENDED_ALPHA_QUALIFIED",
      "entry_date": "2026-05-27",
      "entry_price": 32.855923,
      "entry_rank": 1,
      "entry_score": 80.0227,
      "entry_state": "constructive",
      "execution_tier": "initial_probe",
      "exit_capture_ratio": 0.85964,
      "exit_date": "2026-06-11",
      "exit_giveback_from_peak": 0.14036,
      "failure_type": "small_pop_then_failed",
      "holding_bucket": "gt_7d",
      "holding_days": 11,
      "initial_stop_distance_pct": -0.120372,
      "matched_entry_trade_id": "a03942ca-546d-481d-bb64-4d62afcf8e83",
      "max_adverse_excursion": -0.120706,
      "peak_return_during_hold": 0.021429,
      "realized_return": -0.121938,
      "setup_maturity_label": null,
      "setup_maturity_stage": null,
      "stop_price": 28.901,
      "ticker": "BEAM",
      "universe_tier": "EXTENDED"
    }
  ]
}
```

## Hard Stop Challenger Audit

```json
{
  "entry_failure_guard": {
    "all_buy_false_positive_audit": {
      "blocked_hard_stop_count": 4,
      "blocked_positive_exit_count": 3,
      "evaluated_buy_count": 11,
      "potential_false_positive_count": 5,
      "rows": [
        {
          "best_exit_return": 0.129742,
          "blocked_positive_exit": true,
          "deployment_class": "CORE_DEPLOYABLE",
          "divergence": true,
          "divergence_reason": "entry_score_below_85",
          "entry_date": "2026-05-05",
          "entry_score": 82.1894,
          "entry_trade_id": "3b09d0f9-d712-4cdc-9e24-e20f7ceece0b",
          "exit_count": 2,
          "exit_if_challenger": "no_entry",
          "exit_if_original": "hard_stop",
          "failure_type": "all_buy",
          "final_exit_return": 0.129742,
          "has_exit": true,
          "has_hard_stop": false,
          "initial_stop_distance_pct": -0.106125,
          "potential_false_positive": true,
          "realized_return": null,
          "ticker": "MU",
          "total_realized_pnl": 243.58431,
          "universe_tier": "CORE"
        },
        {
          "best_exit_return": -0.152833,
          "blocked_positive_exit": false,
          "deployment_class": "EXTENDED_ALPHA_QUALIFIED",
          "divergence": true,
          "divergence_reason": "initial_stop_distance_above_12pct",
          "entry_date": "2026-05-06",
          "entry_score": 97.8174,
          "entry_trade_id": "a53e6a9c-3e04-433d-b8ce-682509dd892f",
          "exit_count": 1,
          "exit_if_challenger": "no_entry",
          "exit_if_original": "hard_stop",
          "failure_type": "all_buy",
          "final_exit_return": -0.152833,
          "has_exit": true,
          "has_hard_stop": true,
          "initial_stop_distance_pct": -0.14479,
          "potential_false_positive": false,
          "realized_return": null,
          "ticker": "IREN",
          "total_realized_pnl": -227.969659,
          "universe_tier": "EXTENDED"
        },
        {
          "best_exit_return": 0.232248,
          "blocked_positive_exit": false,
          "deployment_class": "EXTENDED_ALPHA_QUALIFIED",
          "divergence": false,
          "divergence_reason": null,
          "entry_date": "2026-05-08",
          "entry_score": 96.3522,
          "entry_trade_id": "7120c438-cd85-4b87-8308-71408363ccf1",
          "exit_count": 4,
          "exit_if_challenger": "same_as_original",
          "exit_if_original": "hard_stop",
          "failure_type": "all_buy",
          "final_exit_return": 0.232248,
          "has_exit": true,
          "has_hard_stop": false,
          "initial_stop_distance_pct": -0.077553,
          "potential_false_positive": false,
          "realized_return": null,
          "ticker": "DDOG",
          "total_realized_pnl": 248.202249,
          "universe_tier": "EXTENDED"
        },
        {
          "best_exit_return": -0.167514,
          "blocked_positive_exit": false,
          "deployment_class": "CORE_DEPLOYABLE",
          "divergence": true,
          "divergence_reason": "initial_stop_distance_above_12pct",
          "entry_date": "2026-05-13",
          "entry_score": 96.8375,
          "entry_trade_id": "f8fbe854-5d93-405d-ac1e-4b06349b823e",
          "exit_count": 1,
          "exit_if_challenger": "no_entry",
          "exit_if_original": "hard_stop",
          "failure_type": "all_buy",
          "final_exit_return": -0.167514,
          "has_exit": true,
          "has_hard_stop": true,
          "initial_stop_distance_pct": -0.152571,
          "potential_false_positive": false,
          "realized_return": null,
          "ticker": "COHR",
          "total_realized_pnl": -274.56447,
          "universe_tier": "CORE"
        },
        {
          "best_exit_return": -0.258335,
          "blocked_positive_exit": false,
          "deployment_class": "EXTENDED_ALPHA_QUALIFIED",
          "divergence": true,
          "divergence_reason": "entry_score_below_85",
          "entry_date": "2026-05-18",
          "entry_score": 74.8002,
          "entry_trade_id": "93225044-f57c-4913-8949-8b564ba2d246",
          "exit_count": 1,
          "exit_if_challenger": "no_entry",
          "exit_if_original": "hard_stop",
          "failure_type": "all_buy",
          "final_exit_return": -0.258335,
          "has_exit": true,
          "has_hard_stop": true,
          "initial_stop_distance_pct": -0.097277,
          "potential_false_positive": false,
          "realized_return": null,
          "ticker": "ZS",
          "total_realized_pnl": -362.145991,
          "universe_tier": "EXTENDED"
        },
        {
          "best_exit_return": 0.071251,
          "blocked_positive_exit": true,
          "deployment_class": "EXTENDED_ALPHA_QUALIFIED",
          "divergence": true,
          "divergence_reason": "entry_score_below_85",
          "entry_date": "2026-05-19",
          "entry_score": 65.4007,
          "entry_trade_id": "f92f4df4-8089-4266-bbc9-79ed2f25a6ee",
          "exit_count": 5,
          "exit_if_challenger": "no_entry",
          "exit_if_original": "hard_stop",
          "failure_type": "all_buy",
          "final_exit_return": 0.021168,
          "has_exit": true,
          "has_hard_stop": false,
          "initial_stop_distance_pct": -0.061315,
          "potential_false_positive": true,
          "realized_return": null,
          "ticker": "TMDX",
          "total_realized_pnl": 84.384457,
          "universe_tier": "EXTENDED"
        },
        {
          "best_exit_return": -0.121938,
          "blocked_positive_exit": false,
          "deployment_class": "EXTENDED_ALPHA_QUALIFIED",
          "divergence": true,
          "divergence_reason": "entry_score_below_85 + initial_stop_distance_above_12pct",
          "entry_date": "2026-05-27",
          "entry_score": 80.0227,
          "entry_trade_id": "a03942ca-546d-481d-bb64-4d62afcf8e83",
          "exit_count": 1,
          "exit_if_challenger": "no_entry",
          "exit_if_original": "hard_stop",
          "failure_type": "all_buy",
          "final_exit_return": -0.121938,
          "has_exit": true,
          "has_hard_stop": true,
          "initial_stop_distance_pct": -0.120372,
          "potential_false_positive": false,
          "realized_return": null,
          "ticker": "BEAM",
          "total_realized_pnl": -180.288063,
          "universe_tier": "EXTENDED"
        },
        {
          "best_exit_return": 0.126893,
          "blocked_positive_exit": false,
          "deployment_class": "EXTENDED_ALPHA_QUALIFIED",
          "divergence": false,
          "divergence_reason": null,
          "entry_date": "2026-05-29",
          "entry_score": 100.0,
          "entry_trade_id": "67d8096a-aa9e-4513-8eab-4785e75e24f8",
          "exit_count": 2,
          "exit_if_challenger": "same_as_original",
          "exit_if_original": "hard_stop",
          "failure_type": "all_buy",
          "final_exit_return": -0.016764,
          "has_exit": true,
          "has_hard_stop": true,
          "initial_stop_distance_pct": -0.061314,
          "potential_false_positive": false,
          "realized_return": null,
          "ticker": "SNOW",
          "total_realized_pnl": 51.065473,
          "universe_tier": "EXTENDED"
        },
        {
          "best_exit_return": 0.122304,
          "blocked_positive_exit": true,
          "deployment_class": "EXTENDED_ALPHA_QUALIFIED",
          "divergence": true,
          "divergence_reason": "entry_score_below_85",
          "entry_date": "2026-06-05",
          "entry_score": 49.3639,
          "entry_trade_id": "b8edc6ac-5dce-40e0-8888-5ccdfff51ac3",
          "exit_count": 1,
          "exit_if_challenger": "no_entry",
          "exit_if_original": "hard_stop",
          "failure_type": "all_buy",
          "final_exit_return": 0.122304,
          "has_exit": true,
          "has_hard_stop": false,
          "initial_stop_distance_pct": -0.061314,
          "potential_false_positive": true,
          "realized_return": null,
          "ticker": "CAVA",
          "total_realized_pnl": 88.549335,
          "universe_tier": "EXTENDED"
        },
        {
          "best_exit_return": null,
          "blocked_positive_exit": false,
          "deployment_class": "EXTENDED_ALPHA_QUALIFIED",
          "divergence": true,
          "divergence_reason": "initial_stop_distance_above_12pct",
          "entry_date": "2026-06-09",
          "entry_score": 100.0,
          "entry_trade_id": "2bb84f50-5fe0-4feb-9c21-d3c4bf687459",
          "exit_count": 0,
          "exit_if_challenger": "no_entry",
          "exit_if_original": "hard_stop",
          "failure_type": "all_buy",
          "final_exit_return": null,
          "has_exit": false,
          "has_hard_stop": false,
          "initial_stop_distance_pct": -0.296953,
          "potential_false_positive": true,
          "realized_return": null,
          "ticker": "NUVL",
          "total_realized_pnl": null,
          "universe_tier": "EXTENDED"
        },
        {
          "best_exit_return": null,
          "blocked_positive_exit": false,
          "deployment_class": "CORE_DEPLOYABLE",
          "divergence": true,
          "divergence_reason": "initial_stop_distance_above_12pct",
          "entry_date": "2026-06-12",
          "entry_score": 86.0784,
          "entry_trade_id": "e47932c2-06a0-40ab-b2b2-b1a1d87a538f",
          "exit_count": 0,
          "exit_if_challenger": "no_entry",
          "exit_if_original": "hard_stop",
          "failure_type": "all_buy",
          "final_exit_return": null,
          "has_exit": false,
          "has_hard_stop": false,
          "initial_stop_distance_pct": -0.153954,
          "potential_false_positive": true,
          "realized_return": null,
          "ticker": "ARM",
          "total_realized_pnl": null,
          "universe_tier": "CORE"
        }
      ],
      "would_block_count": 9,
      "would_block_rate": 0.818182
    },
    "coverage_by_failure_type": {
      "failed_without_favorable_excursion": {
        "count": 1,
        "divergence_count": 1
      },
      "roundtrip_from_winner": {
        "count": 3,
        "divergence_count": 2
      },
      "small_pop_then_failed": {
        "count": 1,
        "divergence_count": 1
      }
    },
    "divergence_count": 4,
    "evaluated_hard_stop_count": 5,
    "interpretation": "Entry guard catches hard-stop failures but has high all-BUY false-positive risk; keep it diagnostic until replayed across full outcomes.",
    "rows": [
      {
        "deployment_class": "EXTENDED_ALPHA_QUALIFIED",
        "divergence": true,
        "divergence_reason": "entry_score_below_85",
        "entry_date": "2026-05-18",
        "entry_score": 74.8002,
        "exit_if_challenger": "no_entry",
        "exit_if_original": "hard_stop",
        "failure_type": "roundtrip_from_winner",
        "initial_stop_distance_pct": -0.097277,
        "realized_return": -0.258335,
        "ticker": "ZS",
        "universe_tier": "EXTENDED"
      },
      {
        "deployment_class": "EXTENDED_ALPHA_QUALIFIED",
        "divergence": true,
        "divergence_reason": "initial_stop_distance_above_12pct",
        "entry_date": "2026-05-06",
        "entry_score": 97.8174,
        "exit_if_challenger": "no_entry",
        "exit_if_original": "hard_stop",
        "failure_type": "roundtrip_from_winner",
        "initial_stop_distance_pct": -0.14479,
        "realized_return": -0.152833,
        "ticker": "IREN",
        "universe_tier": "EXTENDED"
      },
      {
        "deployment_class": "EXTENDED_ALPHA_QUALIFIED",
        "divergence": false,
        "divergence_reason": null,
        "entry_date": "2026-05-29",
        "entry_score": 100.0,
        "exit_if_challenger": "same_as_original",
        "exit_if_original": "hard_stop",
        "failure_type": "roundtrip_from_winner",
        "initial_stop_distance_pct": -0.061314,
        "realized_return": -0.016764,
        "ticker": "SNOW",
        "universe_tier": "EXTENDED"
      },
      {
        "deployment_class": "CORE_DEPLOYABLE",
        "divergence": true,
        "divergence_reason": "initial_stop_distance_above_12pct",
        "entry_date": "2026-05-13",
        "entry_score": 96.8375,
        "exit_if_challenger": "no_entry",
        "exit_if_original": "hard_stop",
        "failure_type": "failed_without_favorable_excursion",
        "initial_stop_distance_pct": -0.152571,
        "realized_return": -0.167514,
        "ticker": "COHR",
        "universe_tier": "CORE"
      },
      {
        "deployment_class": "EXTENDED_ALPHA_QUALIFIED",
        "divergence": true,
        "divergence_reason": "entry_score_below_85 + initial_stop_distance_above_12pct",
        "entry_date": "2026-05-27",
        "entry_score": 80.0227,
        "exit_if_challenger": "no_entry",
        "exit_if_original": "hard_stop",
        "failure_type": "small_pop_then_failed",
        "initial_stop_distance_pct": -0.120372,
        "realized_return": -0.121938,
        "ticker": "BEAM",
        "universe_tier": "EXTENDED"
      }
    ],
    "rule": "entry_score < 85 OR abs(initial_stop_distance_pct) > 0.12",
    "uses_future_path": false
  },
  "mode": "diagnostic_only",
  "winner_protection": {
    "coverage_by_failure_type": {
      "failed_without_favorable_excursion": {
        "count": 1,
        "divergence_count": 0
      },
      "roundtrip_from_winner": {
        "count": 3,
        "divergence_count": 3
      },
      "small_pop_then_failed": {
        "count": 1,
        "divergence_count": 0
      }
    },
    "divergence_count": 3,
    "estimated_loss_avoided_return_sum": 0.427932,
    "evaluated_hard_stop_count": 5,
    "interpretation": "Winner protection has path-level divergence on hard-stop roundtrips; test as the first replay challenger before entry gating.",
    "path_aware": true,
    "path_replay": {
      "activation_return": 0.08,
      "profiles": {
        "breakeven_floor": {
          "activated_count": 3,
          "divergence_count": 3,
          "estimated_return_improvement_sum": 0.137119,
          "estimated_return_improvement_summary": {
            "count": 5,
            "max": 0.134701,
            "mean": 0.027424,
            "median": 0.00104,
            "min": 0.0
          },
          "evaluated_count": 5,
          "rows": [
            {
              "activated_at": {
                "current_price": 189.72,
                "current_return": 0.082685,
                "peak_return": 0.082685,
                "price_path_points": 66
              },
              "challenger_return": -0.257295,
              "divergence": true,
              "divergence_reason": "peak_return_ge_8%_then_floor_0%_hit",
              "entry_date": "2026-05-18",
              "estimated_return_improvement": 0.00104,
              "exit_if_challenger": "breakeven_floor",
              "exit_if_original": "hard_stop",
              "original_return": -0.258335,
              "profile": "breakeven_floor",
              "review_points": 72,
              "ticker": "ZS",
              "triggered_at": {
                "challenger_return": -0.257295,
                "current_price": 130.145,
                "original_trigger": "hard_stop",
                "peak_return": 0.085709,
                "price_path_points": 74
              }
            },
            {
              "activated_at": {
                "current_price": 62.02,
                "current_return": 0.081049,
                "peak_return": 0.081049,
                "price_path_points": 37
              },
              "challenger_return": -0.018132,
              "divergence": true,
              "divergence_reason": "peak_return_ge_8%_then_floor_0%_hit",
              "entry_date": "2026-05-06",
              "estimated_return_improvement": 0.134701,
              "exit_if_challenger": "breakeven_floor",
              "exit_if_original": "hard_stop",
              "original_return": -0.152833,
              "profile": "breakeven_floor",
              "review_points": 109,
              "ticker": "IREN",
              "triggered_at": {
                "challenger_return": -0.018132,
                "current_price": 56.33,
                "original_trigger": "no_exit",
                "peak_return": 0.081049,
                "price_path_points": 41
              }
            },
            {
              "activated_at": {
                "current_price": 276.19,
                "current_return": 0.100618,
                "peak_return": 0.100618,
                "price_path_points": 13
              },
              "challenger_return": -0.015386,
              "divergence": true,
              "divergence_reason": "peak_return_ge_8%_then_floor_0%_hit",
              "entry_date": "2026-05-29",
              "estimated_return_improvement": 0.001378,
              "exit_if_challenger": "breakeven_floor",
              "exit_if_original": "hard_stop",
              "original_return": -0.016764,
              "profile": "breakeven_floor",
              "review_points": 36,
              "ticker": "SNOW",
              "triggered_at": {
                "challenger_return": -0.015386,
                "current_price": 247.08,
                "original_trigger": "hard_stop",
                "peak_return": 0.128473,
                "price_path_points": 38
              }
            },
            {
              "activated_at": null,
              "challenger_return": -0.167514,
              "divergence": false,
              "divergence_reason": null,
              "entry_date": "2026-05-13",
              "estimated_return_improvement": 0.0,
              "exit_if_challenger": "same_as_original",
              "exit_if_original": "hard_stop",
              "original_return": -0.167514,
              "profile": "breakeven_floor",
              "review_points": 48,
              "ticker": "COHR",
              "triggered_at": null
            },
            {
              "activated_at": null,
              "challenger_return": -0.121938,
              "divergence": false,
              "divergence_reason": null,
              "entry_date": "2026-05-27",
              "estimated_return_improvement": 0.0,
              "exit_if_challenger": "same_as_original",
              "exit_if_original": "hard_stop",
              "original_return": -0.121938,
              "profile": "breakeven_floor",
              "review_points": 143,
              "ticker": "BEAM",
              "triggered_at": null
            }
          ]
        },
        "profit_floor_3pct": {
          "activated_count": 3,
          "divergence_count": 3,
          "estimated_return_improvement_sum": 0.17418,
          "estimated_return_improvement_summary": {
            "count": 5,
            "max": 0.134701,
            "mean": 0.034836,
            "median": 0.00104,
            "min": 0.0
          },
          "evaluated_count": 5,
          "rows": [
            {
              "activated_at": {
                "current_price": 189.72,
                "current_return": 0.082685,
                "peak_return": 0.082685,
                "price_path_points": 66
              },
              "challenger_return": -0.257295,
              "divergence": true,
              "divergence_reason": "peak_return_ge_8%_then_floor_3%_hit",
              "entry_date": "2026-05-18",
              "estimated_return_improvement": 0.00104,
              "exit_if_challenger": "profit_floor_3pct",
              "exit_if_original": "hard_stop",
              "original_return": -0.258335,
              "profile": "profit_floor_3pct",
              "review_points": 72,
              "ticker": "ZS",
              "triggered_at": {
                "challenger_return": -0.257295,
                "current_price": 130.145,
                "original_trigger": "hard_stop",
                "peak_return": 0.085709,
                "price_path_points": 74
              }
            },
            {
              "activated_at": {
                "current_price": 62.02,
                "current_return": 0.081049,
                "peak_return": 0.081049,
                "price_path_points": 37
              },
              "challenger_return": -0.018132,
              "divergence": true,
              "divergence_reason": "peak_return_ge_8%_then_floor_3%_hit",
              "entry_date": "2026-05-06",
              "estimated_return_improvement": 0.134701,
              "exit_if_challenger": "profit_floor_3pct",
              "exit_if_original": "hard_stop",
              "original_return": -0.152833,
              "profile": "profit_floor_3pct",
              "review_points": 109,
              "ticker": "IREN",
              "triggered_at": {
                "challenger_return": -0.018132,
                "current_price": 56.33,
                "original_trigger": "no_exit",
                "peak_return": 0.081049,
                "price_path_points": 41
              }
            },
            {
              "activated_at": {
                "current_price": 276.19,
                "current_return": 0.100618,
                "peak_return": 0.100618,
                "price_path_points": 13
              },
              "challenger_return": 0.021675,
              "divergence": true,
              "divergence_reason": "peak_return_ge_8%_then_floor_3%_hit",
              "entry_date": "2026-05-29",
              "estimated_return_improvement": 0.038439,
              "exit_if_challenger": "profit_floor_3pct",
              "exit_if_original": "hard_stop",
              "original_return": -0.016764,
              "profile": "profit_floor_3pct",
              "review_points": 36,
              "ticker": "SNOW",
              "triggered_at": {
                "challenger_return": 0.021675,
                "current_price": 256.38,
                "original_trigger": "no_exit",
                "peak_return": 0.128473,
                "price_path_points": 26
              }
            },
            {
              "activated_at": null,
              "challenger_return": -0.167514,
              "divergence": false,
              "divergence_reason": null,
              "entry_date": "2026-05-13",
              "estimated_return_improvement": 0.0,
              "exit_if_challenger": "same_as_original",
              "exit_if_original": "hard_stop",
              "original_return": -0.167514,
              "profile": "profit_floor_3pct",
              "review_points": 48,
              "ticker": "COHR",
              "triggered_at": null
            },
            {
              "activated_at": null,
              "challenger_return": -0.121938,
              "divergence": false,
              "divergence_reason": null,
              "entry_date": "2026-05-27",
              "estimated_return_improvement": 0.0,
              "exit_if_challenger": "same_as_original",
              "exit_if_original": "hard_stop",
              "original_return": -0.121938,
              "profile": "profit_floor_3pct",
              "review_points": 143,
              "ticker": "BEAM",
              "triggered_at": null
            }
          ]
        }
      }
    },
    "rows": [
      {
        "divergence": true,
        "divergence_reason": "peak_return_above_8pct_then_negative_hard_stop",
        "entry_date": "2026-05-18",
        "estimated_loss_avoided_return": 0.258335,
        "exit_if_challenger": "breakeven_or_profit_floor",
        "exit_if_original": "hard_stop",
        "failure_type": "roundtrip_from_winner",
        "holding_days": 6,
        "peak_return_during_hold": 0.085709,
        "realized_return": -0.258335,
        "ticker": "ZS"
      },
      {
        "divergence": true,
        "divergence_reason": "peak_return_above_8pct_then_negative_hard_stop",
        "entry_date": "2026-05-06",
        "estimated_loss_avoided_return": 0.152833,
        "exit_if_challenger": "breakeven_or_profit_floor",
        "exit_if_original": "hard_stop",
        "failure_type": "roundtrip_from_winner",
        "holding_days": 8,
        "peak_return_during_hold": 0.081049,
        "realized_return": -0.152833,
        "ticker": "IREN"
      },
      {
        "divergence": true,
        "divergence_reason": "peak_return_above_8pct_then_negative_hard_stop",
        "entry_date": "2026-05-29",
        "estimated_loss_avoided_return": 0.016764,
        "exit_if_challenger": "breakeven_or_profit_floor",
        "exit_if_original": "hard_stop",
        "failure_type": "roundtrip_from_winner",
        "holding_days": 3,
        "peak_return_during_hold": 0.128473,
        "realized_return": -0.016764,
        "ticker": "SNOW"
      },
      {
        "divergence": false,
        "divergence_reason": null,
        "entry_date": "2026-05-13",
        "estimated_loss_avoided_return": 0.0,
        "exit_if_challenger": "same_as_original",
        "exit_if_original": "hard_stop",
        "failure_type": "failed_without_favorable_excursion",
        "holding_days": 4,
        "peak_return_during_hold": 0.004446,
        "realized_return": -0.167514,
        "ticker": "COHR"
      },
      {
        "divergence": false,
        "divergence_reason": null,
        "entry_date": "2026-05-27",
        "estimated_loss_avoided_return": 0.0,
        "exit_if_challenger": "same_as_original",
        "exit_if_original": "hard_stop",
        "failure_type": "small_pop_then_failed",
        "holding_days": 11,
        "peak_return_during_hold": 0.021429,
        "realized_return": -0.121938,
        "ticker": "BEAM"
      }
    ],
    "rule": "after observed peak_return >= 0.08, protect runner at breakeven/profit-protection floor",
    "uses_future_path": false
  }
}
```
