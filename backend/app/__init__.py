import sys
from pathlib import Path

# Модуль симуляции Баямана (пакет stcs) лежит в src/ в корне репозитория.
_SRC = Path(__file__).resolve().parents[2] / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))
