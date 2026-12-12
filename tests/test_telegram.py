"""Tests for Telegram command handling."""

import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import config
from utils.telegramUtils import (
    handle_telegram_command,
    redact_telegram_secrets,
    _rate_limited,
    _send_timestamps,
)


class TestTelegramLogRedaction:
    def test_strips_bot_url_and_token(self):
        leaked = (
            "429 Client Error: Too Many Requests for url: "
            "https://api.telegram.org/bot123456789:AAAAAAAAAAAAAAAAAAAAAAAA"
            "/getUpdates?timeout=30&offset=1"
        )
        cleaned = redact_telegram_secrets(leaked)
        assert "api.telegram.org/bot123" not in cleaned
        assert "AAAAAAAAAAAAAAAAAAAAAAAA" not in cleaned
        assert "getUpdates" not in cleaned
        assert "<redacted>" in cleaned


class TestHandleTelegramCommand:
    def setup_method(self):
        config.TRADING_ENABLED = False
        config.TIMEFRAME = "15m"

    def test_on_enables_scanning(self):
        response, mode = handle_telegram_command("/on")
        assert config.TRADING_ENABLED is True
        assert "Signal scanning ON" in response

    def test_on_already_enabled(self):
        config.TRADING_ENABLED = True
        response, mode = handle_telegram_command("/on")
        assert "already" in response

    def test_off_disables(self):
        config.TRADING_ENABLED = True
        response, mode = handle_telegram_command("/off")
        assert config.TRADING_ENABLED is False
        assert "OFF" in response

    def test_off_already_disabled(self):
        config.TRADING_ENABLED = False
        response, mode = handle_telegram_command("/off")
        assert "already" in response

    def test_status_shows_signals_mode(self):
        config.TRADING_ENABLED = True
        config.LIVE_TRADING_ENABLED = False
        response, mode = handle_telegram_command("/status")
        assert "ON" in response
        assert "SIGNALS ONLY" in response
        assert "Edge" in response or "win rate" in response.lower()
        assert mode == 'HTML'

    def test_status_disabled(self):
        config.TRADING_ENABLED = False
        response, mode = handle_telegram_command("/status")
        assert "OFF" in response

    def test_help_returns_commands(self):
        response, mode = handle_telegram_command("/help")
        assert "/pairs" in response
        assert "/signals" in response
        assert "/backtest" in response
        assert "win rate" in response.lower()
        assert "/night" in response
        assert "/live" in response
        assert "/positions" in response
        assert "/guards" in response
        assert "/guide" in response
        assert mode == 'HTML'

    def test_member_cannot_change_timeframe(self, monkeypatch):
        monkeypatch.setattr(config, "TELEGRAM_ADMIN_IDS", "111")
        response, mode = handle_telegram_command("/timeframe 5m", user_id=999)
        assert "admin-only" in response.lower()
        assert mode == "HTML"

    def test_admin_can_change_timeframe(self, monkeypatch):
        monkeypatch.setattr(config, "TELEGRAM_ADMIN_IDS", "111")

        def _fake_set(tf):
            config.TIMEFRAME = tf
            return tf

        monkeypatch.setattr(config, "set_timeframe", _fake_set)
        response, mode = handle_telegram_command("/timeframe 5m", user_id=111)
        assert "5m" in response
        assert config.TIMEFRAME == "5m"
        assert mode == "HTML"

    def test_member_help_is_limited(self, monkeypatch):
        monkeypatch.setattr(config, "TELEGRAM_ADMIN_IDS", "111")
        response, mode = handle_telegram_command("/help", user_id=999)
        assert "Pro channel" in response
        assert "/live" not in response
        assert mode == "HTML"

    def test_member_can_read_status(self, monkeypatch):
        monkeypatch.setattr(config, "TELEGRAM_ADMIN_IDS", "111")
        config.TRADING_ENABLED = True
        response, mode = handle_telegram_command("/status", user_id=999)
        assert "ON" in response
        assert mode == "HTML"

    def test_empty_admin_ids_allows_all(self, monkeypatch):
        monkeypatch.setattr(config, "TELEGRAM_ADMIN_IDS", "")
        response, _ = handle_telegram_command("/on", user_id=42)
        assert "ON" in response or "already" in response.lower()


