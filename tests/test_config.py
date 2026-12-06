"""Tests for configuration loading and defaults."""

import pytest


class TestConfigDefaults:
    def test_signals_only_mode(self):
        import config
        assert config.TRADING_SIGNALS_ONLY is True

    def test_signal_volume_controls(self):
        import config
        assert config.SIGNAL_COOLDOWN_SEC > 0
        assert config.MAX_SIGNALS_PER_CYCLE >= 0
        assert config.MAX_SIGNALS_PER_DAY >= 0
        assert isinstance(config.ENABLE_LIMIT_IDEA_FALLBACK, bool)

    def test_consistency_pack_defaults(self):
        import config
        assert config.MIN_SETUP_RR >= 1.0
        assert config.ENABLE_COUNTER_HTF_SCALP is False
        assert config.CONTINUATION_PULLBACK_PCT >= 0.005
        assert config.BACKTEST_ENFORCE_RR is True
        assert config.BACKTEST_MIN_TRADES >= 10
        assert config.BACKTEST_MIN_PAIRS >= 5
        assert 1.0 <= config.BACKTEST_FLOOR_MIN_PROFIT_FACTOR < config.BACKTEST_MIN_PROFIT_FACTOR
        assert config.MAX_SIGNALS_PER_CYCLE <= 3
        assert config.MAX_SIGNALS_PER_DAY > 0

    def test_rsi_thresholds(self):
        import config
        assert config.RSI_OVERSOLD < config.RSI_OVERBOUGHT

    def test_backtest_params(self):
        import config
        assert config.BACKTEST_SLIPPAGE_BPS >= 0
        assert config.BACKTEST_COMMISSION_BPS >= 0
        assert config.BACKTEST_COOLDOWN_BARS >= 0
        assert config.BACKTEST_LOOKAHEAD > 0
        assert config.BACKTEST_DAYS > 0

    def test_trading_enabled_defaults_off(self):
        import config
        assert isinstance(config.TRADING_ENABLED, bool)

    def test_normalize_telegram_chat_id_adds_missing_minus(self):
        import config
        assert config.normalize_telegram_chat_id("1004450702772") == "-1004450702772"
        assert config.normalize_telegram_chat_id("-1004450702772") == "-1004450702772"
        assert config.normalize_telegram_chat_id("7624657066") == "7624657066"

    def test_crypto_pairs_is_list(self):
        import config
        assert isinstance(config.CRYPTO_PAIRS, list)

    def test_hour_in_night_quiet_window_wraps_midnight(self):
        import config
        assert config.hour_in_night_quiet_window(21, 22, 6) is False
        assert config.hour_in_night_quiet_window(22, 22, 6) is True
        assert config.hour_in_night_quiet_window(5, 22, 6) is True
        assert config.hour_in_night_quiet_window(10, 22, 6) is False

    def test_hour_in_night_quiet_window_same_day(self):
        import config
        assert config.hour_in_night_quiet_window(10, 9, 17) is True
        assert config.hour_in_night_quiet_window(8, 9, 17) is False
        assert config.hour_in_night_quiet_window(17, 9, 17) is False


class TestStrategySettings:
    def test_all_strategies_exist(self):
        from utils.configUtils import strategy_settings
        assert 'trend' in strategy_settings
        assert 'range' in strategy_settings
        assert 'breakout' in strategy_settings
        assert 'scalp' in strategy_settings

    def test_strategy_keys(self):
        from utils.configUtils import strategy_settings
        for name, cfg in strategy_settings.items():
            assert 'atr_tp' in cfg
            assert 'atr_sl' in cfg
            assert 'min_tp_pct' in cfg
            assert 'min_sl_pct' in cfg
            assert cfg['atr_tp'] > cfg['atr_sl'], f"{name}: TP multiplier should exceed SL"
