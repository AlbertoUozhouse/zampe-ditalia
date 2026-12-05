"""Scrive il copione di un reel automatico partendo dai dati veri della mappa.

Uso: python3 motore/copione.py <formato|auto> <uscita.json>
Formati: duello (9:00), vetrina (13:00), fondatore (18:00), puntata (21:00). "auto" sceglie in base all'ora italiana.
Regola: nessun numero inventato. I numeri e i nomi vengono dai dati; Claude (se c'è ANTHROPIC_API_KEY) può solo
riformulare le frasi, e la riformulazione si scarta se cambia numeri o nomi o allunga troppo il testo.
"""
import math, unicodedata, json, os, random, re, sys, urllib.request
from datetime import datetime, date, timedelta
from collections import Counter
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
STORICO = ROOT / "motore/reel_fatti.json"
LANCIO = date(2026, 10, 26)
ORA = datetime.now(ZoneInfo("Europe/Rome"))
BOOST = ORA.date().isoformat() <= "2026-11-08"  # Settimana del follow: SEGUO vale +30 (come in commenti.py)
PS, PS_P = ("+30", "trenta punti") if BOOST else ("+10", "dieci punti")

# account di Alberto: restano sulla mappa ma non vengono mai nominati nei reel (la pagina cresce da sola)
ESCLUSI = {"thor_golden_life", "albertomarchesin"}
MASCOTTE = "thor_golden_life"  # Thor, il golden della pagina: fa l'arbitro del derby, ma non gareggia mai

CITTA = ["Milano", "Roma", "Napoli", "Torino", "Palermo", "Genova", "Bologna", "Firenze", "Bari", "Catania", "Venezia", "Verona",
         "Padova", "Trieste", "Brescia", "Parma", "Modena", "Reggio nell'Emilia", "Perugia", "Cagliari", "Pescara", "Lecce", "Bergamo",
         "Trento", "Bolzano", "Ancona", "Salerno", "Rimini", "Treviso", "Vicenza", "Como", "Monza", "Pisa", "Siena", "Sassari", "Udine"]
NOMI_CANI = ["Luna", "Kira", "Rocky", "Milo", "Nala", "Leo", "Maya", "Bruno", "Zoe", "Birba", "Oliver", "Romeo", "Lilly", "Ares", "Penny", "Toby"]
COMUNI_CANI = {"golden", "labrador_miele", "labrador_nero", "pastore_tedesco", "beagle", "bassotto", "jack_russell", "border_collie", "husky", "chihuahua",
               "barboncino", "bulldog_francese", "cavalier", "shih_tzu", "maltese", "cocker", "volpino", "boxer", "carlino", "amstaff", "lagotto", "cane_corso"}
COMUNI_GATTI = {"europeo", "nero", "rosso", "bianco", "bicolore", "calico", "siamese", "persiano", "maine_coon", "british", "certosino", "ragdoll"}
NOMI_GATTI = ["Micio", "Nina", "Tigro", "Pallina", "Briciola", "Salem", "Cleo", "Oscar", "Mia", "Pepe", "Luna", "Ginger"]

def carica(p, vuoto):
    try: return json.loads(Path(p).read_text())
    except (FileNotFoundError, json.JSONDecodeError): return vuoto

def dati():
    A = carica(ROOT / "docs/data/animali.json", {"animali": []})["animali"]
    R = json.loads((ROOT / "docs/data/razze.json").read_text())
    an = [a for a in A if a.get("k") in ("animale", "sogno")]
    tifo = [a for a in A if a.get("k") == "tifo"]
    per_citta = {}
    for a in an + tifo:
        if a.get("t") == "altro": continue  # gli altri animali non entrano nella sfida Cani contro Gatti
        per_citta.setdefault(a["c"], {"cani": 0, "gatti": 0})["gatti" if a.get("t") == "gatto" else "cani"] += 1
    oggi = ORA.date().isoformat()
    nuovi_fondatori = [a for a in an if a.get("ruolo", "").startswith("Fondatore") and str(a.get("ts", ""))[:10] == oggi and a["u"].lower() not in ESCLUSI]
    J = carica(ROOT / "docs/data/animali.json", {})
    voti = J.get("voti", {"cani": 0, "gatti": 0})
    stato = carica(ROOT / "motore/stato.json", {})
    seguono = {u for u, v in stato.get("seguono", {}).items() if v == "premiato"}
    inviti = J.get("inviti", {})
    return {"voti": voti, "seguono": seguono, "inviti": inviti, "capibranco": J.get("capibranco", {}), "piu_bello": J.get("piu_bello"), "follower": J.get("follower"), "animali": an, "tifo": tifo, "tutti": A, "razze": R, "per_citta": per_citta, "nuovi_fondatori": nuovi_fondatori,
            "cani": sum(1 for a in an + tifo if a.get("t", "cane") == "cane"), "gatti": sum(1 for a in an + tifo if a.get("t") == "gatto"),
            "altri": sum(1 for a in an if a.get("t") == "altro" and a.get("k") == "animale")}

SOGLIA_ALTRI = 15  # con 15 luci gli altri animali entrano nella sfida (come in commenti.py)

def luci(D):
    return [{"lng": a["lng"], "lat": a["lat"], "t": a.get("t", "cane")} for a in D["tutti"] if a.get("k") != "stella"]

def luci_n(n): return f"{n} {'luce' if n == 1 else 'luci'}"

def veri(D, tipo):
    """Animali veri della mappa, da mostrare nei reel col loro @ (mai gli account di Alberto)."""
    return [a for a in D["animali"] if a.get("k") == "animale" and a.get("t", "cane") == tipo and a["u"].lower() not in ESCLUSI]

def padroni(D, st, animali, n=10, riposo=3):
    """I padroni in campo (15/11, Alberto: «inseriamo anche i proprietari, spingiamo i follower»). Dai numeri: il testa a testa del 13/11
    con 8 padroni in vista e taggati ha fatto 2.452 views e 16 condivisioni; gli altri reel al massimo 6 condivisioni.
    Sceglie fino a n animali veri (cani e gatti) con padroni diversi: prima chi ci segue, poi i più recenti. Lo stesso @ non viene
    taggato più di una volta ogni `riposo` giorni (st["taggati"]): un tag ogni tanto fa piacere, tutti i giorni è spam."""
    import zlib
    oggi = ORA.date()
    fermi = {u for u, g in st.get("taggati", {}).items() if (oggi - date.fromisoformat(g)).days < riposo}
    cand = [a for a in animali if a.get("k") == "animale" and a.get("t") in ("cane", "gatto") and a.get("u")
            and a["u"].lower() not in ESCLUSI and a["u"].lower() not in fermi]
    cand.sort(key=lambda a: str(a.get("ts", "")), reverse=True)  # i più recenti prima
    cand.sort(key=lambda a: a["u"].lower() not in D["seguono"])  # (ordinamento stabile) e prima ancora chi ci segue
    visti, out = set(), []
    for a in cand:
        if a["u"].lower() in visti: continue
        visti.add(a["u"].lower()); out.append(a)
        if len(out) == n: break
    return [{"nome": (a["n"].strip()[:1].upper() + a["n"].strip()[1:])[:16], "utente": a["u"], "citta": a["c"], "t": a["t"], **({"sq": a["sq"]} if a.get("sq") else {}),
             "razza": a.get("razza") or ("meticcio" if a["t"] == "cane" else "europeo"), "seme": zlib.crc32(a.get("id", a["u"] + a["n"]).encode()) % 997 + 1} for a in out[:n]]

def scena_padroni(D, st, animali, titolo, n=10):
    """La scena coi padroni e i loro tag; None se ce ne sono meno di 4 (una scena vuota sembra un gioco morto)."""
    pp = padroni(D, st, animali, n)
    if len(pp) < 4: return None
    st["tag_extra"] = list(dict.fromkeys(st.get("tag_extra", []) + [x["utente"] for x in pp]))
    return {"tipo": "padroni", "titolo": titolo, "persone": pp, "pausa": 1.5}  # un secondo e mezzo per cercare il proprio nome

def scena_vera(D, rng, tipo, gia=()):
    """Una scena cuccia/gatto con un animale vero: nome, @ e comune. None se non ce ne sono."""
    # chi ci segue va nei reel per primo: è la ricompensa promessa a chi scrive SEGUO
    cand = [a for a in veri(D, tipo) if a["u"] not in gia]
    cand = [a for a in cand if a["u"].lower() in D.get("seguono", ())] or cand or veri(D, tipo)
    if not cand: return None
    a = rng.choice(cand)
    return a, {"tipo": "gatto" if tipo == "gatto" else "cuccia", "nome": a["n"], "razza": a.get("razza_testo") or a.get("razza") or ("europeo" if tipo == "gatto" else "meticcio"),
               "seme": abs(hash(a.get("id", a["u"] + a["n"]))) % 997 + 1, "utente": a["u"], "comune": a["c"]}

def esempio(rng, D):
    # negli esempi solo razze che tutti conoscono
    cane = rng.choice([r for r in D["razze"]["cani"] if r[0] in COMUNI_CANI])
    gatto = rng.choice([r for r in D["razze"]["gatti"] if r[0] in COMUNI_GATTI])
    return ({"nome": rng.choice(NOMI_CANI), "razza": cane[0], "parola": cane[2][0], "seme": rng.randint(1, 999)},
            {"nome": rng.choice(NOMI_GATTI), "razza": gatto[0], "parola": "gatto " + gatto[2][0] if gatto[0] in ("nero", "rosso", "bianco", "grigio") else gatto[2][0], "seme": rng.randint(1, 999)})

# ---------------------------------------------------------------- formati

def duello(D, rng, st):
    usate = set(sum(st.get("duelli", [])[-6:], []))
    a, b = rng.sample([c for c in CITTA if c not in usate] or CITTA, 2)
    ca, cb = (sum(D["per_citta"].get(x, {}).values()) for x in (a, b))
    cane, gatto = esempio(rng, D)
    st.setdefault("duelli", []).append([a, b])
    frasi = [
        (f"{a} o {b}?", {"tipo": "duello", "sinistra": {"titolo": a, "valore": luci_n(ca)}, "destra": {"titolo": b, "valore": luci_n(cb)}}),
        ("Quale città si accende per prima?", {"tipo": "mappa", "luci": luci(D), "citta": [{"nome": a, "testo": a + "?", "colore": "d", "t": 0.5}, {"nome": b, "testo": b + "?", "colore": "c", "t": 1.0}]}),
        ("Scrivi città e nome del tuo animale.", {"tipo": "commento", "testo": f"{a}, {cane['nome']}, {cane['parola']}"}),
    ]
    v = scena_vera(D, rng, rng.choice(["cane", "gatto"]))
    if v:
        frasi.append((f"Come {v[0]['n']}, che ha acceso la sua luce a {v[0]['c']}.", v[1]))
    else:
        frasi.append(("Si accende la sua cuccia, col suo nome.", {"tipo": "cuccia", "nome": cane["nome"], "razza": cane["razza"], "seme": cane["seme"]}))
    frasi.append((f"Allora: {a} o {b}? Scrivi la tua città!", {"tipo": "chiusura", "testo": "👇 Scrivi la tua città qui sotto"}))
    did = f"{a} o {b}: quale città si accende per prima? 🐶🐱\n\nScrivi qui sotto città e nome (per esempio «{a}, {cane['nome']}, {cane['parola']}»): la luce del tuo animale si accende sulla mappa col tuo @. Il primo di ogni comune diventa il Fondatore 👑"
    st["copertina"] = {"sopra": "SFIDA TRA CITTÀ", "grande": f"{a}<br><i>vs</i><br>{b}", "sotto": "Quale si accende prima?", "tema": "duello"}
    return "CANI vs GATTI", frasi, did

def vetrina(D, rng, st):
    cani = rng.sample([r for r in D["razze"]["cani"] if r[0] != "meticcio" and not r[0].endswith("_mix")], 4)
    gatti = rng.sample(D["razze"]["gatti"][9:], 2)
    an = [{"t": "cane", "razza": r[0], "nome": r[1].split(" (")[0][:16], "seme": rng.randint(1, 999)} for r in cani] + \
         [{"t": "gatto", "razza": r[0], "nome": r[1].split(" (")[0][:16], "seme": rng.randint(1, 999)} for r in gatti]
    rng.shuffle(an)
    nc, ng = len(D["razze"]["cani"]), len(D["razze"]["gatti"])
    cane, gatto = esempio(rng, D)
    citta = rng.choice(CITTA)
    frasi = [
        ("Ogni razza ha la sua cuccia.", {"tipo": "vetrina", "animali": an}),
        (f"Ne abbiamo già disegnate {nc + ng}.", {"tipo": "numero", "grande": str(nc + ng), "sotto": "razze di cani e gatti disegnate"}),
        ("C'è anche la tua? Scrivi città e nome.", {"tipo": "commento", "testo": f"{citta}, {cane['nome']}, {cane['parola']}"}),
    ]
    v = scena_vera(D, rng, "gatto" if rng.random() < 0.4 else "cane")
    frasi.append((f"Come {v[0]['n']}, a {v[0]['c']}." if v else "E il tuo animale si accende così, col suo nome.",
                  v[1] if v else {"tipo": "cuccia", "nome": cane["nome"], "razza": cane["razza"], "seme": cane["seme"]}))
    frasi.append(("Qual è la tua razza? Scrivila qui sotto!", {"tipo": "chiusura", "testo": "👇 Scrivi la tua razza qui sotto"}))
    did = f"Ogni razza ha la sua cuccia 🐾 Sulla mappa di Zampe d'Italia ci sono già {nc} razze di cani e {ng} di gatti disegnate, ognuna diversa.\n\nScrivi qui sotto città e nome: il tuo animale si accende sulla mappa col tuo @."
    st["copertina"] = {"sopra": f"{nc + ng} RAZZE", "grande": "C'è anche<br>la tua?", "sotto": "Ogni razza ha la sua cuccia", "tema": "vetrina"}
    return "CANI vs GATTI", frasi, did

def fondatore(D, rng, st):
    libere = [c for c in CITTA if sum(D["per_citta"].get(c, {}).values()) == 0 and c not in st.get("fondatori", [])[-8:]]
    if not libere: return duello(D, rng, st)
    c = rng.choice(libere); st.setdefault("fondatori", []).append(c)
    cane, gatto = esempio(rng, D)
    frasi = [
        (f"{c} non ha ancora un Fondatore.", {"tipo": "mappa", "luci": luci(D), "citta": [{"nome": c, "testo": c + "?", "colore": "d", "t": 0.3}], "zoom": {"comune": c, "s": 2.2}}),
        (f"Il primo che scrive {c} e il nome", {"tipo": "commento", "testo": f"{c}, {cane['nome']}, {cane['parola']}"}),
        ("accende la prima cuccia della città e diventa Fondatore. Per sempre.", {"tipo": "cuccia", "nome": cane["nome"], "razza": cane["razza"], "seme": cane["seme"], "comune": "Fondatore di " + c}),
        (f"Chi sarà il Fondatore di {c}? Scrivilo qui sotto!", {"tipo": "chiusura", "testo": f"👑 Diventa il Fondatore di {c}"}),
    ]
    did = f"{c} non ha ancora un Fondatore 👑\n\nIl primo animale di {c} che arriva sulla mappa lo diventa per sempre. Scrivi qui sotto «{c}, nome, cane o gatto» (per esempio «{c}, {cane['nome']}, {cane['parola']}»): la sua luce si accende."
    st["copertina"] = {"sopra": "CERCASI FONDATORE", "grande": c, "sotto": "Il primo diventa Fondatore 👑", "tema": "fondatore", "citta": c}
    return "CANI vs GATTI", frasi, did

def puntata(D, rng, st):
    n = (ORA.date() - LANCIO).days + 1
    tot = len([a for a in D["tutti"] if a.get("k") != "stella"])
    top = sorted(D["per_citta"].items(), key=lambda kv: -sum(kv[1].values()))[:5]
    cane, gatto = esempio(rng, D)
    # si apre sulla mappa con le luci vere già accese e la città in testa evidenziata
    pin = [{"nome": top[0][0], "testo": f"{top[0][0]} · {luci_n(sum(top[0][1].values()))}", "colore": "d"}] if top else []
    frasi = [(f"Il tuo animale è già su questa mappa? {tot} {'luce accesa' if tot == 1 else 'luci accese'} in Italia.", {"tipo": "mappa", "luci": luci(D), "citta": pin}),
             (f"Cani {D['cani']}, gatti {D['gatti']}.", {"tipo": "duello", "sinistra": {"titolo": "Cani", "valore": str(D["cani"])}, "destra": {"titolo": "Gatti", "valore": str(D["gatti"])}})]
    nf = [a["n"] for a in D["nuovi_fondatori"]][:3]
    if nf:
        frasi.append((f"Nuovi Fondatori di oggi: {', '.join(nf)}.", {"tipo": "classifica", "titolo": "Nuovi Fondatori 👑", "righe": [{"nome": a["n"], "valore": a["c"]} for a in D["nuovi_fondatori"][:5]]}))
    elif top:
        frasi.append(("Ecco le città più accese.", {"tipo": "classifica", "titolo": "Le città più accese", "righe": [{"nome": c, "valore": luci_n(sum(v.values()))} for c, v in top]}))
    cb = D.get("capibranco", {})
    if cb.get("giorno") == ORA.date().isoformat():  # domenica: l'elezione appena fatta apre la puntata dopo la mappa
        capi = [x for x in cb.get("lista", []) if x[0].lower() not in ESCLUSI][:5]
        if capi:
            frasi.insert(1, (f"Stasera si eleggono i Capibranco: {cb['quanti']} città hanno il loro capo!",
                             {"tipo": "classifica", "titolo": "I nuovi Capibranco 🐺", "righe": [{"nome": f"{x[1]} · @{x[0]}", "valore": x[2]} for x in capi], "utente": capi[0][0]}))
            st["tag_extra"] = [x[0] for x in capi]
    pb = D.get("piu_bello")
    vinto = pb and pb.get("giorno") == ORA.date().isoformat() and next((a for a in D["animali"] if a.get("id") == pb["id"]), None)
    if vinto:  # domenica: la Sfilata degli accessori ha il suo vincitore
        frasi.insert(1, (f"Il più bello d'Italia è {vinto['n']}, di {vinto['c']}, con {len(vinto.get('acc', []))} accessori!", {**scena_di(vinto, "🏆 Il più bello d'Italia")}))
        st.setdefault("tag_extra", []).append(vinto["u"])
    re_inv = [x for x in D.get("inviti", {}).get("oggi", []) if x[0].lower() not in ESCLUSI]
    if re_inv:
        u, n_inv = re_inv[0]
        frasi.append((f"Re degli inviti di oggi: {u}, con {n_inv} {'amico' if n_inv == 1 else 'amici'}!",
                      {"tipo": "classifica", "titolo": "Re degli inviti 👑", "righe": [{"nome": "@" + x[0], "valore": f"{x[1]} {'amico' if x[1] == 1 else 'amici'}"} for x in re_inv[:3]], "utente": u}))
    frasi += [("Ogni commento è una luce: scrivi città e nome.", {"tipo": "commento", "testo": f"{rng.choice(CITTA)}, {cane['nome']}, {cane['parola']}"}),
              ("Scrivi qui sotto e accendi la tua luce!", {"tipo": "chiusura", "testo": "👇 Accendi la tua luce qui sotto"})]
    did = f"Giorno {n} della mappa di Zampe d'Italia 🌙 {tot} {'luce accesa' if tot == 1 else 'luci accese'}: cani {D['cani']}, gatti {D['gatti']}.\n\nScrivi qui sotto città e nome del tuo animale e accendi la tua luce col tuo @. Il primo di ogni comune diventa il Fondatore 👑"
    st["copertina"] = {"sopra": f"GIORNO {n}", "grande": f"{tot}<br>luci", "sotto": "La mappa di stasera 🌙", "tema": "puntata"}
    return f"GIORNO {n}", frasi, did

def voto(D, rng, st):
    """Il commento più facile: un'emoji. Porta commenti, e i commenti portano distribuzione."""
    v = D.get("voti", {"cani": 0, "gatti": 0})
    cani, gatti = D["cani"] + v.get("cani", 0), D["gatti"] + v.get("gatti", 0)
    if D["altri"] >= SOGLIA_ALTRI:
        return voto_tre(D, rng, st, cani, gatti, D["altri"] + v.get("altri", 0))
    perde = "gatti" if gatti < cani else "cani"
    frasi = [(f"Cani {cani}, gatti {gatti}. I {perde} stanno perdendo!" if cani != gatti else "Cani o gatti? È pareggio!",
              {"tipo": "duello", "sinistra": {"titolo": "Cani", "valore": str(cani)}, "destra": {"titolo": "Gatti", "valore": str(gatti)}}),
             ("Commenta con un'emoji: cane o gatto.", {"tipo": "commento", "testo": "🐱" if perde == "gatti" else "🐶"})]
    x = scena_vera(D, rng, rng.choice(["cane", "gatto"]))
    if x:
        frasi.append((f"Vuoi la tua luce come {x[0]['n']}? Città e nome.", x[1]))
    manca = SOGLIA_ALTRI - D["altri"]
    frasi.append((f"E arrivano gli altri: ancora {manca} {'luce' if manca == 1 else 'luci'} e conigli, furetti e tartarughe entrano nella sfida!",
                  {"tipo": "numero", "grande": str(D["altri"]), "sotto": f"altri animali accesi: a {SOGLIA_ALTRI} entrano nella sfida 🐰🐢🦎"}))
    frasi.append(("Cani o gatti? Vota qui sotto!", {"tipo": "chiusura", "testo": "👇 Scrivi 🐶 o 🐱"}))
    did = f"Cani {cani}, gatti {gatti} 🐶🐱 Commenta con un'emoji e vediamo chi vince!\n\n🐰 Hai un coniglio, un furetto, una tartaruga? Ancora {manca} {'luce' if manca == 1 else 'luci'} e gli altri animali entrano nella sfida: scrivi città, nome e specie.\n\nVuoi accendere la luce del tuo animale sulla mappa d'Italia? Scrivi città e nome (per esempio «Treviso, Luna, golden»)."
    st["copertina"] = {"sopra": "CANI vs GATTI", "grande": f"{cani} – {gatti}", "sotto": f"I {perde} perdono! Vota 🐶🐱" if cani != gatti else "Pareggio! Vota 🐶🐱", "tema": "voto"}
    return "CANI vs GATTI", frasi, did

def voto_tre(D, rng, st, cani, gatti, altri):
    """Da 15 altri animali la sfida è a tre: cani, gatti e tutti gli altri."""
    squadre = sorted([("Cani", cani, "🐶"), ("Gatti", gatti, "🐱"), ("Altri animali", altri, "🐰")], key=lambda x: -x[1])
    ultimo = squadre[-1]
    frasi = [(f"Cani {cani}, gatti {gatti}, altri animali {altri}. La sfida ora è a tre!",
              {"tipo": "classifica", "titolo": "La sfida a tre 🏆", "righe": [{"nome": f"{e} {n}", "valore": luci_n(x)} for n, x, e in squadre]}),
             (f"Ultimi: {ultimo[0].lower()}! Commenta con un'emoji e falli risalire.", {"tipo": "commento", "testo": ultimo[2]})]
    x = scena_vera(D, rng, rng.choice(["cane", "gatto"]))
    if x:
        frasi.append((f"Vuoi la tua luce come {x[0]['n']}? Città, nome e animale.", x[1]))
    frasi.append(("Cani, gatti o altri? Vota qui sotto!", {"tipo": "chiusura", "testo": "👇 Scrivi 🐶 🐱 o 🐰"}))
    did = (f"Cani {cani}, gatti {gatti}, altri animali {altri} 🐶🐱🐰 La sfida è a tre: commenta con un'emoji e vediamo chi vince!\n\n"
           "Conigli, furetti, tartarughe, gechi: si accendono tutti. Scrivi città, nome e animale (per esempio «Treviso, Luna, coniglio»).")
    st["copertina"] = {"sopra": "CANI · GATTI · ALTRI", "grande": "Sfida<br>a tre", "sotto": f"Ultimi: {ultimo[0].lower()}! Vota 🐶🐱🐰", "tema": "voto"}
    return "SFIDA A TRE", frasi, did

def benvenuti(D, rng, st):
    """Le nuove luci di oggi con i loro @: chi è nel reel viene taggato, riceve la notifica e di solito lo ricondivide."""
    oggi = ORA.date().isoformat()
    nuovi, visti = [], set()
    for a in sorted((a for a in D["animali"] if str(a.get("ts", ""))[:10] >= (ORA.date() - timedelta(days=1)).isoformat() and a["u"].lower() not in ESCLUSI),
                    key=lambda a: (a["u"].lower() not in D.get("seguono", ()), -(a.get("pt") or 0))):
        if a["u"] not in visti:
            visti.add(a["u"]); nuovi.append(a)
    if len(nuovi) < 3:
        return voto(D, rng, st)
    nuovi = nuovi[:5]
    cane, gatto = esempio(rng, D)
    frasi = [("Nuove luci accese sulla mappa!", {"tipo": "classifica", "titolo": "Benvenuti sulla mappa 🐾",
                                                "righe": [{"nome": a["n"], "valore": a["c"]} for a in nuovi]})]
    star = next((a for a in nuovi if a.get("t") in ("cane", "gatto")), None)
    if star:
        sc = scena_vera({**D, "animali": [star]}, rng, star["t"])
        if sc: frasi.append((f"Benvenuto {star['n']}, da {star['c']}!", sc[1]))
    frasi += [("Domani nel reel ci sei tu: scrivi città, nome e animale.", {"tipo": "commento", "testo": f"{rng.choice(CITTA)}, {cane['nome']}, {cane['parola']}"}),
              ("Scrivi qui sotto e accendi la tua luce!", {"tipo": "chiusura", "testo": "👇 Domani nel reel ci sei tu"})]
    did = ("Nuove luci accese sulla mappa di Zampe d'Italia 🐾 Benvenuti " + ", ".join(f"{a['n']} di {a['c']} (@{a['u']})" for a in nuovi) +
           "!\n\nVuoi esserci nel prossimo reel? Scrivi qui sotto città, nome e animale: la luce si accende col tuo @.")
    st["tag_extra"] = [a["u"] for a in nuovi]
    st["copertina"] = {"sopra": "NUOVE LUCI", "grande": "<br>".join(a["n"] for a in nuovi[:3]), "sotto": "Benvenuti sulla mappa 🐾", "tema": "benvenuti"}
    return "NUOVE LUCI", frasi, did

def attivita(D, rng, st):
    """Per le attività legate agli animali: prenotano gratis il posto sulla mappa, con il -20%. Ci dice se c'è mercato prima di vendere."""
    tot = len([a for a in D["tutti"] if a.get("k") in ("animale", "sogno")])
    top = sorted(D["per_citta"].items(), key=lambda kv: -sum(kv[1].values()))[:5]
    c0 = top[0][0] if top else "Roma"
    frasi = [("Hai un'attività per animali? Veterinario, toelettatura, negozio, pensione.", {"tipo": "mappa", "luci": luci(D), "citta": [{"nome": c0, "testo": c0, "colore": "d"}]}),
             (f"Sulla mappa ci sono già {tot} animali, ognuno con la sua città.", {"tipo": "numero", "grande": str(tot), "sotto": "proprietari di animali, città per città"}),
             ("Ecco dove si accendono di più.", {"tipo": "classifica", "titolo": "Le città più accese", "righe": [{"nome": c, "valore": luci_n(sum(v.values()))} for c, v in top]}),
             (f"Presto ogni città avrà la sua clinica, la sua toelettatura e il suo negozio. Uno solo per tipo.", {"tipo": "commento", "testo": f"🏥 Clinica veterinaria di {c0}: posto libero"}),
             ("Chi prenota adesso ha la precedenza e il venti per cento di sconto.", {"tipo": "numero", "grande": "-20%", "sotto": "per chi prenota adesso il suo posto"}),
             ("Scrivici PRENOTA in privato!", {"tipo": "chiusura", "testo": "📩 Scrivi PRENOTA in DM"})]
    did = (f"Hai un'attività per animali? 🐾 Sulla mappa di Zampe d'Italia ci sono già {tot} animali, ognuno con il suo @ e la sua città.\n\n"
           "Presto ogni comune avrà la sua clinica veterinaria, la sua toelettatura, il suo negozio per animali e la sua pensione, uno solo per tipo: "
           "chi gioca li vede vicino a casa e ti scrive con un tocco.\n\n"
           "📩 Scrivici PRENOTA in privato con il tipo di attività e il comune: ti teniamo il posto, con la precedenza e il -20% per i primi 6 mesi. Prenotare è gratis e senza impegno.")
    st["copertina"] = {"sopra": "PER LE ATTIVITÀ", "grande": "La clinica<br>del paese", "sotto": "Prenota gratis: -20% 🐾", "tema": "attivita"}
    st["senza_bonus"] = True
    return "PER LE ATTIVITÀ", frasi, did

# capoluogo e articolo di ogni regione, per il formato «buio»
REGIONI = {"Abruzzo": ("L'Aquila", "l'"), "Basilicata": ("Potenza", "la "), "Calabria": ("Catanzaro", "la "), "Campania": ("Napoli", "la "),
           "Emilia-Romagna": ("Bologna", "l'"), "Friuli-Venezia Giulia": ("Trieste", "il "), "Lazio": ("Roma", "il "), "Liguria": ("Genova", "la "),
           "Lombardia": ("Milano", "la "), "Marche": ("Ancona", "le "), "Molise": ("Campobasso", "il "), "Piemonte": ("Torino", "il "),
           "Puglia": ("Bari", "la "), "Sardegna": ("Cagliari", "la "), "Sicilia": ("Palermo", "la "), "Toscana": ("Firenze", "la "),
           "Trentino-Alto Adige": ("Trento", "il "), "Umbria": ("Perugia", "l'"), "Valle d'Aosta": ("Aosta", "la "), "Veneto": ("Venezia", "il ")}

def buio(D, rng, st):
    """Come il reel che ha reso di più («Questa è l'Italia di notte… e non c'è ancora nemmeno un cane»):
    la mappa al buio fa venire voglia di accendere. Ogni volta la regione con meno luci, senza ripetere le ultime 4."""
    conta = {r: 0 for r in REGIONI}
    for a in D["tutti"]:
        if a.get("k") != "stella" and a.get("r") in conta: conta[a["r"]] += 1
    giro = [r for r in sorted(conta, key=lambda r: (conta[r], r)) if r not in st.get("buio", [])[-4:]]
    r = giro[0]; st.setdefault("buio", []).append(r)
    cap, art = REGIONI[r]; n = conta[r]; Art = art[0].upper() + art[1:]
    cane, gatto = esempio(rng, D)
    stato = "è ancora al buio: nemmeno un cane." if n == 0 else f"è quasi al buio: {luci_n(n)} in tutta la regione."
    sono = "sono" if art == "le " else "è"
    stato = stato.replace("è ", sono + " ", 1)
    frasi = [
        ("Trova la tua città: è accesa o ancora al buio?", {"tipo": "mappa", "luci": luci(D)}),
        (f"{Art}{r} {stato}", {"tipo": "mappa", "luci": luci(D), "citta": [{"nome": cap, "testo": f"{r}: {n}", "colore": "d", "t": 0.3}], "zoom": {"comune": cap, "s": 2.0}}),
        ("Ogni commento accende una luce: città e nome.", {"tipo": "commento", "testo": f"{cap}, {cane['nome']}, {cane['parola']}"}),
        (f"Accendiamo {art}{r}? Scrivilo qui sotto!", {"tipo": "chiusura", "testo": f"🌙 Accendi {art}{r}"}),
    ]
    did = (f"Questa è l'Italia di notte 🌙 e {art}{r} {stato}\n\nOgni commento accende una luce: scrivi qui sotto città e nome "
           f"(per esempio «{cap}, {cane['nome']}, {cane['parola']}» o «{cap}, {gatto['nome']}, {gatto['parola']}») e la cuccia del tuo cane o gli occhi del tuo gatto si accendono sulla mappa col tuo @.\n\n"
           "👑 Il primo di ogni comune diventa il Fondatore.\nMappa nel link in bio.")
    st["copertina"] = {"sopra": "L'ITALIA DI NOTTE", "grande": f"{r}<br>al buio", "sotto": "Accendi la prima luce 🌙", "tema": "buio"}
    return "L'ITALIA DI NOTTE", frasi, did

