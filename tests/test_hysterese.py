"""Tests fuer die Heiztakt-Tabellen (reine Aggregation, ohne VM)."""
import pandas as pd

from hysterese import heiztakt_tabellen


def _fine(n_min):
    idx = pd.date_range("2026-10-21 00:00", periods=n_min, freq="min", tz="Europe/Berlin")
    return pd.DataFrame({"freq": 0.0, "at": 9.5, "mod": 25.0}, index=idx)


def _t(fine, m):
    return fine.index[m]


def test_lauf_pause_anteil_und_band():
    f = _fine(200)
    iv = [(_t(f, 0), _t(f, 10), "HZ"), (_t(f, 40), _t(f, 50), "HZ"),
          (_t(f, 90), _t(f, 100), "HZ")]
    by_at, by_day = heiztakt_tabellen(iv, f)
    assert list(by_at.index) == [9.0]
    r = by_at.loc[9.0]
    assert r["n"] == 3 and r["lauf"] == 10.0
    assert r["pause"] == 35.0                 # Median aus 30 und 40, letzter Lauf ohne Pause
    assert round(r["anteil"], 3) == round((10 / 40 + 10 / 50) / 2, 3)
    assert by_day.iloc[0]["n"] == 3 and round(by_day.iloc[0]["lauf_h"], 3) == 0.5


def test_ww_unterbricht_pause_und_laufender_lauf_zaehlt_nicht():
    f = _fine(100)
    iv = [(_t(f, 0), _t(f, 10), "HZ"), (_t(f, 20), _t(f, 60), "WW"),
          (_t(f, 80), _t(f, 99), "HZ")]       # endet am Fensterende -> laeuft noch
    by_at, _ = heiztakt_tabellen(iv, f)
    r = by_at.iloc[0]
    assert r["n"] == 1
    assert r["pause"] != r["pause"]           # NaN: auf den Heizlauf folgt WW


def test_leer():
    by_at, by_day = heiztakt_tabellen([], _fine(10))
    assert by_at.empty and by_day.empty


def test_starts_kontrolle_alle_starts_und_zaehler():
    from hysterese import starts_kontrolle
    f = _fine(200)
    iv = [(_t(f, 0), _t(f, 10), "HZ"), (_t(f, 20), _t(f, 60), "WW"),
          (_t(f, 90), _t(f, 100), "HZ")]
    _, by_day = heiztakt_tabellen(iv, f)
    native = pd.Series({pd.Timestamp("2026-10-21"): 3.0})
    out = starts_kontrolle(by_day, iv, native)
    r = out.iloc[0]
    assert r["n"] == 2                       # Heiz-Starts
    assert r["alle_rek"] == 3 and r["nativ"] == 3.0   # HZ+WW rek. == Zaehler


def test_starts_kontrolle_ohne_zaehler_und_leer():
    from hysterese import starts_kontrolle
    f = _fine(50)
    iv = [(_t(f, 0), _t(f, 10), "HZ")]
    _, by_day = heiztakt_tabellen(iv, f)
    out = starts_kontrolle(by_day, iv, pd.Series(dtype=float))
    assert out.iloc[0]["nativ"] != out.iloc[0]["nativ"]   # NaN -> Tabelle zeigt "—"
    assert starts_kontrolle(by_day.iloc[0:0], iv, pd.Series(dtype=float)).empty


def test_mischerkurve_einstellungen_und_grenzen():
    from hysterese import _mischerkurve
    df = pd.DataFrame({"mk_sockel": 20.0, "mk_start": 14.0, "mk_norm_at": -11.0,
                       "mk_vl": 38.0, "mk_tvmin": 0.0, "mk_tvmax": 50.0,
                       "at_gem": [14.0, -11.0, 20.0, 3.0, -40.0]})
    hk = _mischerkurve(df)
    assert hk[0] == 20.0 and hk[1] == 38.0           # beide Stuetzpunkte
    assert hk[2] == 20.0                              # ueber Startpunkt: Sockel
    assert round(hk[3], 2) == round(20 + 18 / 25 * 11, 2)   # 7,92 K ueber Sockel
    assert hk[4] == 50.0                              # TV-max kappt


def test_schaltlinien_ab_konfig12_mischerkurve():
    import config as C
    from hysterese import TZ, _schaltlinien
    ab = pd.Timestamp(C.KONFIG12_AB).tz_convert(TZ).tz_localize(None)
    idx = pd.DatetimeIndex([ab - pd.Timedelta("1h"), ab + pd.Timedelta("1h")])
    df = pd.DataFrame({"hk_sockel": 22.0, "hk_start": 14.0, "hk_norm_at": -11.0, "hk_vl": 38.0,
                       "mk_sockel": 20.0, "mk_start": 14.0, "mk_norm_at": -11.0, "mk_vl": 38.0,
                       "mk_tvmin": 0.0, "mk_tvmax": 50.0, "tk_min": 23.0, "ueberh": 0.0,
                       "hyst": 8.0, "at_gem": 7.3}, index=idx)
    hk, ein, aus = _schaltlinien(df)
    assert round(hk.iloc[0], 2) == round(22 + 16 / 25 * 6.7, 2)   # DHK 26,29
    assert round(hk.iloc[1], 2) == round(20 + 18 / 25 * 6.7, 2)   # Mischerkurve 24,82
    assert round(aus.iloc[1], 2) == round(ein.iloc[1] + 8, 2)


def test_abtau_intervals_heuristik_und_betriebsart():
    import numpy as np
    import pandas as pd
    from hysterese import abtau_intervals
    idx = pd.date_range("2026-11-24 01:00", periods=30, freq="min")
    heiz = np.full(30, 5.0)
    heiz[5:12] = -5.0          # 7 min Abtauung
    heiz[20] = -0.4            # 1-min-Ausreisser (WW-Umschaltung) -> verworfen
    fine = pd.DataFrame({"freq": 65.0, "heiz": heiz, "ba": np.nan}, index=idx)
    a = abtau_intervals(fine)
    assert [(t0, t1, q) for t0, t1, q in a] == [(idx[5], idx[12], "Heizleistung")]
    # Betriebsart vorhanden -> fuehrend, auch ohne negative Heizleistung
    fine2 = fine.assign(heiz=5.0, ba=10.0)
    fine2.loc[idx[3]:idx[4], "ba"] = 6.0
    a2 = abtau_intervals(fine2)
    assert [(t0, t1, q) for t0, t1, q in a2] == [(idx[3], idx[5], "270050")]


def test_umbrechen_kasten():
    from hysterese import _umbrechen
    t = _umbrechen("<b>Kopf:</b> " + "wort " * 60 + "<br>kurz", breite=40)
    zeilen = t.split("<br>")
    assert zeilen[-1] == "kurz" and len(zeilen) > 3
    assert all(len(z.replace("<b>", "").replace("</b>", "")) <= 40 for z in zeilen)


def test_konfig12_braucht_keine_dhk_kurve():
    from hysterese import _p_keys
    assert not any(k.startswith("hk_") for k in _p_keys("12"))
    assert {"hk_sockel", "hk_start", "hk_norm_at", "hk_vl"} <= set(_p_keys("11"))
    assert {"tk_min", "ueberh", "hyst"} <= set(_p_keys("12"))
