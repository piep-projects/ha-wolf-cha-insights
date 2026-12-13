"""Statischer Dropdown-Wrapper: eine HTML mit <select>, die per inneren iframe
zwischen den Perioden-Reports umschaltet.

Bewusst ohne Plotly/Custom-Cards: die Perioden-HTMLs (report_<p>.html bzw.
neu_<p>.html) bleiben unveraendert; der Wrapper laedt sie relativ aus demselben
Verzeichnis (/local/wolf/). So loest *ein* HA-iframe-View mehrere Tabs ab.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime
from zoneinfo import ZoneInfo

LABELS = {"tag": "Tag", "woche": "Woche", "monat": "Monat", "jahr": "Jahr"}

_HTML = """<!doctype html>
<html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
 html,body{{margin:0;height:100%;font-family:Inter,Segoe UI,sans-serif;background:#fff}}
 .bar{{padding:8px 12px;display:flex;gap:10px;align-items:center;
   border-bottom:1px solid #edf2f7;position:sticky;top:0;background:#fff;z-index:5}}
 .bar label{{font-weight:600;color:#2d3748}}
 select{{font-size:15px;padding:6px 10px;border:1px solid #cbd5e0;border-radius:6px;
   background:#fff;color:#2d3748}}
 iframe{{border:0;width:100%;height:calc(100vh - 49px);display:block}}
</style></head><body>
<div class="bar"><label for="sel">{title}:&nbsp;</label>
 <select id="sel" onchange="document.getElementById('rpt').src=this.value">
{options}
 </select></div>
<iframe id="rpt" src="{default}" title="{title}"></iframe>
</body></html>
"""


def write_index(target_dir: str, fname: str, title: str,
                periods: list[str], file_pattern: str,
                default: str | None = None) -> str | None:
    """Wrapper-HTML schreiben. periods: gebaute Perioden (Reihenfolge bleibt).

    file_pattern z. B. 'report_{p}.html' oder 'neu_{p}.html'.
    default: bevorzugte Startperiode (faellt auf 'monat' bzw. erste zurueck).
    """
    if not periods:
        return None
    default = default if default in periods else ("monat" if "monat" in periods
                                                  else periods[0])
    opts = []
    for p in periods:
        f = file_pattern.format(p=p)
        sel = " selected" if p == default else ""
        opts.append(f'  <option value="{f}"{sel}>{LABELS.get(p, p)}</option>')
    html = _HTML.format(title=title, options="\n".join(opts),
                        default=file_pattern.format(p=default))
    out = os.path.join(target_dir, fname)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(html)
    return out


# -- Blätterbarer Wrapper (Periode via <select> + ← / → durch Kalenderfenster) --
# HA liefert /local/ mit "Cache-Control: public, max-age=2678400" (31 Tage, gemessen
# 13.11.2026) -> der Browser fragt gecachte Dateien nicht nach. Daher:
#   * die Wrapper-HTML ist STATISCH (keine Daten, aendert sich nie -> Cache harmlos),
#   * Dateiliste/Labels stehen in <stem>_data.json, per fetch(cache:'no-store') +
#     Zeitstempel-Query bei jedem Oeffnen frisch geladen,
#   * jeder Report wird als datei.html?v=<Erzeugungslauf> geladen -> nach jedem
#     Lauf neue URL, also frisch; zwischen zwei Laeufen darf er gecacht bleiben.
#   * "Stand" (Erzeugungszeit, lokal) steht im JSON und wird in der Leiste gezeigt;
#     der Wrapper fragt das JSON alle 20 s nach und laedt den Report neu, sobald ein
#     neuer Lauf da ist (z. B. nach dem Dashboard-Button "Daten aktualisieren" =
#     Add-on-Neustart). Wrapper-Aenderung => ?v= im Dashboard hochzaehlen!
# Platzhalter statt str.format, damit die JS-Klammern nicht escaped werden müssen.
_PAGED_HTML = """<!doctype html>
<html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%TITLE%</title>
<style>
 html,body{margin:0;height:100%;font-family:Inter,Segoe UI,sans-serif;background:#fff}
 .bar{padding:8px 12px;display:flex;gap:10px;align-items:center;
   border-bottom:1px solid #edf2f7;position:sticky;top:0;background:#fff;z-index:5}
 .bar label{font-weight:600;color:#2d3748}
 select{font-size:15px;padding:6px 10px;border:1px solid #cbd5e0;border-radius:6px;
   background:#fff;color:#2d3748}
 .spacer{flex:1}
 button.nav{font-size:15px;padding:6px 12px;border:1px solid #cbd5e0;border-radius:6px;
   background:#fff;color:#2d3748;cursor:pointer;line-height:1}
 button.nav:hover:not(:disabled){background:#edf2f7}
 button.nav:disabled{opacity:.35;cursor:default}
 .stand{color:#718096;font-size:13px;white-space:nowrap}
 .lbl{min-width:210px;text-align:center;font-weight:600;color:#2d3748}
 .err{padding:16px;color:#c53030}
 iframe{border:0;width:100%;height:calc(100vh - 49px);display:block}
</style></head><body>
<div class="bar">
 <label for="sel">%TITLE%:&nbsp;</label>
 <select id="sel"></select>
 <span id="stand" class="stand"></span>
 <span class="spacer"></span>
 <button id="older" class="nav" title="älter" disabled>←</button>
 <span id="lbl" class="lbl"></span>
 <button id="newer" class="nav" title="neuer" disabled>→</button>
</div>
<iframe id="rpt" title="%TITLE%"></iframe>
<script>
 const LABELS = {"tag": "Tag", "woche": "Woche", "monat": "Monat", "jahr": "Jahr"};
 const rpt = document.getElementById('rpt'), lbl = document.getElementById('lbl'),
       older = document.getElementById('older'), newer = document.getElementById('newer'),
       sel = document.getElementById('sel'), stand = document.getElementById('stand');
 let DATA = {}, VER = "", period = "", idx = 0;
 function render(){
   const d = DATA[period];
   if(!d || !d.files.length) return;
   if(idx > d.files.length - 1) idx = d.files.length - 1;
   if(idx < 0) idx = 0;
   rpt.src = d.files[idx] + "?v=" + encodeURIComponent(VER);
   lbl.textContent = d.labels[idx];
   older.disabled = idx >= d.files.length - 1;   // nichts Älteres mehr
   newer.disabled = idx <= 0;                    // idx 0 = neuestes
 }
 sel.onchange = () => { period = sel.value; idx = DATA[period].start; render(); };
 older.onclick = () => { idx++; render(); };
 newer.onclick = () => { idx--; render(); };
 function load(first){
   return fetch("%DATAFILE%?t=" + Date.now(), {cache: "no-store"})
     .then(r => { if(!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
     .then(j => {
       stand.textContent = j.stand ? "Stand " + j.stand : "";
       if(!first && String(j.version) === VER) return;   // kein neuer Lauf
       DATA = j.pages; VER = String(j.version);
       if(first || !DATA[period]){ period = j.default; }
       sel.innerHTML = "";
       for(const p of j.periods){
         const o = document.createElement("option");
         o.value = p; o.textContent = LABELS[p] || p; o.selected = (p === period);
         sel.appendChild(o);
       }
       if(first){ idx = DATA[period] ? DATA[period].start : 0; }
       render();                     // gleiche Periode/Position, neuer Lauf
     });
 }
 load(true).catch(e => { lbl.textContent = "Daten nicht ladbar: " + e.message; });
 setInterval(() => { load(false).catch(() => {}); }, 20000);
</script>
</body></html>
"""


def _write_atomic(path: str, text: str) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)


def data_filename(fname: str) -> str:
    """'neu_index.html' -> 'neu_index_data.json'."""
    return os.path.splitext(fname)[0] + "_data.json"


def write_paged_index(target_dir: str, fname: str, title: str,
                      pages: dict[str, dict],
                      default: str | None = None,
                      version: str | None = None) -> str | None:
    """Blätterbaren Wrapper (statisch) + Daten-JSON schreiben.

    pages: {period: {"entries": [(dateiname, label), ...], "start": idx}}. Das
    <select> waehlt die Periode, ← / → blaettern durch deren Kalenderfenster (rein
    clientseitig, schaltet nur den iframe zwischen vorgerenderten HTMLs um). start
    = Startindex je Periode (neuestes Fenster mit Betrieb, ueberspringt leeres Aktuell).
    version: Cache-Marke der Reports (Default: aktuelle Unix-Zeit = Erzeugungslauf).
    Rueckgabe: Pfad der Wrapper-HTML.
    """
    periods = [p for p in ("tag", "woche", "monat", "jahr")
               if pages.get(p) and pages[p]["entries"]]
    if not periods:
        return None
    default = default if default in periods else ("monat" if "monat" in periods
                                                  else periods[0])
    data = {p: {"files": [f for f, _ in pages[p]["entries"]],
                "labels": [l for _, l in pages[p]["entries"]],
                "start": pages[p]["start"]}
            for p in periods}
    dfile = data_filename(fname)
    stand = datetime.now(ZoneInfo("Europe/Berlin")).strftime("%d.%m. %H:%M")
    payload = {"version": version or str(int(time.time())), "stand": stand,
               "default": default,
               "periods": periods, "pages": data}
    _write_atomic(os.path.join(target_dir, dfile),
                  json.dumps(payload, ensure_ascii=False))
    html = (_PAGED_HTML.replace("%TITLE%", title).replace("%DATAFILE%", dfile))
    out = os.path.join(target_dir, fname)
    _write_atomic(out, html)
    return out
