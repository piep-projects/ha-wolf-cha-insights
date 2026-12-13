"""Zentrale Konfiguration (Metriknamen, VM-URL, Parameter).

Hausspezifisches kommt aus den Add-on-Optionen (/data/options.json, im Test per
Umgebungsvariable WOLF_OPTIONS auf eine andere Datei umzulenken). Ohne Datei gelten
die Standardwerte unten.

Metriknamen: HA -> VictoriaMetrics legt je Entitaet eine Reihe <entity_id>_value an
(z. B. sensor.wolfcha07_cha_0x3_270006_kesseltemperatur_value). Die Namen enthalten
Punkte -> in MetricsQL stets als {__name__="..."} selektieren.
"""
from __future__ import annotations

import json as _json
import os as _os


def _lade_optionen() -> dict:
    try:
        with open(_os.environ.get("WOLF_OPTIONS", "/data/options.json")) as f:
            return _json.load(f)
    except (OSError, ValueError):
        return {}


OPT = _lade_optionen()

VM_URL = OPT.get("vm_url", "http://localhost:8428")
# ism7mqtt-Geraetename = Anfang aller Wolf-Entitaeten (sensor.<PREFIX>_cha_0x3_...)
PREFIX = OPT.get("entity_prefix", "wolfcha07")

# --- Metriknamen (exakt) ---------------------------------------------------
M = {
    "heiz":      f"sensor.{PREFIX}_cha_0x3_270046_heizleistung_value",            # therm. Heizleistung [kW]
    "kessel":    f"sensor.{PREFIX}_cha_0x3_270006_kesseltemperatur_value",         # WP-Austritt; WW lädt ~50°C, FBH ~30-37°C
    "leist":     f"sensor.{PREFIX}_cha_0x3_270049_leistungsaufnahme_wp_ehz_value",# el. Aufnahme WP+EHZ [kW]
    "zuluft":    f"sensor.{PREFIX}_cha_0x3_270040_zulufttemperatur_value",        # Referenz-Aussentemp (WP-Eingang) [°C]
    "verdichter": f"binary_sensor.{PREFIX}_cha_0x3_270017_verdichter_value",      # 0/1
    "vorlauf":   f"sensor.{PREFIX}_mk_bm2_0x85_360011_vorlauftemperatur_value",   # Mischerkreis-Vorlauf Ist [°C]
    "ruecklauf": f"sensor.{PREFIX}_cha_0x3_270009_ruecklauftemperatur_value",     # [°C]
    "sammler":   f"sensor.{PREFIX}_cha_0x3_270029_sammlertemperatur_value",       # T_SAF Trennspeicher; Regelgroesse Heiz-Ein/Aus (Konfig 11)
    "ww_temp":   f"sensor.{PREFIX}_cha_0x3_270007_warmwassertemperatur_value",    # WW Ist [°C]
    "freq":      f"sensor.{PREFIX}_cha_0x3_270048_verdichterfrequenz_value",      # [Hz]
    "kessel_soll": f"sensor.{PREFIX}_cha_0x3_270004_kesselsolltemperatur_value",  # Anforderungs-Soll des Reglers [°C]
    "mischer_soll": f"sensor.{PREFIX}_mm_0x51_40004_mischersolltemperatur_value", # Heizkurven-Soll Mischerkreis [°C]
    "mischer_vf": f"sensor.{PREFIX}_mm_0x51_40027_analogeingang_vorlauffuehler_vf_value",  # Vorlauf Ist am MM [°C]
    "at_gem":    f"sensor.{PREFIX}_mk_bm2_0x85_360001_gemittelte_aussentemperatur_value",  # Fuehrungsgroesse Heizkurve [°C]
    "mod":       f"sensor.{PREFIX}_cha_0x3_270010_aktuelle_leistungsvorgabe_verdichter_value",  # Modulation [%]
    # kumulierte Zaehler (resettend) fuer Energie/JAZ
    "w_tag":     f"sensor.{PREFIX}_cha_0x3_270161_erzeugte_waermemenge_aktueller_tag_value",
    "v_tag":     f"sensor.{PREFIX}_cha_0x3_270160_verbrauch_aktueller_tag_value",
    "ww_kwh":    f"sensor.{PREFIX}_cha_0x3_270060_energiemenge_ww_value",         # monoton, lifetime
    # monotone lifetime-Zaehler fuer Taktung/Bilanz (Tagesdelta = Wert/Tag)
    "starts":    f"sensor.{PREFIX}_cha_0x3_270025_verdichterstarts_value",        # Verdichterstarts kumul.
    "betr_h":    f"sensor.{PREFIX}_cha_0x3_270027_betriebsstunden_verdichter_value",  # Betriebsstd kumul.
    "eheiz_h":   f"sensor.{PREFIX}_cha_0x3_270038_betriebsstunden_eheizung_value",    # E-Heizstab Std kumul.
    "hz_kwh":    f"sensor.{PREFIX}_cha_0x3_270059_energiemenge_hz_value",          # HZ-Waerme kumul.
    "durchfluss": f"sensor.{PREFIX}_cha_0x3_270028_heizkreisdurchfluss_value",    # WP-Kreis [l/min]
    # Betriebsart Heizgeraet 270050 als Zahl (Wolf CHA-07/10 Fachkraft 07/2026 Tab. 7.2.1,
    # 6 = Abtaubetrieb). Kommt aus dem optionalen Template-Sensor extras/betriebsart_nr.yaml;
    # die ism7-Entitaet selbst ist Text und liegt in VM nur flach = 0. Fehlt sie: Abtauung
    # per Heuristik (Heizleistung < 0).
    "betriebsart": (OPT.get("betriebsart_entity") or "sensor.wolf_cha_betriebsart_nr") + "_value",
}

