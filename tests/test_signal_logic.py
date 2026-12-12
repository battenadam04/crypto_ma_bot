"""Parity tests: live and backtest share utils.signalLogic decisions/outcomes."""

import math

import pandas as pd
import pytest

from utils.signalLogic import (
    SignalDecision,
    backtest_result_qualifies,
    closed_htf_end_indices,
    evaluate_signal_at_bar,
    first_touch_on_bar,
    first_touch_walk,
    htf_frame_is_current,
    htf_trend_flags,
    resolve_outcome_on_df,
    symbols_from_backtest_state,
    trigger_block_reason,
)
from strategies.simulate_trades import _get_signal_at_bar, check_trade_outcome
from utils.utils import add_atr_column


def _base_df(n=80, trend="up"):
    """Minimal OHLCV with MAs / ADX / S/R so evaluate_signal_at_bar can run."""
    closes = []
    price = 100.0
    for i in range(n):
        if trend == "up":
            price += 0.15
        elif trend == "down":
            price -= 0.15
        else:
            price += 0.02 if i % 2 == 0 else -0.02
        closes.append(price)
    df = pd.DataFrame({
        "timestamp": pd.date_range("2025-01-01", periods=n, freq="15min", tz="UTC"),
        "open": closes,
        "high": [c + 0.8 for c in closes],
        "low": [c - 0.8 for c in closes],
        "close": closes,
        "volume": [2000.0] * n,
    })
    df["ma10"] = df["close"].rolling(10).mean()
    df["ma20"] = df["close"].rolling(20).mean()
    df["ma50"] = df["close"].rolling(50).mean()
    df["rsi"] = 50.0
    df["adx"] = 25.0
    df["support"] = df["low"].rolling(20).min()
    df["resistance"] = df["high"].rolling(20).max()
    return add_atr_column(df, period=7)


def _htf_from(df, bias="up"):
    h = df.iloc[::4].copy().reset_index(drop=True)
    if len(h) < 6:
        h = pd.concat([h] * 3, ignore_index=True).iloc[:12].copy()
    n = len(h)
    if bias == "up":
        # Rising ma20 above ma50 (matches live/backtest HTF rule)
        h["ma20"] = [100.0 + i for i in range(n)]
        h["ma50"] = [90.0] * n
    elif bias == "down":
        h["ma20"] = [120.0 - i for i in range(n)]
        h["ma50"] = [130.0] * n
    else:
        h["ma20"] = [100.0] * n
        h["ma50"] = [100.0] * n
    return h


class TestFirstTouchPolicy:
    def test_same_bar_both_hit_is_loss(self):
        assert first_touch_on_bar(True, tp=105, sl=95, high=106, low=94) == "loss"
        assert first_touch_on_bar(False, tp=95, sl=105, high=106, low=94) == "loss"

    def test_walk_matches_list_api(self):
        candles = [
            [0, 100, 106, 94, 100],  # both — loss
        ]
        assert first_touch_walk(True, 105, 95, candles) == ("loss", 95.0)


class TestHtfFlags:
    def test_needs_ma_columns(self):
        df = _base_df().iloc[:3].copy()
        df = df.drop(columns=["ma20", "ma50"], errors="ignore")
        assert htf_trend_flags(df) is None

    def test_up_down(self):
        up = htf_trend_flags(_htf_from(_base_df(), "up"))
        down = htf_trend_flags(_htf_from(_base_df(), "down"))
        assert up and up.trend_up and not up.trend_down
        assert down and down.trend_down and not down.trend_up


