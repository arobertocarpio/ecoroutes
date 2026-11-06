"""Usuarios, inicio de sesión y roles (admin = administrativo, driver = conductor)."""
import hashlib
import hmac
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from . import store

router = APIRouter(prefix='/api/v1', tags=['Usuarios y sesión'])
bearer = HTTPBearer(auto_error=False)

ITERATIONS = 200_000
SESSION_HOURS = 12
USERNAME = r'^[A-Za-z0-9._-]{3,40}$'


def now():
    return datetime.now(timezone.utc).isoformat()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), salt, ITERATIONS)
    return f'pbkdf2_sha256${ITERATIONS}${salt.hex()}${digest.hex()}'


def verify_password(password: str, stored: str) -> bool:
    try:
        _, iterations, salt, expected = stored.split('$')
        digest = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), int(iterations))
    except ValueError:
        return False
    return hmac.compare_digest(digest.hex(), expected)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def public_user(row) -> dict:
    return dict(id=row['id'], username=row['username'], full_name=row['full_name'], role=row['role'], active=bool(row['active']))


def new_session(c, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    expires = (datetime.now(timezone.utc) + timedelta(hours=SESSION_HOURS)).isoformat()
    c.execute('DELETE FROM sessions WHERE expires < ?', (now(),))
    c.execute('INSERT INTO sessions VALUES (?, ?, ?)', (token_hash(token), user_id, expires))
    return token


def current_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> dict:
    if credentials is None:
        raise HTTPException(401, 'Inicia sesión para continuar.')
    with store.db() as c:
        row = c.execute(
            'SELECT u.*, s.expires FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash = ?',
            (token_hash(credentials.credentials),),
        ).fetchone()
    if row is None or not row['active'] or row['expires'] < now():
        raise HTTPException(401, 'La sesión expiró. Vuelve a iniciar sesión.')
    return public_user(row)


def require_admin(user: dict = Depends(current_user)) -> dict:
    if user['role'] != 'admin':
        raise HTTPException(403, 'Sólo el personal administrativo puede hacer esto.')
    return user


class Login(BaseModel):
    model_config = ConfigDict(extra='forbid')
    username: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=1, max_length=128)


class Setup(BaseModel):
    model_config = ConfigDict(extra='forbid')
    username: str = Field(pattern=USERNAME)
    full_name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=8, max_length=128)


class UserIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    username: str = Field(pattern=USERNAME)
    full_name: str = Field(min_length=1, max_length=120)
    role: Literal['admin', 'driver']
    active: bool = True
    # Obligatoria al crear; al editar, vacía o ausente conserva la actual.
    password: str | None = Field(default=None, min_length=8, max_length=128)


@router.get('/auth/status')
def status():
    with store.db() as c:
        count = c.execute('SELECT COUNT(*) FROM users').fetchone()[0]
    return dict(needs_setup=count == 0)


@router.post('/auth/setup')
def setup(body: Setup):
    """Crea el primer administrativo. Sólo funciona mientras no exista ningún usuario."""
    with store.db() as c:
        if c.execute('SELECT COUNT(*) FROM users').fetchone()[0]:
            raise HTTPException(409, 'Ya existen usuarios. Inicia sesión.')
        cur = c.execute(
            'INSERT INTO users (username, full_name, role, password_hash, active, created) VALUES (?, ?, ?, ?, 1, ?)',
            (body.username, body.full_name.strip(), 'admin', hash_password(body.password), now()),
        )
        row = c.execute('SELECT * FROM users WHERE id = ?', (cur.lastrowid,)).fetchone()
        return dict(token=new_session(c, row['id']), user=public_user(row))


@router.post('/auth/login')
def login(body: Login):
    with store.db() as c:
        row = c.execute('SELECT * FROM users WHERE username = ?', (body.username.strip(),)).fetchone()
        if row is None or not verify_password(body.password, row['password_hash']):
            raise HTTPException(401, 'Usuario o contraseña incorrectos.')
        if not row['active']:
            raise HTTPException(403, 'Tu cuenta está desactivada.')
        return dict(token=new_session(c, row['id']), user=public_user(row))


@router.post('/auth/logout')
def logout(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
    if credentials is not None:
        with store.db() as c:
            c.execute('DELETE FROM sessions WHERE token_hash = ?', (token_hash(credentials.credentials),))
    return dict(ok=True)


@router.get('/auth/me')
def me(user: dict = Depends(current_user)):
    return user


@router.get('/users')
def list_users(_: dict = Depends(require_admin)):
    with store.db() as c:
        rows = c.execute(
            'SELECT u.*, t.code AS truck_code FROM users u LEFT JOIN trucks t ON t.driver_id = u.id ORDER BY u.role, u.full_name'
        ).fetchall()
    return [dict(public_user(r), truck_code=r['truck_code']) for r in rows]


@router.post('/users')
def create_user(body: UserIn, _: dict = Depends(require_admin)):
    if not body.password:
        raise HTTPException(422, 'La contraseña es obligatoria (mínimo 8 caracteres).')
    try:
        with store.db() as c:
            cur = c.execute(
                'INSERT INTO users (username, full_name, role, password_hash, active, created) VALUES (?, ?, ?, ?, ?, ?)',
                (body.username, body.full_name.strip(), body.role, hash_password(body.password), int(body.active), now()),
            )
            return public_user(c.execute('SELECT * FROM users WHERE id = ?', (cur.lastrowid,)).fetchone())
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, 'Ya existe un usuario con ese nombre de usuario.') from exc


@router.put('/users/{user_id}')
def update_user(user_id: int, body: UserIn, admin: dict = Depends(require_admin)):
    if user_id == admin['id'] and (body.role != 'admin' or not body.active):
        raise HTTPException(422, 'No puedes quitarte el rol administrativo ni desactivar tu propia cuenta.')
    try:
        with store.db() as c:
            if c.execute('SELECT 1 FROM users WHERE id = ?', (user_id,)).fetchone() is None:
                raise HTTPException(404, 'Usuario no encontrado.')
            c.execute('UPDATE users SET username = ?, full_name = ?, role = ?, active = ? WHERE id = ?',
                      (body.username, body.full_name.strip(), body.role, int(body.active), user_id))
            if body.password:
                c.execute('UPDATE users SET password_hash = ? WHERE id = ?', (hash_password(body.password), user_id))
            if body.password or not body.active:
                # Cierra sus sesiones abiertas para que el cambio tenga efecto inmediato.
                c.execute('DELETE FROM sessions WHERE user_id = ?', (user_id,))
            if body.role != 'driver':
                c.execute('UPDATE trucks SET driver_id = NULL WHERE driver_id = ?', (user_id,))
            return public_user(c.execute('SELECT * FROM users WHERE id = ?', (user_id,)).fetchone())
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, 'Ya existe un usuario con ese nombre de usuario.') from exc


@router.delete('/users/{user_id}')
def delete_user(user_id: int, admin: dict = Depends(require_admin)):
    if user_id == admin['id']:
        raise HTTPException(422, 'No puedes eliminar tu propia cuenta.')
    with store.db() as c:
        if c.execute('DELETE FROM users WHERE id = ?', (user_id,)).rowcount == 0:
            raise HTTPException(404, 'Usuario no encontrado.')
    return dict(ok=True)