# --- Regler-Umstellungen (Phasen in »Wirkung je Tag«) -----------------------
# Option "umstellungen": Liste {zeit: ISO mit Zeitzone, text: kurz}, z. B.
# {zeit: "2026-11-03T13:46:37+01:00", text: "WP011 5->8 K"}. Leer = eine Phase.
UMSTELLUNGEN = [(u["zeit"], u["text"]) for u in OPT.get("umstellungen", [])]

# Fuehrende Heizkurve fuer die Schaltlinien der »Taktung«: Konfig 11 = direkter Heizkreis
# DHK_BM-2 (3400xx), Konfig 12 = Mischerkurve MK_BM-2 (3600xx; 270004 folgt 40004).
# Option "anlagenkonfiguration" (11|12), bei einem Wechsel 11 -> 12 Zeitpunkt in "konfig12_ab".
_KONFIG = int(OPT.get("anlagenkonfiguration", 12))
KONFIG12_AB = (OPT.get("konfig12_ab") or "2000-01-01T00:00:00Z") if _KONFIG == 12 else "2100-01-01T00:00:00Z"

# Referenzraeume fuer »Wirkung je Tag« (Ist - Soll je Tag), Option "raeume":
# Liste {name, ist, soll} mit Entitaets-IDs, z. B. {name: Wohnzimmer,
# ist: sensor.temperatur_wohnzimmer, soll: sensor.soll_temperatur_wohnzimmer}. Leer = keine Spalte.
RAEUME = [(r["name"], r["ist"], r["soll"]) for r in OPT.get("raeume", [])]

# --- Taktungs-Richtwerte (CHA-07-spezifisch; siehe docs/CHA07-Kennzahlen-Katalog.md) ---
# Bestaetigt 2026-06-30: gegenueber Generik-Literatur (<=30) verschaerft, da die
# modulierende R290-CHA-07 mit Ø-Laufzeit ~77 min sehr ruhig laeuft.
TAKT_STARTS_TAG_GUT = 10      # <10 gruen, 10-30 gelb, >30 rot (Heizperiode)
TAKT_STARTS_TAG_KRIT = 30
TAKT_LAUFZEIT_MIN_GUT = 15    # >= gut (min/Takt)
TAKT_LAUFZEIT_MIN_KRIT = 5    # < kritisch

# --- Takt-Rekonstruktion aus Verdichterfrequenz (270048) -------------------
# Fehlen die nativen Zaehler 270025/270027 fuer einen Zeitraum (z. B. nachgeladene
# HA-Langzeitstatistik ohne diese Zaehler), wird die Taktung aus der Frequenz
# rekonstruiert: freq > MIN_FREQ_HZ = Verdichter laeuft, Off->On-Flanke = ein Takt.
# Im Stundenraster sind die Starts dann eine UNTERGRENZE (Sub-Stunden-Zyklen
# unsichtbar), die Laufzeit eine gute Schaetzung. Validiert an 11 Tagen mit beiden
# Quellen: 7 vs 8 Starts, 6,6 vs 8,0 h.
MIN_FREQ_HZ = 3.0             # darueber gilt der Verdichter als laufend
TAKT_REK_STEP_S = 900         # 15-min-Raster der Rekonstruktion
TAKT_REK_LOOKBACK = "65m"     # >1 h: fuellt das Stundenraster der Backfill-Saison
# Ab hier native Zaehler 270025/270027 in VM; davor Takte aus 270048 rekonstruieren
# (z. B. bei nachgeladener Historie ohne Zaehler). Option "native_zaehler_ab".
TAKT_NATIVE_START = OPT.get("native_zaehler_ab") or "2000-01-01T00:00:00Z"

