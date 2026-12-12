# How a pair gets onto the live watchlist

The weekly screen fetches two back-to-back windows of `BACKTEST_DAYS` and `BACKTEST_HOLDOUT_DAYS`.

1. The earlier window is the only sample used to rank and to apply the strict gate (win rate, trade count, profit factor, reward-to-risk).
2. The later window is not used for ranking. A pair is published only when that window still has a profit factor at or above `BACKTEST_MIN_PROFIT_FACTOR`, enough trades, and the reward-to-risk floor.
3. If one pair passes, publish one. If none pass, publish none. There is no fill-up to a fixed list and no carry of last week's names.

`forward_screen.jsonl` gets one new line per screen. It is not rewritten.

`alert_ledger.jsonl` gets one line when an alert is sent and a later line when that alert resolves. The alert line stays as it was written.

## When the list is short

Record the screen and leave the feed quiet. Do not change ATR multiples, stops, or the pair universe to manufacture five names. A knob change belongs in a new frozen config, followed by a new selection window and a new unseen window. The window you just looked at cannot be the one that decides the change was good.
