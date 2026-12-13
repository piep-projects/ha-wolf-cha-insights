"""Erzeugt werte.html (Dashboard-Seite »Werte«): Werteliste in vier Karten
(Anlage & Status, Verdichter, Verbrauch & Energie, Temperaturen) samt Regler-Einstellungen.

Datenquelle wie das Schema: anlagenschema_data.json (Add-on schema_live.py, jede
Minute aus VM bzw. Textwerte aus der HA-API), Seite laedt alle 30 s nach.
Einstellungen stehen dort, wo sie wirken, und sind markiert (lila Rand, ⚙,
„seit“ = letzte echte Aenderung). Messwerte: Tooltip = letzte Meldung.

Aufruf:  python3 werte_html.py [ziel.html]   (im Add-on: run.py beim Start)
Ziel:    /homeassistant/www/wolf/werte.html
"""
from __future__ import annotations

import html
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# Wert: (key, Kopf, Format, Art). Format: (Nachkommastellen, Einheit) | "bin" | "str" | "ver".
# Art: "m" Messwert, "e" Einstellung, "a" abgeleitet (werte.abgeleitet), "h" HA-Text.
# Kopf: "ID [WPnnn] Text" — die fuehrende Zahl wird lila gesetzt.
def M(k, kopf, f, art="m"):
    return {"k": k, "kopf": kopf, "f": f, "art": art}


