"""Download every CaixaBank / Sabadell / BBVA / Santander ATM in Spain from
OpenStreetMap (Overpass API) and write a compact data/cajeros.json."""
import json, os, re, sys, time, urllib.parse, urllib.request
from datetime import datetime, timezone

# Current brands plus banks they absorbed, which OpenStreetMap often still shows
# under the old name (Bankia -> CaixaBank, Popular/Banesto -> Santander, ...).
RE = ("caixabank|la ?caixa|servicaixa|^caixa$|bankia|caja ?madrid|bancaja|banco de valencia|cajasol|"
      "sabadell|banco cam|^cam$|caja mediterr|"
      "bbva|bilbao vizcaya|catalunya ?caixa|catalunya ?banc|unnim|"
      "santander|banesto|banco popular|^popular$")
LEGACY = [  # (regex, brand, old name shown to the user)
    (r"bankia", "caixa", "Bankia"), (r"caja ?madrid", "caixa", "Caja Madrid"), (r"bancaja", "caixa", "Bancaja"),
    (r"banco de valencia", "caixa", "Banco de Valencia"), (r"cajasol", "caixa", "Cajasol"),
    (r"banco cam|^cam$|caja mediterr", "sabadell", "CAM"),
    (r"catalunya ?caixa|catalunya ?banc", "bbva", "CatalunyaCaixa"), (r"unnim", "bbva", "Unnim"),
    (r"banesto", "santander", "Banesto"), (r"banco popular|^popular$", "santander", "Banco Popular"),
]
BRANDS = ["caixa", "sabadell", "bbva", "santander"]
ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]

def q():
    parts = []
    for am, extra in (("atm", ""), ("bank", '["atm"!="no"]')):
        for t in ("brand", "operator", "name"):
            parts.append(f'nwr(area.es)["amenity"="{am}"]{extra}["{t}"~"{RE}",i];')
    return ('[out:json][timeout:600];area["ISO3166-1"="ES"][admin_level=2]->.es;('
            + "".join(parts) + ");out center tags;")

def brand_of(t):
    """-> (brand, old_name) or (None, None)."""
    vals = [v.lower().strip() for v in (t.get("brand"), t.get("operator"), t.get("name"), t.get("brand:es")) if v]
    s = " ".join(vals)
    if re.search(r"caixabank|\bla ?caixa\b|servicaixa", s) or "caixa" in vals: return "caixa", ""
    if "sabadell" in s: return "sabadell", ""
    if "bbva" in s or "bilbao vizcaya" in s: return "bbva", ""
    if "santander" in s: return "santander", ""
    for rx, b, old in LEGACY:
        if any(re.search(rx, v) for v in vals): return b, old
    return None, None

def fetch():
    body = urllib.parse.urlencode({"data": q()}).encode()
    for attempt in range(3):
        for url in ENDPOINTS:
            try:
                req = urllib.request.Request(url, data=body, headers={"User-Agent": "cajeros-pwa-builder/1.0"})
                with urllib.request.urlopen(req, timeout=900) as r:
                    data = json.load(r)
                if data.get("elements"):
                    print(f"ok {url}: {len(data['elements'])} elements")
                    return data["elements"]
                print(f"empty from {url}: {data.get('remark')}")
            except Exception as e:
                print(f"fail {url}: {e}")
        time.sleep(60)
    sys.exit("no Overpass endpoint answered")

def addr(t):
    st = t.get("addr:street", "")
    if st and t.get("addr:housenumber"): st += ", " + t["addr:housenumber"]
    return " · ".join(x for x in (st, t.get("addr:city", "")) if x)

def main():
    atms, banks = [], []
    for el in fetch():
        t = el.get("tags", {})
        b, old = brand_of(t)
        lat = el.get("lat", el.get("center", {}).get("lat"))
        lon = el.get("lon", el.get("center", {}).get("lon"))
        if not b or lat is None: continue
        row = [el["type"][0] + str(el["id"]), round(lat, 6), round(lon, 6), BRANDS.index(b), addr(t),
               1 if t.get("amenity") == "bank" else 0, old]
        (banks if row[5] else atms).append(row)
    near = lambda a, b: abs(a[1] - b[1]) < 0.0004 and abs(a[2] - b[2]) < 0.0005
    # bank office without a mapped ATM of the same brand next to it -> keep as ATM spot
    grid = {}
    for a in atms: grid.setdefault((round(a[1], 2), round(a[2], 2)), []).append(a)
    def has_atm(b):
        for dy in (-0.01, 0, 0.01):
            for dx in (-0.01, 0, 0.01):
                for a in grid.get((round(b[1] + dy, 2), round(b[2] + dx, 2)), []):
                    if a[3] == b[3] and near(a, b): return True
        return False
    rows = atms + [b for b in banks if not has_atm(b)]
    # Inside the focus area, the banks' own locators replace OSM for each bank they cover
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import official
        off = official.fetch_all()
    except Exception as e:
        print("official sources skipped:", e); off = {}
    if off:
        a = official.AREA
        inside = lambda r: a[0] <= r[1] <= a[1] and a[2] <= r[2] <= a[3]
        # keep OSM points that the official list doesn't already have within ~60 m
        offgrid = {}
        for b, pts in off.items():
            for la, lo, *_ in pts.values():
                offgrid.setdefault((BRANDS.index(b), round(la, 2), round(lo, 2)), []).append((la, lo))
        def covered(r):
            for dy in (-0.01, 0, 0.01):
                for dx in (-0.01, 0, 0.01):
                    for la, lo in offgrid.get((r[3], round(r[1] + dy, 2), round(r[2] + dx, 2)), []):
                        if abs(la - r[1]) < 0.00055 and abs(lo - r[2]) < 0.00075: return True
            return False
        before = len(rows)
        rows = [r for r in rows if not (BRANDS[r[3]] in off and inside(r) and covered(r))]
        print(f"OSM points replaced by official ones: {before - len(rows)}")
        for b, pts in off.items():
            for k, (la, lo, ad, br) in pts.items():
                rows.append([k, round(la, 6), round(lo, 6), BRANDS.index(b), ad, br, ""])
    seen, out = set(), []
    for r in rows:
        if r[0] not in seen: seen.add(r[0]); out.append(r)
    out.sort(key=lambda r: r[0])
    doc = {"updated": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "brands": BRANDS, "atms": out}
    os.makedirs("data", exist_ok=True)
    with open("data/cajeros.json", "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
    print(f"wrote {len(out)} ATMs ({len(atms)} atm nodes, {len(banks)} bank offices)")

if __name__ == "__main__":
    main()
