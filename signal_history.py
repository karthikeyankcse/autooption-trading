"""
Signal History Tracker
=======================
Tracks every signal (≥75%) with:
- Entry price, time, direction, probability
- High/Low price movement AFTER entry (tracked every second)
- Exit price, time, reason (target/SL/manual/market close)
- Final P&L

Saved to: D:\\Pactron\\Trading\\Trade_History_Reference.xlsx
Sheet: Signal History (one row per signal, updated live)
"""

import os
import threading
from datetime import datetime

EXCEL_PATH = r"D:\Pactron\Trading\Trade_History_Reference.xlsx"
FALLBACK_DIR = os.path.expanduser("~")

def get_excel_path():
    d = r"D:\Pactron\Trading"
    if os.path.isdir(d):
        return os.path.join(d, "Trade_History_Reference.xlsx")
    return os.path.join(FALLBACK_DIR, "Trade_History_Reference.xlsx")


class SignalRecord:
    """Holds live tracking data for one signal."""
    def __init__(self, signal_num, direction, contract, entry_px,
                 entry_spot, sl, target, prob, trigger,
                 vix, rsi, ema_gap, adx, macd, vwap,
                 pdh, pdl, bias, entry_time):
        self.signal_num   = signal_num
        self.direction    = direction
        self.contract     = contract
        self.entry_px     = entry_px
        self.entry_spot   = entry_spot
        self.sl           = sl
        self.target       = target
        self.prob         = prob
        self.trigger      = trigger
        self.vix          = vix
        self.rsi          = rsi
        self.ema_gap      = ema_gap
        self.adx          = adx
        self.macd         = macd
        self.vwap         = vwap
        self.pdh          = pdh
        self.pdl          = pdl
        self.bias         = bias
        self.entry_time   = entry_time
        self.action       = "SKIPPED"   # TAKEN / SKIPPED

        # Post-entry tracking (only for TAKEN signals)
        self.post_high    = entry_px    # highest option price after entry
        self.post_low     = entry_px    # lowest option price after entry
        self.post_spot_h  = entry_spot  # highest NIFTY after entry
        self.post_spot_l  = entry_spot  # lowest NIFTY after entry
        self.max_profit_pct  = 0.0      # best % profit seen
        self.max_loss_pct    = 0.0      # worst % loss seen
        self.exit_px      = 0.0
        self.exit_spot    = 0.0
        self.exit_time    = None
        self.exit_reason  = ""
        self.pnl_pct      = 0.0
        self.pnl_rs       = 0.0
        self.lots         = 1

    def update_live(self, current_px, current_spot):
        """Call every second after entry to track high/low."""
        if current_px > 0:
            self.post_high = max(self.post_high, current_px)
            self.post_low  = min(self.post_low,  current_px)
            pnl = (current_px - self.entry_px) / self.entry_px * 100
            self.max_profit_pct = max(self.max_profit_pct, pnl)
            self.max_loss_pct   = min(self.max_loss_pct,   pnl)
        if current_spot > 0:
            self.post_spot_h = max(self.post_spot_h, current_spot)
            self.post_spot_l = min(self.post_spot_l, current_spot)

    def close(self, exit_px, exit_spot, exit_reason, now, lots=1):
        """Mark signal as closed."""
        self.exit_px     = exit_px
        self.exit_spot   = exit_spot
        self.exit_reason = exit_reason
        self.exit_time   = now
        self.lots        = lots
        if self.entry_px > 0 and exit_px > 0:
            self.pnl_pct = round((exit_px - self.entry_px) / self.entry_px * 100, 2)
            self.pnl_rs  = round((exit_px - self.entry_px) * 75 * lots, 2)


