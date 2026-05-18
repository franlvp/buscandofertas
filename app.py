"""
SuperMonitor Mendoza — Monitor de ofertas reales ≥50%
Supermercados: ModoMarket, Carrefour AR, Vea, Jumbo, Átomo
Alertas por Telegram
"""

import json, os, re, time, logging, threading, hashlib
from datetime import datetime
from pathlib import Path
from typing import Optional
import requests
from bs4 import BeautifulSoup
import schedule
from flask import Flask, render_template_string, request, redirect, jsonify

app = Flask(__name__)

# ─── Paths ────────────────────────────────────────────────────────────────────
DATA_DIR    = Path(os.environ.get("DATA_DIR", "/app/data"))
CONFIG_FILE = DATA_DIR / "config.json"
DEALS_FILE  = DATA_DIR / "deals.json"
LOG_FILE    = DATA_DIR / "monitor.log"
DATA_DIR.mkdir(parents=True, exist_ok=True)

# ─── Logging ──────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.FileHandler(LOG_FILE), logging.StreamHandler()]
)
log = logging.getLogger(__name__)

# ─── Config ───────────────────────────────────────────────────────────────────
DEFAULT_CONFIG = {
    "telegram": {
        "bot_token": os.environ.get("TELEGRAM_BOT_TOKEN", ""),
        "chat_id":   os.environ.get("TELEGRAM_CHAT_ID", "")
    },
    "check_interval_hours": int(os.environ.get("CHECK_INTERVAL_HOURS", "6")),
    "discount_threshold":   int(os.environ.get("DISCOUNT_THRESHOLD", "50")),
    "stores": {
        "modomarket": True,
        "carrefour":  True,
        "vea":        True,
        "jumbo":      True,
        "atomo":      True
    }
}

def load_config():
    if CONFIG_FILE.exists():
        cfg = json.loads(CONFIG_FILE.read_text())
        if os.environ.get("TELEGRAM_BOT_TOKEN"):
            cfg["telegram"]["bot_token"] = os.environ["TELEGRAM_BOT_TOKEN"]
        if os.environ.get("TELEGRAM_CHAT_ID"):
            cfg["telegram"]["chat_id"] = os.environ["TELEGRAM_CHAT_ID"]
        return cfg
    CONFIG_FILE.write_text(json.dumps(DEFAULT_CONFIG, indent=2, ensure_ascii=False))
    return DEFAULT_CONFIG

def save_config(cfg):
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2, ensure_ascii=False))

def load_deals():
    if DEALS_FILE.exists():
        return json.loads(DEALS_FILE.read_text())
    return []

def save_deals(deals):
    DEALS_FILE.write_text(json.dumps(deals, indent=2, ensure_ascii=False))

def load_logs(n=100):
    if LOG_FILE.exists():
        return LOG_FILE.read_text().splitlines()[-n:]
    return []

# ─── HTTP helpers ─────────────────────────────────────────────────────────────
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "es-AR,es;q=0.9",
    "Accept": "application/json, text/html, */*",
}

def get_json(url, params=None, timeout=15):
    try:
        r = requests.get(url, headers=HEADERS, params=params, timeout=timeout)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        log.error(f"GET {url}: {e}")
        return None

def get_html(url, timeout=15):
    try:
        r = requests.get(url, headers=HEADERS, timeout=timeout)
        r.raise_for_status()
        return r.text
    except Exception as e:
        log.error(f"GET {url}: {e}")
        return None

# ─── VTEX scraper (ModoMarket, Carrefour, Vea, Jumbo) ────────────────────────
VTEX_STORES = {
    "modomarket": {
        "name":   "ModoMarket",
        "domain": "www.modomarket.com",
        "local":  True,
    },
    "carrefour": {
        "name":   "Carrefour",
        "domain": "www.carrefour.com.ar",
        "local":  False,
    },
    "vea": {
        "name":   "Vea",
        "domain": "www.vea.com.ar",
        "local":  False,
    },
    "jumbo": {
        "name":   "Jumbo",
        "domain": "www.jumbo.com.ar",
        "local":  False,
    },
}

