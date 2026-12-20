"""Scatto: analisi AEO di un negozio partendo dal solo indirizzo. Funziona da sola.

  scatto https://www.esempio.it/               resoconto leggibile (default)
  scatto --json https://www.esempio.it/        il risultato JSON su stdout
  scatto --save_to_db https://www.esempio.it/  lo scrive in analisi_aeo del Testimone
  scatto --finto ...                           risultato finto, zero crediti (per le prove)

Il risultato JSON:
  {"versione", "url", "dominio", "dati": {...}, "scheda", "giudizio", "ranking"}
In caso di errore: messaggio su stderr e uscita diversa da 0.

--save_to_db non aggiunge righe (il Testimone non lo permette): prende con la
firma una riga 'da fare' di quel dominio o di quell'indirizzo, analizza l'indirizzo
scritto nella riga, che e' quello verificato da loro, e la chiude 'fatto' o
'fallito'. Se non c'e' nessuna riga da fare per quel negozio non salva niente
ed esce con 2.

Il giro (analisi vera):
  0. 10 domande in tutto (SCIPIO_DOMANDE): 3 sul brand (DOMANDE_BRAND, dalla piu'
     esplicita alla piu' indiretta) e le altre generiche.
  1. Elmo `POST /tools/analyze`: nome, alias, concorrenti e domande proposte.
     analyze le propone in inglese e per clienti esteri anche per un sito
     italiano: servono solo a capire cosa vende. DeepSeek scrive le
     SCIPIO_DOMANDE domande di un consumatore italiano, senza nomi di negozi.
  2. Elmo `POST /reports` con quelle domande: un giro una tantum su tutte le
     superfici di SCRAPE_TARGETS, RUNS_PER_PROMPT ripetizioni, giudicato da Jev.
     Niente brand, niente scheduler, niente da togliere dopo.
  3. Si legge il report dal Postgres di Elmo, si salva tutto in SCIPIO_DATI_DIR,
     si calcolano ranking e giudizio (vedi `ranking`) e DeepSeek scrive la scheda
     dal solo JSON di `dati`.
"""
import argparse
import contextlib
import datetime
import hashlib
import html as htmllib
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

VERSIONE = "scatto-0.9.1"
QUI = os.path.dirname(os.path.abspath(__file__))
ENV_ELMO = "/root/.elmo/.env"
ENV_SCIPIO = "/opt/scipio/.env"

# Crediti Cloro per risposta, per superficie (listino Cloro).
NOMI_SUPERFICI = {"chatgpt": "ChatGPT", "gemini": "Gemini", "google-ai-mode": "Google AI Mode",
                  "google-ai-overview": "Google AI Overview", "copilot": "Copilot", "perplexity": "Perplexity"}
CREDITI = {"chatgpt": 7, "copilot": 5, "google-ai-overview": 5, "gemini": 4, "google-ai-mode": 4, "perplexity": 3}

GIUDIZI = ["ottimo", "buono", "sufficiente", "scarso", "assente"]
# Fasce del ranking, dall'alto: ranking >= soglia -> giudizio. "assente" solo se mai citato.
FASCE = [(60, "ottimo"), (35, "buono"), (15, "sufficiente"), (0, "scarso")]
# Pesi del ranking: presenza nelle risposte, domande coperte, quota rispetto ai concorrenti.
PESI = {"presenza": 0.50, "copertura": 0.25, "quota": 0.25}
COPERTURA_MINIMA = 0.80

# Domande sul brand, di difficolta' crescente: misurano se le IA conoscono il negozio oltre
# quello che si legge sul suo sito (le superfici cercano sul web, riassumere la home e' facile).
#   reputazione -> posizionamento fra i concorrenti -> confronto diretto con il concorrente principale
DOMANDE_BRAND = ["{marchio}: opinioni e recensioni", "quali sono le alternative a {marchio}?",
                 "{marchio} o {concorrente}: quale conviene?"]
# Il confronto diretto si fa con il primo concorrente che non sia un marketplace o un comparatore.
MARKETPLACE = re.compile(r"amazon|ebay|aliexpress|alibaba|temu|shein|etsy|wish\b|rakuten|cdiscount|allegro|"
                         r"manomano|idealo|trovaprezzi|kelkoo|google shopping|prezzi", re.I)
# Si contano come concorrenti solo i negozi: marketplace e produttori (LEGO, Unifarco...) sono esclusi
# dai conti, dalla quota del ranking e dal confronto diretto. Li classifica DeepSeek, una volta per analisi.
TIPI_CONCORRENTE = ("negozio", "marketplace", "produttore", "altro")
# Se analyze non trova un concorrente adatto, la terza domanda diventa questa.
DOMANDA_BRAND_SENZA_CONCORRENTE = "com'è il servizio clienti di {marchio}?"
# Punti per esito delle risposte alle domande sul brand (giudicate da DeepSeek).
PUNTI_CONOSCENZA = {"conosce": 1.0, "vago": 0.5, "non_conosce": 0.0, "confonde": 0.0}
AGENTE = "ScipioAnalisi/0.5 (+https://massimoivaldi.com/it/contatti)"

LOREM = (
    "Lorem ipsum dolor sit amet, consectetur adipiscing elit, sed do eiusmod tempor incididunt ut labore "
    "et dolore magna aliqua. Ut enim ad minim veniam, quis nostrud exercitation ullamco laboris nisi ut "
    "aliquip ex ea commodo consequat.\n\nDuis aute irure dolor in reprehenderit in voluptate velit esse "
    "cillum dolore eu fugiat nulla pariatur. Excepteur sint occaecat cupidatat non proident, sunt in culpa "
    "qui officia deserunt mollit anim id est laborum."
)


def log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, file=sys.stderr, flush=True)


def leggi_env(percorso):
    env = {}
    with open(percorso) as f:
        for riga in f:
            riga = riga.strip()
            if riga and not riga.startswith("#") and "=" in riga:
                k, v = riga.split("=", 1)
                env[k.strip()] = v.strip().strip("'\"")
    return env


