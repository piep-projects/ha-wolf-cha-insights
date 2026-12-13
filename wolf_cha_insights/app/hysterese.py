"""Taktung / Schalthysterese der Wolf CHA-07 (Warmwasser + Heizbetrieb).

Zeigt je Kalenderfenster (Tag/Woche/Monat, blaetterbar) zwei Panels — oben
**Warmwasser** (Speichertemperatur 270007), unten **Heizbetrieb** (Sammler T_SAF 270029).
Jedes Panel: Ist-Temperatur als Saegezahn zwischen zwei empirisch ermittelten Schwellen:

  * **Ausschaltpunkt** = Median der WW-Temperatur im Moment jedes Verdichter-Stopps,
  * **Einschaltpunkt** = Median der WW-Temperatur im Moment jedes Verdichter-Starts,

dazwischen die **tatsaechliche Verdichteraktivitaet** (aus der Frequenz 270048)
als schattierte Laufintervalle + Start-/Stopp-Marker.

Regelgroessen:
  * **WW** (Sommer, ~95 % der Takte): Speichertemperatur 270007; Ausschaltpunkt ~65 °C
    messerscharf, Einschaltpunkt streut um ~48 °C (empirische Median-Linien).
  * **Heizen**: Regelgroesse ist der **Sammlerfuehler T_SAF (270029)** am Trennspeicher.
    Verdichter **Ein** bei T_SAF < Kessel-Soll, **Aus** bei
    T_SAF > Kessel-Soll + Hysterese Heizbetrieb (270076). Beide Linien werden aus den
    **Regler-Einstellungen** gerechnet (nicht empirisch). Fuehrende Heizkurve:
      - **ab Konfig 12 (C.KONFIG12_AB): Mischerkurve MK_BM-2 3600xx**
        (Kessel-Soll 270004 = Mischer-Soll 40004, gemessen ±0,1 K),
      - bis Konfig 11: Heizkurve des direkten Heizkreises DHK_BM-2 3400xx.
    Beide = Gerade durch (Startpunkt | Sockeltemp) und (Normaussentemp | Vorlauftemp)
    ueber der gemittelten Aussentemp 360001, nach unten auf die Sockeltemp begrenzt
    (Mischerkurve zusaetzlich TV-min/TV-max 40005/40006);
    Einschaltlinie = max(TKmin 270083, Heizkurve + Ueberhoehung Sammler 270074).
    Zum Abgleich laufen der vom Regler gemeldete Kessel-Soll 270004 und die Schaltpunkte
    mit. Fehlen DHK-Einstellungen in VM, gelten (falls gesetzt) C.DHK_FALLBACK mit Vermerk
    im Kasten. Ohne Einstellungen in VM keine Schaltlinien.

Start/Stopp-Zeitpunkte und -Temperaturen kommen aus einem 60-s-Raster (EVENT_STEP),
damit die Marker bei kurzen Heiztakten (~10 min) nicht verschmieren.

Lauf:  python hysterese.py --period woche
       -> output/hyst_<period>_<key>.html
"""
from __future__ import annotations

import argparse
import os
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

import config as C
from neue_auswertung import TZ, _cal_window, _has_data, _line, _to_local
from vm_client import VMClient

# Kein Monat: Takte sind im Monatsfenster nicht mehr lesbar
PERIODS = ["tag", "woche"]                    # feine Skalen: Takte bleiben lesbar
DEPTH_H = {"tag": 14, "woche": 8}
STEP_H = {"tag": 300, "woche": 300}
WOTAG = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
EVENT_STEP = 60                                # s: Raster fuer Takte + Sammler-Saegezahn

COL_WW = "#2b6cb0"      # Warmwasser-Ist
COL_SAM = "#0d9488"     # Sammlertemperatur (Heiz-Regelgroesse T_SAF)
COL_EIN = "#38a169"     # Einschaltpunkt (gruen)
COL_AUS = "#e53e3e"     # Ausschaltpunkt (rot)
COL_HK = "#805ad5"      # Heizkurve gerechnet (Konfig 12: Mischerkurve, Konfig 11: DHK)
COL_REG = "#718096"     # Kessel-Soll laut Regler 270004
COL_KESSEL = "#dd6b20"  # Kessel 270006 (Regelgroesse der Leistungsmodulation)
COL_MSOLL = "#1a202c"   # Mischer-Soll 40004 (Regler)
COL_MVF = "#d53f8c"     # Mischer Vorlauf Ist 40027 (VF am MM)
COL_MVL = "#3182ce"     # Mischerkreis Vorlauf Ist 360011 (BM-2)
COL_AT = "#a0aec0"      # gemittelte Aussentemp 360001
COL_PUMPE = "rgba(56,161,105,0.25)"  # Mischerkreispumpe 40070 an
COL_ABTAU = "rgba(128,90,213,0.30)"  # Abtauung (Betriebsart 270050 = 6 bzw. Heizleistung < 0)

def _run_intervals(run):
    """Zusammenhaengende Laufintervalle (t0, t1) aus einer 0/1-Serie."""
    segs = []
    t0 = None
    for t, v in run.items():
        if v == 1 and t0 is None:
            t0 = t
        elif v == 0 and t0 is not None:
            segs.append((t0, t))
            t0 = None
    if t0 is not None:
        segs.append((t0, run.index[-1]))
    return segs


def _run_intervals_mode(run, kessel):
    """Laufintervalle (t0, t1, mode) — mode 'WW' (Kessel>Schwelle) oder 'HZ'."""
    out = []
    for t0, t1 in _run_intervals(run):
        kseg = kessel.loc[t0:t1].dropna()
        if len(kseg) and (kseg > C.WW_KESSEL_THR).mean() > 0.5:
            out.append((t0, t1, "WW"))
        else:
            out.append((t0, t1, "HZ"))
    return out


def abtau_intervals(fine) -> list[tuple]:
    """Abtauungen (t0, t1, quelle) aus dem Feinraster (Spalten freq, heiz, ba).

    Fuehrend ist die Betriebsart 270050 (Spalte ba, Template-Sensor): ba == 6. Wo ba fehlt
    (vor Einfuehrung des Template-Sensors), gilt die Heuristik Heizleistung 270046 < 0 bei
    laufendem Verdichter; Bloecke kuerzer als ABTAU_MIN_MIN Minuten verwirft sie (1-min-
    Ausreisser beim Umschalten auf WW). quelle = "270050" oder "Heizleistung".
    """
    if fine.empty:
        return []
    ba = fine["ba"] if "ba" in fine else pd.Series(np.nan, index=fine.index)
    heiz = fine["heiz"] if "heiz" in fine else pd.Series(np.nan, index=fine.index)
    heur = (heiz < 0) & (fine["freq"] > C.MIN_FREQ_HZ)
    mask = (ba == C.BETRIEBSART_ABTAU).where(ba.notna(), heur).astype(int)
    out = []
    for t0, t1 in _run_intervals(mask):
        quelle = "270050" if ba.loc[t0:t1].notna().any() else "Heizleistung"
        if quelle == "Heizleistung" and (t1 - t0).total_seconds() / 60 < C.ABTAU_MIN_MIN:
            continue
        out.append((t0, t1, quelle))
    return out


