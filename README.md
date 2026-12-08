# Trading-bot

A long-only paper-trading bot for ETFs and stocks, with [ruflo](https://github.com/ruvnet/ruflo) installed as the agent harness for developing it.

**Paper trading only.** The local broker is fully simulated. The optional Alpaca adapter is hard-wired to `paper-api.alpaca.markets`.

## Quick start

```bash
pip install pandas numpy requests pytest
python -m tradingbot backtest --strategy combo            # 10y backtest on SPY,QQQ,TLT,GLD
python -m tradingbot paper --strategy sma_cross           # one paper-trading cycle
python -m tradingbot paper --loop --interval 3600         # keep trading hourly
python -m tradingbot status                               # cash, positions, recent fills
python -m tradingbot reset                                # wipe the local paper account
python -m pytest -q
```

Options: `--symbols SPY,QQQ,...`, `--max-position 0.35`, `--vol-target 0.15`, `--max-drawdown 0.20`.

To use Alpaca's paper account instead of the local simulator, set `ALPACA_API_KEY` and `ALPACA_SECRET_KEY` and pass `--broker alpaca`.

## How it works

| Module | Role |
|---|---|
| `tradingbot/data.py` | Daily and 1-minute bars from Yahoo Finance, split/dividend-adjusted, cached in `data/cache/` |
| `tradingbot/strategies.py` | `sma_cross` (20/100 trend), `rsi_mr` (RSI(2) dip-buying inside a 200-day uptrend), `combo` (50/50) |
| `tradingbot/risk.py` | Volatility-targeted sizing, per-position cap, gross cap, drawdown circuit breaker |
| `tradingbot/broker.py` | `PaperBroker` (JSON state in `data/paper_account.json`, slippage, whole shares, long-only) and `AlpacaPaperBroker` |
| `tradingbot/backtest.py` | Signal on bar *t*'s close, fill at bar *t+1*'s open (no look-ahead) |
| `tradingbot/runner.py` | Live paper cycle; every cycle is logged to `data/paper_log.jsonl` |

## ruflo

`npx ruflo@3.85.0 init` added `.claude/` (agents, skills, hooks), `.mcp.json` (ruflo MCP server), `.claude-flow/` and `CLAUDE.md`. The `ruflo-neural-trader` and `ruflo-market-data` plugins are enabled in `.claude/settings.json`; Claude Code fetches them from the ruflo marketplace on its next trusted start.
