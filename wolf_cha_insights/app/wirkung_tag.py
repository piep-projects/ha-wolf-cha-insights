"""Wirkung je Tag — Wolf CHA (Dashboard-Seite »Wirkung je Tag«).

Frage, die beantwortet werden soll: Hat eine Umstellung etwas gebracht, und was hat
sie gekostet? Dafuer je lokalem Kalendertag:

  * Aussentemperatur Ø (220103, BM-2-Fuehler, zeitgewichtet im Raster)
  * Waerme Heizen / WW = Tageszuwachs der Gesamtzaehler 270059 / 270060
    (Summe = Wolf 270176 „Waerme Vortag“ ±1 kWh, an 11 Tagen geprueft)
  * Strom = Tageszuwachs 270164 (Verbrauch aktuelles Jahr, S0-Zaehler an S01;
    Jahreswechsel: Zaehler beginnt bei 0)
  * Tagesarbeitszahl TAZ = Waerme / Strom (1-kWh-Aufloesung -> an milden Tagen grob)
  * Verdichterstarts (270025, vor C.TAKT_NATIVE_START aus Frequenz rekonstruiert) und
    Verdichterstunden (Zuwachs 270027)
  * Referenzraeume (Option "raeume", 0..n): Ø Ist − Ø Soll
    (Soll-Reihen nur bei Aenderung -> 60-d-Lookback)
  * Phase = Einstellungsstand laut C.UMSTELLUNGEN; Tage mit einer Umstellung sind
    gemischt und werden im Diagramm grau gezeichnet.

Grafik: (1) TAZ ueber Aussentemperatur, je Phase eine Farbe -> gleiche Kaelte,
verschiedene Einstellung direkt vergleichbar; (2) Starts/Tag-Streifen (Ampel);
(3) Tabelle je Tag (neueste oben).

Lauf lokal:  python wirkung_tag.py [--period monat]
"""
from __future__ import annotations

import argparse
import os
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

import config as C
from neue_auswertung import (TZ, WD_DE, _ISO, _cal_window, _has_data, _starts_per_day,
                             _takt_colors)
from vm_client import VMClient

PERIODS = ("woche", "monat", "jahr")
DEPTH = {"woche": 12, "monat": 12, "jahr": 3}
STEP = {"woche": 900, "monat": 900, "jahr": 3600}
P = f"sensor.{C.PREFIX}_cha_0x3_"
ZAEHLER = {
    "hz": P + "270059_energiemenge_hz_value",
    "ww": P + "270060_energiemenge_ww_value",
    "strom": P + "270164_verbrauch_aktuelles_jahr_value",
    "starts": P + "270025_verdichterstarts_value",
    "h_verd": P + "270027_betriebsstunden_verdichter_value",
}
AT = f"sensor.{C.PREFIX}_bm2_0x30_220103_aussentemperatur_value"
# Referenzraeume aus der Add-on-Option "raeume": [(Name, Ist-Entitaet, Soll-Entitaet)]
RAEUME = C.RAEUME
FARBEN = ["#1d4ed8", "#c2410c", "#15803d", "#7c3aed", "#be185d", "#0e7490",
          "#a16207", "#4d7c0f", "#9f1239", "#334155"]


# ---------------------------------------------------------------- reine Logik
def phasen() -> list[tuple[pd.Timestamp, str]]:
    """UMSTELLUNGEN nach lokalem Kalendertag gebuendelt: [(Tag 00:00 lokal, Text)]."""
    tage: dict = {}
    for iso, txt in C.UMSTELLUNGEN:
        t = pd.Timestamp(iso).tz_convert(TZ)
        d = t.normalize()
        tage.setdefault(d, []).append(txt)
    return sorted((d, " + ".join(v)) for d, v in tage.items())


def ausgang_label(ph: list[tuple[pd.Timestamp, str]]) -> str:
    """Label der Phase vor der ersten Umstellung."""
    return (f"Ausgangszustand (vor {ph[0][0].strftime('%d.%m.%Y')})" if ph
            else "ohne eingetragene Umstellung")