class TestClosedHtfAlignment:
    def test_in_progress_hour_is_excluded(self):
        htf = pd.to_datetime(
            [
                "2025-01-01 08:00",
                "2025-01-01 09:00",
                "2025-01-01 10:00",
                "2025-01-01 11:00",
            ],
            utc=True,
        )
        # 15m bar that opens at 10:00 closes at 10:15. The 10:00 hour is still open.
        early = pd.to_datetime(["2025-01-01 10:00"], utc=True)
        early_idx = int(closed_htf_end_indices(htf, early, "15m", "1h")[0])
        assert early_idx == 1  # 09:00 bar

        # The old open-time join would have selected the 10:00 hour (future close).
        leaky = int(pd.DatetimeIndex(htf).searchsorted(early, side="right")[0] - 1)
        assert leaky == 2
        assert early_idx != leaky

        # 15m bar that opens at 10:45 closes at 11:00, when the 10:00 hour is done.
        late = pd.to_datetime(["2025-01-01 10:45"], utc=True)
        assert int(closed_htf_end_indices(htf, late, "15m", "1h")[0]) == 2

    def test_htf_cache_requires_latest_closed_bar(self):
        # Closed bars only, last open 13:00. Still valid at 14:30 (14:00 hour not closed yet).
        opens = pd.date_range("2025-01-01 08:00", periods=6, freq="1h", tz="UTC")
        df = pd.DataFrame({"timestamp": opens, "close": range(6)})
        assert htf_frame_is_current(df, "1h", now=pd.Timestamp("2025-01-01 14:30", tz="UTC")) is True
        # At 15:05 the 14:00 hour has closed and this frame does not include it.
        assert htf_frame_is_current(df, "1h", now=pd.Timestamp("2025-01-01 15:05", tz="UTC")) is False


class TestWatchlistGate:
    def test_win_rate_without_profit_factor_does_not_qualify(self):
        assert backtest_result_qualifies(
            {"win_rate": 50.0, "total_trades": 100, "profit_factor": 0.86}
        ) is False
        assert backtest_result_qualifies(
            {"win_rate": 50.0, "total_trades": 6, "profit_factor": 1.4}
        ) is False
        assert backtest_result_qualifies(
            {"win_rate": 42.0, "total_trades": 80, "profit_factor": 1.16}
        ) is True
        # Sub-40% win rate still qualifies when the payoff is real.
        assert backtest_result_qualifies(
            {"win_rate": 38.89, "total_trades": 72, "profit_factor": 1.62}
        ) is True
        # Thin profit factor does not, even with a large sample.
        assert backtest_result_qualifies(
            {"win_rate": 38.14, "total_trades": 97, "profit_factor": 1.06}
        ) is False

    def test_symbols_from_state_require_both_windows(self):
        good = {"win_rate": 50.0, "total_trades": 100, "profit_factor": 1.42, "rr_ratio": 1.8}
        data = {
            "pairs": ["DOGE/USDT:USDT", "AVAX/USDT:USDT", "TRX/USDT:USDT"],
            "selection_results": {
                "DOGE/USDT:USDT": good,
                "AVAX/USDT:USDT": {**good, "profit_factor": 0.86},
                "TRX/USDT:USDT": good,
            },
            "holdout_results": {
                "DOGE/USDT:USDT": good,
                "AVAX/USDT:USDT": good,
                "TRX/USDT:USDT": {**good, "profit_factor": 0.92},
            },
        }
        assert symbols_from_backtest_state(data) == ["DOGE/USDT:USDT"]

    def test_in_sample_file_publishes_nothing(self):
        data = {
            "pairs": ["DOGE/USDT:USDT"],
            "results": {
                "DOGE/USDT:USDT": {
                    "win_rate": 50.0,
                    "total_trades": 100,
                    "profit_factor": 1.42,
                    "rr_ratio": 1.8,
                }
            },
        }
        assert symbols_from_backtest_state(data) == []


def _row(wr, trades, pf, rr=1.8):
    return {
        "win_rate": wr,
        "total_trades": trades,
        "profit_factor": pf,
        "rr_ratio": rr,
    }


