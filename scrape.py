"""Bevakar prissänkta Siemens iQ500-torktumlare med svart front/lucka.

Körs av GitHub Actions varannan timme. Skriver results.json som Claude läser
och publicerar på rapportsidan. Köper ingenting och loggar inte in.
"""
import json, re, sys, datetime as dt
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

POSTCODE = "41101"
BLACK = {"WQ46N2DIDN", "WQ46N2DPDN", "WQ45H2BIDN", "WQ45G2DBDN", "WQ42K20LSN"}
WHITE = {"WQ45G2DCDN", "WQ32G20ADN", "WQ42G20PDN", "WQ42G20LDN", "WQ42G20KDN", "WQ42G20IDN"}
MODEL_RE = re.compile(r"\b(W[QT]\d{2}[A-Z0-9]{6})\b")
NUM = lambda s: int(re.sub(r"[^\d]", "", s)) if s and re.search(r"\d", s) else None
SP = r"[\d \u00a0\u202f]"

out = {"checked": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
       "postcode": POSTCODE, "items": [], "unknown_color": [], "errors": []}


def colour(model):
    if model in BLACK: return "black"
    if model in WHITE: return "white"
    return "unknown"


def dismiss_cookies(page):
    for label in ["Avvisa alla", "Endast nödvändiga cookies", "Endast nödvändiga", "Neka alla", "Avvisa"]:
        try:
            page.get_by_role("button", name=label).first.click(timeout=2500)
            return
        except Exception:
            pass
        try:
            page.get_by_text(label, exact=True).first.click(timeout=1500)
            return
        except Exception:
            pass


def is_dryer(name):
    n = name.lower()
    return "iq500" in n and "torktumlare" in n and "kombinerad" not in n and "tvätt/tork" not in n and "tvättmaskin" not in n


# ---------- Elgiganten ----------
def elgiganten(page):
    page.goto("https://www.elgiganten.se/search?q=siemens%20iq500%20torktumlare", wait_until="domcontentloaded", timeout=60000)
    if "Security Checkpoint" in page.title() or "Failed to verify your browser" in page.content():
        raise RuntimeError("Elgiganten blockerar automatiska besök från GitHubs servrar (botskydd) – hoppas över")
    dismiss_cookies(page)
    page.wait_for_selector("li h2 a", state="attached", timeout=45000)
    page.wait_for_timeout(2000)
    cards = page.eval_on_selector_all("li:has(h2 a)", """els => els.map(e => ({
        name: e.querySelector('h2 a').innerText.trim(),
        href: e.querySelector('h2 a').getAttribute('href'),
        text: e.innerText }))""")
    found = []
    for c in cards:
        if not is_dryer(c["name"]):
            continue
        m = MODEL_RE.search(c["name"])
        if not m:
            continue
        model, t = m.group(1), c["text"]
        url = "https://www.elgiganten.se" + c["href"].split("?")[0]
        art = url.rstrip("/").split("/")[-1]
        kg = NUM(re.search(r"\((\d+)\s*kg\)", c["name"]).group(1)) if re.search(r"\((\d+)\s*kg\)", c["name"]) else None
        prices = [NUM(p) for p in re.findall(r"(\d[\d \u00a0\u202f]{2,})\s*kr", t)]
        if "/outlet/" in url:
            ref = re.search(r"Ny produkt\s*(\d[\d \u00a0\u202f]*)", t)
            lines = [l.strip() for l in t.splitlines() if l.strip()]
            cond = next((l for l in lines if re.search(r"skick|skada|buckla|Oanvänd|repa", l, re.I)), "")
            found.append(dict(id=f"elg-{art}", model=model, kg=kg, store="Elgiganten", kind="Outlet",
                              cond=cond, price=prices[0] if prices else None, ref=NUM(ref.group(1)) if ref else None,
                              url=url, stock=(lines[-1] if lines else "")))
        else:
            prev = re.search(r"Tidigare pris\s*(\d[\d \u00a0\u202f]*)", t)
            if not prev:
                continue  # inte nedsatt
            camp = re.search(r"(Black Friday!?[^\n]*|Gäller t\.o\.m\.[^\n]*)", t)
            found.append(dict(id=f"elg-{art}", model=model, kg=kg, store="Elgiganten", kind="Rea (ny)",
                              cond="Ny" + (", " + camp.group(1).strip() if camp else ""),
                              price=prices[0] if prices else None, ref=NUM(prev.group(1)), url=url,
                              stock=next((l for l in t.splitlines() if "lager" in l), "")))
    return found