def altri(D, rng, st):
    """Un reel diretto a chi ha un coniglio, una tartaruga, un pappagallo…: anche loro accendono una luce."""
    brutti = re.compile(r"(?i)cogl|cazz|merd|stronz|fig[ao]|puttan|troi|culo|minchi")  # nomi che in un reel non vanno
    veri_altri = [a for a in D["animali"] if a.get("t") == "altro" and a.get("k") == "animale" and a["u"].lower() not in ESCLUSI and not brutti.search(a["n"])]
    veri_altri.sort(key=lambda a: a["u"].lower() not in D.get("seguono", ()))  # prima chi ci segue
    an, specie = [], set()
    for a in veri_altri:
        sp = (a.get("specie") or "").split()[0]
        if sp and sp not in specie and len(an) < 6: specie.add(sp); an.append({"t": "altro", "razza": sp, "nome": f"{a['n']}"[:14], "seme": rng.randint(1, 999), "u": a["u"]})
    for sp, nome in [("coniglio", "Coniglio"), ("tartaruga", "Tartaruga"), ("pappagallo", "Pappagallo"), ("criceto", "Criceto"), ("furetto", "Furetto"), ("geco", "Geco")]:
        if len(an) >= 4: break
        if sp not in specie: specie.add(sp); an.append({"t": "altro", "razza": sp, "nome": nome, "seme": rng.randint(1, 999)})
    na, citta = D["altri"], rng.choice(CITTA)
    nome = rng.choice(["Ugo", "Briciola", "Nocciola", "Pepe", "Kiwi", "Tito"])
    frasi = [
        ("Non solo cani e gatti.", {"tipo": "vetrina", "animali": [{k: v for k, v in x.items() if k != "u"} for x in an]}),
        (f"Sulla mappa ci sono già {na} altri animali: conigli, tartarughe, pappagalli.", {"tipo": "numero", "grande": str(na), "sotto": "altri animali già accesi 🐰🐢🦜"}),
        ("Hai un coniglio, un criceto o una tartaruga? Scrivi città, nome e animale.", {"tipo": "commento", "testo": f"{citta}, {nome}, coniglio"}),
        (("Ora la sfida è a tre: cani, gatti e altri animali!" if na >= SOGLIA_ALTRI else f"Ancora {SOGLIA_ALTRI - na} e anche loro entrano nella sfida!"),
         {"tipo": "numero", "grande": "3", "sotto": "squadre: cani, gatti e altri animali 🐰"}),
        ("Scrivilo qui sotto e accendi la sua luce!", {"tipo": "chiusura", "testo": "🐰 Accendi il tuo animale qui sotto"}),
    ]
    st["tag_extra"] = [x["u"] for x in an if x.get("u")]
    did = (f"Non solo cani e gatti 🐰🐢🦜 Sulla mappa di Zampe d'Italia ci sono già {na} altri animali: conigli, tartarughe, pappagalli, criceti, furetti.\n\n"
           f"Hai un animale speciale? Scrivi qui sotto città, nome e animale (per esempio «{citta}, {nome}, coniglio»): si accende la sua luce sulla mappa col tuo @. "
           "E la sfida ora è a tre: cani contro gatti contro altri animali!")
    st["hashtag"] = "#conigli #tartarughe #pappagalli #criceti #furetti #animalidomestici "
    st["copertina"] = {"sopra": "NON SOLO CANI E GATTI", "grande": "Hai un<br>coniglio?", "sotto": "Anche lui accende una luce 🐰", "tema": "benvenuti"}
    return "CANI vs GATTI vs ALTRI", frasi, did

def derby(D, rng, st):
    """Il Derby della settimana (motore/derby.py): due province rivali, vince chi accende più luci nuove entro domenica alle 21.
    Il campanilismo fa taggare gli amici della propria città: è il reel delle condivisioni."""
    import derby as DB
    R = DB.riassunto(D["tutti"], ORA)
    d = R["ora"]; a, b, na, nb = d["a"], d["b"], d["na"], d["nb"]
    fine = datetime.fromisoformat(d["fine"]); giorni = (fine.date() - ORA.date()).days
    quando = "stasera alle 21" if giorni == 0 else "domani sera" if giorni == 1 else "domenica alle 21"
    cane, gatto = esempio(rng, D)
    frasi = []
    ult = R["albo"][-1] if R["albo"] else None
    if ult and (ORA - datetime.fromisoformat(ult["fine"])).days < 2:  # il derby appena finito apre il reel nuovo
        if ult["vince"]:
            perde, pv, pp = (ult["b"], ult["na"], ult["nb"]) if ult["vince"] == ult["a"] else (ult["a"], ult["nb"], ult["na"])
            frasi.append((f"{ult['vince']} ha vinto il derby contro {perde}, {pv} a {pp}!", {"tipo": "duello", "sinistra": {"titolo": ult["a"], "valore": str(ult["na"])}, "destra": {"titolo": ult["b"], "valore": str(ult["nb"])}}))
        else:
            frasi.append((f"{ult['a']} e {ult['b']}: pareggio, {ult['na']} a {ult['nb']}!", {"tipo": "duello", "sinistra": {"titolo": ult["a"], "valore": str(ult["na"])}, "destra": {"titolo": ult["b"], "valore": str(ult["nb"])}}))
        frasi.append((f"Nuovo derby: {a} contro {b}!", {"tipo": "mappa", "luci": luci(D), "citta": [{"nome": a, "testo": a, "colore": "d", "t": 0.3}, {"nome": b, "testo": b, "colore": "c", "t": 0.8}]}))
    else:
        if na == nb:
            stato = f"Derby {a} contro {b}: {na} a {nb}, tutto aperto!" if na else f"Parte il derby: {a} contro {b}!"
        else:
            avanti, dietro = (a, b) if na > nb else (b, a)
            stato = f"Derby {a} contro {b}: {max(na, nb)} a {min(na, nb)}. {dietro}, ci sei?"
        frasi.append((stato, {"tipo": "duello", "sinistra": {"titolo": a, "valore": luci_n(na)}, "destra": {"titolo": b, "valore": luci_n(nb)}}))
        frasi.append(("Vale tutta la provincia: ogni animale è una luce.",
                      {"tipo": "mappa", "luci": luci(D), "citta": [{"nome": a, "testo": f"{a} · {na}", "colore": "d", "t": 0.3}, {"nome": b, "testo": f"{b} · {nb}", "colore": "c", "t": 0.8}]}))
    # niente Thor nei reel (Alberto, 30/10): la pagina va avanti senza di lui
    frasi += [
        (f"Scrivi città e nome: {a}, {cane['nome']}, {cane['parola']}.", {"tipo": "commento", "testo": f"{a}, {cane['nome']}, {cane['parola']}"}),
        (f"E tagga un amico della tua città: si chiude {quando}.", {"tipo": "numero", "grande": f"+{DB.PREMIO}", "sotto": f"punti a chi accende la provincia che vince il derby 🏆"}),
        (f"{a} o {b}? Scrivi la tua città!", {"tipo": "chiusura", "testo": f"⚔️ {a} o {b}? Scrivilo qui sotto"}),
    ]
    # nel reel i primi che hanno acceso ciascuna città: ricevono la notifica e chiamano gli amici
    per = DB.conta(D["tutti"], {"inizio": datetime.fromisoformat(d["inizio"]), "fine": fine, "a": (a, d["pa"]), "b": (b, d["pb"])})
    st["tag_extra"] = [x["u"] for p in (d["pa"], d["pb"]) for x in per[p][:3]]
    did = (f"⚔️ Il Derby della settimana: {a} contro {b}! " + (f"Ora siamo {na} a {nb}." if na + nb else "Si parte da 0 a 0.") + "\n\n"
           f"Vale tutta la provincia: scrivi qui sotto città e nome del tuo animale (per esempio «{a}, {cane['nome']}, {cane['parola']}» o «{b}, {gatto['nome']}, {gatto['parola']}») "
           f"e la sua luce si accende per la tua città. Si chiude {quando}: chi ha acceso la provincia che vince prende +{DB.PREMIO} punti 🏆\n\n"
           f"👥 Tagga un amico di {a} o di {b}: ogni amico che commenta è una luce in più.")
    st["hashtag"] = "#derby #cani #gatti #animalidomestici #italia "
    st["copertina"] = {"sopra": "⚔️ IL DERBY", "grande": f"{a}<br><i>vs</i><br>{b}", "sotto": f"{na} – {nb} · chi si accende di più? ⚔️", "tema": "duello"}
    return "IL DERBY", frasi, did

def _ts(a):
    try: return datetime.strptime(str(a.get("ts", "")), "%Y-%m-%dT%H:%M:%S%z")
    except ValueError: return None

def scena_di(a, comune=None):
    return {"tipo": "gatto" if a.get("t") == "gatto" else "cuccia", "nome": a["n"], "razza": a.get("razza_testo") or a.get("razza") or ("europeo" if a.get("t") == "gatto" else "meticcio"),
            "seme": abs(hash(a.get("id", a["u"] + a["n"]))) % 997 + 1, "utente": a["u"], "comune": comune or a["c"]}

LIVELLI = [(30, "giardino"), (50, "villa"), (70, "castello")]  # come in docs/app.js: più punti, più la cuccia cresce

def gara(D, rng, st):
    """Come i reel che rendono di più nelle pagine simili: persone vere e gare vere, con un numero grande in apertura.
    «A Livorno Chicco ha battuto Kira di 6 secondi» + chi è in testa ai punti. I nomi e i secondi vengono dai dati."""
    an = [a for a in D["animali"] if a.get("k") == "animale" and _ts(a) and a["u"].lower() not in ESCLUSI]
    tot = len([a for a in D["tutti"] if a.get("k") != "stella"])
    nc = len({a["c"] for a in D["tutti"] if a.get("k") != "stella"})
    g = (ORA.date() - LANCIO).days + 1
    cane, gatto = esempio(rng, D)
    frasi = [(f"La tua città è in gara? {tot} animali accesi in {nc} città.", {"tipo": "numero", "grande": str(tot), "sotto": f"animali accesi in {g} giorni · {nc} città 🐾"})]
    # la gara per diventare Fondatore più tirata, senza ripetere le ultime 10
    per = {}
    for a in sorted(an, key=_ts): per.setdefault(a["c"], []).append(a)
    gare = []
    for c, l in per.items():
        sec = next((l[i] for i in range(1, len(l)) if l[i]["u"] != l[0]["u"]), None)
        if sec and c not in st.get("gare", [])[-10:]:
            gare.append(((_ts(sec) - _ts(l[0])).total_seconds(), c, l[0], sec))
    gare = [x for x in sorted(gare, key=lambda x: x[0]) if x[0] <= 900]
    tag = []
    if gare:
        s, c, p, q = gare[0]; st.setdefault("gare", []).append(c)
        quanto = f"{int(s)} {'secondo' if int(s) == 1 else 'secondi'}" if s < 120 else f"{round(s / 60)} minuti"
        # la gara vera apre il reel, come «Ha fondato Firenze per 31 secondi» (198.000 views in una pagina simile): niente statistica in testa
        frasi[0] = (f"{p['n']} ha fondato {c} per {quanto}!", {**scena_di(p, f"Fondatore di {c} 👑")})
        frasi.insert(1, (f"Secondo posto per {q['n']}, per un soffio.", {**scena_di(q, f"secondo a {c}")}))
        tag += [p["u"], q["u"]]
        n, unita = quanto.split(" ", 1)
        st["copertina"] = {"sopra": f"HA FONDATO {c.upper()}", "grande": f"per {n}<br>{unita}", "sotto": f"{p['n']} è il Fondatore 👑", "domanda": "Nella tua città chi arriva primo? 👇", "tema": "fondatore", "citta": c}
    top = sorted(an, key=lambda a: -a.get("pt", 0))[:3]
    if top and top[0].get("pt"):
        cast = sum(1 for a in an if a.get("pt", 0) >= LIVELLI[-1][0])
        frasi.append(((f"Solo {cast} animali hanno il castello. " if 1 < cast < 30 else "") + f"In testa c'è {top[0]['n']}, di {top[0]['c']}, con {top[0]['pt']} punti.",
                      {"tipo": "classifica", "titolo": "In testa 🏆", "righe": [{"nome": f"{a['n']} · @{a['u']}", "valore": f"{a.get('pt', 0)} pt"} for a in top], "utente": top[0]["u"]}))
        tag += [a["u"] for a in top]
    frasi += [("E la tua città? Scrivi città e nome.", {"tipo": "commento", "testo": f"{rng.choice(CITTA)}, {cane['nome']}, {cane['parola']}"}),
              ("Arriva primo nel tuo comune: scrivilo qui sotto!", {"tipo": "chiusura", "testo": "👑 Arriva primo nella tua città"})]
    st["tag_extra"] = list(dict.fromkeys(tag))
    did = f"In {g} giorni sulla mappa di Zampe d'Italia si sono accesi {tot} animali, in {nc} città 🐾\n\n"
    if gare:
        did += f"⏱️ A {c} @{p['u']} ({p['n']}) ha commentato {quanto} prima di @{q['u']} ({q['n']}): Fondatore per sempre 👑\n"
    if top and top[0].get("pt"):
        did += "🏰 Più punti fai, più la cuccia cresce: 🌸 giardino a 30 punti, 🏡 villa a 50, 🏰 castello a 70\n"
        did += "🏆 In testa: " + ", ".join(f"@{a['u']} ({a['c']}) {a.get('pt', 0)} punti" for a in top) + "\n"
    did += (f"\nScrivi qui sotto città e nome del tuo animale (per esempio «{rng.choice(CITTA)}, {gatto['nome']}, {gatto['parola']}»): si accende sulla mappa col tuo @. "
            "Chi arriva primo nel suo comune diventa il Fondatore, prima che qualcuno arrivi prima di te 👀")
    st.setdefault("copertina", {"sopra": f"{tot} ANIMALI", "grande": f"{g} giorni", "sotto": "Chi arriva primo nella tua città? 👑", "tema": "fondatore"})
    return "LA GARA", frasi, did

def negozio(D, rng, st):
    """Il reel del negozio: accessori da 1 euro, per sempre sulla mappa, e la Sfilata del più bello d'Italia ogni domenica."""
    J = carica(ROOT / "docs/data/animali.json", {})
    top = [next((a for a in D["animali"] if a.get("id") == i), None) for i, _ in J.get("sfilata", [])][:3]
    top = [a for a in top if a and a["u"].lower() not in ESCLUSI]
    cane, gatto = esempio(rng, D)
    frasi = [("Da oggi puoi regalare un accessorio al tuo animale sulla mappa.", {"tipo": "numero", "grande": "👑", "sotto": "corona · fiocco · collare d'oro · fuochi d'artificio"}),
             ("Si parte da 1 euro, ed è per sempre.", {"tipo": "numero", "grande": "1 €", "sotto": "🦴 1 € · 🎀 1,49 · 📿 1,99 · 👑 2,99 · 🎆 3,99"})]
    if top:
        frasi.append((f"In testa alla Sfilata c'è {top[0]['n']}, di {top[0]['c']}.", {"tipo": "classifica", "titolo": "La Sfilata 🏆", "righe": [{"nome": f"{a['n']} · @{a['u']}", "valore": f"{len(a.get('acc', []))} accessori"} for a in top], "utente": top[0]["u"]}))
        st["tag_extra"] = [a["u"] for a in top]
    frasi += [("Ogni domenica il più accessoriato diventa il più bello d'Italia.", {"tipo": "numero", "grande": "🏆", "sotto": "il più bello d'Italia: piedistallo d'oro e la puntata delle 21"}),
              ("Non sei ancora sulla mappa? Scrivi città e nome.", {"tipo": "commento", "testo": f"{rng.choice(CITTA)}, {cane['nome']}, {cane['parola']}"}),
              ("Il negozio è nel link in bio!", {"tipo": "chiusura", "testo": "🛍️ Negozio nel link in bio"})]
    did = ("👑 Da oggi sulla mappa di Zampe d'Italia puoi regalare un accessorio al tuo animale, per sempre: 🦴 osso d'oro 1 €, 🎀 fiocco 1,49 €, 📿 collare d'oro 1,99 €, 👑 corona 2,99 €, 🎆 fuochi d'artificio 3,99 €.\n\n"
           "Ogni regalo finisce nella nostra storia 🎉 e ogni domenica alle 21 il più accessoriato diventa 🏆 Il più bello d'Italia.\n\n"
           "🛍️ Negozio su zampeditalia.it (link in bio) → «Il mio» → cerca il tuo @.\n\n"
           f"Non sei ancora sulla mappa? Scrivi qui sotto città e nome (per esempio «{rng.choice(CITTA)}, {gatto['nome']}, {gatto['parola']}»).")
    st["copertina"] = {"sopra": "🛍️ IL NEGOZIO", "grande": "Da 1 €", "sotto": "Il più bello d'Italia? 🏆", "tema": "attivita"}
    return "IL NEGOZIO", frasi, did

def presidente(D, rng, st):
    """Il Presidente di regione (commenti.py): chi ha più accessori nella sua regione. Il reel mostra chi c'è e quante regioni sono libere."""
    pres = sorted([a for a in D["animali"] if a.get("pres") and a["u"].lower() not in ESCLUSI], key=lambda a: (-len(a.get("acc", [])), -a.get("pt", 0)))
    if not pres: return negozio(D, rng, st)
    NOMI = {"osso": "l'osso d'oro", "fiocco": "il fiocco", "collare": "il collare d'oro", "corona": "la corona", "fuochi": "i fuochi d'artificio", "cappello": "il cappello di Babbo Natale", "sciarpa": "la sciarpa di Natale", "albero": "l'alberello di Natale"}  # come motore/negozio.py
    p, libere = pres[0], 20 - len(pres)
    cosa = " e ".join(NOMI[k] for k in p.get("acc", []) if k in NOMI) or "un accessorio"
    razza = p.get("razza_testo") or ("gatto" if p.get("t") == "gatto" else "cane")
    cane, gatto = esempio(rng, D)
    # scarsità in apertura: le regioni ancora libere, con 1 euro il titolo è tuo (gli acquisti fanno i Presidenti)
    frasi = [(f"{libere} regioni senza Presidente. La tua è libera?", {"tipo": "numero", "grande": str(libere), "sotto": "regioni senza Presidente: con 1 € il titolo è tuo 👑"}),
             (f"È {p['n']}, {razza} di {p['c']}: con {cosa} è {p['pres']}.", scena_di(p, f"{p['pres']} 🇮🇹"))]
    if len(pres) > 1:
        frasi.append(("Ecco gli altri Presidenti.", {"tipo": "classifica", "titolo": "I Presidenti 🇮🇹", "righe": [{"nome": f"{a['n']} · @{a['u']}", "valore": a["r"]} for a in pres[:5]], "utente": p["u"]}))
    frasi += [(f"{'Altre' if len(pres) == 1 else 'Ancora'} {libere} regioni non hanno un Presidente.", {"tipo": "numero", "grande": str(libere), "sotto": "regioni senza Presidente 👀"}),
              ("Chi ha più accessori nella sua regione diventa Presidente. Si parte da 1 euro.", {"tipo": "numero", "grande": "1 €", "sotto": "🦴 1 € · 🎀 1,49 · 📿 1,99 · 👑 2,99 · 🎆 3,99"}),
              ("E se qualcuno ti supera, la fascia passa subito a lui!", {"tipo": "numero", "grande": "⚡", "sotto": "chi ti supera ti toglie la fascia"}),
              ("Non sei ancora sulla mappa? Scrivi città e nome.", {"tipo": "commento", "testo": f"{rng.choice(CITTA)}, {cane['nome']}, {cane['parola']}"}),
              ("Il negozio è nel link in bio!", {"tipo": "chiusura", "testo": "🇮🇹 Diventa Presidente: link in bio"})]
    st["tag_extra"] = [a["u"] for a in pres[:5]]
    did = (f"🇮🇹 {'Abbiamo il primo Presidente di regione' if len(pres) == 1 else 'I Presidenti di regione di Zampe d’Italia'}: {p['n']} di @{p['u']}, {razza} di {p['c']}, con {cosa} è {p['pres']}!\n\n"
           + ("".join(f"🇮🇹 {a['n']} di @{a['u']}: {a['pres']}\n" for a in pres[1:5]) + "\n" if len(pres) > 1 else "")
           + f"{'Altre' if len(pres) == 1 else 'Ancora'} {libere} regioni non hanno un Presidente 👀 Chi ha più accessori nella sua regione prende la fascia tricolore sulla mappa e nel paese 3D, "
           "e se qualcuno lo supera la fascia passa subito a lui ⚡\n\n"
           "🛍️ Accessori da 1 €: zampeditalia.it (link in bio) → «Il mio» → cerca il tuo @.\n\n"
           f"Non sei ancora sulla mappa? Scrivi qui sotto città e nome (per esempio «{rng.choice(CITTA)}, {gatto['nome']}, {gatto['parola']}»).")
    st["copertina"] = {"sopra": "🇮🇹 PRESIDENTE DI REGIONE", "grande": f"{libere}<br>libere", "sotto": "Con 1 € il titolo è del tuo animale", "domanda": "La tua regione è libera? 👇", "tema": "attivita"}
    return "IL PRESIDENTE", frasi, did

def nomi(D, rng, st):
    """I nomi più diffusi sulla mappa: una storia che hanno solo i nostri dati (gli animali veri hanno un nome).
    Chi guarda controlla se c'è il nome del suo e lo scrive nei commenti."""
    conta = lambda t: Counter(a["n"].strip().title() for a in D["animali"] if a.get("k") == "animale" and a.get("t", "cane") == t).most_common(5)
    cani, gatti = conta("cane"), conta("gatto")
    if len(cani) < 3 or len(gatti) < 1: return sfida(D, rng, st)
    (n1, c1), (n2, _), (n3, _) = cani[:3]
    cane, gatto = esempio(rng, D)
    frasi = [
        (f"Il tuo cane si chiama {n1}? Non è l'unico.", {"tipo": "numero", "grande": n1, "sotto": f"il nome più diffuso: {c1} cani in Italia 🐶"}),
        (f"Dopo {n1} vengono {n2} e {n3}.", {"tipo": "classifica", "titolo": "I nomi dei cani 🐶", "righe": [{"nome": n, "valore": f"{c} cani"} for n, c in cani]}),
        (f"Tra i gatti vince {gatti[0][0]}.", {"tipo": "classifica", "titolo": "I nomi dei gatti 🐱", "righe": [{"nome": n, "valore": f"{c} gatti"} for n, c in gatti]}),
        ("Il tuo come si chiama? Scrivilo qui sotto.", {"tipo": "commento", "testo": f"{rng.choice(CITTA)}, {cane['nome']}, {cane['parola']}"}),
        ("Il nome del tuo entra in classifica!", {"tipo": "chiusura", "testo": "👇 Scrivi città e nome"}),
    ]
    did = (f"Il nome più diffuso per un cane sulla mappa d'Italia è {n1} ({c1}), poi {n2} e {n3}. Tra i gatti vince {gatti[0][0]} 🐶🐱\n\n"
           "Il tuo come si chiama? Scrivi qui sotto città e nome: si accende sulla mappa col tuo @ e il suo nome entra in classifica.")
    st["copertina"] = {"sopra": "IL NOME PIÙ DIFFUSO", "grande": n1, "sotto": f"{c1} cani in Italia si chiamano così", "domanda": "Il tuo come si chiama? 👇", "tema": "voto"}
    return "I NOMI D'ITALIA", frasi, did

CAPOLUOGHI = [("Veneto", "Venezia"), ("Piemonte", "Torino"), ("Lazio", "Roma"), ("Campania", "Napoli"), ("Puglia", "Bari"), ("Sicilia", "Palermo"), ("Sardegna", "Cagliari"), ("Lombardia", "Milano"), ("Toscana", "Firenze")]

