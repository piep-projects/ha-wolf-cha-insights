import pandas as pd

import wirkung_tag as W


def test_zuwachs_und_taz():
    assert W.zuwachs(100, 112) == 12
    assert W.zuwachs(2290, 5, jahreszaehler=True) == 5      # 01.01.: Jahreszaehler neu
    assert W.zuwachs(10, 5) != W.zuwachs(10, 5)              # NaN bei Ruecksprung
    assert W.taz(59, 11) == 59 / 11
    assert W.taz(5, 0) != W.taz(5, 0)                        # < 1 kWh -> NaN


def test_phase_und_umstellungstag(monkeypatch):
    monkeypatch.setattr(W.C, "UMSTELLUNGEN", [
        ("2026-11-03T12:46:37Z", "WP011 5->8 K"),
        ("2026-12-03T12:37:52Z", "WW-Soll 65->50 °C"),
        ("2026-12-08T18:40:01Z", "Heizkurve VL 38->41"),
    ])
    ph = W.phasen()
    t = pd.Timestamp("2026-12-08", tz=W.TZ)
    lab, gem = W.phase_fuer_tag(t, ph)
    assert gem and lab.startswith("ab 03.12.")   # Umstellungstag: Vortag-Phase, gemischt
    lab, gem = W.phase_fuer_tag(pd.Timestamp("2026-12-09", tz=W.TZ), ph)
    assert not gem and lab.startswith("ab 08.12.")
    lab, _ = W.phase_fuer_tag(pd.Timestamp("2026-10-01", tz=W.TZ), ph)
    assert lab == "Ausgangszustand (vor 03.11.2026)"


def test_ohne_umstellungen(monkeypatch):
    monkeypatch.setattr(W.C, "UMSTELLUNGEN", [])
    lab, gem = W.phase_fuer_tag(pd.Timestamp("2026-12-09", tz=W.TZ), W.phasen())
    assert lab == "ohne eingetragene Umstellung" and not gem


def test_leere_reihe_hat_zeitindex():
    class VMleer:
        def series(self, *a, **k):
            return {}
    s = W._ser(VMleer(), "x", "2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z", 900, "1h")
    t = pd.Timestamp("2026-01-01", tz=W.TZ)
    assert len(s[(s.index >= t)]) == 0          # Filtern nach Zeit darf nicht scheitern