def vtex_search_discounts(domain, store_name, threshold, max_pages=5):
    """
    Usa la Search API de VTEX para traer productos ordenados por mayor descuento.
    Filtra los que tienen (listPrice - price) / listPrice >= threshold/100.
    """
    deals = []
    page_size = 50

    for page in range(max_pages):
        _from = page * page_size
        _to   = _from + page_size - 1

        url = f"https://{domain}/api/catalog_system/pub/products/search"
        params = {
            "O":     "OrderByBestDiscountDESC",
            "_from": _from,
            "_to":   _to,
        }
        data = get_json(url, params=params)
        if not data:
            break

        found_any = False
        for product in data:
            try:
                items = product.get("items", [])
                if not items:
                    continue
                seller = items[0].get("sellers", [{}])[0]
                offer  = seller.get("commertialOffer", {})

                price      = float(offer.get("Price", 0))
                list_price = float(offer.get("ListPrice", 0))

                if list_price <= 0 or price <= 0 or price >= list_price:
                    continue

                pct = ((list_price - price) / list_price) * 100
                if pct < threshold:
                    # VTEX ordena por descuento desc, si este no pasa ya no pasarán los siguientes
                    if pct < threshold * 0.8:  # margen por si acaso
                        break
                    continue

                found_any = True
                deals.append({
                    "id":         hashlib.md5(f"{store_name}_{product.get('productId','')}".encode()).hexdigest(),
                    "store":      store_name,
                    "name":       product.get("productName", ""),
                    "brand":      product.get("brand", ""),
                    "price":      price,
                    "list_price": list_price,
                    "discount":   round(pct, 1),
                    "promo_type": "descuento_directo",
                    "url":        f"https://{domain}{product.get('link', '')}",
                    "image":      (product.get("items", [{}])[0]
                                   .get("images", [{}])[0]
                                   .get("imageUrl", "")),
                    "found_at":   datetime.now().isoformat(),
                })
            except Exception as e:
                log.debug(f"Error parseando producto VTEX: {e}")
                continue

        if not found_any:
            break
        time.sleep(1)

    log.info(f"  {store_name}: {len(deals)} ofertas ≥{threshold}%")
    return deals


# ─── Átomo scraper (PrestaShop) ───────────────────────────────────────────────
ATOMO_OFFERS_URL = "https://atomoconviene.com/atomo-ecommerce/833-ofertas"

# Badges que equivalen a 2x1 → 50% efectivo
BADGE_2X1 = re.compile(r'2[xX×]1|2\s*x\s*1', re.IGNORECASE)

# "Nda unidad X% OFF" — captura el porcentaje
BADGE_NDA_OFF = re.compile(
    r'(\d+)[aª°]?\s*(?:un(?:idad)?|u\.?)[\s.]*(\d+)\s*%\s*off', re.IGNORECASE
)

def atomo_effective_discount(badge_text: str) -> Optional[float]:
    """
    Convierte un badge de Átomo a descuento efectivo por unidad.
    Retorna None si no aplica o si el efectivo < threshold.
    """
    t = badge_text.strip()

    # 2x1 → 50% efectivo
    if BADGE_2X1.search(t):
        return 50.0

    # "2da unidad X% off" → X/2 efectivo
    m = BADGE_NDA_OFF.search(t)
    if m:
        pct_off = float(m.group(2))
        effective = pct_off / 2
        return effective

    return None

