"""Descarga una muestra de licitaciones de software (CPV 72*) de la PLACSP.

Fuente: datos abiertos de la Plataforma de Contratación del Sector Público (ATOM/CODICE en ZIP mensuales).
Lo descargado es dato no confiable: solo se parsea con ElementTree, sin DOCTYPE ni entidades, y no se ejecuta nada.
Minimiza datos personales: sin contactos y con el adjudicatario en blanco si parece persona física.

Uso:
    uv run python scripts/fetch_placsp.py --month 202610 --limit 200
    uv run python scripts/fetch_placsp.py --zip data/corpus/public_tenders/raw/<fichero>.zip
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
import zipfile
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import IO, Any
from urllib.parse import urlparse
from xml.etree import ElementTree as ET

import httpx

ROOT = Path(__file__).resolve().parent.parent
CORPUS = ROOT / "data" / "corpus" / "public_tenders"
RAW_DIR = CORPUS / "raw"
SAMPLE_DIR = CORPUS / "sample"

ZIP_URL = "https://contrataciondelsectorpublico.gob.es/sindicacion/sindicacion_643/licitacionesPerfilesContratanteCompleto3_{month}.zip"
# contrataciondelsectorpublico.gob.es es el host actual al que enlazan las páginas oficiales de Hacienda y datos.gob.es.
ALLOWED_HOSTS = ("hacienda.gob.es", "contrataciondelestado.es", "contrataciondelsectorpublico.gob.es", "datos.gob.es")
MAX_DOWNLOAD_BYTES = 300 * 1024 * 1024
MAX_MEMBER_BYTES = 2 * 1024 * 1024 * 1024  # tope por fichero descomprimido (anti zip bomb)
CPV_PREFIX = "72"
USER_AGENT = "estimador-cag-corpus/1.0 (muestra de datos abiertos)"

PROCEDURES = {
    "1": "Abierto",
    "2": "Restringido",
    "3": "Negociado sin publicidad",
    "4": "Negociado con publicidad",
    "5": "Diálogo competitivo",
    "6": "Contrato menor",
    "7": "Derivado de acuerdo marco",
    "8": "Concurso de proyectos",
    "9": "Abierto simplificado",
    "10": "Asociación para la innovación",
    "13": "Licitación con negociación",
    "100": "Normas internas",
    "999": "Otros",
}
STATUSES = {
    "PRE": "Anuncio previo",
    "PUB": "En plazo",
    "EV": "Pendiente de adjudicación",
    "ADJ": "Adjudicada",
    "RES": "Resuelta",
    "ANUL": "Anulada",
}
# Marcadores de persona jurídica o entidad pública en el nombre.
ORG_MARKERS = re.compile(
    r"\b(sl|sa|slu|sll|slp|sau|sc|scp|scoop|coop|cooperativa|ute|aie|sociedad|fundacion|asociacion|ayuntamiento|diputacion|"
    r"consejeria|ministerio|universidad|empresa|grupo|consorcio|mancomunidad|junta|cabildo|instituto|agencia|servicio|"
    r"gobierno|comunidad|corporacion|entidad|colegio|cia|compania|sociedad|ltd|gmbh|inc|spa|bv|ab)\b"
)
DOCTYPE_RE = re.compile(rb"<!\s*(doctype|entity)", re.IGNORECASE)


class UnsafeXMLError(ValueError):
    """El XML declara DOCTYPE o ENTITY: se rechaza sin parsear."""


class _SafeStream:
    """Envuelve un fichero y aborta si aparece DOCTYPE/ENTITY en cualquier trozo (con solape entre trozos)."""

    def __init__(self, fh: IO[bytes]) -> None:
        self._fh = fh
        self._tail = b""

    def read(self, size: int = -1) -> bytes:
        chunk = self._fh.read(size if size and size > 0 else 1 << 20)
        window = self._tail + chunk
        if DOCTYPE_RE.search(window):
            raise UnsafeXMLError("el XML contiene DOCTYPE o ENTITY")
        self._tail = window[-16:]
        return chunk


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _text(el: ET.Element | None) -> str | None:
    if el is None or el.text is None:
        return None
    value = " ".join(el.text.split())
    return value or None


def _find(el: ET.Element, *path: str) -> ET.Element | None:
    """Primer descendiente que sigue la ruta de nombres locales (cada paso busca en toda la subárbol)."""
    cur: ET.Element | None = el
    for name in path:
        if cur is None:
            return None
        cur = next((c for c in cur.iter() if c is not cur and _local(c.tag) == name), None)
    return cur


def _find_all(el: ET.Element, name: str) -> list[ET.Element]:
    return [c for c in el.iter() if _local(c.tag) == name]


def _amount(el: ET.Element | None) -> float | None:
    raw = _text(el)
    if raw is None:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def _normalize(name: str) -> str:
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 ]", "", plain.replace(".", ""))


def looks_like_person(name: str) -> bool:
    """Heurística: sin marcador de entidad ni de empresa, el nombre parece una persona física."""
    return ORG_MARKERS.search(_normalize(name)) is None


def safe_iterparse(fh: IO[bytes]) -> Iterator[ET.Element]:
    """Itera las `entry` de un ATOM sin DOCTYPE/ENTITY, liberando memoria al cerrar cada una."""
    for _, el in ET.iterparse(_SafeStream(fh), events=("end",)):  # type: ignore[arg-type]
        if _local(el.tag) == "entry":
            yield el
            el.clear()


def parse_entry(entry: ET.Element) -> dict[str, Any] | None:
    """Extrae los campos de una `entry`; None si no tiene CPV 72*."""
    folder = _find(entry, "ContractFolderStatus")
    if folder is None:
        return None
    project = _find(folder, "ProcurementProject")
    cpvs: list[str] = []
    if project is not None:
        cpvs = [c for c in (_text(e) for e in _find_all(project, "ItemClassificationCode")) if c]
    if not any(c.startswith(CPV_PREFIX) for c in cpvs):
        return None

    budget = _find(project, "BudgetAmount") if project is not None else None
    result = _find(folder, "TenderResult")
    awardee = awardee_may_be_person = None
    awarded = None
    if result is not None:
        name = _text(_find(result, "WinningParty", "Name"))
        if name:
            awardee_may_be_person = looks_like_person(name)
            awardee = None if awardee_may_be_person else name
        total = _find(result, "LegalMonetaryTotal")
        if total is not None:
            awarded = _amount(_find(total, "TaxExclusiveAmount")) or _amount(_find(total, "PayableAmount"))

    status_code = _text(_find(folder, "ContractFolderStatusCode"))
    procedure_code = _text(_find(folder, "TenderingProcess", "ProcedureCode"))
    docs = []
    for tag in ("LegalDocumentReference", "TechnicalDocumentReference", "AdditionalDocumentReference"):
        for ref in _find_all(folder, tag):
            uri = _text(_find(ref, "URI"))
            if uri and uri.startswith(("http://", "https://")):
                docs.append({"kind": tag.removesuffix("DocumentReference").lower(), "name": _text(_find(ref, "ID")), "url": uri})

    summary = _text(next((c for c in entry if _local(c.tag) == "summary"), None))
    description = _text(_find(project, "Description")) if project is not None else None
    entry_id = _text(next((c for c in entry if _local(c.tag) == "id"), None))
    updated = _text(next((c for c in entry if _local(c.tag) == "updated"), None))
    # Solo la organización contratante (nombre de la parte); se ignora todo Contact (nombre, teléfono, email).
    party = _find(folder, "LocatedContractingParty")
    body = _text(_find(party, "PartyName", "Name")) if party is not None else None
    return {
        "tender_id": _text(_find(folder, "ContractFolderID")) or entry_id,
        "title": _text(_find(project, "Name")) if project is not None else _text(next((c for c in entry if _local(c.tag) == "title"), None)),
        "description": description or summary,
        "contracting_body": body,
        "cpv_codes": cpvs,
        "budget_without_tax": _amount(_find(budget, "TaxExclusiveAmount")) if budget is not None else None,
        "budget_with_tax": _amount(_find(budget, "TotalAmount")) if budget is not None else None,
        "awarded_amount": awarded,
        "awardee": awardee,
        "awardee_may_be_person": awardee_may_be_person,
        "status": STATUSES.get(status_code or "", status_code),
        "status_code": status_code,
        "published_at": updated,
        "place": {
            "name": _text(_find(project, "RealizedLocation", "CountrySubentity")) if project is not None else None,
            "nuts": _text(_find(project, "RealizedLocation", "CountrySubentityCode")) if project is not None else None,
        },
        "procedure_code": procedure_code,
        "procedure_type": PROCEDURES.get(procedure_code or "", None),
        "pliego_links": docs,
    }


def iter_tenders(zip_path: Path) -> Iterator[dict[str, Any]]:
    """Recorre los .atom del ZIP y emite las licitaciones CPV 72* (con duplicados: el llamador se queda con la última)."""
    with zipfile.ZipFile(zip_path) as zf:
        for info in sorted(zf.infolist(), key=lambda i: i.filename):
            if not info.filename.lower().endswith((".atom", ".xml")) or info.is_dir():
                continue
            if info.file_size > MAX_MEMBER_BYTES:
                print(f"aviso: {info.filename} supera el tope descomprimido, se omite", file=sys.stderr)
                continue
            with zf.open(info) as fh:
                try:
                    for entry in safe_iterparse(fh):
                        record = parse_entry(entry)
                        if record:
                            yield record
                except UnsafeXMLError as exc:
                    print(f"aviso: {info.filename} rechazado ({exc})", file=sys.stderr)
                except ET.ParseError as exc:
                    print(f"aviso: {info.filename} mal formado ({exc})", file=sys.stderr)


def collect(zip_path: Path) -> tuple[dict[str, dict[str, Any]], int]:
    """Deduplica por tender_id conservando la versión más reciente; devuelve también las entradas CPV 72 vistas."""
    seen = 0
    by_id: dict[str, dict[str, Any]] = {}
    for rec in iter_tenders(zip_path):
        seen += 1
        key = rec["tender_id"] or f"sin-id-{seen}"
        old = by_id.get(key)
        if old is None or (rec["published_at"] or "") >= (old["published_at"] or ""):
            by_id[key] = rec
    return by_id, seen


def _slug(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("_")[:120] or "sin_id"


def write_sample(tenders: dict[str, dict[str, Any]], limit: int, out_dir: Path) -> list[dict[str, Any]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.json"):
        old.unlink()
    chosen = [tenders[k] for k in sorted(tenders)][:limit]
    for rec in chosen:
        (out_dir / f"{_slug(rec['tender_id'])}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return chosen


def _host_ok(url: str) -> bool:
    host = urlparse(url).hostname or ""
    return urlparse(url).scheme == "https" and any(host == h or host.endswith("." + h) for h in ALLOWED_HOSTS)


def download(url: str, dest: Path) -> None:
    """Descarga en streaming, solo de hosts oficiales y con tope de tamaño."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with httpx.Client(follow_redirects=False, timeout=60, headers={"User-Agent": USER_AGENT}) as client:
        for _ in range(4):
            if not _host_ok(url):
                raise SystemExit(f"host no permitido: {url}")
            with client.stream("GET", url) as resp:
                if resp.is_redirect:
                    url = str(resp.headers["location"])
                    continue
                resp.raise_for_status()
                if int(resp.headers.get("content-length", 0)) > MAX_DOWNLOAD_BYTES:
                    raise SystemExit("la descarga supera los 300 MB")
                size = 0
                tmp = dest.with_suffix(".part")
                with tmp.open("wb") as fh:
                    for chunk in resp.iter_bytes(1 << 20):
                        size += len(chunk)
                        if size > MAX_DOWNLOAD_BYTES:
                            tmp.unlink(missing_ok=True)
                            raise SystemExit("la descarga supera los 300 MB")
                        fh.write(chunk)
                with tmp.open("rb") as fh:
                    magic = fh.read(4)
                if magic != b"PK\x03\x04":
                    tmp.unlink(missing_ok=True)
                    raise SystemExit("la respuesta no es un ZIP (¿bloqueo del servidor?)")
                tmp.replace(dest)
                return
    raise SystemExit("demasiadas redirecciones")