# --- Heizsaison-Default (nur Kommandozeile takt_rekonstruktion.py) --------
SEASON_START = "2026-01-01T00:00:00Z"
SEASON_END = "2026-04-30T00:00:00Z"

# --- Sampling / Filter -----------------------------------------------------
STEP_S = 600          # 10-min-Raster fuer query_range
LOOKBACK = "15m"      # last_over_time-Fenster (event-basiertes Sampling fuellen)
# Verdichterfrequenz 270048, Modulation 270010 und Leistung 270049 meldet ism7 NUR bei
# Aenderung; ein Stopp wird als Wert 0 gemeldet. Im modulierenden Dauerlauf (konstant
# 25 Hz) liegen bis zu ~170 min zwischen zwei Meldungen -> mit 15m wurden Luecken als
# Stopp gezaehlt (06.11.2026: 23 statt 4 Starts). 4h stimmt 22.10.-07.11.2026 an allen
# Tagen exakt mit dem nativen Zaehler 270025. Restrisiko: faellt die Datenuebertragung
# aus, gilt ein laufender Verdichter bis zu 4 h weiter als laufend.
EVENT_LOOKBACK = "4h"
MIN_EL_KW = 0.10      # unterhalb gilt Verdichter als aus / Division unsicher
MIN_HEAT_KW = 0.10
COP_CLIP = 8.0        # COP-Ausreisser kappen
# --- Abtauung (Heizpanel »Taktung«, seit 24.11.2026) ------------------------
# Fuehrend: Betriebsart 270050 = 6 (Template-Sensor, sobald in VM). Davor/sonst
# Heuristik: Heizleistung 270046 < 0 bei laufendem Verdichter, >= ABTAU_MIN_MIN Minuten.
# 1-min-Bloecke kommen taeglich ~13:31 beim Umschalten auf WW (keine Abtauung);
# echte Abtauungen 15.10.-24.11.2026: 4-8 min (55 Bloecke), WP074 max. 15 min.
BETRIEBSART_ABTAU = 6
ABTAU_MIN_MIN = 3
WW_KESSEL_THR = 42.0  # °C: Kesseltemp darueber = WW-Bereitung (FBH-Heizen bleibt <~37°C)

# --- Heizkurve (Vorlauf ueber Aussentemp) ---------------------------------
# Effizienz-Baender nach Steilheit S der Kennlinie
#   T_V = T_soll + N + S * (T_soll - T_A)^0.8
# gruen S<=HK_S_GRUEN (hocheffizient, moderne FBH), orange bis HK_S_ORANGE
# (Niedertemp.-Heizkoerper/teilsaniert), rot darueber (ineffizient/Altbau).
HK_T_SOLL = 20.0      # angenommene Raum-Solltemperatur [°C]
HK_NIVEAU = 0.0       # Parallelverschiebung N
HK_S_GRUEN = 0.4      # Steilheit-Grenze gruen/orange
HK_S_ORANGE = 0.8     # Steilheit-Grenze orange/rot
HK_AT_MAX = 14.0      # °C: oberhalb dominiert WW -> kein Heizpunkt
HK_WW_KESSEL_MIN = 42.0  # °C: WP-Austritt 270006 darueber = WW-Ladung -> kein Heizpunkt
# (gleiche Heuristik wie WP-Status im Cockpit). Ersetzt HK_SPREAD_MIN (360011-270009 > 1 K):
# 360011 liegt hinter dem Trennspeicher, die Differenz ist im Heizbetrieb negativ
# (Median -3,6 K Okt/Nov 2026) -> Filter verwarf 98 % der Heizpunkte (Fix 03.11.2026).

