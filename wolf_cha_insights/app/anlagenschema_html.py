"""Erzeugt anlagenschema.html (View »Anlagenschema«) aus docs/CHA07-Anlagenschema.svg.

Die SVG wird inline eingebettet; Elemente mit data-key="<key>" (Schluessel wie in
schema_live.METRICS) bekommen per JS die Live-Werte aus
anlagenschema_data.json (vom Add-on jede Minute geschrieben, fetch no-store,
Seite laedt alle 30 s nach). data-key="stand" zeigt den Stand.

Aufruf:  python3 anlagenschema_html.py [ziel.html]   (im Add-on: run.py beim Start)
Ziel:    /homeassistant/www/wolf/anlagenschema.html
"""
from __future__ import annotations

import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SVG = os.path.join(HERE, "anlagenschema.svg")

# key: (Nachkommastellen, Einheit) | "bin" (Ein/Aus) | "str" (Text). Messwerte aus
# werte[key] = {"v", "t"}; abgeleitete Groessen (ABG) aus werte.abgeleitet[key] (Zahl/Text).
FMT = {
    "at": (1, "°C"), "at_akt": (1, "°C"), "zul": (1, "°C"), "abl": (1, "°C"), "rl": (1, "°C"), "ww": (1, "°C"),
    "kessel": (1, "°C"), "ksoll": (1, "°C"), "saf": (1, "°C"), "msoll": (1, "°C"),
    "mvl": (1, "°C"), "freq": (0, "Hz"), "mod": (0, "%"), "q": (1, "kW"),
    "el": (2, "kW"), "fl": (1, "l/min"), "druck": (2, "bar"), "vent": (0, "U/min"),
    "zhp_pwm": (0, "%"), "estab_h": (0, "h"), "w_heute": (0, "kWh"), "s_heute": (0, "kWh"),
    "zhp": "bin", "eheiz": "bin",
    # abgeleitet (schema_live.derive, Formeln wie Cockpit)
    "cop": (1, ""), "starts24": (0, ""), "laufzeit_takt": (0, "min"),
    "jaz_heute": (1, ""), "jaz_vortag": (1, ""), "ww_anteil": (0, "%"),
    "estab_heute": (0, "min"),
    "ww_heute": (0, "kWh"),
    "ww_soll": (0, "°C"), "ww_max": (1, "°C"), "ww_start": (1, "°C"),   # letzte WW-Ladung
    # Anlage (Firmware); Regler-Einstellungen stehen auf der Seite »Werte« (werte_html.py)
    "fw_hcm": "ver", "fw_hpm": "ver", "fw_bm": "ver",
    "ha_konfig": "str", "ha_prog_ww": "str", "ha_prog_mk": "str", "ha_betriebsart": "str",
}
ABG = {"cop", "starts24", "laufzeit_takt",
       "jaz_heute", "jaz_vortag", "ww_anteil", "estab_heute", "ww_heute",
       "ww_soll", "ww_max", "ww_start"}

