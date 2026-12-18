"""The FastAPI app. Routes live in api/ by area: sessions, the live call, and system."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import tts
from .api import account, call, sessions, system
from .config import settings
from .db import init_db
from .logging_setup import setup_logging
from .problems import all_problems

setup_logging()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    all_problems()  # fail fast on an invalid problem file
    tts.start()  # loads Ren's voice in the background
    yield


app = FastAPI(title="Mock-AI", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

for area in (system, account, sessions, call):
    app.include_router(area.router)