# --- Heiz-Schalthysterese (Konfig 11: Trennspeicher, Regelgroesse T_Sammler 270029)
# Regler-Einstellungen (ism7). Verdichter Ein bei T_SAF <
# Kessel-Soll, Aus bei T_SAF > Kessel-Soll + Hysterese Heizbetrieb. Heizkurve bis
# Konfig 11 = direkter Heizkreis DHK_BM-2 (3400xx); ab Konfig 12 (KONFIG12_AB) fuehrt
# die Mischerkurve 3600xx (P_MK, 270004 = 40004 gemessen ±0,1 K). DHK: Gerade durch
# (Startpunkt | Sockeltemp) und (Normaussentemp | Vorlauftemp), Fuehrungsgroesse =
# gemittelte Aussentemp 360001 (an 270004 verifiziert ±0,1 K).
P_HZ = {
    "hk_sockel":  f"number.{PREFIX}_dhk_bm2_0x30_340012_sockeltemperatur_heizkurve_value",
    "hk_start":   f"number.{PREFIX}_dhk_bm2_0x30_340013_startpunkt_heizkurve_value",
    "hk_norm_at": f"number.{PREFIX}_dhk_bm2_0x30_340014_normaussentemperatur_heizkurve_value",
    "hk_vl":      f"number.{PREFIX}_dhk_bm2_0x30_340015_vorlauftemperatur_heizkurve_value",
    "tk_min":     f"number.{PREFIX}_cha_0x3_270083_kesselminimaltemp_tkmin_value",
    "ueberh":     f"number.{PREFIX}_cha_0x3_270074_temperaturueberhoehung_sammler_value",
    "hyst":       f"number.{PREFIX}_cha_0x3_270076_hysterese_heizbetrieb_value",
    "max_starts": f"number.{PREFIX}_cha_0x3_270143_verdichter_max_starts_pro_stunde_value",
}
P_LOOKBACK = "7d"     # Einstellungen werden nur ~taeglich gemeldet
# --- Mischerkreis (MM 0x51 + Mischerkurve MK_BM-2 3600xx) -------------------
# Mischerkurve = Gerade wie DHK, nach unten auf Sockeltemp begrenzt, dazu TV-min/
# TV-max (40005/40006). Am gemeldeten Mischer-Soll 40004 belegt: 15.10.-07.11.2026
# Median +0,05 K, max. 0,17 K. 40004 = 5 °C heisst: keine Anforderung (MISCHER_SOLL_AUS).
P_MK = {
    "mk_sockel":  f"number.{PREFIX}_mk_bm2_0x85_360012_sockeltemperatur_heizkurve_value",
    "mk_start":   f"number.{PREFIX}_mk_bm2_0x85_360013_startpunkt_heizkurve_value",
    "mk_norm_at": f"number.{PREFIX}_mk_bm2_0x85_360014_normaussentemperatur_heizkurve_value",
    "mk_vl":      f"number.{PREFIX}_mk_bm2_0x85_360015_vorlauftemperatur_heizkurve_value",
    "mk_tvmin":   f"number.{PREFIX}_mm_0x51_40005_minimalbegrenzung_mischerkreis_tvmin_value",
    "mk_tvmax":   f"number.{PREFIX}_mm_0x51_40006_maximalbegrenzung_mischerkreis_tvmax_value",
    "mk_pumpe":   f"binary_sensor.{PREFIX}_mm_0x51_40070_mischerkreispumpe_value",
}
MISCHER_SOLL_AUS = 5.5   # 40004 <= dieser Wert: keine Anforderung (Regler meldet 5 °C)
# Mit Anforderung liegt 40004 auf der Mischerkurve, also >= Sockeltemp (20 °C). Werte
# dazwischen sind Stundenmittel im Backfill (Jan-20.05.) beim Sommer-Umschalten ->
# vor Pumpendaten (40070 ab 21.05.) zaehlt Regelabweichung erst ab diesem Soll.
MISCHER_SOLL_LAUF = 15.0

# Ersatzwerte, falls die DHK-Heizkurve in VM (noch) fehlt; leer = keine Linie in dem Zeitraum.
DHK_FALLBACK: dict = {}

# --- COP-Kennfeld-Bins (Aussentemp) ---------------------------------------
BIN_MIN = -15.0
BIN_MAX = 20.0
BIN_WIDTH = 1.0

# --- Referenzwerte fuer Kennfeld-Vergleich --------------------------------
# Wolf CHA-07 Datenblatt, Nenn-COP nach EN 14511 bei VL 35 °C (Heizfall).
# Quelle: Wolf SHK-Profi-Info CHA-Monoblock; A2/A7/A-7/A10 gegen heizungs-
# discount24/heima24 gegengeprueft. Kein offizieller W55-Punkt fuer WW publiziert
# -> WW wird ausschliesslich gegen Carnot/Guetegrad verglichen.
DATASHEET_W35 = {-7.0: 2.73, 2.0: 4.54, 7.0: 5.47, 10.0: 5.88}
# Realistischer Guetegrad-Korridor (COP/Carnot) moderner Inverter-L/W-WP.
GUETE_BAND = (0.45, 0.55)

# Ausgabeverzeichnis fuer PNGs/Reports (am Paketverzeichnis verankert, cwd-unabhaengig)
import os as _os
OUTPUT_DIR = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "output")
