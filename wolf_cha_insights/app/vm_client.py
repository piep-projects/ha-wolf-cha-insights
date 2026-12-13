"""Schlanker VictoriaMetrics-Client: lesen (query_range/query) + schreiben (import).

Robust gegen das event-basierte MQTT-Sampling der Wolf-Daten: Lesen erfolgt
ueber last_over_time(...[lookback]) auf einem gleichmaessigen Step-Raster, sodass
mehrere Metriken zeitlich alignen und per Timestamp gemergt werden koennen.
"""
from __future__ import annotations

import calendar
import time
from typing import Iterable

import requests

# Wolf/ism7 meldet "kein Wert" als -3276,8 (0x8000 / 10), z. B. bei fehlendem Fuehler
# oder waehrend eines Regler-Neustarts (07.11.2026 11:47, Konfig-Umstellung: 360001,
# 220103, 360011). Echte Messwerte liegen nie so tief -> beim Lesen verwerfen.
WOLF_UNGUELTIG_UNTER = -3000.0


def gueltig(val: float) -> bool:
    """False fuer Wolf-Platzhalter (-3276,8 u. ae.) und NaN."""
    return val == val and val > WOLF_UNGUELTIG_UNTER


class VMClient:
    def __init__(self, base_url: str, timeout: float = 30.0) -> None:
        self.base = base_url.rstrip("/")
        self.timeout = timeout

    # -- Zeit-Helfer --------------------------------------------------------
    @staticmethod
    def _to_epoch(t: float | int | str) -> float:
        if isinstance(t, (int, float)):
            return float(t)
        # ISO 8601 (UTC, mit 'Z') -- timegm statt mktime-time.timezone: sonst unter
        # Sommerzeit 1 h zu frueh (time.timezone kennt keine DST)
        return float(calendar.timegm(time.strptime(t, "%Y-%m-%dT%H:%M:%SZ")))

    # -- Lesen --------------------------------------------------------------
    def query_range(self, expr: str, start, end, step_s: int) -> list[dict]:
        """Roh-Resultat (Liste von {metric, values[]}) eines query_range."""
        r = requests.get(
            f"{self.base}/api/v1/query_range",
            params={"query": expr, "start": self._to_epoch(start),
                    "end": self._to_epoch(end), "step": f"{step_s}s"},
            timeout=self.timeout,
        )
        r.raise_for_status()
        data = r.json()
        if data.get("status") != "success":
            raise RuntimeError(f"VM query_range failed: {data}")
        return data["data"]["result"]

    def series(self, metric_name: str, start, end, step_s: int,
               lookback: str, max_points: int = 25000) -> dict[float, float]:
        """Eine Metrik als {ts: wert}, gefuellt via last_over_time.

        Lange Fenster werden in <= max_points-Chunks aufgeteilt und gemergt, damit
        VMs Punktlimit (-search.maxPointsPerTimeseries, Default 30000) nicht greift.
        Das Step-Raster bleibt fix -> nachgelagerte Energie/JAZ-Integration (sum*dt)
        bleibt korrekt. Wolf-Platzhalter (-3276,8) werden verworfen -> Luecke im Raster.
        """
        expr = f'last_over_time({{__name__="{metric_name}"}}[{lookback}])'
        s0, e0 = self._to_epoch(start), self._to_epoch(end)
        span = step_s * max_points
        out: dict[float, float] = {}
        cur = s0
        while cur < e0:
            chunk_end = min(cur + span, e0)
            for s in self.query_range(expr, cur, chunk_end, step_s):
                for ts, val in s["values"]:
                    try:
                        v = float(val)
                    except (TypeError, ValueError):
                        continue
                    if gueltig(v):          # Wolf-Platzhalter -> Luecke
                        out[float(ts)] = v
            cur = chunk_end
        return out

    def instant(self, expr: str, at=None) -> float | None:
        params = {"query": expr}
        if at is not None:
            params["time"] = self._to_epoch(at)
        r = requests.get(f"{self.base}/api/v1/query", params=params, timeout=self.timeout)
        r.raise_for_status()
        res = r.json().get("data", {}).get("result", [])
        if not res:
            return None
        v = float(res[0]["value"][1])
        return v if gueltig(v) else None

    # -- Schreiben ----------------------------------------------------------
    def import_samples(self, metric: str, labels: dict[str, str],
                       samples: Iterable[tuple[float, float]]) -> None:
        """Abgeleitete Metrik nach VM schreiben (JSON-Line-Import-API).

        samples: (epoch_seconds, value). Schreibt eine Serie via /api/v1/import.
        """
        lbls = {"__name__": metric, **labels}
        ts_ms, values = [], []
        for ts, val in samples:
            ts_ms.append(int(ts * 1000))
            values.append(float(val))
        if not values:
            return
        line = {"metric": lbls, "values": values, "timestamps": ts_ms}
        import json
        r = requests.post(f"{self.base}/api/v1/import", data=json.dumps(line),
                          timeout=self.timeout)
        r.raise_for_status()

    def import_many(self, series: Iterable[tuple[str, dict[str, str], float, float]]) -> None:
        """Mehrere Punkte in einem Request (newline-delimited JSON).

        series: (metric_name, labels, value, epoch_seconds) je Eintrag.
        """
        import json
        lines = []
        for metric, labels, value, ts in series:
            lines.append(json.dumps({
                "metric": {"__name__": metric, **labels},
                "values": [float(value)], "timestamps": [int(ts * 1000)]}))
        if not lines:
            return
        r = requests.post(f"{self.base}/api/v1/import", data="\n".join(lines),
                          timeout=self.timeout)
        r.raise_for_status()