def phase_fuer_tag(tag: pd.Timestamp, ph: list[tuple[pd.Timestamp, str]]) -> tuple[str, bool]:
    """(Phasen-Label, Umstellungstag?) fuer einen lokalen Kalendertag (00:00, tz-aware)."""
    label, gemischt = ausgang_label(ph), False
    for d, txt in ph:
        if d < tag:
            label = f"ab {d.strftime('%d.%m.')}: {txt}"
        elif d == tag:
            gemischt = True
    return label, gemischt


def zuwachs(v0: float, v1: float, jahreszaehler: bool = False) -> float:
    """Tageszuwachs eines Gesamtzaehlers; NaN bei fehlenden Werten. Jahreszaehler
    (270164) springt zum 01.01. auf 0 -> dann zaehlt der Endwert."""
    if v0 != v0 or v1 != v1:
        return float("nan")
    d = v1 - v0
    if d < 0:
        return v1 if jahreszaehler else float("nan")
    return d


def taz(waerme: float, strom: float) -> float:
    return waerme / strom if (waerme == waerme and strom == strom and strom >= 1) else float("nan")


# ---------------------------------------------------------------- Daten
def _ser(vm: VMClient, name: str, start: str, end: str, step: int, lookback: str) -> pd.Series:
    d = vm.series(name, start, end, step, lookback)
    s = pd.Series(d, dtype=float)
    if s.empty:   # leere Reihe trotzdem mit Zeitindex (z. B. Raeume ohne Daten)
        return pd.Series(dtype=float, index=pd.DatetimeIndex([], tz=TZ))
    s.index = pd.to_datetime(s.index.astype(float), unit="s", utc=True).tz_convert(TZ)
    return s.sort_index()


def _wert_bei(s: pd.Series, t: pd.Timestamp) -> float:
    if s.empty:
        return float("nan")
    s = s[s.index <= t]
    return float(s.iloc[-1]) if len(s) else float("nan")


def tageswerte(vm: VMClient, start: str, end: str, step: int) -> pd.DataFrame:
    """Eine Zeile je lokalem Kalendertag im Fenster [start, end)."""
    s_loc = pd.Timestamp(start).tz_convert(TZ)
    e_loc = pd.Timestamp(end).tz_convert(TZ)
    jetzt = pd.Timestamp.now(tz=TZ)
    vor = (s_loc - pd.Timedelta(days=1)).tz_convert("UTC").strftime(_ISO)
    z = {k: _ser(vm, n, vor, end, 3600, "60d") for k, n in ZAEHLER.items()}
    at = _ser(vm, AT, start, end, step, "1h")
    raum_ist = {n: _ser(vm, ist + "_value", start, end, step, "2h") for n, ist, _ in RAEUME}
    raum_soll = {n: _ser(vm, soll + "_value", start, end, step, "60d") for n, _, soll in RAEUME}
    try:
        starts_n = _starts_per_day(vm, start, end)
    except Exception:  # noqa: BLE001
        starts_n = pd.Series(dtype=float)
    ph = phasen()

    rows = []
    tag = s_loc.normalize()
    while tag < e_loc:
        naechster = (tag.tz_localize(None) + pd.Timedelta(days=1)).tz_localize(TZ)  # DST-fest: lokale Mitternacht
        t1 = min(naechster, jetzt)
        r: dict = {"tag": tag, "laeuft": naechster > jetzt}
        hz = zuwachs(_wert_bei(z["hz"], tag), _wert_bei(z["hz"], t1))
        ww = zuwachs(_wert_bei(z["ww"], tag), _wert_bei(z["ww"], t1))
        st = zuwachs(_wert_bei(z["strom"], tag), _wert_bei(z["strom"], t1), jahreszaehler=True)
        r.update(hz=hz, ww=ww, strom=st, waerme=hz + ww, taz=taz(hz + ww, st))
        r["h_verd"] = zuwachs(_wert_bei(z["h_verd"], tag), _wert_bei(z["h_verd"], t1))
        a = at[(at.index >= tag) & (at.index < t1)]
        r["at"] = float(a.mean()) if len(a) else float("nan")
        key = tag.tz_localize(None)
        r["starts"] = float(starts_n.get(key, np.nan)) if not starts_n.empty else float("nan")
        for rm, _, _ in RAEUME:
            i, so = raum_ist[rm], raum_soll[rm]
            i = i[(i.index >= tag) & (i.index < t1)]
            so = so[(so.index >= tag) & (so.index < t1)]
            r[f"{rm}_ist"] = float(i.mean()) if len(i) else float("nan")
            r[f"{rm}_soll"] = float(so.mean()) if len(so) else float("nan")
        r["phase"], r["gemischt"] = phase_fuer_tag(tag, ph)
        rows.append(r)
        tag = naechster
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- Grafik
def _tag(d) -> str:
    return f"{WD_DE[d.weekday()]} {d.strftime('%d.%m.')}"


