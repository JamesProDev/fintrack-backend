from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv
from routers import earnings, stocks, notifications, auth

load_dotenv()

app = FastAPI(title="FinTrack API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:8080",
        "http://localhost:5173",
        "https://fintrack-dashboard-mu.vercel.app/",
        "https://yourcustomdomain.com",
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