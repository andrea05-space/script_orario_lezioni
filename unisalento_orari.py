#!/usr/bin/env python3
"""
UniSalento Orari → Calendario (.ics)
=====================================
Scarica gli orari delle lezioni dal portale EasyCourse di UniSalento,
li salva come file .ics e controlla periodicamente se sono cambiati.

Requisiti:
    pip install requests icalendar

Utilizzo:
    python unisalento_orari.py
"""

import json
import hashlib
import time
import sys
import logging
from datetime import datetime, timedelta, date
from pathlib import Path

try:
    import requests
except ImportError:
    print("Installa le dipendenze con:\n  pip install requests icalendar")
    sys.exit(1)

try:
    from icalendar import Calendar, Event, vText
except ImportError:
    print("Installa le dipendenze con:\n  pip install requests icalendar")
    sys.exit(1)

# ─── Costanti ──────────────────────────────────────────────────────────────────

BASE        = "https://logistica.unisalento.it/PortaleStudenti"
COMBO_URL   = f"{BASE}/combo.php"
GRID_URL    = f"{BASE}/grid_call.php"
CONFIG_FILE = Path("config.json")
ICS_FILE    = Path("orari_unisalento.ics")
HASH_FILE   = Path(".orari_hash")

# Quante settimane nel futuro scaricare
SETTIMANE_FUTURO = 16

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("unisalento")

# ─── Sessione HTTP ──────────────────────────────────────────────────────────────

SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) "
        "Version/26.3.1 Safari/605.1.15"
    ),
    "X-Requested-With": "XMLHttpRequest",
    "Origin": "https://logistica.unisalento.it",
    "Referer": f"{BASE}/index.php?view=easycourse&_lang=it&include=corso",
})

# ─── Utility ───────────────────────────────────────────────────────────────────

def _hash(data: str) -> str:
    return hashlib.sha256(data.encode()).hexdigest()

def _save_hash(h: str):
    HASH_FILE.write_text(h)

def _load_hash() -> str:
    return HASH_FILE.read_text().strip() if HASH_FILE.exists() else ""

def _load_config() -> dict:
    if CONFIG_FILE.exists():
        return json.loads(CONFIG_FILE.read_text())
    return {}

def _save_config(cfg: dict):
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2, ensure_ascii=False))

# ─── Chiamate API reali ────────────────────────────────────────────────────────

def _ts() -> str:
    return str(int(time.time() * 1000))

def _normalizza_combo(data) -> list[dict]:
    if not data:
        return []
    if isinstance(data, list):
        risultati = []
        for item in data:
            if isinstance(item, dict):
                v = (item.get("valore") or item.get("value") or
                     item.get("id")     or item.get("sigla") or "")
                l = (item.get("label")  or item.get("nome")  or
                     item.get("testo")  or item.get("descrizione") or v)
                if v:
                    risultati.append({"value": str(v), "label": str(l)})
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                risultati.append({"value": str(item[0]), "label": str(item[1])})
        return risultati
    if isinstance(data, dict):
        for k in ("items", "data", "result", "results"):
            if k in data:
                return _normalizza_combo(data[k])
    return []

def fetch_anni_accademici() -> list[dict]:
    r = SESSION.get(COMBO_URL, params={"sw": "ec_", "aa": "1", "_": _ts()})
    r.raise_for_status()
    return _normalizza_combo(r.json())

def fetch_corsi(aa: str) -> list[dict]:
    r = SESSION.get(COMBO_URL, params={"sw": "ec_", "aa": aa, "_": _ts()})
    r.raise_for_status()
    return _normalizza_combo(r.json())

def fetch_percorsi(aa: str, corso: str) -> list[dict]:
    r = SESSION.get(COMBO_URL, params={
        "sw": "ec_", "aa": aa, "corso": corso, "_": _ts()
    })
    r.raise_for_status()
    return _normalizza_combo(r.json())

