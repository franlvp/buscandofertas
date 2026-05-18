# SuperMonitor Mendoza 🛒

Monitor de ofertas reales ≥50% en supermercados de Mendoza.

## Lógica de descuentos

### ✅ Qué cuenta como oferta válida (≥50% efectivo)

| Tipo | Ejemplo | Descuento efectivo | ¿Pasa? |
|---|---|---|---|
| Descuento directo | $2000 → $900 | 55% | ✅ |
| 2×1 | Llevás 2, pagás 1 | 50% | ✅ |
| 2da unidad 70% off | Pagás 100% + 30% | 35% c/u | ❌ |
| 3×2 | Llevás 3, pagás 2 | 33% c/u | ❌ |

### Cómo se calcula cada caso

**VTEX (ModoMarket, Carrefour, Vea, Jumbo):**
```
descuento = (listPrice - price) / listPrice * 100
```
Si `descuento >= umbral` → alerta.

**Átomo (PrestaShop):**
- Precio tachado real: misma fórmula
- Badge "2X1": 50% efectivo → pasa si umbral ≤ 50
- Badge "2da unidad X% off": X/2 efectivo → pasa solo si X/2 >= umbral

---

## Supermercados monitoreados

| Tienda | Plataforma | Base |
|---|---|---|
| ModoMarket | VTEX | Mendoza local |
| Carrefour AR | VTEX | Nacional |
| Vea | VTEX | Nacional |
| Jumbo | VTEX | Nacional |
| Átomo | PrestaShop | Mendoza local |

---

## Deploy en Railway

### 1. Crear bot de Telegram
1. `@BotFather` → `/newbot` → guardar token
2. `@userinfobot` → `/start` → guardar tu chat ID

### 2. GitHub
```bash
git init && git add . && git commit -m "init"
git remote add origin https://github.com/TU_USER/supermonitor.git
git push -u origin main
```

### 3. Railway
1. New Project → Deploy from GitHub repo
2. Add Volume → mount path: `/app/data`
3. Variables de entorno:

| Variable | Valor |
|---|---|
| `TELEGRAM_BOT_TOKEN` | tu token |
| `TELEGRAM_CHAT_ID` | tu chat ID |
| `DISCOUNT_THRESHOLD` | `50` |
| `CHECK_INTERVAL_HOURS` | `6` |

### 4. Primera corrida
Abrí la URL pública → click en **▶ Verificar ahora**

---

## Alertas de Telegram

**Pocas ofertas (≤3):** mensaje individual por oferta
```
🔥 55% OFF — 🔻 Desc. directo

📦 Aceite Natura Girasol 900ml
🏪 ModoMarket
💰 Precio: $850
📉 Precio normal: $1.890
🔗 Ver producto
```

**Muchas ofertas:** resumen agrupado
```
🛒 12 ofertas nuevas ≥50%+

• ModoMarket — Aceite Natura... 55% ($850) ver
• Jumbo — Detergente Skip 3L 52% ($1.200) ver
...
```

---

## Notas importantes

- Las ofertas de **Carrefour, Vea y Jumbo** son precios nacionales — pueden diferir levemente en Mendoza pero los productos y descuentos son los mismos
- **ModoMarket y Átomo** son 100% locales Mendoza
- El sistema solo notifica **ofertas nuevas** en cada ciclo — no te va a spamear si el mismo producto sigue en oferta
- Para evitar que Railway "duerma" el servicio en plan Hobby, podés usar [UptimeRobot](https://uptimerobot.com) gratis con ping a `/health` cada 5 minutos
