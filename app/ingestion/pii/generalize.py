"""Generalización del perfil de cliente: menos pistas para reidentificar un proyecto.

Función pura. Las cifras exactas pasan a órdenes de magnitud y las ubicaciones a "España".
Con ``k_anonymity_risk`` (informe de limpieza: alguna combinación sector + año + tamaño
apunta a un único proyecto) se generaliza más: años y paréntesis fuera.
"""

from __future__ import annotations

import re

PROVINCES = (
    "Álava Albacete Alicante Almería Asturias Ávila Badajoz Barcelona Burgos Cáceres Cádiz Cantabria "
    "Castellón Ciudad Real Córdoba Cuenca Girona Gerona Granada Guadalajara Gipuzkoa Guipúzcoa Huelva Huesca "
    "Jaén León Lleida Lérida Lugo Madrid Málaga Murcia Navarra Ourense Orense Palencia Pontevedra Salamanca "
    "Segovia Sevilla Soria Tarragona Teruel Toledo Valencia Valladolid Bizkaia Vizcaya Zamora Zaragoza "
    "Bilbao Vigo Gijón Vitoria Pamplona Santander Alcalá Getafe Móstoles Badalona Sabadell Terrassa "
    "Cataluña Andalucía Galicia Aragón Extremadura Canarias Baleares Rioja Euskadi"
).split()
_MULTI = ("Las Palmas", "Santa Cruz de Tenerife", "San Sebastián", "A Coruña", "La Coruña", "Palma de Mallorca", "Islas Baleares",
          "País Vasco", "Castilla y León", "Castilla-La Mancha", "Comunidad Valenciana", "La Rioja", "Illes Balears")
_PLACES = sorted({*PROVINCES, *_MULTI}, key=len, reverse=True)
_PLACE_RE = re.compile(
    r"(?:\b(?:[Pp]rovincia|[Cc]omunidad|[Pp]rovincias|[Cc]iudad)\s+(?:de|del)\s+)?(?<!\w)(?:" + "|".join(map(re.escape, _PLACES)) + r")(?!\w)"
)
_PLACE_RUN = re.compile(r"España(?:(?:\s*,\s*|\s+y\s+|\s+e\s+)España)+")

# "unos 200 almacenes", "35 empleados", "1.200 usuarios": la unidad va justo detrás.
_COUNT_RE = re.compile(
    r"\b(?P<lead>unos|unas|aproximadamente|aprox\.|cerca\s+de|alrededor\s+de|más\s+de|menos\s+de|casi)?\s*"
    r"(?P<num>\d{1,3}(?:\.\d{3})+|\d+)\s+(?P<noun>[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]{3,})",
    re.IGNORECASE,
)
# Unidades de tiempo o dinero: no identifican y su cifra es la señal de la estimación.
_KEEP_UNITS = frozenset("años año meses mes semanas semana días dia día dias horas hora euros euro eur usd millones".split())
_YEAR_PHRASE = re.compile(r"\b(?:en|desde|hasta|durante)\s+(?:19|20)\d{2}\b")
_PARENTHETICAL = re.compile(r"\s*\([^)]*\)")


def _magnitude(n: int) -> str | None:
    if n >= 1_000_000:
        return "millones de"
    if n >= 1_000:
        return "miles de"
    if n >= 100:
        return "cientos de"
    if n >= 10:
        return "decenas de"
    return None  # Menos de diez no identifica: se deja como está.


def _replace_count(match: re.Match[str]) -> str:
    noun = match.group("noun")
    if noun.casefold() in _KEEP_UNITS:
        return match.group(0)
    magnitude = _magnitude(int(match.group("num").replace(".", "")))
    if magnitude is None:
        return match.group(0)
    prefix = " " if match.group(0)[:1].isspace() else ""
    return f"{prefix}{magnitude} {noun}"


def generalize_profile(text: str, *, k_anonymity_risk: bool = False) -> str:
    """Cifras → órdenes de magnitud, provincias y ciudades → "España"; más agresivo si hay riesgo de k-anonimato."""
    out = _COUNT_RE.sub(_replace_count, text)
    out = _PLACE_RE.sub("España", out)
    out = _PLACE_RUN.sub("España", out)
    if k_anonymity_risk:
        out = _YEAR_PHRASE.sub("hace años", out)
        out = _PARENTHETICAL.sub("", out)
    return out.strip()
