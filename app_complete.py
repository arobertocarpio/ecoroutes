"""Entrada nueva: conserva app.py y todos sus endpoints sin alterarlos."""
from pathlib import Path
from fastapi.staticfiles import StaticFiles
from app import app
from extension.api import router
from extension.auth import router as auth_router
from extension.catalog import router as catalog_router
app.include_router(auth_router)
app.include_router(catalog_router)
app.include_router(router)
app.mount('/dashboard',StaticFiles(directory=Path(__file__).parent/'extension'/'static',html=True),name='dashboard')