class TestPrivateCommandChat:
    def test_private_dm_allowed(self, monkeypatch):
        from utils.telegramUtils import is_private_command_chat
        monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", "-100999")
        assert is_private_command_chat({"id": 12345, "type": "private"}) is True

    def test_pro_channel_ignored(self, monkeypatch):
        from utils.telegramUtils import is_private_command_chat
        monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", "-100999")
        assert is_private_command_chat({"id": -100999, "type": "channel"}) is False
        assert is_private_command_chat({"id": "-100999", "type": "supergroup"}) is False

    def test_group_ignored(self, monkeypatch):
        from utils.telegramUtils import is_private_command_chat
        monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", "-100999")
        assert is_private_command_chat({"id": -50, "type": "group"}) is False


    def test_night_disabled_without_env(self, monkeypatch):
        monkeypatch.setattr(config, "NIGHT_QUIET_ENABLED", False)
        response, mode = handle_telegram_command("/night")
        assert "NIGHT_QUIET_ENABLED=False" in response
        assert mode == "HTML"

    def test_night_arm_toggle(self, monkeypatch, tmp_path):
        monkeypatch.setattr(config, "NIGHT_QUIET_ENABLED", True)
        monkeypatch.setattr(config, "_RUNTIME_CONFIG_FILE", str(tmp_path / "runtime_config.json"))
        config.NIGHT_QUIET_ARMED = True
        response, _ = handle_telegram_command("/night off")
        assert config.NIGHT_QUIET_ARMED is False
        assert "disarmed" in response.lower()
        response2, _ = handle_telegram_command("/night on")
        assert config.NIGHT_QUIET_ARMED is True
        assert "armed" in response2.lower()

    def test_unknown_command_returns_help(self):
        response, mode = handle_telegram_command("foobar")
        assert "/help" in response or "/pairs" in response

    def test_config_command(self):
        response, mode = handle_telegram_command("/config")
        assert "Configuration" in response
        assert "signals only" in response or "LIVE TRADING" in response
        assert mode == 'HTML'

    def test_case_insensitive(self):
        response, _ = handle_telegram_command("/ON")
        assert "Signal scanning ON" in response or "already ON" in response

    def test_whitespace_stripped(self):
        config.TRADING_ENABLED = True
        response, _ = handle_telegram_command("  /off  ")
        assert "OFF" in response

    def test_timeframe_shows_current_and_help(self):
        response, mode = handle_telegram_command("/timeframe")
        assert "Timeframe" in response
        assert "15m" in response
        assert mode == "HTML"

    def test_timeframe_set_valid(self, monkeypatch):
        def _fake_set(tf):
            config.TIMEFRAME = tf
            return tf

        monkeypatch.setattr(config, "set_timeframe", _fake_set)
        response, mode = handle_telegram_command("/timeframe 15m")
        assert "15m" in response
        assert config.TIMEFRAME == "15m"
        assert mode == "HTML"

    def test_timeframe_set_invalid(self):
        response, mode = handle_telegram_command("/timeframe 7m")
        assert "Invalid timeframe" in response
        assert mode == "HTML"


class TestPairsCommand:
    def test_no_backtest_file(self, tmp_path, monkeypatch):
        monkeypatch.setattr(
            'utils.telegramUtils.BACKTEST_STATE_FILE',
            str(tmp_path / 'nonexistent.json')
        )
        response, mode = handle_telegram_command("/pairs")
        assert "No backtest" in response

    def test_with_backtest_file(self, tmp_path, monkeypatch):
        state_file = tmp_path / 'last_backtest.json'
        row = {
            'win_rate': 65.0,
            'total_trades': 42,
            'profit_factor': 1.4,
            'rr_ratio': 1.8,
        }
        state_file.write_text(json.dumps({
            'pairs': ['BTC/USDT'],
            'selection_results': {'BTC/USDT': row},
            'holdout_results': {'BTC/USDT': row},
            'results': {'BTC/USDT': row},
        }))
        monkeypatch.setattr(
            'utils.telegramUtils.BACKTEST_STATE_FILE',
            str(state_file)
        )
        response, mode = handle_telegram_command("/pairs")
        assert "BTC/USDT" in response
        assert "65" in response