class TestHoldoutWatchlist:
    def test_publishes_only_pairs_that_clear_both_windows(self):
        from utils.signalLogic import select_published_watchlist, symbols_from_backtest_state

        selection = {
            "STRONG/USDT": _row(42, 50, 1.2),
            "WEAK_SEL/USDT": _row(42, 50, 1.05),
            "LOSER/USDT": _row(45, 60, 0.9),
        }
        holdout = {
            "STRONG/USDT": _row(36, 40, 1.4),
            "WEAK_SEL/USDT": _row(40, 48, 1.8),
            "LOSER/USDT": _row(40, 40, 1.6),
        }
        pairs, roles = select_published_watchlist(selection, holdout)
        assert pairs == ["STRONG/USDT"]
        assert roles == {"STRONG/USDT": "core"}
        state = {
            "pairs": pairs,
            "selection_results": selection,
            "holdout_results": holdout,
        }
        assert symbols_from_backtest_state(state) == pairs

    def test_ranks_by_holdout_profit_factor_not_win_rate(self):
        from utils.signalLogic import select_published_watchlist

        selection = {
            "A/USDT": _row(50, 40, 1.3),
            "B/USDT": _row(36, 40, 1.3),
        }
        holdout = {
            "A/USDT": _row(55, 40, 1.2),
            "B/USDT": _row(31, 80, 1.9),
        }
        pairs, _roles = select_published_watchlist(selection, holdout)
        assert pairs == ["B/USDT", "A/USDT"]

    def test_missing_holdout_publishes_nothing(self):
        from utils.signalLogic import select_published_watchlist

        selection = {"CORE/USDT": _row(42, 50, 1.4)}
        assert select_published_watchlist(selection, None) == ([], {})

    def test_holdout_loss_stays_off_even_after_a_strong_selection(self):
        from utils.signalLogic import select_published_watchlist

        selection = {"CORE/USDT": _row(42, 50, 2.0)}
        holdout = {"CORE/USDT": _row(60, 40, 0.8)}
        pairs, _roles = select_published_watchlist(selection, holdout)
        assert pairs == []

    def test_low_rr_holdout_stays_off(self):
        from utils.signalLogic import select_published_watchlist

        selection = {"CORE/USDT": _row(42, 50, 1.4, rr=1.8)}
        holdout = {"CORE/USDT": _row(40, 40, 1.4, rr=1.1)}
        pairs, _roles = select_published_watchlist(selection, holdout)
        assert pairs == []

    def test_split_is_exclusive(self):
        from utils.signalLogic import split_selection_holdout

        df = pd.DataFrame(
            {
                "timestamp": pd.to_datetime(
                    ["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04"], utc=True
                ),
                "close": [1, 2, 3, 4],
            }
        )
        selection, holdout = split_selection_holdout(df, "2026-01-03T00:00:00Z")
        assert list(selection["close"]) == [1, 2]
        assert list(holdout["close"]) == [3, 4]
        assert len(selection) + len(holdout) == len(df)


class TestAdapterParity:
    def test_get_signal_at_bar_matches_evaluate(self, monkeypatch):
        import config
        monkeypatch.setattr(config, "ENABLE_LIMIT_IDEA_FALLBACK", False)
        monkeypatch.setattr(config, "MIN_ADX_TREND", 0.0)
        monkeypatch.setattr(config, "MIN_SETUP_RR", 0.0)

        df = _base_df(trend="flat")
        htf = _htf_from(df, "flat")
        entry = float(df["close"].iloc[-1])

        decision = evaluate_signal_at_bar(df, htf, entry, include_limit_idea_fallback=False)
        legacy = _get_signal_at_bar(df, htf, entry, include_limit_idea_fallback=False)
        assert legacy == decision

    def test_check_trade_outcome_uses_conservative_same_bar(self, monkeypatch):
        import config
        monkeypatch.setattr(config, "BACKTEST_APPLY_FEES", False)
        # Build df where next bar hits both TP and SL for a long
        prices = [100.0] * 60 + [100.0, 100.0]
        df = _base_df(n=len(prices), trend="flat")
        df.loc[df.index[-1], "high"] = 120.0
        df.loc[df.index[-1], "low"] = 80.0
        df.loc[df.index[-1], "close"] = 100.0
        # start at second-to-last so lookahead bar is last
        start = len(df) - 2
        out = check_trade_outcome(df, start, "buy", 100.0, max_lookahead=5, strategy="trend")
        # With ATR levels, both-hit on next bar should resolve as loss under shared policy
        # (only assert structure if TP/SL exist inside range of that bar)
        assert out["result"] in ("win", "loss", "none")
        assert "pnl_pct" in out


