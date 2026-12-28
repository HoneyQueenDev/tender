"""Command-line interface powered by edgartools for SEC EDGAR tender offer filings."""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import sys
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Sequence

from .analyzer import (
    OfferSummary,
    analyze_manifest,
    dispatch_alerts,
    load_pruned_accessions,
    prune_closed_filings,
    write_alert_markdown,
    write_summary_csv,
)
from .config import (
    DEFAULT_OUTPUT_DIR,
    DEFAULT_PRESET,
    DEFAULT_START_YEAR,
    FORM_PRESETS,
    resolve_forms,
    resolve_identity,
)
from .downloader import FilingDownloader
from .efts import ODD_LOT_QUERY
from .intraday import (
    check_open_price_opportunities,
    dispatch_intraday_alerts,
    load_intraday_state,
    save_intraday_state,
    scan_new_intraday_filings,
    scan_preannouncements,
)
from .market import ListedSecurity, fetch_yahoo_prices, load_listed_securities, pick_primary_listing
from .reverse_splits import (
    filter_alertable_reverse_splits,
    scan_reverse_split_roundups,
    write_reverse_splits_json,
)
from .special_situations import (
    collect_special_situation_alerts,
    scan_cvr_mergers,
    scan_insider_buys,
    scan_spinoffs,
    write_json_payload,
)
from .search import (
    filing_accession,
    filing_cik_str,
    filing_date_str,
    filing_to_dict,
    search_filings,
)
from .web import (
    DEFAULT_SITE_DIR,
    build_static_site,
    sync_preannouncements_into_offers_json,
    upsert_preannouncements_json,
    write_reverse_splits_site_assets,
)


def _parse_iso_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"Fecha invalida {value!r}; usa el formato YYYY-MM-DD (ej. 2024-01-01)."
        ) from exc


def _resolve_date_range(args: argparse.Namespace) -> tuple[date, date]:
    today = datetime.now(timezone.utc).date()
    if getattr(args, "days", None) and not args.start_date and not args.start_year:
        return today - timedelta(days=int(args.days)), today

    if args.start_date:
        start_d = args.start_date
    elif args.start_year:
        start_d = date(args.start_year, 1, 1)
    else:
        start_d = date(DEFAULT_START_YEAR, 1, 1)

    if args.end_date:
        end_d = args.end_date
    elif args.end_year:
        end_d = date(args.end_year, 12, 31)
    else:
        end_d = today

    return start_d, end_d