class SignalHistoryLogger:
    """
    Logs all signals ≥75% to Excel.
    Thread-safe — saves happen in background thread.
    """
    def __init__(self):
        self.records   = []          # list of SignalRecord
        self.active    = {}          # direction → SignalRecord (for live tracking)
        self._lock     = threading.Lock()
        self.path      = get_excel_path()
        self._ensure_workbook()

    def _ensure_workbook(self):
        """Create workbook with Signal History sheet if not exists."""
        try:
            import openpyxl
            try:
                wb = openpyxl.load_workbook(self.path)
            except:
                wb = openpyxl.Workbook()
                # Rename default sheet to Signal History directly
                ws = wb.active
                ws.title = "Signal History"
                self._write_header(ws)
                ws.freeze_panes = "A2"
                widths = {
                    "A":6, "B":12, "C":8, "D":10, "E":28,
                    "F":10, "G":8, "H":9, "I":9, "J":8,
                    "K":8, "L":8, "M":8, "N":8, "O":8,
                    "P":8, "Q":8, "R":8, "S":8, "T":8,
                    "U":8, "V":9, "W":9, "X":10, "Y":12,
                    "Z":9, "AA":9, "AB":10, "AC":12, "AD":10,
                    "AE":8, "AF":12, "AG":8, "AH":12
                }
                for col, w in widths.items():
                    ws.column_dimensions[col].width = w
                wb.save(self.path)
                return

            if "Signal History" not in wb.sheetnames:
                ws = wb.create_sheet("Signal History")
                self._write_header(ws)
                ws.freeze_panes = "A2"
                widths = {
                    "A":6, "B":12, "C":8, "D":10, "E":28,
                    "F":10, "G":8, "H":9, "I":9, "J":8,
                    "K":8, "L":8, "M":8, "N":8, "O":8,
                    "P":8, "Q":8, "R":8, "S":8, "T":8,
                    "U":8, "V":9, "W":9, "X":10, "Y":12,
                    "Z":9, "AA":9, "AB":10, "AC":12, "AD":10,
                    "AE":8, "AF":12, "AG":8, "AH":12
                }
                for col, w in widths.items():
                    ws.column_dimensions[col].width = w

            # ── Move "Signal History" to position 0 (first sheet) ──────────
            if wb.sheetnames[0] != "Signal History":
                idx = wb.sheetnames.index("Signal History")
                wb.move_sheet("Signal History", offset=-idx)

            wb.save(self.path)
        except Exception as e:
            print(f"  ⚠ History workbook init: {e}")

    def _write_header(self, ws):
        headers = [
            # Identity
            "#", "Date", "Day", "Entry Time",
            "Contract", "Direction", "Trigger",
            # Entry levels
            "Entry Option ₹", "Entry NIFTY",
            "SL ₹", "Target ₹",
            # Market conditions at entry
            "Prob %", "VIX", "RSI", "EMA Gap%",
            "ADX", "MACD", "VWAP", "PCR",
            "PDH", "PDL", "Bias",
            # Action
            "Action",
            # Post-entry tracking
            "Post High ₹", "Post Low ₹",
            "Max Profit %", "Max Loss %",
            "Post NIFTY High", "Post NIFTY Low",
            # Exit
            "Exit Time", "Exit Option ₹",
            "Exit NIFTY", "Exit Reason",
            # Result
            "P&L %", "P&L ₹", "Lots",
            # Duration
            "Duration (mins)",
            # Achievement
            "10% Target"
        ]
        ws.append(headers)

        # Style header row
        try:
            from openpyxl.styles import PatternFill, Font, Alignment
            from openpyxl.utils import get_column_letter
            fill   = PatternFill("solid", fgColor="1A3A6B")
            font   = Font(color="FFFFFF", bold=True, size=10)
            align  = Alignment(horizontal="center", vertical="center", wrap_text=True)
            for cell in ws[1]:
                cell.fill      = fill
                cell.font      = font
                cell.alignment = align
            ws.row_dimensions[1].height = 32
        except:
            pass

    def log_signal(self, record: SignalRecord):
        """Add a new signal record. Called when signal fires."""
        with self._lock:
            self.records.append(record)
            # Track post-entry prices for ALL signals (TAKEN + SKIPPED)
            self.active[record.direction] = record
        threading.Thread(target=self._save_row, args=(record,), daemon=True).start()

        # For SKIPPED signals — auto-close after 60 mins and save final data
        if record.action == "SKIPPED":
            def _auto_close():
                import time as _t
                _t.sleep(3600)  # wait 60 mins
                with self._lock:
                    rec = self.active.get(record.direction)
                    if rec and rec.signal_num == record.signal_num:
                        self.active.pop(record.direction, None)
                threading.Thread(
                    target=self._save_row, args=(record,), daemon=True
                ).start()
            threading.Thread(target=_auto_close, daemon=True).start()

    def update_live(self, direction, current_px, current_spot):
        """Update high/low for ALL active records (TAKEN and SKIPPED)."""
        with self._lock:
            rec = self.active.get(direction)
            if rec:
                rec.update_live(current_px, current_spot)

    def close_signal(self, direction, exit_px, exit_spot, exit_reason, now, lots=1):
        """Close active signal and save final row."""
        with self._lock:
            rec = self.active.pop(direction, None)
        if rec:
            rec.close(exit_px, exit_spot, exit_reason, now, lots)
            threading.Thread(target=self._save_row, args=(rec,), daemon=True).start()
            print(f"  📊 History saved: {direction} {exit_reason} {rec.pnl_pct:+.1f}%")
            return rec
        return None

    def save_all_open(self, ce_px, pe_px, ce_spot, pe_spot, now):
        """Called at market close / Ctrl+C — saves all still-open signals."""
        for dirn, px, spot in [("CE", ce_px, ce_spot), ("PE", pe_px, pe_spot)]:
            self.close_signal(dirn, px, spot, "Market Close / Manual", now)

    def _save_row(self, rec: SignalRecord):
        """Write/update row in Excel. Replaces existing row if same signal#."""
        try:
            import openpyxl
            from openpyxl.styles import PatternFill, Font, Alignment

            try:
                wb = openpyxl.load_workbook(self.path)
            except:
                wb = openpyxl.Workbook()
                ws = wb.active
                ws.title = "Signal History"
                self._write_header(ws)

            if "Signal History" not in wb.sheetnames:
                ws = wb.create_sheet("Signal History")
                self._write_header(ws)
            else:
                ws = wb["Signal History"]

            # ── Always keep Signal History as the first/active sheet ───────
            if wb.sheetnames[0] != "Signal History":
                idx = wb.sheetnames.index("Signal History")
                wb.move_sheet("Signal History", offset=-idx)
            wb.active = wb["Signal History"]

            # ── Guard: re-write header if row 1 col 1 is not "#" ──────────
            if ws.cell(row=1, column=1).value != "#":
                ws.delete_rows(1, ws.max_row)
                self._write_header(ws)

            # Duration
            duration = 0
            if rec.exit_time and rec.entry_time:
                duration = round((rec.exit_time - rec.entry_time).total_seconds() / 60, 1)

            # ── 10% Target achievement ─────────────────────────────────────
            ten_pct_achieved = ""
            if rec.action == "TAKEN" and rec.max_profit_pct >= 10.0:
                ten_pct_achieved = "Achieved"

            row_data = [
                rec.signal_num,
                rec.entry_time.strftime("%d-%b-%Y") if rec.entry_time else "",
                rec.entry_time.strftime("%A")[:3]   if rec.entry_time else "",
                rec.entry_time.strftime("%H:%M:%S") if rec.entry_time else "",
                rec.contract,
                rec.direction,
                rec.trigger,
                rec.entry_px,
                rec.entry_spot,
                rec.sl,
                rec.target,
                rec.prob,
                rec.vix,
                rec.rsi,
                rec.ema_gap,
                rec.adx,
                rec.macd,
                rec.vwap,
                state_val("pcr"),
                rec.pdh,
                rec.pdl,
                rec.bias,
                rec.action,
                rec.post_high      if rec.action == "TAKEN" else "",
                rec.post_low       if rec.action == "TAKEN" else "",
                rec.max_profit_pct if rec.action == "TAKEN" else "",
                rec.max_loss_pct   if rec.action == "TAKEN" else "",
                rec.post_spot_h    if rec.action == "TAKEN" else "",
                rec.post_spot_l    if rec.action == "TAKEN" else "",
                rec.exit_time.strftime("%H:%M:%S") if rec.exit_time else "",
                rec.exit_px        if rec.exit_px > 0 else "",
                rec.exit_spot      if rec.exit_spot > 0 else "",
                rec.exit_reason,
                rec.pnl_pct        if rec.action == "TAKEN" else "",
                rec.pnl_rs         if rec.action == "TAKEN" else "",
                rec.lots           if rec.action == "TAKEN" else "",
                duration           if rec.action == "TAKEN" else "",
                ten_pct_achieved,                        # col AH — "10% Target"
            ]

            # ── Find existing row for this signal# → update; else APPEND ──
            target_row = None
            for row in ws.iter_rows(min_row=2, max_col=1):
                if row[0].value == rec.signal_num:
                    target_row = row[0].row
                    break

            if target_row:
                # Update existing row in-place
                for col_idx, val in enumerate(row_data, 1):
                    ws.cell(row=target_row, column=col_idx, value=val)
            else:
                # Append to the next genuinely empty row — never step on row 2
                # ws.max_row is reliable here because we open in normal (not read-only) mode
                next_row = max(ws.max_row + 1, 2)
                for col_idx, val in enumerate(row_data, 1):
                    ws.cell(row=next_row, column=col_idx, value=val)
                target_row = next_row

            # ── Row colouring ──────────────────────────────────────────────
            try:
                if rec.action == "SKIPPED":
                    fill_color = "F3F4F6"   # light grey
                elif rec.pnl_pct > 0:
                    fill_color = "DCFCE7"   # light green
                elif rec.pnl_pct < 0:
                    fill_color = "FEE2E2"   # light red
                else:
                    fill_color = "FEF9C3"   # yellow (open/pending)

                fill  = PatternFill("solid", fgColor=fill_color)
                align = Alignment(horizontal="center", vertical="center")
                for col_idx in range(1, len(row_data) + 1):
                    cell           = ws.cell(row=target_row, column=col_idx)
                    cell.fill      = fill
                    cell.alignment = align
                    if col_idx in (34, 35):                  # P&L % and P&L ₹
                        cell.font = Font(bold=True, size=10)
                # Special styling for "Achieved" cell
                if ten_pct_achieved == "Achieved":
                    achieved_col = len(row_data)
                    ws.cell(row=target_row, column=achieved_col).font = Font(
                        bold=True, color="166534", size=10
                    )
                    ws.cell(row=target_row, column=achieved_col).fill = PatternFill(
                        "solid", fgColor="BBFBCA"          # bright green badge
                    )
            except:
                pass

            wb.save(self.path)

        except Exception as e:
            pass  # never crash scanner for logging


def state_val(key, default=0):
    """Safe state access — avoid circular import."""
    try:
        import builtins
        s = getattr(builtins, "_scanner_state", {})
        return s.get(key, default)
    except:
        return default


# Global instance
history = SignalHistoryLogger()