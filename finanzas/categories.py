"""Categorías por defecto y reglas automáticas de clasificación.

Cada categoría tiene un *tipo* que decide cómo cuenta en los totales:

- ``gasto``: cuenta como gasto (y para el presupuesto diario).
- ``ingreso``: cuenta como ingreso.
- ``inversion``: compras/ventas de valores, planes de ahorro, etc.
- ``excluido``: no cuenta en nada (p. ej. traspasos entre tus propias cuentas).

Además, una categoría de gasto puede ser *fija* (alquiler, facturas...): se
reserva del presupuesto a principio de mes y no reduce tu gasto diario.
"""

import json
import re
from functools import lru_cache

from .config import SHARED_DIR


@lru_cache(maxsize=1)
def spec() -> dict:
    """Categorías y reglas compartidas con la app nativa (``shared/categories.json``)."""
    with open(SHARED_DIR / "categories.json", encoding="utf-8") as f:
        return json.load(f)


_SPEC = spec()

KINDS: list[str] = _SPEC["kinds"]
DEFAULT_CATEGORIES: dict[str, str] = {c["name"]: c["kind"] for c in _SPEC["categories"]}
DEFAULT_FIXED: set[str] = {c["name"] for c in _SPEC["categories"] if c["fixed"]}
BASELINE_INCOME: set[str] = {c["name"] for c in _SPEC["categories"] if c.get("baseline")}

# Reglas por nombre del comercio / concepto (regex, sin distinguir mayúsculas).
# Las reglas que crees en el dashboard tienen prioridad sobre éstas.
DEFAULT_RULES: list[tuple[str, str]] = [(r["pattern"], r["category"]) for r in _SPEC["merchantRules"]]

# Clasificación por tipo de evento de Trade Republic (eventType).
EVENT_TYPE_CATEGORY: dict[str, str] = _SPEC["eventTypes"]

# Pagos con tarjeta y transferencias salientes: primero se intenta clasificar por
# el comercio/concepto (p. ej. "Alquiler" -> Vivienda) y si no, por el tipo de evento.
TEXT_FIRST_EVENT_TYPES: set[str] = set(_SPEC["textFirstEventTypes"])

FALLBACK_POSITIVE: str = _SPEC["fallback"]["positive"]
FALLBACK_NEGATIVE: str = _SPEC["fallback"]["negative"]


# Normalización del nombre del comercio (ver merchantNormalization en categories.json).
_MERCHANT_STEPS: list[tuple[re.Pattern, str]] = [
    (re.compile(s["pattern"], re.IGNORECASE), s["replacement"]) for s in _SPEC["merchantNormalization"]["steps"]
]
_MERCHANT_TITLE_CASE: bool = _SPEC["merchantNormalization"]["titleCaseIfNoLowercase"]
_WORD_START = re.compile(r"(^|\s)(\S)")


def normalize_merchant(title: str | None) -> str:
    """Nombre limpio del comercio: sin ids tras ``*``, ciudad, números finales ni "SL/SA".

    p. ej. ``"MERCADONA BARCELONA"`` -> ``"Mercadona"``, ``"SumUp  *Bar Pepe SL"`` -> ``"Bar Pepe"``.
    """
    original = " ".join((title or "").split())
    text = original
    for pattern, replacement in _MERCHANT_STEPS:
        text = pattern.sub(replacement, text)
    if not text:
        return original
    if _MERCHANT_TITLE_CASE and text == text.upper():
        text = _WORD_START.sub(lambda m: m.group(1) + m.group(2).upper(), text.lower())
    return text


# Pista de categoría en el icono que pone Trade Republic (ver iconHints en categories.json).
_ICON_HINT = re.compile(_SPEC["iconHints"]["pattern"], re.IGNORECASE)
ICON_HINT_CATEGORY: dict[str, str] = _SPEC["iconHints"]["categories"]


def icon_hint(icon: str | None) -> str | None:
    """``'logos/merchant-fallback-groceries/v2'`` -> ``'groceries'``; None si el icono no trae pista."""
    m = _ICON_HINT.search(icon or "")
    return m.group(1).lower() if m else None


_COMPILED_RULES: list[tuple[re.Pattern, str]] = [(re.compile(p, re.IGNORECASE), c) for p, c in DEFAULT_RULES]


def _match_default_rules(text: str) -> str | None:
    for pattern, category in _COMPILED_RULES:
        if pattern.search(text):
            return category
    return None


def categorize(title: str, event_type: str, amount: float,
               user_rules: list[tuple[str, str]] | None = None, hint: str | None = None) -> str:
    """Devuelve la categoría de un movimiento.

    Orden: reglas del usuario > (pagos/transferencias) reglas por comercio >
    tipo de evento > reglas por comercio > pista del icono de Trade Republic
    (``hint``, ver ``icon_hint``) > valor por defecto según el signo.
    """
    text = title or ""
    for pattern, category in user_rules or []:
        try:
            if re.search(pattern, text, re.IGNORECASE):
                return category
        except re.error:
            # Si el usuario escribe una regex inválida, la tratamos como texto literal.
            if pattern.lower() in text.lower():
                return category

    event_type = (event_type or "").upper()
    if event_type in TEXT_FIRST_EVENT_TYPES and (cat := _match_default_rules(text)):
        return cat
    if event_type in EVENT_TYPE_CATEGORY:
        return EVENT_TYPE_CATEGORY[event_type]
    if cat := _match_default_rules(text):
        return cat
    if hint and (cat := ICON_HINT_CATEGORY.get(hint.lower())):
        return cat

    if amount is not None and amount > 0:
        return FALLBACK_POSITIVE
    return FALLBACK_NEGATIVE