KARTEN = [
    ("Anlage & Status", "#6b7280", [
        (None, [
            ("Anlagenkonfiguration", [M("ha_konfig", "270067 WP001", "str", "h")]),
            ("Betriebsart Heizgerät", [M("ha_betriebsart", "270050", "str", "h")]),
            ("Anlagendruck", [M("druck", "270030", (2, "bar"))]),
            ("Mischerkreis MK_BM-2", [M("ha_mk_anf", "360004 Anforderung", "str", "h"),
                                      M("ha_mk_status", "360005 Status", "str", "h"),
                                      M("ha_mischer", "40002 Mischermotor", "str", "h")]),
            ("Programmwahl", [M("ha_prog_ww", "350012 Warmwasser", "str", "h"),
                              M("ha_prog_mk", "360051 Heizkreis", "str", "h")]),
            ("Absenkung", [M("sparfaktor", "360006 Sparfaktor", (0, ""), "e")]),
            ("Firmware", [M("fw_hcm", "270022 HCM-4", "ver"), M("fw_hpm", "270023 HPM-2", "ver"),
                          M("fw_bm", "220134 BM-2", "ver")]),
        ]),
    ]),
    ("Temperaturen", "#0f766e", [
        ("Außen", [
            ("Außentemperatur", [M("at_akt", "220103 Ist", (1, "°C")),
                                 M("at", "360001 gemittelt", (1, "°C")),
                                 M("at_zeitraum", "220022 A04 über", (0, "h"), "e")]),
            ("Außeneinheit Luft", [M("zul", "270040 Zuluft", (1, "°C")),
                                   M("abl", "270043 Abluft", (1, "°C"))]),
        ]),
        ("WP-Kreis (vor Trennspeicher)", [
            ("WP-Vorlauf / Rücklauf", [M("kessel", "270006 Vorlauf", (1, "°C")),
                                       M("rl", "270009 Rücklauf", (1, "°C")),
                                       M("wp010", "270075 WP010 Sollspreizung", (0, "K"), "e")]),
            ("Kessel-Grenzen", [M("tkmin", "270083 TK-min", (0, "°C"), "e"),
                                M("tvmax_hz", "270082 TV-max HZ", (0, "°C"), "e")]),
            ("Sammler T_SAF (Regelgröße)", [M("saf", "270029 Ist", (1, "°C")),
                                            M("sp_ein", "Ein < 270004 Soll", (1, "°C"), "a"),
                                            M("sp_aus", "Aus > Soll + WP011", (1, "°C"), "a")]),
            ("Schaltung Heizbetrieb", [M("wp011", "270076 WP011 Hysterese", (0, "K"), "e"),
                                       M("wp009", "270074 WP009 Kesselübertemperatur", (1, "K"), "e"),
                                       M("wp012", "270077 WP012 Nachlauf ZHP", (0, "min"), "e")]),
            ("Durchfluss / Pumpe", [M("fl", "270028 Durchfluss", (1, "l/min")),
                                    M("zhp", "270012 ZHP", "bin"),
                                    M("zhp_pwm", "270035 ZHP", (0, "%"))]),
        ]),
        ("Mischerkreis FBH (nach Trennspeicher)", [
            ("Mischer-Vorlauf", [M("mvl", "360011 Ist", (1, "°C")),
                                 M("msoll", "40004 Soll", (1, "°C")),
                                 M("mkp", "40070 Pumpe", "bin")]),
            ("Heizkurve MK_BM-2", [M("mk_sockel", "360012 Sockel", (0, "°C"), "e"),
                                   M("mk_start", "360013 Start-AT", (0, "°C"), "e"),
                                   M("mk_vl", "360015 Auslegung", (0, "°C"), "e"),
                                   M("mk_norm_at", "360014 Norm-AT", (0, "°C"), "e")]),
            ("Begrenzung / Korrektur", [M("mk_tvmin", "40005 TV-min", (0, "°C"), "e"),
                                        M("mk_tvmax", "40006 TV-max", (0, "°C"), "e"),
                                        M("sollkorr", "360029 Korrektur", (1, "K"), "e"),
                                        M("hk_abstand", "40007 Kurvenabstand", (0, ""), "e")]),
        ]),
        ("Warmwasser", [
            ("Warmwasser", [M("ww", "270007 Ist", (1, "°C")),
                            M("ww_soll_einst", "350009 Soll eingestellt", (0, "°C"), "e"),
                            M("ww_min", "220028 Minimal", (0, "°C"), "e")]),
        ]),
    ]),
    ("Verbrauch & Energie", "#15803d", [
        (None, [
            ("Aktuelle Leistung", [M("cop", "COP", (1, ""), "a"),
                                   M("el", "270049 Aufnahme", (2, "kW")),
                                   M("q", "270046 Heizleistung", (1, "kW"))]),
            ("Strom (kWh)", [M("s_heute", "270160 Tag", (0, "")), M("s_monat", "270162 Monat", (0, "")),
                             M("s_jahr", "270164 Jahr", (0, "")), M("s_vorjahr", "270166 Vorjahr", (0, ""))]),
            ("Wärme (kWh)", [M("w_heute", "270161 Tag", (0, "")), M("w_monat", "270163 Monat", (0, "")),
                             M("w_jahr", "270165 Jahr", (0, "")), M("w_vorjahr", "270167 Vorjahr", (0, ""))]),
            ("Arbeitszahl", [M("jaz_heute", "Tag", (1, ""), "a"), M("jaz_monat", "Monat", (1, ""), "a"),
                             M("jaz_jahr", "Jahr", (1, ""), "a"), M("jaz_vorjahr", "270173 Vorjahr", (1, ""))]),
            ("Wärmemenge gesamt (kWh)", [M("e_hz", "270059 Heizung", (0, "")),
                                         M("e_ww", "270060 Warmwasser", (0, ""))]),
            ("E-Heizung", [M("eheiz", "270016", "bin"),
                           M("estab_h", "270038 gesamt", (0, "h")),
                           M("estab_heute", "heute", (0, "min"), "a"),
                           M("wp091", "270116 WP091 Bivalenzpunkt", (0, "°C"), "e")]),
        ]),
    ]),
    ("Verdichter", "#e02424", [
        (None, [
            ("Status", [M("verd", "270017 Verdichter", "bin"),
                        M("ha_verd_status", "270051 Status", "str", "h"),
                        M("ha_verd_ba", "270146 Betriebsart", "str", "h")]),
            ("Leistung", [M("freq", "270048 Frequenz", (0, "Hz")),
                          M("mod", "270010 Leistungsvorgabe", (0, "%"))]),
            ("Leistungsgrenzen", [M("wp066", "270109 WP066 Nachtbetrieb", "bin", "e"),
                                  M("wp065", "270108 WP065 Limit Tag", (0, "%"), "e"),
                                  M("wp064", "270107 WP064 Limit Nacht", (0, "%"), "e")]),
            ("Laufzeit", [M("h_verd", "270027 Betriebsstunden", (0, "h")),
                          M("starts", "270025 Starts gesamt", (0, "")),
                          M("starts_heute", "Starts heute", (0, ""), "a"),
                          M("max_starts", "270143 max. Starts/h", (0, ""), "e")]),
            ("Außeneinheit Ventilator", [M("vent", "270047 Drehzahl", (0, "U/min"))]),
        ]),
    ]),
]