def atomo_scrape_page(url, threshold):
    deals = []
    html = get_html(url)
    if not html:
        return deals, None

    soup = BeautifulSoup(html, "lxml")

    # Próxima página
    next_url = None
    next_link = soup.select_one("a.next")
    if next_link and next_link.get("href"):
        next_url = next_link["href"]
        if not next_url.startswith("http"):
            next_url = "https://atomoconviene.com" + next_url

    articles = soup.select("article.product-miniature")
    for art in articles:
        try:
            # Badge de promo
            badge_el = art.select_one(".product-flag, .discount-flag, [class*='flag']")
            badge_text = badge_el.get_text(strip=True) if badge_el else ""

            # Precio actual
            price_el = art.select_one(".price")
            if not price_el:
                continue
            price_text = price_el.get_text(strip=True)
            price_text = re.sub(r'[^\d,.]', '', price_text).replace(',', '.')
            try:
                price = float(price_text)
            except ValueError:
                continue

            # Precio tachado (si existe)
            old_price_el = art.select_one(".regular-price, .old-price, s")
            list_price = None
            if old_price_el:
                op = re.sub(r'[^\d,.]', '', old_price_el.get_text(strip=True)).replace(',', '.')
                try:
                    list_price = float(op)
                except ValueError:
                    pass

            # Calcular descuento
            discount = None
            promo_type = None

            # Primero intentar por precio tachado real
            if list_price and list_price > price:
                pct = ((list_price - price) / list_price) * 100
                if pct >= threshold:
                    discount   = round(pct, 1)
                    promo_type = "descuento_directo"

            # Si no, intentar interpretar el badge
            if discount is None and badge_text:
                effective = atomo_effective_discount(badge_text)
                if effective is not None and effective >= threshold:
                    discount   = effective
                    list_price = list_price or round(price / (1 - effective / 100), 2)
                    promo_type = "2x1" if BADGE_2X1.search(badge_text) else "promo"

            if discount is None:
                continue

            # Nombre y URL
            name_el = art.select_one("h2.product-title a, .product-title a")
            name    = name_el.get_text(strip=True) if name_el else "Sin nombre"
            url_p   = name_el["href"] if name_el and name_el.get("href") else ""

            # Imagen
            img_el = art.select_one("img.product-thumbnail, img[data-full-size-image-url]")
            image  = ""
            if img_el:
                image = img_el.get("src") or img_el.get("data-src") or ""

            deals.append({
                "id":         hashlib.md5(f"atomo_{name}".encode()).hexdigest(),
                "store":      "Átomo",
                "name":       name,
                "brand":      "",
                "price":      price,
                "list_price": list_price or price,
                "discount":   discount,
                "promo_type": promo_type,
                "url":        url_p,
                "image":      image,
                "found_at":   datetime.now().isoformat(),
            })
        except Exception as e:
            log.debug(f"Átomo parse error: {e}")

    return deals, next_url

def atomo_scrape_all(threshold, max_pages=6):
    all_deals = []
    url = ATOMO_OFFERS_URL
    for _ in range(max_pages):
        if not url:
            break
        page_deals, next_url = atomo_scrape_page(url, threshold)
        all_deals.extend(page_deals)
        url = next_url
        time.sleep(2)
    log.info(f"  Átomo: {len(all_deals)} ofertas ≥{threshold}%")
    return all_deals


# ─── Telegram ─────────────────────────────────────────────────────────────────
def send_telegram(token, chat_id, text):
    if not token or not chat_id:
        return
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": text,
                  "parse_mode": "HTML", "disable_web_page_preview": True},
            timeout=10
        )
        r.raise_for_status()
    except Exception as e:
        log.error(f"Telegram error: {e}")

def format_deal_msg(deal):
    promo_label = {
        "descuento_directo": "🔻 Descuento directo",
        "2x1":               "🔁 2×1",
        "promo":             "🏷️ Promo",
    }.get(deal["promo_type"], "🏷️ Oferta")

    return (
        f"🔥 <b>{deal['discount']}% OFF</b> — {promo_label}\n\n"
        f"📦 <b>{deal['name']}</b>\n"
        f"🏪 {deal['store']}\n"
        f"💰 Precio: <b>${deal['price']:,.0f}</b>\n"
        f"📉 Precio normal: ${deal['list_price']:,.0f}\n"
        f"🔗 <a href='{deal['url']}'>Ver producto</a>\n"
        f"⏰ {datetime.now().strftime('%d/%m/%Y %H:%M')}"
    )