def _f(v, d=1, u=""):
    return "–" if v != v else f"{v:.{d}f}".replace(".", ",") + (f" {u}" if u else "")


def build_fig(df: pd.DataFrame, period: str, label: str) -> go.Figure:
    fig = make_subplots(rows=3, cols=1, row_heights=[0.46, 0.07, 0.47], vertical_spacing=0.07,
                        specs=[[{"type": "xy"}], [{"type": "xy"}], [{"type": "table"}]],
                        subplot_titles=("", "Verdichterstarts pro Tag", ""))
    fertig = df[~df["laeuft"]]
    ok = fertig[fertig["taz"] == fertig["taz"]]
    phasen_im_fenster = [p for p in dict.fromkeys(ok.loc[~ok["gemischt"], "phase"])]
    # Farben stabil ueber alle Fenster: Index der Phase in der Gesamtliste
    ph = phasen()
    alle = [ausgang_label(ph)] + [f"ab {d.strftime('%d.%m.')}: {t}" for d, t in ph]
    for p in phasen_im_fenster:
        sub = ok[(ok["phase"] == p) & (~ok["gemischt"])]
        col = FARBEN[alle.index(p) % len(FARBEN)] if p in alle else "#334155"
        fig.add_trace(go.Scatter(
            x=sub["at"], y=sub["taz"], mode="markers", name=p,
            marker={"color": col, "size": 9, "opacity": 0.85},
            customdata=np.stack([sub["tag"].map(_tag), sub["waerme"], sub["strom"],
                                 sub["starts"]], axis=-1),
            hovertemplate="%{customdata[0]}<br>Außen Ø %{x:.1f} °C<br>TAZ %{y:.2f}"
                          "<br>Wärme %{customdata[1]:.0f} kWh · Strom %{customdata[2]:.0f} kWh"
                          "<br>Starts %{customdata[3]}<extra></extra>"), row=1, col=1)
    gm = ok[ok["gemischt"]]
    if len(gm):
        fig.add_trace(go.Scatter(
            x=gm["at"], y=gm["taz"], mode="markers", name="Umstellungstag (gemischt)",
            marker={"color": "#9ca3af", "size": 9, "symbol": "x"},
            customdata=gm["tag"].map(_tag),
            hovertemplate="%{customdata} (Umstellung)<br>Außen Ø %{x:.1f} °C<br>TAZ %{y:.2f}<extra></extra>"),
            row=1, col=1)
    if ok.empty:
        fig.add_annotation(text="keine abgeschlossenen Tage mit Strom ≥ 1 kWh in diesem Fenster",
                           xref="x domain", yref="y domain", x=0.5, y=0.5, showarrow=False,
                           font={"color": "#a0aec0"}, row=1, col=1)
    fig.add_annotation(text="Tageswerte in ganzen kWh → TAZ an milden Tagen ±0,5 · "
                            "Fremdwärme (Sonne, Öfen) nicht erfasst",
                       xref="x domain", yref="y domain", x=0.99, y=0.02, xanchor="right",
                       showarrow=False, font={"color": "#718096", "size": 10}, row=1, col=1)
    # jeden Grad beschriften (Jahr: 2 °C); Gitterlinien auf die Spaltengrenzen (halbe
    # Schritte), damit die Gradzahl mittig in ihrer Spalte steht
    dt = 2 if period == "jahr" else 1
    fig.update_xaxes(title_text="Außentemperatur Ø Tag [°C] (220103)", row=1, col=1,
                     dtick=dt, tick0=0, showgrid=False, zeroline=False,
                     minor={"dtick": dt, "tick0": dt / 2, "showgrid": True,
                            "gridcolor": "#e2e8f0", "ticks": ""})
    fig.update_yaxes(title_text="Tagesarbeitszahl (Wärme/Strom)", rangemode="tozero", row=1, col=1)

    # Starts-Streifen (wie bisher)
    stv = df["starts"].fillna(-1)
    x = df["tag"].map(_tag) if period == "woche" else df["tag"].dt.strftime("%d.%m.")
    has = stv >= 0
    if has.any():
        fig.add_trace(go.Bar(
            x=x[has], y=[1.0] * int(has.sum()), marker_color=_takt_colors(stv[has]),
            text=[f"{v:.0f}" for v in stv[has]], textposition="inside", insidetextanchor="middle",
            textfont={"color": "white", "size": 12 if period != "jahr" else 8},
            customdata=stv[has].values, showlegend=False,
            hovertemplate="%{x}<br>%{customdata:.0f} Starts<extra></extra>"), row=2, col=1)
        if df["tag"].min().tz_convert("UTC").strftime(_ISO) < C.TAKT_NATIVE_START:
            fig.add_annotation(text="Starts vor 20.05. aus Verdichterfrequenz rekonstruiert (Untergrenze)",
                               xref="x2 domain", yref="y2 domain", x=0.5, y=1.6, showarrow=False,
                               font={"color": "#a0aec0", "size": 10})
    fig.update_yaxes(visible=False, range=[0, 1], row=2, col=1)
    if period == "jahr" and has.any():   # 365 Balken: nur jeden 14. Tag beschriften
        xs = list(x[has])
        fig.update_xaxes(tickmode="array", tickvals=xs[::14], ticktext=xs[::14], row=2, col=1)

    # Tabelle, neueste Tage oben
    t = df.iloc[::-1]
    ph_kurz = [("↯ " if g else "") + p.split(":")[0] for p, g in zip(t["phase"], t["gemischt"])]
    tag_txt = [_tag(d) + (" (läuft)" if lf else "") for d, lf in zip(t["tag"], t["laeuft"])]
    def raum(rm):
        return [f"{_f(ist - so, 1, 'K')} (Soll: {_f(so, 1)} Ist: {_f(ist, 1)})" if ist == ist and so == so
                else "–" for so, ist in zip(t[f"{rm}_soll"], t[f"{rm}_ist"])]
    fig.add_trace(go.Table(
        columnwidth=[80, 52, 55, 35, 40, 35, 40, 45] + [165] * len(RAEUME) + [75],
        header={"values": ["Tag", "Außen Ø", "Wärme HZ", "WW", "Strom", "TAZ", "Starts",
                           "Verd.-h"] + [f"{n} (Ist−Soll)" for n, _, _ in RAEUME] + ["Phase"],
                "fill_color": "#edf2f7", "align": "left", "font": {"size": 11}},
        cells={"values": [tag_txt, [_f(v, 1, "°C") for v in t["at"]],
                          [_f(v, 0) for v in t["hz"]], [_f(v, 0) for v in t["ww"]],
                          [_f(v, 0) for v in t["strom"]], [_f(v, 1) for v in t["taz"]],
                          [_f(v, 0) for v in t["starts"]], [_f(v, 0) for v in t["h_verd"]],
                          *[raum(n) for n, _, _ in RAEUME], ph_kurz],
               "align": "left", "font": {"size": 11}, "height": 22}), row=3, col=1)

    s_w, s_s = fertig["waerme"].sum(min_count=1), fertig["strom"].sum(min_count=1)
    zus = (f"Summe abgeschlossener Tage: Wärme {_f(s_w, 0, 'kWh')} · Strom {_f(s_s, 0, 'kWh')}"
           f" · Arbeitszahl {_f(s_w / s_s if s_s == s_s and s_s else float('nan'), 2)}")
    fig.update_layout(
        template="plotly_white", height=1250,
        title={"text": f"Wolf CHA-07 — Wirkung je Tag · {label}<br><sup>{zus} · "
                       "kWh-Werte: Zuwachs der Wolf-Zähler (Wärme 270059/270060, Strom S0 270164)</sup>",
               "x": 0.02, "y": 0.985, "yanchor": "top"},
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.0, "x": 0, "xanchor": "left",
                "title": {"text": "Tagesarbeitszahl je Einstellungsphase:", "side": "top"},
                "entrywidth": 0.5, "entrywidthmode": "fraction", "font": {"size": 11}},
        margin={"t": 190, "l": 60, "r": 30, "b": 20})
    return fig


