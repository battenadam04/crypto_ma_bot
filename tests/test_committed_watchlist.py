"""The committed screen must match the live signal knobs.

A file with no holdout block publishes no live pairs. Once a holdout block
is present, every published pair has to clear that unseen window. Hand-edited
win rates fail those checks.
"""

import json
import os

from utils.configUtils import levels_config_matches
from utils.signalLogic import (
    holdout_result_qualifies,
    signal_config_matches,
    symbols_from_backtest_state,
)

_STATE = os.path.join(os.path.dirname(__file__), "..", "last_backtest.json")


def _load():
    with open(_STATE) as f:
        data = json.load(f)
    assert isinstance(data, dict)
    return data


def test_committed_screen_matches_live_config():
    data = _load()
    assert data.get("run_at"), "last_backtest.json has no run_at; rerun the backtest"
    assert signal_config_matches(data.get("signal_config")), (
        "last_backtest.json was produced with different signal knobs. "
        "Rerun `python strategies/simulate_trades.py` and commit the file."
    )
    assert levels_config_matches(data.get("levels_config"))


def test_committed_pairs_clear_the_live_gate():
    data = _load()
    qualified = symbols_from_backtest_state(data)
    holdout = data.get("holdout_results") or {}
    # The file on disk was ranked on one window. Until a holdout screen is
    # written, the live bot must not keep scanning that list.
    if not holdout:
        assert qualified == []
        return
    for sym in qualified:
        assert holdout_result_qualifies(holdout.get(sym)), sym
    assert qualified == [
        p.strip() for p in (data.get("pairs") or []) if isinstance(p, str) and p.strip()
    ]