def send_digest(token, chat_id, new_deals):
    """Envía un resumen agrupado si hay muchas ofertas nuevas."""
    if not new_deals:
        return
    if len(new_deals) <= 3:
        for d in new_deals:
            send_telegram(token, chat_id, format_deal_msg(d))
            time.sleep(0.5)
    else:
        lines = [f"🛒 <b>{len(new_deals)} ofertas nuevas ≥{new_deals[0]['discount']:.0f}%+</b>\n"]
        for d in new_deals[:15]:
            lines.append(
                f"• <b>{d['store']}</b> — {d['name']} "
                f"<b>{d['discount']}%</b> (${d['price']:,.0f}) "
                f"<a href='{d['url']}'>ver</a>"
            )
        if len(new_deals) > 15:
            lines.append(f"\n…y {len(new_deals) - 15} más en el dashboard.")
        send_telegram(token, chat_id, "\n".join(lines))


# ─── Motor principal ──────────────────────────────────────────────────────────
_running = False

def run_check():
    global _running
    if _running:
        log.info("Ya hay una verificación en curso.")
        return
    _running = True
    try:
        cfg       = load_config()
        threshold = cfg.get("discount_threshold", 50)
        stores    = cfg.get("stores", {})
        tg        = cfg["telegram"]

        log.info(f"🔍 Iniciando verificación (umbral: {threshold}%)...")
        all_deals = []

        # VTEX stores
        for key, info in VTEX_STORES.items():
            if not stores.get(key, True):
                log.info(f"  {info['name']}: desactivado")
                continue
            try:
                deals = vtex_search_discounts(info["domain"], info["name"], threshold)
                all_deals.extend(deals)
            except Exception as e:
                log.error(f"  {info['name']} error: {e}")
            time.sleep(2)

        # Átomo
        if stores.get("atomo", True):
            try:
                deals = atomo_scrape_all(threshold)
                all_deals.extend(deals)
            except Exception as e:
                log.error(f"  Átomo error: {e}")

        # Detectar ofertas nuevas comparando con guardadas
        prev_deals  = load_deals()
        prev_ids    = {d["id"] for d in prev_deals}
        new_deals   = [d for d in all_deals if d["id"] not in prev_ids]

        log.info(f"✅ Total ofertas: {len(all_deals)} | Nuevas: {len(new_deals)}")

        # Guardar todas las actuales
        save_deals(all_deals)

        # Notificar solo las nuevas
        if new_deals:
            send_digest(tg["bot_token"], tg["chat_id"], new_deals)
        else:
            log.info("Sin ofertas nuevas, no se envían notificaciones.")

    finally:
        _running = False

def scheduler_loop():
    cfg   = load_config()
    hours = cfg.get("check_interval_hours", 6)
    log.info(f"🕐 Scheduler: verificando cada {hours}h")
    schedule.every(hours).hours.do(run_check)
    while True:
        schedule.run_pending()
        time.sleep(60)


# ─── Dashboard ────────────────────────────────────────────────────────────────
TMPL = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>SuperMonitor Mendoza</title>
<link href="https://fonts.googleapis.com/css2?family=Syne:wght@400;700;800&family=DM+Sans:wght@400;500&display=swap" rel="stylesheet">
<style>
:root{
  --bg:#0c0f0a;--card:#141810;--bd:#1f2419;
  --green:#a8e063;--yellow:#f5c842;--red:#f26b5b;
  --text:#e8ead4;--muted:#7a7d6a;--accent:#a8e063;
}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--text);font-family:'DM Sans',sans-serif;min-height:100vh}

nav{
  border-bottom:1px solid var(--bd);padding:16px 28px;
  display:flex;align-items:center;gap:14px;
  background:linear-gradient(180deg,#111409 0%,transparent 100%);
}
nav h1{font-family:'Syne',sans-serif;font-weight:800;font-size:20px;letter-spacing:-.5px}
nav h1 span{color:var(--green)}
.dot{width:8px;height:8px;border-radius:50%;background:var(--green);
     box-shadow:0 0 8px var(--green);animation:pulse 2s infinite}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.4}}
.sp{flex:1}
nav a{color:var(--muted);text-decoration:none;font-size:13px;padding:6px 12px;
      border-radius:6px;transition:.15s}
nav a:hover{color:var(--text);background:var(--bd)}

