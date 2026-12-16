"""Add-on-Entrypoint Wolf CHA Insights.

Laeuft als HA-Add-on (Supervisor-Container). Optionen aus /data/options.json (gelesen in
config.py). Schreibt alles nach /homeassistant/www/wolf (map: homeassistant_config):

  * beim Start: anlagenschema.html + werte.html + einstellungen.html (statische Seiten, lesen die Live-JSON)
  * jede Minute (eigener Thread): anlagenschema_data.json = Live-Werte aus VictoriaMetrics
    (+ Textzustaende ueber die HA-API)
  * alle interval_minutes: Plotly-Seiten »Wirkung je Tag« (wirk_*) und »Taktung« (hyst_*)
"""
from __future__ import annotations

import os
import signal
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config as C  # noqa: E402  (liest die Add-on-Optionen)
import anlagenschema_html  # noqa: E402
import bundle  # noqa: E402
import hysterese  # noqa: E402
import schema_live  # noqa: E402
import werte_html  # noqa: E402
import wirkung_tag  # noqa: E402
from vm_client import VMClient  # noqa: E402

TARGET = "/homeassistant/www/wolf"

_run = True


def _stop(*_a):
    global _run
    _run = False


def seiten(target: str = TARGET) -> None:
    """Statische Live-Seiten schreiben (bei jedem Add-on-Start, also auch nach Updates)."""
    os.makedirs(target, exist_ok=True)
    for name, html in (("anlagenschema.html", anlagenschema_html.build()),
                       ("werte.html", werte_html.build()),
                       ("einstellungen.html", werte_html.build_einstellungen())):
        tmp = os.path.join(target, name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(html)
        os.replace(tmp, os.path.join(target, name))


def generate(vm_url: str) -> dict:
    os.makedirs(TARGET, exist_ok=True)
    vm = VMClient(vm_url)
    # Wirkung je Tag: TAZ je Einstellungsphase + Starts/Tag + Tagestabelle (Woche/Monat/Jahr)
    pages = wirkung_tag.generate(vm, TARGET, plotlyjs="directory")
    bundle.write_paged_index(TARGET, "wirk_index.html", "Wirkung je Tag", pages)
    # Taktung / Schalthysterese (WW + Heizbetrieb), blaetterbar Tag/Woche
    hpages = hysterese.generate(vm, TARGET, plotlyjs="directory")
    bundle.write_paged_index(TARGET, "hyst_index.html", "Taktung & Hysterese", hpages,
                             default="woche")
    return pages


def main() -> None:
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    interval = int(C.OPT.get("interval_minutes", 60))
    print(f"wolf_cha_insights: VM={C.VM_URL}  Praefix={C.PREFIX}  interval={interval}min  "
          f"target={TARGET}", flush=True)
    try:
        seiten()
    except Exception as e:  # noqa: BLE001
        print(f"FEHLER beim Schreiben der Seiten: {e}", flush=True)
    schema_live.start_thread(C.VM_URL, TARGET, lambda: _run)
    while _run:
        try:
            pages = generate(C.VM_URL)
            n = sum(len(v["entries"]) for v in pages.values())
            print(f"Lauf fertig: {n} Fenster in {len(pages)} Perioden "
                  f"({', '.join(pages) or 'keine'})", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"FEHLER im Lauf: {e}", flush=True)
        # in 1-s-Schritten schlafen, damit SIGTERM zeitnah greift
        for _ in range(max(1, interval) * 60):
            if not _run:
                break
            time.sleep(1)
    print("wolf_cha_insights: beende.", flush=True)


if __name__ == "__main__":
    main()
