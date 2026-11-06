"""Alta, edición y baja de puntos de recolección y camiones (sólo administrativos)."""
import sqlite3

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import store
from .auth import require_admin

router = APIRouter(prefix='/api/v1', tags=['Catálogos'], dependencies=[Depends(require_admin)])


class PointIn(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    # El código se usa como ID de parada en los planes.
    code: str = Field(min_length=1, max_length=60, pattern=r'^[\w-]+$')
    name: str = Field(min_length=1, max_length=120)
    address: str = Field(default='', max_length=300)
    lat: float = Field(ge=19.2, le=19.6)
    lon: float = Field(ge=-99.35, le=-98.95)
    demand_kg: float = Field(default=0, ge=0, le=100000)
    service_min: float = Field(default=2, ge=0, le=120)
    active: bool = True
    is_depot: bool = Field(default=False, description='Base de salida y regreso de los camiones')

    @field_validator('code')
    @classmethod
    def not_reserved(cls, value):
        if value.upper() == 'DEPOT':
            raise ValueError('DEPOT es un identificador reservado.')
        return value


class TruckIn(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    code: str = Field(min_length=1, max_length=30, pattern=r'^[\w-]+$', description='Número económico o placa')
    description: str = Field(default='', max_length=120)
    capacity_kg: float | None = Field(default=None, gt=0, le=100000)
    driver_id: int | None = None
    active: bool = True


def point_out(r):
    return dict(id=r['id'], code=r['code'], name=r['name'], address=r['address'], lat=r['lat'], lon=r['lon'],
                demand_kg=r['demand_kg'], service_min=r['service_min'], active=bool(r['active']), is_depot=bool(r['is_depot']))


def truck_out(r):
    return dict(id=r['id'], code=r['code'], description=r['description'], capacity_kg=r['capacity_kg'],
                driver_id=r['driver_id'], driver_name=r['driver_name'], active=bool(r['active']))


TRUCK_SELECT = 'SELECT t.*, u.full_name AS driver_name FROM trucks t LEFT JOIN users u ON u.id = t.driver_id'


def conflict(exc, what):
    if 'driver_id' in str(exc):
        return HTTPException(409, 'Ese conductor ya tiene otro camión asignado.')
    return HTTPException(409, f'Ya existe {what} con ese código.')


# ---- Puntos de recolección ----

def single_depot(c, body, point_id):
    """Al marcar un depósito nuevo, los demás dejan de serlo."""
    if body.is_depot:
        c.execute('UPDATE points SET is_depot = 0 WHERE id <> ?', (point_id,))


@router.get('/points')
def list_points():
    with store.db() as c:
        return [point_out(r) for r in c.execute('SELECT * FROM points ORDER BY code')]


@router.post('/points')
def create_point(body: PointIn):
    try:
        with store.db() as c:
            cur = c.execute(
                'INSERT INTO points (code, name, address, lat, lon, demand_kg, service_min, active, is_depot) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (body.code, body.name.strip(), body.address.strip(), body.lat, body.lon, body.demand_kg, body.service_min, int(body.active), int(body.is_depot)),
            )
            single_depot(c, body, cur.lastrowid)
            return point_out(c.execute('SELECT * FROM points WHERE id = ?', (cur.lastrowid,)).fetchone())
    except sqlite3.IntegrityError as exc:
        raise conflict(exc, 'un punto') from exc


@router.put('/points/{point_id}')
def update_point(point_id: int, body: PointIn):
    try:
        with store.db() as c:
            cur = c.execute(
                'UPDATE points SET code = ?, name = ?, address = ?, lat = ?, lon = ?, demand_kg = ?, service_min = ?, active = ?, is_depot = ? WHERE id = ?',
                (body.code, body.name.strip(), body.address.strip(), body.lat, body.lon, body.demand_kg, body.service_min, int(body.active), int(body.is_depot), point_id),
            )
            if cur.rowcount == 0:
                raise HTTPException(404, 'Punto no encontrado.')
            single_depot(c, body, point_id)
            return point_out(c.execute('SELECT * FROM points WHERE id = ?', (point_id,)).fetchone())
    except sqlite3.IntegrityError as exc:
        raise conflict(exc, 'un punto') from exc


@router.delete('/points/{point_id}')
def delete_point(point_id: int):
    # Los planes guardados conservan su propia copia de las paradas.
    with store.db() as c:
        if c.execute('DELETE FROM points WHERE id = ?', (point_id,)).rowcount == 0:
            raise HTTPException(404, 'Punto no encontrado.')
    return dict(ok=True)


# ---- Camiones ----

def check_driver(c, driver_id):
    if driver_id is None:
        return
    row = c.execute('SELECT role, active FROM users WHERE id = ?', (driver_id,)).fetchone()
    if row is None or row['role'] != 'driver' or not row['active']:
        raise HTTPException(422, 'El conductor debe ser un usuario activo con rol de conductor.')


@router.get('/trucks')
def list_trucks():
    with store.db() as c:
        return [truck_out(r) for r in c.execute(TRUCK_SELECT + ' ORDER BY t.code')]


@router.post('/trucks')
def create_truck(body: TruckIn):
    try:
        with store.db() as c:
            check_driver(c, body.driver_id)
            cur = c.execute(
                'INSERT INTO trucks (code, description, capacity_kg, driver_id, active) VALUES (?, ?, ?, ?, ?)',
                (body.code, body.description.strip(), body.capacity_kg, body.driver_id, int(body.active)),
            )
            return truck_out(c.execute(TRUCK_SELECT + ' WHERE t.id = ?', (cur.lastrowid,)).fetchone())
    except sqlite3.IntegrityError as exc:
        raise conflict(exc, 'un camión') from exc


@router.put('/trucks/{truck_id}')
def update_truck(truck_id: int, body: TruckIn):
    try:
        with store.db() as c:
            check_driver(c, body.driver_id)
            cur = c.execute(
                'UPDATE trucks SET code = ?, description = ?, capacity_kg = ?, driver_id = ?, active = ? WHERE id = ?',
                (body.code, body.description.strip(), body.capacity_kg, body.driver_id, int(body.active), truck_id),
            )
            if cur.rowcount == 0:
                raise HTTPException(404, 'Camión no encontrado.')
            return truck_out(c.execute(TRUCK_SELECT + ' WHERE t.id = ?', (truck_id,)).fetchone())
    except sqlite3.IntegrityError as exc:
        raise conflict(exc, 'un camión') from exc


@router.delete('/trucks/{truck_id}')
def delete_truck(truck_id: int):
    with store.db() as c:
        if c.execute('DELETE FROM trucks WHERE id = ?', (truck_id,)).rowcount == 0:
            raise HTTPException(404, 'Camión no encontrado.')
    return dict(ok=True)
