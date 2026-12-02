"""The six version-1 signals.

Each rule looks only at the symbol's in-memory state and the trade that just
arrived, so it costs a few microseconds. Thresholds come from [rules] in the
settings file and get tuned during the paper-mode soak.
"""
from __future__ import annotations

from .clock import NS, Session
from .config import RuleSettings
from .models import SymbolState

MIN = 60 * NS
BUCKET = 15 * MIN

# Trading-status codes (CTA uses digits, UTP uses letters).
HALT_CODES = {"2", "H", "P"}          # trading halt, volatility trading pause
RESUME_CODES = {"3", "T"}             # trading resumption ("Q" = quotes only, still halted)


class Rules:
    def __init__(self, cfg: RuleSettings):
        self.cfg = cfg
        self.hod_step = 1 + cfg.hod_min_step_pct / 100.0
        self.band_low = 1 - cfg.vwap_band_pct / 100.0
        self.warmup = int(cfg.hod_warmup_minutes * MIN)

    def on_trade(self, st: SymbolState, price: float, price_ok: bool,
                 sess: Session, phase: str, ts: int, out: list) -> None:
        """Append (kind, detail) for every rule this trade fires."""
        cfg = self.cfg
        if st.halted:
            return
        regular = phase == "regular"
        if cfg.regular_hours_only and not regular:
            return
        trusted = st.seeded or st.watched_before_open   # numbers cover the whole session

        # --- volume spike (uses every trade, price or not)
        if sess.trading:
            since_open = (ts - sess.open) / MIN
            expected = st.expected_60s((ts - sess.day_start) // BUCKET, since_open)
            if expected > 0:
                ratio = st.roll_sum / expected
                if st.spike_armed:
                    if ratio >= cfg.spike_multiple and st.roll_sum >= cfg.spike_min_volume:
                        st.spike_armed = False
                        out.append(("volume_spike",
                                    f"{st.roll_sum:,} shares in 60 s, {ratio:.1f}x usual"))
                elif ratio < cfg.spike_multiple / 2:
                    st.spike_armed = True

        if not price_ok or not regular:
            return

        # --- gap: judged on the first regular-session trade we see
        if not st.saw_regular:
            st.saw_regular = True
            if st.watched_before_open and st.prev_close and not st.gap_done:
                st.gap_done = True
                pct = (price / st.prev_close - 1) * 100
                if abs(pct) >= cfg.gap_pct:
                    out.append(("gap_up" if pct > 0 else "gap_down",
                                f"{pct:+.1f}% from prior close {st.prev_close:.2f}"))

        if not trusted:
            return

        # --- new high of day
        if st.high and price > st.high * self.hod_step and ts - sess.open >= self.warmup:
            out.append(("new_high", f"above {st.high:.2f}"))

        # --- change from open, once per step (5%, 10%, 15% ...)
        if st.open_price:
            pct = (price / st.open_price - 1) * 100
            step = int(abs(pct) // cfg.change_from_open_step_pct)
            if step:
                if pct > 0 and step > st.open_step_up:
                    st.open_step_up = step
                    out.append(("open_up", f"{pct:+.1f}% from open {st.open_price:.2f}"))
                elif pct < 0 and step > st.open_step_down:
                    st.open_step_down = step
                    out.append(("open_down", f"{pct:+.1f}% from open {st.open_price:.2f}"))

        # --- VWAP reclaim: was clearly below, now back above. Skipped in the
        # first minutes, when VWAP and price are nearly the same number.
        vw = st.vwap
        if vw and ts - sess.open >= self.warmup:
            if price < min(vw * self.band_low, vw - 0.02):
                st.vwap_armed = True
            elif st.vwap_armed and price > vw:
                st.vwap_armed = False
                out.append(("vwap_reclaim", f"back above VWAP {vw:.2f}"))

    @staticmethod
    def on_status(st: SymbolState, code: str, reason: str, out: list) -> None:
        st.status = code
        if code in HALT_CODES and not st.halted:
            st.halted = True
            out.append(("halt", reason or "trading halted"))
        elif code in RESUME_CODES and st.halted:
            st.halted = False
            out.append(("resume", reason or "trading resumed"))