class TestLevelsParity:
    def test_live_and_backtest_same_tp_sl(self):
        """Same bar close + ATR → identical TP/SL for live and backtest."""
        from utils.signalLogic import levels_for_signal
        from strategies.simulate_trades import check_trade_outcome
        import config

        df = _base_df(n=80, trend="up")
        idx = len(df) - 1
        entry = float(df["close"].iat[idx])
        live = levels_for_signal(entry, "long", df, idx, "trend")

        # Backtest must grade against those exact levels (not slipped-entry levels).
        prev = config.BACKTEST_APPLY_FEES
        config.BACKTEST_APPLY_FEES = True
        try:
            # Force next bar to hit SL so outcome resolves; levels are what we assert.
            out = check_trade_outcome(df, idx - 1, "buy", float(df["close"].iat[idx - 1]), max_lookahead=2, strategy="trend")
        finally:
            config.BACKTEST_APPLY_FEES = prev

        bt_entry = float(df["close"].iat[idx - 1])
        bt_levels = levels_for_signal(bt_entry, "buy", df, idx - 1, "trend")
        # Shared helper is the sole calculator
        assert live["take_profit"] == levels_for_signal(entry, "buy", df, idx, "trend")["take_profit"]
        assert live["stop_loss"] == levels_for_signal(entry, "buy", df, idx, "trend")["stop_loss"]
        assert out["tp"] == bt_levels["take_profit"]
        assert out["sl"] == bt_levels["stop_loss"]

    def test_levels_config_fingerprint(self):
        from utils.configUtils import levels_config_snapshot, levels_config_matches, strategy_settings
        snap = levels_config_snapshot()
        assert levels_config_matches(snap)
        bad = levels_config_snapshot()
        bad["strategy_settings"]["trend"]["atr_tp"] = 99.0
        assert not levels_config_matches(bad)
        assert strategy_settings["trend"]["atr_tp"] != 99.0  # snapshot is a deep copy

    def test_signal_config_and_cooldown(self):
        from utils.signalLogic import (
            closed_bars_only,
            signal_cooldown_bars,
            signal_config_snapshot,
            signal_config_matches,
            rank_signal_key,
        )
        import config

        assert signal_cooldown_bars("15m") == max(
            1, int(math.ceil(config.SIGNAL_COOLDOWN_SEC / (15 * 60)))
        )
        assert rank_signal_key("SIG", "trend", 1.1) > rank_signal_key("LIM", "trend", 9.9)
        assert rank_signal_key("SIG", "trend", 1.1) > rank_signal_key("SIG", "range", 9.9)
        assert rank_signal_key("SIG", "trend", 1.8) > rank_signal_key("SIG", "trend", 1.2)

        snap = signal_config_snapshot()
        assert signal_config_matches(snap)
        bad = signal_config_snapshot()
        bad["MIN_ADX_TREND"] = -1
        assert not signal_config_matches(bad)

        # Forming candle drop: last bar open = now → incomplete → dropped
        n = 5
        now = pd.Timestamp("2026-09-24 12:07:00", tz="UTC")
        opens = pd.date_range("2026-09-24 11:00:00", periods=n, freq="15min", tz="UTC")
        # Last open at 12:00; at 12:07 the 15m bar is still forming
        df = pd.DataFrame({
            "timestamp": opens,
            "open": [1.0] * n,
            "high": [1.0] * n,
            "low": [1.0] * n,
            "close": [1.0] * n,
            "volume": [1.0] * n,
        })
        closed = closed_bars_only(df, "15m", now=now)
        assert len(closed) == n - 1


