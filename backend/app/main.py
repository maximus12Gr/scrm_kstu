"""Серверная часть системы управления дорожным движением."""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.db import SessionLocal, init_db
from app.network_loader import load_network_file, seed_users
from app.experiments import recover_series, runner
from app.routers import auth, experiments, network, simulation, ws
from app.simulation.manager import manager

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    with SessionLocal() as db:
        net = load_network_file(db)
        seed_users(db)
        logging.getLogger(__name__).info(
            "Сеть '%s' загружена: %d узлов, %d дорог", net.name, len(net.nodes), len(net.roads)
        )
    await manager.startup()
    recover_series()
    try:
        yield
    finally:
        runner.stop()
        await manager.shutdown()


app = FastAPI(
    title="Smart Traffic Control System — серверная часть",
    version="0.3.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",")],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(network.router)
app.include_router(simulation.router)
app.include_router(auth.router)
app.include_router(experiments.router)
app.include_router(ws.router)


@app.get("/api/health", tags=["Служебное"])
def health():
    return {"status": "ok"}


# Веб-интерфейс (карта Досалы): http://localhost:8000/
# Подключается последним, чтобы не перекрывать /api, /ws и /docs.
if settings.web_dir.is_dir():
    app.mount("/", StaticFiles(directory=settings.web_dir, html=True), name="web")