def fetch_orari_settimana(cfg: dict, data_inizio: date) -> list[dict]:
    """
    Chiama grid_call.php con i parametri esatti osservati nel browser.
    """
    anno2 = cfg.get("anno2", "999|0")

    post_data = {
        "view":                   "easycourse",
        "form-type":              "corso",
        "include":                "corso",
        "txtcurr":                cfg.get("txtcurr", ""),
        "anno":                   cfg["aa"],
        "corso":                  cfg["corso"],
        "anno2[]":                anno2,
        "visualizzazione_orario": "cal",
        "date":                   data_inizio.strftime("%d-%m-%Y"),
        "periodo_didattico":      "",
        "_lang":                  "it",
        "list":                   "",
        "week_grid_type":         "-1",
        "ar_codes_":              "",
        "ar_select_":             "",
        "col_cells":              "0",
        "empty_box":              "0",
        "only_grid":              "0",
        "highlighted_date":       "0",
        "all_events":             "0",
        "faculty_group":          "0",
    }

    r = SESSION.post(GRID_URL, data=post_data, timeout=20)
    r.raise_for_status()

    try:
        return r.json()
    except ValueError:
        log.warning(f"Risposta non JSON per {data_inizio}: {r.text[:300]}")
        return []

def fetch_tutti_orari(cfg: dict) -> list[dict]:
    oggi   = date.today()
    lunedi = oggi - timedelta(days=oggi.weekday())
    sett   = cfg.get("settimane", SETTIMANE_FUTURO)

    tutti = []
    for i in range(sett):
        data_sett  = lunedi + timedelta(weeks=i)
        data_fine  = data_sett + timedelta(days=6)
        log.info(f"  [{i+1:>2}/{sett}]  {data_sett.strftime('%d/%m/%Y')} – {data_fine.strftime('%d/%m/%Y')}")
        try:
            raw    = fetch_orari_settimana(cfg, data_sett)
            eventi = _parse_eventi(raw)
            if eventi:
                log.info(f"         → {len(eventi)} lezioni trovate")
            tutti.extend(eventi)
        except Exception as e:
            log.warning(f"         → Errore: {e}")
        time.sleep(0.3)

    log.info(f"Totale eventi: {len(tutti)}")
    return tutti

def _parse_eventi(data) -> list[dict]:
    eventi = []
    if not data:
        return eventi

    items = data
    if isinstance(data, dict):
        items = (data.get("celle") or data.get("events") or
                 data.get("data")  or data.get("items") or [])

    for item in items:
        if not isinstance(item, dict):
            continue


        tipo    = item.get("tipo", "")
        if tipo == "chiusura_type":
            titolo = "🔴 Fermo didattico"
        else:
            titolo = item.get("nome_insegnamento") or item.get("name_original") or "Lezione"
        data_ev = item.get("data", "")      # formato "30-03-2026"
        inizio  = item.get("ora_inizio", "") # formato "08:30"
        fine    = item.get("ora_fine", "")   # formato "11:30"
        aula    = item.get("aula", "")
        docente = item.get("docente", "")
        annullato = item.get("Annullato", "0") == "1"

        if annullato:
            titolo = f"[ANNULLATO] {titolo}"

        # Combina data + ora → "30-03-2026 08:30"
        if data_ev and inizio:
            inizio = f"{data_ev} {inizio}"
            fine   = f"{data_ev} {fine}" if fine else ""

        eventi.append({
            "title":    titolo.strip(),
            "start":    inizio.strip(),
            "end":      fine.strip(),
            "location": aula.strip(),
            "docente":  docente.strip(),
        })

    return eventi

# ─── Generazione .ics ──────────────────────────────────────────────────────────

def _parse_dt(s: str):
    if not s:
        return None
    for fmt in (
        "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M",    "%Y-%m-%d %H:%M",
        "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M",
        "%d-%m-%Y %H:%M:%S", "%d-%m-%Y %H:%M",
    ):
        try:
            return datetime.strptime(s.strip(), fmt)
        except ValueError:
            pass
    return None

