"""Neue Auswertungen (handlungsorientiert) — Wolf CHA-07.

Eine Grafik je Periode, die zwei Kern-Auswertungen kombiniert:

  1) Verdichter-Arbeit: Modulation (270010, %) + Leistungsaufnahme (270049, kW)
     -> "Tempomat": konstante 25-40 %-Linie = effizienter Dauerlauf; Welle/Zickzack
     = Heizkurve zu hoch oder Ventile gedrosselt.
  2) Temperaturen: Vorlauf (360011) vs. Aussentemperatur (270040) -> die reale
     Heizkurve im Betrieb (je flacher/niedriger der Vorlauf, desto effizienter).
  3) Verdichterstarts pro Tag (Tagesdelta 270025), Ampel nach CHA-07-Schwelle
     (<10 gruen / 10-30 gelb / >30 rot): Verschleiss-/Taktungs-Warnung.

Lauf:   python neue_auswertung.py --period tag [--end 2026-06-30T00:00:00Z]
        -> output/neu_<period>.html  (offline, eine Datei)

Hinweis Datenlage: 270025 (Starts) liegt nativ erst ab ~20.05.2026 vor (Winter nur
stuendlich gebackfillt, keine Zaehler-Historie). Fuer die Heizsaison davor werden
die Starts aus der Verdichterfrequenz (270048) rekonstruiert (takt_rekonstruktion)
-- im Stundenraster eine Untergrenze; ein Hinweis wird im Diagramm eingeblendet.
"""
from __future__ import annotations

import argparse
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

import config as C
from takt_rekonstruktion import starts_per_day_freq
from vm_client import VMClient

PERIOD_DAYS = {"tag": 1, "woche": 7, "monat": 30, "jahr": 365}
# Step je Periode: feiner Verlauf am Tag, vergroebert fuer lange Fenster.
STEP_BY_PERIOD = {"tag": 600, "woche": 1800, "monat": 3600, "jahr": 10800}
# Blaetter-Tiefe je Periode (max. Kalenderfenster zurueck). Leere Fenster (vor
# Datenbeginn / kein Betrieb) werden uebersprungen -> Tiefe begrenzt sich selbst.
DEPTH = {"tag": 21, "woche": 12, "monat": 12, "jahr": 3}
MONTHS_DE = ["", "Januar", "Februar", "März", "April", "Mai", "Juni", "Juli",
             "August", "September", "Oktober", "November", "Dezember"]
WD_DE = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]

TZ = ZoneInfo("Europe/Berlin")   # VM speichert UTC; Charts zeigen lokale Uhrzeit
COL_MOD = "#2b6cb0"     # Modulation [%]
COL_LEIST = "#e11d48"   # Leistungsaufnahme [kW] (Nebenachse) - kraeftiges Rot, gut sichtbar
COL_VL = "#dd6b20"      # Vorlauftemperatur [°C]
COL_AT = "#718096"      # Aussentemperatur [°C] (gepunktet)
_ISO = "%Y-%m-%dT%H:%M:%SZ"


def _to_local(s: pd.Series) -> pd.Series:
    """UTC-Zeitstempel auf lokale Wanduhrzeit (Europe/Berlin) bringen und tz-frei
    machen, damit Plotly die reale Uhrzeit 1:1 anzeigt (im Sommer +2 h/CEST,
    im Winter +1 h/CET). Sonst erscheint z. B. ein Start um 14:00 als 12:00.

    Herbst-Zeitumstellung: die Wanduhrzeit 02:00-02:59 kommt zweimal vor. Doppelte
    Labels lassen concat/reindex scheitern (hyst-Fenster 25.10.2026 fielen aus) ->
    bei Dubletten gilt der spaetere Wert (CET). Verlust: max. 1 h pro Jahr (CEST-Teil).
    """
    if s.empty:
        return s
    out = s.tz_convert(TZ).tz_localize(None)
    return out[~out.index.duplicated(keep="last")]


