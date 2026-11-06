from fastapi import APIRouter, HTTPException, Query

from src.services.geocoding_service import ATTRIBUTION, GeocodingError, geocode

router = APIRouter(tags=["Geocodificación"])


@router.get("/geocode")
def geocode_address(
    q: str = Query(..., min_length=3, max_length=200, description="Dirección o lugar, p. ej. 'Palacio de Bellas Artes'"),
    limit: int = Query(5, ge=1, le=10),
):
    """Convierte texto en coordenadas con Nominatim (OpenStreetMap), limitado al área de estudio."""
    try:
        results = geocode(q, limit)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except GeocodingError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"query": q, "results": results, "attribution": ATTRIBUTION}
