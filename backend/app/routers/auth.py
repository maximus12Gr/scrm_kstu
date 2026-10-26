from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import SESSION_COOKIE, get_current_user
from app.config import settings
from app.db import get_db
from app.models import User
from app.schemas import LoginRequest
from app.security import create_session_token, verify_password

router = APIRouter(prefix="/api/auth", tags=["Авторизация"])


def _user_payload(user: User) -> dict:
    return {"username": user.username, "role": user.role.value}


@router.post("/login", summary="Вход по имени пользователя и паролю")
def login(req: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.username == req.username, User.is_active.is_(True)))
    if user is None or not verify_password(req.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Неверный логин или пароль.")

    response.set_cookie(
        SESSION_COOKIE,
        create_session_token(user.username),
        max_age=settings.auth_token_ttl_s,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
        path="/",
    )
    return {"user": _user_payload(user)}


@router.post("/logout", summary="Выход из системы")
def logout(response: Response):
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="lax")
    return {"status": "ok"}


@router.get("/me", summary="Текущий пользователь")
def current_user(user: User = Depends(get_current_user)):
    return _user_payload(user)