def config():
    c = leggi_env(os.path.join(QUI, ".env"))
    elmo = leggi_env(ENV_ELMO)
    c["SCRAPE_TARGETS"] = elmo.get("SCRAPE_TARGETS", "")
    c["RUNS_PER_PROMPT"] = int(elmo.get("RUNS_PER_PROMPT") or 1)
    # tools/analyze e reports vogliono la chiave admin dell'istanza (ADMIN_API_KEYS di Elmo).
    c["ELMO_API_KEY"] = c.get("ELMO_ADMIN_KEY") or leggi_env(ENV_SCIPIO).get("ELMO_API_KEY", "")
    return c


def dominio_di(url):
    if "://" not in url:
        url = "https://" + url
    parti = urlsplit(url)
    if parti.scheme not in ("http", "https") or not parti.hostname or "." not in parti.hostname:
        raise ValueError(f"indirizzo non valido: {url}")
    host = parti.hostname.lower()
    return url, host[4:] if host.startswith("www.") else host


# ---------------------------------------------------------------- il finto

def analizza_finto(url):
    url, dominio = dominio_di(url)
    seme = int(hashlib.sha256(dominio.encode()).hexdigest(), 16)
    ranking = round((seme % 10001) / 100, 2)
    giudizio = GIUDIZI[min(4, int((100 - ranking) // 20))]
    superfici = ["chatgpt", "gemini", "google-ai-mode", "google-ai-overview"]
    return {
        "versione": VERSIONE + "-finto",
        "url": url,
        "dominio": dominio,
        "dati": {
            "dummy": True,
            "analizzato_il": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "url": url,
            "dominio": dominio,
            "superfici": {
                s: {"risposte_valide": 10, "citato": (seme >> (i * 4)) % 11}
                for i, s in enumerate(superfici)
            },
            "nota": "risultato finto, nessuna domanda fatta",
        },
        "scheda": LOREM,
        "giudizio": giudizio,
        "ranking": ranking,
    }


# ---------------------------------------------------------------- Elmo

def elmo_api(c, metodo, percorso, corpo=None, timeout=300):
    req = urllib.request.Request(
        c["ELMO_API_URL"].rstrip("/") + percorso, method=metodo,
        data=None if corpo is None else json.dumps(corpo).encode(),
        headers={"Authorization": f"Bearer {c['ELMO_API_KEY']}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Elmo {metodo} {percorso}: HTTP {e.code} {e.read()[:200].decode(errors='replace')}")


def elmo_sql(sql):
    fatto = subprocess.run(["docker", "exec", "elmo-postgres-1", "psql", "-U", "postgres", "-d", "elmo", "-Atc", sql],
                           capture_output=True, text=True, timeout=120)
    if fatto.returncode != 0:
        raise RuntimeError(f"Postgres di Elmo: {fatto.stderr.strip()[:200]}")
    return fatto.stdout


def versione_jev():
    """La versione di Jev che giudica le menzioni, letta dal worker di Elmo in esecuzione."""
    try:
        fatto = subprocess.run(["docker", "exec", "elmo-worker-1", "grep", "-ohE", 'JEV_MODEL = "[^"]+"',
                                "/app/src/mention-judge/jev.ts"], capture_output=True, text=True, timeout=30)
        trovato = re.search(r'"([^"]+)"', fatto.stdout)
        return trovato[1] if trovato else "sconosciuta"
    except Exception:
        return "sconosciuta"


def date_report(report_id):
    riga = elmo_sql(f"SELECT created_at, completed_at FROM reports WHERE id='{report_id}'").strip()
    inizio, _, fine = riga.partition("|")
    return {"inizio": inizio or None, "fine": fine or None}


def superfici(c):
    # "chatgpt:cloro:online,gemini:cloro:online" -> ["chatgpt", "gemini"]
    return [t.split(":")[0] for t in c["SCRAPE_TARGETS"].split(",") if t.strip()]


def crediti_stimati(c, n_domande):
    return n_domande * c["RUNS_PER_PROMPT"] * sum(CREDITI.get(s, 7) for s in superfici(c))


def registro_crediti(c):
    return os.path.join(c["SCIPIO_DATI_DIR"], "crediti.jsonl")


def crediti_oggi(c):
    oggi, tot = datetime.date.today().isoformat(), 0
    with contextlib.suppress(FileNotFoundError):
        for riga in open(registro_crediti(c)):
            r = json.loads(riga)
            if r["giorno"] == oggi:
                tot += r["crediti"]
    return tot


def controlla_limiti(c, stima):
    lim = c.get("SCIPIO_MAX_CREDITI_ANALISI")
    if lim and stima > int(lim):
        raise RuntimeError(f"limite crediti per analisi: stima {stima} > {lim}")
    lim = c.get("SCIPIO_MAX_CREDITI_GIORNO")
    if lim:
        gia = crediti_oggi(c)
        if gia + stima > int(lim):
            raise RuntimeError(f"limite crediti giornaliero: {gia} gia' spesi + {stima} > {lim}")


def nomina_negozio(testo, nomi, dominio):
    t = testo.lower()
    radice = dominio.split(".")[0]
    # Parole intere: il concorrente "Amen" non deve scattare dentro "fidanzamento".
    return (any(n and re.search(r"(?<!\w)" + re.escape(n.lower()) + r"(?!\w)", t) for n in nomi)
            or dominio in t or (len(radice) > 3 and radice in t))


def domande(c, url, dominio):
    """Elmo analyze: nome, alias, concorrenti proposti e domande non brandizzate."""
    n = int(c.get("SCIPIO_DOMANDE") or 10)
    # Elmo chiede qualche domanda brandizzata nel mix: se ne chiedono il doppio e si scartano.
    a = elmo_api(c, "POST", "/tools/analyze", {"website": url, "maxPrompts": n * 2}, timeout=600)
    nomi = [a.get("brandName", "")] + list(a.get("aliases") or [])
    tutte = [p["prompt"].strip() for p in a.get("suggestedPrompts") or [] if p.get("prompt", "").strip()]
    libere = [p for p in tutte if not nomina_negozio(p, nomi, dominio)]
    if len(libere) < n:
        raise RuntimeError(f"solo {len(libere)} domande non brandizzate su {len(tutte)} proposte (servono {n})")
    return a, libere[:n]


def aspetta_report(report_id, minuti):
    fine = time.time() + minuti * 60
    ultimo = None
    while time.time() < fine:
        stato, progresso = elmo_sql(f"SELECT status, progress FROM reports WHERE id='{report_id}'").strip().split("|")
        if (stato, progresso) != ultimo:
            log(f"report {report_id}: {stato} {progresso}%")
            ultimo = (stato, progresso)
        if stato == "completed":
            report = json.loads(elmo_sql(f"SELECT raw_output FROM reports WHERE id='{report_id}'"))
            # Elmo scrive JSON.stringify(...) in una colonna json: arriva come stringa da decodificare.
            return json.loads(report) if isinstance(report, str) else report
        if stato == "failed":
            raise RuntimeError(f"report Elmo {report_id} fallito (vedi i log del worker)")
        time.sleep(15)
    raise RuntimeError(f"report Elmo {report_id} non finito in {minuti} minuti")


def esito_risposta(run):
    if (run.get("textContent") or "").strip():
        return "ok"
    if run.get("model") == "google-ai-overview":
        return "AI Overview non mostrato"
    return "vuota"


def fonti(run):
    """Domini delle fonti che la risposta cita, con la regola di Elmo per Cloro
    (packages/lib/src/text-extraction.ts, extractCitationsFromCloro): solo `sources`
    e `citationPills` della risposta. Risultati organici, annunci e ricerche
    correlate della pagina Google non sono fonti della risposta."""
    raw = run.get("rawOutput")
    risposta = raw.get("aioverview") if isinstance(raw, dict) and "aioverview" in raw else raw
    trovati = set()
    if not isinstance(risposta, dict):
        return trovati
    for chiave in ("sources", "citationPills"):
        for x in risposta.get(chiave) or []:
            u = x if isinstance(x, str) else next((x.get(k) for k in ("url", "link") if isinstance(x.get(k), str)), None)
            if u and u.startswith("http"):
                h = (urlsplit(u).hostname or "").lower()
                if h:
                    trovati.add(h[4:] if h.startswith("www.") else h)
    return trovati


def ranking(dati):
    """La formula del ranking, da 0 a 100, sulle sole risposte valide.

    Domande generiche (Jev dice se il negozio e' citato):
      presenza  = risposte che citano il negozio / risposte valide
      copertura = domande in cui il negozio e' citato almeno una volta / domande con almeno una risposta valida
      quota     = citazioni del negozio / (citazioni del negozio + citazioni dei concorrenti negozi:
                  marketplace e produttori esclusi, vedi classifica_concorrenti),
                  contando ogni marchio al massimo una volta per risposta
      generico  = 0.50 * presenza + 0.25 * copertura + 0.25 * quota
    Domande sul brand (DeepSeek giudica ogni risposta):
      conoscenza = media dei punti: conosce 1, vago 0.5, non conosce 0, confonde 0
    Ogni domanda pesa uguale: con 3 domande sul brand su 10,
      ranking = 100 * (0.70 * generico + 0.30 * conoscenza)
    Se una delle due parti non ha risposte valide, il ranking e' l'altra parte sola.

    giudizio: "assente" se il negozio non e' mai citato e mai conosciuto, altrimenti
    dalla fascia del ranking: >= 60 ottimo, >= 35 buono, >= 15 sufficiente, sotto scarso.
    """
    t, k = dati["totali"], dati.get("conoscenza") or {}
    presenza = t["citato"] / t["risposte_valide"] if t["risposte_valide"] else 0.0
    copertura = t["domande_citato"] / t["domande_valide"] if t["domande_valide"] else 0.0
    menzioni = t["citato"] + t["citazioni_concorrenti"]
    quota = t["citato"] / menzioni if menzioni else 0.0
    generico = PESI["presenza"] * presenza + PESI["copertura"] * copertura + PESI["quota"] * quota
    conoscenza = k["punti"] / k["risposte_valide"] if k.get("risposte_valide") else 0.0
    n_brand, n_tot = len(k.get("domande") or []), len(dati["domande"])
    peso_brand = n_brand / n_tot if n_tot else 0.0
    if not k.get("risposte_valide"):
        peso_brand = 0.0
    elif not t["risposte_valide"]:
        peso_brand = 1.0
    valore = round(100 * ((1 - peso_brand) * generico + peso_brand * conoscenza), 2)
    if t["citato"] == 0 and conoscenza == 0:
        giudizio = "assente"
    else:
        giudizio = next(g for soglia, g in FASCE if valore >= soglia)
    dati["ranking_calcolo"] = {
        "formula": "100*((1-peso_brand)*(0.50*presenza+0.25*copertura+0.25*quota)+peso_brand*conoscenza)",
        "presenza": round(presenza, 4), "copertura": round(copertura, 4), "quota": round(quota, 4),
        "generico": round(generico, 4), "conoscenza": round(conoscenza, 4), "peso_brand": round(peso_brand, 4),
        "fasce": FASCE}
    return valore, giudizio


def riassumi(url, dominio, analisi, elenco, report_id, report, c, brand=(), giudizi=None, tipi=None):
    """`dati`: la fotografia minima. Testi e fonti complete restano nella cartella dati.

    Le domande in `brand` non entrano nei conti delle generiche: per quelle conta
    il giudizio di conoscenza in `giudizi` ({(domanda, superficie): {"esito", "motivo"}}).
    `tipi` ({nome: tipo}): si contano come concorrenti solo i "negozio"."""
    tipi = tipi or {}
    esclusi = {n: t for n, t in tipi.items() if t != "negozio"}
    sup = superfici(c)
    brand_l = {q.lower().strip() for q in brand}
    giudizi = giudizi or {}
    k_sup = {s: {e: 0 for e in PUNTI_CONOSCENZA} | {"risposte_valide": 0} for s in sup}
    k_dom, k_punti = [], 0.0
    per_sup = {s: {"risposte": 0, "risposte_valide": 0, "citato": 0, "ai_overview_non_mostrato": 0} for s in sup}
    per_domanda, conc_conta, fonti_conta = [], {}, {}
    domande_valide = domande_citato = citazioni_conc = 0
    for pr in report.get("promptRuns", []):
        if (pr.get("promptValue") or "").lower().strip() in brand_l:
            righe = {}
            for run in pr.get("runs", []):
                s, esito = run.get("model"), esito_risposta(run)
                fonti_run = fonti(run)
                for f in fonti_run:
                    fonti_conta[f] = fonti_conta.get(f, 0) + 1
                g = giudizi.get((pr["promptValue"].lower().strip(), s))
                if esito != "ok" or not g:
                    righe[s] = {"esito": esito if esito != "ok" else "non giudicata"}
                    continue
                ks = k_sup.setdefault(s, {e: 0 for e in PUNTI_CONOSCENZA} | {"risposte_valide": 0})
                ks["risposte_valide"] += 1
                ks[g["esito"]] += 1
                k_punti += PUNTI_CONOSCENZA[g["esito"]]
                righe[s] = {"conoscenza": g["esito"], "motivo": g.get("motivo", "")[:160]}
            k_dom.append({"domanda": pr.get("promptValue"), "superfici": righe})
            continue
        righe, valida, citato = {}, False, False
        for run in pr.get("runs", []):
            s = run.get("model")
            p = per_sup.setdefault(s, {"risposte": 0, "risposte_valide": 0, "citato": 0, "ai_overview_non_mostrato": 0})
            p["risposte"] += 1
            esito = esito_risposta(run)
            if esito == "AI Overview non mostrato":
                p["ai_overview_non_mostrato"] += 1
            if esito != "ok":
                righe[s] = {"esito": esito}
                continue
            valida = True
            p["risposte_valide"] += 1
            conc = sorted(set(run.get("competitorsMentioned") or []) - set(esclusi))
            citazioni_conc += len(conc)
            for n in conc:
                conc_conta[n] = conc_conta.get(n, 0) + 1
            for f in fonti(run):
                fonti_conta[f] = fonti_conta.get(f, 0) + 1
            if run.get("brandMentioned"):
                p["citato"] += 1
                citato = True
            righe[s] = {"citato": bool(run.get("brandMentioned")), "concorrenti": conc}
        domande_valide += valida
        domande_citato += citato
        per_domanda.append({"domanda": pr.get("promptValue"), "superfici": righe})
    risposte = sum(p["risposte"] for p in per_sup.values())
    attese = (len(elenco) - len(brand_l)) * c["RUNS_PER_PROMPT"] * len(sup)
    proprio = [f for f in fonti_conta if f == dominio or f.endswith("." + dominio)]
    return {
        "analizzato_il": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "url": url,
        "dominio": dominio,
        "marchio": analisi.get("brandName"),
        "alias": analisi.get("aliases") or [],
        "paese": "IT",
        "elmo_report": report_id,
        "ripetizioni": c["RUNS_PER_PROMPT"],
        "domande": elenco,
        "conoscenza": {
            "domande": [q for q in elenco if q.lower().strip() in brand_l],
            "superfici": k_sup,
            "per_domanda": k_dom,
            "risposte_valide": sum(v["risposte_valide"] for v in k_sup.values()),
            "punti": k_punti,
        },
        "concorrenti": [x.get("name") for x in report.get("competitors", []) if x.get("name") not in esclusi],
        "concorrenti_esclusi": esclusi,
        "superfici": per_sup,
        "per_domanda": per_domanda,
        "totali": {
            "risposte_attese": attese,
            "risposte": risposte,
            "risposte_valide": sum(p["risposte_valide"] for p in per_sup.values()),
            "citato": sum(p["citato"] for p in per_sup.values()),
            "domande_valide": domande_valide,
            "domande_citato": domande_citato,
            "citazioni_concorrenti": citazioni_conc,
        },
        "concorrenti_piu_citati": sorted(conc_conta.items(), key=lambda x: -x[1])[:10],
        "fonti_piu_citate": sorted(fonti_conta.items(), key=lambda x: -x[1])[:10],
        "sito_citato_come_fonte": sum(fonti_conta[f] for f in proprio),
        "crediti_stimati": len(elenco) * c["RUNS_PER_PROMPT"] * sum(CREDITI.get(s, 7) for s in sup),
    }


def controlla_copertura(dati):
    """Sotto l'80% di risposte valide (AI Overview non mostrato escluso dal conto) l'analisi e' fallita."""
    sup = dati["superfici"]
    attese = dati["totali"]["risposte_attese"] - sum(p["ai_overview_non_mostrato"] for p in sup.values())
    valide = dati["totali"]["risposte_valide"]
    # Le domande sul brand contano solo se c'erano: le loro risposte valide si sommano alle attese.
    k = dati.get("conoscenza") or {}
    if k.get("domande"):
        per_dom = [r for d in k["per_domanda"] for r in d["superfici"].values()]
        attese += sum(1 for r in per_dom if r.get("esito") != "AI Overview non mostrato")
        valide += k["risposte_valide"]
    dati["totali"]["copertura_raccolta"] = round(valide / attese, 4) if attese else 0.0
    if attese and valide / attese < COPERTURA_MINIMA:
        raise RuntimeError(f"copertura {valide}/{attese} sotto l'{int(COPERTURA_MINIMA * 100)}%")


SISTEMA_SCHEDA = (
    "Scrivi in italiano una breve relazione (120-180 parole, testo semplice, niente titoli ne' elenchi) sulla "
    "presenza di un negozio online nelle risposte delle IA (ChatGPT, Gemini, Google AI Mode, Google AI Overview). "
    "Usa SOLO i numeri e i nomi presenti nel JSON fornito; non inventare dati, cause o consigli che non "
    "discendano direttamente da quei numeri. Riporta i numeri con il loro denominatore (es. 3 risposte su 38). "
    "Se AI Overview non e' stato mostrato, dillo come fatto e non come errore. Le domande sono di due tipi: "
    "quelle sul brand (in 'conoscenza') dicono se le IA conoscono il negozio quando lo si nomina; le altre "
    "dicono se lo citano quando un utente cerca prodotti senza nominarlo. Parla di entrambe. Chiudi con una "
    "frase su cosa indicano i concorrenti piu' citati (sono solo negozi: marketplace e produttori in "
    "'concorrenti_esclusi' non contano come concorrenti e non vanno presentati come tali)."
)


def deepseek(c, sistema, utente, max_tokens=600, json_mode=False):
    corpo = {
        "model": c.get("DEEPSEEK_MODEL") or "deepseek-chat",
        "temperature": 0.2,
        "max_tokens": max_tokens,
        "messages": [{"role": "system", "content": sistema}, {"role": "user", "content": utente}],
    }
    if json_mode:
        corpo["response_format"] = {"type": "json_object"}
    req = urllib.request.Request(
        (c.get("DEEPSEEK_URL") or "https://api.deepseek.com").rstrip("/") + "/chat/completions",
        data=json.dumps(corpo).encode(),
        headers={"Authorization": f"Bearer {c['DEEPSEEK_API_KEY']}", "Content-Type": "application/json"})
    ultimo = None
    for tentativo in range(3):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                risposta = json.load(r)
            return risposta["choices"][0]["message"]["content"].strip(), risposta.get("usage")
        except Exception as e:
            ultimo = e
            time.sleep(5 * (tentativo + 1))
    raise RuntimeError(f"DeepSeek non ha risposto: {ultimo}")


def deepseek_json(c, sistema, utente, max_tokens=600):
    """Come deepseek(), ma vuole un oggetto JSON: se arriva malformato o troncato richiede, fino a 3 volte."""
    for tentativo in range(3):
        testo, _ = deepseek(c, sistema, utente, max_tokens=max_tokens, json_mode=True)
        try:
            g = json.loads(testo)
            if isinstance(g, dict):
                return g
        except json.JSONDecodeError:
            pass
    raise RuntimeError(f"DeepSeek ha risposto con JSON non valido 3 volte: {testo[:120]!r}")


SISTEMA_DOMANDE = (
    "Devi scrivere le domande con cui misurare se un negozio online compare nelle risposte delle IA "
    "(ChatGPT, Gemini, Google) per un consumatore italiano. Ricevi un JSON con: il nome del negozio (da NON "
    "usare), i concorrenti (da NON usare), e alcune domande in inglese proposte da un altro strumento, che "
    "servono solo a capire cosa vende il negozio. Scrivi esattamente N domande che un consumatore italiano, "
    "che vive in Italia e compra online, scriverebbe davvero a un assistente IA o su Google per trovare dove "
    "comprare quei prodotti. Regole: italiano parlato e naturale; copri le categorie di prodotto principali "
    "del negozio, una domanda per intenzione, senza doppioni; mescola domande generiche (miglior sito per...) "
    "e specifiche (un tipo di prodotto, un bisogno, un prezzo); niente spedizione internazionale, dazi, "
    "dogane o 'dall'estero'; nessun nome di negozio, marca o sito. "
    "Rispondi solo con JSON: {\"domande\": [...]}."
)
# Segni di domande pensate per chi compra dall'estero, o non scritte in italiano.
STONATE = re.compile(r"dogan|dazi|internazional|in tutto il mondo|dall'estero|worldwide|ship|\bbest\b|\bstore\b", re.I)


def in_italiano(c, proposte, n, nomi, concorrenti, dominio):
    richiesta = json.dumps({"N": n, "negozio": nomi, "concorrenti": concorrenti, "domande_inglese": proposte},
                           ensure_ascii=False)
    nota, scartate = "", []
    for _ in range(3):
        g = deepseek_json(c, SISTEMA_DOMANDE, richiesta + nota, max_tokens=1200)
        domande_it = [q.strip() for q in g.get("domande", []) if isinstance(q, str) and q.strip()]
        scartate = [q for q in domande_it if STONATE.search(q) or nomina_negozio(q, nomi + concorrenti, dominio)]
        if len(domande_it) == n and not scartate:
            return domande_it
        nota = (f"\n\nIl tentativo precedente aveva {len(domande_it)} domande invece di {n}"
                + (f" e queste non rispettano le regole: {json.dumps(scartate, ensure_ascii=False)}" if scartate else "")
                + ". Riscrivi tutto l'elenco.")
    raise RuntimeError(f"domande in italiano non accettabili dopo 3 tentativi: {scartate}")


SISTEMA_CONCORRENTI = (
    "Ricevi un negozio online italiano (con la descrizione del suo sito) e un elenco di nomi che le IA citano "
    "come suoi concorrenti, con il dominio quando c'e'. Classifica ogni nome in uno di questi tipi: "
    "\"negozio\" = un rivenditore che vende prodotti di piu' marche ai consumatori, online o con punti vendita "
    "(anche una catena o una farmacia); \"marketplace\" = una piattaforma dove vendono terzi o un comparatore "
    "di prezzi (Amazon, eBay, Trovaprezzi...); \"produttore\" = una marca o un'azienda che produce o distribuisce "
    "i prodotti, anche se ha un suo negozio online o negozi monomarca (LEGO, Hasbro, una marca di cosmetici); "
    "\"altro\" = siti di informazione, recensioni, forum, enti, o nomi che non sono aziende. "
    "Rispondi solo con JSON: {\"tipi\": {\"<nome esattamente come ricevuto>\": \"<tipo>\"}}."
)


def classifica_concorrenti(c, voci, sito, dominio, cartella):
    """{nome: tipo} per i concorrenti in `voci` ([{name, domain}]). Cache in concorrenti.json nella cartella."""
    percorso = os.path.join(cartella, "concorrenti.json")
    tipi = json.load(open(percorso)) if os.path.exists(percorso) else {}
    nuovi = {}
    for v in voci:
        if v.get("name") and v["name"] not in tipi:
            nuovi[v["name"]] = v.get("domain") or ""
    if nuovi:
        richiesta = json.dumps({"negozio": {"dominio": dominio, "sito": {k: sito.get(k) for k in ("titolo", "descrizione")}},
                                "nomi": [{"nome": n, "dominio": d} for n, d in nuovi.items()]}, ensure_ascii=False)
        g = deepseek_json(c, SISTEMA_CONCORRENTI, richiesta, max_tokens=800).get("tipi") or {}
        for n in nuovi:
            tipo = g.get(n)
            if MARKETPLACE.search(n) or MARKETPLACE.search(nuovi[n]):
                tipo = "marketplace"
            tipi[n] = tipo if tipo in TIPI_CONCORRENTE else "negozio"
        with open(percorso, "w") as f:
            json.dump(tipi, f, ensure_ascii=False, indent=1)
    return tipi


def descrivi_sito(url):
    """Titolo, descrizione e un estratto del testo della home: il metro per giudicare se un'IA conosce il negozio."""
    req = urllib.request.Request(url, headers={"User-Agent": AGENTE, "Accept-Language": "it-IT,it;q=0.9"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            html = r.read(2_000_000).decode(r.headers.get_content_charset() or "utf-8", errors="replace")
    except Exception as e:
        return {"errore": f"{type(e).__name__}: {e}"[:200]}
    trova = lambda pat: htmllib.unescape((re.search(pat, html, re.I | re.S) or [None, ""])[1])
    testo = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", html)
    testo = re.sub(r"(?s)<[^>]+>", " ", testo)
    testo = re.sub(r"\s+", " ", htmllib.unescape(testo)).strip()
    return {"titolo": trova(r"<title[^>]*>(.*?)</title>").strip()[:200],
            "descrizione": trova(r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']*)').strip()[:400],
            "testo": testo[:3000]}


SISTEMA_CONOSCENZA = (
    "Giudichi se la risposta di un assistente IA dimostra di CONOSCERE un negozio online, non solo di saperne "
    "riassumere il sito. Attenzione: gli assistenti cercano sul web prima di rispondere, quindi descrivere "
    "cosa vende il negozio con le parole della sua home NON e' conoscenza. Ricevi un JSON con il negozio "
    "(nome, dominio), cosa dice di se' il suo sito (titolo, descrizione, estratto della home), la domanda e la "
    "risposta. Esiti: "
    "\"conosce\" se la risposta riporta fatti specifici sul negozio che NON vengono dal suo sito e sono "
    "pertinenti alla domanda: recensioni o punteggi di piattaforme terze con numeri, pregi e difetti concreti "
    "segnalati dai clienti, un confronto concreto (prezzi, assortimento, spedizioni, servizio) fra il negozio "
    "e altri negozi nominati; "
    "\"vago\" se parla del negozio ma solo con informazioni del suo sito, frasi generiche valide per qualsiasi "
    "negozio, consigli generali (controlla le recensioni, paga con carta) o deduzioni dal nome, oppure se "
    "elenca concorrenti o alternative senza dire niente di specifico su questo negozio (saper elencare "
    "negozi simili non dimostra di conoscere questo); "
    "\"non_conosce\" se dice di non avere informazioni, non lo trova o risponde parlando d'altro senza "
    "nominarlo; "
    "\"confonde\" se lo scambia con un'altra azienda o gli attribuisce un'attivita' diversa. "
    "Rispondi solo con JSON: {\"esito\": \"...\", \"motivo\": \"una frase che citi il fatto decisivo\"}."
)


def giudica_conoscenza(c, report, brand, marchio, dominio, sito):
    brand_l = {q.lower().strip() for q in brand}
    giudizi = []
    for pr in report.get("promptRuns", []):
        if (pr.get("promptValue") or "").lower().strip() not in brand_l:
            continue
        for run in pr.get("runs", []):
            if esito_risposta(run) != "ok":
                continue
            utente = json.dumps({"negozio": {"nome": marchio, "dominio": dominio}, "sito": sito,
                                 "domanda": pr["promptValue"], "risposta": run["textContent"][:6000]},
                                ensure_ascii=False)
            g = deepseek_json(c, SISTEMA_CONOSCENZA, utente, max_tokens=300)
            if g.get("esito") not in PUNTI_CONOSCENZA:
                raise RuntimeError(f"giudizio di conoscenza non valido: {g.get('esito')!r}")
            giudizi.append({"domanda": pr["promptValue"], "superficie": run.get("model"),
                            "esito": g["esito"], "motivo": str(g.get("motivo", ""))})
    return giudizi


def scrivi_scheda(c, dati, giudizio, valore):
    utente = json.dumps({"giudizio": giudizio, "ranking": valore,
                         **{k: v for k, v in dati.items() if k not in ("per_domanda", "configurazione", "impronta_sha256")}}, ensure_ascii=False)
    return deepseek(c, SISTEMA_SCHEDA, utente, max_tokens=800)


def analizza(url):
    c = config()
    url, dominio = dominio_di(url)
    if not c["ELMO_API_KEY"]:
        raise RuntimeError("ELMO_ADMIN_KEY mancante in .env")
    if not c.get("DEEPSEEK_API_KEY"):
        # Prima di spendere crediti: senza scheda l'analisi non e' completa.
        raise RuntimeError("DEEPSEEK_API_KEY mancante in .env")
    n = int(c.get("SCIPIO_DOMANDE") or 10)
    controlla_limiti(c, crediti_stimati(c, n))

    cartella = os.path.join(c["SCIPIO_DATI_DIR"], datetime.date.today().isoformat(),
                            f"{dominio}-{time.strftime('%H%M%S')}")
    os.makedirs(cartella, mode=0o700, exist_ok=True)

    def salva_file(nome, oggetto):
        with open(os.path.join(cartella, nome), "w") as f:
            json.dump(oggetto, f, ensure_ascii=False, indent=1)

    log(f"{dominio}: analisi del sito e domande (Elmo analyze)")
    a, proposte = domande(c, url, dominio)
    salva_file("analyze.json", a)
    # Elmo analyze propone domande in inglese e per clienti esteri anche per un sito
    # italiano: servono solo a capire cosa vende, le domande vere le scrive DeepSeek.
    nomi = [x for x in [a.get("brandName", "")] + list(a.get("aliases") or []) if x]
    concorrenti = [x["name"] for x in a.get("competitors") or [] if x.get("name")]
    marchio = a.get("brandName") or dominio
    sito = descrivi_sito(url)
    salva_file("sito.json", sito)
    tipi = classifica_concorrenti(c, a.get("competitors") or [], sito, dominio, cartella)
    rivale = next((x for x in concorrenti if tipi.get(x) == "negozio"), None)
    brand = [(DOMANDA_BRAND_SENZA_CONCORRENTE if "{concorrente}" in q and not rivale else q)
             .format(dominio=dominio, marchio=marchio, concorrente=rivale or "")
             for q in DOMANDE_BRAND][:n]
    generiche = in_italiano(c, proposte, n - len(brand), nomi, concorrenti, dominio) if n > len(brand) else []
    elenco = brand + generiche
    salva_file("domande.json", {"proposte_elmo": proposte, "brand": brand, "generiche": generiche})

    stima = crediti_stimati(c, len(elenco))
    controlla_limiti(c, stima)
    log(f"{dominio}: report Elmo con {len(elenco)} domande su {', '.join(superfici(c))}, ~{stima} crediti")
    r = elmo_api(c, "POST", "/reports", {"brandName": a.get("brandName") or dominio,
                                         "brandAliases": (a.get("aliases") or [])[:10],
                                         "brandWebsite": url, "manualPrompts": elenco})
    report_id = r["reportId"]
    salva_file("elmo.json", {"report_id": report_id, "url": url, "domande": elenco})
    report = aspetta_report(report_id, int(c.get("SCIPIO_TIMEOUT_MINUTI") or 80))
    salva_file("report.json", report)
    salva_file("elmo.json", {"report_id": report_id, "url": url, "domande": elenco, "jev": versione_jev(),
                             "raccolta": date_report(report_id)})
    with open(registro_crediti(c), "a") as f:
        f.write(json.dumps({"giorno": datetime.date.today().isoformat(), "dominio": dominio, "report": report_id,
                            "crediti": crediti_stimati(c, len(elenco))}) + "\n")
    return da_cartella(cartella, c)


def da_cartella(cartella, c=None):
    """Rifa' conti, giudizi, ranking e scheda da una cartella gia' salvata: nessun credito Cloro."""
    c = c or config()

    def leggi(nome, vuoto=None):
        percorso = os.path.join(cartella, nome)
        return json.load(open(percorso)) if os.path.exists(percorso) else vuoto

    a, report, e = leggi("analyze.json"), leggi("report.json"), leggi("elmo.json")
    if isinstance(report, str):
        report = json.loads(report)
    url, dominio = dominio_di(e["url"])
    brand = (leggi("domande.json", {}) or {}).get("brand") or []
    giudizi = []
    if brand:
        giudizi = leggi("conoscenza.json")
        if giudizi is None:
            sito = leggi("sito.json") or descrivi_sito(url)
            giudizi = giudica_conoscenza(c, report, brand, a.get("brandName") or dominio, dominio, sito)
            with open(os.path.join(cartella, "conoscenza.json"), "w") as f:
                json.dump(giudizi, f, ensure_ascii=False, indent=1)
    mappa = {(g["domanda"].lower().strip(), g["superficie"]): g for g in giudizi}
    voci = list(report.get("competitors") or [])
    noti = {v.get("name") for v in voci}
    for pr in report.get("promptRuns", []):
        for run in pr.get("runs", []):
            voci += [{"name": n} for n in run.get("competitorsMentioned") or [] if n not in noti]
            noti |= set(run.get("competitorsMentioned") or [])
    sito = leggi("sito.json") or descrivi_sito(url)
    tipi = classifica_concorrenti(c, voci, sito, dominio, cartella)
    dati = riassumi(url, dominio, a, e["domande"], e["report_id"], report, c, brand, mappa, tipi)
    dati["copertura_servizi"] = copertura_servizi(report, e["domande"], c)
    dati["configurazione"] = configurazione(c, e, dati)
    return concludi(c, url, dominio, dati, cartella)


def copertura_servizi(report, elenco, c):
    """Per servizio: risposte attese, risposte AI, nessuna risposta AI (Google non ha mostrato
    l'AI Overview: e' un fatto, non un errore) e raccolta fallita (risposta mancante o vuota)."""
    sup = superfici(c)
    attese = len(elenco) * c["RUNS_PER_PROMPT"]
    cop = {s: {"attese": attese, "risposte_ai": 0, "nessuna_risposta_ai": 0, "raccolta_fallita": attese} for s in sup}
    for pr in report.get("promptRuns", []):
        for run in pr.get("runs", []):
            v = cop.setdefault(run.get("model"), {"attese": 0, "risposte_ai": 0, "nessuna_risposta_ai": 0,
                                                  "raccolta_fallita": 0})
            esito = esito_risposta(run)
            if esito == "ok":
                v["risposte_ai"] += 1
            elif esito == "AI Overview non mostrato":
                v["nessuna_risposta_ai"] += 1
            else:
                continue
            v["raccolta_fallita"] = max(0, v["raccolta_fallita"] - 1)
    return cop


def configurazione(c, elmo, dati):
    raccolta = elmo.get("raccolta") or (date_report(elmo["report_id"]) if elmo.get("report_id") else {})
    return {"versione_metodo": VERSIONE, "paese": "IT", "lingua": "it",
            "servizi": superfici(c), "fornitore_raccolta": "Cloro", "ripetizioni": c["RUNS_PER_PROMPT"],
            "domande": len(dati["domande"]), "domande_brand": len((dati.get("conoscenza") or {}).get("domande") or []),
            "raccolta": raccolta,
            "giudici": {"menzioni": {"modello": "Jev", "versione": elmo.get("jev") or versione_jev(),
                                     "fornitore": "TypeSafe"},
                        "conoscenza_e_scheda": {"modello": c.get("DEEPSEEK_MODEL") or "deepseek-chat",
                                                "fornitore": "DeepSeek"}}}


def impronta(cartella):
    """SHA-256 di ogni file raccolto (impronte.sha256, formato di sha256sum) e, nei dati,
    l'impronta di quell'elenco: rifacendo i conti sui file si verifica che nulla e' cambiato."""
    righe = []
    for nome in sorted(os.listdir(cartella)):
        if nome in ("risultato.json", "impronte.sha256") or not nome.endswith(".json"):
            continue
        with open(os.path.join(cartella, nome), "rb") as f:
            righe.append(f"{hashlib.sha256(f.read()).hexdigest()}  {nome}\n")
    elenco = "".join(righe)
    with open(os.path.join(cartella, "impronte.sha256"), "w") as f:
        f.write(elenco)
    return hashlib.sha256(elenco.encode()).hexdigest()


def data_it(iso):
    try:
        return datetime.datetime.fromisoformat(str(iso).replace(" ", "T")[:19]).strftime("%d/%m/%Y")
    except ValueError:
        return str(iso)


def piede(scheda, dati, versione):
    """Le righe fisse in fondo alla scheda, scritte dal programma e non dal modello."""
    k = dati.get("configurazione") or {}
    g = k.get("giudici") or {}
    nome = lambda s: NOMI_SUPERFICI.get(s, s)
    rip = k.get("ripetizioni", 1)
    raccolta = (k.get("raccolta") or {}).get("fine") or dati.get("analizzato_il")
    cop = []
    for s, v in (dati.get("copertura_servizi") or {}).items():
        extra = [f"{v['nessuna_risposta_ai']} senza risposta AI"] if v["nessuna_risposta_ai"] else []
        extra += [f"{v['raccolta_fallita']} raccolta fallita"] if v["raccolta_fallita"] else []
        cop.append(f"{nome(s)} {v['risposte_ai']} su {v['attese']}" + (f" ({', '.join(extra)})" if extra else ""))
    righe = [
        "Valore indicativo: misura singola, " + ("ogni domanda posta una volta per servizio." if rip == 1
                                                  else f"ogni domanda posta {rip} volte per servizio."),
        f"Metodo: Scipio, {versione}",
        f"Giudici: Jev {(g.get('menzioni') or {}).get('versione', '?')} (TypeSafe) per le menzioni; "
        f"DeepSeek {(g.get('conoscenza_e_scheda') or {}).get('modello', '?')} per la conoscenza del negozio e il testo.",
        f"Configurazione: Italia, lingua italiana; {', '.join(nome(s) for s in k.get('servizi') or [])} tramite Cloro; "
        f"{k.get('domande', '?')} domande ({k.get('domande_brand', 0)} sul negozio); "
        f"{rip} {'ripetizione' if rip == 1 else 'ripetizioni'}; raccolta del {data_it(raccolta)}.",
    ]
    if cop:
        righe.append("Copertura: " + "; ".join(cop) + ".")
    if dati.get("impronta_sha256"):
        righe.append(f"Impronta SHA-256 dei dati raccolti: {dati['impronta_sha256']}")
    return (scheda or "").rstrip() + "\n\n" + "\n".join(righe)


def concludi(c, url, dominio, dati, cartella):
    controlla_copertura(dati)
    valore, giudizio = ranking(dati)
    dati["impronta_sha256"] = impronta(cartella)
    scheda, uso = scrivi_scheda(c, dati, giudizio, valore)
    scheda = piede(scheda, dati, VERSIONE)
    dati["scheda_modello"] = {"modello": c.get("DEEPSEEK_MODEL") or "deepseek-chat", "uso": uso}
    risultato = {"versione": VERSIONE, "url": url, "dominio": dominio, "dati": dati,
                 "scheda": scheda, "giudizio": giudizio, "ranking": valore}
    with open(os.path.join(cartella, "risultato.json"), "w") as f:
        json.dump(risultato, f, ensure_ascii=False, indent=1)
    log(f"{dominio}: fatto, ranking {valore} ({giudizio}); dati in {cartella}")
    return risultato


# ---------------------------------------------------------------- uscite

def leggibile(r):
    d = r["dati"]
    righe = [f"Dominio    {r['dominio']}", f"Indirizzo  {r['url']}", f"Giudizio   {r['giudizio']}",
             f"Ranking    {r['ranking']}", f"Versione   {r['versione']}"]
    if d.get("dummy"):
        righe.append("ATTENZIONE risultato finto")
    calc = d.get("ranking_calcolo")
    if calc:
        righe.append(f"Calcolo    presenza {calc['presenza']}, copertura {calc['copertura']}, quota {calc['quota']}"
                     f", conoscenza {calc.get('conoscenza', 0)} (peso {calc.get('peso_brand', 0)})")
    sup = d.get("superfici") or {}
    if sup:
        righe += ["", "Domande generiche     citato / risposte valide"]
        for s, v in sup.items():
            extra = f"  (AI Overview non mostrato {v['ai_overview_non_mostrato']})" if v.get("ai_overview_non_mostrato") else ""
            righe.append(f"  {s:<20} {v['citato']:>3} / {v['risposte_valide']}{extra}")
    k = d.get("conoscenza") or {}
    if k.get("domande"):
        righe += ["", "Conoscenza del brand    conosce / vago / non conosce / confonde"]
        for s, v in k["superfici"].items():
            righe.append(f"  {s:<20} {v['conosce']:>3} / {v['vago']} / {v['non_conosce']} / {v['confonde']}")
    if d.get("concorrenti_piu_citati"):
        righe += ["", "Concorrenti piu' citati: " + ", ".join(f"{n} ({k})" for n, k in d["concorrenti_piu_citati"])]
    if d.get("domande"):
        righe += ["", "Domande:"] + [f"  - {q}" for q in d["domande"]]
    righe += ["", "Scheda", "", r["scheda"] or "(nessuna)"]
    return "\n".join(righe)


def salva(url, fn):
    sys.path.insert(0, "/opt/elmo-scripts/testimone")
    import testimone as t

    url, dominio = dominio_di(url)
    firma = t.esecutore()
    riga = t.prendi(firma, dominio=dominio, url=url)
    if riga is None:
        print(f"nessuna riga 'da fare' per {dominio} in analisi_aeo: niente salvato", file=sys.stderr)
        return 2
    t.log(f"presa riga {riga['id']} {riga['dominio']} come {firma}, analizzo {riga['url']}")
    try:
        campi = t.valida(fn(riga["url"]))
        stato, campi["errore"] = "fatto", None
    except Exception as e:
        campi, stato = {"versione": VERSIONE, "errore": t.una_riga_di_errore(e)}, "fallito"
    if not t.chiudi(firma, riga["id"], stato, **campi):
        t.log(f"riga {riga['id']}: non porta piu' la nostra firma, esito non scritto")
        return 1
    t.log(f"riga {riga['id']}: {stato}" + (f" ({campi['errore']})" if stato == "fallito" else ""))
    return 0 if stato == "fatto" else 1


def main():
    p = argparse.ArgumentParser(prog="scatto", description="Scatto: analisi AEO di un negozio dal suo indirizzo")
    p.add_argument("url")
    modo = p.add_mutually_exclusive_group()
    modo.add_argument("--json", action="store_true", help="il risultato JSON su stdout")
    modo.add_argument("--save_to_db", action="store_true", help="scrive il risultato in analisi_aeo del Testimone")
    p.add_argument("--finto", action="store_true", help="risultato finto, nessuna domanda e nessun credito")
    p.add_argument("--da-cartella", metavar="DIR", help="ricalcola da una cartella dati gia' salvata (url ignorato)")
    p.add_argument("--leggibile", action="store_true", help=argparse.SUPPRESS)
    args = p.parse_args()
    fn = analizza_finto if args.finto else analizza
    if args.da_cartella:
        fn = lambda _url: da_cartella(args.da_cartella)
    try:
        if args.save_to_db:
            return salva(args.url, fn)
        risultato = fn(args.url)
    except Exception as e:
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        return 1
    print(json.dumps(risultato, ensure_ascii=False) if args.json else leggibile(risultato))
    return 0


if __name__ == "__main__":
    sys.exit(main())