main{max-width:1200px;margin:0 auto;padding:28px 20px}

.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin-bottom:28px}
.stat{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:18px 20px}
.stat .n{font-family:'Syne',sans-serif;font-size:32px;font-weight:800;color:var(--green)}
.stat .l{font-size:12px;color:var(--muted);margin-top:2px}

.filters{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:20px}
.fbtn{background:var(--card);border:1px solid var(--bd);color:var(--muted);
      padding:7px 14px;border-radius:20px;font-size:12px;cursor:pointer;transition:.15s}
.fbtn:hover,.fbtn.active{background:var(--green);border-color:var(--green);color:#0c0f0a;font-weight:500}

.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:14px;margin-bottom:32px}

.deal-card{
  background:var(--card);border:1px solid var(--bd);border-radius:14px;
  padding:18px;transition:.2s;position:relative;overflow:hidden;
}
.deal-card:hover{border-color:#2d3222;transform:translateY(-2px)}
.deal-card::before{
  content:'';position:absolute;top:0;left:0;right:0;height:2px;
  background:linear-gradient(90deg,var(--green),transparent);
}
.deal-card .badge{
  display:inline-flex;align-items:center;gap:5px;
  font-size:11px;font-weight:500;padding:3px 10px;border-radius:20px;margin-bottom:12px;
}
.badge.direct{background:rgba(168,224,99,.12);color:var(--green);border:1px solid rgba(168,224,99,.25)}
.badge.combo{background:rgba(245,200,66,.12);color:var(--yellow);border:1px solid rgba(245,200,66,.25)}
.deal-card .store{font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:.06em;margin-bottom:6px}
.deal-card .pname{font-size:14px;font-weight:500;line-height:1.35;margin-bottom:14px;
                   display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.deal-card .prices{display:flex;align-items:baseline;gap:10px;margin-bottom:4px}
.deal-card .cur{font-family:'Syne',sans-serif;font-size:24px;font-weight:800;color:var(--green)}
.deal-card .old{font-size:13px;color:var(--muted);text-decoration:line-through}
.deal-card .pct{
  font-family:'Syne',sans-serif;font-size:13px;font-weight:700;
  background:rgba(168,224,99,.15);color:var(--green);
  padding:2px 8px;border-radius:6px;margin-left:auto;
}
.deal-card .found{font-size:11px;color:var(--muted);margin-top:10px}
.deal-card a{
  display:block;margin-top:12px;text-align:center;padding:8px;
  background:var(--bd);border-radius:8px;color:var(--text);
  text-decoration:none;font-size:13px;transition:.15s;
}
.deal-card a:hover{background:var(--green);color:#0c0f0a;font-weight:500}

.sec{font-size:11px;font-weight:700;color:var(--muted);text-transform:uppercase;
     letter-spacing:.1em;margin-bottom:14px}

.empty{text-align:center;padding:60px 20px;color:var(--muted)}
.empty .ico{font-size:48px;margin-bottom:12px}
.empty p{font-size:15px}

/* Config */
.fs{background:var(--card);border:1px solid var(--bd);border-radius:14px;padding:24px;margin-bottom:20px}
label{display:block;font-size:12px;color:var(--muted);margin:14px 0 5px}
input[type=text],input[type=number],input[type=password]{
  width:100%;background:var(--bg);border:1px solid var(--bd);color:var(--text);
  padding:10px 14px;border-radius:8px;font-size:14px;font-family:inherit;
}
input:focus{outline:none;border-color:var(--green)}
.toggle-row{display:flex;align-items:center;justify-content:space-between;
            padding:12px 0;border-bottom:1px solid var(--bd)}
.toggle-row:last-child{border-bottom:none}
.toggle-row span{font-size:14px}
input[type=checkbox]{width:18px;height:18px;accent-color:var(--green);cursor:pointer}
button{
  background:var(--green);color:#0c0f0a;border:none;padding:11px 22px;
  border-radius:8px;font-size:13px;font-weight:700;cursor:pointer;margin-top:16px;
  font-family:inherit;transition:.15s;
}
button:hover{opacity:.85}

/* Logs */
.lb{
  background:#080a06;border:1px solid var(--bd);border-radius:10px;
  padding:16px;font-family:'Courier New',monospace;font-size:11.5px;
  max-height:420px;overflow-y:auto;
}
.ll{padding:1.5px 0}
.li{color:#5a5d4a}.lw{color:var(--yellow)}.le{color:var(--red)}.lo{color:var(--green);font-weight:bold}

.run-btn{
  display:inline-flex;align-items:center;gap:8px;
  background:var(--green);color:#0c0f0a;text-decoration:none;
  padding:10px 20px;border-radius:8px;font-size:13px;font-weight:700;
  margin-bottom:20px;font-family:inherit;transition:.15s;
}
.run-btn:hover{opacity:.85}
.notice{
  background:rgba(168,224,99,.08);border:1px solid rgba(168,224,99,.2);
  border-radius:10px;padding:14px 18px;font-size:13px;color:#c8d9a0;margin-bottom:20px;
}
</style>
</head>
<body>
<nav>
  <h1>Super<span>Monitor</span> <small style="font-size:13px;font-weight:400;color:var(--muted)">Mendoza</small></h1>
  <div class="dot"></div>
  <span class="sp"></span>
  <a href="/">Ofertas</a>
  <a href="/config">Config</a>
  <a href="/logs">Logs</a>
</nav>

<main>
{% if page == 'deals' %}
  {% set total = deals|length %}
  {% set stores_with_deals = deals|map(attribute='store')|unique|list %}

  <div class="stats">
    <div class="stat"><div class="n">{{ total }}</div><div class="l">Ofertas activas</div></div>
    <div class="stat"><div class="n">{{ stores_with_deals|length }}</div><div class="l">Tiendas con ofertas</div></div>
    <div class="stat">
      <div class="n">{{ (deals|map(attribute='discount')|list|max)|round(0)|int if deals else 0 }}%</div>
      <div class="l">Mayor descuento</div>
    </div>
    <div class="stat">
      <div class="n">{{ threshold }}%</div>
      <div class="l">Umbral configurado</div>
    </div>
  </div>

  <a class="run-btn" href="/run">▶ Verificar ahora</a>

  {% if deals %}
    <div class="filters">
      <button class="fbtn active" onclick="filterStore('all',this)">Todas</button>
      {% for s in ['ModoMarket','Carrefour','Vea','Jumbo','Átomo'] %}
        {% if s in stores_with_deals %}
        <button class="fbtn" onclick="filterStore('{{s}}',this)">{{ s }}</button>
        {% endif %}
      {% endfor %}
    </div>

    <p class="sec">Ordenadas por mayor descuento</p>
    <div class="grid" id="deals-grid">
    {% for d in deals|sort(attribute='discount',reverse=True) %}
      <div class="deal-card" data-store="{{ d.store }}">
        <span class="badge {{ 'combo' if d.promo_type == '2x1' else 'direct' }}">
          {% if d.promo_type == '2x1' %}🔁 2×1{% else %}🔻 Desc. directo{% endif %}
        </span>
        <div class="store">{{ d.store }}</div>
        <div class="pname">{{ d.name }}</div>
        <div class="prices">
          <span class="cur">${{ "{:,.0f}".format(d.price) }}</span>
          <span class="old">${{ "{:,.0f}".format(d.list_price) }}</span>
          <span class="pct">-{{ d.discount }}%</span>
        </div>
        <div class="found">Detectado: {{ d.found_at[:16].replace("T"," ") }}</div>
        {% if d.url %}<a href="{{ d.url }}" target="_blank">Ver en tienda →</a>{% endif %}
      </div>
    {% endfor %}
    </div>
  {% else %}
    <div class="empty">
      <div class="ico">🔍</div>
      <p>Todavía no se encontraron ofertas.<br>
         Hacé click en <b>Verificar ahora</b> para la primera búsqueda.</p>
    </div>
  {% endif %}

{% elif page == 'config' %}
  <div class="notice">
    💡 Seteá <code>TELEGRAM_BOT_TOKEN</code> y <code>TELEGRAM_CHAT_ID</code> como variables de entorno en Railway para mayor seguridad.
  </div>

  <form method="POST" action="/config/save">
  <p class="sec">Telegram</p>
  <div class="fs">
    <label>Bot Token</label>
    <input name="bot_token" type="password" value="{{ config.telegram.bot_token }}" placeholder="123456789:ABCdef...">
    <label>Chat ID</label>
    <input name="chat_id" value="{{ config.telegram.chat_id }}" placeholder="Tu user ID o ID de grupo">
    <label>Verificar cada (horas)</label>
    <input name="interval" type="number" value="{{ config.check_interval_hours }}" min="1" max="24">
    <label>Umbral de descuento efectivo (%)</label>
    <input name="threshold" type="number" value="{{ config.discount_threshold }}" min="10" max="90">
    <button type="submit">💾 Guardar</button>
  </div>
  </form>

  <form method="POST" action="/config/stores">
  <p class="sec">Tiendas activas</p>
  <div class="fs">
    {% for key, label in [('modomarket','ModoMarket — Mendoza local'),('carrefour','Carrefour Argentina'),('vea','Vea'),('jumbo','Jumbo'),('atomo','Átomo — Mendoza local')] %}
    <div class="toggle-row">
      <span>{{ label }}</span>
      <input type="checkbox" name="{{ key }}" {{ 'checked' if config.stores.get(key, True) else '' }}>
    </div>
    {% endfor %}
    <button type="submit">💾 Guardar tiendas</button>
  </div>
  </form>

{% elif page == 'logs' %}
  <p class="sec">Log de actividad</p>
  <div class="lb">
    {% for line in logs %}
    <div class="ll {% if 'ERROR' in line %}le{% elif 'WARNING' in line %}lw{% elif 'oferta' in line.lower() or '✅' in line %}lo{% else %}li{% endif %}">{{ line }}</div>
    {% else %}<div style="color:var(--muted)">Sin registros aún.</div>{% endfor %}
  </div>
{% endif %}
</main>

<script>
function filterStore(store, btn) {
  document.querySelectorAll('.fbtn').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
  document.querySelectorAll('.deal-card').forEach(c => {
    c.style.display = (store === 'all' || c.dataset.store === store) ? '' : 'none';
  });
}
</script>
</body>
</html>"""


@app.route("/")
def index():
    deals     = load_deals()
    cfg       = load_config()
    threshold = cfg.get("discount_threshold", 50)
    return render_template_string(TMPL, page="deals", deals=deals, threshold=threshold)

@app.route("/config")
def config_view():
    return render_template_string(TMPL, page="config", config=load_config())

@app.route("/config/save", methods=["POST"])
def config_save():
    cfg = load_config()
    cfg["telegram"]["bot_token"]    = request.form.get("bot_token", "")
    cfg["telegram"]["chat_id"]      = request.form.get("chat_id", "")
    cfg["check_interval_hours"]     = int(request.form.get("interval", 6))
    cfg["discount_threshold"]       = int(request.form.get("threshold", 50))
    save_config(cfg)
    return redirect("/config")

@app.route("/config/stores", methods=["POST"])
def config_stores():
    cfg = load_config()
    for key in ["modomarket", "carrefour", "vea", "jumbo", "atomo"]:
        cfg["stores"][key] = key in request.form
    save_config(cfg)
    return redirect("/config")

@app.route("/logs")
def logs_view():
    return render_template_string(TMPL, page="logs", logs=load_logs())

@app.route("/run")
def run_now():
    t = threading.Thread(target=run_check, daemon=True)
    t.start()
    return "<script>alert('Verificación iniciada. Revisá el dashboard en ~2 minutos.');window.location='/'</script>"

@app.route("/api/deals")
def api_deals():
    return jsonify(load_deals())

@app.route("/health")
def health():
    deals = load_deals()
    return jsonify({"status": "ok", "deals": len(deals), "time": datetime.now().isoformat()})


# ─── Arranque ─────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    threading.Thread(target=scheduler_loop, daemon=True).start()
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