def _add_common_filter_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--preset",
        choices=list(FORM_PRESETS.keys()),
        default=DEFAULT_PRESET,
        help=(
            f"Grupo predefinido de formularios (por defecto: {DEFAULT_PRESET}). "
            "Usa el subcomando 'presets' para ver todas las opciones."
        ),
    )
    parser.add_argument(
        "--forms",
        nargs="+",
        help='Lista personalizada de formularios SEC (anula --preset), ej.: --forms "SC TO-I" "SC TO-T".',
    )
    parser.add_argument(
        "--include-amendments",
        action="store_true",
        help="Incluye automaticamente las enmiendas (/A) de los formularios seleccionados.",
    )
    parser.add_argument(
        "--start-year",
        type=int,
        help=f"Ano inicial (por defecto: {DEFAULT_START_YEAR}).",
    )
    parser.add_argument(
        "--end-year",
        type=int,
        help="Ano final (por defecto: ano actual).",
    )
    parser.add_argument(
        "--start-date",
        type=_parse_iso_date,
        help="Fecha inicial exacta YYYY-MM-DD (tiene prioridad sobre --start-year).",
    )
    parser.add_argument(
        "--end-date",
        type=_parse_iso_date,
        help="Fecha final exacta YYYY-MM-DD (tiene prioridad sobre --end-year).",
    )
    parser.add_argument(
        "--ticker",
        nargs="+",
        help="Filtra por uno o mas tickers (ej.: --ticker AAPL MSFT).",
    )
    parser.add_argument(
        "--cik",
        nargs="+",
        help="Filtra por uno o mas CIKs (ej.: --cik 0000320193).",
    )
    parser.add_argument(
        "--company",
        help="Filtra por texto en el nombre de la empresa (sin distinguir mayusculas).",
    )
    parser.add_argument(
        "-q",
        "--query",
        help='Busqueda de texto completo en SEC EFTS dentro del contenido del filing (ej.: --query \'"odd lot"\').',
    )
    parser.add_argument(
        "--odd-lot",
        action="store_true",
        help='Atajo para filtrar Tender Offers que mencionen clausula odd-lot ("odd lot" / "odd-lot").',
    )
    parser.add_argument(
        "--no-followups",
        action="store_true",
        help="Con --odd-lot/--query, no descarga enmiendas posteriores de cierre que no repitan el texto.",
    )
    parser.add_argument(
        "--listed-only",
        action="store_true",
        help="Filtra solo empresas cotizadas en bolsa (NYSE, Nasdaq, etc.), excluyendo fondos no cotizados.",
    )
    parser.add_argument(
        "--exchange",
        nargs="+",
        help="Filtra por bolsa(s) especifica(s), ej.: --exchange NYSE Nasdaq (implica --listed-only).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        help="Limita el numero maximo de filings devueltos/descargados.",
    )
    parser.add_argument(
        "--oldest-first",
        action="store_true",
        help="Ordena resultados del mas antiguo al mas reciente (por defecto: mas reciente primero).",
    )
    parser.add_argument(
        "--identity",
        "--user-agent",
        dest="identity",
        help='Identidad requerida por SEC EDGAR / edgartools (ej.: "TuNombre tu.email@dominio.com"). '
        "Tambien puede definirse en EDGAR_IDENTITY o SEC_USER_AGENT en .env.",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Muestra logs detallados (nivel DEBUG).",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sec-tender-offers",
        description=(
            "Busca y descarga ficheros de Tender Offers en SEC EDGAR usando edgartools "
            "(SC TO-I por defecto, mas todos los formularios de tender offers)."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # presets
    subparsers.add_parser(
        "presets",
        help="Muestra los presets disponibles de formularios de Tender Offers.",
    )

    # search
    search_parser = subparsers.add_parser(
        "search",
        help="Busca filings de Tender Offers en SEC EDGAR sin descargar los ficheros.",
    )
    _add_common_filter_args(search_parser)
    search_parser.add_argument(
        "--export",
        type=Path,
        help="Exporta los resultados de la busqueda a un fichero .csv o .json.",
    )
    search_parser.add_argument(
        "--show",
        type=int,
        default=25,
        help="Numero de filings a mostrar por consola (por defecto: 25; usa 0 para no listar filas).",
    )

    # download
    dl_parser = subparsers.add_parser(
        "download",
        help="Busca y descarga todos los ficheros originales (HTML, PDF, XBRL, TXT, etc.) de cada filing.",
    )
    _add_common_filter_args(dl_parser)
    dl_parser.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"Carpeta raiz de descarga (por defecto: {DEFAULT_OUTPUT_DIR}).",
    )
    dl_parser.add_argument(
        "--extensions",
        nargs="+",
        help="Filtra por extensiones especificas (ej.: --extensions .htm .pdf .xml .txt).",
    )
    dl_parser.add_argument(
        "--include-full-txt",
        action="store_true",
        help="Guarda ademas el fichero SGML completo de la presentacion (<accession>.txt).",
    )
    dl_parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Vuelve a descargar ficheros aunque ya existan localmente.",
    )
    dl_parser.add_argument(
        "--summarize",
        action="store_true",
        help="Genera automaticamente ofertas_resumen.csv y alerta_tender_offers.md tras descargar.",
    )
    dl_parser.add_argument(
        "--no-prices",
        action="store_true",
        help="No consulta precios de Yahoo Finance al generar el resumen.",
    )
    dl_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Solo busca y muestra cuantos filings se descargarian, sin bajar archivos.",
    )

    # analyze
    an_parser = subparsers.add_parser(
        "analyze",
        help="Analiza una carpeta ya descargada (con manifest.csv) y genera ofertas_resumen.csv.",
    )
    an_parser.add_argument(
        "target_dir",
        type=Path,
        nargs="?",
        default=DEFAULT_OUTPUT_DIR,
        help="Carpeta que contiene manifest.csv (por defecto: downloads).",
    )
    an_parser.add_argument(
        "--all-entities",
        action="store_true",
        help="Incluye tambien fondos/REITs no cotizados en bolsa (por defecto: solo cotizadas).",
    )
    an_parser.add_argument(
        "--exchange",
        nargs="+",
        help="Filtra por bolsa(s), ej.: --exchange NYSE Nasdaq.",
    )
    an_parser.add_argument(
        "--no-prices",
        action="store_true",
        help="Omite la consulta de precios en Yahoo Finance.",
    )
    an_parser.add_argument(
        "--identity",
        "--user-agent",
        dest="identity",
        help="Identidad SEC EDGAR (opcional si esta en .env).",
    )
    an_parser.add_argument("-v", "--verbose", action="store_true", help="Logs detallados.")

    # watch
    watch_parser = subparsers.add_parser(
        "watch",
        help=(
            "Modo vigilancia diaria: descarga nuevos odd-lot cotizados de los ultimos N dias, "
            "actualiza ofertas_resumen.csv y avisa de ofertas abiertas o proximas a vencer."
        ),
    )
    _add_common_filter_args(watch_parser)
    watch_parser.set_defaults(preset="sc-to", odd_lot=True, listed_only=True)
    watch_parser.add_argument(
        "--days",
        type=int,
        default=14,
        help="Ventana de dias hacia atras a vigilar (por defecto: 14).",
    )
    watch_parser.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR / "watch_odd_lot",
        help="Carpeta destino para vigilancia (por defecto: downloads/watch_odd_lot).",
    )
    watch_parser.add_argument(
        "--no-prices",
        action="store_true",
        help="No consulta precios de Yahoo Finance.",
    )
    watch_parser.add_argument(
        "--webhook-url",
        help="URL de webhook (Discord/Slack) para enviar alertas cuando haya ofertas nuevas o proximas a vencer.",
    )
    watch_parser.add_argument(
        "--telegram-token",
        help="Token del bot de Telegram (o variable de entorno TELEGRAM_BOT_TOKEN).",
    )
    watch_parser.add_argument(
        "--telegram-chat-id",
        help="Chat ID de Telegram destino (o variable de entorno TELEGRAM_CHAT_ID).",
    )
    watch_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Solo muestra cuantos filings nuevos se descargarian sin bajar archivos.",
    )
    watch_parser.add_argument(
        "--site-dir",
        type=Path,
        help="Si se indica (ej. docs), regenera automaticamente la web de GitHub Pages tras actualizar.",
    )
    watch_parser.add_argument(
        "--prune-closed",
        action="store_true",
        help="Borra los ficheros descargados de ofertas ya cerradas tras archivar su resumen.",
    )

    # build-site
    site_parser = subparsers.add_parser(
        "build-site",
        help="Genera la web estatica de GitHub Pages (docs/) a partir de ofertas_resumen.csv.",
    )
    site_parser.add_argument(
        "target_dir",
        type=Path,
        nargs="?",
        default=DEFAULT_OUTPUT_DIR,
        help="Carpeta que contiene ofertas_resumen.csv (o ruta directa al .csv).",
    )
    site_parser.add_argument(
        "--site-dir",
        type=Path,
        default=DEFAULT_SITE_DIR,
        help=f"Carpeta destino de GitHub Pages (por defecto: {DEFAULT_SITE_DIR}).",
    )

    # intraday
    intra_parser = subparsers.add_parser(
        "intraday",
        help=(
            "Radar rapido intradia: detecta pre-anuncios 8-K/SC TO-C, nuevos filings odd-lot "
            "y alertas de caida de precio por debajo del minimo en ofertas abiertas."
        ),
    )
    intra_parser.add_argument(
        "--days",
        type=int,
        default=3,
        help="Ventana de dias hacia atras para pre-anuncios 8-K/SC TO-C (por defecto: 3).",
    )
    intra_parser.add_argument(
        "--exchange",
        nargs="+",
        help="Filtra por bolsa(s), ej.: --exchange NYSE Nasdaq.",
    )
    intra_parser.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR / "watch_odd_lot",
        help="Carpeta con manifest.csv, ofertas_resumen.csv y estado intradia.",
    )
    intra_parser.add_argument(
        "--site-dir",
        type=Path,
        help="Carpeta de GitHub Pages (ej. docs) para leer ai_overrides.json / offers.json y reconstruir si hay nuevos filings.",
    )
    intra_parser.add_argument(
        "--min-floor-pct",
        type=float,
        default=1.0,
        help="Margen minimo garantizado (%%) por debajo del suelo de la oferta para avisar (por defecto: 1.0).",
    )
    intra_parser.add_argument(
        "--dip-step-pct",
        type=float,
        default=3.0,
        help="Caida adicional (%%) necesaria para volver a avisar de la misma oferta (por defecto: 3.0).",
    )
    intra_parser.add_argument(
        "--sync-on-new",
        action="store_true",
        help="Si aparece un nuevo filing SC TO-I/T odd-lot intradia, descarga y actualiza docs/ automaticamente.",
    )
    intra_parser.add_argument(
        "--no-prices",
        action="store_true",
        help="Omite la comprobacion de precios en vivo en Yahoo Finance.",
    )
    intra_parser.add_argument(
        "--min-rs-profit",
        type=float,
        default=5.0,
        help="Beneficio bruto minimo estimado ($) para alertar de un Reverse Split Round-Up (default: 5.0).",
    )
    intra_parser.add_argument(
        "--no-reverse-splits",
        action="store_true",
        help="Desactiva el radar intradia de Reverse Splits Round-Up (8-K).",
    )
    intra_parser.add_argument(
        "--webhook-url",
        help="URL de webhook (o variable de entorno TENDER_WEBHOOK_URL).",
    )
    intra_parser.add_argument(
        "--telegram-token",
        help="Token del bot de Telegram (o variable de entorno TELEGRAM_BOT_TOKEN).",
    )
    intra_parser.add_argument(
        "--telegram-chat-id",
        help="Chat ID de Telegram (o variable de entorno TELEGRAM_CHAT_ID).",
    )
    intra_parser.add_argument(
        "--identity",
        "--user-agent",
        dest="identity",
        help="Identidad SEC EDGAR (opcional si esta en .env).",
    )
    intra_parser.add_argument("-v", "--verbose", action="store_true", help="Logs detallados.")

    # Subcommand: reverse-splits (scan & update Reverse Split Round-Up 8-K page)
    rs_parser = subparsers.add_parser(
        "reverse-splits",
        help="Escanea 8-K de Reverse Splits con redondeo al alza y actualiza docs/reverse-splits.html.",
    )
    rs_parser.add_argument(
        "--days",
        type=int,
        default=14,
        help="Ventana en dias hacia atras si no se indica --start-date (default: 14).",
    )
    rs_parser.add_argument(
        "--start-date",
        type=_parse_iso_date,
        help="Fecha inicial YYYY-MM-DD (ej. 2026-01-01 para backfill anual).",
    )
    rs_parser.add_argument(
        "--end-date",
        type=_parse_iso_date,
        help="Fecha final YYYY-MM-DD (por defecto hoy).",
    )
    rs_parser.add_argument(
        "--exchange",
        nargs="+",
        default=["NYSE", "Nasdaq"],
        help="Bolsas permitidas (default: NYSE Nasdaq).",
    )
    rs_parser.add_argument(
        "--site-dir",
        type=Path,
        default=DEFAULT_SITE_DIR,
        help=f"Carpeta de GitHub Pages (default: {DEFAULT_SITE_DIR}).",
    )
    rs_parser.add_argument(
        "--no-sec-parse",
        action="store_true",
        help="Omite la lectura del HTML del 8-K (solo precios Yahoo Finance).",
    )
    rs_parser.add_argument(
        "--identity",
        "--user-agent",
        dest="identity",
        help="Identidad SEC EDGAR (opcional si esta en .env).",
    )
    rs_parser.add_argument("-v", "--verbose", action="store_true", help="Logs detallados.")

    # Subcommand: special-situations (CVR OPAs, CEO/CFO Form 4 30d, Spin-offs Day +7)
    ss_parser = subparsers.add_parser(
        "special-situations",
        help="Escanea OPAs+CVR, Compras CEO/CFO (30d) y Spin-offs (Dia+7) y actualiza sus 3 paginas web.",
    )
    ss_parser.add_argument(
        "--days",
        type=int,
        default=14,
        help="Ventana en dias hacia atras si no se indica --start-date (default: 14).",
    )
    ss_parser.add_argument(
        "--start-date",
        type=_parse_iso_date,
        help="Fecha inicial YYYY-MM-DD (ej. 2024-01-01 para backfill de 3 anos).",
    )
    ss_parser.add_argument(
        "--end-date",
        type=_parse_iso_date,
        help="Fecha final YYYY-MM-DD (por defecto hoy).",
    )
    ss_parser.add_argument(
        "--exchange",
        nargs="+",
        default=["NYSE", "Nasdaq"],
        help="Bolsas permitidas (default: NYSE Nasdaq).",
    )
    ss_parser.add_argument(
        "--site-dir",
        type=Path,
        default=DEFAULT_SITE_DIR,
        help=f"Carpeta de GitHub Pages (default: {DEFAULT_SITE_DIR}).",
    )
    ss_parser.add_argument(
        "--no-sec-parse",
        action="store_true",
        help="Omite la lectura del HTML de OPAs+CVR en SEC EDGAR.",
    )
    ss_parser.add_argument(
        "--identity",
        "--user-agent",
        dest="identity",
        help="Identidad SEC EDGAR (opcional si esta en .env).",
    )
    ss_parser.add_argument("-v", "--verbose", action="store_true", help="Logs detallados.")

    return parser


