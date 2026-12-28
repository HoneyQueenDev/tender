# Guía de Instrucciones para la IA Externa (`AI_ANALYZER_GUIDE.md`)

Este documento define el contrato completo para que una **IA externa** (agente, cron con LLM, n8n, contenedor en Arcane o workflow de GitHub Actions) analice cada nuevo **Tender Offer** detectado por `sec-tender-offers`, corrija posibles errores de extracción automática y publique el análisis enriquecido en **GitHub Pages (`docs/`)**.

---

## 1. Flujo completo paso a paso

1. **Leer la cola de ofertas pendientes:**
   Abre [`docs/data/pending_ai.json`](docs/data/pending_ai.json).
   - Si `"pending"` está vacío (`[]`), **no hay nada nuevo que analizar** → termina sin hacer cambios.
2. **Para cada oferta en `"pending"`:**
   - Localiza sus ficheros descargados en la carpeta indicada por `"local_dir"` (priorizando el *Offer to Purchase* — normalmente `ex99a1...htm` o el `.htm` más grande — y cualquier enmienda `SC TO-I/A` más reciente de la misma empresa).
   - Si no tienes acceso al volumen local `downloads/`, consulta los documentos directamente en SEC EDGAR usando `"sec_url"` (con un `User-Agent` válido con email).
3. **Analizar el folleto siguiendo el Checklist (Sección 3).**
4. **Actualizar [`docs/data/ai_overrides.json`](docs/data/ai_overrides.json):**
   - **IMPORTANTE:** Lee primero el archivo existente y **conserva todas las entradas anteriores** (solo añade o actualiza las claves `offer_key` nuevas).
   - Usa exactamente el valor `"offer_key"` (formato `TICKER_YYYY-MM-DD`, ej. `"GTE_2026-12-18"`) como clave del objeto JSON.
5. **Regenerar la web estática (`docs/data/offers.json` y `docs/data/pending_ai.json`):**
   ```bash
   python sec_downloader.py build-site downloads/live_odd_lot --site-dir docs
   ```
   *(En local sobre el histórico de 5 años, sustituye `downloads/live_odd_lot` por `downloads/2022_2026_odd_lot`.)*
6. **Publicar en GitHub Pages (si se ejecuta en el repositorio Git):**
   ```bash
   git add docs/data/ai_overrides.json docs/data/offers.json docs/data/pending_ai.json
   git commit -m "chore(ai): analisis de nuevas ofertas tender offer"
   git push
   ```

---

## 2. Esquema JSON de entrada y salida

### Entrada: `docs/data/pending_ai.json`
```json
{
  "generated_at": "2026-12-27 14:55 UTC",
  "pending": [
    {
      "offer_key": "GTE_2026-12-18",
      "company_name": "GRAN TIERRA ENERGY INC.",
      "ticker": "GTE",
      "exchange": "NYSE",
      "cik": "0001273441",
      "start_date": "2026-12-18",
      "expiration_date": "2027-01-19",
      "offer_price_display": "$9.95 – $10.95 (Rango)",
      "local_dir": "downloads/live_odd_lot/...",
      "sec_url": "https://www.sec.gov/cgi-bin/browse-edgar?..."
    }
  ]
}
```

### Salida: `docs/data/ai_overrides.json`
Cada clave es un `offer_key`. Puedes incluir **campos nuevos de IA** y **sobrescribir cualquier campo** de `offers.json` si detectas un error del parser automático:

```json
{
  "GTE_2026-12-18": {
    "ai_rating": "Atractiva",
    "ai_summary": "Subasta holandesa hasta $80M en efectivo sobre Common Stock. Prioridad odd-lot confirmada para titulares de <100 acciones que entreguen el 100% de su posición. Sin condición de financiación.",
    "ai_risks": "Si hay alta participación, puede adjudicar en el mínimo ($9.95). Revisar cutoff del bróker 2-4 días antes del 19/01/2027.",
    "security_type": "Common Stock",
    "odd_lot_priority": "YES",
    "offer_price_min": 9.95,
    "offer_price_max": 10.95,
    "offer_price_display": "$9.95 – $10.95 (Rango)",
    "expiration_date": "2027-01-19"
  }
}
```

### Campos soportados en `ai_overrides.json`

