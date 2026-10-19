# Назначение: сборка приложения и подключение API, сервисов и хранилища.
from fastapi import FastAPI

app = FastAPI()

@app.get("/")
def home():
    return {"message": "Привет! Сервер работает"}