import logging
import subprocess
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.routers import separation

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logging.getLogger(__name__).info("StemSplit API starting up")
    yield
    logging.getLogger(__name__).info("StemSplit API shutting down")


app = FastAPI(
    title="StemSplit — Music Separator API",
    description="High-speed, high-quality audio stem separation",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(separation.router)


@app.get("/")
async def root():
    return {"service": "StemSplit API", "version": "1.0.0", "docs": "/docs"}


@app.get("/health")
async def health():
    deps: dict = {}
    for mod in ["librosa", "numpy", "soundfile", "scipy"]:
        try:
            __import__(mod)
            deps[mod] = True
        except ImportError:
            deps[mod] = False

    try:
        r = subprocess.run(["ffmpeg", "-version"], capture_output=True, timeout=5)
        deps["ffmpeg"] = r.returncode == 0
    except Exception:
        deps["ffmpeg"] = False

    for mod in ["torch", "demucs"]:
        try:
            __import__(mod)
            deps[mod] = True
        except ImportError:
            deps[mod] = False

    core_ok = all(deps.get(k) for k in ["librosa", "numpy", "soundfile", "scipy"])
    return {
        "status": "ok" if core_ok else "degraded",
        "dependencies": deps,
        "methods": {
            "optimized": core_ok,
            "demucs": deps.get("demucs", False) and deps.get("torch", False),
        },
    }
