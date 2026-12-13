"""Live-Werte fuer das Anlagenschema (View »Anlagenschema«).

Fragt VictoriaMetrics jede Minute nach dem letzten Wert und dessen Zeitpunkt
aller Messstellen im Schema (je Lookback-Gruppe 2 Instant-Queries
last_over_time/tlast_over_time, dazu increase() fuer Starts 24 h) und schreibt <target>/anlagenschema_data.json:

    {"stand": "2026-12-12T12:35:10+01:00", "stand_epoch": 1797075310,
     "werte": {"kessel": {"v": 30.7, "t": 1797075255.6}, ..., "mod": null,
               "abgeleitet": {"cop": 4.6, "wpstatus": "Heizen", ...}}}

Die Werte sind event-basiert (ism7 -> HA -> VM nur bei Aenderung), der letzte
Wert ist also der aktuelle Stand, solange die Kette laeuft. Kein Wert im
Lookback-Fenster oder Wolf-Platzhalter -3276,8 ("kein Wert") -> null.
Die Seiten anlagenschema.html und werte.html (anlagenschema_html.py, werte_html.py) lesen die Datei
alle 30 s (fetch no-store).
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import threading
import time
import urllib.parse
import urllib.request
from typing import Callable
from zoneinfo import ZoneInfo

import config as C

FILENAME = "anlagenschema_data.json"
INTERVAL_S = 60
TZ = ZoneInfo("Europe/Berlin")

_P = f"sensor.{C.PREFIX}_cha_0x3_"
_B = f"binary_sensor.{C.PREFIX}_cha_0x3_"
# Schluessel = data-key im SVG/HTML. Gruppen nach Lookback: event-basierte Reihen
# senden nur bei Aenderung -> selten wechselnde Werte brauchen ein laengeres Fenster.
GROUPS: dict[str, dict[str, str]] = {
    "6h": {
        "at":     C.M["at_gem"],                                   # 360001
        "at_akt": f"sensor.{C.PREFIX}_bm2_0x30_220103_aussentemperatur_value",  # BM-2, ungemittelt
        "freq":   _P + "270048_verdichterfrequenz_value",
        "mod":    _P + "270010_aktuelle_leistungsvorgabe_verdichter_value",
        "q":      _P + "270046_heizleistung_value",
        "el":     _P + "270049_leistungsaufnahme_wp_ehz_value",
        "zul":    _P + "270040_zulufttemperatur_value",
        "abl":    _P + "270043_ablufttemperatur_value",
        "vent":   _P + "270047_drehzahl_ventilator_value",
        "rl":     _P + "270009_ruecklauftemperatur_value",
        "ww":     _P + "270007_warmwassertemperatur_value",
        "fl":     _P + "270028_heizkreisdurchfluss_value",
        "druck":  _P + "270030_anlagendruck_value",
        "zhp_pwm": _P + "270035_drehzahl_zhp_value",
        "kessel": _P + "270006_kesseltemperatur_value",
        "ksoll":  _P + "270004_kesselsolltemperatur_value",
        "saf":    _P + "270029_sammlertemperatur_value",
        "msoll":  C.M["mischer_soll"],                             # 40004
        "mvl":    C.M["vorlauf"],                                  # 360011
    },
    "48h": {   # Zaehler (wie Cockpit: Tageszaehler, Gesamtzaehler)
        "w_heute":  _P + "270161_erzeugte_waermemenge_aktueller_tag_value",
        "s_heute":  _P + "270160_verbrauch_aktueller_tag_value",
        "w_vortag": _P + "270176_erzeugte_waermemenge_vortag_value",
        "s_vortag": _P + "270175_verbrauch_vortag_value",
        "e_hz":     _P + "270059_energiemenge_hz_value",
        "e_ww":     _P + "270060_energiemenge_ww_value",
        "h_verd":   _P + "270027_betriebsstunden_verdichter_value",
        "starts":   _P + "270025_verdichterstarts_value",
        # Seite »Werte«: Monats-/Jahreszaehler
        "s_monat":  _P + "270162_verbrauch_aktueller_monat_value",
        "s_jahr":   _P + "270164_verbrauch_aktuelles_jahr_value",
        "w_monat":  _P + "270163_erzeugte_waermemenge_aktueller_monat_value",
        "w_jahr":   _P + "270165_erzeugte_waermemenge_aktuelles_jahr_value",
    },
    "60d": {   # aendern sich selten
        "zhp":      _B + "270012_zubringerheizkreispumpe_value",   # Ein/Aus: nur bei Wechsel
        "verd":     _B + "270017_verdichter_value",
        "mkp":      f"binary_sensor.{C.PREFIX}_mm_0x51_40070_mischerkreispumpe_value",
        "estab_h":  _P + "270038_betriebsstunden_eheizung_value",
        "eheiz":    _B + "270016_eheizung_value",
        # Vorjahr: nur alle ~2 Tage gemeldet (gemessen: 2 Meldungen in 7 d)
        "s_vorjahr":   _P + "270166_verbrauch_vorjahr_value",
        "w_vorjahr":   _P + "270167_erzeugte_waermemenge_vorjahr_value",
        "jaz_vorjahr": _P + "270173_jaz_vorjahr_value",
    },
}
# Regler-Einstellungen (Seite »Werte«): werden ~taeglich gemeldet,
# daher Zeitpunkt = letzte ECHTE Aenderung (tlast_change_over_time, 60 d), nicht Meldung.
EINST: dict[str, str] = {
    "wp010":   f"number.{C.PREFIX}_cha_0x3_270075_sollspreizung_value",
    "wp011":   f"number.{C.PREFIX}_cha_0x3_270076_hysterese_heizbetrieb_value",
    "wp012":   f"number.{C.PREFIX}_cha_0x3_270077_nachlauf_zhp_value",
    # WP009 Kesseluebertemperatur Sammler: T_Kessel-Soll = Sammler-Soll + WP009
    "wp009":   f"number.{C.PREFIX}_cha_0x3_270074_temperaturueberhoehung_sammler_value",
    "wp066":   f"switch.{C.PREFIX}_cha_0x3_270109_aktivierung_nachtbetrieb_value",
    "wp065":   f"number.{C.PREFIX}_cha_0x3_270108_limitierung_tagbetrieb_value",
    "wp064":   f"number.{C.PREFIX}_cha_0x3_270107_limitierung_nachtbetrieb_value",
    "wp091":   f"number.{C.PREFIX}_cha_0x3_270116_bivalenzpunkt_eheizung_value",
    "at_zeitraum": f"number.{C.PREFIX}_bm2_0x30_220022_aussenfuehler_gemittelt_berechnungszeitraum_value",
    "ww_soll_einst": f"number.{C.PREFIX}_wwsystem_bm2_0x30_350009_warmwassersolltemperatur_eingestellt_value",
    "fw_hcm":  _P + "270022_hcm4_firmware_value",
    "fw_hpm":  _P + "270023_hpm2_firmware_value",
    "fw_bm":   f"sensor.{C.PREFIX}_bm2_0x30_220134_firmware_value",
    # Seite »Werte«: weitere Einstellungen
    "tkmin":      f"number.{C.PREFIX}_cha_0x3_270083_kesselminimaltemp_tkmin_value",
    "tvmax_hz":   f"number.{C.PREFIX}_cha_0x3_270082_kesselmaximaltemp_hz_tvmax_value",
    "ww_min":     f"number.{C.PREFIX}_bm2_0x30_220028_warmwasserminimaltemperatur_value",
    "sparfaktor": f"number.{C.PREFIX}_mk_bm2_0x85_360006_sparfaktor_value",
    "sollkorr":   f"number.{C.PREFIX}_mk_bm2_0x85_360029_sollwertkorrektur_value",
    "hk_abstand": f"number.{C.PREFIX}_mm_0x51_40007_heizkurvenabstand_value",
    "max_starts": f"number.{C.PREFIX}_cha_0x3_270143_verdichter_max_starts_pro_stunde_value",
    **{k: v for k, v in C.P_MK.items() if k != "mk_pumpe"},   # Heizkurve MK_BM-2 + TV-min/max
}
# 365 d: ohne Aenderung im Fenster liefert tlast_change_over_time den ERSTEN Punkt im
# Fenster (gemessen) -> dann "t_vor": True = unveraendert mindestens seit t.
EINST_LB = "365d"
# Textzustaende (kommen nicht als Zahl in VM): direkt aus dem HA, auf dem das Add-on laeuft
# (homeassistant_api). Fehlt eine Entitaet -> "–".
HA_ENT: dict[str, str] = {
    "ha_konfig":  f"sensor.{C.PREFIX}_cha_0x3_270067_anlagenkonfiguration",
    "ha_prog_ww": f"select.{C.PREFIX}_wwsystem_bm2_0x30_350012_programmwahl",
    "ha_prog_mk": f"select.{C.PREFIX}_mk_bm2_0x85_360051_programmwahl",
    # WP-Status: Betriebsart 270050 = Text wie am Wolf-Display (Tab. 7.2.1);
    # 3-Wege-Ventil 270013 nur mitgeschrieben (Texte noch nicht gesehen -> nicht ausgewertet)
    "ha_betriebsart": f"sensor.{C.PREFIX}_cha_0x3_270050_betriebsart_heizgeraet",
    "ha_3wuv":        f"sensor.{C.PREFIX}_cha_0x3_270013_3wegeumschaltventil_hzww",
    # Seite »Werte«: Statustexte
    "ha_mk_anf":      f"sensor.{C.PREFIX}_mk_bm2_0x85_360004_anforderung_mischerkreis",
    "ha_mk_status":   f"sensor.{C.PREFIX}_mk_bm2_0x85_360005_mischerkreis_status",
    "ha_mischer":     f"sensor.{C.PREFIX}_mm_0x51_40002_mischermotor",
    "ha_verd_status": f"sensor.{C.PREFIX}_cha_0x3_270051_verdichterstatus",
    "ha_verd_ba":     f"select.{C.PREFIX}_cha_0x3_270146_betriebsart_verdichter",
}
# Betriebsart-Text (Wolf CHA-07/10 Fachkraft 07/2026, Tab. 7.2.1) -> durchstroemter Strang am
# 3-Wege-Ventil. Nicht gelistet (Standby, Abtaubetrieb, Test, DFL gering, Kuehlen, ...) -> None
# = beide Straenge normal, weil die Ventilstellung dann nicht belegt ist.
BETRIEBSART_STRANG: dict[str, str] = {
    "WW-Betrieb": "ww", "WW-Nachlauf": "ww", "Antilegion.": "ww", "Frost WW": "ww",
    "Heizbetrieb": "hz", "HZ-Nachlauf": "hz", "Frost HK": "hz",
}
HA_API = "http://supervisor/core/api"
METRICS: dict[str, str] = {k: v for g in GROUPS.values() for k, v in g.items()}
STARTS_24H_Q = f'increase({{__name__="{METRICS["starts"]}"}}[24h])'


def _query(vm_url: str, q: str) -> list:
    url = vm_url.rstrip("/") + "/api/v1/query?" + urllib.parse.urlencode({"query": q})
    with urllib.request.urlopen(url, timeout=20) as r:
        return json.loads(r.read())["data"]["result"]


def parse(last: list, tlast: list, metrics: dict[str, str] | None = None) -> dict:
    """VM-Ergebnisse (keep_metric_names) -> {key: {"v", "t"} | None}."""
    metrics = METRICS if metrics is None else metrics
    by_name_v = {s["metric"].get("__name__"): float(s["value"][1]) for s in last}
    by_name_t = {s["metric"].get("__name__"): float(s["value"][1]) for s in tlast}
    out: dict = {}
    for key, name in metrics.items():
        v = by_name_v.get(name)
        if v is None or v < -3000:
            out[key] = None
        else:
            out[key] = {"v": v, "t": by_name_t.get(name)}
    return out


def markiere_ohne_aenderung(einst: dict, erst: dict) -> None:
    """t == erster Punkt im Fenster -> keine Aenderung im Fenster: "t_vor": True setzen."""
    for k, w in einst.items():
        f = erst.get(k)
        if w and f and w.get("t") is not None and f.get("t") is not None and abs(w["t"] - f["t"]) < 1:
            w["t_vor"] = True


def ha_state(raw: dict | None):
    """HA-/api/states-Antwort -> {"v": Text, "t": last_changed epoch} | None."""
    if not raw or raw.get("state") in (None, "", "unknown", "unavailable"):
        return None
    t = raw.get("last_changed")
    try:
        t = _dt.datetime.fromisoformat(t).timestamp() if t else None
    except ValueError:
        t = None
    return {"v": raw["state"], "t": t}


def ha_states(entities: dict[str, str] | None = None, token: str | None = None) -> dict:
    """Textzustaende aus dem lokalen HA (Supervisor-Token); ohne Token/Entitaet -> None."""
    entities = HA_ENT if entities is None else entities
    token = os.environ.get("SUPERVISOR_TOKEN") if token is None else token
    out: dict = {k: None for k in entities}
    if not token:
        return out
    for key, ent in entities.items():
        req = urllib.request.Request(f"{HA_API}/states/{ent}",
                                     headers={"Authorization": f"Bearer {token}"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                out[key] = ha_state(json.loads(r.read()))
        except Exception:  # noqa: BLE001  (404 = Entitaet fehlt)
            out[key] = None
    return out


def on_seconds(points: list, t0: float, t1: float) -> float:
    """Einschaltdauer [s] einer Ein/Aus-Reihe (Stufenfunktion) im Fenster [t0, t1).

    points: sortierte (t_epoch_s, wert); vor t0 gilt der letzte Wert davor.
    """
    on = 0.0
    state, ts = None, t0
    for t, v in points:
        if t <= t0:
            state = v
            continue
        if t >= t1:
            break
        if state is not None and state >= 1:
            on += t - ts
        state, ts = v, t
    if state is not None and state >= 1:
        on += t1 - ts
    return on


def _export(vm_url: str, name: str, start: float) -> list:
    q = urllib.parse.urlencode({"match[]": name, "start": int(start)})
    pts: list = []
    with urllib.request.urlopen(vm_url.rstrip("/") + "/api/v1/export?" + q, timeout=20) as r:
        for line in r.read().decode().splitlines():
            j = json.loads(line)
            pts += [(t / 1000, v) for t, v in zip(j["timestamps"], j["values"])]
    return sorted(pts)


def wert_bei(points: list, ts: float):
    """Letzter Wert einer sortierten Reihe (t_epoch_s, wert) mit t <= ts, sonst None."""
    v = None
    for t, x in points:
        if t > ts:
            break
        v = x
    return v


def _mitternacht(now: float) -> float:
    return _dt.datetime.fromtimestamp(now, TZ).replace(hour=0, minute=0, second=0,
                                                       microsecond=0).timestamp()


def zuwachs_heute(vm_url: str, metric: str, now: float, jetzt: float | None):
    """Zuwachs eines Gesamtzaehlers seit Mitternacht (lokal) = jetzt - Stand vor Mitternacht."""
    if jetzt is None:
        return None
    m = _mitternacht(now)
    v0 = wert_bei(_export(vm_url, metric, m - 7 * 86400), m)
    return None if v0 is None else max(jetzt - v0, 0.0)


def ww_heute_kwh(vm_url: str, now: float, jetzt: float | None):
    """Warmwasser-Waerme heute [kWh] = Zuwachs Gesamtzaehler 270060 seit Mitternacht.

    Die Wolf hat keinen WW-Tageszaehler; 270161 (Waerme heute) = HZ + WW (geprueft
    01.-11.12.2026: Zuwachs 270059 + 270060 = 270176 Vortag +-1 kWh).
    """
    return zuwachs_heute(vm_url, METRICS["e_ww"], now, jetzt)


def eheiz_heute_min(vm_url: str, now: float) -> float:
    """Heizstab-Laufzeit heute [min] aus 270016 Ein/Aus (Wolf hat keinen Tageszaehler)."""
    mitternacht = _dt.datetime.fromtimestamp(now, TZ).replace(hour=0, minute=0, second=0,
                                                              microsecond=0).timestamp()
    pts = _export(vm_url, METRICS["eheiz"], mitternacht - 60 * 86400)  # Stand vor Mitternacht
    return on_seconds(pts, mitternacht, now) / 60


WW_SOLL = _P + "270008_warmwassersolltemperatur_value"   # nur im Ladefenster > 10 °C


def ww_ladung(soll_pts: list, ww_pts: list, min_hub: float = 2.0) -> dict:
    """Letzte WW-Ladung aus 270008 (Soll) und 270007 (Speicher Ist).

    270008 steht ausserhalb des Ladefensters auf 10 °C und springt zu Fensterbeginn
    auf den Soll (z. B. 50). Je Fenster: Start = tiefste Speichertemperatur in den
    ersten 30 min (Ladung beginnt mit dem Fenster), Max = hoechste im Fenster.
    Gewertet wird das letzte Fenster mit Hub >= min_hub K (sonst wurde nicht geladen);
    Soll = letzter Wert > 10 °C. Keys: ww_soll, ww_max, ww_start, ww_lade_t.
    """
    leer = {"ww_soll": None, "ww_max": None, "ww_start": None, "ww_lade_t": None}
    fenster, offen = [], None
    for t, v in soll_pts:
        if v > 10 and offen is None:
            offen = t
        elif v <= 10 and offen is not None:
            fenster.append((offen, t))
            offen = None
    if offen is not None:
        fenster.append((offen, float("inf")))
    soll = next((v for t, v in reversed(soll_pts) if v > 10), None)
    out = dict(leer, ww_soll=soll)
    for t0, t1 in reversed(fenster):
        anfang = [v for t, v in ww_pts if t0 - 300 <= t <= t0 + 1800]
        ganz = [v for t, v in ww_pts if t0 - 300 <= t < t1]
        start = (min(anfang) if anfang else wert_bei(ww_pts, t0))
        if start is None or not ganz:
            continue
        mx = max(ganz)
        if mx - start >= min_hub:
            out.update(ww_max=mx, ww_start=start, ww_lade_t=t0)
            break
    return out


def _v(w: dict, k: str):
    x = w.get(k)
    return None if x is None else x["v"]


def derive(w: dict, starts_24h: float | None, estab_heute: float | None = None) -> dict:
    """Abgeleitete Groessen (COP, Status, JAZ, Schaltpunkte ...).

    Betriebsgroessen (COP, Guetegrad, Spreizung) nur bei laufendem Verdichter
    (Frequenz > 3 Hz), sonst None - wie das Cockpit sie 'unbekannt' zeigt.
    """
    d: dict = {}
    freq, q, el = _v(w, "freq"), _v(w, "q"), _v(w, "el")
    kes, rl, zul = _v(w, "kessel"), _v(w, "rl"), _v(w, "zul")
    laeuft = freq is not None and freq > 3
    d["cop"] = min(q / max(el, 0.05), 8.0) if (laeuft and q is not None and el is not None) else None
    d["spreizung"] = (kes - rl) if (laeuft and kes is not None and rl is not None) else None
    s = d["spreizung"]
    d["spr_bew"] = (None if s is None else "zu niedrig" if s < 3 else "zu hoch" if s > 10
                    else "gut" if 4 <= s <= 7 else "grenzwertig")
    if laeuft and q is not None and el is not None and el > 0.05 and kes is not None \
            and zul is not None and kes - zul > 0:
        d["guete"] = (q / el) / ((kes + 273.15) / (kes - zul)) * 100
    else:
        d["guete"] = None
    verd = _v(w, "verd")
    ba = (w.get("ha_betriebsart") or {}).get("v")
    if ba:                                   # echte Betriebsart 270050 aus dem HA (Text)
        ba = str(ba).strip()
        d["wpstatus"], d["wps_quelle"] = ba, "270050"
        d["strang"] = BETRIEBSART_STRANG.get(ba)
    else:                                    # Ersatz: Regel wie das alte Cockpit
        d["wpstatus"] = (None if verd is None and freq is None else
                         "Aus" if not ((verd or 0) >= 1 or laeuft) else
                         "Warmwasser" if (kes or 0) > 42 else "Heizen")
        d["wps_quelle"] = None if d["wpstatus"] is None else "abgeleitet"
        d["strang"] = {"Warmwasser": "ww", "Heizen": "hz"}.get(d["wpstatus"] or "")
    wh, sh, wv, sv = _v(w, "w_heute"), _v(w, "s_heute"), _v(w, "w_vortag"), _v(w, "s_vortag")
    d["jaz_heute"] = wh / max(sh, 0.05) if (wh is not None and sh is not None and sh > 0) else None
    d["jaz_vortag"] = wv / max(sv, 0.05) if (wv is not None and sv is not None and sv > 0) else None
    ehz, eww = _v(w, "e_hz"), _v(w, "e_ww")
    d["ww_anteil"] = eww / (ehz + eww) * 100 if (ehz is not None and eww is not None and ehz + eww > 0) else None
    hv, st = _v(w, "h_verd"), _v(w, "starts")
    d["laufzeit_takt"] = hv * 60 / st if (hv is not None and st) else None
    d["starts24"] = starts_24h
    d["estab_heute"] = estab_heute
    # Seite »Werte«: JAZ Monat/Jahr aus den Wolf-Zaehlern
    for k, wk, sk in (("jaz_monat", "w_monat", "s_monat"), ("jaz_jahr", "w_jahr", "s_jahr")):
        wv_, sv_ = _v(w, wk), _v(w, sk)
        d[k] = wv_ / sv_ if (wv_ is not None and sv_) else None
    # Schaltpunkte Heizbetrieb: Ein T_SAF < 270004, Aus > 270004 + WP011
    ks, hy = _v(w, "ksoll"), _v(w, "wp011")
    d["sp_ein"] = ks
    d["sp_aus"] = ks + hy if (ks is not None and hy is not None) else None
    return d


def fetch(vm_url: str, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    werte: dict = {}
    for lb, metrics in GROUPS.items():
        rx = "|".join(metrics.values())
        sel = f'{{__name__=~"{rx}"}}[{lb}]'
        last = _query(vm_url, f"last_over_time({sel}) keep_metric_names")
        tlast = _query(vm_url, f"tlast_over_time({sel}) keep_metric_names")
        werte.update(parse(last, tlast, metrics))
    rx = "|".join(EINST.values())
    sel = f'{{__name__=~"{rx}"}}[{EINST_LB}]'
    last = _query(vm_url, f"last_over_time({sel}) keep_metric_names")
    tchg = _query(vm_url, f"tlast_change_over_time({sel}) keep_metric_names")
    tlast = _query(vm_url, f"tlast_over_time({sel}) keep_metric_names")
    tfirst = _query(vm_url, f"tfirst_over_time({sel}) keep_metric_names")
    einst = parse(last, tchg, EINST)
    markiere_ohne_aenderung(einst, parse(last, tfirst, EINST))
    for k, w in parse(last, tlast, EINST).items():      # keine Aenderung im Fenster -> Meldung
        if w and einst.get(k) and einst[k]["t"] is None:
            einst[k]["t"] = w["t"]
    werte.update(einst)
    werte.update(ha_states())
    r = _query(vm_url, STARTS_24H_Q)
    starts_24h = round(float(r[0]["value"][1])) if r else None
    try:
        estab_heute = eheiz_heute_min(vm_url, now)
    except Exception as e:  # noqa: BLE001
        print(f"schema_live: Heizstab heute nicht berechenbar: {e}", flush=True)
        estab_heute = None
    werte["abgeleitet"] = derive(werte, starts_24h, estab_heute)
    try:
        werte["abgeleitet"]["ww_heute"] = ww_heute_kwh(vm_url, now, _v(werte, "e_ww"))
    except Exception as e:  # noqa: BLE001
        print(f"schema_live: WW heute nicht berechenbar: {e}", flush=True)
        werte["abgeleitet"]["ww_heute"] = None
    try:
        ab = now - 4 * 86400
        werte["abgeleitet"].update(ww_ladung(_export(vm_url, WW_SOLL, ab),
                                             _export(vm_url, METRICS["ww"], ab)))
    except Exception as e:  # noqa: BLE001
        print(f"schema_live: WW-Ladung nicht berechenbar: {e}", flush=True)
        werte["abgeleitet"].update(ww_soll=None, ww_max=None, ww_start=None, ww_lade_t=None)
    try:   # Verdichterstarts heute (Zuwachs 270025 seit Mitternacht)
        werte["abgeleitet"]["starts_heute"] = zuwachs_heute(vm_url, METRICS["starts"], now,
                                                            _v(werte, "starts"))
    except Exception as e:  # noqa: BLE001
        print(f"schema_live: Starts heute nicht berechenbar: {e}", flush=True)
        werte["abgeleitet"]["starts_heute"] = None
    if werte.get("ww_soll_einst"):          # eingestellter Soll 350009 statt Fenster-Wert 270008
        werte["abgeleitet"]["ww_soll"] = werte["ww_soll_einst"]["v"]
    return werte


def write(vm_url: str, target: str, now: float | None = None) -> str:
    now = time.time() if now is None else now
    data = {
        "stand": _dt.datetime.fromtimestamp(now, TZ).isoformat(timespec="seconds"),
        "stand_epoch": int(now),
        "werte": fetch(vm_url, now),
    }
    os.makedirs(target, exist_ok=True)
    path = os.path.join(target, FILENAME)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)  # atomar: die Seite liest nie eine halbe Datei
    return path


def loop(vm_url: str, target: str, running: Callable[[], bool],
         interval_s: int = INTERVAL_S) -> None:
    """Endlosschleife (eigener Thread), bis running() False liefert."""
    while running():
        try:
            write(vm_url, target)
        except Exception as e:  # noqa: BLE001
            print(f"schema_live FEHLER: {e}", flush=True)
        for _ in range(interval_s):
            if not running():
                break
            time.sleep(1)


def start_thread(vm_url: str, target: str, running: Callable[[], bool]) -> threading.Thread:
    t = threading.Thread(target=loop, args=(vm_url, target, running),
                         name="schema_live", daemon=True)
    t.start()
    return t
