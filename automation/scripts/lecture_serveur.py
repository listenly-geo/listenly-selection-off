"""Lecture SEULE du code de l'hebergement listenly.org (API cPanel UAPI : Fileman/list_files + get_file_content).
Sert a comprendre le systeme de pub (emplacements 'bof_thingie', appel /api/get_the_thingie) et son comportement sur telephone.
Utilise CPANEL_USER / CPANEL_TOKEN / CPANEL_HOST (secrets GitHub). N'ecrit rien sur le serveur, n'affiche aucun secret."""
import os, re, sys, requests
HOST = os.environ.get("CPANEL_HOST") or "pendule.o2switch.net"
USER, TOKEN = os.environ.get("CPANEL_USER", ""), os.environ.get("CPANEL_TOKEN", "")
if not USER or not TOKEN:
    print("CPANEL_USER / CPANEL_TOKEN absents : impossible de lire le serveur"); sys.exit(1)
H = {"Authorization": f"cpanel {USER}:{TOKEN}"}
API = f"https://{HOST}:2083/execute/"
KEY = re.compile(r"mobile|innerWidth|matchMedia|userAgent|device|screen\.|touch|min-width|max-width|size_\d+x\d+|get_the_thingie|thingie_|isMobile", re.I)

def call(fn, **p):
    try:
        j = requests.get(API + fn, headers=H, params=p, timeout=60).json()
    except Exception as e:
        return None
    return j.get("data") if j.get("status") == 1 else None

home = (call("Variables/get_user_information") or {}).get("home")
if not home:
    print("Acces cPanel refuse (jeton invalide ou absent)"); sys.exit(1)
print("Acces cPanel OK")
def ls(d):
    r = call("Fileman/list_files", dir=d, types="file|dir", **{"include_mime": 0})
    return r or []
def get(d, f):
    r = call("Fileman/get_file_content", dir=d, file=f)
    return (r or {}).get("content") or ""

root = None
for cand in ("listenly.fr", "listenly.fr/fiche-geo-ia", "listenly.org"):
    names = [x.get("file") for x in ls(f"{home}/{cand}")]
    if "api" in names or "themes" in names:
        root = f"{home}/{cand}"; print("Racine du site :", cand, "| contenu :", ", ".join(sorted(n for n in names if n))[:300]); break
if not root:
    print("Racine du site introuvable"); sys.exit(1)

def show(title, path, rx=KEY, maxl=60, ctx=0):
    d, f = os.path.split(path)
    c = get(d, f)
    print(f"\n===== {title} : {path.replace(home,'~')} ({len(c)} caracteres) =====")
    if not c: print("(fichier absent ou vide)"); return c
    n = 0
    for i, line in enumerate(c.splitlines()):
        if rx.search(line):
            print(f"{i+1}: {line.strip()[:260]}"); n += 1
            if n >= maxl: print("... (limite)"); break
    return c

show("Script des emplacements pub", f"{root}/api/assets/js/app/bof_muse2_thingie.js", maxl=80)
c = get(f"{root}/api/assets/theme/parts", "widget_ads.html") or get(f"{root}/themes/shady/parts", "widget_ads.html")
print("\n===== Gabarit widget_ads.html =====\n" + (c[:1500] if c else "(introuvable)"))

# emplacements declares dans le theme
print("\n===== Emplacements <bof_thingie> dans le theme shady =====")
def walk(d, depth=0):
    for x in ls(d):
        n, t = x.get("file"), x.get("type")
        if not n or n.startswith("."): continue
        if t == "dir" and depth < 3: yield from walk(f"{d}/{n}", depth + 1)
        elif t == "file" and n.endswith((".html", ".js")): yield d, n
cnt = 0
for d, n in walk(f"{root}/themes/shady"):
    c = get(d, n)
    for i, line in enumerate(c.splitlines()):
        if "thingie" in line.lower() and "css" not in n:
            print(f"{d.replace(root,'')}/{n}:{i+1}: {line.strip()[:220]}"); cnt += 1
            if cnt > 60: break
    if cnt > 60: print("... (limite)"); break

# regles CSS des emplacements
css = get(f"{root}/themes/shady/assets/css/minified", "_s.css")
print(f"\n===== CSS des emplacements ({len(css)} caracteres) =====")
n = 0
for m in re.finditer(r"([^{}]*thingie[^{}]*)\{([^}]*)\}", css):
    print((m.group(1).strip()[:120] + " { " + m.group(2).strip()[:180] + " }")); n += 1
    if n > 40: print("... (limite)"); break
for m in re.finditer(r"@media[^{]+\{[^{}]*thingie[^{}]*\{[^}]*\}", css):
    print(m.group(0)[:300]); n += 1
    if n > 60: break

# cote serveur : qui repond a /api/get_the_thingie
print("\n===== Code serveur : get_the_thingie =====")
seen = 0; hits = 0
for sub in ("api", "BOF"):
    for d, n in walk(f"{root}/{sub}") if False else []: pass
def walkphp(d, depth=0):
    for x in ls(d):
        nm, t = x.get("file"), x.get("type")
        if not nm or nm.startswith("."): continue
        if t == "dir" and depth < 4 and nm not in ("assets", "node_modules", "vendor", "files", "cache"): yield from walkphp(f"{d}/{nm}", depth + 1)
        elif t == "file" and nm.endswith(".php"): yield d, nm
for sub in ("api", "BOF", "themes"):
    for d, nm in walkphp(f"{root}/{sub}"):
        seen += 1
        if seen > 500: break
        c = get(d, nm)
        if re.search(r"get_the_thingie|thingie", c):
            hits += 1
            print(f"\n-- {d.replace(home,'~')}/{nm} ({len(c)} caracteres)")
            k = 0
            for i, line in enumerate(c.splitlines()):
                if re.search(r"thingie|mobile|device|user_agent|HTTP_USER_AGENT|width|size", line, re.I):
                    print(f"{i+1}: {line.strip()[:240]}"); k += 1
                    if k >= 40: print("..."); break
            if hits >= 6: break
    if hits >= 6: break
print(f"\nFichiers PHP examines : {min(seen,500)} | fichiers lies aux emplacements pub : {hits}")
