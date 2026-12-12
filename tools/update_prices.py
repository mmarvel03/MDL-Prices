#!/usr/bin/env python3
"""Actualizează prices.csv cu prețuri reale (L) din ofertele de pe croco.md.

Rulează automat în GitHub Actions (vezi .github/workflows/update-prices.yml) sau local: python tools/update_prices.py
Pentru fiecare produs din prices.csv se calculează mediana prețurilor unitare găsite (lei/kg, lei/l sau lei/bucată).
Un produs se trece din E (estimare) în L (real) doar dacă are cel puțin MIN_OFFERS oferte; altfel rămâne neschimbat.
Apoi crește versiunea din version.json, deci aplicațiile primesc datele noi singure.
"""
import csv, hashlib, json, os, re, statistics, sys, time, unicodedata, urllib.parse, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = "https://croco.md"
UA = "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Mobile Safari/537.36"
SUBCATS = range(1, 48)
MIN_OFFERS = 2
OFFER = re.compile(r'/ro/catalog/([a-z0-9\-]+)[^"\'#\s]*#catalog_product_id=([^"\'\s<>]+)', re.I)
ID = re.compile(r'^(.*)-(\d+)-(\d+)-(\d+(?:\.\d+)?)$')
MULTI = re.compile(r'(\d+)\s*[xX]\s*(\d+(?:[.,]\d+)?)\s*(kg|g|gr|l|ml)\b', re.I)
SIZE = re.compile(r'(\d+(?:[.,]\d+)?)\s*(kg|g|gr|l|ml)\b', re.I)
BYKG = re.compile(r'(^|\s)kg(\s|$)', re.I)
TYPE_LINK = re.compile(r'href="[^"]*/ro/produse-subcategory/(\d+)/(\d+)"')

def norm(s):
    return re.sub(r'[̀-ͯ]', '', unicodedata.normalize('NFD', s.lower()))

def stem(w):
    x = norm(w); k = 0
    while k < 2 and len(x) > 4 and x[-1] in "aeiu":
        x = x[:-1]; k += 1
    return x

def phrase(s):
    return " ".join(stem(w) for w in re.split(r'[^a-z0-9]+', norm(s)) if w)

def fetch(path):
    req = urllib.request.Request(BASE + path, headers={"User-Agent": UA, "Accept-Language": "ro,en;q=0.7"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")

def parse_offers(html):
    seen, out = set(), []
    for m in OFFER.finditer(html):
        store = m.group(1).lower()
        raw = urllib.parse.unquote(m.group(2).replace("&amp;", "&"))
        i = ID.match(raw)
        if not i: continue
        name = i.group(1).strip()
        try: price = float(i.group(4))
        except ValueError: continue
        k = (store, name, price)
        if k in seen: continue
        seen.add(k)
        kg = l = None
        def unit(v, u):
            nonlocal kg, l
            u = u.lower()
            if u == "kg": kg = v
            elif u in ("g", "gr"): kg = v / 1000
            elif u == "l": l = v
            elif u == "ml": l = v / 1000
        mm = MULTI.search(name)
        if mm: unit(int(mm.group(1)) * float(mm.group(2).replace(",", ".")), mm.group(3))
        else:
            s = SIZE.search(name)
            if s: unit(float(s.group(1).replace(",", ".")), s.group(2))
        out.append({"store": store, "name": name, "price": price, "kg": kg, "l": l,
                    "bykg": kg is None and l is None and bool(BYKG.search(name))})
    return out

def collect():
    offers = []
    for sub in SUBCATS:
        try:
            page = fetch(f"/ro/produse-subcategory/{sub}")
        except Exception as e:
            print(f"subcategoria {sub}: {e}"); continue
        pages = [page]
        types = sorted({t for s, t in TYPE_LINK.findall(page) if int(s) == sub})
        for t in types[:40]:
            try:
                pages.append(fetch(f"/ro/produse-subcategory/{sub}/{t}")); time.sleep(0.3)
            except Exception as e:
                print(f"  tip {sub}/{t}: {e}")
        got = [o for p in pages for o in parse_offers(p)]
        print(f"subcategoria {sub}: {len(got)} oferte")
        offers += got
        time.sleep(0.3)
    uniq = {(o["store"], o["name"], o["price"]): o for o in offers}
    return list(uniq.values())

def unit_price(o, unit):
    if unit == "kg":
        if o["kg"]: return o["price"] / o["kg"]
        if o["bykg"]: return o["price"]
    elif unit == "l":
        if o["l"]: return o["price"] / o["l"]
    else:  # bucată: doar ambalaje fără greutate/volum sau rezonabile
        return o["price"]
    return None

def main():
    offers = collect()
    if len(offers) < 50:
        print("Prea puține oferte citite (%d): nu modific nimic." % len(offers)); sys.exit(0)
    path = os.path.join(ROOT, "prices.csv")
    lines = open(path, encoding="utf-8").read().splitlines()
    out, changed = [], 0
    for line in lines:
        if not line.strip() or line.startswith("#"):
            out.append(line); continue
        f = line.split(";")
        if len(f) < 6: out.append(line); continue
        key, price, unit, pack, label, src = f[:6]
        if src == "L":   # prețurile reale deja verificate (Linella) nu se suprascriu cu promoții
            out.append(line); continue
        want = phrase(key)
        matches = [o for o in offers if f" {want} " in f" {phrase(o['name'])} "]
        vals = [v for v in (unit_price(o, unit) for o in matches) if v and 0.5 < v < 5000]
        if len(vals) >= MIN_OFFERS:
            med = round(statistics.median(vals), 1 if unit != "buc" else 0)
            if med != float(price):
                f[1] = ("%g" % med); f[5] = "L"; changed += 1
        out.append(";".join(f))
    open(path, "w", encoding="utf-8").write("\n".join(out) + "\n")
    op = os.path.join(ROOT, "offers.csv")
    old_offers = open(op, "rb").read() if os.path.exists(op) else b""
    with open(op, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter=";"); w.writerow(["magazin", "produs", "pret"])
        for o in sorted(offers, key=lambda x: (x["store"], x["name"])): w.writerow([o["store"], o["name"], o["price"]])
    print(f"{len(offers)} oferte, {changed} produse actualizate în prices.csv")
    offers_changed = open(op, "rb").read() != old_offers
    if changed or offers_changed:
        mp = os.path.join(ROOT, "version.json")
        m = json.load(open(mp, encoding="utf-8"))
        if not any(fe["name"] == "offers.csv" for fe in m["files"]):
            m["files"].append({"name": "offers.csv", "url": "offers.csv", "sha256": ""})
        m["version"] = int(m.get("version", 1)) + 1
        m["notes"] = "Preturi actualizate " + time.strftime("%d.%m.%Y")
        for fe in m["files"]:
            p = os.path.join(ROOT, fe["name"])
            fe["sha256"] = hashlib.sha256(open(p, "rb").read()).hexdigest()
        json.dump(m, open(mp, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        print("version.json ->", m["version"])

if __name__ == "__main__":
    main()
