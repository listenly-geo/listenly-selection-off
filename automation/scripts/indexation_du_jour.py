#!/usr/bin/env python3
"""Chaque jour : choisit 10 pages de moments a faire indexer, verifie chaque URL .org et son etat
dans la Search Console (API d'inspection, lecture seule), ecrit pages/podcast-btb/data/indexation_du_jour.json.
Selection : pages de MOMENTS validees par le systeme (gate=True), pas les fiches question.
La demande d'indexation elle-meme se fait a la main (session Claude + Chrome, validation par page).
Secret : GSC_SERVICE_ACCOUNT_JSON. Ne bloque jamais le workflow : en cas d'erreur, la liste est ecrite quand meme."""
import os, sys, json, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import requests
import moment_urls as mu   # 21/11/2026 : adresses par question (le slug vient du titre valide)

PAGES = "pages/podcast-btb"
OUT = f"{PAGES}/data/indexation_du_jour.json"
SITE = os.environ.get("GSC_SITE", "sc-domain:listenly.org")
BASE = "https://listenly.org/podcast-btb/"
N = 10
RETARD = []    # slug/id des fiches en retard (non demandees la veille), prioritaires
SOURCES = {}   # slug/id -> "connu" | "mot_cle" (08/11/2026 : repartition 50/50 pendant 14 jours, puis reglage selon la Search Console)
QUOTA_CONNU = 5
QUOTA_MOTCLE = 5
MAX_PAR_PODCAST = 3
# 25/12/2026 (Etienne) : les 10 fiches du jour sont d'abord celles des PROSPECTS (la fiche exemple de leur mail), 1 fiche par prospect et par jour.
# Liste des prospects : data/podcasts_prospects.json (ecrite par la synchro depuis le moteur MarketForge). Fichier absent ou illisible = AUCUN prospect :
# la selection retombe alors exactement sur l'ancien fonctionnement (podcasts connus + mots-cles).
QUOTA_PROSPECT = 10
MAX_PAR_PROSPECT = 1
PROSPECTS = set()
try:
    _pp = json.load(open("pages/podcast-btb/data/podcasts_prospects.json", encoding="utf-8"))
    PROSPECTS = set(_pp.get("slugs", _pp) if isinstance(_pp, dict) else _pp)
except Exception:
    PROSPECTS = set()
REJETS = []   # 19/11/2026 : fiches ecartees par le filtre « sens dans la recherche »


