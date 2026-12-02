"""Base de datos local de usuarios, sesiones, camiones, puntos de recolección y publicaciones."""
import sqlite3
from contextlib import contextmanager
from pathlib import Path

DB = Path(__file__).resolve().parent / 'ecoroute.sqlite3'

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    full_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'driver')),
    password_hash TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS trucks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE COLLATE NOCASE,
    description TEXT NOT NULL DEFAULT '',
    capacity_kg REAL,
    -- Un conductor maneja como máximo un camión.
    driver_id INTEGER UNIQUE REFERENCES users(id) ON DELETE SET NULL,
    active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS points (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE COLLATE NOCASE,
    name TEXT NOT NULL,
    address TEXT NOT NULL DEFAULT '',
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    demand_kg REAL NOT NULL DEFAULT 0,
    service_min REAL NOT NULL DEFAULT 2,
    active INTEGER NOT NULL DEFAULT 1,
    -- Punto de salida y regreso de los camiones; sólo uno a la vez.
    is_depot INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS publications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    scenario TEXT NOT NULL,
    published TEXT NOT NULL,
    published_by INTEGER
);
-- Respuesta del conductor al aviso de congestión de un plan.
CREATE TABLE IF NOT EXISTS decisions (
    run_id TEXT NOT NULL,
    truck_id INTEGER NOT NULL,
    driver_id INTEGER,
    decision TEXT NOT NULL CHECK (decision IN ('ecoroute', 'own')),
    decided TEXT NOT NULL,
    PRIMARY KEY (run_id, truck_id)
);
"""


@contextmanager
def db():
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    try:
        c.execute('PRAGMA foreign_keys = ON')
        c.executescript(SCHEMA)
        # Bases creadas antes de existir el depósito en el catálogo.
        if 'is_depot' not in {r[1] for r in c.execute('PRAGMA table_info(points)')}:
            c.execute('ALTER TABLE points ADD COLUMN is_depot INTEGER NOT NULL DEFAULT 0')
        yield c
        c.commit()
    except BaseException:
        c.rollback()
        raise
    finally:
        c.close()
