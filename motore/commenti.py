"""Motore dei commenti di Zampe d'Italia.

Legge i commenti dei reel recenti (Instagram API with Instagram Login), riconosce i formati del gioco,
aggiorna docs/data/animali.json e risponde secondo le regole del piano.

Uso:
  python motore/commenti.py                 # gira davvero (serve IG_TOKEN nell'ambiente)
  python motore/commenti.py --prova FILE    # legge commenti finti da un JSON e stampa le risposte, senza Instagram
  python motore/commenti.py --ricostruisci [--a-secco]   # rilegge tutti i commenti con Claude e rifà la mappa

I commenti li legge Claude (motore/lettore.py), tutti quelli di una persona insieme; il codice controlla ogni dato.

Solo libreria standard, così gira su GitHub Actions senza installare niente.
"""
import json, os, random, re, sys, time, unicodedata, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
from math import cos, radians, sqrt
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lettore
import squadre
import coppa  # la Coppa delle Zampe (campionato settimanale tra comuni)

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(os.environ.get("ZAMPE_OUT", ROOT))  # le prove scrivono altrove, mai sulla mappa vera
ANIMALI = OUT / "docs/data/animali.json"
STATO = OUT / "motore/stato.json"
COMUNI = ROOT / "dati/comuni_min.json"
API = "https://graph.instagram.com/v23.0"

GIORNI_REEL = 7            # si leggono i commenti dei reel pubblicati negli ultimi 7 giorni
QUOTA_RISPOSTE = 0.30      # a chi ci segue già si risponde a campione; a chi non ci segue sempre, con l'invito
MAX_RISPOSTE_ORA = 200
MAX_ANIMALI_PER_UTENTE = 5
EDIFICI = [(5, "la fontanella", "⛲"), (10, "il parco cani", "🌳"), (25, "il gattile", "🏠"), (50, "la clinica veterinaria", "🏥"),
           (100, "la piazza dei Fondatori", "🏛️"), (250, "il grande parco", "🎡")]  # come in docs/app.js
PRIMA_ELEZIONE = "2026-11-01"  # ogni domenica alle 20:45 si elegge il Capobranco di ogni comune con almeno 3 luci (prima della puntata delle 21)
HALLOWEEN_FINO = "2026-11-02"  # fino a questo giorno gli animali di chi ci segue hanno il costume
SOGLIA_ALTRI = 15  # con 15 luci gli altri animali entrano nella sfida: Cani contro Gatti contro Altri (anche in copione.py)
# il Boost del giorno, uguale per tutti: (tipi di punti moltiplicati, per quanto, frase per sito e reel). Come in docs/app.js
BOOST_GIORNI = [(("giornaliero",), 2, "Lunedì dei commenti: commentare vale doppio"), (("tag",), 2, "Martedì degli amici: ogni amico vale doppio"),
                (("giornaliero",), 3, "Mercoledì triplo: commentare vale il triplo"), (("tag",), 2, "Giovedì degli amici: ogni amico vale doppio"),
                (("giornaliero", "tag"), 2, "Venerdì doppio: commenti e amici valgono doppio"), (("tag",), 3, "Sabato degli amici: ogni amico vale il triplo"),
                (("giornaliero", "tag"), 2, "Domenica doppia: commenti e amici valgono doppio")]
def boost_del_giorno():
    from zoneinfo import ZoneInfo
    return BOOST_GIORNI[datetime.now(ZoneInfo("Europe/Rome")).weekday()]
MISSIONI_PREMIO = 10  # chi completa le missioni del giorno (commento + almeno un amico portato)

PUNTI = {"animale": 10, "fondatore": 20, "tifo": 5, "sogno": 10, "stella": 0, "giornaliero": 5, "tag": 3, "segue": 10, "amico_segue": 15}
FOLLOWER = None  # follower veri dell'account, letti a ogni giro (main)
TRAGUARDI = [1000, 2000]  # 1.000: nevica sulla mappa (raggiunto il 30/10) · 2.000: fuochi d'artificio su tutta la mappa
BOOST_FINO = "2026-11-08"  # Settimana del follow, allungata da Alberto il 31/10: fino a domenica 8 novembre SEGUO vale +30
BOOST = datetime.now(timezone.utc).date().isoformat() <= BOOST_FINO
if BOOST: PUNTI["segue"] = 30

# ---------- testo ----------
def norm(s):
    s = unicodedata.normalize("NFD", str(s).lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ]", " ", s.replace("’", "'"))).strip()

def nome_proprio(s):
    s = re.sub(r"[^\w' -]", "", s, flags=re.UNICODE).strip()
    return " ".join(w[:1].upper() + w[1:] for w in s.split())[:24]

# ---------- comuni ----------
# Quartieri e nomi comuni che non coincidono col nome ufficiale del comune.
ALIAS = {"mestre": "venezia", "marghera": "venezia", "lido di venezia": "venezia", "ostia": "roma",
         "reggio calabria": "reggio di calabria", "reggio emilia": "reggio nell'emilia", "bozen": "bolzano",
         "pesaro urbino": "pesaro", "forli cesena": "forli", "monza brianza": "monza", "la spezia": "la spezia",
         "aquila": "l'aquila", "laquila": "l'aquila"}

class Comuni:
    def __init__(self, path=COMUNI):
        self.per_nome = {}
        for c, p, r, lat, lng in json.loads(Path(path).read_text()):
            self.per_nome.setdefault(norm(c), []).append({"c": c, "p": p, "r": r, "lat": lat, "lng": lng})
        self.province = {x["p"] for v in self.per_nome.values() for x in v}

    def in_mezzo(self, testo):
        """Frasi libere: un comune dopo "a", "di", "da", "in" ("vive a Bari"). Restituisce (comune, frase senza il comune)."""
        w = norm(testo).split()
        for i, x in enumerate(w):
            if x in ("a", "di", "da", "in", "citta", "comune", "paese") and i + 1 < len(w):
                for n in range(min(5, len(w) - i - 1), 0, -1):
                    c, _ = self.trova(" ".join(w[i + 1:i + 1 + n]))
                    if c:
                        return c, " ".join(w[:i] + w[i + 1 + n:])
        return None, testo

    def in_testa(self, testo):
        """Per i commenti senza virgole: cerca il comune più lungo all'inizio o alla fine ("Treviso Luna golden")."""
        w = norm(testo).split()
        for n in range(min(6, len(w) - 1), 0, -1):
            for parte, resto in ((w[:n], w[n:]), (w[-n:], w[:-n])):
                c, _ = self.trova(" ".join(parte))
                if c:
                    return c, " ".join(resto)
        return None, testo

    def trova(self, testo):
        """Restituisce (comune, None) se trovato, (None, 'provincia') se omonimo senza provincia, (None, None) se sconosciuto."""
        t, prov = norm(testo), None
        m = re.match(r"^(.*\S)\s+([a-z]{2})$", t)  # "altivole tv" (le parentesi le toglie già norm)
        if m and m.group(2).upper() in self.province and ALIAS.get(m.group(1), m.group(1)) in self.per_nome:
            t, prov = m.group(1), m.group(2).upper()
        t = ALIAS.get(t, t)
        lista = self.per_nome.get(t) or self.per_nome.get(t.replace("'", " ")) or self.per_nome.get(t.replace(" ", "'"))
        if not lista:
            return None, None
        if prov:
            lista = [x for x in lista if x["p"] == prov] or lista
        if len(lista) > 1:
            return None, "provincia"
        return lista[0], None

# ---------- razze ----------
# Elenco unico in docs/data/razze.json, lo stesso che usa la mappa: vince il sinonimo più lungo trovato come parola intera.
GATTO_PAROLE = re.compile(r"\b(gatt[oaie]|micio|micia|micetto|micetta|gattino|gattina)\b")
_RAZZE = json.loads((ROOT / "docs/data/razze.json").read_text())
TABELLA = sorted(
    [{"sin": norm(x), "key": r[0], "tipo": "cane", "colore": False} for r in _RAZZE["cani"] for x in r[2]] +
    [{"sin": norm(x), "key": r[0], "tipo": "gatto", "colore": "colore" in r[5].split()} for r in _RAZZE["gatti"] for x in r[2]],
    key=lambda r: -len(r["sin"]))

def cerca_razza(testo, tipo=None):
    t = " " + norm(testo).replace("'", " ") + " "
    return next((r for r in TABELLA if (not tipo or r["tipo"] == tipo) and f" {r['sin']} " in t), None)

def tipo_animale(descr):
    """Cane o gatto? Le parole "gatto/micio" decidono; poi la razza più lunga; i soli colori non bastano per dire gatto."""
    if GATTO_PAROLE.search(norm(descr)):
        return "gatto"
    g, c = cerca_razza(descr, "gatto"), cerca_razza(descr, "cane")
    if g and not g["colore"] and (not c or len(g["sin"]) > len(c["sin"])):
        return "gatto"
    return "cane"

def razza(testo, tipo):
    r = cerca_razza(testo, tipo)
    return r["key"] if r else None

# parole che non sono mai il nome dell'animale
RIEMPITIVE = {"due", "tre", "quattro", "cinque", "i", "le", "gli", "con", "citta", "città", "vivo", "viviamo", "abito", "abitiamo", "nostri", "tuoi", "loro", "allora", "ciao", "ecco", "io", "sono", "ho", "il", "lo", "la", "mio", "mia", "miei", "mie", "si", "chiama", "vive", "abita", "a", "in", "di", "da",
              "ed", "e", "è", "un", "una", "uno", "che", "anche", "noi", "abbiamo", "nostro", "nostra", "zampeditalia", "qui", "sta", "ce", "c"}

def descrittiva(t):
    n = norm(t)
    return bool(re.search(r"\b(gatt[oaie]|gattin[oa]|cane|cana|cani|cagnolin[oa]|cucciol[oa]|razza)\b", n) or cerca_razza(n))

def inizia_descrizione(ws, i):
    """La parola i è l'inizio della razza o del tipo d'animale? ("pastore tedesco", "gatto rosso", "golden")"""
    w = norm(ws[i])
    if re.fullmatch(r"gatt[oaie]|gattin[oa]|cane|cana|cani|cagnolin[oa]|cucciol[oa]|razza", w):
        return True
    coda = " " + norm(" ".join(ws[i:i + 4])) + " "
    return any(coda.startswith(" " + r["sin"] + " ") for r in TABELLA if len(r["sin"]) > 2)

REGIONI = ["friuli venezia giulia", "friuli", "trentino alto adige", "trentino", "alto adige", "valle d'aosta", "emilia romagna", "emilia-romagna",
           "piemonte", "lombardia", "veneto", "liguria", "toscana", "umbria", "marche", "lazio", "abruzzo", "molise", "campania", "puglia",
           "basilicata", "calabria", "sicilia", "sardegna", "regione", "provincia"]

def senza_regioni(t):
    for r in REGIONI:
        t = re.sub(r"(?i)(?<![\w'])" + re.escape(r).replace("\\-", "[- ]").replace("\\ ", "[ -]") + r"(?![\w])", " ", t)
    return re.sub(r"\s+", " ", t).strip()

TIPI_RE = r"(cane|cana|cani|cagnolin[oa]|cucciol[oa]|gatt[oaie]|gattin[oaie]|micio|micia)"

def piu_animali(raw, comuni):
    """"Il mio cane Mia, i miei gatti Tigro e Tempesta, vivo a Reggio Emilia" → più animali nello stesso comune."""
    c, _ = comuni.in_mezzo(raw)
    if not c:
        for p in re.split(r"[,;.\n]", raw):
            c, _ = comuni.trova(p.strip()) if p.strip() else (None, None)
            if c: break
    if not c:
        return None
    trovati = []
    for seg in re.split(r"[,;.\n]", raw):
        m = re.search(r"(?i)\b" + TIPI_RE + r"\b(.*)", seg)
        if not m: continue
        t = "gatto" if norm(m.group(1)).startswith(("gatt", "mic")) else "cane"
        dopo = re.sub(r"(?i)\bsi chiam\w*\b", " ", m.group(2))
        parole = re.findall(r"[A-Za-zÀ-ÿ']+", dopo)
        # un nome è una parola con la maiuscola dopo "cane"/"gatto" che non sia il comune né la razza
        nomi = [w for w in parole if w[0].isupper() and w not in ("E", "Si", "Il", "La", "I", "Lo", "Le", "Gli", "Un", "Una")
                and norm(w) not in norm(c["c"]).split() and not descrittiva(w) and not inizia_descrizione([w], 0)]
        descr = " ".join(w for w in parole if descrittiva(w) or inizia_descrizione([w], 0))
        for n in nomi[:4]:
            trovati.append({"n": nome_proprio(n), "t": t, "razza": razza(descr, t) or ("europeo" if t == "gatto" else "meticcio"), "razza_testo": (descr or t)[:40]})
    return {"k": "multi", "luogo": c, "animali": trovati} if len(trovati) >= 2 else None