def elgiganten_delivery(page, url):
    """Returnerar ('yes'|'no'|'maybe', anteckning)."""
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        dismiss_cookies(page)
        page.wait_for_timeout(2500)
        body = page.inner_text("body")
        if f"leverans till" not in body or POSTCODE not in body:
            box = page.get_by_placeholder("Ange postnummer").first
            box.fill(POSTCODE, timeout=10000)
            box.press("Enter")
            page.wait_for_timeout(3500)
            body = page.inner_text("body")
        m = re.search(r"Snabbaste leverans till\s*\d{5}\s*\w+\s*(om [^\n]+)?", body)
        if m:
            return "yes", "Hemleverans till 411 01 Göteborg " + (m.group(1) or "").strip()
        if "inte tillgänglig för leverans" in body:
            return "no", "Elgiganten: ej tillgänglig för leverans till 411 01 Göteborg"
        return "maybe", "Leveransstatus kunde inte läsas"
    except Exception as e:
        return "maybe", f"Leveranskontroll misslyckades ({type(e).__name__})"


# ---------- Power ----------
def power(page):
    page.goto("https://www.power.se/search/?q=siemens%20iq500%20torktumlare", wait_until="domcontentloaded", timeout=60000)
    dismiss_cookies(page)
    page.wait_for_selector("article h3 a", state="attached", timeout=45000)
    page.wait_for_timeout(1500)
    cards = page.eval_on_selector_all("article:has(h3 a)", """els => els.map(e => ({
        name: e.querySelector('h3 a').innerText.trim(),
        href: e.querySelector('h3 a').getAttribute('href'),
        text: e.innerText }))""")
    found = []
    for c in cards:
        if not is_dryer(c["name"]):
            continue
        m = MODEL_RE.search(c["name"])
        if not m:
            continue
        t = c["text"]
        prev = re.search(r"Tidigare lägsta pris:\s*(\d[\d \u00a0\u202f]*)", t)
        demo = re.search(r"demo|fynd|begagnad|outlet", t, re.I)
        if not prev and not demo:
            continue
        price = re.search(r"\n\s*(\d[\d \u00a0\u202f]{3,})\s*(?::-|SEK|\n)", t)
        camp = re.search(r"Kampanjperiod:\s*([^\n]+)", t)
        url = "https://www.power.se" + c["href"].split("?")[0]
        pid = re.search(r"p-(\d+)", url)
        found.append(dict(id=f"pow-{pid.group(1) if pid else url}", model=m.group(1), kg=9 if "9 kg" in t else None,
                          store="Power", kind="Fyndvara" if demo and not prev else "Rea (ny)",
                          cond="Ny" + (f", kampanj {camp.group(1).strip()}" if camp else ""),
                          price=NUM(price.group(1)) if price else None, ref=NUM(prev.group(1)) if prev else None,
                          url=url, stock=" | ".join(l.strip() for l in t.splitlines() if "lager" in l or "Reservera" in l)))
    return found


def main():
    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = b.new_context(locale="sv-SE", timezone_id="Europe/Stockholm",
                            user_agent="Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
                            viewport={"width": 1280, "height": 1600})
        page = ctx.new_page()
        all_items = []
        for name, fn in [("Elgiganten", elgiganten), ("Power", power)]:
            try:
                all_items += fn(page)
            except Exception as e:
                out["errors"].append(f"{name}: {type(e).__name__}: {str(e)[:200]}")
                try:
                    import os; os.makedirs("debug", exist_ok=True)
                    page.screenshot(path=f"debug/{name}.png")
                    open(f"debug/{name}.txt", "w").write(page.url + "\n" + page.title() + "\n\n" + page.inner_text("body")[:20000])
                    open(f"debug/{name}.html", "w").write(page.content()[:400000])
                except Exception:
                    pass
        for it in all_items:
            c = colour(it["model"])
            it["colour"] = c
            if c == "unknown":
                out["unknown_color"].append({k: it[k] for k in ("model", "store", "url", "price")})
                continue
            if c != "black":
                continue
            if it["store"] == "Elgiganten" and it["kind"] == "Outlet":
                it["gbg"], it["gbgNote"] = elgiganten_delivery(page, it["url"])
            elif "lager online" in (it.get("stock") or "") and "Inte i lager" not in it.get("stock", ""):
                it["gbg"], it["gbgNote"] = "yes", it["stock"]
            else:
                it["gbg"], it["gbgNote"] = "maybe", it.get("stock") or "Lagerstatus okänd"
            out["items"].append(it)
        b.close()
    with open("results.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    # Fel bara om en källa som borde fungera (inte Elgigantens kända botskydd) gick sönder.
    real = [e for e in out["errors"] if "botskydd" not in e]
    if real:
        sys.exit(1)


if __name__ == "__main__":
    main()