JS = r"""
const FMT = %FMT%;
const ABG = new Set(%ABG%);
const STALE_S = 300;   // JSON aelter als 5 min -> Stand orange markieren
function fmt(v, d) { return v.toFixed(d).replace('.', ','); }
function hhmm(t) { return new Date(t * 1000).toLocaleTimeString('de-DE', {hour: '2-digit', minute: '2-digit'}); }
function datum(t) { return new Date(t * 1000).toLocaleDateString('de-DE', {day: '2-digit', month: '2-digit', year: 'numeric'}); }
function setTip(el, txt) {
  let tt = el.querySelector('title');
  if (!tt) { tt = document.createElementNS('http://www.w3.org/2000/svg', 'title'); el.appendChild(tt); }
  tt.textContent = txt;
}
async function load() {
  const st = document.querySelector('[data-key="stand"]');
  const ts = document.querySelector('[data-key="titel_stand"]');
  try {
    const r = await fetch('anlagenschema_data.json?ts=' + Date.now(), {cache: 'no-store'});
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const d = await r.json();
    const abg = d.werte.abgeleitet || {};
    for (const [k, f] of Object.entries(FMT)) {
      const el = document.querySelector('[data-key="' + k + '"]');
      if (!el) continue;
      let v = null, t = null;
      if (ABG.has(k)) { v = abg[k]; }
      else { const w = d.werte[k]; if (w) { v = w.v; t = w.t; } }
      // Farben wie Seite »Werte«: Wert petrol, Ein gruen, Aus grau, kein Wert hellgrau
      if (el.dataset.f0 === undefined) el.dataset.f0 = el.getAttribute('fill') || '';
      const f0 = el.dataset.f0;
      const farbe = c => { if (c) el.setAttribute('fill', c); else if (f0) el.setAttribute('fill', f0); else el.removeAttribute('fill'); };
      if (v === null || v === undefined) { el.textContent = '–'; farbe('#bbbbbb'); continue; }
      farbe(f === 'bin' ? (v >= 1 ? '#15803d' : '#9ca3af') : null);
      if (f === 'bin') el.textContent = v >= 1 ? 'Ein' : 'Aus';
      else if (f === 'ver') el.textContent = String(v);   // Firmware: 1.7, nicht 1,7
      else if (f === 'str') el.textContent = v;
      else el.textContent = fmt(v, f[0]) + (f[1] ? ' ' + f[1] : '');
      if (t) setTip(el, 'letzte Änderung ' + datum(t) + ' ' + hhmm(t));
    }
    flow(abg.strang);
    bewegung(d.werte);
    gauge(abg, d.werte);
    const alt = Date.now() / 1000 - d.stand_epoch;
    const old = alt > STALE_S;
    ts.textContent = '· Stand ' + datum(d.stand_epoch) + ' ' + hhmm(d.stand_epoch) + (old ? ' (veraltet!)' : '') + ' · Auto-Update: minütlich';
    ts.setAttribute('fill', old ? '#b45309' : '#666666');
    st.textContent = 'Messwert live aus VM (Tooltip: letzte Änderung)';
  } catch (e) {
    flow(null);
    bewegung(null);
    gauge({}, {});
    ts.textContent = '· keine Live-Daten (' + e.message + ')';
    ts.setAttribute('fill', '#b45309');
  }
}
// 3-Wege-Ventil: Strang, der gerade nicht durchstroemt wird, bleibt in seiner Farbe und
// bewegt sich nur nicht (die Stroemung zeigt die Bewegung).
// Quelle: abgeleitet.strang = Betriebsart 270050 (HA-Text, Tab. 7.2.1), ersatzweise Regel
// Verdichter laeuft + T_Kessel > 42 °C = WW (schema_live.derive). Bei None: beide Straenge normal.
// Fliessbewegung: weisse, laufende Striche ueber jeder Leitung mit data-kreis, solange die
// Pumpe des Kreises laeuft (wp: 270012 ZHP, mk: 40070 Mischerkreispumpe); fest ~30 px/s.
// Der nicht durchstroemte Strang am 3-Wege-Ventil (data-inaktiv) bewegt sich nicht.
const PUMPE = {wp: 'zhp', mk: 'mkp'};
function bewegung(werte) {
  document.querySelectorAll('path[data-kreis]').forEach(p => {
    let o = p.nextElementSibling;
    if (!o || !o.classList || !o.classList.contains('fliess')) {
      o = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      o.setAttribute('d', p.getAttribute('d'));
      o.setAttribute('class', 'fliess');
      p.after(o);
    }
    const w = werte ? werte[PUMPE[p.dataset.kreis]] : null;
    const laeuft = !!(w && w.v >= 1) && !p.dataset.inaktiv;
    o.style.display = laeuft ? '' : 'none';
  });
}
function flow(strang) {
  const aktiv = (strang === 'ww' || strang === 'hz') ? strang : null;
  document.querySelectorAll('[data-flow]').forEach(p => {
    const aus = aktiv !== null && p.dataset.flow !== aktiv;
    if (aus) p.dataset.inaktiv = '1'; else delete p.dataset.inaktiv;
  });
}
// SAF-Skala: Ein = Soll 270004 (abgeleitet.sp_ein),
// Aus = Soll + WP011 (sp_aus), Zeiger = T_SAF 270029; ausserhalb der Skala hoechstens 15 px
// ueber das Ende hinaus (Wert steht trotzdem am Zeiger).
function gauge(abg, werte) {
  const q = k => document.querySelector('[data-g="' + k + '"]');
  const ein = abg.sp_ein, aus = abg.sp_aus;
  const saf = werte.saf ? werte.saf.v : null, hy = werte.wp011 ? werte.wp011.v : null;
  const ok = v => v !== null && v !== undefined;
  q('ein').textContent = ok(ein) ? fmt(ein, 1) + ' °C' : '–';
  q('aus').textContent = ok(aus) ? fmt(aus, 1) + ' °C' : '–';
  q('hyst').textContent = ok(hy) ? fmt(hy, 0) + ' K' : '–';
  const z = q('zeiger');
  if (!(ok(ein) && ok(aus) && ok(saf)) || aus <= ein) { z.style.display = 'none'; return; }
  const x0 = +z.dataset.x0, x1 = +z.dataset.x1;
  const x = Math.max(x0 - 15, Math.min(x1 + 15, x0 + (saf - ein) / (aus - ein) * (x1 - x0)));
  z.setAttribute('transform', 'translate(' + x.toFixed(1) + ',0)');
  q('saf').textContent = fmt(saf, 1) + ' °C';
  // Farbe: rot = Waermeerzeugung (Verdichter 270017 Ein, ersatzweise
  // 270048 > 3 Hz), blau = aus; unbekannt = petrol. Gilt auch waehrend der WW-Ladung.
  const vd = werte.verd ? werte.verd.v : null, fq = werte.freq ? werte.freq.v : null;
  const an = ok(vd) ? vd >= 1 : (ok(fq) ? fq > 3 : null);
  const c = an === null ? '#0f766e' : (an ? '#e02424' : '#1c8fe0');
  z.querySelectorAll('path').forEach(p => { if (p.getAttribute('fill') !== 'none' && p.getAttribute('stroke') === null) p.setAttribute('fill', c); else p.setAttribute('stroke', c); });
  q('saf').setAttribute('fill', c);
  z.querySelector('title') || z.appendChild(document.createElementNS('http://www.w3.org/2000/svg', 'title'));
  z.querySelector('title').textContent = an === null ? 'Verdichterzustand unbekannt' : (an ? 'Verdichter läuft (rot)' : 'Verdichter aus (blau)');
  z.style.display = '';
}
load();
setInterval(load, 30000);
"""