# ---------- riconoscimento dei commenti ----------
def analizza(testo, comuni):
    """Trasforma un commento in un'azione del gioco. Restituisce un dict con 'k' (tipo) oppure con 'manca'."""
    raw = re.sub(r"@\w[\w.]*", " ", testo).strip()           # i tag agli amici non fanno parte del formato
    raw = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F]+", " ", raw).strip() if not re.fullmatch(r"[\W_]+", raw) else raw
    raw = senza_regioni(raw)
    t = norm(raw)
    if re.fullmatch(r"rimuovi( tutto)?", t):
        return {"k": "rimuovi"}
    if re.search(r"(?i)\b(ti seguo|seguo|seguito|seguita|follow|followato|followata)\b", raw):
        resto_s = re.sub(r"(?i)\b(ti seguo|seguo|seguito|seguita|ho messo segui|follow|followato|followata|già|gia|anche)\b", " ", raw).strip(" ,.!")
        if not re.search(r"\w", resto_s):
            return {"k": "segue"}
        dentro = analizza(resto_s, comuni)
        if dentro:
            dentro["segue"] = True
            return dentro
        return {"k": "segue"}
    solo = re.sub(r"[\s!.]+", "", testo.lower())
    if solo and re.fullmatch(r"(🐶|🐕|🐩|🦮|cani|cane|teamcani|forzacani)+", solo):
        return {"k": "voto", "t": "cane"}
    if solo and re.fullmatch(r"(🐱|🐈|🐈‍⬛|😺|😸|gatti|gatto|teamgatti|forzagatti)+", solo):
        return {"k": "voto", "t": "gatto"}
    m = re.match(r"^tifo\s*(cani|cane|gatti|gatto)\s*[:,\-]?\s*(.+)$", t)
    if m:
        c, err = comuni.trova(m.group(2))
        if not c:
            return {"k": "tifo", "manca": err or "comune"}
        return {"k": "tifo", "t": "gatto" if m.group(1).startswith("gatt") else "cane", "luogo": c}
    kind = "animale"
    m = re.match(r"^(sogno|stella)\s*[:,\-]\s*(.+)$", raw, flags=re.I)
    if m:
        kind, raw = m.group(1).lower(), m.group(2)
    multi = piu_animali(raw, comuni)
    if multi:
        return multi
    parti = [p.strip() for p in re.split(r"[,;\n]| - | – |\. ", raw) if p.strip(" .")]
    parti = [p.strip(" .") for p in parti]
    if not parti:
        return None
    # 1) il comune: una parte intera, oppure all'inizio o alla fine di una parte ("Tarquinia gatto tigrato", "Leo Treviso"),
    #    oppure dopo "a/di/da/in" in una frase libera ("il mio cane Bobby vive a Bari")
    luogo, err, resto = None, None, []
    for p in parti:
        if not luogo:
            c, e = comuni.trova(p)
            if c:
                luogo = c; continue
            err = err or e
            if len(p.split()) <= 12:
                c, rimanente = comuni.in_testa(p)
                if c:
                    luogo = c
                    # "Genova quinto, Maila": una parola in più accanto al comune è un quartiere, se il nome è altrove
                    if rimanente and not (len(parti) > 1 and len(rimanente.split()) <= 2 and not descrittiva(rimanente)):
                        resto.append(rimanente)
                    continue
        resto.append(p)
    if not luogo:
        c, frase_senza = comuni.in_mezzo(raw)
        if c:
            luogo, resto = c, [frase_senza]
    # 2) il nome: le prime parole che non sono razza, tipo d'animale o parole di riempimento; il resto è la descrizione
    nome, descr = "", []
    for p in resto:
        ws = [w for w in p.split() if norm(w)]
        if not nome and len(ws) == 1 and len(resto) > 1 and ws[0][:1].isupper() and norm(ws[0]) not in RIEMPITIVE:
            nome = nome_proprio(ws[0]); continue  # "Como, Rex, husky": la parola sola col maiuscolo è il nome, anche se somiglia a una razza
        while ws and norm(ws[0]) in RIEMPITIVE:
            ws = ws[1:]
        if not nome and ws and not inizia_descrizione(ws, 0):
            presi = []
            for i, w in enumerate(ws):
                if inizia_descrizione(ws, i) or norm(w) in RIEMPITIVE: break
                presi.append(w)
            if len(presi) <= 3:  # un nome non è una frase intera
                nome = nome_proprio(" ".join(presi)); descr.append(" ".join(ws[len(presi):])); continue
        descr.append(" ".join(ws))
    descr = " ".join(d for d in descr if d).strip()
    if not nome:  # frasi libere: "si chiama Salem", oppure la prima parola con la maiuscola che non sia il comune
        m2 = re.search(r"\bchiama\s+([A-Za-zÀ-ÿ']+)", raw, re.I)
        cand = [m2.group(1)] if m2 else [w for w in re.findall(r"\b[A-ZÀ-Ý][a-zà-ÿ']+", raw)
                                          if norm(w) not in RIEMPITIVE and not descrittiva(w) and not (luogo and norm(w) in norm(luogo["c"]))]
        if cand:
            nome = nome_proprio(cand[0])
    sembra_gioco = kind != "animale" or bool(luogo) or bool(GATTO_PAROLE.search(norm(raw)) or cerca_razza(raw)
                                              or re.search(r"\b(cane|cagnolin|cucciol)", norm(raw)))
    if nome and luogo and norm(nome) == norm(luogo["c"]):
        nome = ""  # "Tarquinia gatto tigrato": Tarquinia è il comune, non il nome
    if not luogo:
        return {"k": kind, "manca": err or "comune", "n": nome or None} if sembra_gioco and (nome or descr) else None
    if not nome:
        return {"k": kind, "manca": "nome", "luogo": luogo}
    tipo = tipo_animale(descr)
    rz = razza(descr, tipo)
    if kind == "stella":
        return {"k": "stella", "t": tipo, "luogo": luogo, "n": nome, "razza": rz}
    if not rz and not descr:
        return {"k": kind, "manca": "razza", "luogo": luogo, "n": nome}
    return {"k": kind, "t": tipo, "luogo": luogo, "n": nome, "razza": rz or ("europeo" if tipo == "gatto" else "meticcio"), "razza_testo": descr[:40]}

# ---------- risposte ----------
FRASI = {
    "fondatore": [
        "{n} è il primo {animale} di {c} sulla mappa! 👑 Da oggi è il Fondatore della città.",
        "Si accende la prima luce di {c}: è {n}! 👑 Fondatore per sempre.",
        "{c} non era mai stata accesa. Ci ha pensato {n}: è il Fondatore! ✨",
    ],
    "animale": [
        "{n} si è acceso sulla mappa! È il {pos}° {animale} di {c} ✨",
        "Benvenuto {n}! A {c} ora brillano {tot} luci {squadra}. Forza!",
        "La luce di {n} è accesa: {c} sale nella sfida Cani contro Gatti! 🔥",
        "Ecco {n}, {pos}° {animale} di {c}. Tagga un amico e fai salire la città!",
    ],
    "animale_altro": ["{n} si è acceso a {c}! 🐾 La squadra degli altri animali ora ha {na} luci: a {soglia} entra nella sfida contro cani e gatti!",
                      "Benvenuto {n}! È il {na}° tra conigli, furetti, gechi e tartarughe: a {soglia} luci si sfida cani e gatti 🔥"],
    "sfida_fondatore": ["{n} è il primo di {c}: Fondatore! 👑 Ora {c} sfida {rc}, che ha già {rt}. Tagga gli amici di {c} e superatela 🔥",
                        "{c} si accende con {n}, il Fondatore 👑 La vicina {rc} ha {rt}: chi vince? Tagga i tuoi amici di {c}!"],
    "sfida_vicini": ["{n} è acceso! {c} {mt}, {rc} {rt}. Tagga gli amici di {c} e sorpassate! 🔥",
                     "Luce accesa per {n} ✨ Sfida tra vicini: {c} {mt} contro {rc} {rt}. Chi porti dalla tua città? 👥"],
    "sfida_testa": ["{n} è acceso! {c} è in testa con {mt}, {rc} insegue con {rt}. Tagga gli amici e allungate! 🔥"],
    "vicini": ["{n} è acceso a {c}! I tuoi vicini sono {v1} e {v2} 🐾"],
    "tifo": ["Tifo registrato: +1 per i {squadra} di {c}! 📣", "{c} ringrazia: un tifoso in più per i {squadra}! 🔥"],
    "sogno": ["Il sogno di {n} è in cielo sopra {c} ☁️", "Una nuvoletta in più su {c}: {n} ti aspetta nei sogni ☁️"],
    "stella": ["Una stella per {n} brilla sopra {c}. ✦", "{n} ora è una stella nel cielo di {c}. Sempre con te. ✦"],
    "manca_comune_nome": ["In quale comune vive {n}? Scrivilo qui sotto e si accende la sua luce 🗺️", "Che bello {n}! Dove vive? Scrivi il comune e accendo la sua luce ✨"],
    # 13/11, i reel dei nomi: chi scrive solo il nome riceve il numero vero di quanti si chiamano così sulla mappa
    "nome_quanti": ["Sulla mappa ci sono già {k} {n}, in {citta} città! 🐾 Dove vive? Scrivi il comune (es. «Treviso, {n}, cane») e accendo anche la sua luce ✨"],
    "nome_uno": ["Sulla mappa c'è un solo {n} in tutta Italia, a {dove}! 🐾 Dove vive il tuo? Scrivi il comune (es. «Treviso, {n}, cane») e saranno in due ✨"],
    "nome_unico": ["Nessun {n} sulla mappa: sarebbe il primo in tutta Italia! 🏅 Dove vive? Scrivi il comune (es. «Treviso, {n}, cane») e accendo la sua luce ✨"],
    "manca_comune": ["Quasi! In quale comune vive? Scrivi per esempio «Treviso, {n}, cane» 🐾", "Non ho trovato il comune 🙈 Riscrivilo con città, nome e cane o gatto!"],
    "manca_provincia": ["Ci sono più comuni con quel nome: aggiungi la provincia, per esempio «Calliano TN» 🗺️"],
    "manca_nome": ["Come si chiama? Riscrivi «{c}, nome, cane» e si accende la sua luce ✨"],
    "citta_dato": ["📍 {dato} E il tuo come si chiama? Scrivi «{c}, nome, cane» e si accende la sua luce ✨",
                   "📍 {dato} Manca il tuo! Scrivi «{c}, nome e cane o gatto» e lo mettiamo sulla mappa ✨"],
    "manca_razza": ["{n} è un cane o un gatto? Riscrivi «{c}, {n}, cane» oppure «{c}, {n}, gatto» e si accende 🐶🐱"],
    "manca_formato": ["Scrivi per esempio «Sogno: Padova, Bruno, bassotto» oppure «Stella: Treviso, Max» ✨"],
    "multi": ["Si accendono {quanti} luci a {c}: {nomi}! ✨ Benvenuti sulla mappa 🐾", "{c} si illumina: {nomi} sono sulla mappa! 🔥"],
    "segue": ["Grazie per il follow! +10 punti per te 🎉", "Benvenuto tra noi! +10 punti per il follow 🐾"],
    "segue_senza_luce": ["Grazie per il follow! I tuoi +10 punti arrivano appena accendi la tua luce: scrivi città, nome e cane o gatto ✨"],
    "invito_salto": ["🚀 Seguici e scrivi SEGUO: +10 punti e {n} sale {dal} {al} posto in Italia!",
                     "Vuoi salire? Segui @zampeditalia e scrivi SEGUO: +10 punti, {n} passa {dal} {al} posto 🏆",
                     "👉 Manca solo il follow: seguici, scrivi SEGUO e {n} vola {dal} {al} posto (+10 punti) 🚀"],
    "invito_segui": ["👉 Seguici e scrivi SEGUO: +10 punti!", "Segui @zampeditalia e scrivi SEGUO: +10 punti e scali la classifica 🚀",
                     "Ultimo passo: seguici e scrivi SEGUO, +10 punti per te 🎁"],
    "cartolina": ["💌 Scrivici CARTOLINA in privato e ti mandiamo la cartolina di {n} da mettere in storia!",
                  "💌 Vuoi la cartolina di {n}? Scrivici CARTOLINA in DM 📲"],
    "aggiornato": ["Fatto! {n} ora brilla a {c} ✨", "Aggiornato: {n} è a {c} 🗺️"],
    "estero": ["Per ora la mappa è solo l'Italia 🇮🇹 Se hai un comune italiano del cuore, scrivilo e accendiamo la luce lì ✨"],
    "voto": ["Voto per i {squadra} registrato! 🔥 {squadra} {n}, {rivale} {altri}. Accendi anche la tua luce: città, nome e cane o gatto ✨",
             "+1 ai {squadra}! Ora sono {n} contro {altri}. Scrivi città, nome e cane o gatto e metti il tuo animale sulla mappa 🐾"],
    "voto_altri": ["+1 agli altri animali! 🐰🐢🦎 Conigli, furetti e tartarughe si fanno sentire. Accendi anche la tua luce: città, nome e specie ✨"],
    "altri": ["Sì! Da oggi si accendono tutti gli animali: furetti, conigli, gechi, tartarughe… 🐾 Scrivi città, nome e specie e arriva la sua luce ✨"],
    "rimosso": ["Fatto, abbiamo tolto le tue luci dalla mappa. Ti aspettiamo quando vuoi 🐾"],
    "tag": ["Hai taggato {amici}: per ognuno che commenta, +3 punti per te! 👥", "Inviti partiti per {amici}: per ognuno che commenta prendi +3 punti 🔥"],
    "tag_senza_luce": ["Bello l'invito a {amici}! Accendi prima la tua luce con città, nome e cane o gatto: poi ogni amico che commenta ti vale +3 punti 👥"],
    "amico_segue": ["Ci segui grazie a un invito: +15 punti a {chi}! 👥🎉", "Benvenuto! Sei arrivato con {chi}: +15 punti per l'invito 👥"],
    "premio": ["Benvenuto! Grazie a te {chi} ha appena preso +3 punti 🎉", "Sei arrivato con un invito: +3 punti a {chi} 👥"],
    "base": ["Ciao! Scrivi la tua città e il nome del tuo cane o gatto, per esempio «Treviso, Luna, cane», e si accende sulla mappa ✨"],
}

for _k in ("segue", "segue_senza_luce", "invito_salto", "invito_segui"):
    FRASI[_k] = [t.replace("+10", f"+{PUNTI['segue']}") for t in FRASI[_k]]
    if BOOST and _k.startswith("invito"): FRASI[_k] = ["🔥 Settimana del follow, allungata fino all'8 novembre! " + t for t in FRASI[_k]]

def halloween():
    return datetime.now(timezone.utc).date().isoformat() <= HALLOWEEN_FINO

# il regalo per chi ci segue: il costume fino al 2 novembre, poi le lucine sulla cuccia e la prima fila nel paese
COSTUME = (" 🎃 E fino al 2 novembre il tuo animale ha il costume di Halloween sulla mappa!" if halloween() else
           " ✨ E il tuo animale ha le lucine sulla cuccia e sta in prima fila nel suo paese sulla mappa!")
COSTUME_ORA = COSTUME.replace("E fino", "Da ora fino").replace("E il tuo", "Da ora il tuo")

def frase(chiave, **kw):
    return random.choice(FRASI[chiave]).format(**kw)