def _safe_mean(s: pd.Series, thr: float = 0.0):
    v = s[s > thr]
    return v.mean() if len(v) else float("nan")


def _window(period: str, end: str | None) -> tuple[str, str]:
    end_dt = (datetime.strptime(end, _ISO).replace(tzinfo=timezone.utc)
              if end else datetime.now(timezone.utc))
    start_dt = end_dt - timedelta(days=PERIOD_DAYS[period])
    return start_dt.strftime(_ISO), end_dt.strftime(_ISO)


def _line(vm: VMClient, key: str, start: str, end: str, step: int,
          lookback: str | None = None) -> pd.Series:
    d = vm.series(C.M[key], start, end, step, lookback or C.LOOKBACK)
    s = pd.Series(d, dtype=float)
    if s.empty:
        return s
    s.index = pd.to_datetime(s.index.astype(float), unit="s", utc=True)
    return s.sort_index()


def _to_grid_zero(s: pd.Series, start: str, end: str, step: int) -> pd.Series:
    """Operative Kurve auf ein lueckenloses Raster legen und Pausen als 0 zeichnen.

    Modulation/Leistung liefert series() nur waehrend Betrieb (+15m Lookback-
    Nachlauf); laengere Stillstaende fehlen als Rasterpunkte. Statt die Luecke zu
    ueberbruecken (alter Wert schwebt weiter) setzen wir sie explizit auf 0 -> die
    Kurve faellt sichtbar auf 0 und startet nach der Pause neu, sodass die Pausen
    zwischen den Takten klar erkennbar werden. Das Raster fluchtet mit VMs eigenem
    Step-Raster (absolute Epoch-Vielfache von `step`), damit der Reindex trifft.
    """
    if s.empty:
        return s
    s0 = int(datetime.strptime(start, _ISO).replace(tzinfo=timezone.utc).timestamp())
    e0 = int(datetime.strptime(end, _ISO).replace(tzinfo=timezone.utc).timestamp())
    grid = pd.to_datetime(range((s0 // step) * step, e0 + 1, step), unit="s", utc=True)
    return s.reindex(grid).fillna(0.0)


def _starts_per_day(vm: VMClient, start: str, end: str) -> pd.Series:
    """Starts/Tag: native Zaehler-Delta (270025), Luecken aus Frequenz rekonstruiert.

    Native Werte gibt es erst ab ~20.05.2026; davor liefert die Rekonstruktion aus
    270048 die Balken. Tagesgrenzen sind lokal (Europe/Berlin); Index = lokaler
    Tagesanfang (tz-naiv), damit die Balken den realen Kalendertagen entsprechen.
    """
    native = native_starts_per_day(vm, start, end)
    rek = starts_per_day_freq(vm, start, end, tz=TZ)   # ebenfalls Lokal-Tage (naiv)
    if rek.empty:
        return native
    if native.empty:
        return rek.astype(float)
    # native Zaehler haben Vorrang; combine_first bildet den Vereinigungs-Index
    # (native reicht durch den 1-Tag-Vorlauf ggf. einen Tag vor rek) robust ab.
    return native.combine_first(rek.astype(float)).sort_index()


def native_starts_per_day(vm: VMClient, start: str, end: str) -> pd.Series:
    """Verdichterstarts je lokalem Kalendertag aus dem nativen Zaehler 270025.

    Index = lokaler Tagesanfang (tz-naiv). Leer, wenn der Zaehler im Fenster fehlt
    (vor ~20.05.2026). Zaehlt alle Starts (Heizen + WW + Abtauen, falls der Regler
    die mitzaehlt).
    """
    metric = C.M["starts"]
    # Zaehlerstand je Lokal-Tag: 15-min-Raster (last_over_time fuellt den kumulativen
    # Zaehler robust), Index -> lokale Zeit, Tagesletzter, Delta = Starts des Tages.
    # Ein lokaler Tag Vorlauf, damit das erste Tagesdelta bestimmbar ist.
    s_local = datetime.strptime(start, _ISO).replace(tzinfo=timezone.utc).astimezone(TZ)
    s_q = (s_local - timedelta(days=1)).astimezone(timezone.utc).strftime(_ISO)
    native = pd.Series(dtype=float)
    d = vm.series(metric, s_q, end, 900, "30d")   # nur bei Aenderung gemeldet
    if d:
        cum = pd.Series(d, dtype=float)
        cum.index = (pd.to_datetime(cum.index.astype(float), unit="s", utc=True)
                     .tz_convert(TZ).tz_localize(None))
        daily = cum.sort_index().resample("D").last()   # Zaehlerstand am Lokal-Tagesende
        delta = daily.diff().dropna()
        delta = delta[delta >= 0]                 # Reset-/Backfill-Sprung kappen
        native = delta                            # Index = Lokal-Tag 00:00 (naiv)
    return native


def _takt_colors(vals) -> list[str]:
    g, k = C.TAKT_STARTS_TAG_GUT, C.TAKT_STARTS_TAG_KRIT
    return ["#38a169" if v < g else "#dd6b20" if v <= k else "#e53e3e" for v in vals]


def _heat_mask(df: pd.DataFrame) -> pd.Series:
    """Heizbetrieb-Maske: Verdichter an, AT <= HK_AT_MAX, keine WW-Ladung.

    WW-Ladung = WP-Austritt 270006 > HK_WW_KESSEL_MIN (Cockpit-Heuristik). Eine
    Spreizung 360011-270009 taugt dafuer NICHT: 360011 liegt hinter dem Trennspeicher
    (Konfig 11), die Differenz ist im Heizbetrieb negativ. Gemessen 20.10.-03.11.2026:
    alter Filter liess 5 von 304 Heizpunkten durch, dieser 250 (54 WW-Punkte raus).
    Fehlender Kesselwert (NaN) -> Punkt verworfen.
    """
    on = (df["leist"] > C.MIN_EL_KW) & (df["heiz"] > C.MIN_HEAT_KW)
    return on & (df["zuluft"] <= C.HK_AT_MAX) & (df["kessel"] <= C.HK_WW_KESSEL_MIN)


def _heating_points(vm: VMClient, start: str, end: str, step: int) -> pd.DataFrame:
    """Betriebspunkte im reinen Heizbetrieb: DataFrame mit at (Aussentemp) + vl.

    Verdichter laeuft (leistungs-/waermebasiert), AT <= HK_AT_MAX und keine
    WW-Ladung (WP-Austritt 270006 <= HK_WW_KESSEL_MIN, siehe _heat_mask). Leer im Sommer.
    """
    cols = {"vorlauf": C.M["vorlauf"], "kessel": C.M["kessel"],
            "zuluft": C.M["zuluft"], "heiz": C.M["heiz"], "leist": C.M["leist"]}
    data = {n: vm.series(m, start, end, step, C.LOOKBACK) for n, m in cols.items()}
    df = pd.DataFrame(data)
    if df.empty:
        return pd.DataFrame(columns=["at", "vl"])
    w = df[_heat_mask(df)].dropna(subset=["vorlauf", "zuluft"])
    return pd.DataFrame({"at": w["zuluft"].to_numpy(), "vl": w["vorlauf"].to_numpy()})


def _heizkurve(at, s: float):
    """Vorlauf-Sollkurve T_V = T_soll + N + S*(T_soll - T_A)^0.8 (nur T_A<T_soll)."""
    base = np.maximum(C.HK_T_SOLL - np.asarray(at, dtype=float), 0.0)
    return C.HK_T_SOLL + C.HK_NIVEAU + s * base ** 0.8


def _fit_line(at, vl, min_n: int = 12, min_span: float = 3.0):
    """Lineare Ist-Kennlinie VL = a + b*AT ueber die Heizpunkte (numpy-OLS, kein scipy).

    Gibt (x, y, b, r2) fuer die Fit-Linie zurueck oder None, wenn zu wenige Punkte
    oder zu geringe AT-Spreizung fuer eine belastbare Steigung vorliegen.
    """
    at = np.asarray(at, dtype=float)
    vl = np.asarray(vl, dtype=float)
    if len(at) < min_n or np.ptp(at) < min_span:
        return None
    b, a = np.polyfit(at, vl, 1)
    pred = a + b * at
    ss_tot = float(np.sum((vl - vl.mean()) ** 2))
    r2 = 1.0 - float(np.sum((vl - pred) ** 2)) / ss_tot if ss_tot > 0 else float("nan")
    xf = np.array([at.min(), at.max()])
    return xf, a + b * xf, float(b), r2


def build_neu_fig(vm: VMClient, period: str, start: str, end: str) -> go.Figure:
    step = STEP_BY_PERIOD[period]
    # Verdichter-Arbeit: Pausen als 0 zeichnen (Kurve faellt sichtbar auf 0);
    # Zeitachsen auf lokale Uhrzeit (Europe/Berlin) umstellen -> reale Uhrzeit im Chart.
    # EVENT_LOOKBACK: Werte kommen nur bei Aenderung, Stopp wird als 0 gemeldet.
    mod = _to_local(_to_grid_zero(_line(vm, "mod", start, end, step, C.EVENT_LOOKBACK),
                                  start, end, step))
    leist = _to_local(_to_grid_zero(_line(vm, "leist", start, end, step, C.EVENT_LOOKBACK),
                                    start, end, step))
    starts = _starts_per_day(vm, start, end)
    hk = _heating_points(vm, start, end, min(step, 1800))   # Vorlauf ueber Aussentemp (Heizbetrieb)

    g, k = C.TAKT_STARTS_TAG_GUT, C.TAKT_STARTS_TAG_KRIT
    fig = make_subplots(
        rows=3, cols=1, vertical_spacing=0.09, row_heights=[0.47, 0.09, 0.44],
        specs=[[{"secondary_y": True}], [{"secondary_y": False}], [{"secondary_y": False}]],
        subplot_titles=("Verdichter-Arbeit — Modulation & Leistungsaufnahme",
                        "Verdichterstarts pro Tag",
                        "Heizkurve — Vorlauf über Außentemp (Steilheit S)"))

    # Row 1: Modulation (%) + Leistungsaufnahme (kW, Nebenachse)
    fig.add_trace(go.Scatter(
        x=mod.index, y=mod, mode="lines", connectgaps=False,
        line={"color": COL_MOD, "width": 2}, name="Modulation [%]",
        hovertemplate="%{x|%d.%m. %H:%M}<br>Modulation %{y:.0f} %<extra></extra>"),
        row=1, col=1)
    fig.add_trace(go.Scatter(
        x=leist.index, y=leist, mode="lines", connectgaps=False,
        line={"color": COL_LEIST, "width": 2.2},
        fill="tozeroy", fillcolor="rgba(225,29,72,0.12)",  # Läufe als Fläche sichtbar
        name="Leistungsaufnahme [kW]",
        hovertemplate="%{x|%d.%m. %H:%M}<br>Strom %{y:.2f} kW<extra></extra>"),
        row=1, col=1, secondary_y=True)
    # Effizientes Modulationsband 25-40 % (sanfter Dauerlauf) markieren
    fig.add_hrect(y0=25, y1=40, line_width=0, fillcolor="rgba(56,161,105,0.10)",
                  row=1, col=1)

    # Row 2: Starts/Tag als kompakter Ampel-Streifen (gleich hohe Balken, ohne Skala;
    # Farbe = Bewertung nach CHA-07-Schwelle, Anzahl im Balken eingetragen).
    if not starts.empty:
        x = starts.index.strftime("%a %d.%m." if period in ("tag", "woche") else "%d.%m.")
        fig.add_trace(go.Bar(
            x=x, y=[1.0] * len(starts), marker_color=_takt_colors(starts),
            text=[f"{v:.0f}" for v in starts], textposition="inside",
            insidetextanchor="middle", textfont={"color": "white", "size": 13},
            customdata=starts.values, name="Starts/Tag", showlegend=False,
            hovertemplate="%{x}<br>%{customdata:.0f} Starts<extra></extra>"), row=2, col=1)
        # Farb-Legende in die gemeinsame Legende unten (statt in den Titel):
        # grün <g · gelb g–k · rot >k. Nur Legendeneintraege (keine Datenpunkte).
        for nm, colr in ((f"Starts &lt;{g} (gut)", "#38a169"),
                         (f"{g}–{k} (grenzwertig)", "#dd6b20"),
                         (f"&gt;{k} (kritisch)", "#e53e3e")):
            fig.add_trace(go.Scatter(
                x=[None], y=[None], mode="markers",
                marker={"color": colr, "size": 11, "symbol": "square"},
                name=nm, showlegend=True), row=1, col=1)
        if start < C.TAKT_NATIVE_START:
            # Fenster reicht vor den nativen Zaehler-Beginn -> Starts rekonstruiert
            fig.add_annotation(text="Starts vor 20.05. aus Verdichterfrequenz "
                                    "rekonstruiert (Stundenraster → Untergrenze)",
                               xref="x domain", yref="y domain", x=0.5, y=1.18,
                               showarrow=False, font={"color": "#a0aec0", "size": 11},
                               row=2, col=1)
    else:
        fig.add_annotation(text="keine Betriebsdaten in diesem Fenster",
                           xref="x domain", yref="y domain", x=0.5, y=0.5,
                           showarrow=False, font={"color": "#a0aec0"}, row=2, col=1)

    # Row 3: Heizkurve — Vorlauf (y) ueber Aussentemp (x) mit Effizienz-Baendern nach
    # Steilheit (gruen S<=0.4 / orange <=0.8 / rot >0.8) + reale Betriebspunkte.
    AT_LO, AT_HI, Y_LO, Y_HI = -15.0, 15.0, 16.0, 42.0
    xg = np.linspace(AT_LO, AT_HI, 61)
    y_grn, y_org = _heizkurve(xg, C.HK_S_GRUEN), _heizkurve(xg, C.HK_S_ORANGE)

    def _band(y_lo, y_hi, fill, line, name):
        # unsichtbare Unterkante, dann Oberkante mit Fuellung dazwischen
        fig.add_trace(go.Scatter(x=xg, y=y_lo, mode="lines", line={"width": 0},
                                 hoverinfo="skip", showlegend=False), row=3, col=1)
        fig.add_trace(go.Scatter(x=xg, y=y_hi, mode="lines", fill="tonexty",
                                 fillcolor=fill, line=line, name=name, hoverinfo="skip",
                                 showlegend=False), row=3, col=1)

    _band(np.full_like(xg, Y_LO), y_grn, "rgba(56,161,105,0.13)",
          {"color": "#38a169", "width": 1.5}, "gut S≤0.4")
    _band(y_grn, y_org, "rgba(221,107,32,0.12)",
          {"color": "#dd6b20", "width": 1.5}, "moderat S≤0.8")
    _band(y_org, np.full_like(xg, Y_HI), "rgba(229,62,62,0.12)",
          {"width": 0}, "ineffizient S>0.8")

    # Band-Beschriftung direkt im Diagramm (kalte Seite), statt Legende
    for txt, yv, col in ((f"gut · S≤{C.HK_S_GRUEN:g}", _heizkurve(-12, C.HK_S_GRUEN) - 2.5, "#2f855a"),
                         (f"moderat · S≤{C.HK_S_ORANGE:g}", (_heizkurve(-12, C.HK_S_GRUEN) + _heizkurve(-12, C.HK_S_ORANGE)) / 2, "#c05621"),
                         (f"ineffizient · S>{C.HK_S_ORANGE:g}", _heizkurve(-12, C.HK_S_ORANGE) + 3.0, "#c53030")):
        fig.add_annotation(x=-12, y=yv, text=txt, showarrow=False, xanchor="left",
                           font={"color": col, "size": 11}, row=3, col=1)

    if not hk.empty:
        fig.add_trace(go.Scatter(
            x=hk["at"], y=hk["vl"], mode="markers",
            marker={"color": "#1a202c", "size": 5, "opacity": 0.45},
            name="Heizbetrieb (Vorlauf-Ist)",
            hovertemplate="Außen %{x:.1f} °C<br>Vorlauf %{y:.1f} °C<extra></extra>"),
            row=3, col=1)
        # gefittete Ist-Kennlinie (lineare Regression) ueber die Betriebspunkte.
        # Bei schwachem R2 (z. B. Backfill-Stundenraster Jan-Apr: Vorlauf-Takte
        # verwaschen) wird sie gestrichelt/grau + Vorbehalt gezeichnet statt als
        # belastbar. Native Feinaufloesung (ab ~20.05.) ergibt einen echten Trend.
        fit = _fit_line(hk["at"], hk["vl"])
        if fit is not None:
            xf, yf, b, r2 = fit
            robust = r2 >= 0.15
            col = "#1a56db" if robust else "#a0aec0"
            fig.add_trace(go.Scatter(
                x=xf, y=yf, mode="lines",
                line={"color": col, "width": 3, "dash": "solid" if robust else "dash"},
                name="Ist-Kennlinie (Fit)",
                hovertemplate="Ist-Kennlinie<extra></extra>"), row=3, col=1)
            note = (f"Ist-Kennlinie: Steigung {b:.2f} K/K · R²={r2:.2f}" if robust
                    else f"Ist-Kennlinie wenig belastbar (R²={r2:.2f}, Backfill-Stundenraster)")
            fig.add_annotation(
                xref="x domain", yref="y domain", x=0.98, y=0.06, xanchor="right",
                text=note, showarrow=False, font={"color": col, "size": 11}, row=3, col=1)
    else:
        fig.add_annotation(text="kein Heizbetrieb in diesem Fenster "
                                "(Sommer: nur Warmwasser)",
                           xref="x domain", yref="y domain", x=0.5, y=0.12,
                           showarrow=False, font={"color": "#a0aec0", "size": 11},
                           row=3, col=1)

    # secondary_y=False zwingend, sonst schlaegt range=[0,100] auch auf die kW-Achse
    # durch -> Leistungskurve (0-3 kW) unsichtbar am Boden einer 0-100-Achse.
    fig.update_yaxes(title_text="Modulation [%]", range=[0, 100], row=1, col=1,
                     secondary_y=False)
    fig.update_yaxes(title_text="kW", rangemode="tozero", row=1, col=1, secondary_y=True)
    # Starts-Streifen: keine Skala, gleich hohe Balken
    fig.update_yaxes(visible=False, range=[0, 1], row=2, col=1)
    fig.update_yaxes(title_text="Vorlauf [°C]", range=[Y_LO, Y_HI], row=3, col=1)
    fig.update_xaxes(title_text="Außentemperatur [°C]", range=[AT_LO, AT_HI], row=3, col=1)

    mod_avg, leist_avg = _safe_mean(mod, 0.0), _safe_mean(leist, 0.1)
    mod_s = f"{mod_avg:.0f} %" if mod_avg == mod_avg else "—"
    leist_s = f"{leist_avg:.2f} kW" if leist_avg == leist_avg else "—"
    fig.update_layout(
        template="plotly_white",
        title={"text": f"Wolf CHA-07 — Betrieb & Effizienz {period.capitalize()}"
                       f"<br><sup>{start[:10]} bis {end[:10]} · "
                       f"Modulation Ø {mod_s} · Leistung Ø {leist_s} (jeweils im Lauf)</sup>",
               "x": 0.02, "y": 0.975, "yanchor": "top"},
        # Legende tiefer, damit sie nicht die Außentemperatur-Achsenbeschriftung
        # (Zeile 3) überlagert; dafür mehr Fuß-Rand.
        legend={"orientation": "h", "yanchor": "top", "y": -0.12,
                "xanchor": "left", "x": 0, "font": {"size": 11}},
        hovermode="closest", margin={"l": 75, "r": 35, "t": 120, "b": 120},
        font={"family": "Inter, Segoe UI, sans-serif", "size": 13},
        plot_bgcolor="white", paper_bgcolor="white", height=940)
    fig.update_xaxes(showgrid=True, gridcolor="rgba(0,0,0,0.06)")
    fig.update_yaxes(showgrid=True, gridcolor="rgba(0,0,0,0.06)")
    for ann in fig.layout.annotations:
        if ann.font.size is None:
            ann.font.size = 13
    return fig


def _cal_window(period: str, k: int, now: datetime) -> tuple[str, str, str, str]:
    """k-tes Kalenderfenster vor jetzt -> (start_iso, end_iso, key, label).

    key = stabiler absoluter Dateiname-Bestandteil (z. B. '2026-06'), label =
    Anzeigetext. end wird auf `now` gekappt (laufendes Fenster reicht bis jetzt).
    Kalendergrenzen liegen auf **lokaler** Zeit (Europe/Berlin) -> ein Tag laeuft
    von lokaler Mitternacht zu lokaler Mitternacht; Ausgabe als UTC-ISO fuer VM.
    """
    now = now.astimezone(TZ)                       # lokale Kalendergrenzen
    if period == "tag":
        d = now.date() - timedelta(days=k)
        s = datetime(d.year, d.month, d.day, tzinfo=TZ)
        e = s + timedelta(days=1)
        key = d.strftime("%Y-%m-%d")
        label = f"{WD_DE[d.weekday()]} {d.strftime('%d.%m.%Y')}"
    elif period == "woche":
        monday = now.date() - timedelta(days=now.weekday()) - timedelta(weeks=k)
        s = datetime(monday.year, monday.month, monday.day, tzinfo=TZ)
        e = s + timedelta(days=7)
        iso = monday.isocalendar()
        sun = monday + timedelta(days=6)
        key = f"{iso[0]}-W{iso[1]:02d}"
        label = f"KW {iso[1]:02d} · {monday.strftime('%d.%m.')}–{sun.strftime('%d.%m.%Y')}"
    elif period == "monat":
        y, m = now.year, now.month - k
        while m < 1:
            m += 12
            y -= 1
        s = datetime(y, m, 1, tzinfo=TZ)
        ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
        e = datetime(ny, nm, 1, tzinfo=TZ)
        key = f"{y}-{m:02d}"
        label = f"{MONTHS_DE[m]} {y}"
    else:  # jahr
        y = now.year - k
        s = datetime(y, 1, 1, tzinfo=TZ)
        e = datetime(y + 1, 1, 1, tzinfo=TZ)
        key = str(y)
        label = str(y)
    if e > now:
        e = now
    if k == 0:
        label += " · aktuell"
    return (s.astimezone(timezone.utc).strftime(_ISO),
            e.astimezone(timezone.utc).strftime(_ISO), key, label)


def _has_data(vm: VMClient, start: str, end: str) -> bool:
    """Billige Vorabpruefung: gab es im Fenster ueberhaupt WP-Betrieb?

    count_over_time der Leistungsaufnahme > 0 -> Verdichter lief. So werden leere
    Vergangenheitsfenster (vor Datenbeginn / kein Betrieb) gar nicht erst gerendert.
    """
    s = datetime.strptime(start, _ISO).replace(tzinfo=timezone.utc)
    e = datetime.strptime(end, _ISO).replace(tzinfo=timezone.utc)
    dur = max(1, int((e - s).total_seconds()))
    expr = f'count_over_time({{__name__="{C.M["leist"]}"}}[{dur}s])'
    try:
        return bool(vm.instant(expr, at=end))
    except Exception:  # noqa: BLE001
        return True  # im Zweifel rendern


def generate(vm: VMClient, target_dir: str,
             plotlyjs: str | bool = True) -> dict[str, list[tuple[str, str]]]:
    """Kalenderfenster je Periode rendern (blätterbar).

    Pro Periode werden bis DEPTH Kalenderfenster gebaut: k=0 (laufend) immer neu,
    abgeschlossene Fenster nur wenn die Datei fehlt (unveraenderlich -> gecacht).
    Dateiname `neu_<period>_<key>.html` (key absolut, driftet nicht bei Kalender-
    wechsel). Rueckgabe: {period: {"entries": [(dateiname, label), ...], "start": i}}
    — start = Index des neuesten Fensters mit Betrieb (das laufende wird uebersprungen,
    wenn es noch leer ist, z. B. Monatsanfang im Sommer -> Ansicht startet nicht leer).
    """
    os.makedirs(target_dir, exist_ok=True)
    now = datetime.now(timezone.utc)
    result: dict[str, dict] = {}
    for period in PERIOD_DAYS:
        entries: list[tuple[str, str]] = []
        cur_has = True                                # hat das laufende Fenster Betrieb?
        for k in range(DEPTH[period]):
            start, end, key, label = _cal_window(period, k, now)
            fname = f"neu_{period}_{key}.html"
            path = os.path.join(target_dir, fname)
            if k > 0 and os.path.exists(path):
                entries.append((fname, label))       # abgeschlossen -> gecacht
                continue
            has = _has_data(vm, start, end)
            if k == 0:
                cur_has = has
            elif not has:
                continue                              # leeres Fenster -> ueberspringen
            try:
                fig = build_neu_fig(vm, period, start, end)
            except Exception as ex:  # noqa: BLE001
                print(f"  skip neu {period:5s} {key}: {ex}", flush=True)
                continue
            fig.write_html(path, include_plotlyjs=plotlyjs, full_html=True,
                           config={"displaylogo": False,
                                   "modeBarButtonsToRemove": ["lasso2d", "select2d"]})
            print(f"  ok   neu {period:5s} {key}", flush=True)
            entries.append((fname, label))
        if entries:
            start_idx = 0 if cur_has else (1 if len(entries) > 1 else 0)
            result[period] = {"entries": entries, "start": start_idx}
    # verwaiste Einzeldateien der alten (ungeblätterten) Struktur entfernen
    for p in PERIOD_DAYS:
        old = os.path.join(target_dir, f"neu_{p}.html")
        if os.path.exists(old):
            try:
                os.remove(old)
            except OSError:
                pass
    return result


def main() -> None:
    import bundle  # lokal, um Zyklus zu vermeiden
    ap = argparse.ArgumentParser(description="Neue Auswertungen CHA-07 (Modulation + Taktung)")
    ap.add_argument("--period", choices=list(PERIOD_DAYS), help="nur laufendes Fenster dieser Periode")
    args = ap.parse_args()

    os.makedirs(C.OUTPUT_DIR, exist_ok=True)
    vm = VMClient(C.VM_URL)
    if args.period:
        start, end, key, _ = _cal_window(args.period, 0, datetime.now(timezone.utc))
        fig = build_neu_fig(vm, args.period, start, end)
        out = os.path.join(C.OUTPUT_DIR, f"neu_{args.period}_{key}.html")
        fig.write_html(out, include_plotlyjs=True, full_html=True,
                       config={"displaylogo": False})
        print(f"OK: {out}")
    else:
        pages = generate(vm, C.OUTPUT_DIR, plotlyjs=True)
        bundle.write_paged_index(C.OUTPUT_DIR, "neu_index.html", "Betrieb & Effizienz", pages)
        print("OK: paged " + ", ".join(f"{p}:{len(v['entries'])}@{v['start']}"
                                        for p, v in pages.items()))


if __name__ == "__main__":
    main()
