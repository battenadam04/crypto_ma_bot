"""Tests for the EOD signal tracker."""

import pytest
from unittest.mock import MagicMock

from utils.signalTracker import (
    record_signal, get_daily_signals, reset_daily_signals,
    build_eod_summary, _resolve_signal,
)


class TestRecordSignal:
    def setup_method(self):
        reset_daily_signals()

    def test_records_signal(self):
        record_signal('BTC/USDT', 'long', 'trend', 100.0, 105.0, 95.0)
        signals = get_daily_signals()
        assert len(signals) == 1
        assert signals[0]['symbol'] == 'BTC/USDT'
        assert signals[0]['direction'] == 'long'
        assert signals[0]['entry'] == 100.0

    def test_records_multiple(self):
        record_signal('BTC/USDT', 'long', 'trend', 100.0, 105.0, 95.0)
        record_signal('ETH/USDT', 'short', 'range', 3000.0, 2900.0, 3100.0)
        assert len(get_daily_signals()) == 2

    def test_reset_clears(self):
        record_signal('BTC/USDT', 'long', 'trend', 100.0, 105.0, 95.0)
        reset_daily_signals()
        assert len(get_daily_signals()) == 0

    def test_alert_ledger_appends_and_does_not_rewrite(self, tmp_path, monkeypatch):
        import json
        from utils import signalTracker as st

        ledger = tmp_path / "alert_ledger.jsonl"
        monkeypatch.setattr(st, "_ALERT_LEDGER_FILE", str(ledger))
        record_signal('BTC/USDT', 'long', 'trend', 100.0, 105.0, 95.0)
        first_line = ledger.read_text().splitlines()[0]
        st._append_alert_ledger(
            {
                "kind": "outcome",
                "id": "later",
                "symbol": "BTC/USDT",
                "result": "loss",
                "pnl_pct": -1.0,
                "resolved_at": "2026-12-12T00:00:00+00:00",
            }
        )
        lines = ledger.read_text().splitlines()
        assert len(lines) == 2
        first = json.loads(lines[0])
        second = json.loads(lines[1])
        assert first["kind"] == "alert"
        assert first["side"] == "long"
        assert first["price"] == 100.0
        assert first["stop"] == 95.0
        assert first["target"] == 105.0
        assert first["config_sha256"]
        assert second["kind"] == "outcome"
        assert lines[0] == first_line


class TestResolveSignal:
    def test_long_win(self):
        exchange = MagicMock()
        exchange.fetch_ticker.return_value = {'last': 110.0}
        signal = {'symbol': 'BTC/USDT', 'direction': 'long', 'entry': 100.0, 'tp': 105.0, 'sl': 95.0}
        result, pnl = _resolve_signal(signal, exchange)
        assert result == 'win'
        assert pnl > 0

    def test_long_loss(self):
        exchange = MagicMock()
        exchange.fetch_ticker.return_value = {'last': 90.0}
        signal = {'symbol': 'BTC/USDT', 'direction': 'long', 'entry': 100.0, 'tp': 105.0, 'sl': 95.0}
        result, pnl = _resolve_signal(signal, exchange)
        assert result == 'loss'
        assert pnl < 0

    def test_long_open(self):
        exchange = MagicMock()
        exchange.fetch_ohlcv.return_value = []
        exchange.fetch_ticker.return_value = {'last': 102.0}
        signal = {'symbol': 'BTC/USDT', 'direction': 'long', 'entry': 100.0, 'tp': 105.0, 'sl': 95.0}
        result, pnl = _resolve_signal(signal, exchange)
        assert result == 'open'
        assert pnl > 0

    def test_long_win_from_wick_not_last_price(self):
        """TP was touched then price retraced — last price would wrongly say open."""
        from datetime import datetime, timezone, timedelta
        exchange = MagicMock()
        ts = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        # OHLCV: [ts, open, high, low, close, vol]
        exchange.fetch_ohlcv.return_value = [
            [0, 100.0, 106.0, 99.5, 101.0, 1],  # high tags TP 105
        ]
        exchange.fetch_ticker.return_value = {'last': 101.0}
        signal = {
            'symbol': 'BTC/USDT', 'direction': 'long', 'entry': 100.0,
            'tp': 105.0, 'sl': 95.0, 'timestamp': ts,
        }
        result, pnl = _resolve_signal(signal, exchange)
        assert result == 'win'
        assert pnl > 0

    def test_long_loss_from_wick(self):
        from datetime import datetime, timezone, timedelta
        exchange = MagicMock()
        ts = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        exchange.fetch_ohlcv.return_value = [
            [0, 100.0, 101.0, 94.0, 100.5, 1],
        ]
        signal = {
            'symbol': 'BTC/USDT', 'direction': 'long', 'entry': 100.0,
            'tp': 105.0, 'sl': 95.0, 'timestamp': ts,
        }
        result, pnl = _resolve_signal(signal, exchange)
        assert result == 'loss'
        assert pnl < 0

    def test_bar_open_starts_walk_at_candle_close(self):
        from datetime import datetime, timezone
        exchange = MagicMock()
        exchange.fetch_ohlcv.return_value = [
            [0, 100.0, 106.0, 99.0, 104.0, 1],
        ]
        signal = {
            "symbol": "BTC/USDT",
            "direction": "long",
            "entry": 100.0,
            "tp": 105.0,
            "sl": 95.0,
            "timeframe": "15m",
            "timestamp": "2026-09-28T10:19:00+00:00",
            "bar_open": "2026-09-28T10:00:00+00:00",
        }
        result, pnl = _resolve_signal(signal, exchange)
        assert result == "win"
        assert pnl > 0
        since = exchange.fetch_ohlcv.call_args.kwargs["since"]
        expected = int(datetime(2026, 9, 28, 10, 15, tzinfo=timezone.utc).timestamp() * 1000)
        assert since == expected

    def test_expired_when_lookahead_passed_without_touch(self):
        from datetime import datetime, timezone, timedelta
        exchange = MagicMock()
        ts = (datetime.now(timezone.utc) - timedelta(hours=20)).isoformat()
        exchange.fetch_ohlcv.return_value = [
            [0, 100.0, 101.0, 99.0, 100.4, 1],
        ]
        signal = {
            'symbol': 'BTC/USDT', 'direction': 'long', 'entry': 100.0,
            'tp': 105.0, 'sl': 95.0, 'timestamp': ts,
        }
        result, pnl = _resolve_signal(signal, exchange)
        assert result == 'expired'

    def test_short_win(self):
        exchange = MagicMock()
        exchange.fetch_ticker.return_value = {'last': 90.0}
        signal = {'symbol': 'BTC/USDT', 'direction': 'short', 'entry': 100.0, 'tp': 95.0, 'sl': 105.0}
        result, pnl = _resolve_signal(signal, exchange)
        assert result == 'win'
        assert pnl > 0

    def test_short_loss(self):
        exchange = MagicMock()
        exchange.fetch_ticker.return_value = {'last': 110.0}
        signal = {'symbol': 'BTC/USDT', 'direction': 'short', 'entry': 100.0, 'tp': 95.0, 'sl': 105.0}
        result, pnl = _resolve_signal(signal, exchange)
        assert result == 'loss'
        assert pnl < 0

    def test_missing_tp_sl(self):
        exchange = MagicMock()
        signal = {'symbol': 'BTC/USDT', 'direction': 'long', 'entry': 100.0, 'tp': None, 'sl': None}
        result, pnl = _resolve_signal(signal, exchange)
        assert result == 'unresolved'

    def test_exchange_error(self):
        exchange = MagicMock()
        exchange.fetch_ticker.side_effect = Exception("API error")
        signal = {'symbol': 'BTC/USDT', 'direction': 'long', 'entry': 100.0, 'tp': 105.0, 'sl': 95.0}
        result, pnl = _resolve_signal(signal, exchange)
        assert result == 'unresolved'


