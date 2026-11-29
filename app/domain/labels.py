"""Vocabularios cerrados: etiquetas que sirven de filtro y palabras del dominio. Dato de referencia, sin lógica."""

from __future__ import annotations

SECTORS = frozenset(
    "administracion_publica aeroespacial agro banca defensa educacion energia industria legal logistica medios ong retail "
    "salud seguros turismo".split()
)
PROJECT_TYPES = frozenset("datos_bi ia_ml integracion_erp_crm mantenimiento_evolutivo migracion_cloud movil mvp web".split())
MEETING_ROLES = frozenset({"cliente", "comercial", "responsable técnico"})
KNOWN_LABELS = SECTORS | PROJECT_TYPES | MEETING_ROLES

# Palabras corrientes que el detector toma por nombres al principio de frase. Lista revisada a mano: no se deduce del
# corpus, porque una palabra corriente también puede ser un nombre («Rosa», «Alba») o un apellido («Cadena»).
COMMON_WORDS = frozenset({"conector", "retraso", "retrasos", "teléfono"})
AMBIGUOUS_WORDS = frozenset({"cadena"})  # Palabra corriente y también apellido: hace falta más contexto para no tratarla como persona.
