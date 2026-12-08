# Trading-bot

A long-only paper-trading bot for ETFs and stocks, with [ruflo](https://github.com/ruvnet/ruflo) installed as the agent harness for developing it.

**Paper trading only.** The local broker is fully simulated. The optional Alpaca adapter is hard-wired to `paper-api.alpaca.markets`.

## Live setup

- **Alpaca paper account** traded by an hourly scheduled task (weekdays 9:35–15:35 New York time). Each run starts a fresh cloud session on the `Trading-bot` environment, which holds `ALPACA_API_KEY` / `ALPACA_SECRET_KEY`, and runs `python -m tradingbot paper --broker alpaca`.
- **`tradingbot.json`** holds the strategy, symbols and risk settings. The scheduled task reads it, so committing a change here changes what trades next hour.
- `python -m tradingbot report` shows Alpaca equity, drawdown from peak, positions and recent orders.

## Quick start

```bash
pip install pandas numpy requests pytest
python -m tradingbot backtest                             # 20y backtest with tradingbot.json settings
python -m tradingbot compare                              # all strategies, incl. out-of-sample stats
python -m tradingbot paper --strategy sma_cross           # one paper-trading cycle
python -m tradingbot paper --loop --interval 3600         # keep trading hourly
python -m tradingbot status                               # cash, positions, recent fills
python -m tradingbot reset                                # wipe the local paper account
python -m pytest -q
```

Flags override `tradingbot.json` for one run: `--strategy`, `--symbols SPY,QQQ,...`, `--max-position`, `--vol-target`, `--max-drawdown`, `--band`.

To use Alpaca's paper account instead of the local simulator, set `ALPACA_API_KEY` and `ALPACA_SECRET_KEY` and pass `--broker alpaca`.

## How it works

| Module | Role |
|---|---|
| `tradingbot/data.py` | Daily and 1-minute bars from Yahoo Finance, split/dividend-adjusted, cached in `data/cache/` |
| `tradingbot/strategies.py` | `sma_cross` (20/100 trend), `rsi_mr` (RSI(2) dip-buying inside a 200-day uptrend), `combo` (50/50), `trend_ensemble` (8 trend/momentum votes) |
| `tradingbot/risk.py` | Inverse-vol weights scaled to a portfolio-volatility target using the 60-day covariance, per-position and gross caps, rebalance band, drawdown circuit breaker |
| `tradingbot/broker.py` | `PaperBroker` (JSON state in `data/paper_account.json`, slippage, whole shares, long-only) and `AlpacaPaperBroker` |
| `tradingbot/backtest.py` | Signal on bar *t*'s close, fill at bar *t+1*'s open (no look-ahead) |
| `tradingbot/runner.py` | Live paper cycle; every cycle is logged to `data/paper_log.jsonl` |

## ruflo

`npx ruflo@3.85.0 init` added `.claude/` (agents, skills, hooks), `.mcp.json` (ruflo MCP server), `.claude-flow/` and `CLAUDE.md`. The `ruflo-neural-trader` and `ruflo-market-data` plugins are enabled in `.claude/settings.json`; Claude Code fetches them from the ruflo marketplace on its next trusted start.

## Changelog

- **2026-12-08 · v0.4.** Added SMH (semiconductors) to the universe for a riskier style. 20y sma_cross: CAGR 10.1% → 11.9%, Sharpe 0.90 → 0.97, max drawdown −25% → −27%, trades/yr 67 → 92; last 30% out of sample: CAGR 11.3% → 15.0%, Sharpe 0.96 → 1.11. Caveat: semiconductors had an exceptional last decade, so part of this is hindsight. Tested and not adopted: IWM (small caps), EEM (emerging markets), XLK, a QQQ/SMH/IWM-only set — all weaker. Single stocks deliberately not tested (picking today's winners biases a 20y backtest).
- **2026-12-08 · v0.3.** Owner asked for a slightly riskier paper style. Raised the volatility target 10% → 20%, max per position 40% → 70%, drawdown breaker 20% → 30%; still no leverage. 20y sma_cross on SPY/QQQ/TLT/GLD: CAGR 8.3% → 10.1%, max drawdown −16% → −25%, Sharpe 0.97 → 0.90; last 30% out of sample: CAGR 9.3% → 11.3%, Sharpe 1.05 → 0.96. Tested higher (vol 25%, 100% per position): +0.5% CAGR for −28% drawdown, not adopted.
- **2026-12-08 · v0.2.** Portfolio-level vol targeting (covariance-based, 10%); 3% rebalance band (sma_cross: ~435 → ~64 trades/yr); 20-year backtests that include 2008; `compare` with out-of-sample stats; `trend_ensemble` strategy (tested, not adopted: weaker out of sample); Alpaca drawdown now measured from the 1-year equity peak; `report` command; settings moved to `tradingbot.json`; CI runs the tests.

  20y, SPY/QQQ/TLT/GLD, sma_cross: CAGR 8.3%, Sharpe 0.97, max drawdown −16%; last 30% out of sample: CAGR 9.3%, Sharpe 1.05.
