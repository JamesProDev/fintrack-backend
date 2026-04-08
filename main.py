from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv
from routers import earnings, stocks, notifications, auth
from scheduler import start_scheduler
from contextlib import asynccontextmanager

load_dotenv()

@asynccontextmanager
async def lifespan(app: FastAPI):
    start_scheduler()
    print("[FinTrack] Scheduler started")
    yield

app = FastAPI(title="FinTrack API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[ 
        "http://localhost:8080",
        "http://localhost:5173",
        "https://fintrack-dashboard-red.vercel.app",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router, prefix="/api/auth")
app.include_router(earnings.router, prefix="/api/earnings")
app.include_router(stocks.router, prefix="/api/stocks")
app.include_router(notifications.router, prefix="/api/notifications")

@app.get("/")
def root():
    return {"status": "FinTrack API is running"}