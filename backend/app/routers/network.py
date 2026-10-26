from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db import get_db
from app.network_loader import get_active_network
from app.schemas import NetworkOut, ScenarioOut

router = APIRouter(prefix="/api", tags=["Сеть"])


@router.get("/network", response_model=NetworkOut, summary="Текущая дорожная сеть")
def network(db: Session = Depends(get_db)):
    net = get_active_network(db)
    if not net:
        raise HTTPException(404, "Сеть не загружена")
    return net


@router.get("/scenarios", response_model=list[ScenarioOut], summary="Дорожные ситуации")
def scenarios(db: Session = Depends(get_db)):
    net = get_active_network(db)
    if not net:
        raise HTTPException(404, "Сеть не загружена")
    return [
        ScenarioOut(
            code=code,
            name=sc["name"],
            duration_s=sc.get("duration_s", sc.get("duration_minutes", 60) * 60),
        )
        for code, sc in net.scenarios.items()
    ]
