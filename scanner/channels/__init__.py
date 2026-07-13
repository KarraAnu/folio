"""Discovery channels (v6): each channel sweeps the market deterministically
and emits pending-candidate rows {ticker, channel, det_score, why, payload}.

det_score is comparable WITHIN a channel only — cross-channel selection at
judgment time is rank-normalized, and channel floor slots keep any one channel
from starving before the backtest has cohort data to reweight with.
"""
