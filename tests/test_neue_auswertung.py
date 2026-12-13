"""Tests fuer die reinen Helfer der neuen (blaetterbaren) Auswertung."""
import json
import re
from datetime import datetime, timezone

import pandas as pd

import bundle
import neue_auswertung as N


def test_cal_window_keys_and_labels():
    now = datetime(2026, 7, 1, 10, 30, tzinfo=timezone.utc)
    # Monat: k=1 -> voller Juni, absoluter Key, deutscher Label.
    # Grenzen liegen auf lokaler Mitternacht (Europe/Berlin, Juni = CEST +2)
    # -> als UTC 2 h vorverlegt.
    s, e, key, label = N._cal_window("monat", 1, now)
    assert key == "2026-06"
    assert s == "2026-05-31T22:00:00Z" and e == "2026-06-30T22:00:00Z"
    assert label == "Juni 2026"
    # laufendes Fenster wird auf now gekappt + als "aktuell" markiert
    s0, e0, key0, label0 = N._cal_window("monat", 0, now)
    assert key0 == "2026-07" and e0 == "2026-07-01T10:30:00Z"
    assert "aktuell" in label0
    # Tag/Woche/Jahr-Keys
    assert N._cal_window("tag", 1, now)[2] == "2026-06-30"
    assert N._cal_window("woche", 0, now)[2].startswith("2026-W")
    assert N._cal_window("jahr", 1, now)[2] == "2025"


def test_to_grid_zero_fills_pauses_and_keeps_runs():
    step = 3600
    start, end = "2026-06-01T00:00:00Z", "2026-06-01T06:00:00Z"
    s0 = int(datetime(2026, 6, 1, tzinfo=timezone.utc).timestamp())
    # zwei Laufpunkte auf dem Step-Raster (00:00, 02:00), Rest Pause
    idx = pd.to_datetime([s0, s0 + 2 * step], unit="s", utc=True)
    s = pd.Series([1.5, 2.0], index=idx)
    g = N._to_grid_zero(s, start, end, step)
    assert (g > 0).sum() == 2                 # Laufpunkte erhalten
    assert g.loc[idx[0]] == 1.5 and g.loc[idx[1]] == 2.0
    assert (g == 0).sum() == len(g) - 2       # Pausen als 0
    assert len(g) >= 6                         # lueckenloses Raster


def test_to_grid_zero_empty_is_noop():
    assert N._to_grid_zero(pd.Series(dtype=float),
                           "2026-06-01T00:00:00Z", "2026-06-02T00:00:00Z", 3600).empty


def test_write_paged_index(tmp_path):
    pages = {
        "monat": {"entries": [("neu_monat_2026-07.html", "Juli 2026 · aktuell"),
                              ("neu_monat_2026-06.html", "Juni 2026")], "start": 1},
        "tag": {"entries": [("neu_tag_2026-06-30.html", "Di 30.06.2026")], "start": 0},
    }
    out = bundle.write_paged_index(str(tmp_path), "neu_index.html", "Neue Auswertung", pages,
                                   version="123")
    html = open(out, encoding="utf-8").read()
    # Wrapper ist statisch (HA cacht /local/ 31 Tage): keine Daten in der HTML
    assert "neu_monat_2026-06.html" not in html
    assert "neu_index_data.json" in html and 'cache: "no-store"' in html
    data = json.load(open(tmp_path / "neu_index_data.json", encoding="utf-8"))
    assert data["version"] == "123"
    assert re.fullmatch(r"\d\d\.\d\d\. \d\d:\d\d", data["stand"])   # Erzeugungszeit lokal
    assert 'id="stand"' in html and "setInterval" in html  # Anzeige + Nachladen
    assert data["default"] == "monat"                     # Default-Periode
    assert data["periods"] == ["tag", "monat"]            # nur Perioden mit entries
    assert data["pages"]["monat"]["start"] == 1           # Start-Index
    assert data["pages"]["monat"]["files"][1] == "neu_monat_2026-06.html"
    # zweiter Lauf mit gleichen Daten -> identische HTML (nie veraltet im Cache)
    out2 = bundle.write_paged_index(str(tmp_path), "neu_index.html", "Neue Auswertung", pages)
    assert open(out2, encoding="utf-8").read() == html


def test_write_paged_index_skips_empty_and_returns_none():
    assert bundle.write_paged_index("/tmp", "x.html", "t", {}) is None


def test_heat_mask_excludes_ww_not_negative_hk_spread():
    # Trennspeicher: Heizkreis-Vorlauf 360011 liegt unter dem WP-Ruecklauf -> darf
    # Heizpunkte NICHT verwerfen; WW-Ladung (WP-Austritt > 42 °C) schon.
    df = pd.DataFrame({
        "leist":  [0.8, 0.8, 0.8, 0.0, 0.8, 0.8],
        "heiz":   [3.0, 3.0, 3.0, 0.0, 3.0, 3.0],
        "zuluft": [7.0, 7.0, 7.0, 7.0, 16.0, 7.0],
        "vorlauf": [25.0, 23.0, 25.0, 25.0, 25.0, 25.0],
        "kessel": [31.0, 60.0, float("nan"), 31.0, 31.0, 42.0],
    })
    m = N._heat_mask(df)
    # 0 Heizen (trotz VL<RL) · 1 WW · 2 Kessel fehlt · 3 Verdichter aus · 4 AT>14 · 5 Grenze 42 zaehlt
    assert m.tolist() == [True, False, False, False, False, True]


def test_to_local_dst_end_has_unique_labels():
    # 25.10.2026: 00:30Z und 01:30Z sind beide 02:30 Wanduhrzeit (CEST bzw. CET)
    idx = pd.to_datetime(["2026-10-25T00:00Z", "2026-10-25T00:30Z", "2026-10-25T01:30Z",
                          "2026-10-25T02:00Z"], utc=True)
    s = N._to_local(pd.Series([1.0, 2.0, 3.0, 4.0], index=idx))
    assert s.index.is_unique
    assert s.loc[pd.Timestamp("2026-10-25 02:30")] == 3.0   # spaeterer (CET) Wert gilt
    assert len(s) == 3


def test_line_reicht_event_lookback_an_vm_durch():
    """Frequenz/Modulation werden nur bei Aenderung gemeldet -> _line muss das
    lange Fuellfenster (EVENT_LOOKBACK) an last_over_time weitergeben."""
    import config as C
    from neue_auswertung import _line

    class FakeVM:
        def __init__(self):
            self.lb = []

        def series(self, metric, start, end, step, lookback):
            self.lb.append(lookback)
            return {1794000000.0: 25.0}

    vm = FakeVM()
    _line(vm, "freq", "2026-11-06T00:00:00Z", "2026-11-06T01:00:00Z", 60)
    _line(vm, "freq", "2026-11-06T00:00:00Z", "2026-11-06T01:00:00Z", 60, C.EVENT_LOOKBACK)
    assert vm.lb == [C.LOOKBACK, "4h"]