def coverage(chosen: list[dict[str, Any]]) -> dict[str, float]:
    n = len(chosen) or 1
    pct = lambda f: round(100 * sum(1 for r in chosen if f(r)) / n, 1)  # noqa: E731
    return {
        "amounts_pct": pct(lambda r: r["budget_without_tax"] is not None or r["budget_with_tax"] is not None),
        "description_pct": pct(lambda r: bool(r["description"])),
        "pliego_links_pct": pct(lambda r: bool(r["pliego_links"])),
        "awarded_amount_pct": pct(lambda r: r["awarded_amount"] is not None),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--month", help="AAAAMM del ZIP mensual a descargar")
    ap.add_argument("--zip", type=Path, help="ZIP ya descargado (no descarga nada)")
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--out", type=Path, default=SAMPLE_DIR)
    args = ap.parse_args(argv)
    if not args.month and not args.zip:
        ap.error("indica --month o --zip")

    if args.zip:
        zip_path, source = args.zip, args.zip.name  # solo el nombre: la ruta local llevaría el usuario
        month = args.month or (re.search(r"(\d{6})", args.zip.name) or [None, None])[1]
    else:
        if not re.fullmatch(r"\d{6}", args.month):
            ap.error("--month debe ser AAAAMM")
        month, source = args.month, ZIP_URL.format(month=args.month)
        zip_path = RAW_DIR / f"licitacionesPerfilesContratanteCompleto3_{month}.zip"
        if not zip_path.exists():
            print(f"descargando {source}")
            download(source, zip_path)

    tenders, seen = collect(zip_path)
    chosen = write_sample(tenders, args.limit, args.out)
    manifest = {
        "source_url": source,
        "origin": "Origen de los datos: Ministerio de Hacienda (Plataforma de Contratación del Sector Público)",
        "download_date": date.today().isoformat(),
        "month": month,
        "cpv_filter": f"{CPV_PREFIX}*",
        "entries_cpv72_seen": seen,
        "tenders_cpv72_unique": len(tenders),
        "written": len(chosen),
        "limit": args.limit,
        "coverage": coverage(chosen),
        "license_decision": "review: ver LICENSE_NOTES.md",
    }
    (args.out / "_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
