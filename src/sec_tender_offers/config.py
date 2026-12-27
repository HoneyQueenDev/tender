"""Configuration, form presets, and SEC identity helpers for edgartools."""

from __future__ import annotations

import os
from pathlib import Path

DEFAULT_START_YEAR = 2000  # Schedule TO (SC TO-I / SC TO-T) took effect in Jan 2000.
DEFAULT_OUTPUT_DIR = Path("downloads")

FORM_PRESETS: dict[str, dict[str, object]] = {
    "sc-to-i": {
        "description": "Issuer Tender Offer Statement (SC TO-I)",
        "forms": ("SC TO-I",),
    },
    "sc-to-i-all": {
        "description": "Issuer Tender Offer Statement y enmiendas (SC TO-I, SC TO-I/A)",
        "forms": ("SC TO-I", "SC TO-I/A"),
    },
    "sc-to-t": {
        "description": "Third-Party Tender Offer Statement y enmiendas (SC TO-T, SC TO-T/A)",
        "forms": ("SC TO-T", "SC TO-T/A"),
    },
    "sc-to": {
        "description": "Todos los Schedule TO (SC TO-I, SC TO-T, SC TO-C y enmiendas)",
        "forms": ("SC TO-I", "SC TO-I/A", "SC TO-T", "SC TO-T/A", "SC TO-C"),
    },
    "all-tender-offers": {
        "description": (
            "Todos los formularios de Tender Offers en EDGAR "
            "(SC TO-I/T/C, SC 14D9, SC 13E4/F, SC 14D1F, CB y enmiendas)"
        ),
        "forms": (
            "SC TO-I",
            "SC TO-I/A",
            "SC TO-T",
            "SC TO-T/A",
            "SC TO-C",
            "SC 14D9",
            "SC 14D9/A",
            "SC 14D9C",
            "SC 13E4",
            "SC 13E4/A",
            "SC 13E4F",
            "SC 13E4F/A",
            "SC 14D1F",
            "SC 14D1F/A",
            "CB",
            "CB/A",
        ),
    },
}

DEFAULT_PRESET = "sc-to-i"


def load_dotenv(dotenv_path: Path | None = None) -> None:
    """Load key=value pairs from .env into os.environ without overwriting existing vars."""
    candidates: list[Path] = []
    if dotenv_path is not None:
        candidates.append(dotenv_path)
    else:
        candidates.append(Path.cwd() / ".env")
        project_root = Path(__file__).resolve().parents[2]
        if project_root != Path.cwd():
            candidates.append(project_root / ".env")

    for path in candidates:
        if not path.is_file():
            continue
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
                value = value[1:-1]
            if key and key not in os.environ:
                os.environ[key] = value
        break


def resolve_identity(cli_identity: str | None) -> str:
    """Resolve and validate the SEC EDGAR identity string for edgartools."""
    load_dotenv()
    identity = (
        cli_identity
        or os.environ.get("EDGAR_IDENTITY", "")
        or os.environ.get("SEC_USER_AGENT", "")
    ).strip()
    if not identity:
        raise ValueError(
            "SEC EDGAR exige una identidad con nombre y correo electronico.\n"
            'Pasa --identity "TuNombre tu.email@dominio.com" o define EDGAR_IDENTITY en .env.'
        )
    if "@" not in identity:
        raise ValueError(
            f"Identidad invalida ({identity!r}). "
            'SEC EDGAR requiere incluir un correo electronico, ej.: "TuNombre tu.email@dominio.com".'
        )
    return identity


def resolve_forms(
    preset: str | None = None,
    forms: list[str] | None = None,
    include_amendments: bool = False,
) -> tuple[str, ...]:
    """Return normalized tuple of SEC form types to match."""
    selected: list[str] = []
    if forms:
        selected.extend(f.strip().upper() for f in forms if f.strip())
    else:
        chosen_preset = (preset or DEFAULT_PRESET).strip().lower()
        if chosen_preset not in FORM_PRESETS:
            valid = ", ".join(FORM_PRESETS.keys())
            raise ValueError(f"Preset desconocido: {chosen_preset!r}. Opciones validas: {valid}")
        selected.extend(FORM_PRESETS[chosen_preset]["forms"])  # type: ignore[arg-type]

    if include_amendments:
        expanded: list[str] = []
        for form in selected:
            expanded.append(form)
            if not form.endswith("/A") and not form.endswith("-C") and not form.endswith("C"):
                amendment = f"{form}/A"
                if amendment not in expanded:
                    expanded.append(amendment)
        selected = expanded

    return tuple(dict.fromkeys(selected))


def wants_amendments(forms: tuple[str, ...]) -> bool:
    """Return True if any requested form is an amendment (/A)."""
    return any(f.endswith("/A") for f in forms)
