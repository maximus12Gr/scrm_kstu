import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select

from app.auth import SESSION_COOKIE
from app.db import SessionLocal
from app.models import User
from app.security import verify_session_token
from app.simulation.manager import manager

router = APIRouter(tags=["WebSocket"])


@router.websocket("/ws/state")
async def state_stream(ws: WebSocket):
    """Поток состояния сети. Сразу после подключения приходит текущее состояние,
    затем — обновления каждые 0,1 с и при смене сигнальных фаз.
    При повторном подключении сразу отправляется актуальный снимок."""
    username = verify_session_token(ws.cookies.get(SESSION_COOKIE, ""))
    if username is None:
        await ws.close(code=4401)
        return
    with SessionLocal() as db:
        user = db.scalar(select(User.id).where(User.username == username, User.is_active.is_(True)))
    if user is None:
        await ws.close(code=4401)
        return
    await ws.accept()
    queue = manager.subscribe()

    async def send_states():
        await ws.send_json(manager.message())
        while True:
            try:
                message = await asyncio.wait_for(queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                # A state heartbeat keeps a paused connection observable without
                # advancing the model or creating additional saved snapshots.
                message = manager.message()
            await ws.send_json(message)

    async def receive_disconnect():
        # Listening concurrently also notices disconnects while the model is
        # paused or idle and no new state is being published.
        while True:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                return

    tasks = [asyncio.create_task(send_states()), asyncio.create_task(receive_disconnect())]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    except WebSocketDisconnect:
        pass
    finally:
        manager.unsubscribe(queue)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