# Anordnung: alle Karten untereinander, Temperaturen zuletzt.
OBEN = ["Anlage & Status", "Verdichter", "Verbrauch & Energie"]
UNTEN = ["Temperaturen"]


def _kopf(k: str) -> str:
    teile = k.split(" ", 1)
    if teile[0].isdigit():
        rest = teile[1] if len(teile) > 1 else ""
        wp = ""
        if rest.startswith(("WP", "A0")) and rest.split(" ", 1)[0][2:].isdigit():
            wp, _, rest = rest.partition(" ")
            wp = f' <span class="wp">{html.escape(wp)}</span>'
        rest = f" {html.escape(rest)}" if rest else ""
        return f'<span class="id">{teile[0]}</span>{wp}{rest}'
    return html.escape(k)


def _zelle(m: dict) -> str:
    f = m["f"]
    fj = html.escape(json.dumps(f if isinstance(f, str) else list(f)))
    cls = "z e" if m["art"] == "e" else "z"
    gear = '<span class="gear" title="Einstellung">⚙</span>' if m["art"] == "e" else ""
    seit = ' <span class="seit" data-seit="1"></span>' if m["art"] == "e" else ""
    # einzeilig: "⚙ 360006 Sparfaktor: 10 seit 21.06.26"
    return (f'<span class="{cls}"><span class="kopf">{gear}{_kopf(m["kopf"])}:</span> '
            f'<span class="wert" data-k="{m["k"]}" data-f="{fj}" data-art="{m["art"]}">–</span>{seit}</span>')


def keys() -> set[str]:
    return {m["k"] for _, _, abschn in KARTEN for _, zeilen in abschn for _, ms in zeilen for m in ms}


def build() -> str:
    karten = []
    for titel, _farbe, abschnitte in KARTEN:   # Farbe derzeit ungenutzt (neutral)
        body = []
        for ab, zeilen in abschnitte:
            if ab:
                body.append(f'<div class="ab">{html.escape(ab)}</div>')
            for name, ms in zeilen:
                alle_e = all(m["art"] == "e" for m in ms)
                body.append(f'<div class="zeile{" einst" if alle_e else ""}"><div class="name">'
                            f'{html.escape(name)}</div><div class="werte">'
                            + "".join(_zelle(m) for m in ms) + "</div></div>")
        karten.append(f'<section class="karte"><h2>{html.escape(titel)}</h2>'
                      + "".join(body) + "</section>")
    k = dict(zip([t for t, _, _ in KARTEN], karten))
    return (HTML_KOPF + '<header><h1>Wolf CHA-07 · Werte <span id="stand"></span></h1>'
            '<div class="leg"><span class="lm"><span class="id">270006</span> ID</span>'
            '<span class="lm"><span class="wp">WP010</span> Parameter am Wolf-Display</span>'
            '<span class="lm"><span class="lwert">31,5 °C</span> Messwert (Tooltip: letzte Meldung)</span>'
            '<span class="lm"><span class="lein">⚙ 8 K</span> Einstellung, „seit“ = letzte Änderung</span>'
            '<span class="lm">– = kein Wert</span></div></header>'
            '<main>' + "".join(k[t] for t in OBEN + UNTEN) + '</main><script>' + JS + '</script></body></html>\n')