def build_ics(events: list[dict], corso_label: str) -> str:
    cal = Calendar()
    cal.add("prodid", "-//UniSalento Orari//IT")
    cal.add("version", "2.0")
    cal.add("calscale", "GREGORIAN")
    cal.add("x-wr-calname", f"UniSalento – {corso_label}")
    cal.add("x-wr-timezone", "Europe/Rome")

    for ev in events:
        dt_start = _parse_dt(ev.get("start", ""))
        dt_end   = _parse_dt(ev.get("end", ""))
        if not dt_start:
            continue
        if not dt_end:
            dt_end = dt_start + timedelta(hours=2)

        vevent = Event()
        vevent.add("summary",  ev.get("title", "Lezione"))
        vevent.add("dtstart",  dt_start)
        vevent.add("dtend",    dt_end)
        if ev.get("location"):
            vevent.add("location", vText(ev["location"]))
        if ev.get("docente"):
            vevent.add("description", f"Docente: {ev['docente']}")
        uid = _hash(f"{ev.get('title','')}{ev.get('start','')}{ev.get('end','')}") + "@unisalento"
        vevent.add("uid", uid)
        cal.add_component(vevent)

    return cal.to_ical().decode("utf-8")

# ─── Setup interattivo ─────────────────────────────────────────────────────────

def _choose(prompt: str, options: list[dict]) -> dict:
    print(f"\n{prompt}")
    for i, o in enumerate(options, 1):
        print(f"  {i:>3}.  {o['label']}  (id={o['value']})")
    while True:
        raw = input("Inserisci numero: ").strip()
        if raw.isdigit() and 1 <= int(raw) <= len(options):
            return options[int(raw) - 1]
        print("  ⚠  Scelta non valida, riprova.")

def _input_manuale(prompt: str, esempio: str) -> dict:
    v = input(f"{prompt} (es. {esempio}): ").strip()
    return {"value": v, "label": v}

def setup_wizard() -> dict:
    print("\n" + "="*60)
    print("  Configurazione UniSalento Orari")
    print("="*60)

    # Anno accademico
    log.info("Recupero anni accademici...")
    try:
        anni = fetch_anni_accademici()
    except Exception as e:
        log.warning(f"Caricamento automatico fallito: {e}")
        anni = []

    if anni:
        aa = _choose("Anno accademico:", anni)
    else:
        aa = _input_manuale("Anno accademico", "2025")

    # Corso
    log.info("Recupero corsi di laurea...")
    try:
        corsi = fetch_corsi(aa["value"])
    except Exception as e:
        log.warning(f"Caricamento automatico fallito: {e}")
        corsi = []

    if corsi:
        corso = _choose("Corso di laurea:", corsi)
    else:
        print("\n💡 Apri il portale nel browser, seleziona il tuo corso e")
        print("   guarda nell'URL il codice corso (es. LB55).")
        corso = _input_manuale("Codice corso", "LB55")

    # Anno/percorso di corso
    log.info("Recupero anni di corso...")
    try:
        percorsi = fetch_percorsi(aa["value"], corso["value"])
    except Exception:
        percorsi = []

    if percorsi:
        percorso  = _choose("Anno/Percorso:", percorsi)
        anno2_val = percorso["value"]
    else:
        anno_raw  = input("\nAnno di corso (1/2/3, 0=tutti) [default: 0]: ").strip() or "0"
        anno2_val = f"999|{anno_raw}"
        percorso  = {"value": anno2_val, "label": f"Anno {anno_raw}"}

    # Opzioni
    raw_s = input(f"\nSettimane future da scaricare [default: {SETTIMANE_FUTURO}]: ").strip()
    sett  = int(raw_s) if raw_s.isdigit() and int(raw_s) > 0 else SETTIMANE_FUTURO

    cfg = {
        "aa":           aa["value"],
        "aa_label":     aa["label"],
        "corso":        corso["value"],
        "corso_label":  corso["label"],
        "anno2":        anno2_val,
        "anno_label":   percorso["label"],
        "settimane":    sett,
    }
    _save_config(cfg)
    print(f"\n✅ Configurazione salvata in '{CONFIG_FILE}'")
    return cfg