class TestBacktestCommand:
    def test_no_backtest_file(self, tmp_path, monkeypatch):
        monkeypatch.setattr(
            'utils.telegramUtils.BACKTEST_STATE_FILE',
            str(tmp_path / 'nonexistent.json')
        )
        response, mode = handle_telegram_command("/backtest")
        assert "No backtest" in response

    def test_with_backtest_data(self, tmp_path, monkeypatch):
        state_file = tmp_path / 'last_backtest.json'
        state_file.write_text(json.dumps({
            'pairs': ['ETH/USDT'],
            'run_at': '2025-01-01T12:30:00+00:00',
            'win_rate_threshold': 55,
            'results': {'ETH/USDT': {'win_rate': 60.0, 'total_trades': 30}},
            'portfolio_win_rate': 58.5,
        }))
        monkeypatch.setattr(
            'utils.telegramUtils.BACKTEST_STATE_FILE',
            str(state_file)
        )
        response, mode = handle_telegram_command("/backtest")
        assert "ETH/USDT" in response
        assert "58.5" in response
        assert "2025-01-01" in response
        assert "Portfolio win rate" in response

    def test_status_includes_backtest_confidence(self, tmp_path, monkeypatch):
        state_file = tmp_path / 'last_backtest.json'
        state_file.write_text(json.dumps({
            'pairs': ['BTC/USDT'],
            'run_at': '2026-04-11T20:42:56+00:00',
            'win_rate_threshold': 40,
            'results': {'BTC/USDT': {'win_rate': 55.0, 'total_trades': 10}},
            'portfolio_win_rate': 39.95,
        }))
        monkeypatch.setattr(
            'utils.telegramUtils.BACKTEST_STATE_FILE',
            str(state_file)
        )
        response, mode = handle_telegram_command("/status")
        assert "39.95" in response
        assert "2026-04-11" in response
        assert mode == "HTML"

class TestRateLimiting:
    def setup_method(self):
        _send_timestamps.clear()

    def test_not_limited_initially(self):
        assert _rate_limited() is False

    def test_limited_after_burst(self):
        import time
        now = time.time()
        _send_timestamps.clear()
        _send_timestamps.extend([now] * 20)
        assert _rate_limited() is True


class TestLiveTradingCommands:
    def setup_method(self):
        config.LIVE_TRADING_ENABLED = False
        config.PHEMEX_API_KEY = ""
        config.PHEMEX_API_SECRET = ""

    def test_live_shows_status(self):
        response, mode = handle_telegram_command("/live")
        assert "Live Trading" in response
        assert "OFF" in response
        assert mode == "HTML"

    def test_live_on_fails_without_keys(self):
        response, mode = handle_telegram_command("/live on")
        assert "PHEMEX_API_KEY" in response or "Cannot enable" in response

    def test_live_on_succeeds_with_keys(self):
        config.PHEMEX_API_KEY = "test-key"
        config.PHEMEX_API_SECRET = "test-secret"
        response, mode = handle_telegram_command("/live on")
        assert config.LIVE_TRADING_ENABLED is True
        assert "ENABLED" in response

    def test_live_off(self):
        config.LIVE_TRADING_ENABLED = True
        response, mode = handle_telegram_command("/live off")
        assert config.LIVE_TRADING_ENABLED is False
        assert "DISABLED" in response

    def test_positions_requires_live_trading(self):
        config.LIVE_TRADING_ENABLED = False
        response, mode = handle_telegram_command("/positions")
        assert "disabled" in response.lower()

    def test_close_requires_symbol(self):
        config.LIVE_TRADING_ENABLED = True
        response, mode = handle_telegram_command("/close")
        assert "Usage" in response

    def test_guards_shows_protection_status(self):
        config.PHEMEX_API_KEY = "test-key"
        response, mode = handle_telegram_command("/guards")
        assert "Capital Protection" in response
        assert mode == "HTML"
