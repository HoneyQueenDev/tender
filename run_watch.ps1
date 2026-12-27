# Script de vigilancia diaria para Programador de Tareas de Windows (o ejecucion manual).
# Revisa los ultimos 14 dias de Tender Offers cotizados en bolsa con clausula odd-lot,
# descarga solo los nuevos y actualiza ofertas_resumen.csv + alerta_tender_offers.md.

$ErrorActionPreference = "Stop"
$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectDir

& ".\.venv\Scripts\python.exe" sec_downloader.py watch `
    --days 14 `
    --exchange NYSE Nasdaq `
    -o ".\downloads\watch_odd_lot"