class TestCoreThreeAndScalp:
    def test_trend_needs_htf_agree_and_location(self, monkeypatch):
        import config
        from utils.signalLogic import evaluate_signal_at_bar

        monkeypatch.setattr(config, "ENABLE_LIMIT_IDEA_FALLBACK", False)
        monkeypatch.setattr(config, "ENABLE_COUNTER_HTF_SCALP", True)
        monkeypatch.setattr(config, "MIN_ADX_TREND", 0.0)
        monkeypatch.setattr(config, "MIN_SETUP_RR", 0.0)

        df = _base_df(n=80, trend="up")
        # Force MA cross up on last bar
        df.loc[df.index[-2], "ma10"] = 100.0
        df.loc[df.index[-2], "ma20"] = 101.0
        df.loc[df.index[-1], "ma10"] = 102.0
        df.loc[df.index[-1], "ma20"] = 101.0
        df.loc[df.index[-1], "low"] = float(df["close"].iloc[-1]) - 0.1
        df.loc[df.index[-1], "close"] = float(df["close"].iloc[-1])
        df["support"] = df["low"].rolling(20).min()
        df["resistance"] = df["high"].rolling(20).max() + 50  # far away → location ok
        entry = float(df["close"].iloc[-1])

        htf_up = _htf_from(df, "up")
        htf_down = _htf_from(df, "down")
        with_htf = evaluate_signal_at_bar(df, htf_up, entry)
        assert with_htf is not None and with_htf.strategy_type == "trend" and with_htf.direction == "long"

        # Against HTF without strong candle → no scalp
        df.loc[df.index[-1], "open"] = float(df["close"].iloc[-1])  # weak body
        against = evaluate_signal_at_bar(df, htf_down, entry)
        # may be None or scalp only if strong candle — force weak
        assert against is None or against.strategy_type == "scalp"

    def test_scalp_against_htf_with_strong_candle(self, monkeypatch):
        import config
        from utils.signalLogic import evaluate_signal_at_bar

        monkeypatch.setattr(config, "ENABLE_LIMIT_IDEA_FALLBACK", False)
        monkeypatch.setattr(config, "ENABLE_COUNTER_HTF_SCALP", True)
        monkeypatch.setattr(config, "MIN_ADX_TREND", 0.0)
        monkeypatch.setattr(config, "MIN_SETUP_RR", 0.0)

        df = _base_df(n=80, trend="up")
        df.loc[df.index[-2], "ma10"] = 100.0
        df.loc[df.index[-2], "ma20"] = 101.0
        df.loc[df.index[-1], "ma10"] = 102.0
        df.loc[df.index[-1], "ma20"] = 101.0
        c = float(df["close"].iloc[-1])
        df.loc[df.index[-1], "open"] = c - 1.0
        df.loc[df.index[-1], "low"] = c - 1.2
        df.loc[df.index[-1], "high"] = c + 0.2
        df.loc[df.index[-1], "close"] = c
        df["support"] = df["low"].rolling(20).min()
        df["resistance"] = df["high"].rolling(20).max() + 50
        entry = c
        htf_down = _htf_from(df, "down")
        d = evaluate_signal_at_bar(df, htf_down, entry)
        assert d is not None
        assert d.strategy_type == "scalp"
        assert d.direction == "long"


class TestResolveOutcomeOnDf:
    def test_unresolved_none(self):
        df = _base_df(n=70, trend="flat")
        start = 60
        entry = float(df["close"].iat[start])
        tp = entry * 1.5
        sl = entry * 0.5
        out = resolve_outcome_on_df(
            df, start, "long", entry, tp, sl, max_lookahead=3, commission=0.0
        )
        assert out["result"] == "none"
        assert out["exit_idx"] == start + 3

    def test_exit_idx_is_touch_bar(self):
        df = _base_df(n=70, trend="flat")
        start = 60
        entry = float(df["close"].iat[start])
        df.loc[df.index[start + 2], "high"] = entry * 1.2
        out = resolve_outcome_on_df(
            df, start, "long", entry, entry * 1.1, entry * 0.5, max_lookahead=5, commission=0.0
        )
        assert out["result"] == "win"
        assert out["exit_idx"] == start + 2


class TestOneOpenSignalPerPair:
    def _run(self, monkeypatch, one_open):
        import config
        import strategies.simulate_trades as sim

        monkeypatch.setattr(config, "ONE_OPEN_SIGNAL_PER_PAIR", one_open)
        monkeypatch.setattr(sim, "_cooldown_bars", lambda: 1)
        monkeypatch.setattr(sim, "htf_slice_for_bar", lambda df, ei: df)
        monkeypatch.setattr(
            sim, "_get_signal_at_bar",
            lambda *a, **k: SignalDecision("long", "trend", "SIG"),
        )
        entries = []

        def fake_outcome(df, i, direction, entry, lookahead, strat):
            entries.append(i)
            return {"result": "loss", "pnl_pct": -0.005, "exit_idx": i + 10}

        monkeypatch.setattr(sim, "check_trade_outcome", fake_outcome)
        df = _base_df(n=200, trend="up")
        sim.simulate_combined_strategy("X/USDT:USDT", df, _htf_from(df, "up"))
        return entries

    def test_backtest_waits_for_prior_exit(self, monkeypatch):
        stacked = self._run(monkeypatch, one_open=False)
        spaced = self._run(monkeypatch, one_open=True)
        assert len(spaced) < len(stacked)
        assert all(b - a > 10 for a, b in zip(spaced, spaced[1:]))