| Campo | Tipo | Uso |
| :--- | :--- | :--- |
| `ai_rating` | `string` | Etiqueta corta visible en la web: `"Muy Atractiva"` (verde), `"Atractiva"` (morado), `"Neutral"`, `"Precaución"` o `"Descartar"` / `"No operable"` (rojo). |
| `ai_summary` | `string` | Resumen conciso en español (2–3 frases): importe máximo, tipo de oferta, confirmación de prioridad *odd-lot* y condiciones clave. |
| `ai_risks` | `string` | Riesgos concretos en español (condición de financiación, divisa extranjera, oferta pequeña, riesgo de adjudicación en el suelo, etc.). |
| `odd_lot_priority` | `string` | `"YES"` (exento de prorrateo para <100 acc.), `"NO_PRORATION_APPLIES"` (sujeto a prorrateo) o `"MENTIONED"`. |
| `security_type` | `string` | `"Common Stock"`, `"ADSs"`, `"Preferred Stock"`, `"Exchange Offer"` o `"Unlisted Common Stock"`. |
| `offer_price_display` | `string` | Texto formateado para la tabla: ej. `"$9.95 – $10.95 (Rango)"` o `"$75.00 (Fijo)"`. |
| `offer_price_min` / `offer_price_max` | `number` | Límites numéricos en USD (si es precio fijo, poner el mismo número en ambos). |
| `final_repurchase_price` | `number` | Solo cuando `status` sea `"CLOSED"`: precio final exacto de recompra por acción. |
| `expiration_date` | `string` | Fecha límite real en formato `YYYY-MM-DD` (comprobar siempre prórrogas en `SC TO-I/A`). |
| `status` | `string` | `"OPEN"` o `"CLOSED"`. |
| `notes` | `string` | Nota breve opcional (ej. `"Oferta en CAD (C$)"`, `"Ampliada en SC TO-I/A"`). |

---

## 3. Checklist obligatorio al analizar cada folleto

1. **¿Es realmente comprable en bolsa?**
   - Confirma que la clase de acción objeto de la recompra coincide con el **ticker cotizado** (por ejemplo, si el fondo tiene preferentes cotizadas como `PRIF-PD` pero la oferta es sobre su *Common Stock no cotizada*, marca `ai_rating: "No operable"` y `security_type: "Unlisted Common Stock"`).
2. **¿Tiene prioridad *Odd-Lot* real?**
   - Busca en la sección *"Odd Lots"* / *"Priority of Purchases"* si los titulares de **menos de 100 acciones (1–99)** están **exentos de prorrateo** siempre que entreguen todas sus acciones (*all-or-none*).
   - Si dice *"odd-lot tenders are subject to proration"* (muy común en fondos cerrados `CEF`), pon `odd_lot_priority: "NO_PRORATION_APPLIES"` y `ai_rating: "No operable"`.
3. **¿Cuál es el precio y la divisa exacta?**
   - Verifica si es **Precio Fijo** o **Subasta Holandesa Modificada (*Modified Dutch Auction*)** y comprueba si hay enmiendas `SC TO-I/A` que hayan subido o bajado el rango.
   - Comprueba si el precio está en **USD (`$`)** o en otra divisa (`C$`, `HK$`). Si es otra divisa, indícalo claramente en `notes` y `ai_risks`.
4. **¿Cuál es la fecha y hora exacta de expiración?**
   - Revisa siempre la última `SC TO-I/A` por si la empresa prorrogó el vencimiento.
5. **Condiciones de cierre y riesgos:**
   - Revisa la sección *"Conditions of the Offer"*: indica en `ai_risks` si existe **condición de financiación** (*financing condition*), **condición mínima de aceptación** (*minimum tender condition*) o un tamaño de oferta muy reducido (< `$10M`).
6. **Si la oferta ya cerró (`status: "CLOSED"`):**
   - Revisa la última enmienda `SC TO-I/A` (o `Form 8-K` si la nota de prensa se incorporó por referencia) para confirmar `final_repurchase_price` y si hubo prorrateo o cancelación.
7. **Pre-anuncios (`8-K` / `SC TO-C`) y tamaño relativo de la recompra:**
   - Indica siempre el **tamaño de la recompra en dólares y % aproximado del capital/float** (las recompras grandes ≥ 10%–15% financiadas con caja propia suelen empujar mejor el precio hacia el rango cuando se publica el `SC TO-I`).
   - Comprueba si la oferta viene acompañada de resultados trimestrales negativos, emisión/canje de deuda, *warrants* o condiciones que puedan provocar una cancelación antes del `SC TO-I`.
   - Evalúa si el precio actual sigue ofreciendo margen real **debajo del mínimo o en la parte baja del rango** (evita recomendar perseguir si los algoritmos ya llevaron la acción cerca del máximo).