def razze(D, rng, st):
    """La razza preferita di ogni regione (meticci a parte) e il meticcio re d'Italia: dati che hanno solo gli animali veri.
    Divide quanto basta («da noi vince un'altra razza!») per far commentare."""
    nome = {r[0]: r[1].lower() for r in D["razze"]["cani"]}
    cani = [a for a in D["animali"] if a.get("k") == "animale" and a.get("t", "cane") == "cane"]
    if len(cani) < 50: return sfida(D, rng, st)
    per = {}
    for a in cani:
        if a.get("razza") and a["razza"] != "meticcio": per.setdefault(a.get("r"), Counter())[a["razza"]] += 1
    cand = [(r, c, per[r].most_common(1)[0][0]) for r, c in CAPOLUOGHI if per.get(r) and per[r].most_common(1)[0][1] >= 3]
    if len(cand) < 3: return sfida(D, rng, st)
    scelte = [cand[0], cand[len(cand) // 2], cand[-1]]  # nord, centro, sud o isole
    pct = round(100 * sum(1 for a in cani if a.get("razza") == "meticcio") / len(cani))
    cane, _ = esempio(rng, D)
    frasi = [
        ("Ogni regione ha la sua razza. La tua?", {"tipo": "mappa", "luci": luci(D), "citta": [{"nome": c, "testo": nome.get(k, k).capitalize(), "colore": "d", "t": 0.3 + 0.35 * i} for i, (_, c, k) in enumerate(scelte)]}),
        (f"In {scelte[0][0]} vince il {nome.get(scelte[0][2], scelte[0][2])}, in {scelte[-1][0]} il {nome.get(scelte[-1][2], scelte[-1][2])}.", {"tipo": "numero", "grande": nome.get(scelte[0][2], scelte[0][2]).capitalize(), "sotto": f"la razza preferita in {scelte[0][0]} 🐶"}),
        (f"Ma il re è il meticcio: {pct} su cento.", {"tipo": "numero", "grande": f"{pct}%", "sotto": "dei cani sulla mappa è meticcio ❤️"}),
        ("E da te? Scrivi la razza del tuo.", {"tipo": "commento", "testo": f"{scelte[1][1]}, {cane['nome']}, {cane['parola']}"}),
        ("Scrivilo qui sotto!", {"tipo": "chiusura", "testo": "👇 Scrivi città e nome"}),
    ]
    did = (f"La razza preferita di ogni regione sulla mappa di Zampe d'Italia: " + ", ".join(f"{r} {nome.get(k, k)}" for r, _, k in scelte) +
           f". E il re d'Italia è il meticcio: {pct} cani su cento ❤️\n\nNella tua regione vince un'altra razza? Scrivi qui sotto città e nome del tuo: si accende sulla mappa col tuo @.")
    st["copertina"] = {"sopra": "LA RAZZA DI OGNI REGIONE", "grande": f"{pct}%", "sotto": "dei cani d'Italia è meticcio", "domanda": "E nella tua regione? 👇", "tema": "vetrina"}
    return "LE RAZZE D'ITALIA", frasi, did

def missione(D, rng, st):
    """La missione di tutti: il paese virtuale con più animali d'Italia, poi Italia contro Mondo.
    Tono da comunità («una famiglia», «insieme»): chi commenta non gioca con una pagina, costruisce qualcosa con gli altri."""
    tot = len(luci(D)); nc = len({a["c"] for a in D["tutti"] if a.get("k") != "stella"})
    cane, _ = esempio(rng, D)
    c = rng.choice(CITTA)
    frasi = [
        ("Stiamo costruendo il paese virtuale con più animali d'Italia.", {"tipo": "mappa", "luci": luci(D)}),
        (f"Siamo già {tot}, in {nc} città.", {"tipo": "numero", "grande": str(tot), "sotto": f"animali veri in {nc} città: una sola famiglia 🐾"}),
        ("Il traguardo: diecimila.", {"tipo": "numero", "grande": "10.000", "sotto": "animali d'Italia, il paese più grande, fatto da voi"}),
        ("Poi sfidiamo il mondo: Italia contro Mondo!", {"tipo": "duello", "sinistra": {"titolo": "Italia", "valore": f"{tot} animali"}, "destra": {"titolo": "Mondo", "valore": "presto 🌍"}}),
        ("Manca il tuo: scrivi città e nome.", {"tipo": "commento", "testo": f"{c}, {cane['nome']}, {cane['parola']}"}),
        ("Entra nella famiglia!", {"tipo": "chiusura", "testo": "🐾 Entra nella famiglia: scrivi la tua città"}),
    ]
    did = (f"🇮🇹 Stiamo costruendo insieme il paese virtuale con più animali d'Italia: siamo già {tot}, in {nc} città.\n\n"
           "Non è il gioco di una pagina: è la casa di tutti i nostri animali, e ogni commento è un mattone. "
           "Il traguardo è 10.000. Quando ci arriviamo, apriamo la sfida più grande: 🇮🇹 Italia contro Mondo 🌍\n\n"
           f"👇 Manca il tuo: scrivi qui sotto città e nome (per esempio «{c}, {cane['nome']}, {cane['parola']}») e tagga chi deve esserci con te.")
    st["copertina"] = {"sopra": "🇮🇹 LA NOSTRA MISSIONE", "grande": f"{tot}<br><i>/</i><br>10.000", "sotto": "animali d'Italia, una sola famiglia", "domanda": "Manca il tuo? 👇", "tema": "duello"}
    return "LA MISSIONE", frasi, did

def star(D, rng, st):
    """La star di oggi: la foto vera di un animale, mandata in privato da chi lo ha e col suo SÌ (messaggi.py → stato «ugc»).
    Niente disegni: è il reel meno «IA» che abbiamo. Senza foto nuove, esce la gara."""
    fatte = set(st.get("star_fatte", []))
    ugc = [x for x in carica(ROOT / "motore/stato.json", {}).get("ugc", []) if x["f"].endswith(".jpg") and x["f"] not in fatte and (ROOT / "docs/media/ugc" / x["f"]).exists()
           and x["u"].lower() not in ESCLUSI]
    if not ugc: return fondatore(D, rng, st)  # 2/11: il fondatore rende più della gara (2.700 views medie contro 2.000)
    x = ugc[0]; st["star_fatte"] = (st.get("star_fatte", []) + [x["f"]])[-500:]
    a = next((y for y in D["animali"] if y["u"].lower() == x["u"].lower() and y.get("k") == "animale"), None)
    nome, citta = (a["n"], a["c"]) if a else ("la star", None)
    resto = len(ugc) - 1
    frasi = [
        (f"La star di oggi è {nome}{', da ' + citta if citta else ''}!", {"tipo": "foto", "file": x["f"], "nome": nome, "utente": x["u"], "comune": citta}),
        ("Una foto vera, mandata da chi lo ama.", {"tipo": "foto", "file": x["f"], "nome": nome, "utente": x["u"], "comune": citta}),
        ("Vuoi che domani tocchi al tuo?", {"tipo": "numero", "grande": "📸", "sotto": "mandaci in privato la foto del tuo animale"}),
        ("Mandaci la sua foto in privato!", {"tipo": "chiusura", "testo": "📸 Mandaci la foto del tuo in DM"}),
    ]
    did = (f"⭐ La star di oggi è {nome}" + (f" di {citta}" if citta else "") + f", di @{x['u']}! 😍\n\n"
           "📸 Vuoi che domani tocchi al tuo? Mandaci in privato una foto del tuo animale: ogni giorno uno diventa la star del reel, col tuo @."
           + (f" (Ne abbiamo già {resto} in coda!)" if resto > 2 else "") + "\n\n👇 E scrivi qui sotto città e nome: si accende anche sulla mappa d'Italia.")
    st["tag_extra"] = [x["u"]]
    st["copertina"] = {"sopra": "⭐ LA STAR DI OGGI", "grande": nome, "sotto": citta or "foto vera, mandata in DM", "domanda": "Domani tocca al tuo? 📸", "tema": "fondatore"}
    return "LA STAR", frasi, did

def neopresidente(D, rng, st):
    """Festa per il Presidente di regione appena eletto (l'ultimo in st["presidente_festa"] o, se manca, il più recente):
    il suo animale in primo piano col nome del padrone, l'accessorio che gli ha dato il titolo e le regioni ancora libere.
    Chi è festeggiato lo condivide; chi guarda vede che con 1 euro il titolo può essere suo."""
    J = carica(ROOT / "docs/data/animali.json", {})
    pres = J.get("presidenti", {})
    if not pres: return presidente(D, rng, st)
    r = st.pop("presidente_festa", None) or list(pres)[-1]
    a = next((x for x in D["tutti"] if x.get("id") == pres.get(r)), None)
    if not a: return presidente(D, rng, st)
    nomi_acc = {"osso": "l'osso d'oro", "fiocco": "il fiocco", "collare": "il collare d'oro", "corona": "la corona", "fuochi": "i fuochi d'artificio", "cappello": "il cappello di Babbo Natale", "sciarpa": "la sciarpa di Natale", "albero": "l'alberello di Natale"}
    acc = nomi_acc.get((a.get("acc") or ["osso"])[-1], "un accessorio")
    libere = 20 - len(pres)
    tipo = "gatto" if a.get("t") == "gatto" else "cuccia"
    frasi = [
        (f"{a['n']} è {a['pres']}!", {"tipo": tipo, "nome": a["n"], "razza": a.get("razza_testo") or a.get("razza") or "meticcio",
                                     "seme": abs(hash(a["id"])) % 997 + 1, "utente": a["u"], "comune": a["pres"] + " 🇮🇹"}),
        (f"Le è bastato {acc}, da {a['c']}.", {"tipo": "numero", "grande": "👑", "sotto": f"{acc} e la fascia tricolore sulla mappa"}),
        (f"Ancora {libere} regioni senza Presidente. La tua?", {"tipo": "numero", "grande": str(libere), "sotto": "regioni senza Presidente: con 1 € il titolo è tuo"}),
        ("Il negozio è nel link in bio!", {"tipo": "chiusura", "testo": "👑 Diventa Presidente della tua regione"}),
    ]
    did = (f"🇮🇹 {a['n']} di @{a['u']} è la nuova {a['pres']}! Le è bastato {acc} 👑\n\n"
           f"Ancora {libere} regioni non hanno un Presidente: chi ha più accessori nella sua regione prende la fascia tricolore sulla mappa, e se qualcuno lo supera il titolo passa a lui ⚡\n\n"
           "🛍️ Accessori da 1 €: zampeditalia.it (link in bio) → «Il mio» → cerca il tuo @.\n"
           "👇 Non sei ancora sulla mappa? Scrivi qui sotto città e nome del tuo animale.")
    st["copertina"] = {"sopra": "🇮🇹 NUOVA PRESIDENTE", "grande": a["n"], "sotto": a["pres"] + " 👑", "domanda": "E nella tua regione? 👇", "tema": "attivita"}
    st["tag_extra"] = [a["u"]]
    return "PRESIDENTE", frasi, did

def sfida(D, rng, st):
    """Rifà la struttura del lancio (26.910 views, 4.408 commenti): una rivalità che capiscono tutti, cosa scrivere
    mostrato come un commento, il premio subito (la tua cuccia col tuo nome), il posto da Fondatore ancora libero,
    e la stessa domanda alla fine così il reel si riguarda. Cambia la squadra che insegue, per non ripetersi."""
    cani, gatti = D["cani"], D["gatti"]
    dietro = "gatti" if gatti < cani else "cani"
    cane, gatto = esempio(rng, D)
    ex = gatto if dietro == "gatti" else cane
    top = sorted(D["per_citta"].items(), key=lambda x: -sum(x[1].values()))[:6]
    a, b = [c for c, _ in rng.sample(top, 2)] if len(top) >= 2 else ("Milano", "Napoli")
    liberi = max(0, 7896 - len(D["per_citta"]))  # comuni italiani senza ancora un animale
    frasi = [
        (f"Cani contro Gatti: i {dietro} stanno perdendo.", {"tipo": "duello", "sinistra": {"titolo": "Cani", "valore": str(cani)}, "destra": {"titolo": "Gatti", "valore": str(gatti)}}),
        ("Quale città li salva?", {"tipo": "mappa", "luci": luci(D), "citta": [{"nome": a, "testo": a + "?", "colore": "d", "t": 0.3}, {"nome": b, "testo": b + "?", "colore": "c", "t": 0.7}]}),
        ("Scrivi città e nome.", {"tipo": "commento", "testo": f"{a}, {ex['nome']}, {ex['parola']}"}),
        ("E si accende col suo nome.", {"tipo": "gatto" if dietro == "gatti" else "cuccia", "nome": ex["nome"], "razza": ex["razza"], "seme": ex["seme"]}),
        ("Il primo del tuo comune diventa Fondatore.", {"tipo": "numero", "grande": str(liberi), "sotto": "comuni ancora spenti: il primo diventa Fondatore 👑"}),
        ("Allora: cani o gatti? Scrivi la tua città!", {"tipo": "chiusura", "testo": "👇 Scrivi città e nome"}),
    ]
    did = (f"Cani contro Gatti: {cani} a {gatti}. I {dietro} stanno perdendo: quale città li salva? 🐶🐱\n\n"
           f"Scrivi qui sotto città e nome del tuo animale (per esempio «{a}, {ex['nome']}, {ex['parola']}»): si accende sulla mappa col tuo @.")
    st["copertina"] = {"sopra": "CANI vs GATTI", "grande": f"{cani}<br><i>vs</i><br>{gatti}", "sotto": f"I {dietro} stanno perdendo", "domanda": "La tua città li salva? 👇", "tema": "duello"}
    return "CANI vs GATTI", frasi, did

def fuochi(D, rng, st):
    """Reel che chiede di seguire (Alberto, 3/11: «un reel che spinga i follow»): un traguardo di tutti, vicino e visibile
    (a 2.000 follower i fuochi d'artificio su tutta la mappa), il premio subito per chi segue (SEGUO = punti al suo animale)
    e un amico da taggare. Qui la richiesta di seguire è il contenuto, quindi sta anche nella fascia in basso."""
    fw = D.get("follower") or {}
    n = fw.get("n") or 0
    manca = max(1, 2000 - n)
    tot = len(luci(D))
    frasi = [
        (f"Mancano {manca} follower ai fuochi d'artificio su tutta l'Italia!", {"tipo": "numero", "grande": str(manca), "sotto": "follower ai fuochi d'artificio 🎆"}),
        (f"A 2.000 si accende la festa sopra tutti i {tot} animali della mappa.", {"tipo": "mappa", "luci": luci(D)}),
        (f"Seguici e scrivi SEGUO: {PS_P} al tuo animale.", {"tipo": "commento", "testo": "SEGUO"}),
        ("Tagga un amico: ci arriviamo insieme!", {"tipo": "chiusura", "testo": "➕ Segui e tagga un amico 👇"}),
    ]
    did = (f"🎆 Mancano {manca} follower ai fuochi d'artificio su tutta la mappa d'Italia!\n\n"
           f"Quando arriviamo a 2.000 si accende la festa sopra tutti i {tot} cani e gatti della mappa.\n"
           f"➕ Seguici e scrivi SEGUO qui sotto: {PS} punti al tuo animale.\n👥 Tagga un amico che ha un cane o un gatto: ci arriviamo insieme!")
    st["copertina"] = {"sopra": "MANCANO", "grande": str(manca), "sotto": "follower ai fuochi d'artificio 🎆", "domanda": "Ci aiuti? ➕👇", "tema": "duello"}
    st["banner_reel"] = f"➕ Seguici e scrivi SEGUO: {PS} punti 👇"
    st["senza_bonus"] = True  # la didascalia ha già la sua richiesta: niente altre righe in coda
    return "🎆 VERSO I 2.000", frasi, did

CORONA = datetime(2026, 11, 6, 21, 0, tzinfo=ZoneInfo("Europe/Rome"))  # l'incoronazione del primo Re degli animali d'Italia

def _regnanti(D):
    """Il Re d'Italia e il Re di ogni regione: l'animale con più punti (punti veri del gioco, ESCLUSI fuori)."""
    an = [a for a in D["animali"] if a.get("k") == "animale" and a.get("u", "").lower() not in ESCLUSI and a.get("pt")]
    top = sorted(an, key=lambda a: -a.get("pt", 0))
    regioni = {}
    for a in top:
        if a.get("r") and a["r"] not in regioni: regioni[a["r"]] = a
    return top, regioni

def regno(D, rng, st):
    """Conto alla rovescia per l'incoronazione (Alberto, 4/11: «voglio follower»): un evento con una scadenza, come i reel
    «Stasera alle 21 il primo Presidente» delle pagine simili. Si vince coi punti, e il modo più veloce per farli è seguirci (SEGUO)
    e far commentare gli amici: la richiesta di seguire ha un motivo dentro il gioco."""
    top, regioni = _regnanti(D)
    ore = max(1, int((CORONA - ORA).total_seconds() // 3600))
    quando = "stasera alle 21" if CORONA.date() == ORA.date() else ("domani sera alle 21" if (CORONA.date() - ORA.date()).days == 1 else "venerdì alle 21")
    t3 = top[:3]
    frasi = [
        (f"{quando[0].upper() + quando[1:]} incoroniamo il primo Re degli animali d'Italia. Sarà il tuo?", {"tipo": "numero", "grande": "👑", "sotto": f"{quando}: il Re degli animali d'Italia"}),
        (f"Oggi in testa c'è {t3[0]['n']}, di {t3[0]['c']}." if t3 else "Il trono è ancora libero.",
         {"tipo": "classifica", "titolo": "Corsa al trono 👑", "righe": [{"nome": f"{a['n']} · @{a['u']}", "valore": f"{a.get('pt', 0)} pt"} for a in t3], "utente": t3[0]["u"]} if t3 else {"tipo": "mappa", "luci": luci(D)}),
        (f"E ogni regione avrà il suo Re.", {"tipo": "mappa", "luci": luci(D)}),
        (f"Seguici e scrivi SEGUO: {PS_P} subito.", {"tipo": "commento", "testo": "SEGUO"}),
        ("Tagga gli amici: ogni amico che commenta vale tre punti!", {"tipo": "chiusura", "testo": "👑 Segui, scrivi SEGUO, tagga un amico"}),
    ]
    st["tag_extra"] = [a["u"] for a in t3]
    did = (f"👑 {quando[0].upper() + quando[1:]} incoroniamo il primo Re degli animali d'Italia, e il Re di ogni regione!\n\n"
           + ("Oggi in testa: " + ", ".join(f"{a['n']} di {a['c']} ({a['pt']} punti)" for a in t3) + ".\n\n" if t3 else "")
           + "Come si fanno punti:\n"
           f"➕ Seguici e scrivi SEGUO qui sotto: {PS} punti\n"
           "👥 Tagga gli amici: ogni amico che commenta col suo animale ti vale +3\n"
           "🐾 Non sei ancora sulla mappa? Commenta la tua città e il nome del tuo cane o gatto.\n\n"
           f"Mancano {ore} ore. Il tuo animale ha la stoffa del Re? 👇")
    st["copertina"] = {"sopra": quando.upper(), "grande": "👑 IL RE", "sotto": "degli animali d'Italia", "domanda": "Sarà il tuo? 👇", "tema": "fondatore"}
    st["banner_reel"] = f"👑 Seguici e scrivi SEGUO: {PS} punti per diventare Re"
    st["senza_bonus"] = True
    return "👑 IL RE D'ITALIA", frasi, did

def incoronazione(D, rng, st):
    """La serata: il primo Re degli animali d'Italia (più punti) e i Re delle regioni. Persone vere al centro: chi vince condivide."""
    top, regioni = _regnanti(D)
    if not top: return regno(D, rng, st)
    r0 = top[0]
    altri = sorted(regioni.values(), key=lambda a: -a.get("pt", 0))
    altri = [a for a in altri if a is not r0][:4]
    frasi = [
        ("È ufficiale!", {"tipo": "numero", "grande": "👑", "sotto": "il primo Re degli animali d'Italia"}),
        (f"Il primo Re degli animali d'Italia è {r0['n']}, di {r0['c']}!", {**scena_di(r0, f"Re d'Italia 👑 {r0['c']}")}),
        ("Ed ecco i Re delle regioni.", {"tipo": "classifica", "titolo": "I Re delle regioni 👑", "righe": [{"nome": f"{a['n']} · {a['r']}", "valore": f"@{a['u']}"} for a in altri], "utente": r0["u"]}),
        ("La prossima corona è tra un mese. Seguici per non perderla!", {"tipo": "chiusura", "testo": "➕ Seguici: la prossima corona può essere tua"}),
    ]
    st["tag_extra"] = [r0["u"]] + [a["u"] for a in altri]
    righe = "\n".join(f"👑 {a['r']}: {a['n']} di {a['c']} (@{a['u']})" for a in sorted(regioni.values(), key=lambda a: a["r"]))
    did = (f"👑 È ufficiale: il primo Re degli animali d'Italia è {r0['n']}, di {r0['c']}, con {r0['pt']} punti! Complimenti @{r0['u']} 🎉\n\n"
           f"I Re delle regioni:\n{righe}\n\n"
           "➕ Seguici e scrivi SEGUO: la prossima corona può essere del tuo animale.\n🐾 Non sei sulla mappa? Commenta la tua città e il nome del tuo cane o gatto.")
    st["copertina"] = {"sopra": "È UFFICIALE", "grande": r0["n"].upper(), "sotto": f"Re degli animali d'Italia 👑", "domanda": "Il prossimo sarà il tuo? 👇", "tema": "fondatore", "citta": r0["c"]}
    st["banner_reel"] = "➕ Seguici: la prossima corona può essere tua 👇"
    st["senza_bonus"] = True
    return "👑 È UFFICIALE", frasi, did

def ospiti(D, rng, st):
    """Reel per i follow (Alberto, 4/11: «fai follower senza sponsorizzare»): il premio arriva la sera stessa.
    Chi ci segue e scrive SEGUO entro le 21 vede il suo animale, col suo @, nel reel delle 21 (formato ospiti_sera).
    Qui si fotografa chi ci seguiva già (st «seguono_prima»): la sera si mostrano solo i nuovi."""
    st["seguono_prima"] = sorted(D.get("seguono", ()))
    cane, gatto = esempio(rng, D)
    c = rng.choice(CITTA)
    frasi = [
        ("Stasera alle 21 il tuo animale può finire in questo reel!", {"tipo": "numero", "grande": "21:00", "sotto": "il tuo animale nel reel, col tuo @ 🎬"}),
        ("Mettiamo tutti gli animali di chi ci segue da oggi.", {"tipo": "mappa", "luci": luci(D)}),
        ("Seguici e scrivi SEGUO con città e nome.", {"tipo": "commento", "testo": f"SEGUO {c}, {cane['nome']}, {cane['parola']}"}),
        (f"In più, {PS_P} subito. Ci vediamo alle 21!", {"tipo": "chiusura", "testo": "➕ Segui e scrivi SEGUO 👇"}),
    ]
    did = ("🎬 Stasera alle 21 il tuo animale può finire nel reel, col tuo @!\n\n"
           "Nel reel delle 21 mettiamo gli animali di tutti quelli che ci seguono da oggi.\n"
           f"➕ Seguici e scrivi qui sotto SEGUO con città e nome (per esempio «SEGUO {c}, {cane['nome']}, {cane['parola']}»): {PS} punti subito e il tuo animale si accende sulla mappa.\n"
           "👥 Tagga un amico che ha un cane o un gatto: stasera ci siete tutti e due!")
    st["copertina"] = {"sopra": "STASERA ALLE 21", "grande": "IL TUO<br>ANIMALE", "sotto": "nel nostro reel, col tuo @ 🎬", "domanda": "Ci sarà? ➕👇", "tema": "duello"}
    st["banner_reel"] = "➕ Seguici e scrivi SEGUO: stasera il tuo animale è nel reel 👇"
    st["senza_bonus"] = True
    return "🎬 STASERA ALLE 21", frasi, did

def ospiti_sera(D, rng, st):
    """La promessa del pomeriggio mantenuta: gli animali di chi ci segue da oggi, coi loro @. Chi c'è lo condivide."""
    prima = set(st.get("seguono_prima", []))
    st["seguono_prima"] = sorted(D.get("seguono", ()))  # la prossima volta si mostrano quelli arrivati da adesso
    nuovi_u = [u for u in D.get("seguono", ()) if u not in prima and u.lower() not in ESCLUSI]
    an = {a["u"].lower(): a for a in D["animali"] if a.get("k") == "animale"}
    nuovi = [an[u] for u in nuovi_u if u in an]
    if not prima or not nuovi: return regno(D, rng, st)  # niente foto del pomeriggio o nessun nuovo: si parla del Re
    rng.shuffle(nuovi)
    frasi = [
        (f"Promessa mantenuta: benvenuti ai {len(nuovi)} nuovi amici di oggi!" if len(nuovi) > 1 else "Promessa mantenuta: benvenuto al nuovo amico di oggi!",
         {"tipo": "numero", "grande": f"+{len(nuovi)}", "sotto": "animali nuovi nella famiglia di Zampe 🐾"}),
        (f"Ciao {nuovi[0]['n']}, da {nuovi[0]['c']}!", {**scena_di(nuovi[0])}),
        ("Eccoli tutti.", {"tipo": "classifica", "titolo": "I nuovi amici 🎬", "righe": [{"nome": f"{a['n']} · {a['c']}", "valore": f"@{a['u']}"} for a in nuovi[:5]], "utente": nuovi[0]["u"]}),
        ("Il prossimo è il tuo? Seguici e scrivi SEGUO!", {"tipo": "chiusura", "testo": "➕ Segui e scrivi SEGUO 👇"}),
    ]
    st["tag_extra"] = [a["u"] for a in nuovi[:20]]
    elenco = "\n".join(f"🐾 {a['n']} da {a['c']}" for a in nuovi[:30])
    did = (f"🎬 Promessa mantenuta! Ecco gli animali di chi ci segue da oggi:\n{elenco}\n\n"
           f"➕ Il prossimo è il tuo? Seguici e scrivi SEGUO con città e nome: {PS} punti, e nel prossimo reel dei nuovi amici c'è anche il tuo animale.\n"
           "👑 E venerdì alle 21 incoroniamo il primo Re degli animali d'Italia!")
    st["copertina"] = {"sopra": "PROMESSA MANTENUTA", "grande": f"+{len(nuovi)}", "sotto": "nuovi amici di oggi 🐾", "domanda": "Il prossimo è il tuo? ➕👇", "tema": "fondatore"}
    st["banner_reel"] = "➕ Seguici e scrivi SEGUO: il prossimo è il tuo animale 👇"
    st["senza_bonus"] = True
    return "🎬 I NUOVI AMICI", frasi, did

def amici(D, rng, st):
    """«Porta due amici e scali la classifica» (Alberto, 6/11). Regola vera in commenti.py: tagghi un amico, lui commenta (+3 a te),
    e quando ci segue e scrive SEGUO prendi altri +15 (premia_amico_segue). Due amici che seguono = +36, più di un SEGUO."""
    top, _ = _regnanti(D)
    t3 = top[:3]
    frasi = [
        ("Vuoi scalare la classifica? Porta due amici!", {"tipo": "numero", "grande": "+36", "sotto": "punti con 2 amici che ci seguono 👥"}),
        ("Taggali qui sotto.", {"tipo": "commento", "testo": "@amico1 @amico2 venite!"}),
        ("Quando ci seguono e scrivono SEGUO, quindici punti a testa per te.",
         {"tipo": "classifica", "titolo": "In testa 👑", "righe": [{"nome": f"{a['n']} · @{a['u']}", "valore": f"{a.get('pt', 0)} pt"} for a in t3], "utente": t3[0]["u"]} if t3 else {"tipo": "mappa", "luci": luci(D)}),
        ("Chi porta più amici, sale. Tagga ora!", {"tipo": "chiusura", "testo": "👥 Tagga 2 amici qui sotto"}),
    ]
    st["tag_extra"] = [a["u"] for a in t3]
    did = ("👥 Porta due amici e scala la classifica!\n\n"
           "1️⃣ Tagga qui sotto due amici che hanno un cane o un gatto\n"
           "2️⃣ Quando commentano col loro animale: +3 punti per te\n"
           "3️⃣ Quando ci seguono e scrivono SEGUO: +15 punti per te, per ognuno\n\n"
           "Due amici = +36 punti. Più amici porti, più il tuo animale sale verso la prossima corona 👑\n"
           "🐾 Non sei ancora sulla mappa? Commenta la tua città e il nome del tuo cane o gatto.")
    st["copertina"] = {"sopra": "PORTA 2 AMICI", "grande": "+36", "sotto": "punti e scali la classifica 👑", "domanda": "Chi tagghi? 👥👇", "tema": "duello"}
    st["banner_reel"] = "👥 Tagga 2 amici: se ci seguono, +15 punti a testa per te"
    st["senza_bonus"] = True
    return "👥 PORTA 2 AMICI", frasi, did

# ---------------------------------------------------------------- la serie della mappa (Alberto, 7/11): chi vede la pagina per la prima volta
# deve capire il gioco in pochi secondi. Ogni episodio usa la mappa vera del sito (scena «luce») e, se c'è, apre con un video vero.

def _dist(a, b):
    return math.hypot((a["lat"] - b["lat"]) * 111, (a["lng"] - b["lng"]) * 111 * math.cos(math.radians(a["lat"])))

def _a(c):  # «ad Atri», «a Treviso»
    return ("ad " if c[:1].lower() == "a" else "a ") + c

def _razza(a):
    r = (a.get("razza_testo") or a.get("razza") or "").replace("_", " ").strip()
    return "" if r in ("", "cane", "gatto") else r

def _intorno(D, centro, km=2000, escludi=()):  # tutte le luci vere: l'Italia di notte è già accesa, manca solo quel comune
    return [(a["lng"], a["lat"]) for a in D["animali"] if a.get("k") == "animale" and "lat" in a and a not in escludi and _dist(a, centro) < km][:4000]

def _clip(D, st, utente=None, a=None):
    """Un video vero per i primi secondi (docs/media/ugc/*.mp4, mandato in DM da chi ci segue, col suo SÌ). Meglio se è dell'animale raccontato.
    10/11 Alberto: «basta Thor». Senza video dei follower il reel si apre col volo 3D di notte sul paese della storia
    (reel/volo3d.js, il paese 3D del sito): ogni apertura è diversa e mostra l'animale vero nella sua cuccia."""
    fatte = set(st.get("clip_fatte", []))
    clip = [x for x in carica(ROOT / "motore/stato.json", {}).get("ugc", []) if x["f"].endswith(".mp4") and x["f"] not in fatte
            and (ROOT / "docs/media/ugc" / x["f"]).exists() and x["u"].lower() not in ESCLUSI]
    if not clip:
        if a and a.get("c"): st["intro_3d"] = {"comune": a["c"], "nome": a.get("n", "")}
        return None
    x = next((c for c in clip if utente and c["u"].lower() == utente.lower()), clip[0])
    st["clip_fatte"] = (st.get("clip_fatte", []) + [x["f"]])[-500:]
    st["intro"] = f"docs/media/ugc/{x['f']}"
    return x["u"]

def prima_luce(D, rng, st):
    """1. La prima luce: quale animale ha acceso per primo un comune. Il momento forte è il punto che passa da spento ad acceso."""
    an = [a for a in D["animali"] if a.get("k") == "animale" and _ts(a) and a["u"].lower() not in ESCLUSI and "lat" in a]
    primi = {}
    for a in sorted(an, key=lambda a: a["ts"]):
        primi.setdefault((a["c"], a.get("p")), a)
    usati = set(st.get("prime_luci", []))
    cand = sorted((a for a in primi.values() if a["c"] not in usati), key=lambda a: a["ts"], reverse=True)
    forza = st.pop("forza_prima_luce", None)  # test di crescita: il paese raccontato al buio che si è acceso
    if forza: cand = [a for a in primi.values() if a["c"] == forza] or cand
    cand = [a for a in cand if a["u"].lower() in D["seguono"]][:10] or cand[:10]
    if not cand: return puntata(D, rng, st)
    a = cand[0]; st["prime_luci"] = (list(usati) + [a["c"]])[-400:]
    st["luci_raccontate"] = (st.get("luci_raccontate", []) + [a["id"]])[-1000:]  # «Questa luce è di…» non racconta di nuovo lo stesso animale
    autore = _clip(D, st, a["u"], a)
    rz = _razza(a)
    frasi = [
        (f"Questa è l'Italia di notte. {_a(a['c'])[:1].upper() + _a(a['c'])[1:]} era tutto spento.", {"tipo": "luce", "centro": [a["lng"], a["lat"]], "intorno": _intorno(D, a, escludi=[a]),
          "punti": [{"lng": a["lng"], "lat": a["lat"], "acceso": False, "testo": f"La prima luce di {a['c']}"}]}),
        (f"Poi {a['n']}{', ' + rz + ',' if rz else ''} ha acceso la prima luce di {a['c']}!", {"tipo": "luce", "centro": [a["lng"], a["lat"]], "vicino": True, "intorno": _intorno(D, a, escludi=[a]),
          "punti": [{"lng": a["lng"], "lat": a["lat"], "testo": f"{a['n']} · @{a['u']}"}]}),
        ("Ogni animale può accendere la sua città: commenta città e nome.", {"tipo": "commento", "testo": f"{rng.choice(CITTA)}, Luna, cane"}),
        # 7/11 Alberto: la storia si chiude legandola al prossimo episodio, il motivo per seguire è vedere la prossima luce
        (f"{a['c']} si è accesa. Segui Zampe d'Italia per vedere la prossima luce.", {"tipo": "chiusura", "testo": "➕ Segui: la prossima luce è domani"}),
    ]
    st["tag_extra"] = [a["u"]]
    did = (f"✨ La prima luce di {a['c']} è di {a['n']}{' (' + rz + ')' if rz else ''}, di @{a['u']}! 👑\n\n"
           "Su Zampe d'Italia ogni animale accende una luce nella sua città, sulla mappa dell'Italia di notte (link in bio).\n"
           "👇 Il tuo comune è ancora al buio? Commenta la tua città e il nome del tuo cane o gatto (per esempio «Treviso, Luna, cane»): si accende col tuo @.\n"
           "➕ Segui Zampe d'Italia: ogni giorno raccontiamo una nuova prima luce. Domani la prossima!"
           + (f"\n🎥 Il video è di @{autore}" if autore else ""))
    st["copertina"] = {"luce": [a["lng"], a["lat"]], "sopra": "LA PRIMA LUCE", "grande": f"di {a['c']}", "sotto": f"{a['n']} 👑"}
    st["senza_bonus"] = True
    return f"✨ LA PRIMA LUCE", frasi, did

def testa_a_testa(D, rng, st):
    """2. Il derby: due comuni davvero vicini, sulla mappa e nel punteggio. Si mostra il distacco e si invita a partecipare."""
    an = [a for a in D["animali"] if a.get("k") == "animale" and "lat" in a and a.get("t") != "altro"]
    luoghi = {}
    for a in an:
        l = luoghi.setdefault(a["c"], {"c": a["c"], "lat": a["lat"], "lng": a["lng"], "n": 0}); l["n"] += 1
    L = [l for l in luoghi.values() if l["n"] >= 2]
    fatti = set(st.get("derby_vicini", []))
    coppie = sorted(((abs(x["n"] - y["n"]), _dist(x, y), x, y) for i, x in enumerate(L) for y in L[i + 1:]
                     if 3 < _dist(x, y) < 45 and abs(x["n"] - y["n"]) <= 2 and f"{x['c']}|{y['c']}" not in fatti), key=lambda t: (t[0], -min(t[2]["n"], t[3]["n"])))
    if not coppie: return prima_luce(D, rng, st)
    _, km, x, y = coppie[0]
    if x["n"] < y["n"]: x, y = y, x
    st["derby_vicini"] = (list(fatti) + [f"{x['c']}|{y['c']}", f"{y['c']}|{x['c']}"])[-200:]
    _clip(D, st, a={"c": y["c"]})
    if st.get("intro_3d"):  # 11/11: l'apertura è il duello, i due paesi 3D uno sopra l'altro (reel/apertura3d.py)
        st["intro_3d"]["duello"] = [[x["c"], x["n"]], [y["c"], y["n"]]]
    mezzo = {"lat": (x["lat"] + y["lat"]) / 2, "lng": (x["lng"] + y["lng"]) / 2}
    pari = x["n"] == y["n"]
    # 12/11 Alberto: «aggiungere i padroni o qualcosa sulle varie città». Le città col loro fatto vero (motore/citta.py, da Wikipedia)
    # e le squadre in campo: gli animali veri con il @ dei padroni, che vengono taggati (ricevono la notifica e condividono).
    import citta
    pv = {c: next((a.get("p", "") for a in an if a["c"] == c), "") for c in (x["c"], y["c"])}
    fx, fy = ((citta.fatto(c, pv[c]) or {}).get("fatto") for c in (x["c"], y["c"]))
    squadra = lambda c: sorted((a for a in an if a["c"] == c and a["u"].lower() not in ESCLUSI), key=lambda a: (a["u"].lower() not in D["seguono"], str(a.get("ts", ""))), reverse=False)
    sx, sy = squadra(x["c"]), squadra(y["c"])
    righe = [{"nome": f"{a['n']} · {x['c']}", "valore": "@" + a["u"]} for a in sx[:3]] + [{"nome": f"{a['n']} · {y['c']}", "valore": "@" + a["u"]} for a in sy[:2]]
    nomi = lambda l: " e ".join([", ".join(a["n"] for a in l[:-1]), l[-1]["n"]] if len(l) > 1 else [l[0]["n"]]) if l else ""
    st["tag_extra"] = list(dict.fromkeys(a["u"] for a in (sx[:5] + sy[:5])))[:10]  # 13/11: al massimo 10 (20 sembrava spam)
    if st.get("intro_3d") and (fx or fy): st["intro_3d"]["fatti"] = [fx, fy]
    frasi = [
        (f"{x['c']}{', ' + fx + ',' if fx else ''} contro {y['c']}{', ' + fy if fy else ''}: {round(km)} chilometri, e la sfida è aperta.", {"tipo": "luce", "centro": [mezzo["lng"], mezzo["lat"]], "s1": 1.5, "intorno": _intorno(D, mezzo, 50),
          "punti": [{"lng": x["lng"], "lat": x["lat"], "testo": f"{x['c']} · {x['n']}"}, {"lng": y["lng"], "lat": y["lat"], "testo": f"{y['c']} · {y['n']}"}]}),
        ((f"Pari: {x['n']} a {y['n']}. Il prossimo animale decide chi passa avanti." if pari else
          f"{x['n']} a {y['n']}: basta {'un animale' if x['n'] - y['n'] == 1 else 'due animali'} e {y['c']} pareggia."),
         {"tipo": "duello", "sinistra": {"titolo": x["c"], "valore": str(x["n"])}, "destra": {"titolo": y["c"], "valore": str(y["n"])}}),
    ]
    if sx and sy:
        frasi.append((f"In campo {nomi(sx[:2])} per {x['c']}, {nomi(sy[:2])} per {y['c']}.", {"tipo": "classifica", "titolo": "⚔️ Le squadre in campo", "righe": righe}))
    # 14/11, confronto dei 7 giorni: col duello 3D e i padroni taggati le views sono salite (2.023) ma i follower no (3,1 ogni 1.000):
    # la chiusura dà un motivo per seguire, vero: domani alle 13 c'è un'altra sfida tra due città
    frasi.append((f"Sei di {y['c']} o di {x['c']}? Commenta città e nome. Seguici: domani un'altra sfida.", {"tipo": "chiusura", "testo": "➕ Segui: domani un'altra sfida"}))
    did = (f"⚔️ {x['c']} {x['n']} – {y['n']} {y['c']}: due comuni a {round(km)} km, e la sfida è aperta!\n"
           + (f"🏰 {x['c']}, {fx}" + (f" · {y['c']}, {fy}" if fy else "") + "\n" if fx else (f"🏰 {y['c']}, {fy}\n" if fy else "")) + "\n"
           "Ogni animale accende una luce nella sua città sulla mappa dell'Italia di notte (link in bio).\n"
           f"👇 Commenta la tua città e il nome del tuo cane o gatto (per esempio «{y['c']}, Luna, cane»): si accende col tuo @ e conta per la tua città.\n"
           "👥 Tagga chi è di lì!\n➕ Seguici: ogni giorno alle 13 una sfida nuova tra due città vicine. La prossima può essere la tua.")
    st["copertina"] = {"luce": [mezzo["lng"], mezzo["lat"]], "sopra": "TESTA A TESTA", "grande": f"{x['n']} – {y['n']}", "sotto": f"{x['c']} vs {y['c']}"}
    st["senza_bonus"] = True
    return "⚔️ TESTA A TESTA", frasi, did

PROSSIME_LUCI = "domani alle 18"  # l'appuntamento della serie «Questa luce è di…» (config.json, orari: 18:00 questa_luce)

def questa_luce(D, rng, st):
    """3. Questa luce è di [Nome]: una nuova iscrizione in pochi secondi, e l'appuntamento con le prossime luci (un motivo per seguire)."""
    an = [a for a in D["animali"] if a.get("k") == "animale" and _ts(a) and a["u"].lower() not in ESCLUSI and "lat" in a]
    fatte = set(st.get("luci_raccontate", []))
    nuovi = sorted((a for a in an if a["id"] not in fatte), key=lambda a: a["ts"], reverse=True)
    nuovi = [a for a in nuovi[:30] if a["u"].lower() in D["seguono"]][:1] or nuovi[:1]
    if not nuovi: return prima_luce(D, rng, st)
    a = nuovi[0]; st["luci_raccontate"] = (list(fatte) + [a["id"]])[-1000:]
    autore = _clip(D, st, a["u"], a)
    rz = _razza(a)
    frasi = [
        (f"Questa luce è di {a['n']}{', ' + rz if rz else ''}, {_a(a['c'])}.", {"tipo": "luce", "centro": [a["lng"], a["lat"]], "intorno": _intorno(D, a, escludi=[a]),
          "punti": [{"lng": a["lng"], "lat": a["lat"], "acceso": False, "testo": f"Questa luce è di {a['n']}"}]}),
        ("Un commento, e il tuo animale si accende sulla mappa.", {"tipo": "commento", "testo": f"{a['c']}, {a['n']}, {a.get('t', 'cane')}"}),
        (f"Le prossime luci {PROSSIME_LUCI}. Seguici per vedere la tua!", {"tipo": "chiusura", "testo": f"➕ Le prossime luci {PROSSIME_LUCI}"}),
    ]
    st["tag_extra"] = [a["u"]]
    did = (f"💡 Questa luce è di {a['n']}{' (' + rz + ')' if rz else ''}, {_a(a['c'])}: benvenuti @{a['u']}! 🐾\n\n"
           "Su Zampe d'Italia ogni animale accende una luce nella sua città (la mappa è nel link in bio).\n"
           f"👇 Commenta la tua città e il nome del tuo cane o gatto: si accende col tuo @.\n"
           f"➕ Le prossime luci {PROSSIME_LUCI}: seguici per vedere se c'è la tua!"
           + (f"\n🎥 Il video è di @{autore}" if autore else ""))
    st["copertina"] = {"luce": [a["lng"], a["lat"]], "sopra": "QUESTA LUCE", "grande": f"è di {a['n']}", "sotto": a["c"]}
    st["senza_bonus"] = True
    return "💡 QUESTA LUCE È DI…", frasi, did

# ---------------------------------------------------------------- la Coppa delle Zampe (motore/coppa.py): reel di apertura, sorpasso e verdetto coi dati veri

def _coppa(D):
    st = carica(ROOT / "motore/stato.json", {})
    dove = {}
    for a in D["animali"]:
        if a.get("k") == "animale" and "lat" in a: dove.setdefault(f"{a['c']}|{a.get('p', '')}", a)
    return st.get("coppa"), st.get("coppa_albo", []), dove

_n = lambda k: (k or "").split("|")[0]

def _match(dove, a, b, pa, pb):
    x, y = dove[a], dove[b]
    mezzo = {"lat": (x["lat"] + y["lat"]) / 2, "lng": (x["lng"] + y["lng"]) / 2}
    lontani = _dist(x, y) > 120  # due città lontane: la mappa resta più larga
    return {"tipo": "luce", "centro": [mezzo["lng"], mezzo["lat"]], "s1": 0.7 if _dist(x, y) > 400 else 1.0 if lontani else 1.5, "intorno": _intorno(D_CORRENTE[0], mezzo),
            "punti": [{"lng": x["lng"], "lat": x["lat"], "testo": f"{_n(a)} · {pa}"}, {"lng": y["lng"], "lat": y["lat"], "testo": f"{_n(b)} · {pb}"}]}

D_CORRENTE = [None]
INVITO_COPPA = ("🏆 Ogni animale nuovo è un punto per la sua città: commenta qui sotto città, nome e cane o gatto (es. «Treviso, Luna, cane») e tagga chi è del tuo paese. "
                "Un punto in più con la prova del giorno su zampeditalia.it (link in bio).\n➕ Seguici per vedere il verdetto domenica alle 21!")

def coppa_apertura(D, rng, st):
    """Lunedì: parte il turno. Una sfida grande e una tra paesi piccoli, per far capire che vince anche chi è piccolo."""
    C, _, dove = _coppa(D); D_CORRENTE[0] = D
    if not C or not C.get("coppie"): return prima_luce(D, rng, st)
    coppie = [c for c in C["coppie"] if c[0] in dove and c[1] in dove]
    grande = coppie[0]
    piccole = coppie[len(coppie) // 2:] or coppie[-1:]  # la metà con meno giocatori: anche lì c'è una sfida vera
    p = piccole[rng.randrange(len(piccole))]
    _clip(D, st)
    frasi = [
        (f"Parte la Coppa delle Zampe: {len(coppie) * 2} comuni d'Italia, sfida a due.", _match(dove, grande[0], grande[1], 0, 0)),
        (f"{_n(grande[0])} contro {_n(grande[1])}. Ma anche {_n(p[0])} contro {_n(p[1])}: i paesi piccoli sfidano paesi piccoli.",
         {"tipo": "duello", "sinistra": {"titolo": _n(p[0]), "valore": "0"}, "destra": {"titolo": _n(p[1]), "valore": "0"}}),
        ("Una prova al giorno sul sito: un punto per la tua città.", {"tipo": "commento", "testo": "COPPA ··"}),
        ("Domenica alle 21 il trofeo. Gioca per la tua città!", {"tipo": "chiusura", "testo": "🏆 Gioca per la tua città"}),
    ]
    did = (f"🏆 Parte la Coppa delle Zampe, turno {C['turno']}: {len(coppie) * 2} comuni, sfide a due tra città con un numero simile di giocatori.\n"
           f"{_n(grande[0])} – {_n(grande[1])}, {_n(p[0])} – {_n(p[1])} e tante altre: anche il tuo paese ha la sua sfida.\n\n" + INVITO_COPPA)
    st["copertina"] = {"luce": [dove[grande[0]]["lng"], dove[grande[0]]["lat"]], "sopra": "PARTE LA COPPA", "grande": "delle Zampe", "sotto": "Gioca per la tua città 🏆"}
    st["banner_reel"] = "🏆 Gioca per la tua città: link in bio 👇"
    st["senza_bonus"] = True
    return "🏆 COPPA DELLE ZAMPE", frasi, did

def coppa_sorpasso(D, rng, st):
    """A metà settimana: l'ultimo sorpasso vero, o la sfida più tirata."""
    C, _, dove = _coppa(D); D_CORRENTE[0] = D
    if not C: return prima_luce(D, rng, st)
    P = C.get("punti", {})
    s = next((x for x in reversed(C.get("storia", [])) if x["sorpasso"] in dove and x["su"] in dove), None)
    if s:
        a, b = s["sorpasso"], s["su"]; testa = f"Sorpasso! {_n(a)} passa davanti {_a(_n(b))}."
    else:
        tirate = sorted((c for c in C["coppie"] if c[0] in dove and c[1] in dove and P.get(c[0], 0) + P.get(c[1], 0) > 0),
                        key=lambda c: (abs(P.get(c[0], 0) - P.get(c[1], 0)), -(P.get(c[0], 0) + P.get(c[1], 0))))
        if not tirate: return coppa_apertura(D, rng, st)
        a, b = tirate[0]
        if P.get(b, 0) > P.get(a, 0): a, b = b, a
        testa = f"{_n(a)} contro {_n(b)}: la sfida più tirata della Coppa."
    pa, pb = P.get(a, 0), P.get(b, 0)
    fine = datetime.fromisoformat(C["fine"]); giorni = max(0, (fine.date() - ORA.date()).days)
    frasi = [
        (testa, _match(dove, a, b, pa, pb)),
        (f"{pa} a {pb}, e mancano {giorni} giorni. Ogni giocatore porta un punto al giorno.", {"tipo": "duello", "sinistra": {"titolo": _n(a), "valore": str(pa)}, "destra": {"titolo": _n(b), "valore": str(pb)}}),
        (f"Sei di {_n(b)}? Gioca per la tua città!", {"tipo": "chiusura", "testo": f"🏆 Forza {_n(b)}!"}),
    ]
    did = f"⚔️ {_n(a)} {pa} – {pb} {_n(b)}: {testa.lower() if not s else 'sorpasso nella Coppa delle Zampe!'}\nMancano {giorni} giorni al verdetto.\n\n" + INVITO_COPPA
    st["copertina"] = {"luce": [dove[a]["lng"], dove[a]["lat"]], "sopra": "SORPASSO" if s else "TESTA A TESTA", "grande": f"{pa} – {pb}", "sotto": f"{_n(a)} vs {_n(b)}"}
    st["banner_reel"] = "🏆 Gioca per la tua città: link in bio 👇"
    st["senza_bonus"] = True
    return "⚔️ COPPA DELLE ZAMPE", frasi, did

def coppa_verdetto(D, rng, st):
    """Domenica alle 21: chi ha vinto la sua sfida prende il trofeo sulla mappa. Persone vere e città vere: chi vince condivide."""
    C, albo, dove = _coppa(D); D_CORRENTE[0] = D
    if not albo or not albo[-1]["vincitori"]: return coppa_sorpasso(D, rng, st)
    v = [x for x in albo[-1]["vincitori"] if x["c"] in dove]
    if not v: return prima_luce(D, rng, st)
    t = v[0]
    piccolo = next((x for x in reversed(v) if x is not t), None)
    frasi = [
        (f"Verdetto della Coppa delle Zampe: vince {_n(t['c'])}, {t['p']} a {t['pc']} contro {_n(t['contro'])}!", {"tipo": "luce", "centro": [dove[t["c"]]["lng"], dove[t["c"]]["lat"]], "intorno": _intorno(D, dove[t["c"]]),
          "punti": [{"lng": dove[t["c"]]["lng"], "lat": dove[t["c"]]["lat"], "acceso": False, "testo": f"🏆 {_n(t['c'])}"}]}),
        ((f"Trofeo anche per {_n(piccolo['c'])}." if len(v) == 2 else f"Trofeo anche per altre {len(v) - 1} città" + (f", come {_n(piccolo['c'])}." if piccolo else ".")),
         {"tipo": "classifica", "titolo": "🏆 I vincitori", "righe": [{"nome": _n(x["c"]), "valore": f"{x['p']}–{x['pc']}"} for x in v[:5]]}),
    ]
    # 15/11: i padroni della città che ha vinto, in vista e taggati (chi vince condivide: è il suo paese)
    sp = scena_padroni(D, st, [a for a in D["animali"] if a.get("c") == t["c"].split("|")[0]], f"🏆 Hanno vinto: *{_n(t['c'])}*")
    if sp: frasi.append((f"Grazie a loro, e a tutti quelli di {_n(t['c'])}!", sp))
    frasi.append(("Da oggi si riparte. La tua città vuole la Coppa? Scrivi città e nome!", {"tipo": "commento", "testo": "Bari, Luna, cane"}))
    elenco = "\n".join(f"🏆 {_n(x['c'])} {x['p']}–{x['pc']} {_n(x['contro'])}" for x in v[:15])
    did = f"🏆 Il verdetto della Coppa delle Zampe, turno {albo[-1]['turno']}!\n\n{elenco}\n\nI trofei sono sulla mappa di zampeditalia.it. Il turno nuovo è già partito: ogni animale nuovo è un punto per la sua città.\n\n" + INVITO_COPPA.replace("domenica alle 21", "domenica prossima")
    st["copertina"] = {"luce": [dove[t["c"]]["lng"], dove[t["c"]]["lat"]], "sopra": "HA VINTO", "grande": _n(t["c"]), "sotto": "Coppa delle Zampe 🏆"}
    st["banner_reel"] = "🏆 La tua città vuole la Coppa? Scrivi città e nome 👇"
    st["senza_bonus"] = True
    return "🏆 IL VERDETTO", frasi, did

# ================================================================ TEST DI CRESCITA (Alberto, 8/11): quali reel portano più follower
# Due format di scoperta, «Il paese al buio» e «Il campanile rivale», con il gancio scritto grande nel primo fotogramma (si capisce a volume zero),
# niente apertura con un video (il gancio è il primo fotogramma), la mappa solo quando mostra un cambiamento (uno svelamento, un punteggio).
# Ogni episodio esce in due versioni a confronto: voce sintetica dichiarata, oppure solo testo a schermo con musica ed effetti.
# Prima del rendering si verifica che il caso sia vero (verifica()); se non c'è un caso verificato l'episodio salta e si registra il motivo.

TEST_FORMATI = {"paese_al_buio": True, "campanile_rivale": True}

class Salta(Exception):
    """Non c'è un caso verificato (o una storia con un motivo per uscire): il reel non esce, e si registra perché."""

def _comuni():
    return [{"c": c, "p": p, "r": r, "lat": lat, "lng": lng} for c, p, r, lat, lng in carica(ROOT / "dati/comuni_min.json", [])]

def _luci_vere():
    """Tutte le luci della mappa in questo momento (docs/data/animali.json), per la verifica dei casi."""
    return [a for a in carica(ROOT / "docs/data/animali.json", {"animali": []})["animali"] if a.get("k") != "stella" and "lat" in a]

def _al_buio(com, luci):
    """Un comune è al buio se nessuna luce porta il suo nome e provincia, e nessuna luce sta a meno di 1 km dal suo centro."""
    return not any((a["c"] == com["c"] and a.get("p", "") == com["p"]) or _dist(a, com) < 1.0 for a in luci)

def _con_maiuscola(t): return t[:1].upper() + t[1:]

def paese_al_buio(D, rng, st):
    """Test 1 · Il paese al buio: «Atri è ancora al buio.» Tutto intorno è acceso, quel comune no. Chi è di lì accende la prima luce."""
    luci = _luci_vere()
    per_c = {}
    for a in luci: per_c.setdefault((a["c"], a.get("p", "")), []).append(a)
    griglia = {}
    for (c, p), v in per_c.items():
        x = v[0]; griglia.setdefault((round(x["lat"] * 5), round(x["lng"] * 5)), []).append({"c": c, "p": p, "lat": x["lat"], "lng": x["lng"], "n": len(v)})
    usati = set(st.get("paesi_buio", []))
    cand = []
    for com in _comuni():
        k = f"{com['c']}|{com['p']}"
        if k in usati or (com["c"], com["p"]) in per_c: continue
        gi, gj = round(com["lat"] * 5), round(com["lng"] * 5)
        vic = [l for di in (-1, 0, 1) for dj in (-1, 0, 1) for l in griglia.get((gi + di, gj + dj), []) if _dist(l, com) <= 12]
        if len(vic) < 3 or any(_dist(l, com) < 1.0 for l in vic): continue
        cand.append((len(vic), sum(l["n"] for l in vic), com, vic))
    if not cand: raise Salta("nessun comune al buio con almeno 3 comuni accesi entro 12 km")
    cand.sort(key=lambda t: (-t[0], -t[1], t[2]["c"]))
    _, _, com, vic = cand[rng.randrange(min(5, len(cand)))]
    if not _al_buio(com, luci): raise Salta(f"{com['c']} non è al buio")
    st["paesi_buio"] = (list(usati) + [f"{com['c']}|{com['p']}"])[-300:]
    v1, v2 = sorted(vic, key=lambda l: (-l["n"], l["c"]))[:2]
    c = com["c"]
    frasi = [
        (f"{c} è ancora al buio.", {"tipo": "gancio", "testo": f"*{c}* è ancora al buio.", "sotto": f"0 animali sulla mappa · {com['r']}", "icona": "🌑"}),
        (f"Intorno, {v1['c']} ha {luci_n(v1['n'])} e {v2['c']} {v2['n']}. {_con_maiuscola(_a(c))}, nessuna.",
         {"tipo": "luce", "centro": [com["lng"], com["lat"]], "s1": 5.0, "volo": "regione", "accendi": 0.3, "intorno": _intorno(D, com, 40),
          "punti": [{"lng": com["lng"], "lat": com["lat"], "spento": True, "testo": f"{c} · 0"},
                    {"lng": v1["lng"], "lat": v1["lat"], "testo": f"{v1['c']} · {v1['n']}"}, {"lng": v2["lng"], "lat": v2["lat"], "testo": f"{v2['c']} · {v2['n']}"}]}),
        (f"Vivi {_a(c)}? Scrivi città, nome e cane o gatto.", {"tipo": "commento", "testo": f"{c}, Luna, cane"}),
        ("Vediamo chi accende la prima luce.", {"tipo": "chiusura", "testo": f"💡 Chi accende {c}?"}),
    ]
    did = (f"🌑 {c} è ancora al buio sulla mappa degli animali d'Italia.\n"
           f"Intorno {v1['c']} ha {luci_n(v1['n'])} e {v2['c']} {v2['n']}: {_a(c)} ancora nessuna.\n\n"
           f"👇 Vivi {_a(c)}? Scrivi qui sotto città, nome e cane o gatto (per esempio «{c}, Luna, cane»): chi commenta per primo accende la prima luce di {c}, col suo @.\n"
           f"👥 Tagga chi è di {c}!\n➕ Segui Zampe d'Italia per vedere chi la accende.")
    st["copertina"] = {"luce": [com["lng"], com["lat"]], "sopra": "ANCORA AL BUIO", "grande": c, "sotto": "Chi accende la prima luce?"}
    st["banner_reel"] = f"💬 Vivi {_a(c)}? Commenta città e nome 👇"
    st["test_caso"] = {"tipo": "paese_al_buio", "comune": c, "p": com["p"], "lat": com["lat"], "lng": com["lng"], "vicini": [[v1["c"], v1["n"]], [v2["c"], v2["n"]]]}
    st["hashtag"] = "#cani #gatti #italia #animalidomestici "
    st["senza_bonus"] = True
    return "🌑 IL PAESE AL BUIO", frasi, did

def _stato_coppa():
    return carica(ROOT / "motore/stato.json", {}).get("coppa")

def campanile_rivale(D, rng, st):
    """Test 2 · Il campanile rivale: «Treviso contro Como. Chi passa?» Una sfida vera della Coppa, il punteggio, la Staffetta di quartiere."""
    import coppa as CP
    C = _stato_coppa()
    if not C or C.get("chiuso"): raise Salta("nessun turno della Coppa aperto")
    pos = {f"{x['c']}|{x['p']}": x for x in _comuni()}
    n_an = {}
    for a in D["animali"]:
        if a.get("k") == "animale": n_an[f"{a['c']}|{a.get('p', '')}"] = n_an.get(f"{a['c']}|{a.get('p', '')}", 0) + 1
    P, fatti = C.get("punti", {}), set(st.get("campanili", []))
    cand = [(a, b) for a, b in C.get("coppie", []) if a in pos and b in pos and n_an.get(a, 0) >= 2 and n_an.get(b, 0) >= 2
            and f"{C['turno']}|{a}|{b}" not in fatti and a.split("|")[0] != b.split("|")[0]]
    if not cand: raise Salta("nessuna sfida della Coppa con due comuni attivi ancora da raccontare")
    cand.sort(key=lambda x: (-(P.get(x[0], 0) + P.get(x[1], 0)), abs(P.get(x[0], 0) - P.get(x[1], 0)), -(n_an[x[0]] + n_an[x[1]])))
    a, b = cand[0]
    if P.get(b, 0) > P.get(a, 0): a, b = b, a
    pa, pb = P.get(a, 0), P.get(b, 0)
    A, B, xa, xb = _n(a), _n(b), pos[a], pos[b]
    st["campanili"] = (list(fatti) + [f"{C['turno']}|{a}|{b}"])[-300:]
    km = _dist(xa, xb); mezzo = {"lat": (xa["lat"] + xb["lat"]) / 2, "lng": (xa["lng"] + xb["lng"]) / 2}
    s1 = max(0.6, min(1.8, 600 / max(km / 0.43, 1)))  # tutte e due le città nel fotogramma
    qa, qb = CP.quartiere(C, a), CP.quartiere(C, b)
    fine = datetime.fromisoformat(C["fine"]); gg = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"][fine.weekday()]
    pt = lambda n: "1 punto" if n == 1 else f"{n} punti"
    frasi = [
        (f"{A} contro {B}. Chi passa?", {"tipo": "gancio", "testo": f"*{A}* contro *{B}*", "sotto": "Chi passa? · Coppa delle Zampe", "icona": "⚔️"}),
        (f"{A} {pt(pa)}, {B} {pt(pb)}: si chiude {gg} alle 20.", {"tipo": "luce", "centro": [mezzo["lng"], mezzo["lat"]], "s1": round(s1, 2), "volo": "regione", "accendi": 0.3,
          "intorno": _intorno(D, mezzo, max(60, km)), "punti": [{"lng": xa["lng"], "lat": xa["lat"], "testo": f"{A} · {pt(pa)}"}, {"lng": xb["lng"], "lat": xb["lat"], "testo": f"{B} · {pt(pb)}"}]}),
        ("Tre persone dello stesso comune, ognuna col suo animale: un punto in più.",
         {"tipo": "classifica", "titolo": "🔁 Staffetta di quartiere", "righe": [{"nome": A, "valore": f"{qa['n']}/3"}, {"nome": B, "valore": f"{qb['n']}/3"}]}),
        ("Chiama due amici del tuo comune. In tre completate la staffetta.", {"tipo": "chiusura", "testo": f"👥 Tagga 2 amici di {A} o {B}"}),
    ]
    did = (f"⚔️ {A} {pa} – {pb} {B}: chi passa? La sfida della Coppa delle Zampe si chiude {gg} alle 20.\n\n"
           f"🔁 Staffetta di quartiere: tre persone dello stesso comune commentano qui sotto città, nome e cane o gatto (per esempio «{A}, Luna, cane»). "
           f"Alla terza, un punto della Coppa per la città.\n👥 Chiama due amici del tuo comune!\n➕ Segui Zampe d'Italia per il verdetto di domenica alle 21.")
    st["copertina"] = {"luce": [mezzo["lng"], mezzo["lat"]], "sopra": "CHI PASSA?", "grande": f"{pa} – {pb}", "sotto": f"{A} vs {B}"}
    st["banner_reel"] = f"👥 {A} o {B}? In tre chiudete la staffetta 👇"
    st["test_caso"] = {"tipo": "campanile_rivale", "a": a, "b": b, "turno": C["turno"], "punti": [pa, pb], "staffetta": [qa["n"], qb["n"]]}
    st["hashtag"] = "#cani #gatti #italia #animalidomestici "
    st["senza_bonus"] = True
    return "⚔️ IL CAMPANILE RIVALE", frasi, did

def aggiornamento(D, rng, st):
    """Test: il reel di aggiornamento del gioco (l'altro slot del giorno). Lunedì la Coppa che parte, poi l'ultimo sorpasso, altrimenti la luce nuova."""
    if ORA.weekday() == 0: return coppa_apertura(D, rng, st)
    C = _stato_coppa() or {}
    ultimo = (C.get("storia") or [{}])[-1].get("t")
    if ultimo and ultimo != st.get("sorpasso_raccontato"):
        st["sorpasso_raccontato"] = ultimo; return coppa_sorpasso(D, rng, st)
    return questa_luce(D, rng, st)

def staffetta_fatta(D, rng, st, k, quando):
    """La sera, solo se è successo: un comune ha chiuso la Staffetta di quartiere e ha preso il punto."""
    C = _stato_coppa(); com = next((x for x in _comuni() if f"{x['c']}|{x['p']}" == k), None)
    if not C or not com: raise Salta("staffetta non trovata")
    import coppa as CP
    r = CP.avversario(C, k); P = C.get("punti", {}); c = com["c"]
    st["staffette_raccontate"] = (st.get("staffette_raccontate", []) + [f"{k}|{quando}"])[-200:]
    frasi = [
        (f"{c} ha chiuso la staffetta.", {"tipo": "gancio", "testo": f"*{c}* ha chiuso la staffetta", "sotto": "Tre persone, tre animali, un punto 🏆", "icona": "🔁"}),
        (f"Tre persone di {c}, ognuna col suo animale: un punto nella Coppa delle Zampe.", {"tipo": "luce", "centro": [com["lng"], com["lat"]], "volo": "regione", "accendi": 0.3, "intorno": _intorno(D, com, 40),
          "punti": [{"lng": com["lng"], "lat": com["lat"], "acceso": False, "testo": f"🔁 {c}"}]}),
        (f"Ora {c} {P.get(k, 0)}, {_n(r)} {P.get(r, 0)}." if r else f"Ora {c} ha {P.get(k, 0)} punti.",
         {"tipo": "duello", "sinistra": {"titolo": c, "valore": str(P.get(k, 0))}, "destra": {"titolo": _n(r) or "?", "valore": str(P.get(r, 0))}}),
        ("Il tuo comune? Chiama due amici e completate la staffetta.", {"tipo": "chiusura", "testo": "👥 In tre si chiude la staffetta"}),
    ]
    did = (f"🔁 {c} ha chiuso la Staffetta di quartiere: tre persone, ognuna col suo animale, e un punto nella Coppa delle Zampe.\n\n"
           "👇 Il tuo comune? Commenta città, nome e cane o gatto, e chiama due amici del tuo comune: in tre chiudete la staffetta.\n➕ Segui Zampe d'Italia per il verdetto di domenica alle 21.")
    st["copertina"] = {"luce": [com["lng"], com["lat"]], "sopra": "STAFFETTA CHIUSA", "grande": c, "sotto": "+1 nella Coppa 🏆"}
    st["test_caso"] = {"tipo": "staffetta_fatta", "comune": k, "quando": quando}
    st["senza_bonus"] = True
    return "🔁 STAFFETTA CHIUSA", frasi, did

def verdetto_sera(D, rng, st):
    """Test: alle 21 un reel solo se c'è una storia con un motivo per uscire. Prima il paese al buio che si è acceso, poi la staffetta chiusa."""
    luci = _luci_vere()
    for k in reversed(st.get("paesi_buio", [])[-14:]):  # un paese raccontato al buio che ora ha la sua prima luce: la storia si chiude
        c, p = k.split("|")
        if k in st.get("paesi_accesi", []): continue
        if any(a["c"] == c and a.get("p", "") == p and a.get("k") == "animale" for a in luci):
            st["paesi_accesi"] = (st.get("paesi_accesi", []) + [k])[-300:]
            st["forza_prima_luce"] = c
            st["test_caso"] = {"tipo": "paese_acceso", "comune": c, "p": p}
            return prima_luce(D, rng, st)
    C = _stato_coppa() or {}
    for k, q in (C.get("quartiere") or {}).items():
        for ev in q.get("log", []):
            if f"{k}|{ev['t']}" not in st.get("staffette_raccontate", []) and ev["t"][:10] >= (ORA - timedelta(days=1)).date().isoformat():
                return staffetta_fatta(D, rng, st, k, ev["t"])
    raise Salta("alle 21 nessuna storia con un motivo per uscire (nessun paese al buio acceso, nessuna staffetta chiusa)")

def verifica(cop):
    """Mappa e dati, prima di caricare il reel: il caso raccontato è ancora vero? Restituisce l'errore dimostrato, o None."""
    t = (cop.get("test") or {}).get("caso") or {}
    if t.get("tipo") == "paese_al_buio":
        com = {"c": t["comune"], "p": t["p"], "lat": t["lat"], "lng": t["lng"]}
        acc = [a for a in _luci_vere() if (a["c"] == com["c"] and a.get("p", "") == com["p"]) or _dist(a, com) < 1.0]
        if acc: return f"{com['c']} non è più al buio: ci sono {luci_n(len(acc))} (la prima alle {str(acc[0].get('ts', ''))[11:16]})."
    if t.get("tipo") == "campanile_rivale":
        C = _stato_coppa()
        if not C or C.get("chiuso") or C.get("turno") != t["turno"]: return "il turno della Coppa raccontato non è più aperto"
        if [t["a"], t["b"]] not in C.get("coppie", []) and [t["b"], t["a"]] not in C.get("coppie", []): return f"la sfida {_n(t['a'])} – {_n(t['b'])} non esiste nel turno"
        ora = [C.get("punti", {}).get(t["a"], 0), C.get("punti", {}).get(t["b"], 0)]
        if ora != t["punti"]: return f"il punteggio è cambiato: {ora[0]}–{ora[1]} invece di {t['punti'][0]}–{t['punti'][1]}"
    return None


# ================================================================ formati nuovi (12/11, Alberto: «voglio video nuovi, idee diverse, basta sempre ste cose»)
FRASI_FISSE = {"partita": 80, "serie": 92, "avvento": 45, "giro": 60, "rari": 45, "citta": 45, "tifo": 50, "indovina": 45, "figurina": 45, "testa_a_testa": 45, "gara_follower": 60, "intruso": 45, "nomi_top": 58, "corsa": 55}  # testi scritti apposta (niente riscrittura dell'IA, che rovinerebbe il «tre, due, uno»)

MANTELLI = {"europeo", "grigio", "nero", "rosso", "bianco", "bicolore", "bicolore_rosso", "calico", "tartarugato", "meticcio"}  # colori, non razze: fuori dal quiz

def _nome_razza(D, t, k):
    for r in D["razze"]["gatti" if t == "gatto" else "cani"]:
        if r[0] == k: return r[1].split(" (")[0].split(" / ")[0]  # «Tricolore (calico)» → «Tricolore»: la voce non legge le parentesi
    return k.replace("_", " ")

def indovina(D, rng, st):
    """Indovina la razza: la sagoma nera, tre secondi, poi la risposta con quanti ce ne sono davvero sulla mappa. Due manche."""
    an = [a for a in D["animali"] if a.get("k") == "animale" and a.get("t") in ("cane", "gatto") and a.get("razza") and a["u"].lower() not in ESCLUSI]
    conta = {}
    for a in an:
        if a["razza"] in MANTELLI: continue
        conta.setdefault((a["t"], a["razza"]), []).append(a)
    fatte = set(st.get("quiz_razze", []))
    cand = [(k, v) for k, v in conta.items() if len(v) >= 6 and f"{k[0]}|{k[1]}" not in fatte]
    if len(cand) < 2: st["quiz_razze"] = []; cand = [(k, v) for k, v in conta.items() if len(v) >= 6]
    cani = [c for c in cand if c[0][0] == "cane"]; gatti = [c for c in cand if c[0][0] == "gatto"]
    scelte = [rng.choice(cani)] + ([rng.choice(gatti)] if gatti else [rng.choice([c for c in cani if c is not cani[0]])])
    st["quiz_razze"] = (list(fatte) + [f"{k[0]}|{k[1]}" for k, _ in scelte])[-60:]
    frasi, tag = [], []
    for i, ((t, k), v) in enumerate(scelte):
        es = sorted(v, key=lambda a: (a["u"].lower() not in D["seguono"], str(a.get("ts", ""))), reverse=False)[0]
        nome_r = _nome_razza(D, t, k); tag.append(es["u"])
        frasi.append(("Indovina la razza: tre, due, uno." if i == 0 else "E questo? Tre, due, uno.",
                      {"tipo": "sagoma", "t": t, "razza_k": k, "seme": rng.randrange(1, 99), "manche": f"{i + 1}/2", "titolo": "INDOVINA LA RAZZA" if i == 0 else "E QUESTO?"}))
        frasi.append((f"{nome_r}! Sulla mappa sono {len(v)}, come {es['n']} di {es['c']}.",
                      {"tipo": "svela", "t": t, "razza_k": k, "seme": frasi[-1][1]["seme"], "razza": nome_r, "riga": f"{len(v)} sulla mappa · come {es['n']} di {es['c']}"}))
    frasi.append(("Quante ne hai indovinate? Rispondi con città e nome del tuo animale.", {"tipo": "chiusura", "testo": "💬 Quante ne hai indovinate?"}))
    (t1, k1), _ = scelte[0]; (t2, k2), _ = scelte[1]
    did = (f"🐾 Indovina la razza! Due sagome, tre secondi ciascuna. Era facile? 🤔\n\n"
           f"Le risposte vere sono sulla mappa di Zampe d'Italia (link in bio): ogni animale è una luce nella sua città.\n"
           f"👇 Scrivi quante ne hai indovinate, con la tua città e il nome del tuo cane o gatto (es. «2 su 2! Treviso, Luna, cane»): il tuo animale si accende sulla mappa col tuo @.\n"
           "➕ Seguici: ogni settimana un quiz nuovo.")
    st["tag_extra"] = tag
    st["copertina"] = None
    st["banner_reel"] = "🤔 Indovini la razza? Rispondi nei commenti 👇"
    st["hashtag"] = "#cani #gatti #razze #quiz #italia #animalidomestici "
    st["senza_bonus"] = True
    return "🤔 INDOVINA LA RAZZA", frasi, did

def figurina_reel(D, rng, st):
    """Le figurine delle Zampe: si apre la bustina e escono due figurine vere, col numero d'arrivo sulla mappa e la rarità."""
    an = sorted((a for a in D["animali"] if a.get("k") == "animale" and a.get("t") in ("cane", "gatto") and _ts(a)), key=lambda a: str(a.get("ts", "")))
    numero = {a["id"]: i + 1 for i, a in enumerate(an)}
    fatte = set(st.get("figurine", []))
    buone = [a for a in an if a["u"].lower() not in ESCLUSI and a["id"] not in fatte]
    recenti = buone[-120:]
    def rar(a):
        r = str(a.get("ruolo", ""))
        if a.get("pres") or a.get("capo") or "Presidente" in r or "Capobranco" in r or "Re " in r: return "leggendaria", r.split("·")[0].strip()[:28] or "Capobranco"
        if r.startswith("Fondatore") or a.get("fondatore"): return "rara", f"Fondatore di {a['c']}"
        return "comune", ""
    cane = next((a for a in sorted(recenti, key=lambda a: (a["u"].lower() not in D["seguono"], rng.random())) if a["t"] == "cane"), None)
    gatto = next((a for a in sorted(recenti, key=lambda a: (a["u"].lower() not in D["seguono"], rng.random())) if a["t"] == "gatto"), None)
    carte = [x for x in (cane, gatto) if x] or recenti[-2:]
    st["figurine"] = (list(fatte) + [a["id"] for a in carte])[-2000:]
    frasi = []
    for i, a in enumerate(carte):
        rz = _nome_razza(D, a["t"], a.get("razza") or ("europeo" if a["t"] == "gatto" else "meticcio")); r, motivo = rar(a)
        frasi.append(((f"Figurina numero {numero[a['id']]}: " if i == 0 else f"E la numero {numero[a['id']]}: ") + f"{a['n']}, {rz.lower()} di {a['c']}.",
                      {"tipo": "figurina", "t": a["t"], "razza_k": a.get("razza") or ("europeo" if a["t"] == "gatto" else "meticcio"), "seme": rng.randrange(1, 99),
                       "nome": a["n"], "comune": a["c"], "razza": rz, "numero": numero[a["id"]], "totale": len(an), "rarita": r, "motivo": motivo, "busta": i == 0}))
    frasi.append(("Vuoi la figurina del tuo animale? Commenta città e nome.", {"tipo": "chiusura", "testo": "🃏 Vuoi la tua figurina? 👇"}))
    st["tag_extra"] = [a["u"] for a in carte]
    elenco = " · ".join(f"Nº {numero[a['id']]} {a['n']} ({a['c']})" for a in carte)
    did = (f"🃏 Le figurine delle Zampe! Ogni animale sulla mappa ha la sua, col numero d'arrivo: oggi {elenco}.\n\n"
           f"Siamo a {len(an)} figurine in tutta Italia. Le rare sono dei Fondatori, le leggendarie di Capobranco e Presidenti.\n"
           "👇 Vuoi la figurina del tuo animale? Commenta qui città, nome e cane o gatto (es. «Treviso, Luna, cane»): entra nella collezione col prossimo numero.\n"
           "➕ Seguici: ogni settimana apriamo una bustina nuova.")
    st["copertina"] = None
    st["banner_reel"] = "🃏 Commenta città e nome: la tua figurina 👇"
    st["hashtag"] = "#cani #gatti #figurine #italia #animalidomestici "
    st["senza_bonus"] = True
    return "🃏 LE FIGURINE", frasi, did

def gara_follower(D, rng, st):
    """La gara dei follower (12/11, Alberto: «una gara di follower»): quale città ci segue di più? Barre vere (chi ha scritto SEGUO, per città),
    il fatto vero della prima città, il totale vero dei follower verso i 2.000, e l'invito: SEGUO con la tua città, 2 punti al tuo paese."""
    import coppa, citta
    S = carica(ROOT / "motore/stato.json", {})
    g = coppa.classifica_follower(S, D["animali"])
    top = g["sempre"][:6]
    if len(top) < 3: raise Salta("troppo poche città con chi ci segue")
    nome = lambda k: k.split("|")[0]
    f1 = (citta.fatto(nome(top[0][0]), top[0][0].split("|")[1]) or {}).get("fatto")
    ore = S.get("follower_ore") or []; tot = ore[-1][1] if ore else (D.get("follower") or {}).get("n")
    (a, na), (b, nb), (c, nc) = [(nome(k), n) for k, n in top[:3]]
    righe = [{"nome": nome(k), "valore": n, **({"nota": f1} if i == 0 and f1 and len(f1) <= 26 else {})} for i, (k, n) in enumerate(top)]
    frasi = [
        ("Quale città ci segue di più?", {"tipo": "gancio", "testo": "Quale città ci segue *di più*?", "sotto": "🏁 La gara dei follower", "icona": "🏁"}),
        (f"{a}{', ' + f1 + ',' if f1 else ''} è prima con {na}. Poi {b} con {nb} e {c} con {nc}.", {"tipo": "barre", "titolo": "🏁 Chi ci segue di più", "righe": righe}),
    ]
    # 15/11: chi ci segue davvero dalle prime città, coi loro animali e il loro @ (taggati: lo ricondividono e la loro città sale)
    sp = scena_padroni(D, st, [x for x in D["animali"] if coppa.chiave(x) in {k for k, _ in top[:3]} and x.get("u", "").lower() in D["seguono"]], f"💛 Grazie a *chi ci segue*")
    if sp: frasi.append((f"Grazie a chi ci segue da {a}, {b} e {c}!", sp))
    if tot and tot < coppa.OBIETTIVO:
        frasi.append((f"Siamo {tot}: a duemila facciamo i fuochi su tutta l'Italia.", {"tipo": "numero", "grande": f"{tot:,}".replace(",", "."), "sotto": f"follower veri · a {coppa.OBIETTIVO:,} i fuochi 🎆".replace(",", ".")}))
    frasi.append(("Seguici e scrivi SEGUO con la tua città: due punti al tuo paese.", {"tipo": "chiusura", "testo": "🏁 SEGUO + la tua città 👇"}))
    did = (f"🏁 La gara dei follower: quale città ci segue di più?\n👑 {a} {na} · 🥈 {b} {nb} · 🥉 {c} {nc}" + (f"\n{a}, {f1}: chi la batte?" if f1 else "") + "\n\n"
           f"👇 Seguici e scrivi SEGUO qui sotto, con la tua città e il nome del tuo cane o gatto (es. «SEGUO, Treviso, Luna, cane»): +2 punti al tuo paese nella Coppa delle Zampe.\n"
           f"👥 Tagga gli amici del tuo paese: ogni amico che ci segue fa salire la tua città."
           + (f"\n🎆 Siamo {tot}: a {coppa.OBIETTIVO} accendiamo i fuochi su tutta la mappa!" if tot and tot < coppa.OBIETTIVO else ""))
    st["banner_reel"] = "🏁 Scrivi SEGUO e la tua città 👇"
    st["copertina"] = None
    st["hashtag"] = "#cani #gatti #italia #campanilismo #animalidomestici "
    st["senza_bonus"] = True
    return "🏁 LA GARA DEI FOLLOWER", frasi, did

# ================================================================ i reel d'impatto (13/11, studio dei numeri: vedi «STUDIO 13/11» in decisioni-reel.md)
# Dallo studio: i nostri reel li vede solo una parte di chi ci segue; per uscire servono video che un estraneo capisce subito,
# guarda fino in fondo (o riguarda) e commenta anche senza conoscere il gioco. Due format: il rompicapo e la classifica dei nomi.
# 13/11 sera, Alberto: «si vede subito che c'era il gatto». Il rompicapo deve essere difficile davvero: 36 cani identici,
# l'intruso ha un solo dettaglio diverso (reel/costruisci.py varia_muso). Chi non lo trova riguarda il video: sono views.
INTRUSI = [  # (dettaglio, titolo, come lo dice la voce)
    ("occhiolino", "Trova il cane che fa l'*occhiolino*", "Trova il cane che fa l'occhiolino"),
    ("triste", "Trova il cane *triste*", "Trova il cane triste"),
    ("lingua", "Trova il cane con la *lingua fuori*", "Trova il cane con la lingua fuori"),
    ("senza_collare", "Trova il cane *senza collare*", "Trova il cane senza collare"),
]
RAZZE_INTRUSO = ["golden", "bassotto", "husky", "labrador_miele", "jack_russell", "pastore_tedesco", "barboncino", "maltese", "chihuahua", "border_collie"]
ORDINALI = ["prima", "seconda", "terza", "quarta", "quinta", "sesta"]

def intruso(D, rng, st):
    """Trova l'intruso: 36 cani uguali, uno ha un dettaglio diverso, cinque secondi veri. Si capisce senza conoscere la pagina; chi non lo trova riguarda."""
    n = st.get("intruso_n", 0); st["intruso_n"] = n + 1
    dettaglio, titolo, detto = INTRUSI[n % len(INTRUSI)]
    razza = RAZZE_INTRUSO[(n * 3 + rng.randrange(len(RAZZE_INTRUSO))) % len(RAZZE_INTRUSO)]
    di_razza = lambda r: [a for a in D["animali"] if a.get("t") == "cane" and a.get("razza") == r]
    if len(padroni(D, st, di_razza(razza))) < 6:  # 15/11: la razza deve avere padroni veri sulla mappa, da mostrare alla fine
        razza = max(RAZZE_INTRUSO, key=lambda r: (len(padroni(D, st, di_razza(r))), rng.random()))
    dove = [rng.randrange(1, 6), rng.randrange(0, 6)]  # mai nella prima riga: troppo facile
    seme = rng.randrange(1, 99)
    sc = {"base": ["cane", razza, seme, "base"], "altro": ["cane", razza, seme, dettaglio], "dove": dove, "nr": 6, "nc": 6}
    tot = sum(1 for a in D["animali"] if a.get("k") == "animale")
    frasi = [
        (f"{detto}. Cinque. Quattro. Tre. Due. Uno.", {"tipo": "intruso", **sc, "titolo": titolo}),
        (f"Eccolo: {ORDINALI[dove[0]]} riga. L'avevi visto?", {"tipo": "intruso_svela", **sc, "titolo": "ECCOLO!", "riga_testo": f"{ORDINALI[dove[0]]} riga, {ORDINALI[dove[1]]} colonna"}),
    ]
    sp = scena_padroni(D, st, di_razza(razza), f"🐾 {_nome_razza(D, 'cane', razza)}: *quelli veri*")
    frasi.append(("E questi sono quelli veri della nostra mappa. In quanti secondi l'hai trovato?", sp) if sp else
                 ("Scrivi in quanti secondi l'hai trovato. Domani è più difficile.", {"tipo": "chiusura", "testo": "⏱️ In quanti secondi? 👇"}))
    did = (f"👀 {detto}: sono 36 e hai 5 secondi. Trovato al primo colpo?\n\n"
           "👇 Scrivi in quanti secondi l'hai trovato (e sii onesto 😄). Poi mandalo a chi dice di avere l'occhio di falco.\n"
           f"🐾 Se hai un cane o un gatto, aggiungi la tua città e il suo nome (es. «3 secondi! Treviso, Luna, cane»): si accende sulla mappa d'Italia con gli altri {tot}.\n"
           "➕ Seguici: domani il rompicapo è più difficile.")
    st["copertina"] = None
    st["banner_reel"] = "⏱️ In quanti secondi l'hai trovato? 👇"
    st["hashtag"] = "#cani #gatti #rompicapo #trovalintruso #quiz #animalidomestici "
    st["senza_bonus"] = True
    return "👀 TROVA L'INTRUSO", frasi, did

def _conta_nomi(D, tipo=None):
    conta, citta, forma = {}, {}, {}
    for a in D["animali"]:
        if a.get("k") != "animale" or (tipo and a.get("t") != tipo): continue
        k = unicodedata.normalize("NFD", a["n"].lower()); k = "".join(ch for ch in k if ch.isalpha())
        if len(k) < 2: continue
        conta[k] = conta.get(k, 0) + 1; citta.setdefault(k, set()).add(a["c"]); forma.setdefault(k, a["n"].strip().title())
    return sorted(((forma[k], n, len(citta[k])) for k, n in conta.items()), key=lambda x: (-x[1], x[0]))

def nomi_top(D, rng, st):
    """I nomi più usati: conto alla rovescia dal quinto al primo, poi «scrivi il nome del tuo: ti rispondiamo con quanti ce ne sono»
    (commenti.py risponde davvero col numero). A rotazione: tutti, solo cani, solo gatti."""
    n = st.get("nomi_n", 0); st["nomi_n"] = n + 1
    tipo, di, emoji = [(None, "di cani e gatti", "🐾"), ("cane", "di cane", "🐶"), ("gatto", "di gatto", "🐱")][n % 3]
    top = _conta_nomi(D, tipo)[:5]
    if len(top) < 5: raise Salta("troppo pochi nomi")
    (n1, k1, c1) = top[0]
    righe = [{"nome": nm, "valore": (None if i == 0 else k)} for i, (nm, k, _) in enumerate(top)]
    diversi = len(_conta_nomi(D, tipo))
    frasi = [
        (f"Il nome {di} più usato in Italia?", {"tipo": "gancio", "testo": f"Il nome {di} *più usato* in Italia?", "sotto": f"{emoji} Il tuo c'è?", "icona": emoji}),
        (f"Quinto {top[4][0]}, quarto {top[3][0]}, terzo {top[2][0]}, secondo {top[1][0]}.", {"tipo": "barre", "titolo": f"{emoji} I nomi più usati", "righe": righe, "conto": True}),
        (f"E al primo posto: {n1}! Sono {k1}, in {c1} città.", {"tipo": "gancio", "testo": f"*{n1}*", "sotto": f"👑 {k1} sulla mappa · in {c1} città", "icona": "👑"}),
    ]
    # 15/11: i {n1} veri, coi loro padroni taggati (chi si vede nel reel lo guarda e lo ricondivide)
    norm = lambda x: "".join(ch for ch in unicodedata.normalize("NFD", x.lower()) if ch.isalpha())
    sp = scena_padroni(D, st, [a for a in D["animali"] if norm(a["n"]) == norm(n1) and (not tipo or a.get("t") == tipo)], f"👑 *{n1}* sulla mappa")
    if sp: frasi.append((f"Eccone alcuni, da {sp['persone'][0]['citta']} a {sp['persone'][-1]['citta']}.", sp))
    frasi.append(("Scrivi il nome del tuo: ti rispondiamo con quanti ce ne sono.", {"tipo": "commento", "testo": "Il mio si chiama…"}))
    did = (f"{emoji} Il nome {di} più usato in Italia? 5° {top[4][0]} · 4° {top[3][0]} · 3° {top[2][0]} · 2° {top[1][0]} · 👑 {n1} ({k1}).\n"
           f"Sulla mappa di Zampe d'Italia ci sono {diversi} nomi diversi.\n\n"
           "👇 Scrivi qui sotto il nome del tuo animale: ti rispondiamo con quanti si chiamano come lui in Italia (e se è l'unico!).\n"
           "🗺️ Aggiungi anche la città (es. «Treviso, Luna, cane») e accendiamo la sua luce.\n➕ Seguici: ogni settimana una classifica nuova.")
    st["copertina"] = None
    st["banner_reel"] = "✍️ Scrivi il nome del tuo: quanti ce ne sono? 👇"
    st["hashtag"] = "#cani #gatti #nomi #nomicani #nomigatti #animalidomestici "
    st["senza_bonus"] = True
    return f"{emoji} I NOMI PIÙ USATI", frasi, did

MESI = ["gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic"]

def corsa(D, rng, st):
    """La corsa a barre (14/11): 20 giorni in 10 secondi, le barre crescono e si sorpassano, coi dati veri della mappa.
    A rotazione: le città, le razze di cane, le regioni. Chi guarda resta per vedere chi vince e tifa per il suo."""
    n = st.get("corsa_n", 0); st["corsa_n"] = n + 1
    an = [a for a in D["animali"] if a.get("k") == "animale" and _ts(a)]
    sogg = n % 3
    if sogg == 0: chiave, gancio, sotto, titolo, unita, emoji = (lambda a: a["c"]), "La città con *più animali* d'Italia?", "giorni in 10 secondi", "🏁 La corsa delle città", "animali", "🏙️"
    elif sogg == 1:
        an = [a for a in an if a.get("t") == "cane" and a.get("razza")]
        chiave, gancio, sotto, titolo, unita, emoji = (lambda a: _nome_razza(D, "cane", a["razza"])), "Il cane *più amato* d'Italia?", "giorni in 10 secondi", "🏁 La corsa delle razze", "cani", "🐶"
    else: chiave, gancio, sotto, titolo, unita, emoji = (lambda a: a.get("r") or ""), "La regione con *più animali*?", "giorni in 10 secondi", "🏁 La corsa delle regioni", "animali", "🗺️"
    giorni = sorted({str(a["ts"])[:10] for a in an})
    if len(giorni) < 6: raise Salta("troppo pochi giorni di dati per una corsa")
    per = {}
    for a in an:
        k = chiave(a)
        if k: per.setdefault(k, {}); per[k][str(a["ts"])[:10]] = per[k].get(str(a["ts"])[:10], 0) + 1
    cum = {k: [] for k in per}
    for k, d in per.items():
        t = 0
        for g in giorni: t += d.get(g, 0); cum[k].append(t)
    dentro = set()  # chi è stato tra i primi sei in almeno un giorno (dal secondo in poi), al massimo dodici
    for i in range(1, len(giorni)):
        dentro |= set(sorted(cum, key=lambda k: (-cum[k][i], k))[:6])
    finale = sorted(dentro, key=lambda k: (-cum[k][-1], k))[:12]
    serie = [{"nome": k, "valori": cum[k]} for k in finale]
    (p1, v1), (p2, v2), (p3, v3) = [(k, cum[k][-1]) for k in finale[:3]]
    etichette = [f"{int(g[8:])} {MESI[int(g[5:7]) - 1]}" for g in giorni]
    art = "il " if sogg == 1 else ""
    frasi = [
        (gancio.replace("*", ""), {"tipo": "gancio", "testo": gancio, "sotto": f"🏁 {len(giorni)} {sotto}", "icona": emoji}),
        (f"Si parte il {int(giorni[0][8:])} {['gennaio','febbraio','marzo','aprile','maggio','giugno','luglio','agosto','settembre','ottobre','novembre','dicembre'][int(giorni[0][5:7]) - 1]}. Guarda chi sale.",
         {"tipo": "corsa", "titolo": titolo, "giorni": etichette, "serie": serie, "pausa": 5.0}),
        (f"Vince {art}{p1} con {v1}. {p2[:1].upper() + p2[1:]} è a {v1 - v2}.", {"tipo": "gancio", "testo": f"*{p1}*", "sotto": f"👑 {v1} {unita} · {p2} a {v1 - v2}", "icona": "👑"}),
    ]
    sp = scena_padroni(D, st, [a for a in an if chiave(a) == p1], f"🏁 Chi ha fatto vincere *{p1}*")  # 15/11: i padroni veri, taggati
    if sp: frasi.append(("Ecco chi l'ha fatta vincere." if sogg != 1 else "Ecco chi l'ha fatto vincere.", sp))
    frasi += [
        (("E la tua città? Scrivi città e nome: falla salire." if sogg != 1 else "E il tuo? Scrivi città, nome e razza: fallo salire."), {"tipo": "commento", "testo": f"{p2 if sogg == 0 else rng.choice(CITTA)}, Luna, cane"}),
    ]
    did = (f"🏁 {titolo[2:]}: {len(giorni)} giorni in 10 secondi. 👑 {p1} {v1} · 🥈 {p2} {v2} · 🥉 {p3} {v3}.\n\n"
           + ("👇 La tua città non c'è, o è troppo indietro? Scrivi qui sotto città, nome e cane o gatto (es. «Treviso, Luna, cane»): ogni animale la fa salire.\n👥 Tagga chi è della tua città!\n"
              if sogg != 1 else "👇 Che cane hai? Scrivi città, nome e razza (es. «Treviso, Luna, golden»): ogni cane fa salire la sua razza.\n")
           + "➕ Seguici: ogni settimana una corsa nuova.")
    st["copertina"] = None
    st["banner_reel"] = "🏁 Scrivi la tua città: falla salire 👇" if sogg != 1 else "🏁 Scrivi città, nome e razza 👇"
    st["hashtag"] = "#cani #gatti #italia #classifica #campanilismo #animalidomestici "
    st["senza_bonus"] = True
    return titolo.upper(), frasi, did

# ================================================================ il tifo (15/11, piano nuovo: ogni reel è una promessa a chi guarda)
# Dalla pagina rivale col nostro stesso gioco: «la tua casa coi colori della tua squadra» = 179.000 views. Chi guarda commenta la sua squadra
# e il suo cane mette la sciarpa sulla mappa (motore/squadre.py, commenti.py). Finché i tifosi sono pochi è il lancio; poi il Campionato delle Zampe.
TIFO_LANCIO = [("juventus", "golden", 21), ("inter", "labrador_miele", 8), ("milan", "jack_russell", 33), ("napoli", "meticcio", 12), ("roma", "bassotto", 5), ("lazio", "volpino", 17)]

def tifo(D, rng, st):
    """Il tuo cane per chi tifa? Lancio: sei cani con la sciarpa delle squadre più tifate; poi la classifica delle tifoserie a quattro zampe."""
    import squadre
    tifosi = [a for a in D["animali"] if a.get("k") == "animale" and a.get("sq") and a["u"].lower() not in ESCLUSI]
    per = {}
    for a in tifosi: per[a["sq"]] = per.get(a["sq"], 0) + 1
    top = sorted(per.items(), key=lambda kv: (-kv[1], kv[0]))
    frasi = [("Il tuo cane per chi tifa?", {"tipo": "gancio", "testo": "Il tuo cane *per chi tifa*?", "sotto": "⚽ Scrivilo qui sotto", "icona": "⚽"})]
    if len(tifosi) < 15 or len(top) < 4:  # il lancio
        an = [{"t": "cane", "razza": r, "seme": sm, "nome": squadre.nome(k), "sq": k, "c": squadre.colori(k)["c"]} for k, r, sm in TIFO_LANCIO]
        frasi += [
            ("Juve, Inter, Milan, Napoli, Roma o Lazio?", {"tipo": "tifosi", "animali": an}),
            ("Scrivi città, nome e squadra: sulla mappa d'Italia mette la sciarpa coi suoi colori.", {"tipo": "commento", "testo": "Luna, forza Napoli ⚽"}),
            ("E domenica il campionato: quale tifoseria ha più cani?", {"tipo": "gancio", "testo": "Il Campionato *delle Zampe*", "sotto": "quale tifoseria ha più cani e gatti?", "icona": "🏆"}),
        ]
        did = ("⚽ Il tuo cane per chi tifa? Juve, Inter, Milan, Napoli, Roma, Lazio… o la squadra della tua città?\n\n"
               "👇 Scrivi qui sotto città, nome e squadra (es. «Napoli, Luna, cane, forza Napoli»): sulla mappa d'Italia il tuo cane o gatto mette la sciarpa coi colori della sua squadra.\n"
               "🏆 Domenica il Campionato delle Zampe: quale tifoseria ha più cani e gatti? Tagga un amico tifoso e fate salire la vostra squadra!")
    else:  # il campionato
        righe = [{"nome": squadre.nome(k), "valore": n} for k, n in top[:6]]
        (k1, n1), (k2, n2) = top[0], top[1]
        frasi.append((f"{squadre.nome(k1)} in testa con {n1} tifosi a quattro zampe. {squadre.nome(k2)} insegue a {n2}.", {"tipo": "barre", "titolo": "🏆 Il Campionato delle Zampe", "righe": righe}))
        sp = scena_padroni(D, st, [a for a in tifosi if a["sq"] == k1], f"⚽ I tifosi *{squadre.nome(k1)}*")
        if sp: frasi.append((f"Ecco chi porta in alto la {squadre.nome(k1)}.", sp))
        frasi.append(("La tua squadra non c'è? Scrivi città, nome e squadra: il tuo cane mette la sciarpa.", {"tipo": "commento", "testo": f"Luna, forza {squadre.nome(top[2][0] if len(top) > 2 else k2)}"[:21]}))
        did = (f"🏆 Il Campionato delle Zampe: quale tifoseria ha più cani e gatti?\n" + " · ".join(f"{i + 1}° {squadre.nome(k)} {n}" for i, (k, n) in enumerate(top[:5])) + "\n\n"
               "👇 La tua squadra è indietro? Scrivi qui sotto città, nome e squadra (es. «Napoli, Luna, cane, forza Napoli»): il tuo cane mette la sciarpa sulla mappa e la tua squadra sale.\n"
               "👥 Tagga un amico tifoso!")
    st["copertina"] = None
    st["banner_reel"] = "⚽ Scrivi città, nome e squadra 👇"
    st["hashtag"] = "#cani #gatti #calcio #seriea #tifosi #juve #inter #milan #napoli #roma #lazio #animalidomestici "
    st["senza_bonus"] = True
    return "⚽ IL TUO CANE TIFA", frasi, did

def rari(D, rng, st):
    """«Solo 2 in tutta Italia: il tuo sarà il 3°?» (15/11, piano nuovo; la pagina rivale: «Solo 3 case così: la tua sarà la 4ª?» 67.600 views).
    Una razza vera con 1–3 cani sulla mappa: chi ne ha uno commenta per diventare il prossimo, i padroni di quelli che ci sono vengono taggati."""
    conta = {}
    for a in D["animali"]:
        if a.get("k") == "animale" and a.get("t") == "cane" and a.get("razza") and not a["razza"].endswith("_mix") and a["razza"] not in ("meticcio",):
            conta.setdefault(a["razza"], []).append(a)
    nomi_r = {r[0]: r[1].split(" (")[0] for r in D["razze"]["cani"]}
    fatti = st.get("rari_fatti", [])
    cand = [(k, v) for k, v in conta.items() if 1 <= len(v) <= 3 and k in nomi_r and k not in fatti]
    if not cand: st["rari_fatti"] = []; cand = [(k, v) for k, v in conta.items() if 1 <= len(v) <= 3 and k in nomi_r]
    if not cand: raise Salta("nessuna razza rara")
    cand.sort(key=lambda kv: (abs(len(kv[1]) - 2), rng.random()))  # meglio «solo 2»
    k, v = cand[0]; st["rari_fatti"] = (fatti + [k])[-60:]
    n = len(v); nome_r = nomi_r[k]; dopo = ["primo", "secondo", "terzo", "quarto"][n]
    chi = " e ".join(f"{a['n']} a {a['c']}" for a in v[:3])
    frasi = [
        (f"Solo {n} in tutta Italia.", {"tipo": "gancio", "testo": f"Solo *{n}* in tutta Italia", "sotto": f"🐾 {nome_r}: il tuo sarà il {dopo}?", "icona": "🐾"}),
        (f"{nome_r}: {'solo ' if n > 1 else 'solo uno, '}{chi}.", {"tipo": "svela", "t": "cane", "razza_k": k, "seme": rng.randrange(1, 99), "razza": nome_r, "riga": f"{n} sulla mappa d'Italia"}),
        (f"Hai un {nome_r}? Scrivi città, nome e razza: diventa il {dopo}.", {"tipo": "commento", "testo": next(t for t in (f"{rng.choice(['Bari', 'Roma', 'Pisa', 'Como', 'Lecce'])}, Rocky, {nome_r.lower()}", f"Rocky, {nome_r.lower()}", f"Rocky, {nome_r.lower().split()[0]}") if len(t) <= 21 or t.count(",") == 1 and " " not in t.split(", ")[1])}),
    ]
    st["tag_extra"] = [a["u"] for a in v if a["u"].lower() not in ESCLUSI]
    did = (f"🐾 Solo {n} {nome_r} in tutta Italia sulla mappa di Zampe d'Italia: {chi}. Il tuo sarà il {dopo}?\n\n"
           f"👇 Hai un {nome_r}? Scrivi qui sotto città, nome e razza (es. «Treviso, Rocky, {nome_r.lower()}»): si accende sulla mappa ed entra nella storia della sua razza.\n"
           f"👥 Tagga chi ha un {nome_r}!")
    st["copertina"] = None
    st["banner_reel"] = f"🐾 Hai un {nome_r}? Scrivi città e nome 👇"
    st["hashtag"] = f"#cani #{re.sub(r'[^a-z]', '', unicodedata.normalize('NFD', nome_r.lower()).encode('ascii', 'ignore').decode())} #razzecanine #animalidomestici "
    st["senza_bonus"] = True
    return f"🐾 SOLO {n} IN ITALIA", frasi, did

def citta_reel(D, rng, st):
    """«Scrivi la tua città: ti diciamo il nome più diffuso lì» (15/11, piano nuovo). Chi guarda commenta anche se non ha mai giocato:
    il bot risponde col dato vero della sua città (commenti.py riga_citta). Qui gli esempi veri delle città più grandi della mappa."""
    norm_ = lambda x: "".join(ch for ch in unicodedata.normalize("NFD", x.lower()) if ch.isalpha())
    per = {}
    for a in D["animali"]:
        if a.get("k") == "animale": per.setdefault((a["c"], a["p"]), []).append(a)
    righe = []
    for (c, p), L in per.items():
        if len(L) < 15: continue
        cn = {}
        for a in L: cn.setdefault(norm_(a["n"]), [a["n"].strip().title(), 0])[1] += 1
        nm, k = max(cn.values(), key=lambda x: (x[1], x[0]))
        if k >= 2: righe.append((len(L), c, nm, k))
    righe.sort(reverse=True)
    if len(righe) < 4: raise Salta("troppo poche città con un nome che si ripete")
    righe = righe[:5]
    frasi = [
        ("Il nome di cane più diffuso nella tua città?", {"tipo": "gancio", "testo": "Il nome più diffuso *nella tua città*?", "sotto": "📍 Scrivi la città: ti rispondiamo", "icona": "📍"}),
        (f"A {righe[0][1]} vince {righe[0][2]}. A {righe[1][1]}, {righe[1][2]}. A {righe[2][1]}, {righe[2][2]}.",
         {"tipo": "classifica", "titolo": "📍 Il nome più diffuso", "righe": [{"nome": c, "valore": f"{nm} ({k})"} for _, c, nm, k in righe]}),
        ("Scrivi la tua città: ti rispondiamo noi, coi numeri veri.", {"tipo": "commento", "testo": rng.choice([c for c in CITTA if c not in {r[1] for r in righe} and len(c) <= 14] or ["Bari"])}),
    ]
    did = ("📍 Qual è il nome di cane più diffuso nella tua città? " + " · ".join(f"{c}: {nm}" for _, c, nm, _ in righe) + "\n\n"
           "👇 Scrivi qui sotto la tua città: ti rispondiamo con il nome più diffuso lì, quanti animali ci sono e la razza più amata (dati veri della mappa).\n"
           "🐾 Se il tuo non c'è ancora, aggiungi nome e cane o gatto (es. «Treviso, Luna, cane»): si accende!")
    st["copertina"] = None
    st["banner_reel"] = "📍 Scrivi la tua città 👇"
    st["hashtag"] = "#cani #gatti #italia #nomicani #campanilismo #animalidomestici "
    st["senza_bonus"] = True
    return "📍 LA TUA CITTÀ", frasi, did

# ================================================================ il Giro d'Italia di Zampa (15/11, Alberto: «reel diversi ogni giorno, un'idea tua»)
# Zampa, il cagnolino della mappa con la sciarpa tricolore, fa una tappa al giorno in un paese vero. Ogni episodio è diverso:
# il paese 3D con il tempo e la luce di quel giorno, il suo fatto vero, gli animali veri che lo accolgono (padroni taggati).
# La tappa dopo la scelgono i commenti sotto la tappa (commenti.py giro_voto): un motivo per commentare e per seguire la serie.
def giro(D, rng, st):
    import citta
    P = carica(ROOT / "motore/pubblicati.json", [])
    fatte = sum(1 for x in P if x.get("tipo") == "REELS" and "-giro." in x.get("media", ""))
    n = fatte + 1
    storia = st.get("giro_storia", [])[:fatte]  # solo le tappe uscite davvero (le anteprime non contano)
    visti = {x["k"] for x in storia}
    an = [a for a in D["animali"] if a.get("k") == "animale" and "lat" in a]
    per = {}
    for a in an: per.setdefault(f"{a['c']}|{a.get('p', '')}", []).append(a)
    voti = {}
    for v in carica(ROOT / "motore/stato.json", {}).get("giro", {}).get("voti", []):
        if v.get("tappa") == fatte and v["k"] in per: voti[v["k"]] = voti.get(v["k"], 0) + 1
    scelta = next((k for k in sorted(voti, key=lambda k: -voti[k]) if k not in visti), None)
    if not scelta:  # la prima tappa, o nessun voto valido: il paese più vivo degli ultimi giorni che Zampa non ha ancora visto
        recenti = {}
        for k, L in per.items():
            if k in visti or len(L) < 5: continue
            recenti[k] = sum(1 for a in L if str(a.get("ts", ""))[:10] >= (ORA.date() - timedelta(days=7)).isoformat()) * 3 + len(L)
        if not recenti: raise Salta("nessun paese per la tappa")
        scelta = max(recenti, key=lambda k: (recenti[k], rng.random()))
    L = per[scelta]; c, pv = L[0]["c"], L[0].get("p", "")
    lat, lng = sum(a["lat"] for a in L) / len(L), sum(a["lng"] for a in L) / len(L)
    nv = voti.get(scelta, 0)
    fatto = (citta.fatto(c, pv) or {}).get("fatto")
    st["giro_storia"] = storia + [{"k": scelta, "c": c, "lat": lat, "lng": lng, "data": ORA.date().isoformat()}]
    st["giro_info"] = {"tappa": n, "c": c, "p": pv, "lat": lat, "lng": lng, "storia": st["giro_storia"][-30:]}
    st["intro_3d"] = {"comune": c, "nome": ""}
    apri = (f"Parte il Giro d'Italia di Zampa! Prima tappa: {c}." if n == 1 else
            f"Tappa {n} del Giro d'Italia di Zampa: avete votato in {nv}, oggi arriva a {c}!" if nv else f"Tappa {n} del Giro d'Italia di Zampa: oggi arriva a {c}!")
    riga = fatto if fatto and len(fatto) <= 40 else (f"scelta da {nv} voti" if nv else f"{len(L)} animali sulla mappa")
    frasi = [(apri, {"tipo": "tappa", "tappa": n, "comune": c, "riga": riga})]
    giro_punti = [{"lng": x["lng"], "lat": x["lat"], "testo": f"Tappa {i + 1} · {x['c']}"} for i, x in enumerate(storia[-4:], start=max(0, len(storia) - 4))]
    frasi.append(((f"{c}, {fatto}." if fatto else f"A {c} ci sono già {len(L)} animali.") + (" Ecco la strada fatta finora." if storia else ""),
                  {"tipo": "luce", "centro": [lng, lat], "intorno": _intorno(D, {"lat": lat, "lng": lng}), "punti": giro_punti + [{"lng": lng, "lat": lat, "acceso": False, "testo": f"Tappa {n} · {c}"}]}))
    sp = scena_padroni(D, st, L, f"🐾 Accolgono Zampa a *{c}*")
    if sp:
        nomi = [x["nome"] for x in sp["persone"][:3]]
        frasi.append((f"Ad accoglierlo: {nomi[0]}, {nomi[1]} e {nomi[2]}.", sp))
    altri = sorted((k for k in per if k not in visti and k != scelta and len(per[k]) >= 5), key=lambda k: -len(per[k]))[:20]
    es = rng.choice([per[k][0]["c"] for k in altri if len(per[k][0]["c"]) <= 14] or ["Lecce"])
    frasi.append(("Dove va domani? Scrivi la tua città: vince la più commentata.", {"tipo": "commento", "testo": es}))
    did = (f"🗺️ Il Giro d'Italia di Zampa · Tappa {n}: {c}" + (f", {fatto}" if fatto else "") + "!\n"
           + (f"Scelta da voi con {nv} voti. " if nv else "") + (f"🐾 Ad accoglierlo: " + ", ".join(f"{x['nome']} (@{x['utente']})" for x in sp["persone"][:5]) + ".\n" if sp else "")
           + "\n👇 Dove va domani? Scrivi qui sotto la tua città: Zampa arriva in quella più commentata. Fai votare gli amici della tua città 👥\n"
           "➕ Seguici per non perdere la prossima tappa.")
    st["copertina"] = None
    st["banner_reel"] = "🗺️ Dove va domani? Scrivi la tua città 👇"
    st["hashtag"] = "#cani #gatti #italia #viaggio #borghi #animalidomestici "
    st["senza_bonus"] = True
    return f"🗺️ GIRO DI ZAMPA · TAPPA {n}", frasi, did

def scelta_13():
    """15/11 sera: alle 13 ogni giorno un formato diverso (la sera c'è il Giro d'Italia di Zampa)."""
    return ["testa_a_testa", "intruso", "citta", "rari", "nomi_top", "corsa"][(ORA.date() - date(2026, 11, 17)).days % 6]

# ================================================================ il Calendario dell'Avvento delle Zampe (15/11, approvato da Alberto; 1–24 dicembre)
# Ogni giorno si apre una casella: dentro c'è un animale vero, estratto tra chi ha commentato il giorno prima (commenti.py: stato «bonus»),
# che vince un regalo di Natale del negozio sulla mappa (cappello, sciarpa, alberello). Un motivo per commentare ogni giorno di dicembre.
PREMI_AVVENTO = [("cappello", "il cappello di Babbo Natale 🎅"), ("sciarpa", "la sciarpa di Natale 🧣"), ("albero", "l'alberello con le lucine 🎄")]

def avvento(D, rng, st):
    cal = st.get("avvento", {})
    g = ORA.day if ORA.month == 12 and 1 <= ORA.day <= 24 else min(24, len(cal) + 1)  # fuori da dicembre (prove): la casella dopo
    gia = {x["u"].lower() for x in cal.values()}
    stato = carica(ROOT / "motore/stato.json", {})
    ieri = {(ORA.date() - timedelta(days=d)).isoformat() for d in (0, 1)}
    chi = sorted(u for u, d in stato.get("bonus", {}).items() if d in ieri and u not in ESCLUSI and u not in gia)
    an = [a for a in D["animali"] if a.get("k") == "animale" and a.get("t") in ("cane", "gatto") and a["u"].lower() not in ESCLUSI and a["u"].lower() not in gia]
    per = {}
    for a in sorted(an, key=lambda a: -a.get("pt", 0)): per.setdefault(a["u"].lower(), a)
    cand = [per[u] for u in chi if u in per] or sorted(an, key=lambda a: str(a.get("ts", "")), reverse=True)[:50]
    if not cand: raise Salta("nessuno da estrarre per il calendario")
    a = random.Random(f"avvento-{ORA.date().isoformat()}").choice(cand)  # estrazione del giorno: sempre la stessa per la stessa data
    premio, premio_n = PREMI_AVVENTO[(g - 1) % 3]
    seme = rng.randrange(1, 99); rz = a.get("razza") or ("europeo" if a["t"] == "gatto" else "meticcio")
    cal[str(g)] = {"u": a["u"], "id": a["id"], "t": a["t"], "razza": rz, "seme": seme, "n": a["n"], "c": a["c"], "premio": premio}
    st["avvento"] = cal
    st["avvento_info"] = {"giorno": g, "id": a["id"], "premio": premio}
    aperte = {k: {"t": x["t"], "razza": x["razza"], "seme": x["seme"]} for k, x in cal.items() if int(k) < g}
    nomi_r = {r[0]: r[1].split(" (")[0] for r in D["razze"]["cani"] + D["razze"]["gatti"]}
    frasi = [
        (f"Casella {g} del Calendario delle Zampe: chi c'è dentro?", {"tipo": "avvento", "giorno": g, "aperte": aperte, "nuova": {"t": a["t"], "razza": rz, "seme": seme}}),
        (f"C'è {a['n']}, di {a['c']}! In regalo {premio_n.rsplit(' ', 1)[0]}, sulla mappa.",
         {"tipo": "figurina", "t": a["t"], "razza_k": rz, "seme": seme, "nome": a["n"], "comune": a["c"], "razza": nomi_r.get(rz, a["t"]), "numero": g, "totale": 24,
          "rarita": "leggendaria", "motivo": {"cappello": "🎁 Cappello", "sciarpa": "🎁 Sciarpa", "albero": "🎁 Alberello"}[premio], "busta": True}),
        (f"Domani si apre la casella {g + 1}: commenta oggi città e nome per esserci dentro." if g < 24 else "Buon Natale da tutti gli animali d'Italia!",
         {"tipo": "commento", "testo": "Treviso, Luna, cane"}),
    ]
    st["tag_extra"] = [a["u"]]
    did = (f"🎄 Il Calendario dell'Avvento delle Zampe · Casella {g}: c'è {a['n']} di {a['c']} (@{a['u']})! In regalo {premio_n}, sulla mappa d'Italia.\n\n"
           + (f"👇 Domani si apre la casella {g + 1}: dentro c'è uno di voi. Commenta oggi qui sotto città e nome del tuo cane o gatto (es. «Treviso, Luna, cane»): chi commenta entra nell'estrazione.\n"
              "👥 Tagga gli amici: più siete, più caselle per la vostra città!" if g < 24 else "🎅 Buon Natale da tutti gli animali di Zampe d'Italia!"))
    st["copertina"] = None
    st["banner_reel"] = "🎄 Commenta oggi: domani tocca a te? 👇"
    st["hashtag"] = "#cani #gatti #natale #calendariodellavvento #avvento #animalidomestici "
    st["senza_bonus"] = True
    return f"🎄 CASELLA {g}", frasi, did

# ================================================================ «Paolino ha 30 giorni per trovare casa» (prima si chiamava Zampa; il nome l'ha scelto Alberto) (15/11, Alberto: «facciamo il cane, fai già un reel»)
# Una serie a puntate con un protagonista: Paolino, cane di canile buffo e disastroso, ha 30 giorni per trovare una famiglia prima di Natale.
# In alto i contatori (GIORNI che mancano, FAMIGLIA in %): la famiglia sale con i commenti veri della serie (ogni commento lo avvicina a casa).
# Ogni puntata: cosa fa oggi, la sorpresa comica, e la scelta per domani (due strade): decide chi commenta (commenti.py serie_voto).
SERIE_OPZIONI = {  # chiave: (emoji, come si scrive sulla carta, parola da commentare)
    "bagno": ("🛁", "IL BAGNO", "BAGNO"), "veterinario": ("🩺", "IL VETERINARIO", "VETERINARIO"), "colloquio": ("📝", "IL COLLOQUIO", "COLLOQUIO"),
    "tv": ("📺", "IN TV", "TV"), "concorso": ("🏆", "IL CONCORSO", "CONCORSO"), "fuga": ("🏃", "LA FUGA", "FUGA"),
    "piazza": ("🎄", "LA FESTA IN PIAZZA", "PIAZZA"), "agility": ("🚧", "L'AGILITY", "AGILITY"), "micia": ("🐱", "MICIA", "MICIA"), "alexa": ("💘", "ALEXA AL PARCO", "ALEXA"),
    "casa": ("🏠", "LA FAMIGLIA", "CASA"),  # 5/12: il finale
}
# 16/11, Alberto: «quello che mi hai detto di fare non mi piace… fai te la scelta». Puntate nuove con un cast fisso (come la nonna e i dentisti di Ugo):
# Nonna Pina (volontaria anziana che lo vizia), il direttore Gino (sempre arrabbiato), Micia (la gatta che comanda il canile).
# Ogni puntata: 3 foto diverse (posto, azione, sorpresa finale che cresce fino all'assurdo) + la foto della scelta.
SERIE_PUNTATE = {  # titolo, sfondo, muso, sporco dopo, frasi (voce, testo grande, oggetti)
    "casa": ("HA TROVATO CASA", "canile", "felice", False, []),  # 5/12: il finale (solo a cartone)
    "inizio": ("30 GIORNI PER TROVARE CASA", "canile", "triste", True, [
        ("Questo è Paolino. Vive in un canile, ha le pulci e un alito terribile.", "PAOLINO, 4 ANNI, PULCI", []),
        ("Ha trenta giorni per trovare una famiglia prima di Natale. Oggi ha provato a farsi bello per la foto…", "LA FOTO PER L'ADOZIONE", []),
        ("e ha mangiato la macchina fotografica.", "HA MANGIATO LA MACCHINA FOTOGRAFICA", [])]),
    "bagno": ("IL BAGNO", "bagno", "lingua", False, [  # 16/11: il testo segue le foto vere (Paolino felice nella vasca, poi la fuga)
        ("Avete scelto il bagno. Nonna Pina ha preparato la vasca, e Paolino sembrava felicissimo…", "SEMBRAVA FELICE…", []),
        ("finché non ha visto la spugna. È scappato insaponato per tutto il paese!", "È SCAPPATO INSAPONATO", []),
        ("Ha allagato il canile. Sono arrivati i pompieri.", "SONO ARRIVATI I POMPIERI", [])]),
    "veterinario": ("IL VETERINARIO", "veterinario", "triste", True, [
        ("Avete scelto il veterinario. Il direttore Gino l'ha portato in braccio. Quaranta chili.", "40 CHILI IN BRACCIO", []),
        ("Il veterinario ha preso lo stetoscopio… e Paolino se l'è mangiato.", "SI È MANGIATO LO STETOSCOPIO", []),
        ("Adesso il battito del cuore si sente… dalla pancia.", "IL CUORE SI SENTE DALLA PANCIA", [])]),
    "colloquio": ("IL COLLOQUIO", "casa", "occhiolino", True, [
        ("Avete scelto il colloquio. Una famiglia vuole conoscere Paolino. Alle dieci, in ufficio.", "COLLOQUIO ALLE 10:00", []),
        ("La famiglia è entrata. Paolino si è seduto sulla loro sedia.", "SI È SEDUTO AL POSTO LORO", []),
        ("Poi si è mangiato il modulo di adozione. Già firmato.", "SI È MANGIATO IL MODULO", [])]),
    "tv": ("IN TV", "strada", "occhiolino", True, [
        ("Avete scelto la TV. Il telegiornale fa un servizio sul canile, e Paolino è la star.", "PAOLINO IN TV", []),
        ("In diretta, davanti a tutta la regione…", "IN DIRETTA", []),
        ("ha rubato il microfono ed è scappato con la giornalista dietro.", "HA RUBATO IL MICROFONO", [])]),
    "concorso": ("IL CONCORSO", "casa", "occhiolino", True, [
        ("Avete scelto il concorso. Nonna Pina l'ha iscritto di nascosto al concorso di bellezza.", "ISCRITTO DI NASCOSTO", []),
        ("Gli avversari: barboncini profumati e un levriero col fiocco.", "GLI AVVERSARI", []),
        ("Ha vinto. Premio speciale: il più puzzolente.", "VINCE: IL PIÙ PUZZOLENTE", [])]),
    "fuga": ("LA FUGA", "strada", "lingua", True, [
        ("Avete scelto la fuga. Stamattina il box di Paolino era vuoto.", "IL BOX È VUOTO", []),
        ("Il direttore Gino l'ha cercato in tutto il paese.", "CERCATO OVUNQUE", []),
        ("L'hanno trovato al bar. Seduto al tavolino, con un cornetto.", "AL BAR CON UN CORNETTO", [])]),
    "piazza": ("LA FESTA IN PIAZZA", "notte", "occhiolino", True, [
        ("Avete scelto la piazza. Festa di Natale, e Paolino è l'ospite d'onore.", "OSPITE D'ONORE", []),
        ("Il sindaco sta per accendere le luci dell'albero…", "IL SINDACO ACCENDE LE LUCI", []),
        ("Paolino ha tirato una pallina. È caduto l'albero.", "È CADUTO L'ALBERO", [])]),
    "agility": ("L'AGILITY", "parco", "lingua", True, [
        ("Avete scelto l'agility. Ostacoli, slalom e tunnel.", "PERCORSO DI AGILITY", []),
        ("Ostacolo: abbattuto. Slalom: saltato.", "OSTACOLI SUPERATI: 0", []),
        ("Nel tunnel si è incastrato. Ci sono voluti tre volontari e il direttore Gino.", "INCASTRATO NEL TUNNEL", [])]),
    "micia": ("MICIA", "canile", "triste", True, [
        ("Avete scelto Micia. Micia comanda il canile, e oggi ha deciso: la cuccia di Paolino è sua.", "MICIA COMANDA", []),
        ("Paolino ha provato ad abbaiare. Micia l'ha guardato.", "LO SGUARDO DI MICIA", []),
        ("Paolino ha dormito fuori. Nonna Pina gli ha portato la coperta.", "HA DORMITO FUORI", [])]),
    "alexa": ("ALEXA AL PARCO", "parco", "occhiolino", True, [  # la fidanzata: il nome l'ha scelto Alberto (16/11)
        ("Avete scelto Alexa. Al parco Paolino ha visto Alexa, e si è innamorato.", "COLPO DI FULMINE", []),
        ("Si è sistemato il collare, si è pettinato con la zampa…", "SI FA BELLO", []),
        ("e le ha portato un regalo: un bastone. Gigante.", "UN BASTONE GIGANTE", [])]),
}
SERIE_ORDINE = ["fuga", "colloquio", "tv", "concorso", "alexa", "micia", "piazza", "agility", "bagno", "veterinario"]
SERIE_INIZIO = date(2026, 11, 16)
# 15/11, Alberto: «più grafiche, più scritte dentro il video, sembra troppo piatto». Ai lati di Paolino (mai sopra): etichette con la freccia
# verso di lui, e la scritta da fumetto del momento comico. Per scena: (etichette, scritta da fumetto o None)
E = lambda t, e, lato="d", y=820: {"t": t, "e": e, "lato": lato, "y": y}
X = lambda t, lato="d", y=700, t0=0.4: {"t": t, "lato": lato, "y": y, "t0": t0}
SERIE_GRAFICHE = {
    "inizio": [([E("PULCI: 37", "🪳", "s", 760), E("ALITO: 10/10", "☠️", "d", 1010)], None),
               ([E("FOTO PER L'ADOZIONE", "📸", "d", 760), E("POSA DA STAR", "⭐", "d", 1000)], None),
               ([E("MACCHINA FOTOGRAFICA: 0", "📷", "s", 1080), E("PAOLINO: 1", "🐶", "d", 1180)], X("CRUNCH!", "d", 560, 0.2)), ([E("VOTA NEI COMMENTI", "👇", "s", 1080), E("+1 FAMIGLIA A COMMENTO", "🏠", "d", 1180)], None)],
    "bagno": [([E("ULTIMO BAGNO: 4 ANNI FA", "🛁", "s", 760), E("NONNA PINA: PRONTA", "👵", "d", 1000)], None),
              ([E("SAPONE: TUTTO", "🫧", "s", 820), E("DIREZIONE: IL PAESE", "🏃", "d", 1060)], X("FUGA!", "d", 560)),
              ([E("CANILE: ALLAGATO", "🌊", "s", 820), E("POMPIERI: 2", "🚒", "d", 1060)], X("SPLASH!", "d", 560)), ([E("VOTA NEI COMMENTI", "👇", "s", 1080), E("+1 FAMIGLIA A COMMENTO", "🏠", "d", 1180)], None)],
    "veterinario": [([E("PESO: 40 KG", "⚖️", "s", 820), E("DIRETTORE GINO: K.O.", "😤", "d", 1060)], None),
                    ([E("STETOSCOPIO: 0", "🩺", "s", 820), E("PAOLINO: 1", "🐶", "d", 1060)], X("GULP!", "d", 560)),
                    ([E("BATTITO: DALLA PANCIA", "💓", "s", 820), E("VETERINARIO: CONFUSO", "😵", "d", 1060)], None), ([E("VOTA NEI COMMENTI", "👇", "s", 1080), E("+1 FAMIGLIA A COMMENTO", "🏠", "d", 1180)], None)],
    "colloquio": [([E("CRAVATTA: PRESA", "👔", "s", 820), E("NERVOSISMO: 100%", "😬", "d", 1060)], None),
                  ([E("POSTO: SBAGLIATO", "🪑", "s", 820), E("FAMIGLIA: IN PIEDI", "🧍", "d", 1060)], X("OPS!", "d", 560)),
                  ([E("MODULO: MANGIATO", "📝", "s", 820), E("FIRMA: DIGERITA", "✍️", "d", 1060)], X("GNAM!", "d", 560)), ([E("VOTA NEI COMMENTI", "👇", "s", 1080), E("+1 FAMIGLIA A COMMENTO", "🏠", "d", 1180)], None)],
    "tv": [([E("TELEGIORNALE", "📺", "s", 820), E("STAR: PAOLINO", "⭐", "d", 1060)], None),
           ([E("IN DIRETTA", "🔴", "s", 820), E("SPETTATORI: TANTISSIMI", "👀", "d", 1060)], None),
           ([E("MICROFONO: RUBATO", "🎤", "s", 820), E("GIORNALISTA: DI CORSA", "🏃‍♀️", "d", 1060)], X("FUGA!", "d", 560)), ([E("VOTA NEI COMMENTI", "👇", "s", 1080), E("+1 FAMIGLIA A COMMENTO", "🏠", "d", 1180)], None)],
    "concorso": [([E("ISCRITTO DA: NONNA PINA", "👵", "s", 820), E("PROFUMO: NESSUNO", "🙊", "d", 1060)], None),
                 ([E("BARBONCINI: 6", "🐩", "s", 820), E("LEVRIERI COL FIOCCO: 1", "🎀", "d", 1060)], None),
                 ([E("PREMIO: IL PIÙ PUZZOLENTE", "🏆", "s", 820), E("GIURIA: SENZA FIATO", "🤢", "d", 1060)], X("VITTORIA!", "d", 560)), ([E("VOTA NEI COMMENTI", "👇", "s", 1080), E("+1 FAMIGLIA A COMMENTO", "🏠", "d", 1180)], None)],
    "fuga": [([E("BOX: VUOTO", "🚪", "s", 820), E("CIOTOLA: ROVESCIATA", "🥣", "d", 1060)], X("DOV'È?!", "d", 560)),
             ([E("CERCATO DA: GINO", "🔦", "s", 820), E("PAESE: TUTTO", "🏘️", "d", 1060)], None),
             ([E("TROVATO: AL BAR", "☕", "s", 820), E("CORNETTO: ALLA CREMA", "🥐", "d", 1060)], X("TROVATO!", "d", 560)), ([E("VOTA NEI COMMENTI", "👇", "s", 1080), E("+1 FAMIGLIA A COMMENTO", "🏠", "d", 1180)], None)],
    "piazza": [([E("OSPITE D'ONORE", "🎄", "s", 820), E("CAPPELLINO: DI NATALE", "🎅", "d", 1060)], None),
               ([E("SINDACO: PRONTO", "🎗️", "s", 820), E("PALLINE: TROPPO BELLE", "🔴", "d", 1060)], None),
               ([E("ALBERO: GIÙ", "🎄", "s", 820), E("SINDACO: SENZA PAROLE", "😶", "d", 1060)], X("CRASH!", "d", 560)), ([E("VOTA NEI COMMENTI", "👇", "s", 1080), E("+1 FAMIGLIA A COMMENTO", "🏠", "d", 1180)], None)],
    "agility": [([E("OSTACOLI: 5", "🚧", "s", 820), E("ALLENAMENTO: MAI", "😅", "d", 1060)], None),
                ([E("OSTACOLI SUPERATI: 0", "❌", "s", 820), E("SLALOM: SALTATO", "🙈", "d", 1060)], X("BOOM!", "d", 560)),
                ([E("TUNNEL: TROPPO STRETTO", "🌀", "s", 820), E("VOLONTARI: 3 + GINO", "💪", "d", 1060)], X("TIRATE!", "d", 560)), ([E("VOTA NEI COMMENTI", "👇", "s", 1080), E("+1 FAMIGLIA A COMMENTO", "🏠", "d", 1180)], None)],
    "micia": [([E("CUCCIA: OCCUPATA", "🏠", "s", 820), E("PADRONA: MICIA", "🐱", "d", 1060)], None),
              ([E("ABBAIO: 1", "🐶", "s", 820), E("SGUARDO DI MICIA: LETALE", "😾", "d", 1060)], X("MIAO.", "d", 560)),
              ([E("NOTTE: FUORI", "🌙", "s", 820), E("COPERTA: DI NONNA PINA", "👵", "d", 1060)], None), ([E("VOTA NEI COMMENTI", "👇", "s", 1080), E("+1 FAMIGLIA A COMMENTO", "🏠", "d", 1180)], None)],
    "alexa": [([E("ALEXA AL PARCO", "🌳", "s", 820), E("CUORE: IMPAZZITO", "💘", "d", 1060)], None),
             ([E("COLLARE: SISTEMATO", "✨", "s", 820), E("PETTINATURA: CON LA ZAMPA", "🐾", "d", 1060)], None),
             ([E("REGALO: UN BASTONE", "🪵", "s", 820), E("MISURA: GIGANTE", "📏", "d", 1060)], X("PER TE!", "d", 560)), ([E("VOTA NEI COMMENTI", "👇", "s", 1080), E("+1 FAMIGLIA A COMMENTO", "🏠", "d", 1180)], None)],
}
SERIE_GRAFICHE_SOLITE = [([E("GIORNO DIFFICILE", "😅", "s", 820)], None), ([E("COLPO DI SCENA", "🎬", "d", 900)], None), ([], X("NOOO!", "d", 560)),
                         ([E("VOTA NEI COMMENTI", "👇", "s", 1080), E("+1 FAMIGLIA A COMMENTO", "🏠", "d", 1180)], None)]

# 16/11 sera, Alberto dopo il Giorno 1 con le foto: «è un flop, dovevamo farlo in grafica animata come gli altri» (col video di una puntata di Ugo).
# Da qui Paolino è un cartone: le pose e il cast li ha disegnati Alberto con ChatGPT (reel/assets/paolino), gli sfondi sono in reel/modello/scene.py.
# Come la puntata di Ugo: il numero gigante dei giorni, «AVETE SCELTO» col voto in percentuale, «PAROLE VOSTRE» (il commento di un follower,
# senza nome), poi la storia che cresce fino all'assurdo con nuvolette ed etichette storte, e alla fine la scelta per domani.
# Per scena: (voce, scena). Le posizioni: x, y = centro dei piedi; le scritte stanno sopra (y < 1100) o ai lati, la fascia 1150-1300 è dei sottotitoli.
A = lambda img, x=540, y=1670, h=740, anim=("pop", "respira"), **k: {"img": img, "x": x, "y": y, "h": h, "anim": list(anim), **k}
ET = lambda t, c="giallo", x=60, y=420, r=-4, z=64, t0=0.3: {"t": t, "c": c, "x": x, "y": y, "r": r, "z": z, "t0": t0}
NV = lambda t, x=80, y=600, w=460, coda="sx", t0=0.5: {"t": t, "x": x, "y": y, "w": w, "coda": coda, "t0": t0}
SERIE_CARTONE = {
    "casa": [  # 5/12: il finale prima di Natale, coi disegni che ci sono già (la famiglia del colloquio torna a prenderlo)
        ("Stamattina al canile suona il campanello.",
         {"sfondo": "canile", "attori": [A("dolce", 540, 1680, 720, ("pop", "respira"), t0=0.2)],
          "etichette": [ET("DIN DON!", "giallo", 60, 330, -4, 64, 0.3)], "sfx": {"t": "CHI È?", "x": 600, "y": 700, "t0": 0.9}}),
        ("È la famiglia del colloquio. Hanno letto tutti i vostri commenti.",
         {"sfondo": "canile", "attori": [A("famiglia", 800, 1690, 860, ("entra_dx",), flip=True), A("felice", 300, 1680, 740, ("pop", "salta"), t0=0.5)],
          "etichette": [ET("È TORNATA LA FAMIGLIA", "rosa", 60, 330, -4, 60, 0.3), ET("COMMENTI: LETTI TUTTI", "verde", 500, 600, 5, 52, 1.1)]}),
        ("Nonna Pina piange. Anche il direttore Gino, ma dice che è il raffreddore.",
         {"sfondo": "canile", "attori": [A("nonna", 250, 1680, 940, ("respira",)), A("felice", 790, 1670, 740, ("pop", "salta"), t0=0.4)],
          "oggetti": [{"e": "💧", "x": 330, "y": 820, "z": 90, "t0": 0.7}], "etichette": [ET("NONNA PINA: IN LACRIME", "blu", 60, 330, -4, 58, 0.3)]}),
        ("Paolino ha trovato casa. Per Natale. Grazie a voi.",
         {"sfondo": "parco", "attori": [A("famiglia", 800, 1690, 860, ("respira",), flip=True), A("felice", 300, 1680, 740, ("pop", "salta"), t0=0.3)],
          "oggetti": [{"e": "🏠", "x": 470, "y": 760, "z": 170, "t0": 0.6}, {"e": "🎄", "x": 140, "y": 900, "z": 120, "t0": 0.9}, {"e": "💛", "x": 820, "y": 860, "z": 120, "t0": 1.1, "vola": True}],
          "etichette": [ET("FAMIGLIA: 100%", "verde", 60, 330, -4, 66, 0.3)], "sfx": {"t": "A CASA!", "x": 560, "y": 560, "t0": 1.3}}),
    ],
    "inizio": [  # 16/11 sera, Alberto: «rifacciamo tutto da capo e domani usciamo di nuovo col cartone»
        ("Questo è Paolino. Ha trenta giorni per trovare casa.",
         {"sfondo": "canile", "numero": {"n": 30, "sotto": "PER TROVARE CASA"}, "attori": [A("triste", 540, 1680, 740, ("pop", "respira"), t0=0.2)],
          "etichette": [ET("PAOLINO", "rosso", 40, 900, -6, 70, 0.7), ET("4 ANNI", "giallo", 800, 960, 6, 56, 1.0)]}),
        ("Vive in un canile. Ha le pulci e un alito terribile.",
         {"sfondo": "canile", "attori": [A("triste", 540, 1680, 780, ("pop", "respira"))],
          "oggetti": [{"e": "🪰", "x": 300, "y": 840, "z": 90, "t0": 0.6, "vola": True}, {"e": "🪰", "x": 700, "y": 780, "z": 80, "t0": 0.9, "vola": True}],
          "etichette": [ET("PULCI: 37", "verde", 60, 330, -5, 64, 0.4), ET("ALITO: 10/10", "rosso", 600, 560, 5, 64, 1.4)]}),
        ("Oggi Nonna Pina gli fa la foto per l'adozione.",
         {"sfondo": "canile", "attori": [A("nonna", 250, 1680, 940, ("entra_sx",)), A("felice", 790, 1670, 740, ("pop", "salta"), t0=0.4)],
          "oggetti": [{"e": "📷", "x": 330, "y": 900, "z": 150, "t0": 0.5}], "nuvole": [NV("SORRIDI, TESORO!", 50, 520, 460, "sx", 0.8)],
          "etichette": [ET("FOTO PER L'ADOZIONE", "giallo", 330, 330, -4, 58, 0.3)]}),
        ("Paolino si mangia la macchina fotografica.",
         {"sfondo": "canile", "attori": [A("nonna", 250, 1680, 940, ()), A("felice", 790, 1670, 740, ("pop", "salta"))],
          "sfx": {"t": "CRUNCH!", "x": 560, "y": 520, "t0": 0.4}, "nuvole": [NV("LA MIA MACCHINA!", 50, 560, 460, "sx", 1.0)],
          "etichette": [ET("MACCHINA FOTOGRAFICA: 0", "rosso", 60, 330, -4, 56, 0.8)]}),
        ("Nonna Pina sviene. Paolino fa gli occhi dolci.",
         {"sfondo": "canile", "attori": [A("nonna", 250, 1680, 940, ("cade",), t1=0.3, verso=84, scala=0.8), A("dolce", 790, 1670, 720, ("pop", "respira"), t0=0.9)],
          "etichette": [ET("NONNA PINA: K.O.", "rosso", 60, 330, -4, 60, 0.5)], "sfx": {"t": "TONF!", "x": 560, "y": 560, "t0": 0.4}}),
        ("Da domani la sua storia la decidete voi.",
         {"sfondo": "canile", "attori": [A("dolce", 540, 1680, 760, ("pop", "respira"))],
          "etichette": [ET("DECIDETE VOI", "giallo", 230, 520, -4, 110, 0.3), ET("OGNI COMMENTO = PIÙ FAMIGLIA", "verde", 110, 760, 3, 52, 1.0)]}),
    ],
    "bagno": [
        ("Nonna Pina prepara la vasca. Paolino è felicissimo…",
         {"sfondo": "bagno", "attori": [A("nonna", 250, 1680, 940, ("entra_sx",)), A("felice", 800, 1670, 740, ("pop", "salta"), t0=0.4)],
          "etichette": [ET("PRIMO BAGNO DA 4 ANNI", "giallo", 330, 330, -4, 58, 0.3)], "nuvole": [NV("VIENI, TESORO!", 50, 520, 440, "sx", 0.8)]}),
        ("finché non vede la spugna.",
         {"sfondo": "bagno", "attori": [A("nonna", 250, 1680, 940, ()), A("paura", 790, 1670, 700, ("pop", "trema"))],
          "oggetti": [{"e": "🧽", "x": 340, "y": 900, "z": 170, "t0": 0.1}], "nuvole": [NV("LA SPUGNA NO!", 560, 600, 460, "dx", 0.4)],
          "etichette": [ET("SPUGNA: GIGANTE", "rosso", 60, 330, -5, 58, 0.2)]}),
        ("Scappa insaponato per tutto il paese!",
         {"sfondo": "strada", "attori": [A("corre", 540, 1690, 640, ("corre",), da=-1150, a=1150)],
          "oggetti": [{"e": "🫧", "x": 120, "y": 1000, "z": 120, "t0": 0.6, "vola": True}, {"e": "🫧", "x": 440, "y": 900, "z": 90, "t0": 1.0, "vola": True}, {"e": "🫧", "x": 780, "y": 980, "z": 110, "t0": 1.4, "vola": True}],
          "etichette": [ET("VELOCITÀ: 40 KM/H", "rosso", 300, 330, -4, 60, 0.3)], "sfx": {"t": "FUGA!", "x": 600, "y": 520, "t0": 0.5}}),
        ("Davanti al bar si scrolla. Clienti fradici, bar chiuso.",
         {"sfondo": "strada", "attori": [A("bagnato", 540, 1690, 820, ("pop", "scrolla"))],
          "etichette": [ET("CLIENTI DEL BAR: FRADICI", "blu", 60, 330, -4, 56, 0.6), ET("BAR: CHIUSO", "rosso", 640, 640, 5, 56, 1.6)], "sfx": {"t": "SPLASH!", "x": 80, "y": 560, "t0": 0.3}}),
    ],
    "fuga": [  # 17/11 (Officina): con le pose che ci sono già (Paolino, Nonna Pina) e lo sfondo nuovo del bar
        ("Stamattina il box di Paolino è vuoto.",
         {"sfondo": "canile", "attori": [A("nonna", 540, 1680, 940, ("entra_sx", "trema"))], "oggetti": [{"e": "🥣", "x": 760, "y": 1500, "z": 130, "t0": 0.2}],
          "nuvole": [NV("PAOLINO?!", 520, 560, 380, "sx", 0.6)], "etichette": [ET("BOX 7: VUOTO", "rosso", 60, 330, -4, 64, 0.3)], "sfx": {"t": "DOV'È?!", "x": 560, "y": 860, "t0": 1.0}}),
        ("Nonna Pina lo cerca in tutto il paese.",
         {"sfondo": "strada", "attori": [A("nonna", 540, 1690, 900, ("corre",), da=-1150, a=1150)],
          "etichette": [ET("RICERCHE: 3 ORE", "giallo", 300, 330, -4, 62, 0.3), ET("PAESE: TUTTO", "verde", 640, 560, 5, 56, 1.2)]}),
        ("Lo trova al bar. Seduto al tavolino, con un cornetto.",
         {"sfondo": "bar", "attori": [A("nonna", 230, 1680, 920, ("entra_sx",)), A("felice", 780, 1670, 740, ("pop", "salta"), t0=0.3)],
          "oggetti": [{"e": "🥐", "x": 470, "y": 1110, "z": 150, "t0": 0.6}, {"e": "☕", "x": 900, "y": 840, "z": 110, "t0": 0.9}],
          "nuvole": [NV("PAOLINO!!", 40, 520, 380, "sx", 0.7)], "etichette": [ET("CORNETTO: ALLA CREMA", "giallo", 420, 330, -4, 56, 1.2)]}),
        ("Il conto: dodici cornetti. Paolino sviene.",
         {"sfondo": "bar", "attori": [A("nonna", 230, 1680, 920, ()), A("svenuto", 760, 1690, 700, ("pop",), t0=0.6)],
          "etichette": [ET("CONTO: 12 CORNETTI", "rosso", 60, 330, -4, 62, 0.2), ET("PAGA: NONNA PINA", "rosa", 560, 560, 5, 54, 1.2)], "sfx": {"t": "TONF!", "x": 600, "y": 760, "t0": 0.7}}),
    ],
    "colloquio": [  # 17/11 (Officina); la famiglia l'ha disegnata Alberto il 19/11 (reel/assets/paolino/famiglia.png, girata verso Paolino)
        ("Una famiglia vuole conoscere Paolino. Colloquio alle dieci.",
         {"sfondo": "ufficio", "attori": [A("famiglia", 800, 1690, 860, ("entra_dx",), flip=True), A("dolce", 280, 1680, 700, ("pop", "respira"), t0=0.4)],
          "etichette": [ET("COLLOQUIO ORE 10:00", "giallo", 60, 330, -4, 62, 0.3)], "nuvole": [NV("CHE CARINO!", 520, 520, 420, "dx", 0.8)]}),
        ("Paolino si siede sulla loro sedia.",
         {"sfondo": "ufficio", "attori": [A("famiglia", 800, 1690, 860, (), flip=True), A("felice", 300, 1680, 740, ("pop", "salta"))],
          "oggetti": [{"e": "🪑", "x": 150, "y": 960, "z": 190, "t0": 0.1}], "etichette": [ET("POSTO: SBAGLIATO", "rosso", 60, 330, -4, 62, 0.4)], "sfx": {"t": "OPS!", "x": 480, "y": 600, "t0": 0.7}}),
        ("Poi si mangia il modulo di adozione. Già firmato.",
         {"sfondo": "ufficio", "attori": [A("famiglia", 800, 1690, 860, ("trema",), flip=True), A("felice", 300, 1680, 740, ("pop", "salta"))],
          "oggetti": [{"e": "📝", "x": 420, "y": 820, "z": 140, "t0": 0.1}], "etichette": [ET("MODULO: MANGIATO", "rosso", 60, 330, -4, 62, 0.8)], "sfx": {"t": "GNAM!", "x": 80, "y": 600, "t0": 0.9}}),
        ("La famiglia ride. Ci pensano.",
         {"sfondo": "ufficio", "attori": [A("famiglia", 800, 1690, 860, ("respira",), flip=True), A("dolce", 300, 1680, 720, ("pop", "respira"))],
          "nuvole": [NV("CI PENSIAMO…", 520, 520, 420, "dx", 0.4)], "etichette": [ET("FAMIGLIA: +5%", "verde", 60, 330, -4, 64, 0.9)]}),
    ],
    "tv": [  # 22/11: la giornalista resta fuori campo (si vedono telecamera e microfono), a inseguire Paolino è Nonna Pina; il disegno non arrivava
        ("Il telegiornale fa un servizio sul canile. Paolino è la star.",
         {"sfondo": "canile", "attori": [A("felice", 560, 1680, 760, ("pop", "salta"), t0=0.3)],
          "oggetti": [{"e": "🎥", "x": 60, "y": 760, "z": 170, "t0": 0.1}, {"e": "🎤", "x": 860, "y": 820, "z": 140, "t0": 0.5}], "etichette": [ET("TELEGIORNALE", "blu", 60, 330, -4, 62, 0.3)]}),
        ("In diretta, davanti a tutta la regione…",
         {"sfondo": "canile", "attori": [A("dolce", 540, 1680, 760, ("pop", "respira"))], "oggetti": [{"e": "🎤", "x": 860, "y": 820, "z": 140, "t0": 0.1}],
          "nuvole": [NV("ECCO A VOI PAOLINO!", 440, 560, 520, "dx", 0.3)], "etichette": [ET("● IN DIRETTA", "rosso", 60, 330, -4, 62, 0.2), ET("SPETTATORI: 100.000", "giallo", 60, 840, 4, 52, 1.0)]}),
        ("Paolino ruba il microfono e scappa.",
         {"sfondo": "strada", "attori": [A("corre", 540, 1690, 640, ("corre",), da=-1150, a=1150)], "oggetti": [{"e": "🎤", "x": 470, "y": 880, "z": 130, "t0": 0.3, "vola": True}],
          "etichette": [ET("MICROFONO: RUBATO", "rosso", 300, 330, -4, 60, 0.4)], "sfx": {"t": "FUGA!", "x": 600, "y": 540, "t0": 0.5}}),
        ("Nonna Pina lo insegue in diretta. Record di ascolti.",
         {"sfondo": "strada", "attori": [A("nonna", 540, 1690, 900, ("corre",), da=-1150, a=1150)],
          "etichette": [ET("ASCOLTI: RECORD", "verde", 300, 330, -4, 62, 0.6)], "nuvole": [NV("FERMATI, TESORO!", 560, 540, 440, "sx", 0.8)]}),
    ],
    "concorso": [  # 21/11: gli avversari sono i cani disegnati del sito (barboncino e bassotto), Paolino e Nonna Pina sono i disegni di Alberto
        ("Nonna Pina l'ha iscritto di nascosto al concorso di bellezza.",
         {"sfondo": "strada", "attori": [A("nonna", 250, 1680, 940, ("entra_sx",)), A("felice", 790, 1670, 740, ("pop", "salta"), t0=0.4)],
          "etichette": [ET("CONCORSO DI BELLEZZA", "giallo", 300, 330, -4, 60, 0.3)], "nuvole": [NV("SEI IL PIÙ BELLO!", 40, 520, 440, "sx", 0.8)]}),
        ("Gli avversari: un barboncino profumato e un bassotto col fiocco.",
         {"sfondo": "strada", "attori": [{"cane": {"t": "cane", "razza": "barboncino", "seme": 41}, "x": 290, "y": 1600, "h": 760, "anim": ["entra_sx", "respira"], "t0": 0.1},
                                         {"cane": {"t": "cane", "razza": "bassotto", "seme": 17}, "x": 790, "y": 1600, "h": 760, "anim": ["entra_dx", "respira"], "t0": 0.5}],
          "etichette": [ET("PROFUMO: 100%", "rosa", 60, 330, -4, 58, 0.4), ET("FIOCCO: ROSA", "rosa", 600, 560, 5, 54, 0.9)]}),
        ("Paolino si rotola nel fango davanti alla giuria.",
         {"sfondo": "strada", "attori": [A("svenuto", 540, 1690, 720, ("pop", "scrolla"))], "oggetti": [{"e": "🟤", "x": 180, "y": 1460, "z": 120, "t0": 0.4}, {"e": "🟤", "x": 800, "y": 1480, "z": 100, "t0": 0.6}],
          "etichette": [ET("FANGO: DAPPERTUTTO", "rosso", 60, 330, -4, 60, 0.3), ET("GIURIA: SENZA PAROLE", "giallo", 520, 560, 5, 54, 1.0)], "sfx": {"t": "SPLASH!", "x": 560, "y": 760, "t0": 0.5}}),
        ("Vince lo stesso: premio speciale, il più simpatico.",
         {"sfondo": "strada", "attori": [A("nonna", 250, 1680, 940, ()), A("felice", 790, 1670, 740, ("pop", "salta"))], "oggetti": [{"e": "🏆", "x": 640, "y": 760, "z": 150, "t0": 0.4}],
          "etichette": [ET("PREMIO SIMPATIA", "verde", 60, 330, -4, 64, 0.6)], "nuvole": [NV("TE L'AVEVO DETTO!", 40, 520, 460, "sx", 1.0)]}),
    ],
    "micia": [  # 22/11: Micia è una gatta europea disegnata come i gatti del sito
        ("Micia comanda il canile. Oggi ha deciso: la cuccia di Paolino è sua.",
         {"sfondo": "canile", "attori": [A("triste", 290, 1680, 720, ("pop", "respira")), {"cane": {"t": "gatto", "razza": "europeo", "seme": 33}, "x": 790, "y": 1600, "h": 760, "anim": ["entra_dx", "respira"], "t0": 0.4}],
          "etichette": [ET("CUCCIA: OCCUPATA", "rosso", 60, 330, -4, 62, 0.3), ET("PADRONA: MICIA", "giallo", 600, 600, 5, 56, 1.0)]}),
        ("Paolino prova ad abbaiare. Micia lo guarda.",
         {"sfondo": "canile", "attori": [A("paura", 290, 1680, 700, ("pop", "trema")), {"cane": {"t": "gatto", "razza": "europeo", "seme": 33}, "x": 790, "y": 1600, "h": 760, "anim": ["pop"], "t0": 0.1}],
          "etichette": [ET("SGUARDO DI MICIA: LETALE", "rosso", 60, 330, -4, 56, 0.8)], "sfx": {"t": "BAU?", "x": 120, "y": 600, "t0": 0.3}}),
        ("Paolino dorme fuori. Nonna Pina gli porta la coperta.",
         {"sfondo": "canile", "attori": [A("nonna", 250, 1680, 940, ("entra_sx",)), A("triste", 790, 1670, 700, ("pop", "respira"), t0=0.3)],
          "oggetti": [{"e": "🧣", "x": 640, "y": 900, "z": 140, "t0": 0.9}], "etichette": [ET("NOTTE: FUORI", "blu", 300, 330, -4, 62, 0.3)], "nuvole": [NV("POVERO TESORO!", 40, 520, 440, "sx", 0.7)]}),
        ("Ma all'alba Micia dorme abbracciata a lui.",
         {"sfondo": "canile", "attori": [A("dolce", 380, 1680, 720, ("pop", "respira")), {"cane": {"t": "gatto", "razza": "europeo", "seme": 33}, "x": 760, "y": 1620, "h": 640, "anim": ["pop", "respira"], "t0": 0.3}],
          "oggetti": [{"e": "💤", "x": 560, "y": 820, "z": 130, "t0": 0.6, "vola": True}], "etichette": [ET("AMICI? FORSE", "verde", 60, 330, -4, 64, 0.8)]}),
    ],
    "alexa": [  # 22/11: Alexa è un volpino disegnato come i cani del sito (Alberto: «la fidanzata Alexa»)
        ("Al parco Paolino vede Alexa. Colpo di fulmine.",
         {"sfondo": "parco", "attori": [A("dolce", 300, 1680, 720, ("pop", "respira")), {"cane": {"t": "cane", "razza": "volpino", "seme": 88}, "x": 790, "y": 1620, "h": 760, "anim": ["entra_dx", "respira"], "t0": 0.4}],
          "oggetti": [{"e": "💘", "x": 470, "y": 820, "z": 150, "t0": 1.0, "vola": True}], "etichette": [ET("COLPO DI FULMINE", "rosa", 60, 330, -4, 64, 0.3), ET("ALEXA", "rosa", 720, 840, 5, 56, 0.8)]}),
        ("Si sistema il collare, si pettina con la zampa…",
         {"sfondo": "parco", "attori": [A("felice", 540, 1680, 760, ("pop", "salta"))], "oggetti": [{"e": "✨", "x": 200, "y": 860, "z": 120, "t0": 0.4}, {"e": "✨", "x": 780, "y": 900, "z": 100, "t0": 0.8}],
          "etichette": [ET("SI FA BELLO", "giallo", 60, 330, -4, 64, 0.3), ET("PETTINE: LA ZAMPA", "verde", 560, 560, 5, 54, 1.0)]}),
        ("e le porta un regalo: un bastone. Gigante.",
         {"sfondo": "parco", "attori": [A("corre", 540, 1690, 640, ("corre",), da=-1150, a=300)], "oggetti": [{"e": "🪵", "x": 300, "y": 900, "z": 260, "t0": 0.6}],
          "etichette": [ET("REGALO: UN BASTONE", "giallo", 60, 330, -4, 60, 0.3), ET("MISURA: GIGANTE", "rosso", 600, 600, 5, 56, 1.0)], "sfx": {"t": "PER TE!", "x": 620, "y": 760, "t0": 1.2}}),
        ("Alexa ci pensa… e prende il bastone.",
         {"sfondo": "parco", "attori": [A("felice", 300, 1680, 720, ("pop", "salta")), {"cane": {"t": "cane", "razza": "volpino", "seme": 88}, "x": 790, "y": 1620, "h": 760, "anim": ["pop", "respira"], "t0": 0.2}],
          "oggetti": [{"e": "💘", "x": 470, "y": 780, "z": 150, "t0": 0.8, "vola": True}], "etichette": [ET("ALEXA: FORSE SÌ", "rosa", 60, 330, -4, 64, 0.6)], "sfx": {"t": "EVVIVA!", "x": 520, "y": 560, "t0": 1.2}}),
    ],
    "veterinario": [
        ("Il veterinario lo aspetta. Paolino trema come una foglia.",
         {"sfondo": "veterinario", "attori": [A("vet", 810, 1690, 1040, ("entra_dx",)), A("paura", 300, 1680, 680, ("pop", "trema"), t0=0.3)],
          "nuvole": [NV("SALI SUL TAVOLO.", 300, 450, 480, "dx", 0.7)], "etichette": [ET("PAZIENTE: 40 KG DI PAURA", "rosso", 60, 330, -4, 56, 0.3)]}),
        ("Prende lo stetoscopio… e Paolino se lo mangia.",
         {"sfondo": "veterinario", "attori": [A("vet", 810, 1690, 1040, ()), A("felice", 300, 1680, 740, ("pop", "salta"))],
          "oggetti": [{"e": "🩺", "x": 470, "y": 760, "z": 150, "t0": 0.1}], "etichette": [ET("STETOSCOPIO: 0", "giallo", 60, 330, -4, 60, 1.4)],
          "sfx": {"t": "GULP!", "x": 70, "y": 520, "t0": 1.2}}),
        ("Adesso il cuore si sente dalla pancia.",
         {"sfondo": "veterinario", "attori": [A("vet", 810, 1690, 1040, ()), A("felice", 300, 1680, 740, ("pop", "salta"))],
          "nuvole": [NV("MA È UN TAMBURO?!", 300, 450, 500, "dx", 0.4)], "etichette": [ET("BATTITO: DALLA PANCIA", "rosa", 60, 330, -4, 58, 0.3)]}),
        ("E il veterinario sviene.",
         {"sfondo": "veterinario", "attori": [A("vet", 810, 1690, 1040, ("cade",), t1=0.5, verso=-84, scala=0.8), A("dolce", 300, 1680, 720, ("pop", "respira"))],
          "etichette": [ET("VETERINARIO: K.O.", "rosso", 60, 330, -4, 60, 0.6)], "sfx": {"t": "TONF!", "x": 520, "y": 560, "t0": 0.6}}),
    ],
}
SERIE_COLORI = {"micia": "ro", "cuccia": "or", "coperta": "bl", "alba": "or", "alexa": "ro", "fulmine": "ro", "bastone": "or", "regalo": "or", "concorso": "or", "bellezza": "or", "fango": "ro", "simpatico": "ve", "barboncino": "bl", "bassotto": "bl", "diretta": "ro", "microfono": "ro", "star": "or", "telegiornale": "bl", "ascolti": "ve", "vuoto": "ro", "cornetto": "or", "cornetti": "or", "bar": "or", "colloquio": "or", "modulo": "ro", "sedia": "ro", "ride": "ve",  "pulci": "ve", "alito": "ve", "canile": "or", "sviene": "ro", "decidete": "or", "macchina": "ro", "fotografica": "ro", "paolino": "or", "trenta": "or", "bagno": "bl", "vasca": "bl", "spugna": "ro", "insaponato": "bl", "fradici": "bl", "scrolla": "bl", "paese": "or", "veterinario": "ro", "stetoscopio": "or",
                "sviene": "ro", "pancia": "or", "casa": "or", "giorni": "or", "famiglia": "ve", "commenti": "or", "scappa": "ro", "trema": "ro", "mangia": "ro",
                "felicissimo": "ve", "scelto": "or", "chiuso": "ro", "vostre": "or", "cuore": "ro", "domani": "or"}
NUMERI_IT = ["zero", "uno", "due", "tre", "quattro", "cinque", "sei", "sette", "otto", "nove", "dieci", "undici", "dodici", "tredici", "quattordici", "quindici", "sedici",
             "diciassette", "diciotto", "diciannove", "venti", "ventuno", "ventidue", "ventitré", "ventiquattro", "venticinque", "ventisei", "ventisette", "ventotto", "ventinove", "trenta"]
BRUTTE = re.compile(r"(?i)(cazz|merd|stronz|vaffa|fancul|porc[oa] ?d|dio\b|madonn|puttan|troi[ae]|coglion|cul[oi]\b|flop|schifo|fake|bot\b|http|www\.|@)")


def parole_vostre(vincitore):
    """«PAROLE VOSTRE» come nella puntata di Ugo: il commento più apprezzato sotto la puntata di ieri (con almeno 3 parole, senza nome
    né @, niente parolacce), letto dalla voce e mostrato in un biglietto. Senza token, senza commenti adatti: la scena non c'è."""
    tok = os.environ.get("IG_TOKEN")
    dal = carica(ROOT / "motore/config.json", {}).get("serie_dal", "")
    P = [x for x in carica(ROOT / "motore/pubblicati.json", []) if x.get("tipo") == "REELS" and "-serie." in x.get("media", "") and x.get("ts", "")[:10] >= dal]
    if not tok or not P: return None
    try:
        sys.path.insert(0, str(ROOT / "motore")); from pubblica import chiama
        dati = chiama("GET", f"{P[-1]['id']}/comments", tok, fields="text,like_count,username", limit=100).get("data", [])
    except (SystemExit, Exception) as e:
        print(f"parole vostre: commenti non letti ({type(e).__name__})"); return None
    buoni = []
    for c in dati:
        t = re.sub(r"[^\w\s,.!?'’àèéìòù-]", "", c.get("text") or "").strip()
        if (c.get("username") or "").lower() in ESCLUSI | {"zampeditalia"} or BRUTTE.search(c.get("text") or "") or not 4 <= len(t.split()) <= 16 or len(t) > 90: continue
        # 19/11: «BASTONE 314 NB» era passato. Una frase vera: niente numeri, non tutta maiuscola, almeno 3 parole vere, e che parli di Paolino o della scelta
        if re.search(r"\d", t) or t.upper() == t or len(re.findall(r"[a-zàèéìòù]{3,}", t.lower())) < 3: continue
        if vincitore.lower() not in t.lower() and "paolino" not in t.lower(): continue
        buoni.append((c.get("like_count", 0), vincitore.lower() in t.lower(), len(t), t))
    if not buoni: return None
    cuori, _, _, t = max(buoni)
    return {"t": t[0].upper() + t[1:], "cuori": cuori}


def _disegnabile(ep):
    """La puntata ha la sua versione a cartone e tutti i disegni (reel/assets/paolino)?"""
    return ep in SERIE_CARTONE and all((ROOT / "reel/assets/paolino" / f"{x['img']}.png").exists() for _, sc in SERIE_CARTONE[ep] for x in sc.get("attori", []) if x.get("img"))

# 19/11: quando la scelta vincente non è ancora disegnata, la storia la rimanda a domani
SERIE_RINVII_ANCORA = {"tv": "la troupe ha sbagliato canile, di nuovo: la TV arriva domani, promesso", "colloquio": "la famiglia ha la febbre: il colloquio slitta ancora a domani"}
SERIE_RINVII = {"colloquio": "la famiglia ha chiamato: il colloquio è rimandato a domani", "tv": "la troupe è rimasta bloccata nel traffico: la TV arriva domani",
                "concorso": "il concorso è rimandato a domani per pioggia", "micia": "Micia oggi dorme: ci pensa domani", "alexa": "Alexa oggi non è al parco: domani ci riprova",
                "piazza": "la festa in piazza è rimandata a domani", "agility": "il campo dell'agility è allagato: si fa domani"}


def _serie_scelta(base, a, b):
    return (f"Nella prossima puntata: {a[1].lower()} o {b[1].lower()}? Scrivi nei commenti: ogni commento lo avvicina a casa.",
            {**base, "sfondo": "canile", "scelta": {"a": list(a), "b": list(b)}, "attori": [A("dolce", 540, 1680, 700, ("pop", "respira"), t0=0.3)],
             "etichette": [ET(f"SCRIVI {a[2]} O {b[2]}", "giallo", 140, 790, -3, 60, 1.2)]})


def serie_cartone(n, ep, opzioni, famiglia, famiglia_ieri, voti_ieri, st, rinvio=None):
    """La puntata a cartone: apertura col numero, il voto di ieri, le parole vostre, la storia, la scelta per domani."""
    giorni = 31 - n; base = {"tipo": "cartone", "giorni": giorni, "famiglia": famiglia}
    titolo = SERIE_PUNTATE[ep][0]
    a, b = ([SERIE_OPZIONI[k] for k in opzioni] + [None, None])[:2]
    if ep == "casa": famiglia = 100; base["famiglia"] = 100
    st["cartone"] = True; st["parole_colore"] = SERIE_COLORI
    if ep == "inizio":  # il Giorno 1: la storia ha già il numero gigante in apertura
        st["copertina"] = {"paolino": {"giorno": n, "titolo": "LA FOTO PER L'ADOZIONE", "posa": "triste", "giorni": giorni}}
        return [(voce, {**base, **sc}) for voce, sc in SERIE_CARTONE[ep]] + [_serie_scelta(base, a, b)]
    parola = SERIE_OPZIONI[ep][1]; chiave = SERIE_OPZIONI[ep][2]
    frasi = [((f"Ultima puntata. Paolino ha ancora {NUMERI_IT[giorni]} giorni per trovare casa." if ep == "casa" else f"{NUMERI_IT[giorni].capitalize()} giorni per trovare casa."),
              {**base, "sfondo": "canile", "numero": {"n": giorni, "sotto": "PER TROVARE CASA", **({"prima": giorni + 1} if giorni < 30 else {})},  # 23/11: il foglio di ieri si strappa
               "attori": [A("triste", 540, 1680, 740, ("pop", "respira"), t0=0.2)],
               "etichette": [ET("PAOLINO", "rosso", 40, 900, -6, 70, 0.7), ET("PULCI: 37", "verde", 790, 960, 6, 50, 1.0)],
               **({"famiglia_prima": famiglia_ieri} if famiglia_ieri != famiglia else {})})]
    scelto = rinvio or ep; p_sc, k_sc = SERIE_OPZIONI[scelto][1], SERIE_OPZIONI[scelto][2]
    tot = sum(voti_ieri.values()); pc = round(voti_ieri.get(scelto, 0) / tot * 100) if tot else None
    gia_rinviata = rinvio and any(x.get("rinvio") == rinvio for x in st.get("serie_storia", []))  # 21/11: la seconda volta una scusa diversa
    scusa = f"{p_sc.lower()} è saltata per la pioggia" if rinvio else ""  # 5/12: non è disegnata, quindi non torna più (prima: «rimandata a domani», per sempre)
    frasi.append((f"Ieri avete scelto: {p_sc.lower()}!" + (f" Ma {scusa}. Intanto…" if rinvio else ""),
                  {**base, "sfondo": "canile", "voto": {"parola": p_sc, "chiave": k_sc, **({"pc": pc} if pc is not None else {})},
                   "attori": [A("felice", 540, 1680, 700, ("pop", "salta"), t0=0.5)],
                   **({"etichette": [ET("SALTATA: PIOGGIA", "rosso", 120, 1040, -4, 72, 1.6)]} if rinvio else {})}))
    pv = parole_vostre(k_sc)
    if pv:
        frasi.append((f"Parole vostre: {pv['t']}", {**base, "sfondo": "canile", "commento": {**pv, "t0": 0.2}, "attori": [A("dolce", 540, 1680, 640, ("pop", "respira"), t0=0.3)]}))
    for voce, sc in SERIE_CARTONE[ep]:
        frasi.append((voce, {**base, **sc}))
    if ep == "casa":
        frasi.append(("Fine. Ce l'ha fatta grazie ai vostri commenti. Seguici: la prossima storia la scegliete voi.",
                      {**base, "sfondo": "parco", "attori": [A("felice", 540, 1680, 740, ("pop", "salta"), t0=0.2)],
                       "etichette": [ET("GRAZIE A VOI", "giallo", 140, 790, -3, 66, 0.6)]}))
    elif b is None:
        frasi.append((f"Nella prossima puntata, l'ultima: Paolino troverà casa? Scrivi {a[2]} nei commenti.",
                      {**base, "sfondo": "canile", "attori": [A("dolce", 540, 1680, 700, ("pop", "respira"), t0=0.3)],
                       "etichette": [ET(f"SCRIVI {a[2]}", "giallo", 140, 790, -3, 66, 1.2)]}))
    else:
        frasi.append(_serie_scelta(base, a, b))
    st["copertina"] = {"paolino": {"giorno": n, "titolo": titolo, "posa": {"bagno": "sapone", "veterinario": "paura", "fuga": "corre", "colloquio": "dolce", "tv": "felice", "concorso": "felice", "alexa": "dolce", "micia": "triste", "casa": "felice"}.get(ep, "triste"), "giorni": giorni}}
    return frasi


def foto_sito(ep):
    """16/11 (Officina, «il voto di Paolino» sul sito): la foto della scelta della puntata, leggera, in docs/media/paolino (reel.yml la salva)."""
    out = ROOT / f"docs/media/paolino/{ep}.jpg"
    if not out.exists():
        try:
            from PIL import Image
            foto = ROOT / f"reel/assets/zampa/{ep}-3.png"
            if foto.exists() and ep not in SERIE_CARTONE: im = Image.open(foto).convert("RGB"); im.thumbnail((540, 810))
            else:  # 16/11: Paolino a cartone, sul muro blu del canile
                posa = Image.open(ROOT / "reel/assets/paolino" / f"{ {'bagno': 'sapone', 'veterinario': 'paura', 'inizio': 'triste', 'fuga': 'corre', 'concorso': 'felice', 'tv': 'felice'}.get(ep, 'dolce') }.png").convert("RGBA"); posa.thumbnail((440, 560))
                im = Image.new("RGB", (540, 810), "#34436E"); im.paste(Image.new("RGB", (540, 260), "#5A4130"), (0, 550))
                im.paste(posa, ((540 - posa.width) // 2, 700 - posa.height), posa)
            out.parent.mkdir(parents=True, exist_ok=True); im.save(out, quality=80, optimize=True, progressive=True)
        except Exception as e:  # senza la foto il sito mostra quella del primo giorno
            print(f"foto di Paolino per il sito non fatta ({type(e).__name__})"); return "media/paolino/inizio.jpg"
    return f"media/paolino/{ep}.jpg"


SERIE_PROVA_FINALE = [False]


def serie(D, rng, st):
    """Una puntata al giorno. Quale puntata: il giorno 1 è l'inizio; poi vince l'opzione più votata sotto la puntata di ieri."""
    if SERIE_PROVA_FINALE[0]:  # solo anteprima (reel.yml in prova non salva lo stato)
        return _serie_fine(10, "casa", [], SERIE_PUNTATE["casa"][0], 100, None, None, serie_cartone(10, "casa", [], 100, 99, {"casa": 7}, st), [], st)
    dal = carica(ROOT / "motore/config.json", {}).get("serie_dal", "")  # 16/11: si riparte da capo col cartone (il Giorno 1 con le foto non conta)
    PS = [x for x in carica(ROOT / "motore/pubblicati.json", []) if x.get("tipo") == "REELS" and "-serie." in x.get("media", "") and x.get("ts", "")[:10] >= dal]
    uscite = len(PS)
    n = uscite + 1
    if n > 30: raise Salta("la serie è finita")
    S = carica(ROOT / "motore/stato.json", {}).get("serie", {})
    storia = [x for x in st.get("serie_storia", []) if x.get("data", "") >= dal][:uscite]  # solo le puntate uscite davvero
    fatte = {x["ep"] for x in storia}
    if "casa" in fatte: raise Salta("la serie è finita: Paolino ha trovato casa")
    voti = S.get("voti_p", {}).get(PS[-1]["id"], {}) if PS else {}  # i voti sotto la puntata di ieri (motore/commenti.py serie_commento)
    if n == 1: ep = "inizio"
    else:
        ieri = storia[-1] if storia else {"opzioni": ["bagno", "veterinario"]}
        ep = max(ieri["opzioni"], key=lambda k: (voti.get(k, 0), -ieri["opzioni"].index(k)))
        if ep in fatte: ep = next((k for k in SERIE_PUNTATE if k not in fatte and k not in ("inizio", "casa") and _disegnabile(k)), "casa")
    # 19/11: la puntata scelta non ha ancora i disegni (es. il colloquio senza la famiglia): si rimanda a domani e intanto va in onda
    # un'altra puntata già disegnata. Il voto si rispetta: la scelta vincente torna domani come prima opzione.
    rinvio = None
    if n > 1 and not _disegnabile(ep) and not all((ROOT / f"reel/assets/zampa/{ep}-{i}.png").exists() for i in range(4)):
        alt = next((k for k in ieri["opzioni"] if k != ep and k not in fatte and _disegnabile(k)), None) or next((k for k in SERIE_ORDINE if k not in fatte and k != ep and _disegnabile(k)), None)
        if alt: print(f"serie: «{ep}» non è ancora disegnata, rimandata a domani; oggi «{alt}»"); rinvio, ep = ep, alt
    # 16/11: le scelte in un ordine fisso (chi perde torna in gara il giorno dopo), così Alberto sa sempre quali foto preparare
    restanti = [k for k in SERIE_ORDINE if k not in fatte | {ep, "inizio"}] + [k for k in SERIE_PUNTATE if k not in SERIE_ORDINE and k not in fatte | {ep, "inizio", "casa"}]
    # 5/12: tra le scelte solo puntate già disegnate (la piazza e l'agility non lo sono: si votavano e saltavano per sempre); in fondo il finale
    restanti = [k for k in restanti if _disegnabile(k) and k != "casa"] + ([] if ep == "casa" else ["casa"])
    opzioni = ["bagno", "veterinario"] if n == 1 else [] if ep == "casa" else restanti[:2]
    tot = int(S.get("commenti_serie", 0)); famiglia = min(99, round(tot / 20)); famiglia_ieri = storia[-1].get("famiglia", famiglia) if storia else famiglia
    titolo, sfondo, muso, sporco, scene = SERIE_PUNTATE[ep]
    a, b = ([SERIE_OPZIONI[k] for k in opzioni] + [None, None])[:2]
    st["serie_rinvio"] = rinvio
    if _disegnabile(ep):
        frasi = serie_cartone(n, ep, opzioni, famiglia, famiglia_ieri, voti, st, rinvio)
        return _serie_fine(n, ep, opzioni, titolo, famiglia, a, b, frasi, storia, st)
    if not all((ROOT / f"reel/assets/zampa/{ep}-{i}.png").exists() for i in range(4)) or not (ROOT / "reel/assets/zampa/riferimento.png").exists():  # Paolino vero in ogni scena, o la puntata non esce
        raise Salta(f"mancano le foto di Paolino per la puntata «{ep}» (reel/assets/zampa/{ep}-0…3.png)")
    sporco_ora = sporco and not any(x["ep"] in ("bagno", "toelettatura") for x in storia)  # dopo il bagno niente più puzza
    giorni = 31 - n
    frasi = []
    for i, (voce, testo, ogg) in enumerate(scene):
        sc = {"tipo": "zampa30", "giorni": giorni, "famiglia": famiglia, "testo": testo, "sfondo": sfondo, "sporco": sporco_ora if ep != "bagno" or i == 0 else False,
              "muso": muso if i == len(scene) - 1 else ("triste" if ep == "inizio" else None), "oggetti": [list(o) for o in ogg]}
        if (ROOT / f"reel/assets/zampa/{ep}-{i}.png").exists(): sc["foto"] = f"{ep}-{i}.png"  # 15/11 sera: Paolino vero (motore/zampa.py)
        et_, sfx_ = SERIE_GRAFICHE.get(ep, SERIE_GRAFICHE_SOLITE)[min(i, 3)]
        sc["etichette"] = et_; sc["sfx"] = sfx_
        if i == 0: sc["banner"] = f"GIORNO {n} · {titolo}" if n > 1 else "30 GIORNI PER TROVARE CASA"
        if i == 0 and famiglia_ieri != famiglia: sc["famiglia_prima"] = famiglia_ieri  # la puntata parte dalla famiglia di ieri e sale coi commenti
        frasi.append((voce, sc))
    frasi.append((f"Domani: {a[1].lower()} o {b[1].lower()}? Decidi tu nei commenti. Ogni commento lo avvicina a casa.",
                  {"tipo": "zampa30", "giorni": giorni, "famiglia": famiglia, "sfondo": sfondo, "sporco": sporco_ora, "muso": "occhiolino",
                   "scelta": {"a": list(a), "b": list(b)}, "etichette": SERIE_GRAFICHE.get(ep, SERIE_GRAFICHE_SOLITE)[3][0],
                   **({"foto": f"{ep}-3.png"} if (ROOT / f"reel/assets/zampa/{ep}-3.png").exists() else {})}))
    st["copertina"] = {"paolino": {"giorno": n, "titolo": titolo, "posa": "triste", "giorni": giorni}}
    return _serie_fine(n, ep, opzioni, titolo, famiglia, a, b, frasi, storia, st)

def _serie_fine(n, ep, opzioni, titolo, famiglia, a, b, frasi, storia, st):
    rv = st.pop("serie_rinvio", None)  # 19/11: la scelta vincente rimandata a domani (non si salva nello storico)
    st["serie_storia"] = storia + [{"ep": ep, "giorno": n, "opzioni": opzioni, "famiglia": famiglia, "data": ORA.date().isoformat(), **({"rinvio": rv} if rv else {})}]
    st["serie_info"] = {"giorno": n, "ep": ep, "opzioni": opzioni, "parole": {k: SERIE_OPZIONI[k][2] for k in opzioni},
                        "voci": {k: list(SERIE_OPZIONI[k][:2]) for k in opzioni}, "foto": foto_sito(ep)}
    did = (f"Giorno {n} di 30 🐶 " + (f"Paolino vive in un canile, ha le pulci e un alito terribile. Ha 30 giorni per trovare una famiglia prima di Natale. Oggi la foto per l'adozione… è andata così." if n == 1 else
           (f"Avete scelto {SERIE_OPZIONI[rv][1].lower()}, ma è saltata per la pioggia! Intanto… {titolo.lower()}." if rv else f"Avete scelto {(SERIE_OPZIONI[ep][1] if ep == 'casa' else titolo).lower()}. È andata così…")) + "\n\n" +
           (f"🏠 Paolino ha trovato casa, per Natale: ce l'ha fatta grazie ai vostri commenti. Grazie a tutti! 💛\n➕ Seguici: la prossima storia la scegliete voi." if ep == "casa" else
            f"👇 Nella prossima puntata, l'ultima: Paolino troverà casa? Scrivi {a[2]} nei commenti.\n🏠 FAMIGLIA {famiglia}%.\n➕ Seguici per vedere se ce la fa entro Natale." if b is None else
            f"👇 Nella prossima puntata cosa fa Paolino? Scrivi {a[2]} oppure {b[2]} nei commenti: vince il più commentato.\n"
            f"🏠 Ogni commento lo avvicina a casa: FAMIGLIA {famiglia}%.\n➕ Seguici per vedere se ce la fa entro Natale."))
    st["banner_reel"] = "🏠 Grazie a voi" if ep == "casa" else f"👇 Scrivi {a[2]}" if b is None else f"👇 Scrivi {a[2]} o {b[2]}"
    st["schermo_pulito"] = True  # Alberto: «il cane va a tutto schermo»: niente testata né fascia sopra Paolino
    st["hashtag"] = "#cani #canile #adozione #adottanonComprare #natale #animalidomestici "
    st["senza_bonus"] = True
    return f"🐶 PAOLINO · GIORNO {n} DI 30", frasi, did

def partita(D, rng, st):
    """17/11, il Campionato delle Zampe (motore/campionato.py), a cartone come Paolino: il risultato dell'ultima partita, la classifica,
    la partita di oggi nello stadio della squadra di casa coi cani veri dei tifosi in campo (i padroni taggati), e «ogni commento è un gol»."""
    sys.path.insert(0, str(ROOT / "motore")); import campionato, squadre
    C = carica(ROOT / "motore/stato.json", {}).get("campionato") or {}
    P = C.get("partita")
    if not P: raise Salta("nessuna partita in corso nel Campionato delle Zampe")
    G = (C.get("giocate") or [None])[-1]
    G = G if G and G.get("fine", "") >= (ORA - timedelta(days=3)).isoformat() else None  # il risultato solo se è di questi giorni
    nom, col = squadre.nome, (lambda k: squadre.colori(k)["c"])
    num = lambda n: NUMERI_IT[n] if n < len(NUMERI_IT) else str(n)
    base = {"tipo": "cartone", "sfondo": "stadio", "hud": False}
    tag = []

    def cani(k, n, xs, t0=0.3, anim=("pop", "salta"), h=None):
        pp = padroni(D, st, [a for a in D["animali"] if a.get("sq") == k], n, riposo=2)
        out = []
        for x, p in zip(xs, pp):
            if p["t"] != "cane": continue
            tag.append(p["utente"])
            out.append({"cane": {"t": "cane", "razza": p["razza"], "seme": p["seme"], "sq": k}, "x": x, "y": 1640, "h": h or 780, "anim": list(anim), "t0": t0, "_nome": p["nome"]})
        return out

    def nomi(att, c):  # il nome di ogni cane sul petto, come una maglia (sopra le teste ci sono i sottotitoli)
        return [{"t": a.pop("_nome").upper(), "c": c, "x": min(860, max(20, a["x"] - 100)), "y": a["y"] - 250, "r": -3 if i % 2 else 3, "z": 46, "t0": a["t0"] + 0.3} for i, a in enumerate(att)]

    frasi = []
    A, B = nom(P["a"]), nom(P["b"])
    if G:
        GA, GB = nom(G["a"]), nom(G["b"]); ga, gb = G["ga"], G["gb"]
        vince = G["a"] if ga > gb else G["b"] if gb > ga else None
        att = cani(vince, 2, (300, 780), 0.6) if vince else cani(G["a"], 1, (300,), 0.6) + cani(G["b"], 1, (780,), 0.6)
        # 20/11 (Officina): il tabellone conta i gol da 0 al risultato, il pallone entra in porta con «GOL!», e il capocannoniere (taggato)
        bomber = sorted((C.get("bomber") or {}).items(), key=lambda x: -x[1]["g"])
        cap = bomber[0] if bomber and bomber[0][1]["g"] >= 2 and (len(bomber) < 2 or bomber[1][1]["g"] < bomber[0][1]["g"]) else None
        if cap: tag.append(cap[0])
        frasi.append((f"Finale {campionato.allo(G['stadio'])}: {GA} {num(ga)}, {GB} {num(gb)}! " + (f"Tre punti {'all' if nom(vince)[:1] in 'AEIOU' else 'al'}{'’' if nom(vince)[:1] in 'AEIOU' else ' '}{nom(vince)}!".replace("’", "'") if vince else "Pareggio: un punto a testa."),
                      {**base, "colori": [col(G["a"]), col(G["b"])], "tabellone": {"sopra": f"FINALE · {G['stadio']}", "a": GA.upper(), "b": GB.upper(), "ga": ga, "gb": gb, "ca": col(G["a"]), "cb": col(G["b"]), "conta": True},
                       "attori": att, "tiro": 2.1,
                       "etichette": [{"t": f"VINCE {nom(vince).upper()}!" if vince else "PAREGGIO", "c": "verde", "x": 250, "y": 600, "r": -4, "z": 84, "t0": 2.2}] + nomi(att, "giallo")
                                    + ([{"t": f"⚽ CAPOCANNONIERE: @{cap[0]} · {cap[1]['g']} GOL", "c": "bianco", "x": 40, "y": 780, "r": 2, "z": 42, "t0": 2.6}] if cap else []),
                       "sfx": {"t": "3 PUNTI!" if vince else "1 PUNTO", "x": 640, "y": 900, "t0": 2.9}}))
        tab = [{"nome": nom(k).upper(), "pt": r["pt"]} for k, r in campionato.classifica({"campionato": C})][:5]
        if len(tab) >= 2:
            k1 = campionato.classifica({"campionato": C})[0][0]; k2 = campionato.classifica({"campionato": C})[1][0]
            frasi.append((f"In testa al Campionato delle Zampe: {tab[0]['nome'].title()}, {num(tab[0]['pt'])} punti.",
                          {**base, "colori": [col(k1), col(k2)], "tabella": tab}))
    else:
        n_t = sum(campionato.tifosi(D["animali"]).values())
        frasi.append(("Nasce il Campionato delle Zampe! I cani tifano, e ogni commento è un gol.",
                      {**base, "colori": [col(P["a"]), col(P["b"])], "attori": cani(P["a"], 1, (300,), 0.4) + cani(P["b"], 1, (780,), 0.6),
                       "etichette": [{"t": "CAMPIONATO", "c": "giallo", "x": 170, "y": 330, "r": -4, "z": 120, "t0": 0.1}, {"t": "DELLE ZAMPE", "c": "rosso", "x": 230, "y": 520, "r": 3, "z": 100, "t0": 0.4},
                                     {"t": f"{n_t} CANI TIFOSI", "c": "verde", "x": 300, "y": 720, "r": -3, "z": 60, "t0": 1.0}]}))
    derby = frozenset((P["a"], P["b"])) in {frozenset(x) for x in campionato.DERBY[:4]}
    att = cani(P["a"], 2, (170, 400), 0.5, h=780) + cani(P["b"], 2, (680, 910), 0.8, h=780)
    frasi.append((f"Oggi {campionato.allo(P['stadio'])}: {A} contro {B}." + (" È il derby!" if derby else ""),
                  {**base, "colori": [col(P["a"]), col(P["b"])], "tabellone": {"sopra": f"OGGI · {P['stadio']} · GIORNATA {P['giornata']}", "a": A.upper(), "b": B.upper(), "ga": 0, "gb": 0, "ca": col(P["a"]), "cb": col(P["b"])},
                   "attori": [dict(a) for a in att], "etichette": nomi([dict(a) for a in att], "giallo") + ([{"t": "DERBY!", "c": "rosso", "x": 380, "y": 700, "r": -5, "z": 100, "t0": 1.2}] if derby else [])}))
    fino = campionato.quando(P["fine"], ORA).replace("12:30", "dodici e trenta")
    frasi.append((f"Ogni commento è un gol: scrivi forza {A} o forza {B}, con città e nome del tuo cane. Si gioca fino a {fino}.",
                  {**base, "colori": [col(P["a"]), col(P["b"])], "attori": [{k: v for k, v in a.items() if k != "_nome"} for a in att],
                   "oggetti": [{"e": "⚽", "x": 470, "y": 860, "z": 150, "t0": 0.3, "vola": True, "colore": "#FFFFFF"}],
                   "etichette": [{"t": "OGNI COMMENTO", "c": "giallo", "x": 130, "y": 330, "r": -4, "z": 96, "t0": 0.1}, {"t": "È UN GOL!", "c": "rosso", "x": 300, "y": 500, "r": 3, "z": 110, "t0": 0.4},
                                 {"t": f"FORZA {A.upper()} O FORZA {B.upper()}", "c": "bianco", "x": 60, "y": 720, "r": -2, "z": 54, "t0": 1.2}]}))
    st["tag_extra"] = list(dict.fromkeys(st.get("tag_extra", []) + tag))
    st["cartone"] = True; st["schermo_pulito"] = True; st["senza_bonus"] = True; st["sottotitoli_top"] = 1075  # sopra le teste dei cani in campo
    st["parole_colore"] = {"gol": "or", "commento": "or", "derby": "ro", "punti": "ve", "pareggio": "or", "forza": "or", "campionato": "or", "zampe": "or",
                           A.lower(): "bl", B.lower(): "ro"}
    st["copertina"] = {"stadio": {"a": A.upper(), "b": B.upper(), "ca": col(P["a"]), "cb": col(P["b"]), "stadio": f"{P['stadio']} · GIORNATA {P['giornata']}"}}  # 18/11: nello stadio
    st["banner_reel"] = f"⚽ Scrivi FORZA {A.upper()} o FORZA {B.upper()}"
    st["hashtag"] = f"#{re.sub('[^a-z]', '', A.lower())} #{re.sub('[^a-z]', '', B.lower())} #calcio #seriea #tifosi #derby #cani #animalidomestici "
    fine_t = campionato.quando(P["fine"], ORA)
    did = ("⚽ Campionato delle Zampe · Giornata " + str(P["giornata"]) + "\n"
           + (f"Finale {campionato.allo(G['stadio'])}: {nom(G['a'])} {G['ga']} – {G['gb']} {nom(G['b'])}.\n" if G else "Nasce il campionato dei cani tifosi!\n")
           + f"Oggi {campionato.allo(P['stadio'])}: {A} contro {B}{' — è il derby!' if derby else ''}\n\n"
           f"👇 Ogni commento è un gol: scrivi FORZA {A.upper()} o FORZA {B.upper()}, con città e nome del tuo cane (sulla mappa mette la sciarpa). Un gol a persona: tagga gli amici tifosi!\n"
           f"⏱️ Si gioca fino a {fine_t}. Vittoria 3 punti, pareggio 1.")
    return f"⚽ {A.upper()} – {B.upper()}", frasi, did


def scelta_21():
    """15/11, piano nuovo: alle 21 a rotazione i reel che promettono qualcosa a chi commenta (la squadra, il tempo dell'intruso, il nome, la città)."""
    return ["intruso", "citta", "tifo", "rari", "nomi_top", "corsa"][(ORA.date() - date(2026, 11, 17)).days % 6]

def scelta_18():
    """Le 18 a rotazione (12/11): il quiz, le figurine, la luce nuova: tre idee diverse, mai lo stesso video due giorni di fila (dal 13/11)."""
    return ["indovina", "intruso", "nomi_top", "figurina", "questa_luce"][(ORA.date() - date(2026, 11, 13)).days % 5]

def sera_18(D, rng, st):
    return FORMATI[scelta_18()](D, rng, st)


FORMATI = {"partita": partita, "serie": serie, "avvento": avvento, "giro": giro, "rari": rari, "citta": citta_reel, "tifo": tifo, "corsa": corsa, "intruso": intruso, "nomi_top": nomi_top, "gara_follower": gara_follower, "indovina": indovina, "figurina": figurina_reel, "sera_18": sera_18, "sera_21": lambda D, rng, st: FORMATI[scelta_21()](D, rng, st), "giorno_13": lambda D, rng, st: FORMATI[scelta_13()](D, rng, st), "paese_al_buio": paese_al_buio, "campanile_rivale": campanile_rivale, "aggiornamento": aggiornamento, "verdetto_sera": verdetto_sera, "coppa_apertura": coppa_apertura, "coppa_sorpasso": coppa_sorpasso, "coppa_verdetto": coppa_verdetto, "prima_luce": prima_luce, "testa_a_testa": testa_a_testa, "questa_luce": questa_luce, "amici": amici, "ospiti": ospiti, "ospiti_sera": ospiti_sera, "re": regno, "incoronazione": incoronazione, "fuochi": fuochi, "missione": missione, "star": star, "neopresidente": neopresidente, "nomi": nomi, "razze": razze, "sfida": sfida, "presidente": presidente, "negozio": negozio, "gara": gara, "derby": derby, "altri": altri, "buio": buio, "attivita": attivita, "benvenuti": benvenuti, "voto": voto, "duello": duello, "vetrina": vetrina, "fondatore": fondatore, "puntata": puntata}
ORARI = [(9, "duello"), (11, "voto"), (13, "benvenuti"), (16, "voto"), (18, "fondatore"), (21, "puntata"), (22, "voto")]

# ---------------------------------------------------------------- variazione con Claude, entro regole rigide

def numeri(s): return re.findall(r"\d+", s)

MAX_PAROLE = 48  # circa 17 secondi, con la scena SEGUO: in ottobre la visione media era 8-11 s su reel di 25 s, la gente se ne andava a metà

def taglia(frasi, max_parole=None):
    """Troppe parole (la domenica, con Capobranco, Re degli inviti e bonus insieme): via le scene di mezzo, dalla più vicina alla fine.
    Restano sempre l'apertura, il bonus e la chiusura."""
    frasi = list(frasi)
    while sum(len(t.split()) for t, _ in frasi) > (max_parole or MAX_PAROLE) and len(frasi) > 4:
        via = next((i for i in range(len(frasi) - 3, 0, -1) if frasi[i][1]["tipo"] == "commento"), len(frasi) - 3)
        print("scena tolta per stare nei tempi:", frasi.pop(via)[0])
    return frasi

def varia(frasi, didascalia, D):
    k = os.environ.get("ANTHROPIC_API_KEY")
    if not k: return frasi, didascalia
    # parole che non si possono toccare: città, nomi degli animali e razze presenti nelle frasi
    protette = set(CITTA) | set(NOMI_CANI) | set(NOMI_GATTI) | {r[2][0] for r in D["razze"]["cani"] + D["razze"]["gatti"]}
    def intoccabili(t): return {w for w in protette if re.search(r"(?<![\w])" + re.escape(w) + r"(?![\w])", t, re.I)}
    richiesta = {"frasi": [t for t, _ in frasi], "didascalia": didascalia}
    prompt = ("Sei l'autore dei reel di Zampe d'Italia, gioco Instagram in cui ogni animale commentato accende una luce sulla mappa d'Italia. "
              "Riscrivi in italiano naturale, caldo ed entusiasta le frasi della voce e la didascalia qui sotto, per non ripetere sempre le stesse parole. "
              "La PRIMA frase è il gancio del primo secondo: parla a chi guarda (tu, il tuo cane, il tuo gatto, la tua città) con una domanda o una sfida "
              "che si capisce anche senza conoscere il gioco, mai una statistica secca (no «Giorno 4», no «1823 animali accesi» da soli). "
              "Regole obbligatorie: stesso numero di frasi e stesso ordine; ogni frase dice la stessa cosa e resta lunga al massimo come l'originale più 15 caratteri; "
              "non aggiungere né cambiare numeri, città, nomi o razze; niente link, niente emoji nelle frasi della voce; la didascalia può avere 1-3 emoji e niente hashtag. "
              "Rispondi solo con JSON: {\"frasi\": [...], \"didascalia\": \"...\"}.\n\n" + json.dumps(richiesta, ensure_ascii=False))
    body = {"model": "claude-sonnet-5-5", "max_tokens": 1200, "messages": [{"role": "user", "content": prompt}]}
    try:
        r = urllib.request.Request("https://api.anthropic.com/v1/messages", data=json.dumps(body).encode(),
                                   headers={"x-api-key": k, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        blocchi = json.loads(urllib.request.urlopen(r, timeout=60).read())["content"]
        testo = next(b["text"] for b in blocchi if b.get("type") == "text")
        try:
            nuovo = json.loads(testo[testo.find("{"):testo.rfind("}") + 1])
        except json.JSONDecodeError:
            print("risposta di Claude non in JSON:", testo[:300].replace("\n", " ")); return frasi, didascalia
        nf = nuovo["frasi"]
        ok = len(nf) == len(frasi) and all(
            sorted(numeri(a)) == sorted(numeri(b)) and len(b) <= len(a) + 15 and intoccabili(a) <= intoccabili(b) and "http" not in b
            for (a, _), b in zip(frasi, nf))
        ok = ok and sorted(numeri(didascalia)) == sorted(numeri(nuovo["didascalia"])) and "http" not in nuovo["didascalia"]
        if not ok:
            print("variazione di Claude scartata: non rispetta le regole"); return frasi, didascalia
        return [(b, sc) for (_, sc), b in zip(frasi, nf)], nuovo["didascalia"]
    except Exception as e:
        print(f"variazione di Claude non disponibile ({e}): uso il modello fisso"); return frasi, didascalia

def main():
    if sys.argv[1] == "verifica":  # Mappa e dati prima di caricare: il caso è ancora vero? (reel.yml)
        cop = json.loads(Path(sys.argv[2]).read_text()); err = verifica(cop)
        if err:
            st = carica(STORICO, {})
            st["test_saltati"] = (st.get("test_saltati", []) + [{"quando": ORA.strftime("%Y-%m-%d %H:%M"), "formato": cop.get("formato"), "id": cop.get("id"), "motivo": f"Mappa e dati: {err}"}])[-100:]
            STORICO.write_text(json.dumps(st, ensure_ascii=False, indent=1))
            print(f"Mappa e dati: errore dimostrato, il reel si ferma: {err}"); sys.exit(78)
        print("Mappa e dati: caso verificato"); return
    parti = sys.argv[1].split(":")
    formato, uscita = parti[0], sys.argv[2]  # «fondatore:prova» è un Trial Reel: il copione è lo stesso; «paese_al_buio:testo» è la versione solo testo del test
    variante_test = next((x for x in parti[1:] if x in ("voce", "testo")), None)
    SERIE_PROVA_FINALE[0] = "finale" in parti[1:]  # 5/12: «serie:finale» con pubblica=false = l'anteprima del finale di Paolino
    if formato == "sera_18": formato = scelta_18()  # il copione e il rendimento portano il nome vero del format
    if formato == "sera_21": formato = scelta_21()
    if formato == "giorno_13": formato = scelta_13()
    if formato == "auto":
        formato = min(ORARI, key=lambda o: abs(o[0] - ORA.hour))[1]
    st = carica(STORICO, {})
    rng = random.Random(ORA.strftime("%Y%m%d%H") + formato)
    D = dati()
    try:
        try: titolo, frasi, did = FORMATI[formato](D, rng, st)
        except Salta as e0:
            if formato not in ("serie", "partita"): raise
            print(f"{formato}: {e0}; al suo posto il reel a rotazione")
            formato = scelta_21() if formato == "serie" else scelta_13(); titolo, frasi, did = FORMATI[formato](D, rng, st)
    except Salta as e:  # niente caso verificato: il reel non esce, e il motivo resta nel registro del test
        st["test_saltati"] = (st.get("test_saltati", []) + [{"quando": ORA.strftime("%Y-%m-%d %H:%M"), "formato": formato, "motivo": str(e)}])[-100:]
        STORICO.write_text(json.dumps(st, ensure_ascii=False, indent=1))
        Path(uscita).write_text(json.dumps({"salta": str(e), "formato": formato}, ensure_ascii=False))
        print(f"reel saltato ({formato}): {e}"); sys.exit(78)
    caso = st.pop("test_caso", None)
    test = TEST_FORMATI.get(formato) or (caso and caso.get("tipo") in ("paese_acceso", "staffetta_fatta"))
    # 10 prove diverse a rotazione (Alberto, 1/11: «non togliere la voce a prescindere, fai 10 prove di impatto»): voce sì/no,
    # apertura (solita, «siamo già N animali, manca il tuo?», la missione del paese virtuale più grande d'Italia), durata 48 o 32 parole.
    # Ogni reel segna la sua variante in st["varianti"]: il bot del mattino confronta views e follower per variante.
    # 2/11: da 10 varianti a 2. Con 10 varianti e formati diversi ogni variante aveva un reel ogni 2-3 giorni: nessun confronto possibile.
    # Resta una prova sola, voce sì / voce no, sempre corta (32 parole): la visione media era scesa a 7 secondi su reel da 15-20.
    # 2/11 pomeriggio, Alberto: i reel senza voce, solo scritte, non vanno. Sempre con la voce.
    VARIANTI = [("voce", "solita", 32)]
    nv = st.get("variante_n", 0); st["variante_n"] = nv + 1
    voce_v, apertura, max_parole = VARIANTI[nv % len(VARIANTI)]
    if FRASI_FISSE.get(formato):  # quiz e figurine: testi scritti apposta
        voce_v, apertura, max_parole = (variante_test or "voce"), "fissa", FRASI_FISSE[formato]  # 15/11: prima valeva 45 per tutti
        test_like = True
    else: test_like = False
    if test:  # test di crescita: frasi fisse (niente riscrittura, il gancio è quello del test), voce o solo testo come da piano
        voce_v, apertura, max_parole = (variante_test or "voce"), "gancio", 40
    if formato in ("star", "missione", "neopresidente"): apertura = "solita"  # hanno già la loro apertura
    tot_luci = len(luci(D))
    if apertura == "comunita":
        frasi.insert(0, (f"Siamo già {tot_luci} animali d'Italia. Manca il tuo?", {"tipo": "numero", "grande": str(tot_luci), "sotto": "animali veri, una sola grande famiglia 🐾"}))
    elif apertura == "missione":
        frasi.insert(0, ("Stiamo costruendo il paese virtuale con più animali d'Italia.", {"tipo": "mappa", "luci": luci(D)}))
    # Niente scena SEGUO dentro il video: l'1/11 occupava 5 secondi su 15 e chi guardava scorreva via (views da 3.000 a meno di 1.000).
    # La richiesta di seguire resta dove non ruba il contenuto: la scritta fissa in alto («➕ Seguici +30»), la didascalia e le risposte ai commenti.
    # 8/11: «senza_bonus» (didascalia che ha già la sua richiesta) non vuol dire «reel per le attività»: prima tutti questi reel prendevano gli hashtag dei veterinari
    per_attivita = formato == "attivita"
    if st.pop("senza_bonus", False) or per_attivita:
        did = did.strip() + "\n\n"
    else:  # una richiesta sola: con 8 richieste diverse in didascalia (ottobre) non se ne faceva nessuna
        if "città e nome" not in did: did = did.strip() + "\n\n👇 Commenta la tua città e il nome del tuo cane o gatto (es. «Treviso, Luna, cane»): si accende sulla mappa col tuo @."
        if formato != "star": did = did.strip() + "\n📸 Ci segui? Mandaci in privato una foto o 5 secondi di video del tuo animale che corre o gioca: finisce nei nostri reel, col tuo @!"
        # dal 30/10 sera, togliendo questa riga, i follower sono passati da circa 250 a 20-30 al giorno: resta sempre
        did = did.strip() + f"\n\n➕ Seguici e scrivi SEGUO: {PS} punti" + (" e il costume di Halloween per il tuo animale" if ORA.date().isoformat() <= "2026-11-02" else " e le lucine sulla cuccia") + ". Nei reel mettiamo prima gli animali di chi ci segue."
        fw = D.get("follower") or {}
        if fw.get("n") and fw["n"] < 2000:  # il traguardo di tutti: per ora la priorità sono i follower
            did = did.strip() + f"\n\n🎆 A 2.000 follower facciamo i fuochi d'artificio su tutta la mappa d'Italia: ne mancano {2000 - fw['n']}. Seguici e dillo a un amico!"
    if not per_attivita and not test and not test_like:  # nel reel per le attività la parola PRENOTA non si tocca; nel test il gancio resta quello scelto
        frasi, did = varia(frasi, did, D)
    frasi = taglia(frasi, max_parole)
    mostrati = sorted({sc.get("utente") for _, sc in frasi if sc.get("utente")} | set(st.pop("tag_extra", [])))
    if not per_attivita and not test:  # 15/11: la gara degli amici (commenti.py): chi porta più amici entro domenica vince un accessorio vero sulla mappa
        did = did.strip() + "\n👑 Gara degli amici: tagga chi ha un cane o un gatto. Chi porta più amici entro domenica alle 20 vince la Corona sulla mappa!"
    if mostrati:
        did = did.strip() + "\n\n🐾 In questo reel: " + " ".join("@" + u for u in mostrati)
    # gli hashtag delle città nel reel: chi cerca la propria città lo trova
    citta = []
    for _, sc in frasi:
        for c in [sc.get("comune")] + [r.get("valore") for r in sc.get("righe", [])] + [x.get("nome") for x in sc.get("citta", [])] + \
                 [sc.get(k, {}).get("titolo") for k in ("sinistra", "destra") if isinstance(sc.get(k), dict)]:
            if c and isinstance(c, str) and not c.startswith(("Fondatore", "Arbitro")) and c not in ("Cani", "Gatti") and not re.search(r"\d", c):
                h = re.sub(r"[^a-z]", "", unicodedata.normalize("NFD", c.lower()).encode("ascii", "ignore").decode())
                if 2 < len(h) < 25 and h not in citta: citta.append(h)
    tag_citta = " ".join("#" + h for h in citta[:5])
    voce_ia = voce_v == "voce"  # senza voce artificiale niente avviso in didascalia
    did = did.strip() + ("\n\nVoce generata con IA.\n\n" if voce_ia else "\n\n") + ("#veterinario #toelettatura #petshop #pensioneperanimali #animalidomestici " if per_attivita else st.pop("hashtag", "#cani #gatti #italia #canicontrogatti #animalidomestici ")) + tag_citta
    intro = st.pop("intro", None)
    intro_3d = st.pop("intro_3d", None)
    giro_info = st.pop("giro_info", None)
    schermo_pulito = st.pop("schermo_pulito", False)
    avvento_info = st.pop("avvento_info", None)
    serie_info = st.pop("serie_info", None)
    cartone = st.pop("cartone", False); parole_colore = st.pop("parole_colore", None)  # 16/11: Paolino a cartone, sottotitoli colorati
    sott_top = st.pop("sottotitoli_top", None)
    # l'aspetto grafico a rotazione: mai uguale ai due reel prima (reel/modello/scene.py, TEMI)
    temi = ["notte", "tramonto", "aurora", "giorno", "neon"]  # colori resi abbastanza scuri da passare il controllo di contrasto (reel/modello/scene.py)
    gia = st.get("temi", [])[-2:]
    tema = rng.choice([t for t in temi if t not in gia])
    st["temi"] = (st.get("temi", []) + [tema])[-10:]
    id_reel = ORA.strftime("%Y-%m-%d-%H%M") + "-" + formato
    st["varianti"] = dict(list({**st.get("varianti", {}), id_reel: f"{voce_v}-{apertura}-{max_parole}"}.items())[-200:])
    copione = {"voce": voce_ia, "variante": f"{voce_v}-{apertura}-{max_parole}", "tema": tema, "id": id_reel, "formato": formato, "testata": {"titolo": titolo},
               "conteggio": {"cani": D["cani"], "gatti": D["gatti"]}, "frasi": [{"testo": t, "scena": sc} for t, sc in frasi],
               "banner": st.pop("banner_reel", "💬 Commenta città e nome del tuo animale 👇"), "didascalia": did,
               "tag": [u for u in mostrati if u.lower() not in ESCLUSI],
               # 15/11: fino a 3 padroni in vista che ci seguono già ricevono l'invito a collaborare: se accettano, il reel va anche sul loro profilo
               "collab": [x["utente"] for _, sc in frasi if sc.get("tipo") == "padroni" for x in sc["persone"] if x["utente"].lower() in D["seguono"]][:3], "copertina": st.pop("copertina", None), **({"intro": intro} if intro else {}), **({"intro_3d": intro_3d} if intro_3d and not intro else {}), **({"giro": giro_info} if giro_info else {}), **({"avvento": avvento_info} if avvento_info else {}), **({"serie": serie_info} if serie_info else {}), **({"cartone": True} if cartone else {}), **({"parole_colore": parole_colore} if parole_colore else {}), **({"sottotitoli_top": sott_top} if sott_top else {}), **({"schermo_pulito": True} if schermo_pulito else {}),
               **({"test": {"nome": "crescita-1", "formato": formato, "variante": voce_v, "slot": ORA.strftime("%H:%M"), "caso": caso}} if test else {})}
    if test: copione.pop("intro", None); copione.pop("intro_3d", None)  # nel test il primo fotogramma è il gancio: niente video prima
    oggi = ORA.date()  # 15/11: chi è stato taggato e quando (motore/copione.py padroni: riposo di 3 giorni tra un tag e l'altro)
    st["taggati"] = {u: g for u, g in {**st.get("taggati", {}), **{u.lower(): oggi.isoformat() for u in copione["tag"]}}.items()
                     if (oggi - date.fromisoformat(g)).days < 15}
    Path(uscita).write_text(json.dumps(copione, ensure_ascii=False, indent=1))
    STORICO.write_text(json.dumps(st, ensure_ascii=False, indent=1))
    print(f"copione {copione['id']}: " + " / ".join(t for t, _ in frasi))

if __name__ == "__main__":
    main()
