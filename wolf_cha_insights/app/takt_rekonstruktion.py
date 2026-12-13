"""Takt-Rekonstruktion der Wolf CHA-07 aus der Verdichterfrequenz (270048).

Die nativen Verdichter-Zaehler 270025 (Starts) und 270027 (Betriebsstunden)
existieren in VictoriaMetrics erst ab ~20.05.2026 -- fuer die Heizsaison
Jan-April fehlen sie (kein state_class in HA -> nicht in der Langzeitstatistik
/ Backfill). Die Verdichterfrequenz 270048 ist dagegen lueckenlos ab 12.01.
vorhanden und traegt die Taktinformation.

Ansatz: freq > C.MIN_FREQ_HZ = Verdichter laeuft. Off->On-Flanke = ein Takt
(Start); Summe der Laufslots x Step = Laufzeit. Tagesaggregiert liefert das
dieselben Groessen wie taktung.taktung_daily (starts_tag, laufzeit_h_tag,
mean_takt_min).

AUFLOESUNG / GENAUIGKEIT: In VM liegt Jan-April im Stundenraster (HA-
Langzeitstatistik). Auf Stundenbasis sind Sub-Stunden-Zyklen unsichtbar, daher
sind die rekonstruierten STARTS eine Untergrenze und die LAUFZEIT (ganze
"laufende" Stunden) eine leichte Ueberschaetzung. In der Dauerlauf-Phase des
tiefen Winters (durchgehend hohe Frequenz) ist beides exakt. Validiert gegen die
nativen Zaehler 21.-31.05.2026: 7 vs 8 Starts, 6.6 vs 8.0 h ueber 7 Tage.
"""
from __future__ import annotations

import pandas as pd

import config as C
from vm_client import VMClient

_COLS = ["starts_tag", "laufzeit_h_tag", "mean_takt_min"]


def running_series(vm: VMClient, start: str, end: str,
                   step_s: int | None = None, thr: float | None = None) -> pd.Series:
    """0/1-Serie (Verdichter laeuft) auf gleichmaessigem Step-Raster.

    Nutzt last_over_time mit >1 h Lookback, damit das Stunden-Raster der
    Backfill-Saison das feinere Grid lueckenlos fuellt.
    """
    step = C.TAKT_REK_STEP_S if step_s is None else step_s
    thr = C.MIN_FREQ_HZ if thr is None else thr
    d = vm.series(C.M["freq"], start, end, step, C.TAKT_REK_LOOKBACK)
    s = pd.Series(d, dtype=float)
    if s.empty:
        return s
    s.index = pd.to_datetime(s.index.astype(float), unit="s", utc=True)
    return (s.sort_index() > thr).astype(int)


def taktung_rekonstruiert_daily(vm: VMClient, start: str, end: str,
                                step_s: int | None = None, tz=None) -> pd.DataFrame:
    """Tageswerte aus der Frequenz: starts_tag, laufzeit_h_tag, mean_takt_min.

    Leerer DataFrame, wenn im Fenster keine Frequenzdaten vorliegen. ``tz`` (z. B.
    ZoneInfo("Europe/Berlin")) legt die Tagesgrenzen fest -- ohne Angabe UTC-Tage
    (Default, damit bestehende Aufrufer unveraendert bleiben), mit Angabe lokale
    Kalendertage.
    """
    step = C.TAKT_REK_STEP_S if step_s is None else step_s
    run = running_series(vm, start, end, step)
    if run.empty:
        return pd.DataFrame(columns=_COLS)
    if tz is not None:                              # Tagesgrenzen lokal statt UTC
        run.index = run.index.tz_convert(tz).tz_localize(None)
    starts = (run.diff() == 1).astype(int)          # Off->On-Flanke
    out = pd.DataFrame({
        "starts_tag": starts.resample("D").sum().astype(float),
        "laufzeit_h_tag": run.resample("D").sum() * step / 3600.0,
    })
    out["mean_takt_min"] = (out["laufzeit_h_tag"] * 60.0 / out["starts_tag"]).where(
        out["starts_tag"] > 0)
    return out


def starts_per_day_freq(vm: VMClient, start: str, end: str, tz=None) -> pd.Series:
    """Nur die rekonstruierten Starts/Tag (Balken-Serie), Index = Tagesanfang.

    ``tz`` steuert die Tagesgrenzen (siehe taktung_rekonstruiert_daily): ohne
    Angabe UTC-Tage, mit ZoneInfo lokale Kalendertage (Index dann naiv-lokal).
    """
    daily = taktung_rekonstruiert_daily(vm, start, end, tz=tz)
    if daily.empty:
        return pd.Series(dtype=float)
    return daily["starts_tag"]


if __name__ == "__main__":
    import sys
    vm = VMClient(C.VM_URL)
    s = sys.argv[1] if len(sys.argv) > 1 else C.SEASON_START
    e = sys.argv[2] if len(sys.argv) > 2 else C.SEASON_END
    d = taktung_rekonstruiert_daily(vm, s, e)
    print(d.round(1).tail(15))
    print("Ø Starts/Tag:", round(float(d["starts_tag"].mean()), 1),
          "| Ø Laufzeit/Takt min:",
          round(float(d["laufzeit_h_tag"].sum() * 60 / d["starts_tag"].sum()), 0)
          if d["starts_tag"].sum() else float("nan"))