def volumes_motcle():
    """08/11/2026 : volumes Google Ads des questions du reservoir (volume_reservoir_connus.py). {slug/id: volume}.
    Seules les questions a 100 recherches/mois ou plus sont des fiches 'mot-cle'."""
    import hashlib, re
    try:
        d = json.load(open("automation/moments_connus/volumes_reservoir.json", encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if d.get("statut") != "connecte":
        return {}
    out = {}
    for v in d.get("items", {}).values():
        if v.get("volume", 0) >= 100:
            norm = re.sub(r"\s+", " ", (v["question"] or "").strip().lower())
            mid = hashlib.sha1(f"{v['podcast_slug']}|{norm}".encode("utf-8")).hexdigest()[:10]
            out[f"{v['podcast_slug']}/{mid}"] = v["volume"]
    return out


def choisir():
    """Methode du 17/10/2026 : d'abord la DEMANDE reelle (volume Google Ads du theme de la fiche),
    puis la note. Seules les fiches avec un volume > 0 sont retenues. Plafond 3 par podcast.
    Exclut les pages deja demandees (indexation_demandees.json et index_requests.json)."""
    scores = json.load(open(f"{PAGES}/data/moments_scores.json", encoding="utf-8"))
    scores = scores.get("scores", scores)
    try:
        dem_raw = json.load(open(f"{PAGES}/data/demande_par_fiche.json", encoding="utf-8"))
        demande = dem_raw.get("fiches", {})
        # 26/10/2026 : si les volumes ne sont pas du jour (Keyword Planner en echec), on ne les utilise pas.
        # La selection continue alors avec la seule note de qualite (score_final).
        if str(dem_raw.get("date", ""))[:10] != datetime.date.today().isoformat():
            demande = {}
    except (OSError, json.JSONDecodeError):
        demande = {}
    deja = set()
    for f in ("indexation_demandees.json", "index_requests.json", "indexees_verifiees.json"):  # 02/11/2026 : pages verifiees indexees
        try:
            d = json.load(open(f"{PAGES}/data/{f}", encoding="utf-8"))
            if isinstance(d, dict):
                # 28/10/2026 : "urls_en_attente" = pages NON demandees (quota/outil absent) -> restent proposables.
                for kq, v in d.items():
                    if kq == "urls_en_attente":
                        continue
                    if isinstance(v, list):
                        deja.update(x for x in v if isinstance(x, str))
                    elif isinstance(v, dict):
                        # 21/10/2026 : journal par date (urls_demandees, deja_indexees)
                        # 28/10/2026 : une journee ou "0 demande envoyee" ne fait exclure aucune de ses URL.
                        aucune = v.get("urls_demandees") == 0 or str(v.get("resultat", "")).startswith("0 demande")
                        for kk in ("urls_demandees", "deja_indexees", "urls"):
                            if aucune and kk == "urls":
                                continue
                            val = v.get(kk, [])
                            if isinstance(val, list):
                                deja.update(x for x in val if isinstance(x, str))
                # 21/10/2026 : seules les URL REELLEMENT demandees ou deja indexees sont exclues.
                # Les entrees "en attente" (non demandees faute de Claude in Chrome) restent proposables.
                for h in d.get("historique", []):
                    txt = (h.get("resultat", "") + " " + h.get("essai", ""))
                    # 28/10/2026 : "0 demande envoyee" = rien n'a ete demande, donc rien a exclure.
                    if "en attente" in txt or "NON demandee" in txt or h.get("urls_demandees") == 0 \
                            or str(h.get("resultat", "")).startswith("0 demande"):
                        continue
                    deja.update(h.get("urls", []))
        except (OSError, json.JSONDecodeError):
            pass
    # 31/12/2026 (Etienne) : memoire des pages DEJA INDEXEES. Le controle Search Console du suivi (gsc_pull.py) ecrit l'etat de
    # chaque page dans data/gsc/indexation_moments.json : toute fiche « indexee » n'est plus jamais proposee.
    try:
        for kx, vx in json.load(open("data/gsc/indexation_moments.json", encoding="utf-8")).items():
            if isinstance(vx, dict) and vx.get("etat") == "indexee":
                deja.add(BASE + "m/" + kx)
    except (OSError, json.JSONDecodeError):
        pass
    # 21/11/2026 : une fiche deja demandee/indexee l'est sous l'une OU l'autre adresse (code ou question) :
    # on ajoute la forme ancienne (code) de chaque adresse connue, car les comparaisons plus bas utilisent le code.
    for u in list(deja):
        if "/podcast-btb/m/" in u:
            k = mu.path_to_key(u)
            if k:
                deja.add(BASE + "m/" + k)
    # 09/11/2026 (Etienne) : REGLE — les fiches choisies mais NON demandees faute de quota/outil (urls_en_attente du
    # journal) passent AVANT TOUTES LES AUTRES le lendemain, tant qu'elles ne sont ni demandees ni indexees.
    retard = []
    try:
        jr = json.load(open(f"{PAGES}/data/index_requests.json", encoding="utf-8"))
        for kd in sorted(jr):
            v = jr[kd]
            if isinstance(v, dict):
                for u in (v.get("urls_en_attente") or []):
                    if isinstance(u, str) and "/podcast-btb/m/" in u and u not in deja and u not in retard:
                        retard.append(u)
    except (OSError, json.JSONDecodeError):
        pass
    RETARD.clear()
    RETARD.extend(mu.path_to_key(u) or u.split("/podcast-btb/m/", 1)[1].strip("/") for u in retard)
    # 18/10/2026 : seuls les podcasts des niveaux ouverts (trafic_seo.json > niveaux_ouverts) sont proposes
    try:
        niv = json.load(open(f"{PAGES}/data/priorite_podcasts.json", encoding="utf-8")).get("niveaux", {})
        ouverts = set(json.load(open("automation/marketforge_engine/trafic_seo.json", encoding="utf-8")).get("niveaux_ouverts") or ["A"])
    except (OSError, json.JSONDecodeError):
        niv, ouverts = {}, {"A"}
    # 21/10/2026 : une page n'est proposee a l'indexation que si son titre SEO est deja ecrit
    # (titres_seo.json, cle slug/id). Sans titre, on ne demande pas l'indexation.
    try:
        titres = json.load(open(f"{PAGES}/data/titres_seo.json", encoding="utf-8"))
        titres = titres.get("titres", titres)
    except (OSError, json.JSONDecodeError):
        titres = {}
    # 02/11/2026 : niveau B ouvert seulement pour les podcasts qui ont deja des clics, et seulement quand
    # le stock titre du niveau A passe sous 20 fiches.
    try:
        prouves = {x["podcast"] for x in json.load(open("data/gsc/resultats_par_podcast.json", encoding="utf-8")).get("detail", []) if x.get("clics", 0) > 0}
    except (OSError, json.JSONDecodeError):
        prouves = set()
    stock_A = sum(1 for key, v in scores.items()
                  if isinstance(v, dict) and v.get("gate") and niv.get(key.split("/", 1)[0], "C") == "A"
                  and titres.get(key) and BASE + "m/" + key not in deja)
    ouvrir_B = stock_A < 20
    # 02/12/2026 (Etienne) : « The Daily seulement ». Reglage : data/selection_reglages.json
    # {"podcasts_seuls": [...], "max_par_podcast": N}. Liste vide ou fichier absent = comportement normal.
    try:
        _reg = json.load(open(f"{PAGES}/data/selection_reglages.json", encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        _reg = {}
    SEULS = set(_reg.get("podcasts_seuls") or [])
    global MAX_PAR_PODCAST
    MAX_PAR_PODCAST = int(_reg.get("max_par_podcast") or 3) if SEULS else 3
    cands = []
    motcle = volumes_motcle()
    # 08/11/2026 : les fiches rallongees aujourd'hui (enrichir_du_jour.py) passent en premier dans leur groupe
    try:
        enrichies = set(json.load(open(f"{PAGES}/data/enrichies_du_jour.json", encoding="utf-8")).get("cles", []))
    except (OSError, json.JSONDecodeError):
        enrichies = set()
    # 09/12/2026 (Etienne : « chaque jour mes 10 fiches pretes ») : la note (gate) est calculee AVANT la rallonge de la
    # reponse. Une fiche dont la reponse est deja rallongee (>= 110 mots) et qui a son titre court est donc proposable
    # meme si sa note d'avant rallonge est sous le seuil. Sans cela le stock de fiches « gate » The Daily est epuise.
    _cache_longues = {}
    def reponse_longue(key):
        slug, mid = key.split("/", 1)
        if slug not in _cache_longues:
            try:
                _cache_longues[slug] = json.load(open(f"{PAGES}/data/moments/{slug}.json", encoding="utf-8")).get("entries", {})
            except (OSError, json.JSONDecodeError):
                _cache_longues[slug] = {}
        f = (_cache_longues[slug].get(mid) or {}).get("f")
        if isinstance(f, list):
            f = " ".join(x for x in f if isinstance(x, str))
        return isinstance(f, str) and len(f.split()) >= 110
    for key, v in scores.items():
        if not isinstance(v, dict):
            continue
        if not v.get("gate") and not (titres.get(key) and reponse_longue(key)):
            continue
        # 28/12/2026 (Etienne) : le reglage « podcasts_seuls » ne vise que les podcasts connus ; les PROSPECTS passent toujours (prioritaires).
        if SEULS and key.split("/", 1)[0] not in SEULS and key.split("/", 1)[0] not in PROSPECTS:
            continue
        lvl = niv.get(key.split("/", 1)[0], "C")
        vol = (demande.get(key) or {}).get("volume", 0)
        if key.split("/", 1)[0] in PROSPECTS:
            SOURCES[key] = "prospect"   # 25/12/2026 : fiche d'un podcast prospect, prioritaire pour Google
            vol = max(vol, motcle.get(key, 0))
        elif lvl in ouverts:
            SOURCES[key] = "connu"
        elif lvl not in ouverts:
            # 13/11/2026 : fiche 'mot-cle' = toute fiche validee d'un podcast moins connu (niveaux B/C).
            # Le volume Google Ads n'est plus qu'un bonus de tri (volumes figes), jamais un filtre.
            SOURCES[key] = "mot_cle"
            vol = max(vol, motcle.get(key, 0))
        else:
            continue
        # 21/10/2026 : élargi. Les pages avec volume passent d'abord (tri par volume), puis les autres niveau A par note.
        if BASE + "m/" + key in deja:
            continue
        cands.append((-(vol + (10**9 if key in enrichies else 0)), -(v.get("score_final") or 0), key))
    cands.sort()
    # 28/10/2026 : plus de plafond ici. Le plafond par podcast (3) et les N pages sont appliques dans main(),
    # apres verification du titre : sinon les 30 premiers (souvent sans titre) bloquaient les pages deja titrees.
    out = [(k.split("/", 1)[0], k.split("/", 1)[1], -sc) for _, sc, k in cands]
    return out, titres


def titre_pour(slug, mid, titres):
    """Titre existant, sinon titre genere (meme regle que seo_title). None si pas assez propre."""
    key = slug + "/" + mid
    if titres.get(key):
        return titres[key]
    try:
        d = json.load(open(f"{PAGES}/data/moments/{slug}.json", encoding="utf-8"))
        q = d["entries"][mid]["q"]
        name = d.get("podcast") or slug
    except (OSError, KeyError, json.JSONDecodeError):
        return None
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("mam", "automation/scripts/moteur_autonome_moments.py")
        mam = importlib.util.module_from_spec(spec); spec.loader.exec_module(mam)
        t = mam.seo_title(q, name)
    except Exception:
        return None
    if t["tronque"] or t["alerte_longueur"]:
        # 04/12/2026 (Etienne : « il faut absolument 10 fiches The Daily par jour ») : 3 fiches etoffees etaient ecartees
        # faute de titre. Si Claude ne rend rien de valide, repli sans IA : la question raccourcie a la proposition utile.
        r = titre_reecrit(q, name) or titre_repli(q)
        return r
    if False:
        # 01/12/2026 (Etienne : « rends-le plus flexible ») : 632 fiches sur 645 avaient une question trop longue
        # et etaient ecartees faute de titre. Claude Haiku reformule alors la question en titre court (meme regle
        # que enrichir_du_jour.titre_court) ; le titre passe ensuite les memes controles (coherence, sens, GSC).
        return titre_reecrit(q, name)
    return t["titre"]


_LLM_APPELS = [0]
LLM_MAX_PAR_RUN = 200   # garde-fou de cout : ~1 appel Haiku par fiche essayee


def titre_repli(question):
    """Repli sans IA : coupe la question avant « and / while / , » puis au dernier mot entier, termine par « ? »."""
    suffix = " | Listenly"
    room = 58 - len(suffix)
    t = question.strip().rstrip("?").strip()
    for sep in (" and how ", " and what ", " and why ", " while ", " compared to ", " versus ", ", ", " and "):
        i = t.lower().find(sep)
        if i > 20:
            t = t[:i]
            break
    if len(t) + 1 > room:
        return None   # jamais de titre coupe au milieu d'une phrase : on prefere ecarter la fiche
    t = t.strip(" ,;:-") + "?"
    t = t[:1].upper() + t[1:]
    return t + suffix if len(t) > 12 and len(t + suffix) <= 58 else None


def titre_reecrit(question, podcast):
    """Titre court en question (<= 58 caracteres avec ' | Listenly'), reformule par Claude. None si impossible.
    07/12/2026 : 3 fiches a 6,4-6,8/10 etaient ecartees « sans titre » car Claude depassait la limite. Desormais, un titre trop
    long lui est renvoye a raccourcir (jusqu'a 5 tours) au lieu d'abandonner."""
    cle = os.environ.get("ANTHROPIC_API_KEY")
    if not cle:
        return None
    suffix = " | Listenly"
    room = 58 - len(suffix)
    import urllib.request

    def appel(consigne):
        if _LLM_APPELS[0] >= LLM_MAX_PAR_RUN:
            return None
        _LLM_APPELS[0] += 1
        body = json.dumps({"model": "claude-haiku-4-5-20251001", "max_tokens": 80,
                           "messages": [{"role": "user", "content": consigne}]}).encode()
        req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, method="POST", headers={
            "x-api-key": cle, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                t = json.loads(r.read())["content"][0]["text"].strip(' "\n')
        except Exception:
            return None
        t = _re.sub(r"\s+", " ", t)
        if t and not t.endswith("?"):
            t += "?"
        return t[:1].upper() + t[1:]

    t = appel(f"Rewrite this podcast question as a short natural Google search question in English, at most "
              f"{room} characters including the final question mark, keeping its meaning and its main "
              f"keywords. Name the subject explicitly (no 'someone', no pronouns). No quotes, reply with the question "
              f"only.\n\n{question}")
    for tour in range(5):
        if not t:
            return None
        if len(t) > 12 and len(t + suffix) <= 58:
            return t + suffix
        cible = max(room - 4 * (tour + 1), 24)
        t = appel(f"This question is {len(t)} characters, too long. Shorten it to at most {cible} characters including "
                  f"the final question mark, keeping the subject and the main keyword. Reply with the question only.\n\n{t}")
    return None


import re as _re
import unicodedata as _ud

_STOP = set("the and for with that this what how why when who can does did are was were you your our from into about "
            "les des une est que qui pour dans sur avec par aux ces ses son sont pas plus comme quoi quel quelle "
            "comment pourquoi quand peut faut fait faire etre avoir".split())


def _mots(s):
    s = _ud.normalize("NFKD", s.lower()).encode("ascii", "ignore").decode()
    return [w for w in _re.findall(r"[a-z0-9]+", s) if len(w) >= 3 and w not in _STOP]


def titre_coherent(question, titre):
    """27/11/2026 : le titre SEO doit rester la question (raccourcie ou reformulee). Refuse un titre trop court pour une
    recherche, un titre dont les noms propres n'apparaissent pas dans la question (ex. Redbox+ au lieu de Kaizen), ou
    sans lien de sens avec elle. Retourne (ok, raison)."""
    coeur = titre.split(" | ")[0].split(" — ")[0].strip()
    mt = _mots(coeur)
    interro = _re.match(r"(what|how|why|when|who|which|can|is|are|will|do|does|should|could|would|comment|pourquoi|quel|quelle|quels|est-ce)\b", coeur.lower())
    if len(coeur.split()) < 3 or len(mt) < 2 or (len(coeur.split()) < 5 and not interro):
        return False, "titre trop court ou trop vague pour une recherche"
    st = lambda w: w[:4]
    sq = {st(w) for w in _mots(question)}
    propres = [w for w in _re.findall(r"[A-Z][\w'+&.-]+", " ".join(coeur.split()[1:])) if len(w) >= 3 and not w.isupper() and not _re.fullmatch(r"[A-Z]*s", w)]
    pm = [st(_mots(w)[0]) for w in propres if _mots(w)]
    if pm and not any(x in sq for x in pm):
        return False, "le titre parle d'un autre sujet que la question (%s)" % ", ".join(propres[:3])
    commun = sum(1 for w in mt if st(w) in sq)
    if commun / len(mt) < 0.25:
        return False, "titre sans lien avec la question (%d/%d mots en commun)" % (commun, len(mt))
    return True, ""


def token():
    from google.oauth2 import service_account
    from google.auth.transport.requests import Request
    info = json.loads(os.environ["GSC_SERVICE_ACCOUNT_JSON"])
    creds = service_account.Credentials.from_service_account_info(
        info, scopes=["https://www.googleapis.com/auth/webmasters.readonly"])
    creds.refresh(Request())
    return creds.token


def inspecter(tok, url):
    r = requests.post("https://searchconsole.googleapis.com/v1/urlInspection/index:inspect",
                      headers={"Authorization": f"Bearer {tok}"},
                      json={"inspectionUrl": url, "siteUrl": SITE}, timeout=60)
    r.raise_for_status()
    s = r.json().get("inspectionResult", {}).get("indexStatusResult", {})
    return {"verdict": s.get("verdict"), "etat": s.get("coverageState"),
            "robots": s.get("robotsTxtState"), "indexation_bloquee": s.get("indexingState")}


def http(url):
    try:
        return requests.head(url, allow_redirects=True, timeout=30).status_code
    except requests.RequestException:
        return None


# 25/11/2026 (Etienne) : la selection privilegie les fiches DEJA EN LIGNE sur listenly.org (200), y compris celles
# en noindex (trop fines) : une fois rallongees et envoyees au site, elles deviennent indexables. Les fiches absentes
# du site (404) ne passent qu'en dernier recours. On sonde l'ancienne adresse (code), qui suit la redirection vers
# l'adresse par question si le site la connait deja.
EN_LIGNE = {}      # slug/id -> {"status", "url", "noindex"}
ADRESSES = {}      # slug/id -> adresse reellement en ligne choisie
CACHE_LIGNE = f"{PAGES}/data/en_ligne.json"


def sonder(key):
    url = BASE + "m/" + key
    try:
        r = requests.get(url, allow_redirects=True, timeout=30, headers={"User-Agent": "Mozilla/5.0 (listenly-selection)"})
    except requests.RequestException:
        return {"status": None}
    corps = (r.text or "")[:80000].lower()
    noindex = "noindex" in r.headers.get("X-Robots-Tag", "").lower() or 'name="robots" content="noindex' in corps
    return {"status": r.status_code, "url": r.url.split("?")[0], "noindex": bool(noindex)}


def sonder_lot(keys, maxi=400):
    """Sonde les premieres fiches de la liste (8 en parallele), cache du jour dans en_ligne.json."""
    from concurrent.futures import ThreadPoolExecutor
    jour = datetime.date.today().isoformat()
    if not EN_LIGNE:
        try:
            c = json.load(open(CACHE_LIGNE, encoding="utf-8"))
            if c.get("date") == jour:
                EN_LIGNE.update(c.get("fiches", {}))
        except (OSError, json.JSONDecodeError):
            pass
    a_faire = [k for k in keys[:maxi] if k not in EN_LIGNE]
    if a_faire:
        with ThreadPoolExecutor(max_workers=8) as ex:
            for k, r in zip(a_faire, ex.map(sonder, a_faire)):
                EN_LIGNE[k] = r
        try:
            json.dump({"date": jour, "fiches": EN_LIGNE}, open(CACHE_LIGNE, "w", encoding="utf-8"), ensure_ascii=False)
        except OSError:
            pass


def prioriser_en_ligne(keys, maxi=200):
    """Fiches deja en ligne d'abord (indexables avant noindex), puis les autres, ordre de note conserve."""
    sonder_lot(keys, maxi)
    ok = [k for k in keys if (EN_LIGNE.get(k) or {}).get("status") == 200]
    ok.sort(key=lambda k: bool(EN_LIGNE[k].get("noindex")))   # tri stable : indexables d'abord
    return ok + [k for k in keys if k not in set(ok)]


def archiver_liste_precedente():
    """27/11/2026 (Etienne) : le suivi est 100 % automatique. Avant d'ecraser la liste du jour, la liste de la veille
    (ou d'un jour precedent) est ajoutee au journal des demandes (index_requests.json). Le controle Search Console
    verifie ensuite ces pages : elles apparaissent « En cours » puis « Indexe » sans aucune saisie."""
    try:
        ancienne = json.load(open(f"{PAGES}/data/indexation_du_jour.json", encoding="utf-8"))
        jour = ancienne.get("date")
        if not jour or jour >= datetime.date.today().isoformat():
            return
        try:
            exclues = set(json.load(open(f"{PAGES}/data/fiches_exclues.json", encoding="utf-8")).get("cles", []))
        except (OSError, json.JSONDecodeError):
            exclues = set()
        urls = [u["url"] for u in ancienne.get("urls", []) if "/m/" in u["url"]
                and "/".join(u["url"].split("/m/")[1].split("/")[:2]) not in exclues]
        fp = f"{PAGES}/data/index_requests.json"
        req = json.load(open(fp, encoding="utf-8"))
        e = req.get(jour)
        if isinstance(e, dict) and e.get("urls_demandees"):
            return   # 29/11/2026 : journee deja enregistree (vague partielle, quota) : on n'ajoute pas les fiches non demandees
        if not isinstance(e, dict):
            e = {"urls_demandees": [], "urls_en_attente": [], "deja_indexees": [], "essai": "", "resultat": ""}
        deja = set(e.get("urls_demandees", []))
        for v in req.values():
            if isinstance(v, dict):
                deja |= set(v.get("urls_demandees", []))
        nouvelles = [u for u in urls if u not in deja]
        if nouvelles:
            # 31/12/2026 (Etienne) : l'archivage ne PROUVE PAS qu'une demande a ete faite a Google (les listes des 26-28/12
            # ne l'ont jamais ete). Les fiches vont donc en « urls_en_attente » : elles repassent en tete de la liste suivante
            # tant qu'une vague reelle (Claude + Chrome) ne les a pas inscrites dans « urls_demandees » ou « deja_indexees ».
            e["urls_en_attente"] = list(e.get("urls_en_attente", [])) + [u for u in nouvelles if u not in e.get("urls_en_attente", [])]
            e.setdefault("note", "Liste du jour archivee automatiquement (NON demandee a Google tant qu'une vague n'est pas faite)")
            req[jour] = e
            json.dump(req, open(fp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            print(f"archivage : {len(nouvelles)} fiche(s) de la liste du {jour} ajoutee(s) au journal")
    except (OSError, json.JSONDecodeError, KeyError) as ex:
        print("archivage impossible :", ex)


def main():
    archiver_liste_precedente()
    items = []
    try:
        tok = token() if os.environ.get("GSC_SERVICE_ACCOUNT_JSON") else None
    except Exception:
        tok = None
    cands, titres = choisir()
    # 28/12/2026 (Etienne) : stock de fiches prospects disponibles, lu par le moteur d'extraction (moteur-marketforge-gha) pour decider
    # s'il doit extraire des podcasts connus (seulement si le stock est sous le seuil). Fichier public : data/stock_prospects.json.
    try:
        _pc = [c for c in cands if c[0] in PROSPECTS]
        json.dump({"date": datetime.date.today().isoformat(), "fiches": len(_pc), "podcasts": len({c[0] for c in _pc}),
                   "note": "fiches prospects proposables (notees, jamais demandees a Google) au moment du choix du jour"},
                  open(f"{PAGES}/data/stock_prospects.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    except Exception:
        pass
    sonder_lot([a + "/" + b for a, b, _ in cands], 400)
    def _en_ligne(c):
        return (EN_LIGNE.get(c[0] + "/" + c[1]) or {}).get("status") == 200
    cands_ligne = sorted([c for c in cands if _en_ligne(c)], key=lambda c: bool(EN_LIGNE[c[0] + "/" + c[1]].get("noindex")))
    cands_reste = [c for c in cands if not _en_ligne(c)]
    nouveaux = {}
    chosen = []
    par_podcast = {}
    deja_indexees_nouvelles = []
    # 02/11/2026 : repartition 70 % / 30 %. 7 pages sur 10 vont aux podcasts qui ont deja des clics
    # (data/gsc/resultats_par_podcast.json), les 3 autres a des podcasts nouveaux. Les places restantes sont
    # completees par n'importe quelle page disponible.
    prouves = set()
    try:
        rp = json.load(open("data/gsc/resultats_par_podcast.json", encoding="utf-8"))
        prouves = {x["podcast"] for x in rp.get("detail", []) if x.get("clics", 0) > 0}
    except (OSError, json.JSONDecodeError):
        pass
    QUOTA_PROUVES = round(N * 0.7)
    vus = set()

    try:
        exclues = set(json.load(open(f"{PAGES}/data/fiches_exclues.json", encoding="utf-8")).get("cles", []))
    except (OSError, json.JSONDecodeError):
        exclues = set()

    def essayer(slug, mid, score):
        if (slug, mid) in vus or (slug + "/" + mid) in exclues:
            return
        vus.add((slug, mid))
        if par_podcast.get(slug, 0) >= (MAX_PAR_PROSPECT if slug in PROSPECTS else MAX_PAR_PODCAST):
            return
        titre = titre_pour(slug, mid, titres)
        if not titre:
            return
        # 27/11/2026 (Etienne) : controle de coherence titre/question. Titre derive ou trop court : on tente le titre
        # regenere depuis la question ; s'il ne convient pas non plus, la fiche est ecartee (jamais proposee a Google).
        try:
            dq = json.load(open(f"{PAGES}/data/moments/{slug}.json", encoding="utf-8"))
            question = dq["entries"][mid]["q"]
            nom = dq.get("podcast") or slug
        except (OSError, KeyError, json.JSONDecodeError):
            question = None
        if question:
            ok, raison = titre_coherent(question, titre)
            if not ok:
                try:
                    import importlib.util
                    spec = importlib.util.spec_from_file_location("mam", "automation/scripts/moteur_autonome_moments.py")
                    mam = importlib.util.module_from_spec(spec); spec.loader.exec_module(mam)
                    t2 = mam.seo_title(question, nom)
                    ok2, _ = titre_coherent(question, t2["titre"])
                    if ok2 and not t2["tronque"] and not t2["alerte_longueur"]:
                        titre = t2["titre"]
                        nouveaux[slug + "/" + mid] = titre
                        ok = True
                except Exception:
                    pass
            if not ok:
                REJETS.append({"cle": slug + "/" + mid, "titre": titre, "raison": raison})
                return
        # 19/11/2026 (Etienne) : filtre « sens dans la recherche ». Une question incomprehensible sans l'episode,
        # centree sur une personne/entreprise inconnue ou sans interet durable n'est jamais proposee a Google ;
        # un bon sujet au titre flou recoit un titre plus clair.
        try:
            import sens_recherche as sr
            q = json.load(open(f"{PAGES}/data/moments/{slug}.json", encoding="utf-8"))["entries"][mid]["q"]
            j = sr.juger(slug + "/" + mid, q, titre, slug)
        except Exception:
            j = None
        if j and j["verdict"] == "rejeter":
            REJETS.append({"cle": slug + "/" + mid, "titre": titre, "raison": j.get("raison", "")})
            return
        if j and j["verdict"] == "retitrer" and j.get("titre"):
            titre = j["titre"]
            nouveaux[slug + "/" + mid] = titre
        # 21/11/2026 : adresse par question. Le slug est tire du titre FINAL (apres le filtre « sens »).
        live = EN_LIGNE.get(slug + "/" + mid) or {}
        if live.get("status") == 200:
            adresse = live["url"]   # adresse reellement en ligne (question si le site la connait, sinon code)
            if adresse.rstrip("/") != BASE + "m/" + slug + "/" + mid:
                mu.assign(slug + "/" + mid, titre)
        else:
            mu.assign(slug + "/" + mid, titre)
            adresse = mu.url(slug + "/" + mid)
        ADRESSES[slug + "/" + mid] = adresse
        # 02/11/2026 : controle reel dans la Search Console (API) avant de choisir.
        # Une page deja indexee n'est pas proposee : elle est notee dans indexees_verifiees.json.
        if tok:
            try:
                etat = inspecter(tok, adresse)
                if etat.get("verdict") == "PASS":
                    deja_indexees_nouvelles.append(adresse)
                    return
            except Exception:
                pass
        par_podcast[slug] = par_podcast.get(slug, 0) + 1
        if not titres.get(slug + "/" + mid) or titres.get(slug + "/" + mid) != titre:
            nouveaux[slug + "/" + mid] = titre
        chosen.append((slug, mid, score, titre))

    # 08/11/2026 : repartition 50/50 (remplace le 70/30 'podcasts avec clics'). 5 fiches de podcasts connus,
    # 5 fiches mots-cles du reservoir (volume Google Ads >= 100/mois). Si un groupe manque de stock,
    # l'autre complete. Chaque fiche porte son etiquette de source pour le suivi Search Console.
    def n_source(src):
        return sum(1 for c in chosen if SOURCES.get(c[0] + "/" + c[1]) == src)
    def passes(liste):
        # passe 0 (09/11/2026) : les fiches en retard d'abord, sans quota de groupe
        for slug, mid, score in liste:
            if len(chosen) >= N:
                break
            if slug + "/" + mid in RETARD:
                essayer(slug, mid, score)
        for src, quota in (("prospect", QUOTA_PROSPECT), ("connu", QUOTA_CONNU), ("mot_cle", QUOTA_MOTCLE)):
            for slug, mid, score in liste:
                if len(chosen) >= N or n_source(src) >= quota:
                    break
                if SOURCES.get(slug + "/" + mid) == src:
                    essayer(slug, mid, score)
        for slug, mid, score in liste:
            if len(chosen) >= N:
                break
            essayer(slug, mid, score)
    passes(cands_ligne)      # 25/11/2026 : fiches deja en ligne d'abord
    if len(chosen) < N:
        passes(cands_reste)  # dernier recours : fiches absentes du site (404)
    if deja_indexees_nouvelles:
        vp = f"{PAGES}/data/indexees_verifiees.json"
        try:
            vd = json.load(open(vp, encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            vd = {"note": "Pages verifiees INDEXEES dans la Search Console.", "urls": []}
        vd["urls"] = sorted(set(vd.get("urls", [])) | set(deja_indexees_nouvelles))
        json.dump(vd, open(vp, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    for slug, mid, score, titre in chosen:
        url = ADRESSES.get(slug + "/" + mid) or mu.url(slug + "/" + mid)   # adresse reellement en ligne si la fiche existe
        lv = EN_LIGNE.get(slug + "/" + mid) or {}
        item = {"url": url, "titre": titre, "score_qualite": score, "source": SOURCES.get(slug + "/" + mid, "connu"), "http": http(url),
                "existante": lv.get("status") == 200, "noindex": bool(lv.get("noindex"))}
        if tok:
            try:
                item.update(inspecter(tok, url))
            except Exception as e:
                item["inspection_erreur"] = str(e)[:120]
        # Pret = en ligne, pas bloquee par robots.txt ni par balise noindex, et pas encore indexee.
        item["pret_pour_demande"] = (item["http"] == 200 and not item["noindex"] and item.get("verdict") != "PASS"
                                     and item.get("robots") != "DISALLOWED"
                                     and item.get("indexation_bloquee") not in ("BLOCKED_BY_META_TAG", "BLOCKED_BY_HTTP_HEADER"))
        items.append(item)
    try:
        volumes_ok = str(json.load(open(f"{PAGES}/data/demande_par_fiche.json", encoding="utf-8")).get("date", ""))[:10] == datetime.date.today().isoformat()
    except (OSError, json.JSONDecodeError):
        volumes_ok = False
    out = {"date": datetime.date.today().isoformat(),
           "mode": "liste a traiter dans Claude + Chrome (demande d'indexation manuelle, validation par page)",
           "repartition": {"prospect": sum(1 for i in items if i.get("source") == "prospect"), "connu": sum(1 for i in items if i.get("source") == "connu"), "mot_cle": sum(1 for i in items if i.get("source") == "mot_cle")},
           "selection": "prospects d'abord (1 fiche par prospect), puis connus + mots-cles ; volumes du jour + note" if volumes_ok else "note seule (volumes non a jour, Keyword Planner en echec)",
           "pretes": sum(1 for i in items if i["pret_pour_demande"]),
           "existantes": sum(1 for i in items if i.get("existante")),
           "a_rendre_indexables": sum(1 for i in items if i.get("existante") and i.get("noindex")),
           "urls": items,
           "ecartees_sens_recherche": REJETS}
    if nouveaux:
        tp = f"{PAGES}/data/titres_seo.json"
        raw = json.load(open(tp, encoding="utf-8"))
        if isinstance(raw, dict) and "titres" in raw:
            raw["titres"].update(nouveaux)
        else:
            raw.update(nouveaux)
        json.dump(raw, open(tp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    try:
        import sens_recherche as sr
        sr.save()
    except Exception:
        pass
    mu.save()
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"[indexation] {out['pretes']} pretes sur {len(items)} ; {len(REJETS)} ecartee(s) par le filtre sens")
    for r in REJETS:
        print(f"  ecartee : {r['titre']} — {r['raison']}")


if __name__ == "__main__":
    main()
