"""Tests fuer schema_live (ohne VM)."""
import json

import schema_live as S


def _res(name, val):
    return {"metric": {"__name__": name}, "value": [0, str(val)]}


def test_parse_ordnet_zu_und_filtert_sentinel():
    last = [_res(S.METRICS["kessel"], 30.7), _res(S.METRICS["saf"], -3276.8)]
    tlast = [_res(S.METRICS["kessel"], 1797075255.6), _res(S.METRICS["saf"], 1797075251.5)]
    out = S.parse(last, tlast)
    assert out["kessel"] == {"v": 30.7, "t": 1797075255.6}
    assert out["saf"] is None          # Sentinel -3276,8
    assert out["mod"] is None          # kein Wert im Fenster
    assert set(out) == set(S.METRICS)


def test_write_schreibt_json_atomar(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "fetch", lambda vm, now=None: {"kessel": {"v": 31.0, "t": 1.0}})
    p = S.write("http://x", str(tmp_path), now=1797075310)
    d = json.load(open(p))
    assert d["stand_epoch"] == 1797075310
    assert d["stand"].startswith("2026-12-12T")
    assert d["werte"]["kessel"]["v"] == 31.0
    assert not (tmp_path / (S.FILENAME + ".tmp")).exists()


def _w(**kw):
    return {k: {"v": v, "t": 0} for k, v in kw.items()}


def test_derive_wie_cockpit():
    w = _w(freq=40, q=4.0, el=1.0, kessel=35.0, rl=30.0, zul=0.0, verd=1,
           w_heute=40, s_heute=8, w_vortag=50, s_vortag=10, e_hz=750, e_ww=250,
           h_verd=100, starts=60)
    d = S.derive(w, 7)
    assert d["cop"] == 4.0
    assert d["spreizung"] == 5.0 and d["spr_bew"] == "gut"
    assert round(d["guete"], 1) == round(4.0 / (308.15 / 35.0) * 100, 1)
    assert d["wpstatus"] == "Heizen"
    assert d["jaz_heute"] == 5.0 and d["jaz_vortag"] == 5.0
    assert d["ww_anteil"] == 25.0
    assert d["laufzeit_takt"] == 100.0
    assert d["starts24"] == 7


def test_derive_verdichter_aus_und_ww():
    d = S.derive(_w(freq=0, q=0.0, el=0.0, kessel=30.0, rl=29.0, zul=0.0, verd=0), None)
    assert d["cop"] is None and d["spreizung"] is None and d["guete"] is None
    assert d["wpstatus"] == "Aus"
    assert S.derive(_w(freq=60, kessel=50.0, verd=1), None)["wpstatus"] == "Warmwasser"


def test_derive_betriebsart_aus_ha():
    w = _w(freq=40, kessel=35.0, verd=1)
    d = S.derive(w, None)
    assert d["wpstatus"] == "Heizen" and d["wps_quelle"] == "abgeleitet" and d["strang"] == "hz"
    w["ha_betriebsart"] = {"v": "WW-Betrieb", "t": 0}       # echte Betriebsart schlaegt die Regel
    d = S.derive(w, None)
    assert d["wpstatus"] == "WW-Betrieb" and d["wps_quelle"] == "270050" and d["strang"] == "ww"
    w["ha_betriebsart"] = {"v": "Abtaubetrieb", "t": 0}
    assert S.derive(w, None)["strang"] is None
    assert S.derive(_w(), None)["wps_quelle"] is None


def test_on_seconds_stufenfunktion():
    pts = [(0, 1), (50, 0), (100, 1), (130, 0), (500, 1)]
    assert S.on_seconds(pts, 40, 200) == 10 + 30      # an bei 40 (Stand von t=0), aus 50; 100-130
    assert S.on_seconds(pts, 600, 700) == 100         # seit 500 an
    assert S.on_seconds([(0, 0)], 10, 20) == 0
    assert S.on_seconds([], 10, 20) == 0


def test_wert_bei():
    pts = [(10, 5950.0), (20, 5951.0), (30, 5958.0)]
    assert S.wert_bei(pts, 25) == 5951.0
    assert S.wert_bei(pts, 5) is None
    assert S.wert_bei(pts, 99) == 5958.0


def test_ww_ladung_letztes_fenster_mit_hub():
    from schema_live import ww_ladung
    h = 3600
    soll = [(0, 10.0), (14 * h, 50.0), (17 * h, 10.0), (38 * h, 50.0), (41 * h, 10.0)]
    ww = [(13 * h, 39.0), (14 * h + 60, 38.0), (14 * h + 1800, 45.0), (15 * h, 50.4), (20 * h, 47.0),
          (38 * h, 46.0), (38 * h + 600, 46.0), (39 * h, 46.5)]       # 2. Fenster: kein Hub
    r = ww_ladung(soll, ww)
    assert r["ww_soll"] == 50.0 and r["ww_start"] == 38.0 and r["ww_max"] == 50.4
    assert r["ww_lade_t"] == 14 * h


def test_ww_ladung_ohne_fenster():
    from schema_live import ww_ladung
    r = ww_ladung([(0, 10.0)], [(0, 40.0)])
    assert r == {"ww_soll": None, "ww_max": None, "ww_start": None, "ww_lade_t": None}


def test_ha_state_und_ohne_token():
    from schema_live import ha_state, ha_states
    assert ha_state(None) is None
    assert ha_state({"state": "unavailable"}) is None
    w = ha_state({"state": "Automatik", "last_changed": "2026-12-12T13:00:00+00:00"})
    assert w["v"] == "Automatik" and w["t"] == 1797080400.0
    assert ha_states({"x": "sensor.y"}, token="") == {"x": None}


def test_derive_seite_werte_jaz_und_schaltpunkte():
    d = S.derive(_w(w_monat=1024, s_monat=256, w_jahr=9000, s_jahr=0, ksoll=27.8, wp011=8), None)
    assert d["jaz_monat"] == 4.0
    assert d["jaz_jahr"] is None            # Strom 0 -> keine Division
    assert d["sp_ein"] == 27.8 and d["sp_aus"] == 35.8
    d = S.derive(_w(ksoll=27.8), None)
    assert d["sp_aus"] is None and d["jaz_monat"] is None


def test_zuwachs_heute_seit_mitternacht(monkeypatch):
    now = 1797116400 + 14 * 3600            # 13.12.2026 14:00 CET (Mitternacht = 1797116400)
    pts = [(1797116400 - 3600, 4530.0), (1797116400 - 60, 4535.0), (1797116400 + 600, 4536.0)]
    monkeypatch.setattr(S, "_export", lambda vm, name, start: pts)
    assert S.zuwachs_heute("http://x", "m", now, 4538.0) == 3.0
    assert S.zuwachs_heute("http://x", "m", now, None) is None
    monkeypatch.setattr(S, "_export", lambda vm, name, start: [])
    assert S.zuwachs_heute("http://x", "m", now, 4538.0) is None


def test_markiere_ohne_aenderung():
    einst = {"a": {"v": 10, "t": 100.0}, "b": {"v": 2, "t": 500.0}, "c": None}
    S.markiere_ohne_aenderung(einst, {"a": {"v": 10, "t": 100.2}, "b": {"v": 2, "t": 100.0}, "c": None})
    assert einst["a"]["t_vor"] is True      # Aenderungszeit = erster Punkt -> keine Aenderung
    assert "t_vor" not in einst["b"]
