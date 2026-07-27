"""folio — factor-ranked portfolio construction with an LLM risk gate.

Design is evidence-driven; see BACKTEST.md for the study that produced it:
  * factors RANK (momentum + value + quality, sector-neutral composite)
  * the LLM only VETOES — it is never asked for conviction
  * quarterly rebalance, ~6-month holds, ~20 names + a separate insider sleeve
  * a random control arm measures whether selection beats chance
"""
__all__ = ["db", "data", "factors", "portfolio", "gate", "evaluate", "web"]
