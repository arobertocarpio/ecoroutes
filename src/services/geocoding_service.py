"""Geocodificación (texto -> coordenadas) con Nominatim de OpenStreetMap.

Política de uso del servidor público (https://operations.osmfoundation.org/policies/nominatim/):
- Máximo 1 petición por segundo.
- User-Agent que identifique a la aplicación.
- Guardar en caché los resultados y no usarlo para autocompletar mientras se escribe.
- Mostrar la atribución © OpenStreetMap contributors.
"""
import os
import time
from collections import OrderedDict
from threading import Lock

import requests

NOMINATIM_URL = os.getenv("NOMINATIM_URL", "https://nominatim.openstreetmap.org").rstrip("/")
USER_AGENT = os.getenv("NOMINATIM_USER_AGENT", "EcoRoute/0.2 (prototipo academico de rutas de recoleccion)")
# Opcional: Nominatim recomienda un correo de contacto para usos frecuentes.
CONTACT_EMAIL = os.getenv("NOMINATIM_EMAIL", "").strip()

# Área de estudio, igual a la validación de coordenadas del proyecto: izquierda, arriba, derecha, abajo.
VIEWBOX = (-99.35, 19.60, -98.95, 19.20)
MIN_INTERVAL_S = 1.0
TIMEOUT_S = 10
CACHE_SIZE = 256

ATTRIBUTION = "Geocodificación: Nominatim · © OpenStreetMap contributors, ODbL"

_cache: "OrderedDict[tuple[str, int], list[dict]]" = OrderedDict()
_lock = Lock()
_last_request = 0.0


class GeocodingError(Exception):
    """El servicio de Nominatim no respondió correctamente."""


def _request(query: str, limit: int) -> list[dict]:
    params = {
        "q": query,
        "format": "jsonv2",
        "limit": limit,
        "countrycodes": "mx",
        "viewbox": ",".join(str(v) for v in VIEWBOX),
        "bounded": 1,
        "accept-language": "es",
    }
    if CONTACT_EMAIL:
        params["email"] = CONTACT_EMAIL
    try:
        response = requests.get(
            f"{NOMINATIM_URL}/search", params=params, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT_S
        )
    except requests.RequestException as exc:
        raise GeocodingError(f"No se pudo conectar con Nominatim: {exc}") from exc

    if response.status_code in (403, 429):
        raise GeocodingError("Nominatim limitó las peticiones. Espera unos segundos e inténtalo de nuevo.")
    if response.status_code != 200:
        raise GeocodingError(f"Nominatim respondió con estado {response.status_code}.")
    try:
        rows = response.json()
    except ValueError as exc:
        raise GeocodingError("Nominatim devolvió una respuesta no válida.") from exc

    results = []
    for row in rows if isinstance(rows, list) else []:
        try:
            results.append({
                "display_name": row["display_name"],
                "lat": float(row["lat"]),
                "lon": float(row["lon"]),
                "category": row.get("category"),
                "type": row.get("type"),
            })
        except (KeyError, TypeError, ValueError):
            continue
    return results


def geocode(query: str, limit: int = 5) -> list[dict]:
    """Convierte una dirección o lugar en coordenadas dentro del área de estudio."""
    global _last_request
    text = " ".join(query.split())
    if len(text) < 3:
        raise ValueError("Escribe al menos 3 caracteres para buscar.")
    key = (text.lower(), limit)

    # El candado serializa las peticiones para respetar 1 por segundo.
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
        wait = MIN_INTERVAL_S - (time.monotonic() - _last_request)
        if wait > 0:
            time.sleep(wait)
        try:
            results = _request(text, limit)
        finally:
            _last_request = time.monotonic()
        _cache[key] = results
        if len(_cache) > CACHE_SIZE:
            _cache.popitem(last=False)
        return results