def build(svg_path: str = SVG) -> str:
    svg = open(svg_path, encoding="utf-8").read()
    keys = set(re.findall(r'data-key="([a-z0-9_]+)"', svg))
    missing = (set(FMT) | {"stand", "titel_stand"}) - keys
    if not ('data-flow="ww"' in svg and 'data-flow="hz"' in svg):
        missing.add("data-flow ww/hz")
    if not ('data-kreis="wp"' in svg and 'data-kreis="mk"' in svg):
        missing.add("data-kreis wp/mk")
    missing |= {f"data-g {g}" for g in ("ein", "aus", "hyst", "zeiger", "saf")
                if f'data-g="{g}"' not in svg}
    if missing:
        raise SystemExit(f"data-key fehlt im SVG: {sorted(missing)}")
    # Schriftliste: Helvetica (Mac), Arial (Windows), metrikgleiche Ersatzschriften (Linux);
    # sonst nimmt Chromium/Linux DejaVu Sans (breiter) und Beschriftung/Wert ueberlappen.
    svg = svg.replace("<svg ", '<svg style="width:100%;height:auto;display:block;'
                      "font-family:Helvetica,Arial,'Nimbus Sans','Liberation Sans',sans-serif\" ", 1)
    fmt_js = "{" + ", ".join(
        f'"{k}": "{f}"' if isinstance(f, str) else f'"{k}": [{f[0]}, "{f[1]}"]'
        for k, f in FMT.items()) + "}"
    return (
        "<!DOCTYPE html>\n<html lang=\"de\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        "<title>Wolf CHA-07 Live-Schema</title>"
        "<style>html,body{margin:0;padding:0;background:#fff}"
        ".fliess{fill:none;stroke:#fff;stroke-width:2;stroke-opacity:.85;stroke-linecap:round;"
        "stroke-dasharray:4 14;pointer-events:none;animation:fliess .6s linear infinite}"
        "@keyframes fliess{to{stroke-dashoffset:-18}}"
        "@media (prefers-reduced-motion:reduce){.fliess{animation:none}}"
        "</style></head><body>\n"
        + svg + "\n<script>" + JS.replace("%FMT%", fmt_js).replace("%ABG%", str(sorted(ABG)).replace("'", '"')) + "</script>\n</body></html>\n"
    )


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "_test", "schema", "anlagenschema.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(build())
    print("geschrieben:", out)
