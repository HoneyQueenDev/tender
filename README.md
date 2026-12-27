# SEC Tender Offers Downloader (`sec-tender-offers`)

Script CLI en Python impulsado por **[`edgartools`](https://github.com/dgunning/edgartools)** para **buscar y descargar ficheros de Tender Offers en SEC EDGAR** (por defecto **`SC TO-I` — Issuer Tender Offer Statement**, con soporte para todos los formularios de Tender Offers y cualquier otro formulario SEC).

Descarga **todos los ficheros originales** de cada presentación (HTML, PDF, XBRL, TXT, anexos e imágenes) y los organiza automáticamente por empresa, año y tipo de formulario:

```text
downloads/
├── manifest.csv
└── EMPRESA_0001234567/
    └── 2024/
        └── SC_TO-I/
            └── 2024-05-10_0001193125-24-135790/
                ├── d12345dsctoi.htm
                ├── d12345dex99a1i.htm
                ├── exhibit99.pdf
                └── 0001193125-24-135790.txt  (con --include-full-txt)
```

## Características

- **Motor oficial `edgartools`**: usa `edgar.get_filings`, `edgar.Company`, `filing.attachments` y la gestión integrada de caché, SGML y control de tasa de SEC EDGAR.
- **Presets listos para Tender Offers**:
  - `sc-to-i` *(por defecto)*: `SC TO-I`
  - `sc-to-i-all`: `SC TO-I` y `SC TO-I/A`
  - `sc-to-t`: `SC TO-T` y `SC TO-T/A`
  - `sc-to`: `SC TO-I`, `SC TO-I/A`, `SC TO-T`, `SC TO-T/A`, `SC TO-C`
  - `all-tender-offers`: todos los anteriores más `SC 14D9`, `SC 14D9/A`, `SC 14D9C`, `SC 13E4`, `SC 13E4/A`, `SC 13E4F`, `SC 13E4F/A`, `SC 14D1F`, `SC 14D1F/A`, `CB`, `CB/A`
- **Descarga segura en Windows y reanudable**: sanea nombres de carpetas/ficheros para Windows, guarda texto en UTF-8 (evitando errores `cp1252`), escribe de forma atómica (`.part` -> renombrado) y omite ficheros ya descargados al reanudar.
- **Manifiesto automático**: genera `downloads/manifest.csv` con metadatos, estado y ruta local de cada filing.

## Instalación

El entorno virtual `.venv` ya está creado con `edgartools` y `pytest`. Para usarlo en PowerShell desde la carpeta del proyecto:

```powershell
.\.venv\Scripts\Activate.ps1
```

Si quieres instalarlo también en modo editable (para usar el comando `sec-tender-offers` directamente):

```powershell
pip install -e ".[dev]"
```

## Configuración obligatoria (`EDGAR_IDENTITY`)

La SEC exige identificarse con nombre y correo electrónico real (si no, devuelve HTTP `403 Forbidden`).

Copia `.env.example` a `.env` y rellena tus datos:

```powershell
Copy-Item .env.example .env
```

Contenido de `.env`:

```env
EDGAR_IDENTITY="TuNombre tu.email@dominio.com"
```

También puedes pasarlo directamente en cada comando con `--identity "TuNombre tu.email@dominio.com"`.

## Uso

### 1. Ver presets disponibles

```powershell
python sec_downloader.py presets
```

### 2. Buscar ficheros de Tender Offers (sin descargar todavía)

```powershell
# Todos los SC TO-I de 2024
python sec_downloader.py search --start-year 2024 --end-year 2024

# SC TO-I + enmiendas SC TO-I/A de 2023 a 2025 y exportar listado a CSV
python sec_downloader.py search --include-amendments --start-year 2023 --end-year 2025 --export sc_to_i_2023_2025.csv

# Buscar TODOS los tipos de Tender Offers en un rango de fechas concreto
python sec_downloader.py search --preset all-tender-offers --start-date 2024-01-01 --end-date 2024-12-31

# Filtrar por empresa, ticker o CIK
python sec_downloader.py search --preset sc-to --company "apple"
python sec_downloader.py search --preset sc-to --ticker AAPL
python sec_downloader.py search --preset sc-to --cik 0000320193
```

### 3. Previsualizar descarga (`--dry-run`) y probar con límite (`--limit`)

```powershell
# Ver cuántos filings SC TO-I se descargarían en 2024 sin bajar archivos
python sec_downloader.py download --start-year 2024 --end-year 2024 --dry-run

# Descargar primero los 3 filings más recientes de prueba
python sec_downloader.py download --start-year 2024 --end-year 2024 --limit 3
```

### 4. Descargar todos los ficheros originales

```powershell
# Descargar todos los SC TO-I desde 2000 hasta hoy
python sec_downloader.py download

# Descargar SC TO-I y SC TO-I/A de 2024 incluyendo también el .txt SGML completo
python sec_downloader.py download --include-amendments --include-full-txt --start-year 2024 --end-year 2024 -o .\mis_tender_offers

# Descargar todos los formularios de Tender Offers filtrando solo HTML y PDF
python sec_downloader.py download --preset all-tender-offers --start-year 2024 --extensions .htm .html .pdf
```

> Si interrumpes una descarga grande con `Ctrl+C`, vuelve a lanzar el mismo comando: los ficheros ya descargados se omitirán automáticamente.

### 5. Automatización para empresas cotizadas (`--listed-only`, `analyze`, `watch`)

```powershell
# Descargar SOLO empresas cotizadas en NYSE/Nasdaq con odd-lot y generar ofertas_resumen.csv
python sec_downloader.py download --preset sc-to --odd-lot --listed-only --exchange NYSE Nasdaq --start-year 2026

# Re-analizar cualquier carpeta ya descargada (genera ofertas_resumen.csv y alerta_tender_offers.md)
python sec_downloader.py analyze downloads\2026_odd_lot

# Modo vigilancia diaria (ultimos 14 dias, solo cotizadas con odd-lot, descarga solo lo nuevo)
python sec_downloader.py watch --days 14 --exchange NYSE Nasdaq

# Opcional: enviar alerta a Discord/Slack cuando haya ofertas abiertas
python sec_downloader.py watch --days 14 --webhook-url "https://discord.com/api/webhooks/..."
```

También tienes el script listo [`run_watch.ps1`](run_watch.ps1) para programarlo en el **Programador de Tareas de Windows** o lanzarlo con un clic.

### 6. Publicar web automática con GitHub Pages y GitHub Runner (tu servidor)

El proyecto incluye ya el generador estático (`docs/`) y el workflow [`.github/workflows/daily-tender-offers.yml`](.github/workflows/daily-tender-offers.yml):

1. **Generar la web en local:**
   ```powershell
   python sec_downloader.py build-site downloads\2022_2026_odd_lot --site-dir docs
   ```
2. **Subir el proyecto a tu repositorio de GitHub** (`.gitignore` excluye `downloads/` y `.env` para que solo suban el código y `docs/`).
3. **Configurar los secretos en GitHub** (`Settings → Secrets and variables → Actions → Repository secrets`):
   - `EDGAR_IDENTITY` = `TuNombre tu.email@dominio.com` *(obligatorio)*
   - `TENDER_WEBHOOK_URL` = *(opcional, webhook de Discord o Slack)*
   - `TELEGRAM_BOT_TOKEN` = *(opcional, token obtenido con `@BotFather` en Telegram)*
   - `TELEGRAM_CHAT_ID` = *(opcional, tu chat ID de Telegram, ej. usando `@userinfobot`)*

   > Las alertas están deduplicadas: solo avisan cuando aparece una oferta **NUEVA**, cuando se **EXTIENDE** la fecha o cuando faltan **≤ 3 días** para el vencimiento.
4. **Conectar tu servidor como Self-Hosted Runner** (`Settings → Actions → Runners → New self-hosted runner`).
   *(Si algún día quieres usar los runners gratuitos de GitHub, solo cambia `runs-on: self-hosted` por `runs-on: ubuntu-latest` en el workflow).*
5. **Activar GitHub Pages** (`Settings → Pages`):
   - Source: **Deploy from a branch**
   - Branch: **`main`** · Folder: **`/docs`**

Cada día laborable a las `22:15 UTC` (o pulsando **Run workflow**), tu runner descargará en local los filings nuevos, regenerará `docs/data/offers.json` y hará `push` para actualizar la web automáticamente.

Además, el workflow [`.github/workflows/intraday-alerts.yml`](.github/workflows/intraday-alerts.yml) ejecuta cada **30 minutos** en horario de mercado US (`13:00–22:00 UTC`, L–V) el comando rápido `intraday`:
- Detecta **pre-anuncios** de subastas holandesas / *tender offers* en **`8-K` y `SC TO-C`** antes de que se publique el `SC TO-I`.
- Detecta **nuevos filings *odd-lot*** al momento, avisa por Telegram/Discord y sincroniza la web si aparece uno nuevo.
- Vigila los **precios en vivo** de las ofertas abiertas y te avisa cuando alguna cae **por debajo del precio mínimo del rango** (≥ 1% de margen garantizado en el suelo) o sufre una nueva caída adicional (≥ 3%).

> **Integración con IA externa:** Consulta [`AI_ANALYZER_GUIDE.md`](AI_ANALYZER_GUIDE.md) para ver el flujo completo de `docs/data/pending_ai.json` y `docs/data/ai_overrides.json` que permite a una IA externa analizar cada oferta nueva y enriquecer la web sin que el GitHub Action sobrescriba los cambios.

## Tests

```powershell
.\.venv\Scripts\pytest.exe
```
