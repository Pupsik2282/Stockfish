import asyncio
import os
from contextlib import asynccontextmanager

import chess
import chess.engine
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

# Путь к бинарнику Stockfish (в Docker-образе из apt он здесь)
STOCKFISH_PATH = os.environ.get("STOCKFISH_PATH", "/usr/games/stockfish")

# Глобальные объекты: движок и блокировка
engine: chess.engine.UciProtocol | None = None
engine_lock = asyncio.Lock()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Запускаем движок при старте сервера и корректно гасим при остановке."""
    global engine
    transport, engine = await chess.engine.popen_uci(STOCKFISH_PATH)

    transport, engine = await chess.engine.popen_uci(STOCKFISH_PATH)
    await engine.configure({"Threads": 1, "Hash": 8})

    # Настройки под ограниченные ресурсы Fly.io (256 MB RAM)
    await engine.configure({"Threads": 1, "Hash": 32})

    yield  # здесь сервер работает

    await engine.quit()


app = FastAPI(lifespan=lifespan)


class AnalyzeRequest(BaseModel):
    fen: str = Field(..., description="Позиция в формате FEN")
    depth: int = Field(15, ge=1, le=30, description="Глубина анализа")
    multipv: int = Field(1, ge=1, le=5, description="Сколько лучших линий вернуть")
    timeout: float = Field(10.0, gt=0, le=60, description="Таймаут в секундах")


class LineResult(BaseModel):
    move_uci: str
    move_san: str
    score_cp: int | None = None
    score_mate: int | None = None
    pv_uci: list[str]


class AnalyzeResponse(BaseModel):
    fen: str
    best_move_uci: str
    best_move_san: str
    depth: int
    lines: list[LineResult]


@app.get("/health")
async def health():
    return {"status": "ok", "engine": engine is not None}


@app.post("/analyze", response_model=AnalyzeResponse)
async def analyze(req: AnalyzeRequest):
    # 1. Проверяем FEN
    try:
        board = chess.Board(req.fen)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid FEN")

    # 2. Если партия уже окончена — движок не нужен
    if board.is_game_over():
        return AnalyzeResponse(
            fen=req.fen,
            best_move_uci="",
            best_move_san="",
            depth=0,
            lines=[],
        )

    # 3. Анализ под блокировкой, чтобы запросы не смешивались в движке
    async with engine_lock:
        try:
            infos = await asyncio.wait_for(
                engine.analyse(
                    board,
                    chess.engine.Limit(depth=req.depth),
                    multipv=req.multipv,
                ),
                timeout=req.timeout,
            )
        except asyncio.TimeoutError:
            raise HTTPException(status_code=504, detail="Engine timeout")
        except chess.engine.EngineError as e:
            raise HTTPException(status_code=500, detail=f"Engine error: {e}")

    # 4. Приводим ответ к удобному виду
    # При multipv=1 python-chess возвращает dict, при >1 — list[dict]
    if isinstance(infos, dict):
        infos = [infos]

    lines: list[LineResult] = []
    for info in infos:
        pv = info.get("pv") or []
        if not pv:
            continue
        score = info["score"].white()  # оценка с точки зрения белых
        lines.append(
            LineResult(
                move_uci=pv[0].uci(),
                move_san=board.san(pv[0]),
                score_cp=score.score(),
                score_mate=score.mate(),
                pv_uci=[m.uci() for m in pv],
            )
        )

    if not lines:
        raise HTTPException(status_code=500, detail="No analysis lines")

    return AnalyzeResponse(
        fen=req.fen,
        best_move_uci=lines[0].move_uci,
        best_move_san=lines[0].move_san,
        depth=infos[0].get("depth", req.depth),
        lines=lines,
    )