class TestBuildEodSummary:
    def setup_method(self):
        reset_daily_signals()

    def test_no_signals_returns_none(self):
        exchange = MagicMock()
        assert build_eod_summary(exchange) is None

    def test_with_signals(self):
        record_signal('BTC/USDT', 'long', 'trend', 100.0, 105.0, 95.0)
        exchange = MagicMock()
        exchange.fetch_ticker.return_value = {'last': 110.0}
        summary = build_eod_summary(exchange, persist=False)
        assert summary is not None
        assert 'BTC/USDT' in summary
        assert 'WIN' in summary
        assert 'Win rate' in summary

    def test_persists_daily_results(self, tmp_path, monkeypatch):
        import utils.signalTracker as st

        out = tmp_path / "daily_results.jsonl"
        monkeypatch.setattr(st, "_DAILY_RESULTS_FILE", str(out))
        record_signal('BTC/USDT', 'long', 'trend', 100.0, 105.0, 95.0)
        exchange = MagicMock()
        exchange.fetch_ticker.return_value = {'last': 110.0}
        summary = build_eod_summary(exchange, persist=True)
        assert summary is not None
        assert out.is_file()
        row = __import__('json').loads(out.read_text().strip().splitlines()[-1])
        assert row['signals'] == 1
        assert row['wins'] == 1
        assert row['positive_day'] is True

    def test_persist_logs_eod_totals(self, tmp_path, monkeypatch):
        import utils.signalTracker as st

        out = tmp_path / "daily_results.jsonl"
        monkeypatch.setattr(st, "_DAILY_RESULTS_FILE", str(out))
        logged = []
        monkeypatch.setattr(st, "log_event", logged.append)
        record_signal('BTC/USDT', 'long', 'trend', 100.0, 105.0, 95.0)
        exchange = MagicMock()
        exchange.fetch_ticker.return_value = {'last': 110.0}
        build_eod_summary(exchange, persist=True)
        totals = [line for line in logged if line.startswith("EOD totals ")]
        assert len(totals) == 1
        assert "wins=1" in totals[0]
        assert "losses=0" in totals[0]
        assert "sum_pnl_pct=" in totals[0]

    def test_daily_signals_survive_reload(self, tmp_path, monkeypatch):
        import utils.signalTracker as st

        path = tmp_path / "daily_signals.json"
        monkeypatch.setattr(st, "_DAILY_SIGNALS_FILE", str(path))
        st._daily_loaded = False
        st._daily_signals.clear()
        record_signal('ETH/USDT', 'short', 'trend', 2000.0, 1900.0, 2100.0)
        assert path.is_file()
        # Simulate process restart
        st._daily_loaded = False
        st._daily_signals.clear()
        restored = get_daily_signals()
        assert len(restored) == 1
        assert restored[0]['symbol'] == 'ETH/USDT'