8. **Enfoque estratégico según tamaño de posición (99 acciones *odd-lot* vs >99 acciones):**
   - **Hasta 99 acciones (con prioridad *odd-lot* confirmada):** se puede valorar mantener hasta la recompra final (100% exento de prorrateo) si el margen compensa las comisiones del bróker y el plazo.
   - **Más de 99 acciones o pre-anuncio sin *odd-lot* confirmado aún:** evaluar únicamente como **operativa táctica de salida en mercado** (capturar el cierre del descuento entre el `8-K`/`SC TO-C` y la publicación del `SC TO-I`, o antes de la expiración). **Advertir siempre en `ai_risks`** de que quedarse al cierre final con >99 acciones expone a **prorrateo** y a un posible desplome post-oferta (*post-tender drop*) sobre las acciones devueltas.

---

## 4. Criterios recomendados para `ai_rating`

- **`"Muy Atractiva"`**: Acción ordinaria/ADS cotizada en NYSE/Nasdaq + prioridad *odd-lot* confirmada (`YES`) + cotización **por debajo del precio mínimo** (margen positivo garantizado incluso en el suelo) + financiada con caja propia y sin condiciones agresivas.
- **`"Atractiva"`**: Prioridad *odd-lot* confirmada (`YES`) + recompra en efectivo sólida (idealmente ≥ 10% del capital, sin condición de financiación) + buen potencial respecto al techo del rango, o pre-anuncio `8-K`/`SC TO-C` en efectivo con descuento claro antes del `SC TO-I`.
- **`"Neutral"`**: Prioridad *odd-lot* confirmada (`YES`), pero precio actual pegado al mínimo de una subasta holandesa, margen pequeño tras comisiones o plazo muy largo.
- **`"Precaución"`**: Hay condición de financiación, riesgo cambiario (`CAD`), oferta muy pequeña (< `$10M`), alta volatilidad tras resultados, riesgo de cancelación en pre-anuncio o letra pequeña restrictiva.
- **`"Descartar"` / `"No operable"`**: No tiene prioridad *odd-lot* (`NO_PRORATION_APPLIES` y no hay tesis táctica de salida en mercado), es una oferta de canje (*Exchange Offer*), deuda/warrants o el valor recomprado no es el ticker cotizado en bolsa (ej. acciones comunes no cotizadas como `PRIF-PD`).

---

## 5. Reglas adicionales al analizar pre-anuncios (`8-K` y `SC TO-C`)

Cuando el radar intradía (`intraday`) detecte un pre-anuncio en `8-K` o `SC TO-C` antes del `SC TO-I`, la IA debe responder explícitamente a estas 4 preguntas en `ai_summary` y `ai_risks`:
1. **¿Es efectivo sobre acciones ordinarias cotizadas?** (Descartar inmediatamente notas/bonos, *warrants*, preferentes no operables o canjes puros).
2. **¿Ya fija precio o rango y volumen?** Indicar importe, % del capital y si hay financiación asegurada (caja propia vs deuda).
3. **¿Queda recorrido real tras la reacción inicial del mercado?** Comparar precio actual frente al mínimo y máximo anunciado.
4. **Plan de salida recomendado:** recordar que, hasta que el `SC TO-I` confirme prioridad *odd-lot*, cualquier posición >99 acciones debe planificarse para **vender en mercado** al publicarse el `SC TO-I` (o antes del vencimiento), nunca asumiendo recompra íntegra al cierre.

---

## 6. Reglas técnicas estrictas para la IA

- **Nunca borres** entradas antiguas de `docs/data/ai_overrides.json`.
- **Nunca edites manualmente** `docs/data/offers.json` ni `docs/data/pending_ai.json`: modifica siempre `docs/data/ai_overrides.json` y ejecuta `python sec_downloader.py build-site ... --site-dir docs` para que la fusión sea limpia y consistente.
- Escribe siempre JSON válido en **UTF-8** (sin comentarios `//` ni comas finales).
- Mantén `ai_summary` y `ai_risks` breves y claros (máximo 2–3 frases por campo) para que se lean bien en la tabla web.