# ---------------------------------------------------------------- Seiten
def generate(vm: VMClient, target_dir: str, plotlyjs: str | bool = True) -> dict:
    """Kalenderfenster je Periode rendern (wie neue_auswertung.generate, Praefix wirk_)."""
    os.makedirs(target_dir, exist_ok=True)
    now = datetime.now(timezone.utc)
    result: dict = {}
    for period in PERIODS:
        entries: list[tuple[str, str]] = []
        cur_has = True
        for k in range(DEPTH[period]):
            start, end, key, label = _cal_window(period, k, now)
            fname = f"wirk_{period}_{key}.html"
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
                fig = build_fig(tageswerte(vm, start, end, STEP[period]), period, label)
            except Exception as ex:  # noqa: BLE001
                print(f"  skip wirk {period:5s} {key}: {ex}", flush=True)
                continue
            fig.write_html(path, include_plotlyjs=plotlyjs, full_html=True,
                           config={"displaylogo": False,
                                   "modeBarButtonsToRemove": ["lasso2d", "select2d"]})
            print(f"  ok   wirk {period:5s} {key}", flush=True)
            entries.append((fname, label))
        if entries:
            result[period] = {"entries": entries,
                              "start": 0 if cur_has else (1 if len(entries) > 1 else 0)}
    return result


def main() -> None:
    import bundle
    ap = argparse.ArgumentParser(description="Wirkung je Tag CHA-07")
    ap.add_argument("--period", choices=PERIODS, help="nur laufendes Fenster dieser Periode")
    ap.add_argument("--out", default=C.OUTPUT_DIR)
    a = ap.parse_args()
    vm = VMClient(C.VM_URL)
    os.makedirs(a.out, exist_ok=True)
    if a.period:
        start, end, key, label = _cal_window(a.period, 0, datetime.now(timezone.utc))
        df = tageswerte(vm, start, end, STEP[a.period])
        out = os.path.join(a.out, f"wirk_{a.period}_{key}.html")
        build_fig(df, a.period, label).write_html(out, include_plotlyjs=True, full_html=True)
        print(df.drop(columns=["tag"]).assign(tag=df["tag"].dt.strftime("%d.%m.")).to_string())
        print(f"OK: {out}")
    else:
        pages = generate(vm, a.out, plotlyjs=True)
        bundle.write_paged_index(a.out, "wirk_index.html", "Wirkung je Tag", pages)
        print("OK: " + ", ".join(f"{p}:{len(v['entries'])}" for p, v in pages.items()))


if __name__ == "__main__":
    main()
