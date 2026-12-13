"""Zeitumrechnung VMClient: ISO-UTC -> Epoch unabhaengig von lokaler TZ/DST."""
import os
import time

from vm_client import VMClient


def test_to_epoch_utc_unter_sommerzeit():
    old = os.environ.get("TZ")
    os.environ["TZ"] = "Europe/Berlin"
    time.tzset()
    try:
        assert VMClient._to_epoch("2026-10-21T22:00:00Z") == 1792620000.0   # CEST
        assert VMClient._to_epoch("2026-01-01T00:00:00Z") == 1767225600.0   # CET
    finally:
        if old is None:
            os.environ.pop("TZ")
        else:
            os.environ["TZ"] = old
        time.tzset()


def _fake_vm(monkeypatch, values):
    """query_range liefert eine feste Werteliste (VM gibt Werte als Strings)."""
    def fake(self, expr, start, end, step_s):
        return [{"metric": {}, "values": [[float(i), v] for i, v in enumerate(values)]}]
    monkeypatch.setattr(VMClient, "query_range", fake)


def test_series_verwirft_wolf_platzhalter(monkeypatch):
    _fake_vm(monkeypatch, ["5.0", "-3276.8", "7.3", "-3276.7", "-25.0"])
    out = VMClient("http://x").series("m", 0, 10, 60, "15m")
    assert out == {0.0: 5.0, 2.0: 7.3, 4.0: -25.0}


def test_instant_platzhalter_ist_none(monkeypatch):
    class R:
        def __init__(self, v):
            self.v = v

        def raise_for_status(self):
            pass

        def json(self):
            return {"data": {"result": [{"value": [0, self.v]}]}}

    import vm_client
    monkeypatch.setattr(vm_client.requests, "get", lambda *a, **k: R("-3276.8"))
    assert VMClient("http://x").instant("q") is None
    monkeypatch.setattr(vm_client.requests, "get", lambda *a, **k: R("9.0"))
    assert VMClient("http://x").instant("q") == 9.0