def _resolve_listed_map(
    identity: str,
    exchanges: list[str] | None,
) -> dict[str, ListedSecurity]:
    allowed_ex = {e.strip().upper() for e in exchanges if e.strip()} if exchanges else None
    cik_map = load_listed_securities(identity=identity)
    result: dict[str, ListedSecurity] = {}
    for cik, listings in cik_map.items():
        primary = pick_primary_listing(listings, allowed_exchanges=allowed_ex)
        if primary is not None:
            result[cik] = primary
    return result


def _resolve_allowed_ciks(
    identity: str,
    listed_only: bool,
    exchanges: list[str] | None,
) -> set[str] | None:
    if not listed_only and not exchanges:
        return None
    allowed_ex = {e.strip().upper() for e in exchanges if e.strip()} if exchanges else None
    cik_map = load_listed_securities(identity=identity)
    allowed: set[str] = set()
    for cik, listings in cik_map.items():
        if pick_primary_listing(listings, allowed_exchanges=allowed_ex) is not None:
            allowed.add(cik)
    return allowed


def _export_filings(filings: list[Any], export_path: Path) -> None:
    export_path.parent.mkdir(parents=True, exist_ok=True)
    suffix = export_path.suffix.lower()
    rows = [filing_to_dict(f) for f in filings]
    if suffix == ".json":
        export_path.write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
    else:
        fieldnames = [
            "date_filed",
            "form_type",
            "cik",
            "company_name",
            "accession_number",
            "homepage_url",
            "filing_url",
        ]
        with export_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)