HTML_KOPF = """<!DOCTYPE html>
<html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Wolf CHA-07 Werte</title>
<style>
html,body{margin:0;padding:0;background:#f6f7f9;color:#222;
  font-family:Helvetica,Arial,'Nimbus Sans','Liberation Sans',sans-serif;font-size:13px}
header{padding:10px 16px 4px}
h1{font-size:16px;margin:0 0 6px}
#stand{font-weight:400;color:#666;font-size:13px}
#stand.alt{color:#b45309}
.leg{display:flex;flex-wrap:wrap;gap:4px 18px;color:#555;font-size:11px}
.lwert{color:#0f766e;font-weight:700}
.lein{color:#5b21b6;font-weight:700}
main{display:flex;flex-direction:column;gap:10px;padding:6px 16px 16px}
.karte{background:#fff;border-radius:8px;border:1px solid #e5e7eb;padding:2px 12px 6px}
h2{font-size:14px;margin:6px 0 2px;color:#111}
.ab{margin:8px 0 0;padding:1px 0 1px 8px;border-left:3px solid #d1d5db;font-weight:700;
  font-size:12px;color:#444;background:#f3f4f6}
.zeile{display:flex;gap:10px;align-items:baseline;padding:4px 0;border-bottom:1px solid #f0f1f3}
.zeile:last-child{border-bottom:0}
.name{flex:0 0 190px;font-weight:700;color:#222}
.werte{flex:1;display:flex;flex-wrap:wrap;gap:2px 18px}
.z{display:inline-flex;flex-wrap:wrap;column-gap:4px;align-items:baseline}
.z>span{white-space:nowrap}
.kopf{color:#222}
.id{color:#5b21b6;font-weight:700}
.wp{color:#5b21b6}
.gear{color:#7c3aed;margin-right:2px}
.wert{font-weight:700;color:#0f766e}
.z.e .wert{color:#5b21b6}
.wert.ein{color:#15803d}
.wert.aus{color:#9ca3af}
.wert.leer{color:#bbb;font-weight:400}
.seit{color:#222;font-size:11px}
@media (max-width:560px){main{padding:6px}.name{flex-basis:100%}
  .zeile{flex-wrap:wrap}}
</style></head><body>
"""

JS = r"""
const STALE_S = 300;
function fmt(v, d) { return Number(v).toFixed(d).replace('.', ','); }
function zeit(t) { const d = new Date(t * 1000);
  return d.toLocaleDateString('de-DE', {day: '2-digit', month: '2-digit', year: 'numeric'}) + ' ' +
         d.toLocaleTimeString('de-DE', {hour: '2-digit', minute: '2-digit'}); }
function kurz(t) { return new Date(t * 1000).toLocaleDateString('de-DE', {day: '2-digit', month: '2-digit', year: '2-digit'}); }
async function load() {
  const st = document.getElementById('stand');
  try {
    const r = await fetch('anlagenschema_data.json?ts=' + Date.now(), {cache: 'no-store'});
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const d = await r.json();
    const w = d.werte, abg = w.abgeleitet || {};
    if (!w.ha_betriebsart && abg.wpstatus) w.ha_betriebsart = {v: abg.wpstatus + ' (abgeleitet)', t: null};
    document.querySelectorAll('[data-k]').forEach(el => {
      const k = el.dataset.k, f = JSON.parse(el.dataset.f), art = el.dataset.art;
      let v = null, t = null;
      if (art === 'a') v = abg[k];
      else if (w[k]) { v = w[k].v; t = w[k].t; }
      el.className = 'wert';
      const seit = el.parentElement.querySelector('[data-seit]');
      if (v === null || v === undefined) {
        el.textContent = '–'; el.classList.add('leer');
        el.title = art === 'h' ? 'Textwert aus der HA-API: Entität nicht gefunden' : 'kein Wert';
        if (seit) seit.textContent = '';
        return;
      }
      if (f === 'bin') { const ein = v >= 1; el.textContent = ein ? 'Ein' : 'Aus'; el.classList.add(ein ? 'ein' : 'aus'); }
      else if (f === 'str' || f === 'ver') el.textContent = String(v);
      else el.textContent = fmt(v, f[0]) + (f[1] ? ' ' + f[1] : '');
      const vor = !!(w[k] && w[k].t_vor);   // keine Aenderung seit Datenbeginn in VM
      el.title = t ? (vor ? 'unverändert seit Datenbeginn in VM ' : art === 'e' ? 'letzte Änderung ' : 'letzte Meldung ') + zeit(t)
                   : (art === 'a' ? 'berechnet' : '');
      if (seit) seit.textContent = t ? 'seit ' + kurz(t) : '';   // Tooltip sagt, ob unveraendert seit Datenbeginn
    });
    const alt = Date.now() / 1000 - d.stand_epoch > STALE_S;
    st.textContent = '· Stand ' + zeit(d.stand_epoch) + (alt ? ' (veraltet!)' : '') + ' · Auto-Update: minütlich';
    st.className = alt ? 'alt' : '';
  } catch (e) {
    st.textContent = '· keine Live-Daten (' + e.message + ')'; st.className = 'alt';
  }
}
load();
setInterval(load, 30000);
"""


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "_test", "werte", "werte.html")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(build())
    print("geschrieben:", out)
