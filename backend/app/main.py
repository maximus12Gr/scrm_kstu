import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.config import BASE_DIR, settings
from app.db import SessionLocal, init_db
from app.network_loader import load_network_file, seed_users
from app.routers import network, simulation, ws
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
    try:
        yield
    finally:
        await manager.shutdown()


app = FastAPI(
    title="Smart Traffic Control System — серверная часть",
    version="0.2.0",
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
app.include_router(ws.router)


@app.get("/api/health", tags=["Служебное"])
def health():
    return {"status": "ok"}


# API and WebSocket routes must be registered before the root static mount.
app.mount("/", StaticFiles(directory=BASE_DIR.parent / "web", html=True), name="web")