def _format_bytes(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{num_bytes} B"


def _print_search_summary(filings: list[Any], show: int) -> None:
    print(f"\nTotal de filings encontrados: {len(filings)}")
    if not filings:
        return

    by_form = Counter(str(getattr(f, "form", "")) for f in filings)
    print("Desglose por formulario:")
    for form_type, count in by_form.most_common():
        print(f"  - {form_type:<12} {count}")

    if show > 0:
        preview = filings[:show]
        print(f"\nMostrando {len(preview)} de {len(filings)} filings:")
        print(f"{'Fecha':<12} {'Formulario':<12} {'CIK':<12} {'Accession':<22} {'Empresa'}")
        print("-" * 92)
        for f in preview:
            print(
                f"{filing_date_str(f):<12} {str(getattr(f, 'form', '')):<12} "
                f"{filing_cik_str(f):<12} {filing_accession(f):<22} "
                f"{getattr(f, 'company', '')}"
            )


def _print_offer_summaries(summaries: list[OfferSummary]) -> None:
    if not summaries:
        print("\nNo se encontraron ofertas cotizadas para resumir.")
        return

    open_offers = [s for s in summaries if s.status == "OPEN"]
    print(f"\nResumen de ofertas ({len(summaries)} empresas | {len(open_offers)} ABIERTAS):")
    print(
        f"{'Estado':<7} {'Ticker':<7} {'Bolsa':<7} {'Expira':<11} "
        f"{'Oferta':<16} {'Final':<8} {'99 acc. $':<18} {'Odd-Lot'}"
    )
    print("-" * 96)
    for s in summaries[:35]:
        offer_disp = (
            f"${s.offer_price_min}-${s.offer_price_max}"
            if s.offer_price_min is not None
            and s.offer_price_max is not None
            and s.offer_price_min != s.offer_price_max
            else (f"${s.offer_price_min}" if s.offer_price_min is not None else s.offer_type[:15])
        )
        final_disp = f"${s.final_repurchase_price}" if s.final_repurchase_price is not None else "-"
        if s.profit_99_min is not None and s.profit_99_max is not None:
            prof_disp = (
                f"${s.profit_99_min:+.0f}..${s.profit_99_max:+.0f}"
                if s.profit_99_min != s.profit_99_max
                else f"${s.profit_99_min:+.2f}"
            )
        else:
            prof_disp = "-"
        print(
            f"{s.status:<7} {s.ticker or '-':<7} {s.exchange:<7} {s.expiration_date or '-':<11} "
            f"{offer_disp:<16} {final_disp:<8} {prof_disp:<18} {s.odd_lot_priority}"
        )


def _run_analysis_and_reports(
    output_dir: Path,
    identity: str,
    listed_only: bool = True,
    allowed_exchanges: set[str] | None = None,
    fetch_prices: bool = True,
) -> list[OfferSummary]:
    manifest_path = output_dir / "manifest.csv"
    summaries = analyze_manifest(
        manifest_path=manifest_path,
        identity=identity,
        listed_only=listed_only,
        allowed_exchanges=allowed_exchanges,
        fetch_prices=fetch_prices,
    )
    csv_path = output_dir / "ofertas_resumen.csv"
    md_path = output_dir / "alerta_tender_offers.md"
    write_summary_csv(summaries, csv_path)
    write_alert_markdown(summaries, md_path)
    _print_offer_summaries(summaries)
    print(f"\nResumen CSV:    {csv_path.resolve()}")
    print(f"Alerta Markdown:{md_path.resolve()}")
    return summaries


def _handle_presets() -> int:
    print("Presets disponibles para --preset:\n")
    for name, meta in FORM_PRESETS.items():
        forms = ", ".join(meta["forms"])  # type: ignore[arg-type]
        print(f"  {name:<18} {meta['description']}")
        print(f"  {'':<18} Formularios: {forms}\n")
    return 0


def _handle_analyze(args: argparse.Namespace) -> int:
    identity = resolve_identity(args.identity)
    allowed_ex = {e.strip().upper() for e in args.exchange if e.strip()} if args.exchange else None
    _run_analysis_and_reports(
        output_dir=args.target_dir,
        identity=identity,
        listed_only=not args.all_entities,
        allowed_exchanges=allowed_ex,
        fetch_prices=not args.no_prices,
    )
    return 0


def _handle_build_site(args: argparse.Namespace) -> int:
    target = args.target_dir
    csv_path = target if target.is_file() else target / "ofertas_resumen.csv"
    site_dir = build_static_site(summary_csv_path=csv_path, site_dir=args.site_dir)
    print(f"Web de GitHub Pages generada en: {site_dir.resolve()}")
    print(f"Abre: {(site_dir / 'index.html').resolve()}")
    return 0


def _handle_reverse_splits(args: argparse.Namespace) -> int:
    identity = resolve_identity(args.identity)
    listed_by_cik = _resolve_listed_map(identity=identity, exchanges=args.exchange)
    today = datetime.now(timezone.utc).date()
    end_date = args.end_date or today
    start_date = args.start_date or (end_date - timedelta(days=max(1, args.days)))

    site_dir: Path = args.site_dir
    rs_json_path = site_dir / "data" / "reverse_splits.json"
    payload, brand_new = scan_reverse_split_roundups(
        identity=identity,
        listed_by_cik=listed_by_cik,
        start_date=start_date,
        end_date=end_date,
        existing_path=rs_json_path,
        parse_sec_details=not args.no_sec_parse,
        today=today,
    )
    write_reverse_splits_site_assets(site_dir)
    write_reverse_splits_json(payload, rs_json_path)
    print(
        f"Reverse Splits Round-Up: {payload['count']} eventos totales "
        f"({payload['upcoming_count']} proximos, {payload['executed_count']} ejecutados, "
        f"{len(brand_new)} nuevos)."
    )
    print(f"Datos escritos en: {rs_json_path.resolve()}")
    return 0


def _handle_special_situations(args: argparse.Namespace) -> int:
    identity = resolve_identity(args.identity)
    listed_by_cik = _resolve_listed_map(identity=identity, exchanges=args.exchange)
    today = datetime.now(timezone.utc).date()
    end_date = args.end_date or today
    start_date = args.start_date or (end_date - timedelta(days=max(1, args.days)))
    site_dir: Path = args.site_dir
    data_dir = site_dir / "data"

    cvr_path = data_dir / "cvr_mergers.json"
    ins_path = data_dir / "insider_buys.json"
    sp_path = data_dir / "spinoffs.json"

    cvr_payload, cvr_new = scan_cvr_mergers(
        identity=identity,
        listed_by_cik=listed_by_cik,
        start_date=start_date,
        end_date=end_date,
        existing_path=cvr_path,
        parse_sec_details=not args.no_sec_parse,
        today=today,
    )
    ins_payload, ins_new = scan_insider_buys(
        identity=identity,
        listed_by_cik=listed_by_cik,
        start_date=start_date,
        end_date=end_date,
        existing_path=ins_path,
        today=today,
    )
    sp_payload, sp_new = scan_spinoffs(
        identity=identity,
        listed_by_cik=listed_by_cik,
        start_date=start_date,
        end_date=end_date,
        existing_path=sp_path,
        today=today,
    )

    write_reverse_splits_site_assets(site_dir)
    write_json_payload(cvr_payload, cvr_path)
    write_json_payload(ins_payload, ins_path)
    write_json_payload(sp_payload, sp_path)

    print(
        f"OPAs + CVR:     {cvr_payload['count']} total "
        f"({cvr_payload['active_count']} activas, {len(cvr_new)} nuevas) -> {cvr_path}"
    )
    print(
        f"Insiders 30d:   {ins_payload['count']} total "
        f"({ins_payload['active_count']} activas, {len(ins_new)} nuevas) -> {ins_path}"
    )
    print(
        f"Spin-offs +7d:  {sp_payload['count']} total "
        f"({sp_payload['active_count']} activos, {len(sp_new)} nuevos) -> {sp_path}"
    )
    return 0


def _handle_intraday(args: argparse.Namespace) -> int:
    identity = resolve_identity(args.identity)
    listed_by_cik = _resolve_listed_map(identity=identity, exchanges=args.exchange)
    output_dir: Path = args.output_dir
    state_path = output_dir / "intraday_state.json"
    state = load_intraday_state(state_path)

    seen_pre = set(state.get("seen_preannouncements") or [])  # type: ignore[arg-type]
    seen_fil = set(state.get("seen_filings") or [])  # type: ignore[arg-type]
    seen_rs = set(state.get("seen_reverse_splits") or [])  # type: ignore[arg-type]
    seen_ss = set(state.get("seen_special_situations") or [])  # type: ignore[arg-type]
    price_state = dict(state.get("price_alerts") or {})  # type: ignore[arg-type]

    new_filings, next_seen_fil = scan_new_intraday_filings(
        identity=identity,
        listed_by_cik=listed_by_cik,
        days=min(max(1, args.days), 5),
        seen_accessions=seen_fil,
        manifest_path=output_dir / "manifest.csv",
    )
    preannouncements, next_seen_pre = scan_preannouncements(
        identity=identity,
        listed_by_cik=listed_by_cik,
        days=args.days,
        seen_accessions=seen_pre,
    )

    if preannouncements and args.site_dir:
        draft_items: list[dict[str, object]] = []
        for p in preannouncements:
            live_px = None
            if not args.no_prices and p.ticker:
                _, live_px = fetch_yahoo_prices(p.ticker)
            draft_items.append(
                {
                    "offer_key": f"{p.ticker}_{p.filing_date}" if p.ticker else f"{p.cik}_{p.filing_date}",
                    "company_name": p.company_name,
                    "ticker": p.ticker,
                    "exchange": p.exchange,
                    "cik": p.cik,
                    "filing_date": p.filing_date,
                    "form": p.form,
                    "accession_number": p.accession_number,
                    "market_price_current": live_px,
                    "sec_url": p.edgar_url,
                }
            )
        pre_path = args.site_dir / "data" / "preannouncements.json"
        if upsert_preannouncements_json(pre_path, draft_items):
            sync_preannouncements_into_offers_json(args.site_dir)

    rs_alerts = []
    next_seen_rs = seen_rs
    if not getattr(args, "no_reverse_splits", False):
        today = datetime.now(timezone.utc).date()
        site_dir: Path | None = args.site_dir
        rs_json_path = (site_dir / "data" / "reverse_splits.json") if site_dir else None
        prev_executed = 0
        if rs_json_path and rs_json_path.is_file():
            try:
                prev_executed = int(json.loads(rs_json_path.read_text(encoding="utf-8")).get("executed_count", 0))
            except Exception:
                prev_executed = 0
        rs_payload, rs_brand_new = scan_reverse_split_roundups(
            identity=identity,
            listed_by_cik=listed_by_cik,
            start_date=today - timedelta(days=max(1, args.days)),
            end_date=today,
            existing_path=rs_json_path,
            parse_sec_details=True,
            today=today,
        )
        rs_alerts, next_seen_rs = filter_alertable_reverse_splits(
            events=rs_payload.get("events", []),  # type: ignore[arg-type]
            seen_accessions=seen_rs,
            min_profit_usd=float(getattr(args, "min_rs_profit", 5.0)),
        )
        # Only write docs/data/reverse_splits.json intraday if something materially changed
        if site_dir and rs_json_path and (rs_brand_new or int(rs_payload.get("executed_count", 0)) != prev_executed):
            write_reverse_splits_site_assets(site_dir)
            write_reverse_splits_json(rs_payload, rs_json_path)

    ss_alerts = []
    next_seen_ss = seen_ss
    if not getattr(args, "no_reverse_splits", False):
        today = datetime.now(timezone.utc).date()
        site_dir = args.site_dir
        cvr_path = (site_dir / "data" / "cvr_mergers.json") if site_dir else None
        ins_path = (site_dir / "data" / "insider_buys.json") if site_dir else None
        sp_path = (site_dir / "data" / "spinoffs.json") if site_dir else None
        win_start = today - timedelta(days=max(1, args.days))

        cvr_payload, cvr_new = scan_cvr_mergers(
            identity, listed_by_cik, win_start, today, existing_path=cvr_path, parse_sec_details=True, today=today
        )
        ins_payload, ins_new = scan_insider_buys(
            identity, listed_by_cik, win_start, today, existing_path=ins_path, today=today
        )
        sp_payload, sp_new = scan_spinoffs(
            identity, listed_by_cik, win_start, today, existing_path=sp_path, today=today
        )
        ss_alerts, next_seen_ss = collect_special_situation_alerts(
            cvr_events=cvr_payload.get("events", []),  # type: ignore[arg-type]
            insider_events=ins_payload.get("events", []),  # type: ignore[arg-type]
            spinoff_events=sp_payload.get("events", []),  # type: ignore[arg-type]
            seen_accessions=seen_ss,
        )
        if site_dir and (cvr_new or ins_new or sp_new):
            write_reverse_splits_site_assets(site_dir)
            if cvr_new and cvr_path:
                write_json_payload(cvr_payload, cvr_path)
            if ins_new and ins_path:
                write_json_payload(ins_payload, ins_path)
            if sp_new and sp_path:
                write_json_payload(sp_payload, sp_path)

    opportunities = []
    next_price_state = price_state
    if not args.no_prices:
        site_dir = args.site_dir
        offers_json = (site_dir / "data" / "offers.json") if site_dir else None
        overrides_json = (site_dir / "data" / "ai_overrides.json") if site_dir else None
        opportunities, next_price_state = check_open_price_opportunities(
            summary_csv_path=output_dir / "ofertas_resumen.csv",
            offers_json_path=offers_json,
            overrides_path=overrides_json,
            price_state=price_state,  # type: ignore[arg-type]
            min_floor_pct=args.min_floor_pct,
            dip_step_pct=args.dip_step_pct,
        )

    print(
        f"Radar intradia: {len(new_filings)} nuevos filings odd-lot | "
        f"{len(preannouncements)} pre-anuncios 8-K/SC TO-C | "
        f"{len(rs_alerts)} reverse splits round-up | "
        f"{len(ss_alerts)} situaciones especiales | "
        f"{len(opportunities)} oportunidades de precio."
    )
    for f in new_filings:
        print(f"  [NUEVO] {f.ticker} ({f.exchange}) {f.form} {f.filing_date} - {f.company_name}")
    for p in preannouncements:
        print(f"  [PRE]   {p.ticker} ({p.exchange}) {p.form} {p.filing_date} - {p.company_name}")
    for rs in rs_alerts:
        print(
            f"  [RS]    {rs.ticker} ({rs.exchange}) {rs.ratio_display} ({rs.rounding_level}) "
            f"est. +${rs.est_profit_gross:.2f} bruto / +${rs.est_profit_ibkr:.2f} IBKR"
        )
    for ss in ss_alerts:
        print(f"  [{ss.strategy}] {ss.ticker} ({ss.exchange}) {ss.headline} | {ss.detail}")
    for o in opportunities:
        print(
            f"  [PRECIO] {o.ticker}: ${o.live_price:.2f} vs ${o.offer_price_min:.2f}-${o.offer_price_max:.2f} "
            f"(suelo +${o.floor_profit_99:.2f} / {o.floor_return_pct:+.1f}%)"
        )

    webhook_url = getattr(args, "webhook_url", None) or os.getenv("TENDER_WEBHOOK_URL")
    telegram_token = getattr(args, "telegram_token", None) or os.getenv("TELEGRAM_BOT_TOKEN")
    telegram_chat_id = getattr(args, "telegram_chat_id", None) or os.getenv("TELEGRAM_CHAT_ID")
    sent = dispatch_intraday_alerts(
        new_filings=new_filings,
        preannouncements=preannouncements,
        opportunities=opportunities,
        reverse_splits=rs_alerts,
        special_situations=ss_alerts,
        webhook_url=webhook_url,
        telegram_token=telegram_token,
        telegram_chat_id=telegram_chat_id,
    )
    if sent:
        print(f"Alertas intradia enviadas: {', '.join(sent)}.")

    save_intraday_state(
        state_path,
        {
            "seen_preannouncements": sorted(next_seen_pre),
            "seen_filings": sorted(next_seen_fil),
            "seen_reverse_splits": sorted(next_seen_rs),
            "seen_special_situations": sorted(next_seen_ss),
            "price_alerts": next_price_state,
        },
    )

    # Optionally download & rebuild GitHub Pages immediately when a brand-new odd-lot filing lands
    if new_filings and args.sync_on_new:
        print("Nuevo filing odd-lot detectado intradia: sincronizando descargas y web...")
        sync_argv = [
            "watch",
            "--days",
            str(max(3, args.days)),
            "-o",
            str(output_dir),
        ]
        if args.exchange:
            sync_argv.extend(["--exchange", *args.exchange])
        if args.site_dir:
            sync_argv.extend(["--site-dir", str(args.site_dir)])
        if args.identity:
            sync_argv.extend(["--identity", args.identity])
        sync_args = build_parser().parse_args(sync_argv)
        return _run_search_and_maybe_download(sync_args)

    return 0


def _run_search_and_maybe_download(args: argparse.Namespace) -> int:
    forms = resolve_forms(
        preset=args.preset,
        forms=args.forms,
        include_amendments=args.include_amendments,
    )
    start_date, end_date = _resolve_date_range(args)
    identity = resolve_identity(args.identity)
    text_query = args.query or (ODD_LOT_QUERY if args.odd_lot else None)
    allowed_ciks = _resolve_allowed_ciks(
        identity=identity,
        listed_only=bool(args.listed_only),
        exchanges=args.exchange,
    )

    print("Motor:       edgartools" + (" + SEC EFTS" if text_query else ""))
    print(f"Formularios: {', '.join(forms)}")
    print(f"Fechas:      {start_date.isoformat()} -> {end_date.isoformat()}")
    if text_query:
        print(f"Texto EFTS:  {text_query}")
    if allowed_ciks is not None:
        print(f"Filtro bolsa:{len(allowed_ciks)} empresas cotizadas")

    filings = search_filings(
        identity=identity,
        forms=forms,
        start_date=start_date,
        end_date=end_date,
        ciks=args.cik,
        tickers=args.ticker,
        company_query=args.company,
        text_query=text_query,
        allowed_ciks=allowed_ciks,
        include_followups=not getattr(args, "no_followups", False),
        oldest_first=args.oldest_first,
    )

    if args.limit is not None and args.limit >= 0:
        filings = filings[: args.limit]

    if args.command == "search":
        _print_search_summary(filings, show=args.show)
        if args.export:
            _export_filings(filings, args.export)
            print(f"\nResultados exportados a: {args.export.resolve()}")
        return 0

    # download or watch command
    _print_search_summary(filings, show=10 if getattr(args, "dry_run", False) else 0)
    if not filings:
        print("No hay filings que descargar con los filtros indicados.")
        return 0

    if getattr(args, "dry_run", False):
        print(
            f"\n[DRY-RUN] Se descargarian {len(filings)} filings en: "
            f"{args.output_dir.resolve()}"
        )
        return 0

    skip_accs = (
        load_pruned_accessions(args.output_dir)
        if getattr(args, "prune_closed", False) and not getattr(args, "overwrite", False)
        else None
    )
    downloader = FilingDownloader(
        output_dir=args.output_dir,
        extensions=getattr(args, "extensions", None),
        include_full_txt=getattr(args, "include_full_txt", False),
        overwrite=getattr(args, "overwrite", False),
        detect_odd_lot=bool(args.odd_lot),
        skip_accessions=skip_accs,
    )
    summary = downloader.download_all(filings)

    print("\nResumen de descarga:")
    print(f"  Filings procesados:    {summary.filings_total}")
    print(f"  Filings descargados:   {summary.filings_ok}")
    print(f"  Filings ya existentes: {summary.filings_skipped}")
    print(f"  Filings con errores:   {summary.filings_failed}")
    print(f"  Ficheros descargados:  {summary.files_downloaded}")
    print(f"  Ficheros omitidos:     {summary.files_skipped}")
    print(f"  Ficheros fallidos:     {summary.files_failed}")
    print(f"  Volumen descargado:    {_format_bytes(summary.bytes_downloaded)}")
    print(f"  Carpeta destino:       {args.output_dir.resolve()}")
    if summary.results:
        print(f"  Manifiesto CSV:        {(args.output_dir / 'manifest.csv').resolve()}")

    should_summarize = (
        args.command == "watch"
        or getattr(args, "summarize", False)
        or bool(args.listed_only)
        or bool(args.odd_lot)
    )
    if should_summarize and (args.output_dir / "manifest.csv").is_file():
        allowed_ex = (
            {e.strip().upper() for e in args.exchange if e.strip()} if args.exchange else None
        )
        summaries = _run_analysis_and_reports(
            output_dir=args.output_dir,
            identity=identity,
            listed_only=bool(args.listed_only or args.command == "watch"),
            allowed_exchanges=allowed_ex,
            fetch_prices=not getattr(args, "no_prices", False),
        )
        webhook_url = getattr(args, "webhook_url", None) or os.getenv("TENDER_WEBHOOK_URL")
        telegram_token = getattr(args, "telegram_token", None) or os.getenv("TELEGRAM_BOT_TOKEN")
        telegram_chat_id = getattr(args, "telegram_chat_id", None) or os.getenv("TELEGRAM_CHAT_ID")
        sent = dispatch_alerts(
            summaries=summaries,
            webhook_url=webhook_url,
            telegram_token=telegram_token,
            telegram_chat_id=telegram_chat_id,
            state_path=args.output_dir / "alert_state.json",
        )
        if sent:
            print(f"Alertas enviadas: {', '.join(sent)}.")
        site_dir = getattr(args, "site_dir", None)
        if site_dir:
            built = build_static_site(
                summary_csv_path=args.output_dir / "ofertas_resumen.csv",
                site_dir=site_dir,
            )
            print(f"Web de GitHub Pages actualizada en: {built.resolve()}")
        if getattr(args, "prune_closed", False):
            pruned_n, freed_b = prune_closed_filings(
                output_dir=args.output_dir,
                summaries=summaries,
                manifest_path=args.output_dir / "manifest.csv",
            )
            print(
                f"Limpieza de cerradas:  {pruned_n} carpetas borradas "
                f"({_format_bytes(freed_b)} liberados)."
            )

    return 0 if summary.filings_failed == 0 else 2


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    log_level = logging.DEBUG if getattr(args, "verbose", False) else logging.INFO
    logging.basicConfig(
        level=log_level,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )

    try:
        if args.command == "presets":
            return _handle_presets()
        if args.command == "analyze":
            return _handle_analyze(args)
        if args.command == "build-site":
            return _handle_build_site(args)
        if args.command == "reverse-splits":
            return _handle_reverse_splits(args)
        if args.command == "special-situations":
            return _handle_special_situations(args)
        if args.command == "intraday":
            return _handle_intraday(args)
        return _run_search_and_maybe_download(args)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nOperacion cancelada por el usuario.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