def heiztakt_tabellen(intervals, fine) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Heiztakte eines Fensters als zwei Tabellen (nach AT-Band 1 K und nach Tag).

    intervals = _run_intervals_mode(...); fine = Feinraster mit Spalten freq, at, mod.
    Ein Lauf, der am Fensterende noch laeuft, zaehlt nicht (Dauer unbekannt). Pause =
    Abstand Stopp -> naechster Start nur, wenn danach wieder ein Heizlauf folgt
    (sonst unterbricht WW die Heizpause). Ein-Anteil = Lauf / (Lauf + Pause).
    """
    end = fine.index[-1] if len(fine) else None
    rows = []
    for i, (t0, t1, m) in enumerate(intervals):
        if m != "HZ" or t1 == end:
            continue
        nxt = intervals[i + 1] if i + 1 < len(intervals) else None
        pause = ((nxt[0] - t1).total_seconds() / 60
                 if nxt is not None and nxt[2] == "HZ" else float("nan"))
        seg = fine.loc[t0:t1]
        rows.append({"start": t0, "lauf": (t1 - t0).total_seconds() / 60, "pause": pause,
                     "at": seg["at"].mean(),
                     "mod": seg["mod"].mean() if "mod" in seg else float("nan")})
    d = pd.DataFrame(rows, columns=["start", "lauf", "pause", "at", "mod"])
    if d.empty:
        return d, d
    d["anteil"] = d["lauf"] / (d["lauf"] + d["pause"])
    band = np.floor(d["at"])
    by_at = (d.assign(band=band).dropna(subset=["band"]).groupby("band")
             .agg(n=("lauf", "size"), lauf=("lauf", "median"), pause=("pause", "median"),
                  anteil=("anteil", "median"), mod=("mod", "median")))
    by_day = (d.assign(tag=d["start"].dt.date).groupby("tag")
              .agg(n=("lauf", "size"), lauf_h=("lauf", lambda s: s.sum() / 60),
                   lauf=("lauf", "median"), at=("at", "mean")))
    return by_at, by_day


def _param(vm: VMClient, key: str, start: str, end: str, step: int) -> pd.Series:
    """Regler-Einstellung als Zeitreihe (seltene Meldung -> langer Lookback)."""
    name = C.P_HZ.get(key) or C.P_MK[key]
    s = pd.Series(vm.series(name, start, end, step, C.P_LOOKBACK), dtype=float)
    if not s.empty:
        s.index = pd.to_datetime(s.index.astype(float), unit="s", utc=True)
    return _to_local(s.sort_index())


def _phase(start: str, end: str) -> str:
    """Anlagenkonfig im Fenster [start, end): '11', '12' oder '11→12' (Wechsel im Fenster)."""
    ab = pd.Timestamp(C.KONFIG12_AB)
    s, e = pd.Timestamp(start), pd.Timestamp(end)
    s = s.tz_localize("UTC") if s.tzinfo is None else s
    e = e.tz_localize("UTC") if e.tzinfo is None else e
    if s >= ab:
        return "12"
    if e <= ab:
        return "11"
    return "11→12"


def _p_keys(phase: str) -> list[str]:
    """Noetige Einstellungen fuer die Schaltlinien: bei reiner Konfig 12 ohne die
    DHK-Heizkurve hk_* (dort fuehrt die Mischerkurve)."""
    return [k for k in C.P_HZ if not (phase == "12" and k.startswith("hk_"))]


def _k12_zeit() -> str:
    """Umstellzeitpunkt auf Konfig 12 lokal, z. B. '07.11.2026 11:48'."""
    return pd.Timestamp(C.KONFIG12_AB).tz_convert(TZ).strftime("%d.%m.%Y %H:%M")


HK_NAME = {"12": "Heizkurve Mischerkreis MK_BM-2 3600xx (Konfig 12)",
           "11": "Heizkurve direkter Heizkreis DHK_BM-2 3400xx (Konfig 11)",
           "11→12": "Heizkurve: DHK 3400xx bis Konfig 11 → Mischerkurve 3600xx ab Konfig 12"}


def _konfig12(index) -> np.ndarray:
    """Maske: Zeitpunkte (lokal, tz-frei) ab Umstellung auf Konfig 12."""
    ab = pd.Timestamp(C.KONFIG12_AB).tz_convert(TZ).tz_localize(None)
    return np.asarray(index >= ab)


def _schaltlinien(df):
    """Heizkurve, Ein- und Ausschaltlinie aus den Einstellungen (Spalten in df).

    Fuehrende Kurve: bis Konfig 11 die DHK-Kurve 3400xx, ab Konfig 12 (C.KONFIG12_AB)
    die Mischerkurve 3600xx (beides an 270004 belegt)."""
    steig = (df["hk_vl"] - df["hk_sockel"]) / (df["hk_start"] - df["hk_norm_at"])
    hk = (df["hk_sockel"] + steig * (df["hk_start"] - df["at_gem"])).clip(lower=df["hk_sockel"])
    if "mk_sockel" in df:
        k12 = _konfig12(df.index)
        hk = hk.where(~k12, _mischerkurve(df))
    ein = np.maximum(df["tk_min"], hk + df["ueberh"])
    return hk, ein, ein + df["hyst"]


def _mode_panel(fig, row, x, temp, intervals, mode, colr, label, legend, caveat=None,
                temp_ev=None):
    """Ein Hysterese-Panel (WW oder Heizen): Saegezahn + Laufschattierung + Marker +
    empirische Ein-/Ausschaltpunkt-Linien. temp_ev = feine Serie fuer die Markerwerte.
    Gibt (ein_med, aus_med, n_takte) zurueck."""
    temp_ev = temp if temp_ev is None else temp_ev
    segs = [(t0, t1) for t0, t1, m in intervals if m == mode]
    if not segs:
        fig.add_annotation(
            text=f"kein {'Warmwasser' if mode == 'WW' else 'Heiz'}betrieb in diesem Fenster",
            xref="x domain", yref="y domain", x=0.5, y=0.5, showarrow=False,
            font={"color": "#a0aec0", "size": 11}, row=row, col=1)
        # Kurve trotzdem zeichnen (Kontext), aber ohne Schwellen
        fig.add_trace(go.Scatter(x=x, y=temp, mode="lines",
                                 line={"color": colr, "width": 1.5}, name=label,
                                 showlegend=legend, hoverinfo="skip"), row=row, col=1)
        return float("nan"), float("nan"), 0

    for t0, t1 in segs:                         # Laufintervalle schattieren
        fig.add_vrect(x0=t0, x1=t1, fillcolor="rgba(43,108,176,0.10)",
                      line_width=0, row=row, col=1, exclude_empty_subplots=False,
                      layer="below")
    fig.add_trace(go.Scatter(
        x=x, y=temp, mode="lines", line={"color": colr, "width": 2}, name=label,
        showlegend=legend,
        hovertemplate="%{x|%d.%m. %H:%M}<br>%{y:.1f} °C<extra></extra>"), row=row, col=1)

    starts = pd.DatetimeIndex([t0 for t0, _ in segs])
    stops = pd.DatetimeIndex([t1 for _, t1 in segs])
    fig.add_trace(go.Scatter(
        x=starts, y=temp_ev.reindex(starts), mode="markers",
        marker={"color": COL_EIN, "size": 9, "symbol": "triangle-up"},
        name="Verdichter-Start", legendgroup="start", showlegend=legend,
        hovertemplate="Start<br>%{x|%d.%m. %H:%M}<br>%{y:.1f} °C<extra></extra>"), row=row, col=1)
    fig.add_trace(go.Scatter(
        x=stops, y=temp_ev.reindex(stops), mode="markers",
        marker={"color": COL_AUS, "size": 9, "symbol": "triangle-down"},
        name="Verdichter-Stopp", legendgroup="stop", showlegend=legend,
        hovertemplate="Stopp<br>%{x|%d.%m. %H:%M}<br>%{y:.1f} °C<extra></extra>"), row=row, col=1)

    ein_med = float(temp_ev.reindex(starts).median())
    aus_med = float(temp_ev.reindex(stops).median())
    if ein_med == ein_med:
        fig.add_hline(y=ein_med, line={"color": COL_EIN, "width": 2, "dash": "dash"},
                      annotation_text=f"Einschaltpunkt ~{ein_med:.0f} °C",
                      annotation_position="bottom left", row=row, col=1)
    if aus_med == aus_med:
        fig.add_hline(y=aus_med, line={"color": COL_AUS, "width": 2, "dash": "dash"},
                      annotation_text=f"Ausschaltpunkt ~{aus_med:.0f} °C",
                      annotation_position="top left", row=row, col=1)
    if caveat:
        fig.add_annotation(text=caveat, xref="x domain", yref="y domain",
                           x=0.5, y=1.02, xanchor="center", showarrow=False,
                           font={"color": "#a0aec0", "size": 10}, row=row, col=1)
    return ein_med, aus_med, len(segs)


def _heat_panel(fig, row, df, sam, intervals, legend=False, kessel=None, abtau=(),
                phase="12"):
    """Heizpanel (Konfig 11/12): T_SAF-Saegezahn (fein) zwischen den aus den Einstellungen
    gerechneten Linien Ein = max(TKmin, Heizkurve + Ueberhoehung), Aus = Ein + Hysterese.
    Dazu Heizkurve und Kessel-Soll 270004 (Regler) zum Abgleich. Gibt Kennzahlen zurueck."""
    st = {"n": 0}
    segs = [(t0, t1) for t0, t1, m in intervals if m == "HZ"]
    have_p = df[_p_keys(phase)].notna().all(axis=1).any() and df["at_gem"].notna().any()
    msg = None
    if not have_p:
        msg = "Regler-Einstellungen in diesem Fenster nicht in VM — keine Schaltlinien"
    elif not segs:
        msg = "kein Heizbetrieb in diesem Fenster"
    if msg:
        fig.add_annotation(text=msg, xref="x domain", yref="y domain", x=0.5, y=0.5,
                           showarrow=False, font={"color": "#a0aec0", "size": 11},
                           row=row, col=1)
    for t0, t1 in segs:
        fig.add_vrect(x0=t0, x1=t1, fillcolor="rgba(43,108,176,0.10)",
                      line_width=0, row=row, col=1, exclude_empty_subplots=False,
                      layer="below")
    # Abtauungen: WP entzieht dem Heizwasser Waerme -> T_SAF faellt kurz unter die
    # Einschaltlinie, ohne Start (Verdichter laeuft weiter).
    for t0, t1, _q in abtau:
        fig.add_vrect(x0=t0, x1=t1, fillcolor=COL_ABTAU, line_width=0, row=row, col=1,
                      exclude_empty_subplots=False, layer="below")
    if abtau:
        dur = [(t1 - t0).total_seconds() / 60 for t0, t1, _q in abtau]
        st["abtau"] = {"n": len(abtau), "min": float(np.median(dur)),
                       "quelle": sorted({q for _t0, _t1, q in abtau})}

    if have_p:
        hk, ein, aus = _schaltlinien(df)
        k12 = _konfig12(df.index)
        if k12.any() and not k12.all():
            t12 = df.index[k12][0]
            fig.add_vline(x=t12, line={"color": "#2d3748", "width": 1, "dash": "dot"},
                          row=row, col=1)
            fig.add_annotation(text="Konfig 11 → 12", x=t12, xref="x", yref="y domain",
                               y=1.0, showarrow=False, xanchor="left",
                               font={"size": 10, "color": "#2d3748"}, row=row, col=1)
        fig.add_trace(go.Scatter(
            x=df.index, y=aus, mode="lines", name="Ausschaltlinie = Ein + Hysterese 270076",
            line={"color": COL_AUS, "width": 1.6, "dash": "dash"}, showlegend=legend,
            hovertemplate="Aus gerechnet %{y:.1f} °C<extra></extra>"), row=row, col=1)
        fig.add_trace(go.Scatter(
            x=df.index, y=ein, mode="lines",
            name="Einschaltlinie = max(TKmin, Heizkurve + Überhöhung)",
            line={"color": COL_EIN, "width": 1.6, "dash": "dash"}, showlegend=legend,
            fill="tonexty", fillcolor="rgba(56,161,105,0.07)",
            hovertemplate="Ein gerechnet %{y:.1f} °C<extra></extra>"), row=row, col=1)
        # Heizkurve und Kessel-Soll 270004 werden nicht gezeichnet (Panel bleibt lesbar);
        # Abgleich bleibt als Kennzahl im Kasten (d_hk/d_reg).
        dem = df["mischer_soll"] > 5.5             # 5 °C = keine Heizanforderung
        if dem.any():
            for k, ref in (("d_hk", hk), ("d_reg", ein)):
                d = (df["kessel_soll"] - ref)[dem].dropna()   # ohne Einstellungen: NaN
                if len(d):
                    st[k] = float(d.median())
        st["p"] = df[_p_keys(phase)].dropna().iloc[-1].to_dict()
        mk = df[[k for k in C.P_MK if k != "mk_pumpe"]].dropna()
        if len(mk):
            st["p_mk"] = mk.iloc[-1].to_dict()

    if kessel is not None and len(kessel) and segs:
        # Kessel 270006 nur in Heizlaeufen: darauf regelt die WP ihre Leistung
        # (Kessel = Kessel-Soll 270004); ausserhalb NaN, WW-Ladung (~70 °C) ausgeblendet.
        mask = pd.Series(False, index=kessel.index)
        for t0, t1 in segs:
            mask.loc[t0:t1] = True
        fig.add_trace(go.Scatter(
            x=kessel.index, y=kessel.where(mask), mode="lines", connectgaps=False,
            name="Kessel 270006 im Heizlauf (Leistungsregelung auf Kessel-Soll)",
            line={"color": COL_KESSEL, "width": 1.4}, showlegend=legend,
            hovertemplate="Kessel %{y:.1f} °C<extra></extra>"), row=row, col=1)
    fig.add_trace(go.Scatter(
        x=sam.index, y=sam, mode="lines", line={"color": COL_SAM, "width": 2},
        name="Sammler T_SAF 270029 [°C]", showlegend=legend,
        hovertemplate="%{x|%d.%m. %H:%M}<br>Sammler %{y:.1f} °C<extra></extra>"),
        row=row, col=1)
    if abtau:
        # Legenden-Eintrag erst NACH den Datenspuren und mit echtem Zeitstempel: eine erste
        # Spur mit x=[None] laesst Plotly den Achsentyp nicht als Datum erkennen.
        fig.add_trace(go.Scatter(
            x=[abtau[0][0]], y=[None], mode="markers",
            name="Abtauung (270050 = 6 / Heizleistung < 0)",
            marker={"color": COL_ABTAU, "size": 12, "symbol": "square"},
            showlegend=legend, hoverinfo="skip"), row=row, col=1)
    if not segs:
        return st

    starts = pd.DatetimeIndex([t0 for t0, _ in segs])
    stops = pd.DatetimeIndex([t1 for _, t1 in segs])
    y0, y1 = sam.reindex(starts), sam.reindex(stops)
    if have_p:
        e0 = ein.reindex(starts, method="ffill")
        a1 = aus.reindex(stops, method="ffill")
        d0, d1 = (y0 - e0).to_numpy(), (y1 - a1).to_numpy()
        if not np.isnan(d0).all() and not np.isnan(d1).all():
            st.update(d_ein=float(np.nanmedian(d0)), d_aus=float(np.nanmedian(d1)),
                      r_ein=(float(np.nanmin(d0)), float(np.nanmax(d0))),
                      r_aus=(float(np.nanmin(d1)), float(np.nanmax(d1))))
    else:
        d0 = d1 = np.full(len(segs), np.nan)
    fig.add_trace(go.Scatter(
        x=starts, y=y0, mode="markers", customdata=d0,
        marker={"color": COL_EIN, "size": 8, "symbol": "triangle-up"},
        name="Verdichter-Start", legendgroup="start", showlegend=False,
        hovertemplate="Start %{x|%d.%m. %H:%M}<br>T_SAF %{y:.1f} °C<br>"
                      "zur Einschaltlinie %{customdata:+.1f} K<extra></extra>"), row=row, col=1)
    fig.add_trace(go.Scatter(
        x=stops, y=y1, mode="markers", customdata=d1,
        marker={"color": COL_AUS, "size": 8, "symbol": "triangle-down"},
        name="Verdichter-Stopp", legendgroup="stop", showlegend=False,
        hovertemplate="Stopp %{x|%d.%m. %H:%M}<br>T_SAF %{y:.1f} °C<br>"
                      "zur Ausschaltlinie %{customdata:+.1f} K<extra></extra>"), row=row, col=1)
    st["n"] = len(segs)
    return st


def _mischerkurve(df):
    """Mischerkurve MK_BM-2 (3600xx) gerechnet: Gerade wie DHK, unten Sockeltemp,
    dann auf TV-min/TV-max (40005/40006) begrenzt. NaN ohne Einstellungen."""
    steig = (df["mk_vl"] - df["mk_sockel"]) / (df["mk_start"] - df["mk_norm_at"])
    hk = (df["mk_sockel"] + steig * (df["mk_start"] - df["at_gem"])).clip(lower=df["mk_sockel"])
    return hk.clip(lower=df["mk_tvmin"], upper=df["mk_tvmax"])


def _mischer_panel(fig, row, df, fine, intervals, legend=True):
    """Mischerkreis: Soll 40004 gegen Ist (40027 VF am MM, 360011 BM-2), Mischerkurve
    gerechnet, Erzeuger-Seite (Kessel 270006 ausser WW-Ladung, Sammler T_SAF 270029),
    Aussentemp auf 2. Achse. Darunter (row+1) Abweichung Ist−Soll + Pumpe 40070.
    Gibt Kennzahlen zurueck."""
    st: dict = {}
    dem = df["mischer_soll"] > C.MISCHER_SOLL_AUS
    soll = df["mischer_soll"].where(dem)
    have_mk = df[list(C.P_MK)].drop(columns="mk_pumpe").notna().all(axis=1)
    hk = _mischerkurve(df).where(have_mk)

    # Erzeuger-Seite: Kessel ohne WW-Ladung (~65-70 °C wuerde die Achse sprengen)
    ww_mask = pd.Series(False, index=fine.index)
    for t0, t1, m in intervals:
        if m == "WW":
            ww_mask.loc[t0:t1] = True
    fig.add_trace(go.Scatter(
        x=fine.index, y=fine["kessel"].where(~ww_mask), mode="lines", connectgaps=False,
        name="Kessel 270006 (ohne WW-Ladung)", line={"color": COL_KESSEL, "width": 1.1},
        opacity=0.7, showlegend=legend, legendgroup="m_kessel",
        hovertemplate="Kessel %{y:.1f} °C<extra></extra>"), row=row, col=1)
    fig.add_trace(go.Scatter(
        x=fine.index, y=fine["sam"], mode="lines", name="Sammler T_SAF 270029",
        line={"color": COL_SAM, "width": 1.1}, opacity=0.7, showlegend=False,
        legendgroup="m_sam", hovertemplate="Sammler %{y:.1f} °C<extra></extra>"),
        row=row, col=1)
    if hk.notna().any():
        fig.add_trace(go.Scatter(
            x=df.index, y=hk, mode="lines", name="Mischerkurve gerechnet (3600xx, TV-min/max)",
            line={"color": COL_HK, "width": 1.6, "dash": "dot"}, showlegend=legend,
            hovertemplate="Mischerkurve %{y:.1f} °C<extra></extra>"), row=row, col=1)
    else:
        fig.add_annotation(text="Mischerkurven-Einstellungen in diesem Fenster nicht in VM",
                           xref="x domain", yref="y domain", x=0.5, y=0.95, showarrow=False,
                           font={"color": "#a0aec0", "size": 10}, row=row, col=1)
    fig.add_trace(go.Scatter(
        x=df.index, y=soll, mode="lines", name="Mischer-Soll 40004 (Regler)",
        line={"color": COL_MSOLL, "width": 2.2}, showlegend=legend,
        hovertemplate="Soll %{y:.1f} °C<extra></extra>"), row=row, col=1)
    fig.add_trace(go.Scatter(
        x=df.index, y=df["mischer_vf"], mode="lines", name="Mischer-Vorlauf Ist 40027 (VF am MM)",
        line={"color": COL_MVF, "width": 1.6}, showlegend=legend,
        hovertemplate="Ist VF %{y:.1f} °C<extra></extra>"), row=row, col=1)
    fig.add_trace(go.Scatter(
        x=df.index, y=df["vorlauf"], mode="lines", name="Mischerkreis-Vorlauf Ist 360011 (BM-2)",
        line={"color": COL_MVL, "width": 1.3, "dash": "dash"}, showlegend=legend,
        hovertemplate="Ist 360011 %{y:.1f} °C<extra></extra>"), row=row, col=1)
    fig.add_trace(go.Scatter(
        x=df.index, y=df["at_gem"], mode="lines", name="Außentemp. gemittelt 360001 (rechte Achse)",
        line={"color": COL_AT, "width": 1.2}, showlegend=legend,
        hovertemplate="AT %{y:.1f} °C<extra></extra>"), row=row, col=1, secondary_y=True)
    if not dem.any():
        fig.add_annotation(text="keine Mischer-Anforderung in diesem Fenster (40004 = 5 °C)",
                           xref="x domain", yref="y domain", x=0.5, y=0.5, showarrow=False,
                           font={"color": "#a0aec0", "size": 11}, row=row, col=1)

    # --- Abweichung Ist − Soll + Pumpe ---------------------------------------
    r2 = row + 1
    pumpe = df["mk_pumpe"]
    if pumpe.notna().any():
        fig.add_trace(go.Scatter(
            x=df.index, y=pumpe, mode="lines", line={"shape": "hv", "width": 0},
            fill="tozeroy", fillcolor=COL_PUMPE, name="Mischerkreispumpe 40070 an",
            showlegend=legend, hovertemplate="Pumpe %{y:.0f}<extra></extra>"),
            row=r2, col=1, secondary_y=True)
    fig.add_hline(y=0, line={"color": COL_MSOLL, "width": 1}, row=r2, col=1)
    # Bei stehender Pumpe misst der VF stehendes Wasser -> keine Regelabweichung.
    # Pumpe erst ab 21.05.2026 in VM; davor gilt Soll >= MISCHER_SOLL_LAUF als Lauf
    # (Stundenmittel des Backfills mischen 5 °C und Kurvenwert beim Sommer-Umschalten).
    pu = pumpe.where(pumpe.notna(), (df["mischer_soll"] >= C.MISCHER_SOLL_LAUF).astype(float))
    lauf = dem & (pu > 0.5)
    for col, key, nm, dash in ((COL_MVF, "mischer_vf", "40027", None),
                               (COL_MVL, "vorlauf", "360011", "dash")):
        d = (df[key] - soll).where(lauf)
        fig.add_trace(go.Scatter(
            x=df.index, y=d, mode="lines", name=f"Ist {nm} − Soll", showlegend=legend,
            line={"color": col, "width": 1.4, "dash": dash},
            hovertemplate=f"Ist {nm} − Soll %{{y:+.1f}} K<extra></extra>"), row=r2, col=1)
        dd = d.dropna()
        if len(dd):
            st[key] = {"med": float(dd.median()), "p95": float(dd.abs().quantile(0.95)),
                       "in1": float((dd.abs() <= 1.0).mean())}
    d_hk = (soll - hk).dropna()
    if len(d_hk):
        st["d_hk"] = float(d_hk.median())
    st["dem"] = float(dem.mean())
    st["pumpe"] = float(pumpe.mean()) if pumpe.notna().any() else float("nan")
    last = df[list(C.P_MK)].dropna()
    if len(last):
        st["p"] = last.iloc[-1].to_dict()
    return st


def build_hysterese_fig(vm: VMClient, period: str, start: str, end: str) -> go.Figure:
    step = STEP_H[period]
    ww = _to_local(_line(vm, "ww_temp", start, end, step))
    at_gem = _to_local(_line(vm, "at_gem", start, end, step))
    k_soll = _to_local(_line(vm, "kessel_soll", start, end, step))
    m_soll = _to_local(_line(vm, "mischer_soll", start, end, step))
    m_vf = _to_local(_line(vm, "mischer_vf", start, end, step))
    m_vl = _to_local(_line(vm, "vorlauf", start, end, step))
    params = {k: _param(vm, k, start, end, step) for k in C.P_HZ}
    params.update({k: _param(vm, k, start, end, step) for k in C.P_MK})
    # Takte + Sammler-Saegezahn im feinen Raster (kurze Heiztakte)
    # Frequenz/Modulation kommen nur bei Aenderung -> EVENT_LOOKBACK (sonst Schein-Stopps)
    freq = _to_local(_line(vm, "freq", start, end, EVENT_STEP, C.EVENT_LOOKBACK))
    kessel = _to_local(_line(vm, "kessel", start, end, EVENT_STEP))
    sam = _to_local(_line(vm, "sammler", start, end, EVENT_STEP))
    ww_f = _to_local(_line(vm, "ww_temp", start, end, EVENT_STEP))

    mod = _to_local(_line(vm, "mod", start, end, EVENT_STEP, C.EVENT_LOOKBACK))
    heiz = _to_local(_line(vm, "heiz", start, end, EVENT_STEP, "10m"))
    # Betriebsart nur bei Aenderung (Heizbetrieb haelt bei Frost tagelang) -> langer Lookback
    ba = _to_local(_line(vm, "betriebsart", start, end, EVENT_STEP, C.P_LOOKBACK))

    phase = _phase(start, end)
    hz_titel = {"12": "Heizbetrieb — Sammler T_SAF & Schaltlinien aus Mischerkurve + "
                      "Einstellungen (Konfig 12)",
                "11": "Heizbetrieb — Sammler T_SAF & Schaltlinien aus DHK-Heizkurve + "
                      "Einstellungen (Konfig 11)",
                "11→12": "Heizbetrieb — Sammler T_SAF & Schaltlinien aus Heizkurve + "
                         "Einstellungen (Konfig 11 → 12)"}[phase]
    # Mischer-Panels und Tagestabelle (steht in »Wirkung je Tag«) werden nicht gezeigt;
    # _mischer_panel bleibt im Code.
    fig = make_subplots(
        rows=3, cols=1, vertical_spacing=0.07,
        row_heights=[0.34, 0.34, 0.32],
        specs=[[{}], [{}], [{"type": "table"}]],
        subplot_titles=("Warmwasser — Speichertemperatur & Schalthysterese",
                        hz_titel,
                        "Heiztakte nach Außentemperatur (gemittelt 360001, Median)"))
    fig.update_xaxes(matches="x")

    if freq.empty or (ww.empty and sam.empty):
        fig.add_annotation(text="keine Betriebsdaten in diesem Fenster",
                           xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False,
                           font={"color": "#a0aec0"})
        _layout(fig, period, start, end, {}, {"n": 0})
        return fig

    # Feines Raster: Frequenz-Luecken = aus, Temperaturen ffill
    at_f = _to_local(_line(vm, "at_gem", start, end, EVENT_STEP))
    fine = pd.concat({"freq": freq, "kessel": kessel, "sam": sam, "ww": ww_f,
                      "at": at_f, "mod": mod, "heiz": heiz, "ba": ba}, axis=1, sort=True)
    fine["freq"] = fine["freq"].fillna(0.0)   # nur noch Fensteranfang / echte Datenluecke
    for c in ("kessel", "sam", "ww", "at"):
        fine[c] = fine[c].ffill()
    run = (fine["freq"] > C.MIN_FREQ_HZ).astype(int)
    intervals = _run_intervals_mode(run, fine["kessel"])
    abtau = abtau_intervals(fine)

    # Grobes Raster fuer Linien (Sollwerte/Einstellungen aendern sich langsam)
    df = pd.concat({"ww": ww, "at_gem": at_gem, "kessel_soll": k_soll,
                    "mischer_soll": m_soll, "mischer_vf": m_vf, "vorlauf": m_vl,
                    **params}, axis=1, sort=True).ffill()
    dhk_fb = df[list(C.DHK_FALLBACK)].isna().any(axis=1)
    df = df.fillna(C.DHK_FALLBACK)

    ww_e, ww_a, ww_n = _mode_panel(
        fig, 1, df.index, df["ww"], intervals, "WW", COL_WW,
        "WW-Speicher [°C]", legend=True, temp_ev=fine["ww"])
    hz = _heat_panel(fig, 2, df, fine["sam"], intervals, legend=True, kessel=fine["kessel"],
                     abtau=abtau, phase=phase)
    hz["dhk_fb"] = bool((dhk_fb & ~_konfig12(df.index)
                         & df[list(C.P_HZ)].notna().all(axis=1)).any())
    by_at, _by_day = heiztakt_tabellen(intervals, fine)
    _takt_tabellen(fig, 3, by_at)

    _layout(fig, period, start, end, {"ww": (ww_e, ww_a, ww_n)}, hz)
    return fig


def starts_kontrolle(by_day: pd.DataFrame, intervals, native: pd.Series) -> pd.DataFrame:
    """Kontrollspalten je Tag: alle rekonstruierten Starts (HZ+WW) und nativer Zaehler.

    by_day-Index = datetime.date (lokal); native-Index = lokaler Tagesanfang (naiv).
    Ein angeschnittener Fensterrand-Tag kann rek. < Zaehler zeigen.
    """
    if by_day.empty:
        return by_day
    alle = pd.Series([t0.date() for t0, _, _ in intervals]).value_counts()
    nat = {ts.date(): v for ts, v in native.items()}
    out = by_day.copy()
    out["alle_rek"] = [int(alle.get(t, 0)) for t in out.index]
    out["nativ"] = [nat.get(t, float("nan")) for t in out.index]
    return out


def _table(fig, row, col, head, cells):
    fig.add_trace(go.Table(
        header={"values": [f"<b>{h}</b>" for h in head], "fill_color": "#edf2f7",
                "align": "center", "font": {"size": 12, "color": "#2d3748"}},
        cells={"values": cells, "align": "center", "height": 24,
               "fill_color": "white", "line_color": "#e2e8f0",
               "font": {"size": 12, "color": "#2d3748"}},
        columnwidth=[1.3] + [1] * (len(head) - 1)), row=row, col=col)


def _takt_tabellen(fig, row, by_at, by_day=None):
    """Feste Tabellen der Heiztakte (Grundlage Takt-Fruehwarnung). Ohne by_day nur die
    Tabelle nach Aussentemperatur."""
    def m(s, fmt):
        return [fmt.format(v) if v == v else "—" for v in s]
    if by_at.empty:
        _table(fig, row, 1, ["Außentemp."], [["kein Heizbetrieb"]])
        if by_day is not None:
            _table(fig, row, 2, ["Tag"], [["kein Heizbetrieb"]])
        return
    _table(fig, row, 1,
           ["Außentemp.", "Takte", "Lauf", "Pause", "Ein-Anteil", "Leistung"],
           [[f"{b:g} … {b + 1:g} °C" for b in by_at.index], list(by_at["n"]),
            m(by_at["lauf"], "{:.0f} min"), m(by_at["pause"], "{:.0f} min"),
            m(by_at["anteil"] * 100, "{:.0f} %"), m(by_at["mod"], "{:.0f} %")])
    if by_day is None:
        return
    head = ["Tag", "Heiz-Starts", "Laufzeit", "Lauf (Median)", "Ø Außentemp."]
    cells = [[f"{WOTAG[t.weekday()]} {t:%d.%m.}" for t in by_day.index], list(by_day["n"]),
             m(by_day["lauf_h"], "{:.1f} h"), m(by_day["lauf"], "{:.0f} min"),
             m(by_day["at"], "{:.1f} °C")]
    if "nativ" in by_day:
        # Kontrolle: alle Starts (HZ+WW) rekonstruiert / nativer Zaehler 270025
        head.append("Alle Starts rek. / Zähler")
        cells.append([f"{a} / {n:.0f}" if n == n else f"{a} / —"
                      for a, n in zip(by_day["alle_rek"], by_day["nativ"])])
    _table(fig, row, 2, head, cells)


def _fmt(v):
    return f"{v:.0f} °C" if v == v else "—"


def _k(v):
    return f"{v:+.1f} K" if v == v else "—"


def _mischer_text(mi):
    if not mi:
        return "<b>Mischerkreis:</b> keine Daten"
    def q(key, nm):
        s = mi.get(key)
        if not s:
            return f"Ist {nm} − Soll —"
        return (f"Ist {nm} − Soll Median {s['med']:+.1f} K · 95 % innerhalb "
                f"±{s['p95']:.1f} K · {s['in1'] * 100:.0f} % innerhalb ±1 K")
    p = mi.get("p")
    einst = (f"Mischerkurve {p['mk_sockel']:g} °C bei {p['mk_start']:g} °C AT → "
             f"{p['mk_vl']:g} °C bei {p['mk_norm_at']:g} °C AT · TV-min {p['mk_tvmin']:g} · "
             f"TV-max {p['mk_tvmax']:g} °C" if p else "Einstellungen in diesem Fenster nicht in VM")
    pumpe = mi.get("pumpe", float("nan"))
    return ("<b>Mischerkreis:</b>  " + q("mischer_vf", "40027") + "  |  " + q("vorlauf", "360011")
            + f"<br>Anforderung (40004 &gt; 5 °C) {mi.get('dem', 0) * 100:.0f} % der Zeit · Pumpe an "
            + (f"{pumpe * 100:.0f} %" if pumpe == pumpe else
               "— <i>(40070 nicht in VM: Abweichung kann Pumpen-Stillstand enthalten)</i>")
            + f" · Soll 40004 − Mischerkurve gerechnet {_k(mi.get('d_hk', float('nan')))} (Median)"
            + f"<br><b>Einstellungen:</b>  {einst}. Kessel 270006 und Sammler T_SAF 270029 zeigen, "
            "was am Mischereingang ansteht: liegt T_SAF unter dem Soll, kann der Mischer es "
            "nicht erreichen (voll auf).")


def _abtau_text(a):
    if not a:
        return "Abtauungen 0  |  "
    q = " / ".join("Betriebsart 270050" if x == "270050" else "Heizleistung < 0" for x in a["quelle"])
    return f"Abtauungen {a['n']} (Median {a['min']:.0f} min, aus {q}, violett)  |  "


def _umbrechen(html: str, breite: int = 155) -> str:
    """Plotly-Annotationen brechen nicht selbst um: je <br>-Absatz nach ~breite sichtbaren
    Zeichen (Tags nicht mitgezaehlt) an Leerzeichen umbrechen."""
    import re
    zeilen = []
    for absatz in html.split("<br>"):
        akt, n = [], 0
        for wort in absatz.split(" "):
            lw = len(re.sub(r"<[^>]+>", "", wort).replace("&lt;", "<").replace("&gt;", ">"))
            if akt and n + 1 + lw > breite:
                zeilen.append(" ".join(akt))
                akt, n = [], 0
            akt.append(wort)
            n += lw + (1 if n else 0)
        zeilen.append(" ".join(akt))
    return "<br>".join(zeilen)


def _layout(fig, period, start, end, stats, hz, mi=None):
    ww = stats.get("ww", (float("nan"), float("nan"), 0))
    nan = float("nan")
    sub = (f"WW: Ein Ø {_fmt(ww[0])} · Aus Ø {_fmt(ww[1])} · {ww[2]} Takte<br>"
           f"Heizen: {hz.get('n', 0)} Takte · Start−Einschaltlinie {_k(hz.get('d_ein', nan))}"
           f" · Stopp−Ausschaltlinie {_k(hz.get('d_aus', nan))} (Median)  |  "
           f"{_abtau_text(hz.get('abtau'))}Schattierung = Verdichter läuft")
    p = hz.get("p")
    phase = _phase(start, end)
    if p:
        pm = hz.get("p_mk")
        mk_txt = (f"Mischerkurve {pm['mk_sockel']:g} °C bei {pm['mk_start']:g} °C AT → "
                  f"{pm['mk_vl']:g} °C bei {pm['mk_norm_at']:g} °C AT (TV-min {pm['mk_tvmin']:g} · "
                  f"TV-max {pm['mk_tvmax']:g} °C)" if pm else "Mischerkurve: Einstellungen nicht in VM")
        dhk_txt = (f"Heizkurve DHK {p['hk_sockel']:g} °C bei {p['hk_start']:g} °C AT → "
                   f"{p['hk_vl']:g} °C bei {p['hk_norm_at']:g} °C AT" if "hk_sockel" in p
                   else "Heizkurve DHK: Einstellungen nicht in VM")
        kurve = {"12": mk_txt, "11": dhk_txt,
                 "11→12": f"bis Konfig 11 {dhk_txt} · ab Konfig 12 {mk_txt}"}[phase]
        einst = (f"{kurve} · TKmin {p['tk_min']:g} °C · "
                 f"Überhöhung Sammler {p['ueberh']:g} K · Hysterese Heizbetrieb {p['hyst']:g} K · "
                 f"max. {p['max_starts']:g} Starts/h")
        if hz.get("dhk_fb"):
            einst += " · <i>Heizkurve DHK teils nicht in VM → Ersatzwerte (DHK_FALLBACK)</i>"
        r0, r1 = hz.get("r_ein"), hz.get("r_aus")
        spanne = (f" (Spanne {r0[0]:+.1f}…{r0[1]:+.1f} K bzw. {r1[0]:+.1f}…{r1[1]:+.1f} K)"
                  if r0 and r1 else "")
        pruef = (f"<b>Abgleich Rechnung ↔ Regler/Verhalten (Median):</b>  Kessel-Soll 270004 − "
                 f"Heizkurve {_k(hz.get('d_hk', nan))} · Kessel-Soll 270004 − "
                 f"Einschaltlinie {_k(hz.get('d_reg', nan))} · Start − Einschaltlinie "
                 f"{_k(hz.get('d_ein', nan))} · Stopp − Ausschaltlinie "
                 f"{_k(hz.get('d_aus', nan))}{spanne}")
    else:
        einst = "Einstellungen in diesem Fenster nicht in VM"
        pruef = ""
    kurve_herl = {
        "12": "Heizkurve = <b>Mischerkurve MK_BM-2 (3600xx)</b>: Gerade über gemittelter "
              "Außentemp 360001, unten auf Sockeltemp, dazu TV-min/TV-max begrenzt "
              "(Kessel-Soll 270004 = Mischer-Soll 40004, gemessen ±0,1 K)",
        "11": "Heizkurve direkter Heizkreis DHK_BM-2 (3400xx) = Gerade über gemittelter "
              "Außentemp 360001, unten auf Sockeltemp begrenzt",
        "11→12": "Heizkurve bis Konfig 11 = direkter Heizkreis DHK_BM-2 (3400xx), ab Konfig 12 "
                 f"({_k12_zeit()}) = Mischerkurve MK_BM-2 (3600xx); jeweils Gerade über "
                 "gemittelter Außentemp 360001, unten auf Sockeltemp begrenzt",
    }[phase]
    k12_hinweis = ("" if phase == "12" else
                   f" <b>Ab Konfig 12 ({_k12_zeit()})</b> folgt der Kessel-Soll 270004 der "
                   "Mischerkurve MK_BM-2 (3600xx) statt der DHK-Kurve; die Linien rechnen ab dort "
                   "mit der Mischerkurve (an 270004 belegt).")
    herleitung = (
        f"<b>Heizpanel — Rechnung aus den Regler-Einstellungen (Anlagenkonfig {phase}, "
        f"Regelgröße Sammler T_SAF 270029):</b>  {kurve_herl} · Verdichter <b>Ein</b> bei T_SAF &lt; "
        "max(TKmin, Heizkurve + Überhöhung) · <b>Aus</b> bei T_SAF &gt; Ein + Hysterese."
        "<br><b>Lesart:</b> Die Linien sind Schaltschwellen, kein Sollband — der Verdichter "
        "schaltet, wenn T_SAF sie kreuzt. Im Lauf regelt die WP ihre Leistung auf "
        "<b>Kessel 270006 = Kessel-Soll 270004</b> (orange). Reicht die "
        "Leistung im Dauerlauf gerade aus, bleibt T_SAF unter der Ein-Linie und es gibt "
        "keinen Stopp." + k12_hinweis +
        " <b>Violett = Abtauung:</b> Die WP entzieht dem Heizwasser 6–8 min lang Wärme "
        "(Heizleistung negativ, Kessel unter Rücklauf), T_SAF fällt dabei kurz unter die "
        "Ein-Linie – ohne Start, der Verdichter läuft weiter. Quelle: Betriebsart 270050 = 6 "
        "(Template-Sensor), wo noch nicht in VM: Heizleistung 270046 &lt; 0 ab "
        f"{C.ABTAU_MIN_MIN} min."
        f"<br><b>Einstellungen:</b>  {einst}" + (f"<br>{pruef}" if pruef else "")
        + ("<br><br>" + _mischer_text(mi) if mi is not None else ""))
    fig.update_layout(
        template="plotly_white",
        title={"text": f"Wolf CHA-07 — Taktung & Schalthysterese {period.capitalize()}"
                       f"<br><sup>{start[:10]} bis {end[:10]} · {sub}</sup>",
               "x": 0.02, "y": 0.985, "yanchor": "top"},
        legend={"orientation": "h", "yanchor": "top", "y": -0.06,
                "xanchor": "left", "x": 0, "font": {"size": 11}},
        hovermode="closest", margin={"l": 65, "r": 65, "t": 120, "b": 190},
        font={"family": "Inter, Segoe UI, sans-serif", "size": 13},
        plot_bgcolor="white", paper_bgcolor="white", height=1360)
    # Herleitungs-Kasten unter den Panels
    # Kasten nur mit den gueltigen Einstellungen; die Herleitung wird weiter gebaut,
    # aber nicht angezeigt (Abgleich Rechnung<->Regler war im Betrieb wochenlang ±0).
    _ = herleitung
    fig.add_annotation(
        text=_umbrechen(f"<b>Einstellungen:</b>  {einst}"), xref="paper", yref="paper", x=0, y=-0.12, xanchor="left",
        yanchor="top", showarrow=False, align="left", font={"size": 11, "color": "#2d3748"},
        bordercolor="#cbd5e0", borderwidth=1, borderpad=8, bgcolor="#f7fafc", width=1050)
    fig.update_xaxes(showgrid=True, gridcolor="rgba(0,0,0,0.06)")
    fig.update_yaxes(title_text="WW-Speicher [°C]", showgrid=True,
                     gridcolor="rgba(0,0,0,0.06)", row=1, col=1)
    fig.update_yaxes(title_text="Sammler T_SAF [°C]", showgrid=True,
                     gridcolor="rgba(0,0,0,0.06)", row=2, col=1)


def generate(vm: VMClient, target_dir: str,
             plotlyjs: str | bool = True) -> dict[str, dict]:
    """Blaetterbare Kalenderfenster je Periode rendern (analog neue_auswertung).

    Dateiname `hyst_<period>_<key>.html`; Rueckgabe {period: {"entries":[...],
    "start": idx}} fuer den Wrapper. k=0 stets neu, abgeschlossene Fenster gecacht.
    """
    os.makedirs(target_dir, exist_ok=True)
    now = datetime.now(timezone.utc)
    result: dict[str, dict] = {}
    for period in PERIODS:
        entries: list[tuple[str, str]] = []
        cur_has = True
        for k in range(DEPTH_H[period]):
            start, end, key, label = _cal_window(period, k, now)
            fname = f"hyst_{period}_{key}.html"
            path = os.path.join(target_dir, fname)
            if k > 0 and os.path.exists(path):
                entries.append((fname, label))
                continue
            has = _has_data(vm, start, end)
            if k == 0:
                cur_has = has
            elif not has:
                continue
            try:
                fig = build_hysterese_fig(vm, period, start, end)
            except Exception as ex:  # noqa: BLE001
                print(f"  skip hyst {period:5s} {key}: {ex}", flush=True)
                continue
            fig.write_html(path, include_plotlyjs=plotlyjs, full_html=True,
                           config={"displaylogo": False,
                                   "modeBarButtonsToRemove": ["lasso2d", "select2d"]})
            print(f"  ok   hyst {period:5s} {key}", flush=True)
            entries.append((fname, label))
        if entries:
            start_idx = 0 if cur_has else (1 if len(entries) > 1 else 0)
            result[period] = {"entries": entries, "start": start_idx}
    return result


def main() -> None:
    import bundle
    ap = argparse.ArgumentParser(description="Warmwasser-Taktung/Hysterese CHA-07")
    ap.add_argument("--period", choices=PERIODS, help="nur laufendes Fenster")
    args = ap.parse_args()
    os.makedirs(C.OUTPUT_DIR, exist_ok=True)
    vm = VMClient(C.VM_URL)
    if args.period:
        start, end, key, _ = _cal_window(args.period, 0, datetime.now(timezone.utc))
        fig = build_hysterese_fig(vm, args.period, start, end)
        out = os.path.join(C.OUTPUT_DIR, f"hyst_{args.period}_{key}.html")
        fig.write_html(out, include_plotlyjs=True, full_html=True,
                       config={"displaylogo": False})
        print(f"OK: {out}")
    else:
        pages = generate(vm, C.OUTPUT_DIR, plotlyjs=True)
        bundle.write_paged_index(C.OUTPUT_DIR, "hyst_index.html",
                                 "Warmwasser-Taktung", pages)
        print("OK: paged " + ", ".join(f"{p}:{len(v['entries'])}" for p, v in pages.items()))


if __name__ == "__main__":
    main()
