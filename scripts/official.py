"""Branch/ATM locations from the banks' own public locators, for one area
(Barcelona + Girona provinces). Same endpoints the open-data project
All The Places uses. Each source is optional: if one fails, the OSM data
for that bank is kept instead."""
import json, math, os, re, time, urllib.parse, urllib.request
import xml.etree.ElementTree as ET

# Barcelona + Girona provinces (bounding box)
AREA = (41.19, 42.50, 1.36, 3.34)  # lat_min, lat_max, lon_min, lon_max
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"

def get(url, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*", "Accept-Language": "es-ES,es;q=0.9"})
            with urllib.request.urlopen(req, timeout=40) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:
            print(f"  retry {i+1} {url[:110]}: {e}")
            time.sleep(3 * (i + 1))
    raise RuntimeError("gave up: " + url[:120])

def inside(lat, lon):
    a = AREA
    return a[0] <= lat <= a[1] and a[2] <= lon <= a[3]

def addr(street, city):
    street = re.sub(r"\s{2,}", " ", (street or "").strip()).title() if street and street.isupper() else (street or "").strip()
    city = (city or "").strip().title() if city and city.isupper() else (city or "").strip()
    return " · ".join(x for x in (street, city) if x)

# ---------------- CaixaBank ----------------
def caixabank():
    out = {}
    def box(lat1, lat2, lon1, lon2, depth=0):
        url = ("https://www4.caixabank.es/aplnr/caixamaps/index_en.html?tipoCentro=oficinas,centroCajeros&servicios=&zoom=13"
               f"&latMin={lat1:.5f}&latMax={lat2:.5f}&longMin={lon1:.5f}&longMax={lon2:.5f}")
        txt = re.sub(r"&(?!amp;|lt;|gt;|quot;|apos;|#\d+;|#x[0-9a-fA-F]+;)", "&amp;", get(url))
        root = ET.fromstring(txt)
        items = root.findall("centro")
        time.sleep(0.4)
        print(f"  caixabank box {lat1:.3f},{lon1:.3f} d{depth}: {len(items)}") if depth < 3 else None
        if len(items) >= 100 and depth < 12:
            lm, om = (lat1 + lat2) / 2, (lon1 + lon2) / 2
            for b in ((lat1, lm, lon1, om), (lat1, lm, om, lon2), (lm, lat2, lon1, om), (lm, lat2, om, lon2)):
                box(*b, depth=depth + 1)
            return
        for c in items:
            tipo = c.get("tipo")
            loc = c.find("localizacion")
            if loc is None or tipo not in ("oficina", "centroCajeros"): continue
            if tipo == "oficina" and int((c.findtext("numCajeros") or "0").strip() or 0) == 0: continue
            lat, lon = float(loc.get("latitude")), float(loc.get("longitude"))
            if not inside(lat, lon): continue
            out["cx" + c.get("codigo")] = [lat, lon, addr(c.findtext("direccion"), c.findtext("localidad")), 1 if tipo == "oficina" else 0]
    box(*AREA)
    return out

# ---------------- Santander ----------------
def santander():
    out = {}
    def near(lat, lon):
        params = {"config": json.dumps({"coords": [lat, lon]}), "locale": "es_ES", "pageSize": "100", "globalSearch": "true"}
        data = json.loads(get("https://back-branchlocator.santander.com/v1/branch-locator/find/defaultView?" + urllib.parse.urlencode(params)))
        time.sleep(0.4)
        far = 0
        for f in data or []:
            if f.get("poiStatus") != "ACTIVE": continue
            kind = (f.get("objectType") or {}).get("code")
            if kind not in ("BRANCH", "ATM"): continue
            loc = f.get("location") or {}
            lon2, lat2 = (loc.get("coordinates") or [None, None])[:2]
            if lat2 is None: continue
            far = max(far, abs(lat2 - lat) + abs(lon2 - lon))
            if inside(lat2, lon2):
                out["st" + str(f.get("code"))] = [lat2, lon2, addr(loc.get("address"), loc.get("city")), 1 if kind == "BRANCH" else 0]
        return len(data or []), far
    # coarse grid, refined where the 100-result page did not reach the cell edges
    def cell(lat1, lat2, lon1, lon2, depth=0):
        cl, co = (lat1 + lat2) / 2, (lon1 + lon2) / 2
        n, far = near(cl, co)
        if n >= 100 and far < (lat2 - lat1) / 2 + (lon2 - lon1) / 2 and depth < 6:
            for b in ((lat1, cl, lon1, co), (lat1, cl, co, lon2), (cl, lat2, lon1, co), (cl, lat2, co, lon2)):
                cell(*b, depth=depth + 1)
    step = 0.16
    lat = AREA[0]
    while lat < AREA[1]:
        lon = AREA[2]
        while lon < AREA[3]:
            cell(lat, min(lat + step, AREA[1]), lon, min(lon + step, AREA[3]))
            lon += step
        lat += step
    return out

# ---------------- Banco Sabadell ----------------
def sabadell():
    out = {}
    pts = []
    lat = AREA[0] + 0.1
    while lat < AREA[1]:
        lon = AREA[2] + 0.1
        while lon < AREA[3]:
            pts.append((lat, lon)); lon += 0.25
        lat += 0.25
    for lat, lon in pts:
        for kind in ("oficinas", "cajeros"):
            txt = get(f"https://www.bancsabadell.com/cs/Satellite?pagename=GrupoBS/GBS_Gmaps/servicioGMaps&long={lon:.4f}&lat={lat:.4f}&{kind}=true")
            time.sleep(0.4)
            try:
                root = ET.fromstring(txt)
            except ET.ParseError:
                print("  sabadell: not xml", txt[:120]); continue
            for o in root.iter("oficina"):
                try: la, lo = float(o.get("lat")), float(o.get("lng"))
                except (TypeError, ValueError): continue
                if not inside(la, lo): continue
                out[f"sb{o.get('numero')}{kind[0]}"] = [la, lo, addr(o.get("direccion"), ""), 1 if kind == "oficinas" else 0]
    return out

# ---------------- BBVA ----------------
# BBVA's locator can't be queried from a script, so this list was collected once
# from bbva.es with a browser (postcode by postcode) and is kept in the repo.
def bbva():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bbva_bcn_gi.json")
    with open(path, encoding="utf-8") as f:
        pts = json.load(f)["points"]
    out = {}
    for la, lo, street, city in pts:
        if inside(la, lo):
            out["bb%d_%d" % (round(la * 1e5), round(lo * 1e5))] = [la, lo, addr(street, city), 0]
    return out

SOURCES = {"caixa": caixabank, "santander": santander, "sabadell": sabadell, "bbva": bbva}

def dedupe(rows):
    """Drop a branch when an ATM (or another branch) of the same list is within ~30 m."""
    rows = sorted(rows.items(), key=lambda kv: kv[1][3])  # ATMs (0) first
    kept, grid = {}, {}
    for k, r in rows:
        g = (round(r[0], 3), round(r[1], 3))
        dup = any(abs(o[0] - r[0]) < 0.0003 and abs(o[1] - r[1]) < 0.0004
                  for dy in (-0.001, 0, 0.001) for dx in (-0.001, 0, 0.001)
                  for o in grid.get((round(r[0] + dy, 3), round(r[1] + dx, 3)), []))
        if dup and r[3] == 1: continue
        kept[k] = r; grid.setdefault(g, []).append(r)
    return kept

def fetch_all():
    """-> {brand: {id: [lat, lon, addr, is_branch]}} for the sources that worked."""
    res = {}
    for brand, fn in SOURCES.items():
        t0 = time.time()
        try:
            rows = dedupe(fn())
            print(f"official {brand}: {len(rows)} points in {time.time()-t0:.0f}s")
            if len(rows) >= 20: res[brand] = rows
        except Exception as e:
            print(f"official {brand} FAILED: {e}")
    return res