# ---------- Instagram ----------
class Instagram:
    def __init__(self, token):
        self.token = token

    def _req(self, method, path, **params):
        params["access_token"] = self.token
        url = path if path.startswith("http") else f"{API}/{path}"
        data = None
        if method in ("GET", "DELETE"):
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        else:
            data = urllib.parse.urlencode(params).encode()
        req = urllib.request.Request(url, data=data, method=method)
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())

    def pagine(self, path, **params):
        res = self._req("GET", path, **params)
        while True:
            yield from res.get("data", [])
            nxt = res.get("paging", {}).get("next")
            if not nxt:
                return
            with urllib.request.urlopen(nxt, timeout=30) as r:
                res = json.loads(r.read())

    def io(self):
        return self._req("GET", "me", fields="user_id,username")

    def reel_recenti(self):
        limite = datetime.now(timezone.utc) - timedelta(days=GIORNI_REEL)
        for m in self.pagine("me/media", fields="id,timestamp,media_product_type,permalink", limit=25):
            if datetime.fromisoformat(m["timestamp"].replace("+0000", "+00:00")) < limite:
                return
            yield m

    def commenti(self, media_id):
        yield from self.pagine(f"{media_id}/comments", fields="id,text,timestamp,username,from", limit=50)

    def cancella_mie_risposte(self, comment_id, mio):
        """Toglie le risposte della pagina sotto un commento (per rifare una risposta sbagliata)."""
        for r in self.pagine(f"{comment_id}/replies", fields="id,username,from"):
            if (r.get("username") or r.get("from", {}).get("username", "")).lower() == mio.lower():
                self._req("DELETE", r["id"])

    def rispondi(self, comment_id, testo):
        return self._req("POST", f"{comment_id}/replies", message=testo)

    def privato(self, comment_id, testo):
        """Risposta privata a un commento (una sola per commento, entro 7 giorni): apre la conversazione in DM."""
        body = json.dumps({"recipient": {"comment_id": comment_id}, "message": {"text": testo}}).encode()
        req = urllib.request.Request(f"{API}/me/messages?access_token={urllib.parse.quote(self.token)}", data=body,
                                     headers={"content-type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())

# ---------- stato del gioco ----------
def carica(path, vuoto):
    try:
        return json.loads(Path(path).read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return vuoto

def distanza(a, b):
    x = (a["lng"] - b["lng"]) * cos(radians((a["lat"] + b["lat"]) / 2))
    return sqrt(x * x + (a["lat"] - b["lat"]) ** 2)

class Gioco:
    def __init__(self):
        self.dati = carica(ANIMALI, {"aggiornato": None, "animali": []})
        self.stato = carica(STATO, {"visti": [], "risposte": [], "bonus": {}, "media_letti": {}})
        self.visti = set(self.stato["visti"])
        self.visti_ora = set()  # i commenti letti in questo giro
        self.cambiato = False
        self.amici_che_seguono = []  # chi ha invitato un amico che ora ci segue: riga nella risposta
        self.tifo_nuovo = []  # 15/11: (nome, squadra) degli animali che hanno appena preso la sciarpa della loro squadra
        self.identita_nuove = []  # 15/11: ("ad"|"mese", nome, valore): adottato, mese di nascita
        self.gara_follower = None  # 12/11: esito della gara dei follower per la risposta al commento

    @property
    def animali(self):
        return self.dati["animali"]

    def salva(self):
        self.dati["aggiornato"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        import squadre  # 15/11, il tifo: i colori delle squadre che hanno almeno un tifoso, per le sciarpe sulla mappa (docs/app.js)
        self.dati["squadre"] = {k: squadre.colori(k) for k in sorted({a["sq"] for a in self.animali if a.get("sq")}) if squadre.colori(k)}
        if FOLLOWER:  # il traguardo di tutti, e i follower di ogni giorno (ora italiana) per misurare la crescita
            storia = self.stato.setdefault("follower_giorno", {}); storia[datetime.now(timezone(timedelta(hours=1))).date().isoformat()] = FOLLOWER
            self.stato["follower_giorno"] = storia = dict(sorted(storia.items())[-90:])
            ore = self.stato.setdefault("follower_ore", [])  # ogni cambio, con l'ora: rendimento.py dà a ogni reel i follower arrivati dopo di lui
            if not ore or ore[-1][1] != FOLLOWER: ore.append([datetime.now(timezone.utc).isoformat(timespec="minutes"), FOLLOWER]); self.stato["follower_ore"] = ore[-3000:]
            self.dati["follower"] = {"n": FOLLOWER, "traguardo": next((t for t in TRAGUARDI if FOLLOWER < t), TRAGUARDI[-1]), "fatti": [t for t in TRAGUARDI if FOLLOWER >= t], "storia": storia}
        self.stato["visti"] = sorted(self.visti)[-50000:]
        oggi = datetime.now(timezone.utc).date().isoformat()
        ig = self.stato.get("inviti_giorno", {})
        self.stato["inviti_giorno"] = {g: v for g, v in ig.items() if g >= (datetime.now(timezone.utc) - timedelta(days=7)).date().isoformat()}
        tot = {}
        for coppia in self.stato.get("premiati", []):
            tot[coppia.split(">")[0]] = tot.get(coppia.split(">")[0], 0) + 1
        self.dati["inviti"] = {"giorno": oggi, "oggi": sorted(ig.get(oggi, {}).items(), key=lambda x: -x[1])[:10],
                               "totale": sorted(tot.items(), key=lambda x: -x[1])[:10]}
        ora_s = settimana()
        for g in GIOCHI:  # Zampe di corsa sta in "corsa" (nato per primo), gli altri in "giochi"
            chiave = "corsa" if g == "corsa" else "gioco_" + g
            tutte = self.stato.get(chiave, {}); prima = sorted(k for k in tutte if k < ora_s)[-1:]
            if not tutte: continue
            self.stato[chiave] = {k: v for k, v in tutte.items() if k == ora_s or k in prima}
            top = lambda k, n: sorted(self.stato[chiave].get(k, {}).items(), key=lambda x: -x[1])[:n]
            cl = {"settimana": ora_s, "classifica": top(ora_s, 20), "scorsa": top(prima[0], 3) if prima else []}
            if g == "corsa": self.dati["corsa"] = cl
            self.dati.setdefault("giochi", {})[g] = cl
        coppa.aggiorna(self.stato, self.animali)
        coppa.pubblica(self.stato, OUT / "docs/data/coppa.json", self.animali)
        self.elezione()
        self.derby()
        vestito = "halloween" if oggi <= HALLOWEEN_FINO else "lucine"  # il regalo per chi ci segue
        seguono = {u for u, v in self.stato.get("seguono", {}).items() if v == "premiato"}
        for x in self.animali:
            if x["k"] in ("animale", "sogno") and x["u"].lower() in seguono: x["vestito"] = vestito
            else: x.pop("vestito", None)
        import negozio
        try:  # 15/11: il Giro d'Italia di Zampa, la tappa dell'ultimo reel del Giro (il copione resta in docs/contenuti/auto)
            ultimo = sorted((ROOT / "docs/contenuti/auto").glob("*-giro.json"))[-1:]
            if ultimo and json.loads(ultimo[0].read_text()).get("giro"): self.dati["giro"] = json.loads(ultimo[0].read_text())["giro"]
        except (OSError, json.JSONDecodeError): pass
        try:  # 15/11, il Calendario dell'Avvento: il regalo all'animale della casella uscita (il copione del reel pubblicato resta in docs/contenuti/auto)
            fatti_av = self.stato.setdefault("avvento_fatti", [])
            for f_av in sorted((ROOT / "docs/contenuti/auto").glob("*-avvento.json")):
                av = json.loads(f_av.read_text()).get("avvento")
                if not av or f_av.stem in fatti_av: continue
                if any(a.get("id") == av["id"] for a in self.animali):
                    acq = self.stato.setdefault("acquisti", {}).setdefault(av["id"], [])
                    if av["premio"] not in acq: acq.append(av["premio"])
                    self.stato.setdefault("negozio_storie", []).append({"id": av["id"], "k": av["premio"]})
                fatti_av.append(f_av.stem); self.cambiato = True
        except (OSError, json.JSONDecodeError, KeyError): pass
        gara_amici_premia(self)  # 15/11: i regali della gara degli amici entrano negli accessori prima che il negozio li applichi
        lun = datetime.fromisoformat(_sett_amici() + "T00:00:00+01:00")
        self.dati["gara_amici"] = {"settimana": [{"u": u, "p": pt} for u, pt in gara_amici_classifica(self.stato)[:10]], "premi": PREMI_AMICI,
                                   "fine": (lun + timedelta(days=6, hours=20)).isoformat(), "albo": dict(sorted(self.stato.get("gara_amici_albo", {}).items())[-4:])}
        try:  # 17/11: la partita in corso, l'ultima giocata e la classifica del Campionato delle Zampe, per il sito
            import campionato; self.dati["campionato"] = campionato.sito(self.stato, self.animali)
        except Exception as e: print(f"campionato: dati per il sito non fatti ({type(e).__name__})")
        self.dati["paolino"] = paolino_sito(self.stato)  # 16/11 (Officina): il voto di Paolino sul sito, solo numeri (nessun nome di chi vota)
        self.dati["negozio"] = negozio.leggi(self.stato, self.animali)  # gli accessori pagati e i link del negozio per il sito
        self.sfilata()
        self.presidenti()
        self.missioni()
        ora = time.time()
        self.stato["risposte"] = [t for t in self.stato["risposte"] if ora - t < 3600]
        ANIMALI.write_text(json.dumps(self.dati, ensure_ascii=False, separators=(",", ":")) + "\n")
        STATO.write_text(json.dumps(self.stato, ensure_ascii=False, indent=0) + "\n")

    def missioni(self):
        """Missioni di oggi: commentare un reel nuovo e portare almeno un amico. Fatte tutte e due: +10, una volta al giorno.
        Sul sito ogni animale ha mo (commentato oggi), ma (amici oggi), bo (fine del suo Boost x2)."""
        oggi = datetime.now(timezone.utc).date().isoformat()
        amici = self.stato.get("inviti_giorno", {}).get(oggi, {})
        fatte = self.stato.setdefault("missioni_fatte", {})
        self.stato["missioni_fatte"] = fatte = {u: g for u, g in fatte.items() if g == oggi}
        boost = {u: t for u, t in self.stato.get("boost", {}).items() if t > time.time()}; self.stato["boost"] = boost
        for u, g in self.stato.get("bonus", {}).items():
            if g == oggi and amici.get(u, 0) >= 1 and u not in fatte and self.ha_luce(u):
                fatte[u] = oggi; self.punti_extra(u, MISSIONI_PREMIO)
        for a in self.animali:
            u = a["u"].lower()
            for k, v in (("mo", 1 if self.stato.get("bonus", {}).get(u) == oggi else 0), ("ma", amici.get(u, 0)), ("bo", int(boost.get(u, 0)))):
                if v: a[k] = v
                else: a.pop(k, None)
        b = boost_del_giorno(); self.dati["boost"] = {"frase": b[2], "x": b[1], "tipi": list(b[0])}

    def presidenti(self):
        """Il Presidente di regione: l'animale con più accessori della sua regione (a parità, più punti). Il titolo passa subito
        a chi lo supera, a parità resta a chi c'era. Ogni nuovo Presidente diventa una storia su @zampeditalia. Solo gloria, come la Sfilata."""
        pres = self.stato.setdefault("presidenti", {})
        per = {}
        for a in self.animali:
            a.pop("pres", None)
            if a.get("acc") and a.get("r") in DI_REGIONE and a["k"] in ("animale", "sogno") and a["u"].lower() not in ("thor_golden_life", "albertomarchesin"):
                per.setdefault(a["r"], []).append(a)
        for r in list(pres):
            if r not in per: del pres[r]
        for r, gara in per.items():
            gara.sort(key=lambda a: (-len(a["acc"]), -a.get("pt", 0), a.get("ts", "")))
            v = next((a for a in gara if a["id"] == pres.get(r)), None)
            if not v or len(v["acc"]) < len(gara[0]["acc"]):
                v = gara[0]; pres[r] = v["id"]
                self.stato.setdefault("negozio_storie", []).append({"id": v["id"], "k": "presidente"})
                self.stato["feste_presidente"] = (self.stato.get("feste_presidente", []) + [f"{r}|{_hash_breve(v['id'])}"])[-30:]  # il reel di festa (orari.py → neopresidente)
                print("nuovo Presidente di regione")
            v["pres"] = "Presidente " + DI_REGIONE[r]
        self.dati["presidenti"] = dict(pres)

    def sfilata(self):
        """La Sfilata: vince l'animale con più accessori (a parità, più punti). Ogni domenica alle 21 diventa «Il più bello d'Italia»
        per una settimana. Il premio è solo gloria (titolo, piedistallo d'oro nel paese 3D, la puntata delle 21): niente soldi né oggetti."""
        from zoneinfo import ZoneInfo
        ora = datetime.now(ZoneInfo("Europe/Rome"))
        cand = [a for a in self.animali if a.get("acc") and a["k"] in ("animale", "sogno") and a["u"].lower() not in ("thor_golden_life", "albertomarchesin")]
        cand.sort(key=lambda a: (-len(a["acc"]), -a.get("pt", 0), a.get("ts", "")))
        self.dati["sfilata"] = [[a["id"], len(a["acc"])] for a in cand[:10]]
        sett = ora.strftime("%G-%V")
        if ora.weekday() == 6 and ora.hour >= 21 and self.stato.get("bello_sett") != sett and cand:
            self.stato["bello_sett"] = sett
            self.stato["piu_bello"] = {"id": cand[0]["id"], "giorno": ora.date().isoformat()}
        pb = self.stato.get("piu_bello")
        self.dati["piu_bello"] = pb if pb and (ora.date() - datetime.fromisoformat(pb["giorno"]).date()).days < 7 else None

    def derby(self):
        """Il Derby della settimana (motore/derby.py): punteggio per il sito e i reel, e il premio a chi ha acceso la provincia vincente."""
        from zoneinfo import ZoneInfo
        import derby
        ora = datetime.now(ZoneInfo("Europe/Rome"))
        fatti = self.stato.setdefault("derby_premiati", [])
        for d in derby.derby_di(ora):
            chiave = d["inizio"].date().isoformat() + d["a"][1] + d["b"][1]
            if d["fine"] <= ora and chiave not in fatti:
                for u in derby.premiati(self.animali, d): self.punti_extra(u, derby.PREMIO)
                fatti.append(chiave)
        self.dati["derby"] = derby.riassunto(self.animali, ora)

    def elezione(self):
        """Ogni domenica alle 20:45 (ora italiana) il primo per punti di ogni comune con almeno 3 luci diventa Capobranco fino alla domenica dopo."""
        from zoneinfo import ZoneInfo
        ora = datetime.now(ZoneInfo("Europe/Rome"))
        dom = (ora - timedelta(days=(ora.weekday() + 1) % 7)).replace(hour=20, minute=45, second=0, microsecond=0)
        if dom > ora: dom -= timedelta(days=7)
        giorno = dom.date().isoformat()
        if giorno < PRIMA_ELEZIONE or self.stato.get("elezione") == giorno:
            return
        citta = {}
        for a in self.animali:
            a.pop("capo", None)
            if a["k"] in ("animale", "sogno"): citta.setdefault((a["c"], a["p"]), []).append(a)
        eletti = []
        for (c, p), gara in citta.items():
            if len(gara) >= 3:
                v = min(gara, key=lambda x: (-x.get("pt", 0), x.get("ts") or ""))
                v["capo"] = f"Capobranco di {c}"
                eletti.append((len(gara), v))
        eletti.sort(key=lambda x: -x[0])
        self.stato["elezione"] = giorno
        self.dati["capibranco"] = {"giorno": giorno, "lista": [[v["u"], v["n"], v["c"]] for _, v in eletti[:30]], "quanti": len(eletti)}
        self.cambiato = True
        print(f"elezione del Capobranco: {len(eletti)} città")

    def risposte_ultima_ora(self):
        ora = time.time()
        return sum(1 for t in self.stato["risposte"] if ora - t < 3600)

    def applica(self, az, utente, ts):
        """Aggiorna la mappa. Restituisce (chiave_frase, parametri, risposta_obbligatoria)."""
        k = az["k"]
        if k == "voto":  # un voto al giorno per persona nella sfida nazionale Cani contro Gatti
            oggi = datetime.now(timezone.utc).date().isoformat()
            fatti = self.stato.setdefault("voti_oggi", {})
            if fatti.get(utente.lower()) == oggi:
                return None, {}, False
            fatti[utente.lower()] = oggi
            v = self.dati.setdefault("voti", {"cani": 0, "gatti": 0})
            sq = {"gatto": "gatti", "altro": "altri"}.get(az["t"], "cani")
            v[sq] = v.get(sq, 0) + 1
            self.cambiato = True
            if sq == "altri":
                return "voto_altri", {"n": v[sq]}, False
            return "voto", {"squadra": sq, "n": v[sq], "altri": v["cani" if sq == "gatti" else "gatti"], "rivale": "cani" if sq == "gatti" else "gatti"}, False
        if k == "multi":
            nomi = []
            for x in az["animali"]:
                self.applica({"k": "animale", "luogo": az["luogo"], **x}, utente, ts); nomi.append(x["n"])
            return "multi", {"c": az["luogo"]["c"], "nomi": ", ".join(nomi[:-1]) + " e " + nomi[-1], "quanti": len(nomi)}, True
        if k == "rimuovi":
            prima = len(self.animali)
            self.dati["animali"] = [a for a in self.animali if a["u"].lower() != utente.lower()]
            self.cambiato |= prima != len(self.animali)
            return "rimosso", {}, True
        if "manca" in az:
            luogo = az.get("luogo") or {}
            if az.get("n") and any(a["u"].lower() == utente.lower() and norm(a["n"]) == norm(az["n"]) for a in self.animali):
                return None, {}, False  # animale già sulla mappa, riscritto senza razza: niente da chiedere
            chiave = "manca_comune_nome" if az["manca"] == "comune" and az.get("n") else "manca_" + az["manca"]
            return chiave, {"n": az.get("n") or "il tuo animale", "c": luogo.get("c", "Treviso")}, True
        L = az["luogo"]
        base = {"u": utente, "c": L["c"], "p": L["p"], "r": L["r"], "lat": L["lat"], "lng": L["lng"], "ts": ts}
        if k == "tifo":
            gia = next((a for a in self.animali if a["u"].lower() == utente.lower() and a["k"] == "tifo"), None)
            if gia:  # un tifo per persona: si può cambiare squadra o città
                gia.update(base, t=az["t"])
            else:
                self.animali.append({**base, "id": f"{utente}|tifo", "k": "tifo", "t": az["t"], "n": "", "pt": PUNTI["tifo"]})
            self.cambiato = True
            return "tifo", {"c": L["c"], "squadra": "gatti" if az["t"] == "gatto" else "cani"}, False
        miei = [a for a in self.animali if a["u"].lower() == utente.lower() and a["k"] != "tifo"]
        gia = next((a for a in miei if norm(a["n"]) == norm(az["n"]) and a["k"] == k), None)
        if gia:  # stesso animale riscritto: si aggiornano città e razza, i punti restano
            gia.update(base, t=az["t"], razza=az.get("razza"), razza_testo=az.get("razza_testo"), ts=gia["ts"])
            self.cambiato = True
            return None, {}, False
        if len(miei) >= MAX_ANIMALI_PER_UTENTE:
            return None, {}, False
        fondatore = k == "animale" and not any(a["k"] == "animale" and a["c"] == L["c"] and a["p"] == L["p"] for a in self.animali)
        pt = PUNTI["fondatore"] if fondatore else PUNTI[k]
        nuovo = {**base, "id": f"{utente}|{k}|{norm(az['n'])}", "k": k, "t": az["t"], "n": az["n"], "razza": az.get("razza"), "razza_testo": az.get("razza_testo"), "pt": pt}
        if fondatore:
            nuovo["ruolo"] = f"Fondatore di {L['c']}"
        self.animali.append(nuovo)
        self.cambiato = True
        if k in ("sogno", "stella"):
            return k, {"n": az["n"], "c": L["c"]}, k == "stella"
        animale = "gatto" if az["t"] == "gatto" else "cane"
        if fondatore:
            return "fondatore", {"n": az["n"], "c": L["c"], "animale": animale}, True
        stessa = [a for a in self.animali if a["k"] == "animale" and a["c"] == L["c"] and a["p"] == L["p"]]
        pos = sum(1 for a in stessa if a["t"] == az["t"])
        vicini = sorted((a for a in self.animali if a["k"] == "animale" and a is not nuovo and a["u"].lower() != utente.lower()),
                        key=lambda a: distanza(a, L))[:2]
        par = {"n": az["n"], "c": L["c"], "pos": pos, "animale": animale, "tot": pos, "squadra": "gatte" if az["t"] == "gatto" else "canine"}
        if len(vicini) == 2 and random.random() < 0.4:
            return "vicini", {**par, "v1": vicini[0]["n"], "v2": vicini[1]["n"]}, False
        return "animale", par, False

    def tag(self, utente, testo):
        """Segna gli amici taggati in un commento. Restituisce i nuovi invitati."""
        nuovi = []
        for amico in {m.rstrip(".").lower() for m in re.findall(r"@([\w.]+)", testo)}:
            if not amico or amico == utente.lower() or amico == "zampeditalia":
                continue
            if f"{utente.lower()}>{amico}" in self.stato.get("premiati", []):
                continue  # questo amico ha già fatto prendere i punti a chi lo invita
            chi = self.stato.setdefault("inviti", {}).setdefault(amico, [])
            if utente.lower() not in chi:
                chi.append(utente.lower()); nuovi.append(amico); self.cambiato = True
        return nuovi

    def premia_amico_segue(self, utente):
        """«Porta due amici» (Alberto, 6/11): l'amico taggato ci segue (SEGUO) → +15 a chi l'ha invitato, una volta sola per coppia.
        Vale sulla fiducia come il SEGUO. Chi ha invitato si trova negli inviti ancora aperti o nelle coppie già premiate col +3."""
        u = utente.lower()
        chi_inv = list(self.stato.get("inviti", {}).get(u, [])) + [c.split(">")[0] for c in self.stato.get("premiati", []) if c.endswith(">" + u) and ">>" not in c]
        fatti = self.stato.setdefault("premiati", [])
        for chi in dict.fromkeys(chi_inv):
            if f"{chi}>>{u}" in fatti or not self.ha_luce(chi): continue
            self.punti_extra(chi, PUNTI["amico_segue"], "tag"); fatti.append(f"{chi}>>{u}")
            self.amici_che_seguono.append(chi); self.cambiato = True
            gara_amici_punto(self.stato, chi, u, 2)  # 15/11: la gara degli amici (ci segue: +2)

    def premia_inviti(self, utente):
        """L'amico taggato ha commentato: +3 a chi l'ha invitato, una volta sola per coppia. Restituisce chi è stato premiato."""
        premiati = []
        for chi in self.stato.get("inviti", {}).pop(utente.lower(), []):
            coppia = f"{chi}>{utente.lower()}"
            if coppia in self.stato.setdefault("premiati", []):
                continue
            if self.ha_luce(chi):
                self.punti_extra(chi, PUNTI["tag"], "tag")
                self.stato["premiati"].append(coppia); premiati.append(chi)
                giorno = self.stato.setdefault("inviti_giorno", {}).setdefault(datetime.now(timezone.utc).date().isoformat(), {})
                giorno[chi] = giorno.get(chi, 0) + 1  # Sfida degli inviti: chi porta più amici oggi
                gara_amici_punto(self.stato, chi, utente.lower(), 1)  # 15/11: la gara degli amici (è arrivato: +1)
        return premiati

    def corsa(self, utente, punti, quando=None, g="corsa"):
        """Il record della settimana in un minigioco (solo gloria). Restituisce (posto, migliorato)."""
        sett = self.stato.setdefault("corsa" if g == "corsa" else "gioco_" + g, {}).setdefault(settimana(quando), {})
        u = utente.lower(); migliorato = punti > sett.get(u, 0)
        if migliorato: sett[u] = punti; self.cambiato = True
        posto = 1 + sum(1 for v in sett.values() if v > sett[u])
        return posto, migliorato

    def segue(self, utente):
        """+10 una volta sola a chi scrive SEGUO (l'API non dice chi ci segue: vale sulla fiducia). Restituisce la frase da usare."""
        st = self.stato.setdefault("seguono", {})
        if st.get(utente.lower()) == "premiato":
            return None
        if self.ha_luce(utente):
            self.punti_extra(utente, PUNTI["segue"]); st[utente.lower()] = "premiato"
            self.premia_amico_segue(utente)
            if utente.lower() not in ESCLUSI:  # 12/11: la gara dei follower tra città (motore/coppa.py)
                self.gara_follower = coppa.follower(self.stato, self.animali, utente)
            return "segue"
        if st.get(utente.lower()) == "in_attesa":
            return None  # gliel'abbiamo già detto
        st[utente.lower()] = "in_attesa"; self.cambiato = True
        return "segue_senza_luce"

    def bonus_giornaliero(self, utente):
        """+5 una volta al giorno a chi commenta un reel nuovo e ha già una luce."""
        oggi = datetime.now(timezone.utc).date().isoformat()
        if self.stato["bonus"].get(utente.lower()) == oggi:
            return
        if self.ha_luce(utente):
            self.punti_extra(utente, PUNTI["giornaliero"], "giornaliero")
            self.stato["bonus"][utente.lower()] = oggi

    # ---------- punti: base dell'animale + punti extra della persona (inviti, follow, bonus) ----------
    def ha_luce(self, utente):
        return any(a["u"].lower() == utente.lower() and a["k"] in ("animale", "sogno", "tifo") for a in self.animali)

    def punti_extra(self, utente, n, tipo=None):
        """Punti extra della persona. Il Boost del giorno (per tutti) e il Boost x2 comprato nel negozio li moltiplicano."""
        k = boost_del_giorno()[1] if tipo in boost_del_giorno()[0] else 1
        if tipo and self.stato.get("boost", {}).get(utente.lower(), 0) > time.time(): k *= 2
        n = n * k
        ex = self.stato.setdefault("extra", {})
        ex[utente.lower()] = ex.get(utente.lower(), 0) + n
        self.ricalcola()

    def migra_punti(self):
        """Una volta sola: i bonus prima stavano dentro i punti dell'animale, ora si tengono a parte per persona."""
        if "extra" in self.stato:
            return
        ex = {}
        for a in self.animali:
            base = 0 if a["k"] == "stella" else PUNTI["tifo"] if a["k"] == "tifo" else PUNTI["fondatore"] if a.get("ruolo") else PUNTI[a["k"]]
            ex[a["u"].lower()] = ex.get(a["u"].lower(), 0) + max(0, a.get("pt", 0) - base)
        self.stato["extra"] = {u: v for u, v in ex.items() if v}

    def ricalcola(self):
        """Fondatore = il primo animale acceso in ogni comune. Punti = base + extra della persona sull'animale migliore."""
        primo = {}
        for a in sorted((a for a in self.animali if a["k"] == "animale"), key=lambda a: a.get("ts") or ""):
            primo.setdefault((a["c"], a["p"]), a["id"])
        for a in self.animali:
            fond = a["k"] == "animale" and primo.get((a["c"], a["p"])) == a["id"]
            if fond: a["ruolo"] = f"Fondatore di {a['c']}"
            else: a.pop("ruolo", None)
            a["pt"] = 0 if a["k"] == "stella" else PUNTI["tifo"] if a["k"] == "tifo" else PUNTI["fondatore"] if fond else PUNTI[a["k"]]
        ex = self.stato.get("extra", {})
        per = {}
        for a in self.animali:
            if a["k"] in ("animale", "sogno", "tifo"):
                u = a["u"].lower()
                if u not in per or a["pt"] > per[u]["pt"]: per[u] = a
        for u, a in per.items():
            a["pt"] += ex.get(u, 0)
        self.cambiato = True

    def riconcilia(self, utente, letto, ts_di):
        """Mette sulla mappa gli animali letti da Claude per questa persona. Restituisce (nuovi, aggiornati)."""
        miei = {norm(a["n"]): a for a in self.animali if a["u"].lower() == utente.lower() and a["k"] in ("animale", "sogno", "stella")}
        nuovi, aggiornati = [], []
        for x in letto["animali"]:
            L = x["luogo"]
            campi = {"c": L["c"], "p": L["p"], "r": L["r"], "lat": L["lat"], "lng": L["lng"], "k": x["k"], "t": x["t"],
                     "n": x["n"], "razza": x["razza"], "razza_testo": x["razza_testo"]}
            if x["t"] == "altro": campi["specie"] = x["specie"]
            a = miei.get(norm(x["n"]))
            if x.get("sq") and (not a or a.get("sq") != x["sq"]):  # 15/11, il tifo: la sciarpa della squadra (una volta detta resta, finché non ne dice un'altra)
                campi["sq"] = x["sq"]; self.tifo_nuovo.append((x["n"], x["sq"])); self.cambiato = True
            if x.get("ad") and (not a or not a.get("ad")):  # 15/11: adottato o salvato, il cuore dei salvati sulla mappa
                campi["ad"] = 1; self.identita_nuove.append(("ad", x["n"], 1)); self.cambiato = True
            if x.get("mese") and (not a or a.get("mese") != x["mese"]):  # 15/11: il mese di nascita, e quindi il segno
                campi["mese"] = x["mese"]; self.identita_nuove.append(("mese", x["n"], x["mese"])); self.cambiato = True
            if a:
                if any(a.get(k) != v for k, v in campi.items() if k in ("c", "p", "k", "t", "n", "specie")):
                    aggiornati.append(a)
                a.update(campi)
                if x["t"] != "altro": a.pop("specie", None)
            else:
                if len(miei) + len(nuovi) >= MAX_ANIMALI_PER_UTENTE:
                    continue
                a = {"u": utente, **campi, "ts": ts_di(x.get("id_commento")), "id": f"{utente}|{x['k']}|{norm(x['n'])}", "pt": 0}
                self.animali.append(a); nuovi.append(a)
        if nuovi or aggiornati:
            self.ricalcola()
        return nuovi, aggiornati

# ---------- giro principale ----------
CORREZIONI = ROOT / "motore/correzioni.json"

def applica_correzioni(gioco):
    """Correzioni a mano lette da motore/correzioni.json, applicate una volta sola: toglie voci sbagliate e fa rielaborare commenti."""
    try:
        cor = json.loads(CORREZIONI.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return set()
    if not cor.get("id") or cor["id"] in gioco.stato.setdefault("correzioni_fatte", []):
        return set()
    via = {(x["u"].lower(), x["n"].lower()) for x in cor.get("togli", [])}
    gioco.dati["animali"] = [a for a in gioco.animali if (a["u"].lower(), a["n"].lower()) not in via]
    rifai = set(cor.get("rifai", []))
    gioco.visti -= rifai
    comuni = Comuni()
    for x in cor.get("aggiungi", []):
        c, _ = comuni.trova(x["comune"])
        if c:
            gioco.applica({"k": "animale", "t": x["t"], "luogo": c, "n": x["n"], "razza": x["razza"], "razza_testo": x.get("razza_testo", "")}, x["u"], x.get("ts") or datetime.now(timezone.utc).isoformat())
            if x.get("risposta_a"):
                gioco.stato.setdefault("risposte_da_fare", []).append({"id": x["risposta_a"], "testo": x["risposta"]})
    gioco.stato["correzioni_fatte"].append(cor["id"]); gioco.cambiato = True
    print(f"correzione {cor['id']}: tolte {len(via)} voci, da rifare {len(rifai)} commenti")
    return rifai

SPECIE_RE = r"furett|conigli|criceti|criceto|pappagall|uccell|cavall|tartarug|pesc|porcellin|asin|capr|galli|gec|lepr|rettil|serpent|iguan|cincill|maial"

# ---------- Zampe di corsa: il record del minigioco arriva come commento «CORSA 1234 K7» ----------
# I minigiochi (docs/giochi.html): parola del codice -> nome. Un gioco nuovo si aggiunge qui e in Zampe.GIOCHI (docs/comune.js).
GIOCHI = {"corsa": "Zampe di corsa", "pappa": "Pappa al volo", "bastone": "Riporta il bastone", "rigori": "I rigori delle Zampe"}
RE_CORSA = re.compile(r"(?i)\b(" + "|".join(GIOCHI) + r")\s*:?\s*(\d{1,6})\s+([a-z0-9]{2})\b")
RE_COPPA = re.compile(r"(?i)\bcoppa\s*:?\s*([a-z0-9]{2})\b")  # la prova del giorno della Coppa delle Zampe (motore/coppa.py)

def codice_corsa(punti, gioco="corsa"):
    """Due caratteri legati al punteggio, come in docs/gioco.js e docs/comune.js: scoraggia chi si inventa i punti."""
    h = 2166136261
    for ch in f"zampe-{gioco}|{punti}":
        h = ((h ^ ord(ch)) * 16777619) & 0xFFFFFFFF
    cifre, out = "0123456789abcdefghijklmnopqrstuvwxyz", ""
    while h: h, r = divmod(h, 36); out = cifre[r] + out
    return out[-2:].upper()

def corsa_valida(testo):
    """(gioco, punti, giusto) per un commento «CORSA 123 XY» / «PAPPA 123 XY», oppure None."""
    m = RE_CORSA.search(testo or "")
    if not m: return None
    g, p = m.group(1).lower(), int(m.group(2))
    return g, p, m.group(3).upper() == codice_corsa(p, g)

def settimana(ts=None):
    d = datetime.now(timezone.utc) if not ts else datetime.fromisoformat(ts.replace("+0000", "+00:00"))
    a, w, _ = d.isocalendar()
    return f"{a}-W{w:02d}"

def solo_tag(testo):
    return bool(re.fullmatch(r"\s*(@[\w.]+[\s,]*)+", testo or ""))

# 23/11 (Alberto: «stai consumando troppi token»): «forza Inter ⚽⚽» non ha né nome né città, non serve Claude per leggerlo.
# Il gol del Campionato lo conta il codice (campionato.gol); Claude serve solo se c'è altro da capire o una sciarpa nuova da dare.
_CORI = {"forza", "dai", "vai", "ale", "ole", "sempre", "tifo", "tifiamo", "tifoso", "tifosa", "tifosi", "grande", "grandi", "w", "viva", "evviva",
         "gol", "goal", "noi", "siamo", "campioni", "per", "la", "il", "e", "che", "ci", "credo", "amala", "daje", "vamos", "curva", "sud", "nord",
         "squadra", "mia", "nostra", "cuore", "sei", "tutta", "solo", "only", "the", "best", "unica", "si", "vinci", "vincere", "vinciamo", "stadio"}
def squadre_cori(testo):
    """Le squadre nominate in un commento fatto SOLO di tifo (None se c'è altro: un nome, una città, una frase)."""
    p = squadre._norm(re.sub(r"@[\w.]+", " ", testo or "")).split()
    if not p: return None
    trovate, resto, coro = set(), [], "⚽" in (testo or "")
    for w in p:
        k = next((k for k, v in squadre.SQUADRE.items() if w in {x for a in [v[0], *v[3]] for x in squadre._norm(a).split()}), None)
        if k: trovate.add(k)
        elif w in _CORI or re.fullmatch(r"(f+o+r+z+a+|g+o+a*l+|a+l+e+|d+a+i+|v+a+i+)\w*", w): coro = True
        else: resto.append(w)
    if any(squadre._citta(k) for k in trovate) and not coro: return None  # «Roma» da solo può essere la città: lo legge Claude
    return trovate if trovate and not resto else None

def rivale(gioco, a):
    """Il comune acceso più vicino (entro ~60 km): la sfida col paese accanto fa taggare gli amici della propria città."""
    conta = {}
    for x in gioco.animali:
        if x["k"] == "animale":
            k = (x["c"], x["p"]); conta.setdefault(k, [0, x]); conta[k][0] += 1
    mio = conta.get((a["c"], a["p"]), [0])[0]
    vicini = [(distanza(x, a), c, n) for (c, p), (n, x) in conta.items() if (c, p) != (a["c"], a["p"]) and distanza(x, a) < 0.6]
    if not vicini:
        return None
    davanti = [v for v in vicini if v[2] >= mio]  # meglio un vicino da superare
    _, c, n = min(davanti or vicini)
    luci = lambda k: f"{k} {'luce' if k == 1 else 'luci'}"
    return {"rc": c, "rt": luci(n), "mt": luci(mio), "testa": not davanti}

def luci_citta(gioco, c, p):
    return sum(1 for x in gioco.animali if x["k"] in ("animale", "sogno") and x["c"] == c and x["p"] == p)

def riga_edificio(gioco, a):
    """«Cecina: mancano 2 luci al parco cani 🌳» oppure, appena arriva, «Cecina sblocca il parco cani»."""
    n = luci_citta(gioco, a["c"], a["p"])
    for soglia, nome, em in EDIFICI:
        if n == soglia:
            return f"🎉 Con {a['n']}, {a['c']} arriva a {n} luci e sblocca {nome} {em}!"
        if n < soglia:
            m = soglia - n
            return f"{a['c']}: {'manca 1 luce' if m == 1 else f'mancano {m} luci'} per {nome} {em}. Tagga gli amici!" if m <= 4 else None
    return None

def _hash_breve(s):
    """Un'impronta corta dell'id, per i registri pubblici del repository senza nomi utente."""
    import zlib
    return format(zlib.crc32(str(s).encode()), "x")

def riga_re(a):
    """Fino all'incoronazione del 6/11 alle 21 (copione.py, formati re e incoronazione) ogni nuova luce sa come fare punti per diventare Re."""
    if datetime.now(timezone.utc) >= datetime(2026, 11, 6, 20, 0, tzinfo=timezone.utc) or a["u"].lower() in ("thor_golden_life", "albertomarchesin"): return None
    return f"👑 Venerdì alle 21 incoroniamo il Re degli animali d'Italia e di ogni regione: seguici e scrivi SEGUO (+30), e ogni amico che tagghi e commenta vale +3 per {a['n']}!"

def riga_presidente(gioco, a):
    """Il titolo di Presidente di regione va a chi ha più accessori (presidenti()): a chi accende una luce diciamo quanto gli manca.
    Con 18 regioni ancora libere basta un accessorio da 1 euro. Solo gloria, come la Sfilata."""
    r = a.get("r")
    if r not in DI_REGIONE or a.get("t") == "altro" or a["u"].lower() in ("thor_golden_life", "albertomarchesin"): return None
    pres = gioco.stato.get("presidenti", {})
    v = next((x for x in gioco.animali if x.get("id") == pres.get(r)), None)
    if not v:
        return f"👑 Il Presidente {DI_REGIONE[r]} non c'è ancora: con un accessorio da 1 € il titolo è di {a['n']}! Più accessori hai, più resti Presidente (zampeditalia.it → «Il mio»)"
    if v["u"].lower() == a["u"].lower(): return None
    n = len(v.get("acc", []))
    return f"👑 {v['n']} è Presidente {DI_REGIONE[r]} con {n} {'accessorio' if n == 1 else 'accessori'}: chi ne ha di più diventa Presidente, con {n + 1} il titolo passa a {a['n']}! (zampeditalia.it → «Il mio»)"

def riga_capobranco(gioco, a):
    """In una città con almeno 3 luci: a che posto è nella corsa a Capobranco di domenica."""
    gara = sorted((x for x in gioco.animali if x["k"] in ("animale", "sogno") and x["c"] == a["c"] and x["p"] == a["p"]),
                  key=lambda x: (-x.get("pt", 0), x.get("ts") or ""))
    if len(gara) < 3:
        return None
    pos = next((i for i, x in enumerate(gara, 1) if x["u"].lower() == a["u"].lower()), None)
    if not pos:
        return None
    if pos == 1:
        return f"🐺 {a['n']} è in testa a {a['c']}: domenica alle 21 diventa Capobranco, se nessuno lo supera!"
    return f"🐺 Domenica alle 21 si elegge il Capobranco di {a['c']}: {a['n']} è {pos}°. Commenta ogni giorno (+5) e tagga gli amici (+3) per salire!"

def invito_segui(gioco, u):
    """L'invito a seguirci, col posto concreto che si guadagna in classifica: «sale dal 140° all'11° posto».
    I posti si contano come sul sito: punti, e a pari punti chi è arrivato prima."""
    gara = [a for a in gioco.animali if a["k"] in ("animale", "sogno")]
    miei = [a for a in gara if a["u"].lower() == u.lower()]
    if miei:
        io = max(miei, key=lambda a: a.get("pt", 0))
        pt, ts = io.get("pt", 0), str(io.get("ts", ""))
        altri = [(a.get("pt", 0), str(a.get("ts", ""))) for a in gara if a["u"].lower() != u.lower()]
        r1 = 1 + sum(1 for p, t in altri if p > pt or p == pt and t < ts)
        r2 = 1 + sum(1 for p, t in altri if p > pt + PUNTI["segue"] or p == pt + PUNTI["segue"] and t < ts)
        if r2 < r1:
            al = lambda r, prep: f"{prep}ll'{r}°" if str(r)[0] == "8" or r == 11 else f"{prep}l {r}°"  # dall'11°, all'8°
            return frase("invito_salto", n=io["n"], dal=al(r1, "da"), al=al(r2, "a")) + COSTUME + mancano_fuochi()
    return frase("invito_segui") + COSTUME + mancano_fuochi()

def mancano_fuochi():
    """Il traguardo di tutti nelle risposte: ogni follower nuovo avvicina i fuochi d'artificio sulla mappa."""
    if not FOLLOWER or FOLLOWER >= TRAGUARDI[-1]: return ""
    return f" 🎆 A {TRAGUARDI[-1]:,} follower fuochi d'artificio su tutta la mappa: ne mancano {TRAGUARDI[-1] - FOLLOWER}!".replace(",", ".")

def scegli_frase(gioco, u, letto, nuovi_a, aggiornati, nuovi_c):
    """La frase giusta per l'ultimo commento di questa persona."""
    ids = {c["id"] for c in nuovi_c}
    if nuovi_a:
        if len(nuovi_a) >= 2:
            nomi = [a["n"] for a in nuovi_a]
            citta = sorted({a["c"] for a in nuovi_a})
            return "multi", {"c": " e ".join(citta), "nomi": ", ".join(nomi[:-1]) + " e " + nomi[-1], "quanti": len(nomi)}
        a = nuovi_a[0]
        if a["k"] in ("stella", "sogno"):
            return a["k"], {"n": a["n"], "c": a["c"]}
        animale = a["t"] if a["t"] in ("cane", "gatto") else a.get("specie") or "animale"
        r = rivale(gioco, a)
        if r and random.random() < 0.6:
            return ("sfida_fondatore" if a.get("ruolo") else "sfida_testa" if r["testa"] else "sfida_vicini"), {"n": a["n"], "c": a["c"], "animale": animale, **r}
        if a.get("ruolo"):
            return "fondatore", {"n": a["n"], "c": a["c"], "animale": animale}
        if a["t"] == "altro" and random.random() < 0.7:
            na = sum(1 for x in gioco.animali if x["k"] == "animale" and x.get("t") == "altro")
            if na < SOGLIA_ALTRI:
                return "animale_altro", {"n": a["n"], "c": a["c"], "na": na, "soglia": SOGLIA_ALTRI}
        stessa = [x for x in gioco.animali if x["k"] == "animale" and x["c"] == a["c"] and x["p"] == a["p"] and x["t"] == a["t"]]
        squadra = "canine" if a["t"] == "cane" else "gatte" if a["t"] == "gatto" else "speciali"
        par = {"n": a["n"], "c": a["c"], "pos": len(stessa), "animale": animale, "tot": len(stessa), "squadra": squadra}
        vicini = sorted((x for x in gioco.animali if x["k"] == "animale" and x is not a and x["u"].lower() != u.lower()),
                        key=lambda x: distanza(x, a))[:2]
        if len(vicini) == 2 and random.random() < 0.4:
            return "vicini", {**par, "v1": vicini[0]["n"], "v2": vicini[1]["n"]}
        return "animale", par
    if aggiornati:
        a = aggiornati[0]
        return "aggiornato", {"n": a["n"], "c": a["c"]}
    for x in letto["senza_comune"]:
        if x.get("id") in ids:
            uguali = stesso_nome(gioco, x["n"])
            if not uguali: return "nome_unico", {"n": x["n"]}
            if len(uguali) == 1: return "nome_uno", {"n": x["n"], "dove": uguali[0]["c"]}
            return "nome_quanti", {"n": x["n"], "k": len(uguali), "citta": len({a["c"] for a in uguali})}
    for x in letto["senza_nome"]:
        if x.get("id") in ids:
            if not x.get("luogo"): return "base", {}
            dato = riga_citta(gioco, x["luogo"])  # 15/11: «scrivi la tua città, ti diciamo…»: una risposta vera anche a chi scrive solo la città
            return ("citta_dato", {"c": x["luogo"]["c"], "dato": dato}) if dato else ("manca_nome", {"c": x["luogo"]["c"]})
    if letto["estero"] and not gioco.ha_luce(u):
        return "estero", {}
    if letto["domanda"] and any("?" in c.get("text", "") for c in nuovi_c):
        return "altri", {}
    return None, {}

def riga_citta(gioco, L):
    """15/11: il dato vero della città di chi commenta, anche se non ha (ancora) scritto il suo animale:
    quanti animali ci sono, il nome più diffuso, la razza più amata. Se nel comune ce ne sono pochi, la provincia."""
    an = [a for a in gioco.animali if a.get("k") == "animale"]
    qui = [a for a in an if a["c"] == L["c"] and a.get("p") == L.get("p")]
    dove = L["c"]
    if len(qui) < 4:
        qui = [a for a in an if a.get("p") == L.get("p")]; dove = f"provincia di {L['c']}" if L.get("p") else dove
        if len(qui) < 4: return None
    conta = {}
    for a in qui:
        k = norm(a["n"]); conta.setdefault(k, [a["n"], 0])[1] += 1
    nome, k = max(conta.values(), key=lambda x: (x[1], x[0]))
    cani = [a for a in qui if a.get("t") == "cane"]; gatti = [a for a in qui if a.get("t") == "gatto"]
    rz = {}
    for a in cani:
        if a.get("razza") and a["razza"] != "meticcio": rz[a["razza"]] = rz.get(a["razza"], 0) + 1
    nomi_r = {r[0]: r[1] for r in json.loads((ROOT / "docs/data/razze.json").read_text()).get("cani", [])}
    razza_top = nomi_r.get(max(rz.items(), key=lambda x: x[1])[0]) if rz else None
    a_ = "Ad" if dove[:1].lower() in "aeiou" and not dove.startswith("provincia") else "A" if not dove.startswith("provincia") else "In"
    parti = [f"{len(x)} {u if len(x) == 1 else v}" for x, u, v in ((cani, "cane", "cani"), (gatti, "gatto", "gatti")) if x]
    testo = f"{a_} {dove} ci sono già {len(qui)} animali sulla mappa: {' e '.join(parti)}. "
    testo += f"Il nome più diffuso è {nome} ({k} volte)" if k > 1 else "Lì nessun nome si ripete"
    return testo + (f" e la razza più amata è il {razza_top}." if razza_top else ".")

def stesso_nome(gioco, nome, tranne=None):
    """Gli animali sulla mappa che si chiamano così (stesso nome senza accenti e maiuscole)."""
    k = norm(nome)
    return [a for a in gioco.animali if a["k"] == "animale" and a is not tranne and norm(a["n"]) == k and a["u"].lower() not in ESCLUSI]

def riga_nome(gioco, a):
    """Per un animale appena acceso: quanti si chiamano come lui, o che il suo nome è unico (13/11)."""
    altri = stesso_nome(gioco, a["n"], tranne=a)
    if not altri: return f"🏅 Nessun altro sulla mappa si chiama {a['n']}: nome unico in Italia!"
    return f"🔎 Con {a['n']} sulla mappa siete in {len(altri) + 1}, in {len({x['c'] for x in altri} | {a['c']})} città."

def gara_luci():
    """Ogni luce nuova è un punto nella Coppa (config.json «coppa_punto_per_luce», 10/11): si spegne mettendolo a false."""
    try: return json.loads((ROOT / "motore/config.json").read_text()).get("coppa_punto_per_luce", True) is not False
    except (FileNotFoundError, json.JSONDecodeError): return True

def staffetta_attiva():
    """La Staffetta di quartiere è accesa da config.json (test_crescita): «staffetta_quartiere» true, oppure il test attivo."""
    try: t = json.loads((ROOT / "motore/config.json").read_text()).get("test_crescita") or {}
    except (FileNotFoundError, json.JSONDecodeError): return False
    return bool(t.get("staffetta_quartiere") or t.get("stato") == "attivo")

def vuoto():
    return {"animali": [], "senza_comune": [], "senza_nome": [], "estero": False, "voti": [], "segue": False, "rimuovi": False, "domanda": None}

def per_persona(commenti, mio_username, visti=None):
    per = {}
    for media_id, c in commenti:
        u = c.get("username") or c.get("from", {}).get("username", "")
        if not u or (mio_username and u.lower() == mio_username.lower()):
            if visti is not None: visti.add(c["id"])
            continue
        c.setdefault("_media", media_id)  # 15/11: sotto quale reel (il Giro d'Italia di Zampa conta i voti solo sotto la sua tappa)
        per.setdefault(u, []).append(c)
    for v in per.values():
        v.sort(key=lambda c: c.get("timestamp", ""))
    return per

DI_REGIONE = {"Abruzzo": "dell'Abruzzo", "Basilicata": "della Basilicata", "Calabria": "della Calabria", "Campania": "della Campania", "Emilia-Romagna": "dell'Emilia-Romagna",
              "Friuli-Venezia Giulia": "del Friuli-Venezia Giulia", "Lazio": "del Lazio", "Liguria": "della Liguria", "Lombardia": "della Lombardia", "Marche": "delle Marche",
              "Molise": "del Molise", "Piemonte": "del Piemonte", "Puglia": "della Puglia", "Sardegna": "della Sardegna", "Sicilia": "della Sicilia", "Toscana": "della Toscana",
              "Trentino-Alto Adige": "del Trentino-Alto Adige", "Umbria": "dell'Umbria", "Valle d'Aosta": "della Valle d'Aosta", "Veneto": "del Veneto"}  # i Presidenti di regione
ESCLUSI = {"thor_golden_life", "albertomarchesin"}  # come in copione.py: i nostri account
SOLLECITI_GIRO = 8  # ogni 10 minuti: circa 48 all'ora, piano per non sembrare spam
SOLLECITO = ["Ciao! {n} brilla già sulla mappa 🌙", "{n} è sulla mappa d'Italia ✨", "Ciao! La luce di {n} è accesa 🐾"]

def sollecita(gioco, per, rispondi, appena):
    """Un giro di inviti a seguirci, una volta sola per persona: a chi ha la luce accesa ma non ha mai scritto SEGUO,
    in risposta al suo ultimo commento, col posto che guadagnerebbe in classifica."""
    fatti = gioco.stato.setdefault("solleciti", {})
    seguono = gioco.stato.get("seguono", {})
    n = 0
    for u, suoi in sorted(per.items(), key=lambda kv: kv[1][-1].get("timestamp", ""), reverse=True):  # prima chi ha commentato da poco
        if n >= SOLLECITI_GIRO or gioco.risposte_ultima_ora() >= MAX_RISPOSTE_ORA:
            break
        k = u.lower()
        if k in fatti or seguono.get(k) or k in ESCLUSI or u in appena or not gioco.ha_luce(u):
            continue
        miei = [a for a in gioco.animali if a["u"].lower() == k and a["k"] in ("animale", "sogno")]
        if not miei:
            continue
        nome = max(miei, key=lambda a: a.get("pt", 0))["n"]
        try:
            rispondi(suoi[-1]["id"], random.choice(SOLLECITO).format(n=nome) + " " + invito_segui(gioco, u))
            gioco.stato["risposte"].append(time.time())
        except Exception as e:
            print(f"sollecito non inviato a {suoi[-1]['id']}: {e}", file=sys.stderr)
        fatti[k] = datetime.now(timezone.utc).date().isoformat()  # anche se fallisce: mai due volte alla stessa persona
        n += 1
    return n

# ---------- il Giro d'Italia di Zampa (15/11) ----------
# Zampa, il cagnolino della mappa, fa una tappa al giorno in un paese vero (reel delle 21, copione.py giro). La tappa dopo la scelgono
# i commenti sotto il reel della tappa: chi scrive la sua città vota per lei (un voto a persona per tappa).
def giro_media():
    """Gli id Instagram dei reel del Giro, dal più recente."""
    try: P = json.loads((ROOT / "motore/pubblicati.json").read_text())
    except (FileNotFoundError, json.JSONDecodeError): return []
    return [x["id"] for x in reversed(P) if x.get("tipo") == "REELS" and "-giro." in x.get("media", "")]

def giro_voto(stato, u, L):
    """Un voto per la tappa di domani; restituisce (voti della città, posto) oppure None se ha già votato per questa tappa."""
    g = stato.setdefault("giro", {}); t = g.get("tappa", 0)
    voti = g.setdefault("voti", [])
    if any(v["u"] == u.lower() and v["tappa"] == t for v in voti): return None
    k = f"{L['c']}|{L.get('p', '')}"
    voti.append({"u": u.lower(), "k": k, "tappa": t, "t": datetime.now(timezone.utc).isoformat(timespec="minutes")})
    g["voti"] = voti[-5000:]
    conta = {}
    for v in voti:
        if v["tappa"] == t: conta[v["k"]] = conta.get(v["k"], 0) + 1
    ordine = sorted(conta, key=lambda x: -conta[x])
    return conta[k], ordine.index(k) + 1

# ---------- «Zampa ha 30 giorni per trovare casa» (15/11) ----------
# Sotto l'ultima puntata: ogni commento fa salire la FAMIGLIA di Zampa (stato «serie».commenti, 20 commenti = 1%), e chi scrive
# una delle due parole della scelta (BAGNO, VETERINARIO…) vota la puntata di domani (un voto a persona per puntata).
def serie_puntate():
    """Le puntate di Paolino uscite dalla ripartenza (config «serie_dal»: il 16/11 il Giorno 1 era con le foto, Alberto: «rifacciamo tutto da capo
    col cartone»; quella puntata non conta più, né per i giorni né per i voti)."""
    try: P = json.loads((ROOT / "motore/pubblicati.json").read_text())
    except (FileNotFoundError, json.JSONDecodeError): return []
    try: dal = json.loads((ROOT / "motore/config.json").read_text()).get("serie_dal", "")
    except (FileNotFoundError, json.JSONDecodeError): dal = ""
    return [x for x in P if x.get("tipo") == "REELS" and "-serie." in x.get("media", "") and x.get("ts", "")[:10] >= dal]

def serie_ultima():
    """(id Instagram, giorno, parole della scelta) dell'ultima puntata pubblicata, oppure None."""
    ult = serie_puntate()
    if not ult: return None
    try: info = json.loads((ROOT / "docs" / ult[-1]["media"].replace("media/auto/", "contenuti/auto/").replace(".mp4", ".json")).read_text()).get("serie") or {}
    except (OSError, json.JSONDecodeError): info = {}
    return ult[-1]["id"], info.get("giorno", len(ult)), info.get("parole", {})

def serie_commento(stato, u, testi, ultima):
    """Conta il commento (famiglia) e il voto. Restituisce la riga per la risposta."""
    mid, g, parole = ultima
    S = stato.setdefault("serie", {}); S["commenti_serie"] = S.get("commenti_serie", 0) + len(testi)  # 16/11: dalla ripartenza col cartone
    voto = None
    for t in testi:
        tt = norm(t)
        trovate = [k for k, w in parole.items() if norm(w) in tt.split() or norm(w) in tt]
        if len(trovate) == 1: voto = trovate[0]
    gia = S.setdefault("votanti_p", {}).setdefault(mid, [])  # i voti per puntata (id del reel), dalla ripartenza del 16/11
    fam = min(99, round(S["commenti_serie"] / 20))
    if voto and u.lower() not in gia:
        gia.append(u.lower()); v = S.setdefault("voti_p", {}).setdefault(mid, {}); v[voto] = v.get(voto, 0) + 1
        a, b = list(parole) + [None] * (2 - len(parole))
        if b is None: return f"🏠 {parole[voto]}: contato! Siete già in {v.get(a, 0)}. Nella prossima puntata, l'ultima, si vede se Paolino trova casa. FAMIGLIA {fam}%!"  # 5/12: una sola scelta (il finale)
        return f"🗳️ Voto per {parole[voto]} contato! Per ora {parole.get(a, '')} {v.get(a, 0)} – {v.get(b, 0)} {parole.get(b, '')}. Nella prossima puntata Paolino fa quello che vince. 🏠 FAMIGLIA {fam}%: ogni commento lo avvicina a casa!"
    return f"🏠 Grazie! Ogni commento avvicina Paolino a casa: FAMIGLIA {fam}%. Nella prossima puntata cosa fa? Scrivi {' o '.join(parole.values())} 👇" if parole else None

def paolino_sito(stato):
    """Per il riquadro «Paolino» del sito (docs/app.js): il giorno, la famiglia, il voto per domani e le puntate uscite."""
    ult = serie_puntate()
    S = stato.get("serie", {})
    out = {"giorno": 0, "famiglia": min(99, round(S.get("commenti_serie", 0) / 20)), "foto": "media/paolino/inizio.jpg",
           "puntate": [{"g": i + 1, "link": x.get("permalink")} for i, x in enumerate(ult)]}
    if not ult: return out
    try: info = json.loads((ROOT / "docs" / ult[-1]["media"].replace("media/auto/", "contenuti/auto/").replace(".mp4", ".json")).read_text()).get("serie") or {}
    except (OSError, json.JSONDecodeError): info = {}
    g = info.get("giorno", len(ult)); v = S.get("voti_p", {}).get(ult[-1]["id"], {}); voci = info.get("voci", {})
    out.update(giorno=g, link=ult[-1].get("permalink"), ts=ult[-1].get("ts"), foto=info.get("foto") or out["foto"],
               voti=[{"k": k, "w": w, "e": (voci.get(k) or ["", w])[0], "n": v.get(k, 0)} for k, w in (info.get("parole") or {}).items()])
    return out

# ---------- adottati e segni (15/11, Alberto: «inventa cose nuove, cose come la tifoseria») ----------
# Il segno si ricava dal mese (il segno che copre la maggior parte del mese): niente date precise, niente dati personali.
SEGNI = [None, ("♑", "Capricorno", "testardo ma fedelissimo"), ("♒", "Acquario", "originale e un po' ribelle"), ("♓", "Pesci", "dolce e sognatore"),
         ("♈", "Ariete", "coraggioso e sempre primo alla porta"), ("♉", "Toro", "goloso e amante del divano"), ("♊", "Gemelli", "curioso e chiacchierone"),
         ("♋", "Cancro", "affettuoso e casalingo"), ("♌", "Leone", "generoso e un po' vanitoso"), ("♍", "Vergine", "ordinato e preciso (anche con la ciotola)"),
         ("♎", "Bilancia", "diplomatico e amico di tutti"), ("♏", "Scorpione", "misterioso e protettivo"), ("♐", "Sagittario", "avventuroso, sempre pronto a uscire")]

def riga_identita(gioco, tipo, n, v):
    if tipo == "ad":
        k = sum(1 for a in gioco.animali if a.get("ad"))
        return f"🏠 {n} è un salvato: sulla mappa ha il cuore degli adottati 💛 " + (f"Siete già {k} adottati in Italia: tagga chi ha adottato!" if k > 1 else "È il primo adottato della mappa: tagga chi ha adottato!")
    g, nome_s, tratto = SEGNI[v]
    k = sum(1 for a in gioco.animali if a.get("mese") == v)
    di = {"Pesci": "dei", "Gemelli": "dei", "Bilancia": "della", "Vergine": "della", "Scorpione": "dello", "Acquario": "dell'", "Ariete": "dell'"}.get(nome_s, "del")
    return f"{g} {n} è {di}{'' if di.endswith(chr(39)) else ' '}{nome_s}: {tratto}! Sulla mappa ha il suo segno" + (f" (con altri {k - 1} {nome_s} a quattro zampe)." if k > 1 else ".")

# ---------- la gara degli amici (15/11, Alberto: «la gara chi porta più follower, in regalo un accessorio di quelli a pagamento») ----------
# Ogni amico taggato che arriva e commenta = 1 punto a chi l'ha portato; se poi scrive SEGUO = altri 2. La settimana chiude la domenica alle 20
# (come la Coppa): al primo la Corona, al secondo il Collare d'oro, al terzo il Fiocco, regalati sul suo animale (gli stessi del negozio).
PREMI_AMICI = ["corona", "collare", "fiocco"]
NOMI_PREMI = {"corona": "la Corona 👑", "collare": "il Collare d'oro 📿", "fiocco": "il Fiocco 🎀"}

def _sett_amici(t=None):
    """L'inizio (lunedì 00:00, ora italiana) della settimana della gara a cui appartiene l'istante t; dopo domenica alle 20 conta la settimana dopo."""
    ita = timezone(timedelta(hours=1))
    t = (t or datetime.now(timezone.utc)).astimezone(ita)
    lun = (t - timedelta(days=t.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    if t.weekday() == 6 and t.hour >= 20: lun += timedelta(days=7)
    return lun.date().isoformat()

def gara_amici_punto(stato, chi, amico, punti):
    stato.setdefault("gara_amici", []).append({"chi": chi.lower(), "amico": amico.lower(), "p": punti, "t": datetime.now(timezone.utc).isoformat(timespec="minutes")})
    stato["gara_amici"] = stato["gara_amici"][-5000:]

def gara_amici_classifica(stato, sett=None):
    sett = sett or _sett_amici(); tot = {}
    for x in stato.get("gara_amici", []):
        if _sett_amici(datetime.fromisoformat(x["t"])) == sett and x["chi"] not in ESCLUSI: tot[x["chi"]] = tot.get(x["chi"], 0) + x["p"]
    return sorted(tot.items(), key=lambda kv: (-kv[1], kv[0]))

def gara_amici_posto(stato, u):
    cl = gara_amici_classifica(stato); pos = next((i for i, (x, _) in enumerate(cl) if x == u.lower()), None)
    return (pos + 1, cl[pos][1], cl) if pos is not None else (None, 0, cl)

def gara_amici_premia(gioco):
    """Chiusa la settimana: i regali ai primi tre (una volta sola per settimana), sul loro animale con più punti. La storia la fa messaggi.py."""
    oggi = _sett_amici(); albo = gioco.stato.setdefault("gara_amici_albo", {})
    passate = sorted(w for w in {_sett_amici(datetime.fromisoformat(x["t"])) for x in gioco.stato.get("gara_amici", [])} - {oggi} - set(albo) if w >= "2026-11-16")  # la prima settimana vera parte lunedì 16/11
    for sett in passate:
        cl = gara_amici_classifica(gioco.stato, sett); vinti = []
        for (u, pt), premio in zip(cl, PREMI_AMICI):
            suoi = sorted((a for a in gioco.animali if a["u"].lower() == u and a.get("k") == "animale"), key=lambda a: -a.get("pt", 0))
            if not suoi: continue
            acq = gioco.stato.setdefault("acquisti", {}).setdefault(suoi[0]["id"], [])
            if premio not in acq: acq.append(premio)
            gioco.stato.setdefault("negozio_storie", []).append({"id": suoi[0]["id"], "k": premio})
            vinti.append({"u": u, "p": pt, "premio": premio, "n": suoi[0]["n"], "c": suoi[0]["c"]})
        albo[sett] = vinti; gioco.cambiato = True
        print(f"gara degli amici {sett}: premiati {len(vinti)}")

def riga_gara_amici(gioco, u, inviti_nuovi=False):
    """La riga nella risposta: la gara e il posto di chi ha portato amici, o la spiegazione a chi ne ha appena taggati."""
    pos, pt, cl = gara_amici_posto(gioco.stato, u)
    if pos and pos <= 3: return f"👑 Gara degli amici: sei {pos}° questa settimana con {pt} {'punto' if pt == 1 else 'punti'}! Domenica alle 20 il primo vince la Corona, il secondo il Collare d'oro, il terzo il Fiocco."
    if pos: return f"👑 Gara degli amici: sei {pos}° con {pt} {'punto' if pt == 1 else 'punti'}, il primo ne ha {cl[0][1]}. Ogni amico che arriva vale 1 punto, se ci segue 3. Domenica in palio la Corona!"
    if inviti_nuovi: return "👑 Gara degli amici: ogni amico che arriva e commenta vale 1 punto, se ci segue 3. Domenica alle 20 chi ne ha di più vince la Corona sulla mappa!"
    return None

# ---------- la cartolina in privato a chi accende una luce nuova ----------
LUCI_NUOVE = ("fondatore", "animale", "vicini", "multi", "sfida_fondatore", "sfida_vicini", "sfida_testa", "animale_altro")
MAX_PRIVATI_ORA = 40
PRIVATO = ["Ciao! 🌙 La luce di {n} è accesa a {c} sulla mappa d'Italia. Vuoi la sua cartolina da mettere nella storia? Rispondi CARTOLINA qui e te la mandiamo 💌",
           "{n} è sulla mappa di Zampe d'Italia, a {c} ✨ Ti mandiamo la sua cartolina per la storia? Scrivi CARTOLINA qui 💌"]

def manda_cartolina(gioco, privato, comment_id, u, par):
    """Una volta sola per persona (si tiene solo un'impronta, non il nome): chi risponde CARTOLINA la riceve da messaggi.py."""
    import hashlib
    impr = hashlib.sha256(("zampe-privato" + u.lower()).encode()).hexdigest()[:16]
    fatti, ora = gioco.stato.setdefault("privati", []), time.time()
    recenti = [t for t in gioco.stato.get("privati_ora", []) if ora - t < 3600]
    if impr in fatti or len(recenti) >= MAX_PRIVATI_ORA or u.lower() in ESCLUSI: return
    n = par.get("n") or (par.get("nomi") or "il tuo animale").split(",")[0].split(" e ")[0]
    try:
        privato(comment_id, random.choice(PRIVATO).format(n=n, c=par.get("c", "")))
        fatti.append(impr); gioco.stato["privati_ora"] = recenti + [ora]
    except urllib.error.HTTPError as e:  # nei log solo il codice: niente nomi
        print(f"risposta privata non inviata ({e.code})", file=sys.stderr)
        if e.code in (400, 403): fatti.append(impr)  # commento non più raggiungibile: non si riprova

def gira(commenti, rispondi, mio_username=None, cancella=None, leggi_fn=None, privato=None):
    """commenti: iterabile di (media_id, commento); rispondi: funzione(comment_id, testo); cancella: funzione(comment_id) per le risposte da rifare.
    Claude legge tutti i commenti di chi ha scritto qualcosa di nuovo; se non risponde, quei commenti si riprovano al giro dopo."""
    comuni, gioco = Comuni(), Gioco()
    gioco.migra_punti()
    if BOOST and not gioco.stato.get("boost_follow"):
        for u, v in list(gioco.stato.get("seguono", {}).items()):
            if v == "premiato": gioco.punti_extra(u, PUNTI["segue"] - 10)
        gioco.stato["boost_follow"] = True; gioco.cambiato = True
    try:  # 17/11, il Campionato delle Zampe: chiude la partita finita e apre la nuova (motore/campionato.py)
        import campionato
        if campionato.aggiorna(gioco.stato, gioco.animali): gioco.cambiato = True
    except Exception as e: print(f"campionato: non aggiornato ({type(e).__name__}: {e})")
    rifai = applica_correzioni(gioco)
    for r in gioco.stato.pop("risposte_da_fare", []):  # risposte decise a mano nella correzione
        try:
            if cancella:
                for cid in r.get("cancella", [r["id"]]): cancella(cid)
            if r.get("testo"): rispondi(r["id"], r["testo"])
        except Exception as e:
            print(f"risposta di correzione non inviata ({r['id']}): {e}", file=sys.stderr)
    leggi_fn = leggi_fn or (lambda u, cs: lettore.leggi(u, cs, comuni, norm, nome_proprio, razza))
    per = per_persona(commenti, mio_username, gioco.visti)
    oggi = datetime.now(timezone.utc).date().isoformat()
    nuovi = risposte = 0
    for u, suoi in per.items():
        nuovi_c = [c for c in suoi if c["id"] not in gioco.visti or c["id"] in rifai]
        if not nuovi_c:
            continue
        senza_codici = lambda t: RE_COPPA.sub("", RE_CORSA.sub("", t or "")).strip()
        cori = [squadre_cori(senza_codici(c.get("text", ""))) for c in nuovi_c if not solo_tag(c.get("text", "")) and senza_codici(c.get("text", ""))]
        suoi_a = [a for a in gioco.animali if a.get("u", "").lower() == u.lower() and a.get("k") != "tifo"]
        solo_cori = all(cori) and all(a.get("sq") in set().union(*cori) for a in suoi_a)  # niente da capire e la sciarpa è già quella
        letto = vuoto() if solo_cori else leggi_fn(u, [{**c, "text": senza_codici(c.get("text", ""))} for c in suoi])
        if letto is None:
            print(f"@{u}: il lettore non ha risposto, riprovo al prossimo giro", file=sys.stderr)
            continue
        for c in nuovi_c:
            gioco.visti.add(c["id"]); gioco.visti_ora.add(c["id"])
            if c["id"] in rifai and cancella:
                try: cancella(c["id"])
                except Exception as e: print(f"risposta vecchia non cancellata ({c['id']}): {e}", file=sys.stderr)
        nuovi += len(nuovi_c)
        ts_di = lambda cid: next((c.get("timestamp") for c in suoi if c["id"] == cid), None) or nuovi_c[-1].get("timestamp") or datetime.now(timezone.utc).isoformat()
        righe_corsa = []
        for c in nuovi_c:
            cv = corsa_valida(c.get("text", ""))
            if not cv: continue
            g, pt, giusto = cv; nome = GIOCHI[g]
            if not giusto:
                righe_corsa.append(f"🕹️ Il codice del record non torna: copialo così com'è dalla fine della partita a {nome}."); continue
            posto, meglio = gioco.corsa(u, pt, c.get("timestamp"), g)
            righe_corsa.append(f"🏁 Record registrato: {pt} punti a {nome}! Sei {posto}° in Italia questa settimana. "
                               + ("Sei sul podio: la classifica è su zampeditalia.it/giochi 🏆" if posto <= 3 else "Rigioca e manda la sfida a un amico per salire ⚔️")
                               if meglio else f"🏁 {pt} punti a {nome}! Il tuo record della settimana resta più alto: sei {posto}°. Riprova 💪")
        codici_coppa = [m.group(1) for c in nuovi_c for m in [RE_COPPA.search(c.get("text", ""))] if m]
        nuovi_a = []
        if letto["rimuovi"]:
            chiave, par, _ = gioco.applica({"k": "rimuovi"}, u, None)
        else:
            nuovi_a, aggiornati = gioco.riconcilia(u, letto, ts_di)
            chiave, par = scegli_frase(gioco, u, letto, nuovi_a, aggiornati, nuovi_c)
        ids = {c["id"] for c in nuovi_c}
        for v in letto["voti"]:
            if v["id"] in ids:
                k2, p2, _ = gioco.applica({"k": "voto", "t": {"gatti": "gatto", "altri": "altro"}.get(v["squadra"], "cane")}, u, None)
                if k2 and not chiave: chiave, par = k2, p2
        if chiave in ("fondatore", "animale", "vicini", "multi", "sfida_fondatore", "sfida_vicini", "sfida_testa", "animale_altro"):
            gioco.stato["bonus"][u.lower()] = oggi  # il commento che accende una luce ha già i suoi punti
        else:
            gioco.bonus_giornaliero(u)
        seguono = gioco.stato.setdefault("seguono", {})
        frase_segue = None
        if letto["segue"] or seguono.get(u.lower()) == "in_attesa" and gioco.ha_luce(u):
            frase_segue = gioco.segue(u)
        # inviti: chi tagga amici prende +3 per ognuno che poi commenta; a chi tagga si risponde sempre
        taggati = [a for c in nuovi_c for a in gioco.tag(u, c.get("text", ""))]
        premiati = gioco.premia_inviti(u)
        extra = righe_corsa[-1:]
        if codici_coppa:  # la prova del giorno della Coppa delle Zampe: un punto al giorno per persona alla sua città
            esito, d = coppa.punto(gioco.stato, gioco.animali, u, codici_coppa[-1]); gioco.cambiato = True
            nome_c = lambda k: (k or "").split("|")[0]
            if esito == "ok":
                extra.append(f"🏆 Punto per {nome_c(d['comune'])}! Coppa delle Zampe: {nome_c(d['comune'])} {d['noi']} – {d['loro']} {nome_c(d['rivale']) or 'in attesa di sfidante'}. "
                             + (f"🔥 Staffetta completata: anello dorato su {nome_c(d['comune'])}! " if d.get("staffetta_nuova") else
                                f"Staffetta: {d['giocatori']}/{coppa.STAFFETTA} giocatori. " if d["giocatori"] < coppa.STAFFETTA else "")
                             + "Condividi la cartolina e seguici: domenica alle 21 il verdetto 🏆")
            elif esito == "gia":
                extra.append(f"✅ Oggi il punto per {nome_c(d['comune'])} l'hai già portato. Torna domani: ogni giorno una prova nuova!")
            elif esito == "codice":
                extra.append("🕹️ Il codice della Coppa non torna: copialo così com'è dalla fine della prova di oggi su zampeditalia.it")
            elif esito == "chiuso":
                extra.append("🏁 La Coppa di questa settimana è chiusa: lunedì a mezzanotte riparte, ti aspettiamo!")
            else:
                extra.append("🐾 Per giocare per la tua città serve il tuo animale sulla mappa: scrivi qui città e nome (es. «Treviso, Luna, cane») e poi ricommenta il codice.")
        if nuovi_a and chiave not in ("stella", "sogno", "multi") and nuovi_a[0].get("k") == "animale":
            extra.append(riga_nome(gioco, nuovi_a[0]))
            dom = random.random(); a0 = nuovi_a[0]  # 15/11: una domanda per ricommentare (e i commenti portano views): squadra, adottato o mese
            if dom < 0.35 and not a0.get("sq"):
                extra.append(f"⚽ Per che squadra tifa {a0['n']}? Rispondi «tifa» e la squadra: sulla mappa mette la sciarpa coi suoi colori!")
            elif dom < 0.6 and not a0.get("ad"):
                extra.append(f"🏠 {a0['n']} è stato adottato? Rispondi «adottato»: sulla mappa riceve il cuore dei salvati 💛")
            elif dom < 0.85 and not a0.get("mese"):
                extra.append(f"✨ In che mese è nato {a0['n']}? Rispondi col mese: ti diciamo il suo segno e il suo carattere!")  # 13/11: il nome unico (o quanti si chiamano come lui): una riga personale, da far vedere agli amici
        # 10/11 Alberto: «la gara ho bisogno di molto di più». Ogni animale nuovo è un punto per la sua città nella Coppa (motore/coppa.py, una volta per animale)
        if nuovi_a and chiave not in ("stella", "sogno") and u.lower() not in ESCLUSI and gara_luci():
            for a_n in nuovi_a:
                esito_l, dl = coppa.luce(gioco.stato, gioco.animali, a_n)
                if esito_l != "ok": continue
                gioco.cambiato = True; nc = lambda k: (k or "").split("|")[0]
                extra.insert(0, (f"🔥 SORPASSO! " if dl.get("sorpasso") else "🏆 ") + f"Punto per {nc(dl['comune'])} nella Coppa delle Zampe: {nc(dl['comune'])} {dl['noi']} – {dl['loro']} {nc(dl['rivale'])}. "
                                 + ("Ogni animale nuovo di " + nc(dl['comune']) + " è un punto: tagga chi è di lì! 👥" if dl["noi"] <= dl["loro"] + 1 else "Tenete il vantaggio fino a domenica alle 20! 👥"))
                break
        # Staffetta di quartiere (test di crescita 8/11, motore/coppa.py): un commento valido col proprio animale, nel comune in sfida, porta la staffetta a 1/3, 2/3, 3/3
        if not letto["rimuovi"] and u.lower() not in ESCLUSI and staffetta_attiva():
            for x in letto["animali"]:
                if x.get("k") != "animale" or x.get("id_commento") not in ids: continue
                k_sq = f"{x['luogo']['c']}|{x['luogo'].get('p', '')}"
                esito_q, dq = coppa.partecipa(gioco.stato, gioco.animali, u, k_sq, x["id_commento"])
                if esito_q == "ok":
                    gioco.cambiato = True; nome_q = x["luogo"]["c"]
                    extra.append(f"🔁 Staffetta di {nome_q}: {dq['n']}/{coppa.STAFFETTA}! " + (f"Prova chiusa: un punto per {nome_q} nella Coppa delle Zampe 🏆" if dq.get("chiusa") else
                                 f"Tagga {coppa.STAFFETTA - dq['n']} {'amico' if coppa.STAFFETTA - dq['n'] == 1 else 'amici'} di {nome_q}: col loro animale chiudete la staffetta e portate un punto alla città."))
                break
        for tipo_i, n_i, v_i in gioco.identita_nuove[-2:]:  # 15/11: adottato, segno
            extra.insert(0, riga_identita(gioco, tipo_i, n_i, v_i))
        gioco.identita_nuove.clear()
        su = serie_ultima()  # 15/11: la serie di Zampa (famiglia e voti sotto l'ultima puntata)
        if su and u.lower() not in ESCLUSI:
            suoi_s = [c.get("text", "") for c in nuovi_c if c.get("_media") == su[0]]
            if suoi_s:
                r_s = serie_commento(gioco.stato, u, suoi_s, su); gioco.cambiato = True
                if r_s: extra.insert(0, r_s)
        gm = giro_media()[:1]  # 15/11: il Giro d'Italia di Zampa: chi scrive la sua città sotto la tappa vota per la tappa di domani
        if gm and u.lower() not in ESCLUSI and any(c.get("_media") == gm[0] for c in nuovi_c):
            L_v = next((x["luogo"] for x in letto["animali"] if x.get("luogo")), None) or next((x["luogo"] for x in letto["senza_nome"] if x.get("luogo")), None)
            esito_v = giro_voto(gioco.stato, u, L_v) if L_v else None
            if esito_v:
                gioco.cambiato = True; nv, pv = esito_v
                extra.insert(0, f"🗺️ Voto per {L_v['c']} contato! {L_v['c']} ha {nv} {'voto' if nv == 1 else 'voti'} ed è {pv}ª per la tappa di domani di Zampa. Fai votare gli amici: tagga chi è di {L_v['c']} 👥")
        if u.lower() not in ESCLUSI:  # 17/11, il Campionato delle Zampe: ogni commento che nomina una delle due squadre in campo è un gol
            import campionato
            r_c = campionato.gol(gioco.stato, u, [c.get("text", "") for c in nuovi_c])
            if r_c: extra.insert(0, r_c); gioco.cambiato = True
        if gioco.tifo_nuovo:  # 15/11: la sciarpa della squadra, e chi tifa come lui
            import squadre
            n_t, sq_t = gioco.tifo_nuovo[-1]; gioco.tifo_nuovo.clear()
            stessi = sum(1 for a in gioco.animali if a.get("sq") == sq_t)
            extra.insert(0, f"⚽ {n_t} tifa {squadre.nome(sq_t)}: sulla mappa ha la sciarpa coi colori della squadra! "
                         + (f"Siete già {stessi} tifosi {squadre.nome(sq_t)} a quattro zampe: tagga un amico tifoso e fate salire la vostra squadra nel Campionato delle Zampe 🏆" if stessi > 1
                            else f"È il primo tifoso {squadre.nome(sq_t)} a quattro zampe: tagga un amico tifoso, il Campionato delle Zampe è appena iniziato 🏆"))
        if taggati:
            extra.append(frase("tag" if gioco.ha_luce(u) else "tag_senza_luce", amici=", ".join("@" + a for a in taggati[:5])))
            if gioco.ha_luce(u): extra.append(riga_gara_amici(gioco, u, True))
        if premiati:
            extra.append(frase("premio", chi=", ".join("@" + a for a in premiati[:3])))
            r_g = riga_gara_amici(gioco, premiati[0])
            if r_g: extra.append(r_g.replace("sei ", f"@{premiati[0]} è ", 1).replace("Gara degli amici: @", "Gara degli amici: @"))
        if frase_segue:
            extra.append(frase(frase_segue) + (COSTUME_ORA if frase_segue == "segue" else ""))
            esito_f, df = getattr(gioco, "gara_follower", None) or (None, {})
            gioco.gara_follower = None
            if esito_f in ("ok", "solo_gara"):
                nc = (df.get("comune") or "").split("|")[0]
                extra.append(f"🏁 Gara dei follower: " + (f"+{coppa.PUNTI_FOLLOWER} per {nc} nella Coppa ({nc} {df['noi']} – {df['loro']} {(df.get('rivale') or '').split('|')[0]}). " if esito_f == "ok" else "")
                             + (f"{nc} è {df['posto']}ª tra le città che ci seguono di più. " if df.get("posto") else "")
                             + f"Tagga un amico di {nc}: se ci segue e scrive SEGUO, il tuo paese sale ancora! 👥")
        if gioco.amici_che_seguono:
            extra.append(frase("amico_segue", chi=", ".join("@" + a for a in dict.fromkeys(gioco.amici_che_seguono))))
            gioco.amici_che_seguono.clear()
        if nuovi_a and chiave not in ("stella", "sogno"):  # obiettivo di città oppure corsa a Capobranco: un motivo concreto per taggare
            riga = riga_re(nuovi_a[0]) or (riga_presidente(gioco, nuovi_a[0]) if random.random() < 0.5 else None) or riga_edificio(gioco, nuovi_a[0]) or (riga_capobranco(gioco, nuovi_a[0]) if random.random() < 0.4 else None)
            if riga: extra.insert(0, riga)
        if frase_segue:
            pass  # ha appena scritto SEGUO: il grazie basta
        elif chiave in ("fondatore", "animale", "vicini", "multi", "aggiornato", "voto", "voto_altri", "sfida_fondatore", "sfida_vicini", "sfida_testa", "animale_altro") and not seguono.get(u.lower()):
            extra.append(invito_segui(gioco, u))  # commentano ma non ci seguono: lo chiediamo a ogni luce, col posto che guadagnano
        elif chiave in ("fondatore", "animale", "vicini", "multi", "sfida_fondatore", "sfida_vicini", "sfida_testa", "animale_altro"):
            extra.append(frase("cartolina", n=par.get("n") or par.get("nomi", "").split(",")[0].split(" e ")[0]))  # la cartolina in storia porta gente nuova
        if any(re.search(r"(?i)prenot", c.get("text", "")) for c in nuovi_c):  # un'attività vuole il suo posto: la prenotazione si fa in privato
            extra.append("📩 Scrivici PRENOTA in privato con il tipo di attività e il comune: ti teniamo il posto con la precedenza e il -20%!")
        if not chiave and not extra:
            continue
        if gioco.risposte_ultima_ora() >= MAX_RISPOSTE_ORA:
            continue
        if len(gioco.animali) >= 500 and chiave in ("animale", "vicini") and not taggati and seguono.get(u.lower()) and random.random() > QUOTA_RISPOSTE:
            continue
        testo = " ".join(t for t in [frase(chiave, **par) if chiave else ""] + extra if t)
        try:
            rispondi(nuovi_c[-1]["id"], testo)
            gioco.stato["risposte"].append(time.time())
            risposte += 1
            if privato and chiave in LUCI_NUOVE: manda_cartolina(gioco, privato, nuovi_c[-1]["id"], u, par)
        except Exception as e:  # una risposta fallita non deve fermare la mappa
            print(f"risposta non inviata a {nuovi_c[-1]['id']}: {e}", file=sys.stderr)
    solleciti = sollecita(gioco, per, rispondi, {u for u, suoi in per.items() if any(c["id"] in gioco.visti_ora for c in suoi)})
    gioco.salva()
    luci = sum(1 for a in gioco.animali if a["k"] != "stella")
    print(f"commenti nuovi: {nuovi} · risposte: {risposte} · solleciti al follow: {solleciti} · luci sulla mappa: {luci}")
    return gioco

def ricostruisci(commenti, rispondi, mio_username, cancella, prova):
    """Rilegge con Claude TUTTI i commenti e rifà la mappa da capo; a chi era stato capito male risponde con la versione giusta."""
    from concurrent.futures import ThreadPoolExecutor
    comuni, gioco = Comuni(), Gioco()
    gioco.migra_punti()
    prima = {}
    for a in gioco.animali:
        if a["k"] != "tifo":
            prima.setdefault(a["u"].lower(), set()).add((norm(a["n"]), a["c"], a["k"]))
    per = per_persona(commenti, mio_username)
    with ThreadPoolExecutor(8) as ex:
        letti = dict(ex.map(lambda u: (u, lettore.leggi(u, per[u], comuni, norm, nome_proprio, razza)), list(per)))
    rinomina = carica(CORREZIONI, {}).get("rinomina", {})  # i pochi casi ambigui decisi a mano: {"utente": {"Letto": "Giusto"}}
    for u, l in letti.items():
        for x in (l or {}).get("animali", []):
            x["n"] = rinomina.get(u, {}).get(x["n"], x["n"])
    mancano = [u for u, l in letti.items() if l is None]
    if mancano:
        sys.exit(f"il lettore non ha risposto per {mancano}: ricostruzione annullata, la mappa resta com'era")
    ora_vecchia = {(a["u"].lower(), norm(a["n"])): a["ts"] for a in gioco.animali}
    gioco.dati["animali"] = [a for a in gioco.animali if a["k"] == "tifo"]
    for u in sorted(per, key=lambda u: per[u][0].get("timestamp", "")):
        suoi = per[u]
        if letti[u]["rimuovi"]:
            continue
        gioco.riconcilia(u, letti[u], lambda cid, suoi=suoi: next((c.get("timestamp") for c in suoi if c["id"] == cid), suoi[0].get("timestamp")))
    # le luci accese all'inizio mantengono l'ora originale, così i Fondatori restano gli stessi quando il comune è giusto
    for a in gioco.animali:
        a["ts"] = min(a["ts"], ora_vecchia.get((a["u"].lower(), norm(a["n"])), a["ts"]))
    gioco.ricalcola()
    da_fare = []
    for u, suoi in per.items():
        l = letti[u]
        dopo = {(norm(a["n"]), a["c"], a["k"]) for a in gioco.animali if a["u"].lower() == u.lower() and a["k"] != "tifo"}
        miei = [a for a in gioco.animali if a["u"].lower() == u.lower() and a["k"] != "tifo"]
        testo = None
        if dopo != prima.get(u.lower(), set()):
            if miei:
                elenco = ", ".join(f"{a['n']} {'ad' if a['c'][:1] in 'AaEe' else 'a'} {a['c']}" + (" ✦" if a["k"] == "stella" else " 👑" if a.get("ruolo") else "") for a in miei)
                testo = (f"Avevo capito male, scusa 🙈 Ora è giusto: {elenco} ✨" if prima.get(u.lower())
                         else f"Eccoci! Si accende la luce: {elenco} ✨")
                if not gioco.stato.get("seguono", {}).get(u.lower()):
                    testo += " " + invito_segui(gioco, u)
            elif l["senza_comune"]:
                testo = frase("manca_comune_nome", n=l["senza_comune"][0]["n"])
            elif l["senza_nome"] and l["senza_nome"][0].get("luogo"):
                testo = frase("manca_nome", c=l["senza_nome"][0]["luogo"]["c"])
            elif l["estero"]:
                testo = frase("estero")
        domande = [c for c in suoi if "?" in c.get("text", "") and re.search(SPECIE_RE, norm(c.get("text", "")))]
        if testo:
            bersaglio = next((c for c in reversed(suoi) if not solo_tag(c.get("text", ""))), suoi[-1])
            da_fare.append((u, bersaglio, [c["id"] for c in suoi], testo))
        elif domande:
            da_fare.append((u, domande[-1], [domande[-1]["id"]], frase("altri")))
    for u in sorted(set(prima) - {x.lower() for x in per}):
        print(f"  (nessun commento letto per @{u}: le sue luci sono state tolte)")
    for u, c, canc, testo in da_fare:
        print(f"@{u}: «{c.get('text', '')[:90]}»\n   ↳ {testo}")
    print(f"luci prima: {sum(len(v) for v in prima.values())} · dopo: {sum(1 for a in gioco.animali if a['k'] != 'tifo')} · risposte da fare: {len(da_fare)}")
    if prova:
        for a in sorted(gioco.animali, key=lambda a: a["u"]):
            print(f"   {a['u'][:20]:20} {a['k'][:6]:6} {a['t']:5} {a.get('specie', ''):9} {a['n']:16} {a['c']} ({a['p']}) {a.get('razza')}|{a.get('razza_testo')} {a['pt']}pt {a.get('ruolo', '')}")
        return
    gioco.salva()
    fatte = 0
    for u, c, canc, testo in da_fare:
        try:
            for cid in canc: cancella(cid)
            rispondi(c["id"], testo); fatte += 1
        except Exception as e:
            print(f"risposta non inviata a @{u}: {e}", file=sys.stderr)
        time.sleep(2)  # piano: tante risposte di fila sembrano spam
    print(f"mappa ricostruita · risposte inviate: {fatte}")

def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--prova":
        prove = json.loads(Path(sys.argv[2]).read_text())
        gira((("prova", c) for c in prove), lambda cid, t: print(f"  ↳ risposta a {cid}: {t}"))
        return
    token = os.environ.get("IG_TOKEN")
    if not token:
        sys.exit("Manca IG_TOKEN: va messo nei Secrets del repository.")
    try:  # 14/11: i reel rimasti in coda quando il token non andava partono appena torna valido (motore/attesa.py)
        import attesa; attesa.pubblica()
    except Exception as e:
        print(f"attesa: coda non provata ({e})")
    ig = Instagram(token)
    me = ig.io()
    global FOLLOWER
    try: FOLLOWER = ig._req("GET", "me", fields="followers_count").get("followers_count")
    except urllib.error.HTTPError: pass
    if "--diagnosi" in sys.argv:  # cosa vede il motore, senza toccare la mappa
        print("account:", me.get("username"))
        print("profilo:", ig._req("GET", "me", fields="username,followers_count,media_count"))
        for met, extra in (("reach", {"period": "day"}), ("profile_views", {"period": "day", "metric_type": "total_value"}),
                           ("follower_count", {"period": "day"}), ("accounts_engaged", {"period": "day", "metric_type": "total_value"})):
            try:
                print("profilo", met, json.dumps(ig._req("GET", "me/insights", metric=met, **extra).get("data", []))[:400])
            except urllib.error.HTTPError as e:
                print("profilo", met, "n/d", e.code, e.read()[:150])
        for m in ig.pagine("me/media", fields="id,timestamp,media_type,media_product_type,comments_count,like_count,permalink", limit=10):
            print("media:", m)
            metriche = ["views", "reach", "likes", "comments", "shares", "saved", "total_interactions"]
            if m.get("media_product_type") == "REELS":
                metriche += ["ig_reels_avg_watch_time", "ig_reels_video_view_total_time"]
            st = {}
            for met in metriche:  # una per volta: se una non esiste per quel tipo, le altre si leggono lo stesso
                try:
                    d = ig._req("GET", f"{m['id']}/insights", metric=met).get("data", [])
                    if d: st[met] = d[0].get("values", [{}])[0].get("value", d[0].get("total_value", {}).get("value"))
                except urllib.error.HTTPError as e:
                    st[met] = f"n/d {e.code}"
            print("   statistiche:", json.dumps(st))
            # i commenti non si stampano: i log di un repository pubblico li legge chiunque
            print("   commenti letti:", sum(1 for _ in ig.pagine(f"{m['id']}/comments", fields="id", limit=50)))
        return
    if "--ricostruisci" in sys.argv:
        lista = [(m["id"], c) for m in ig.reel_recenti() for c in ig.commenti(m["id"])]
        ricostruisci(lista, ig.rispondi, me.get("username"), lambda cid: ig.cancella_mie_risposte(cid, me.get("username", "zampeditalia")),
                     "--a-secco" in sys.argv)
        return
    def tutti():
        # Instagram li restituisce dal più recente: in ordine di arrivo il Fondatore è davvero il primo
        lista = [(m["id"], c) for m in ig.reel_recenti() for c in ig.commenti(m["id"])]
        return sorted(lista, key=lambda x: x[1].get("timestamp", ""))
    gira(tutti(), ig.rispondi, me.get("username"), lambda cid: ig.cancella_mie_risposte(cid, me.get("username", "zampeditalia")), privato=ig.privato)

if __name__ == "__main__":
    main()