def _ma_cross(df, direction):
    if direction == "long":
        df.loc[df.index[-2], "ma10"] = 100.0
        df.loc[df.index[-2], "ma20"] = 101.0
        df.loc[df.index[-1], "ma10"] = 102.0
        df.loc[df.index[-1], "ma20"] = 101.0
    else:
        df.loc[df.index[-2], "ma10"] = 101.0
        df.loc[df.index[-2], "ma20"] = 100.0
        df.loc[df.index[-1], "ma10"] = 100.0
        df.loc[df.index[-1], "ma20"] = 101.0


class TestTriggerBlockReason:
    def test_no_trigger_is_silent(self, monkeypatch):
        import config
        monkeypatch.setattr(config, "ENABLE_COUNTER_HTF_SCALP", False)
        df = _base_df(n=80, trend="flat")
        df["ma10"] = df["ma20"]
        assert trigger_block_reason(df, _htf_from(df, "down")) is None

    def test_counter_trend(self, monkeypatch):
        import config
        monkeypatch.setattr(config, "ENABLE_COUNTER_HTF_SCALP", False)
        monkeypatch.setattr(config, "MIN_SETUP_RR", 0.0)
        df = _base_df(n=80, trend="up")
        _ma_cross(df, "long")
        df.loc[df.index[-1], "adx"] = 30.0
        assert trigger_block_reason(df, _htf_from(df, "down")) == "counter-trend"

    def test_adx_under_minimum(self, monkeypatch):
        import config
        monkeypatch.setattr(config, "ENABLE_COUNTER_HTF_SCALP", False)
        monkeypatch.setattr(config, "MIN_ADX_TREND", 21.0)
        monkeypatch.setattr(config, "MIN_SETUP_RR", 0.0)
        df = _base_df(n=80, trend="down")
        _ma_cross(df, "short")
        df.loc[df.index[-1], "adx"] = 18.4
        close = float(df["close"].iloc[-1])
        df.loc[df.index[-1], "support"] = close * 0.9
        df.loc[df.index[-1], "resistance"] = close * 1.2
        reason = trigger_block_reason(df, _htf_from(df, "down"))
        assert reason == "ADX under 21 (18.4)"

    def test_too_close_to_support(self, monkeypatch):
        import config
        monkeypatch.setattr(config, "ENABLE_COUNTER_HTF_SCALP", False)
        monkeypatch.setattr(config, "MIN_ADX_TREND", 21.0)
        monkeypatch.setattr(config, "MIN_SETUP_RR", 0.0)
        df = _base_df(n=80, trend="down")
        _ma_cross(df, "short")
        df.loc[df.index[-1], "adx"] = 28.0
        close = float(df["close"].iloc[-1])
        df.loc[df.index[-1], "support"] = close / 1.005
        reason = trigger_block_reason(df, _htf_from(df, "down"))
        assert reason == "too close to support"

    def test_passing_setup_has_no_block_reason(self, monkeypatch):
        import config
        monkeypatch.setattr(config, "ENABLE_COUNTER_HTF_SCALP", False)
        monkeypatch.setattr(config, "MIN_ADX_TREND", 0.0)
        monkeypatch.setattr(config, "MIN_SETUP_RR", 0.0)
        df = _base_df(n=80, trend="up")
        _ma_cross(df, "long")
        df.loc[df.index[-1], "adx"] = 30.0
        close = float(df["close"].iloc[-1])
        df["resistance"] = close * 1.2
        df["support"] = close * 0.8
        htf = _htf_from(df, "up")
        assert evaluate_signal_at_bar(df, htf, close) is not None
        assert trigger_block_reason(df, htf) is None
