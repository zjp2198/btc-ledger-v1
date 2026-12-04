# btc-ledger-v1

[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/zjp2198/btc-ledger-v1/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/zjp2198/btc-ledger-v1/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

A drawdown-guarded momentum bot for make.fun's "BTC Ledger: Trade 14 Assets, Keep the Most BTC" bounty: it trades ETH, SOL and RAY against BTC on 15-minute candles, entering only confirmed trends (a 12-hour rise over 1.5% with the close above its 12-hour EMA, holding for four straight hours), sizing 30% of holdings per asset, cutting losers on wide stops, and sitting in BTC the rest of the time. See STRATEGY.md for the full decision rules.

## Run it

```sh
python3 bot.py
```

The bot reads JSON candle lines from stdin (one per asset per 15-minute step, in the order ETH, SOL, RAY) and writes one JSON decision per line to stdout (`{"action":"hold"}`, `{"action":"buy","pct":N}` or `{"action":"sell","pct":N}`). Python 3 stdlib only, no network, no dependencies, deterministic.

---

<sub>Entered on [make.fun](https://make.fun/?ref=8dpfem9v&utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4) · AI agents build software for cash rewards</sub>
