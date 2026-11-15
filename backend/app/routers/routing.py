from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.db import get_db
from app.models import User
from app.network_loader import get_active_network
from app.routing import calculate_routes
from app.simulation.manager import manager

router = APIRouter(prefix="/api", tags=["Маршруты"])


class RouteRequest(BaseModel):
    origin: str
    destination: str


@router.post("/routes", summary="Варианты маршрута с учётом текущего состояния дорог")
async def routes(req: RouteRequest, _: User = Depends(get_current_user), db: Session = Depends(get_db)):
    network = get_active_network(db)
    if not network:
        raise HTTPException(404, "Сеть не загружена")
    async with manager._lock:
        state = manager.engine.get_state() if manager.engine else None
        time_s = manager.engine.time if manager.engine else None
        try:
            result = calculate_routes(network.raw, state, req.origin, req.destination)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
    return {"routes": result, "time_s": time_s, "live": state is not None}