# ─── Ciclo principale ──────────────────────────────────────────────────────────

def download_and_save(cfg: dict) -> bool:
    log.info(f"Scarico: {cfg.get('corso_label', cfg['corso'])} | "
             f"AA {cfg.get('aa_label', cfg['aa'])} | {cfg.get('anno_label', '')}")
    try:
        events = fetch_tutti_orari(cfg)
    except requests.RequestException as e:
        log.error(f"Errore di rete: {e}")
        return False

    if not events:
        log.warning(
            "Nessun evento trovato.\n"
            "   • Gli orari potrebbero non essere ancora pubblicati\n"
            "   • Prova a riconfigurare con anno2 diverso (es. 999|1, 999|2)\n"
            "   • Elimina config.json e riavvia per ricominciare la configurazione"
        )
        return False

    ics_content = build_ics(events, cfg.get("corso_label", cfg["corso"]))
    new_hash    = _hash(ics_content)
    old_hash    = _load_hash()

    if new_hash == old_hash:
        log.info(f"Nessuna modifica ({len(events)} eventi).")
        return False

    ICS_FILE.write_text(ics_content, encoding="utf-8")
    _save_hash(new_hash)
    log.info(f"✅ '{ICS_FILE}' aggiornato  ({len(events)} eventi)")
    return True


def download_settimana(cfg: dict, data_inizio: date):
    """Scarica una singola settimana e salva un file .ics separato."""
    log.info(f"Scarico settimana: {data_inizio.strftime('%d/%m/%Y')} – "
             f"{(data_inizio + timedelta(days=6)).strftime('%d/%m/%Y')}")
    try:
        raw    = fetch_orari_settimana(cfg, data_inizio)
        events = _parse_eventi(raw)
    except requests.RequestException as e:
        log.error(f"Errore di rete: {e}")
        return

    if not events:
        log.warning("Nessun evento trovato per questa settimana.")
        return

    nome_file = Path(f"orari_{data_inizio.strftime('%Y-%m-%d')}.ics")
    ics_content = build_ics(events, cfg.get("corso_label", cfg["corso"]))
    nome_file.write_text(ics_content, encoding="utf-8")
    log.info(f"✅ '{nome_file}' salvato  ({len(events)} eventi)")


def _chiedi_data_settimana() -> date | None:
    """Chiede all'utente una data e restituisce il lunedì della settimana corrispondente."""
    print("\nInserisci il primo giorno della settimana (es. 07/04/2026).")
    print("Puoi inserire qualsiasi giorno della settimana: troverò il lunedì corretto.")
    raw = input("Data: ").strip()

    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            d = datetime.strptime(raw, fmt).date()
            lunedi = d - timedelta(days=d.weekday())
            return lunedi
        except ValueError:
            pass

    print("⚠  Formato non riconosciuto. Usa gg/mm/aaaa (es. 07/04/2026).")
    return None


def main():
    print("\n🎓  UniSalento – Downloader Orari Lezioni\n")

    cfg = _load_config()
    if not cfg:
        cfg = setup_wizard()
    else:
        print(f"📋 {cfg.get('corso_label','?')} | AA {cfg.get('aa_label','?')} | {cfg.get('anno_label','')}")
        if input("Riconfigurare? [s/N] ").strip().lower() == "s":
            cfg = setup_wizard()

    print("\nCosa vuoi fare?")
    print("  1.  Scarica le prossime settimane  →  orari_unisalento.ics")
    print("  2.  Cerca una settimana specifica  →  orari_YYYY-MM-DD.ics")
    scelta = input("Scelta [1/2, default: 1]: ").strip()

    if scelta == "2":
        lunedi = None
        while lunedi is None:
            lunedi = _chiedi_data_settimana()
        download_settimana(cfg, lunedi)
    else:
        download_and_save(cfg)

    print("\n✅ Fatto. Puoi chiudere il terminale.")


if __name__ == "__main__":
    main()