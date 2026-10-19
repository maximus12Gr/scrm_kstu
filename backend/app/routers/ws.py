from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.simulation.manager import manager

router = APIRouter(tags=["WebSocket"])


@router.websocket("/ws/state")
async def state_stream(ws: WebSocket):
    """Поток состояния сети. Сразу после подключения приходит текущее состояние,
    затем — обновления не реже 1 раза в секунду, пока идёт моделирование."""
    await ws.accept()
    queue = manager.subscribe()
    try:
        await ws.send_json(manager.message())
        while True:
            msg = await queue.get()
            await ws.send_json(msg)
    except WebSocketDisconnect:
        pass
    finally:
        manager.unsubscribe(queue)
