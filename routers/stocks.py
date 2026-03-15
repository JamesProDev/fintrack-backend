from fastapi import APIRouter, Header, HTTPException
from supabase import create_client
import yfinance as yf
import requests
import os
from dotenv import load_dotenv

load_dotenv('/Users/daghmar/Downloads/fintrack-backend/.env')

router = APIRouter()

def get_supabase():
    return create_client(os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_SERVICE_KEY"))

def get_user_id(token: str):
    try:
        from jose import jwt
        SECRET_KEY = os.getenv("JWT_SECRET_KEY")
        payload = jwt.decode(token.replace("Bearer ", ""), SECRET_KEY, algorithms=["HS256"])
        return payload.get("id")
    except:
        raise HTTPException(status_code=401, detail="Invalid token")

def fmt_large(n):
    if not n: return "N/A"
    if n >= 1e12: return f"${n/1e12:.2f}T"
    if n >= 1e9: return f"${n/1e9:.2f}B"
    if n >= 1e6: return f"${n/1e6:.2f}M"
    return f"${n:,.0f}"

def fmt_vol(n):
    if not n: return "N/A"
    if n >= 1e9: return f"{n/1e9:.2f}B"
    if n >= 1e6: return f"{n/1e6:.2f}M"
    if n >= 1e3: return f"{n/1e3:.2f}K"
    return str(n)

@router.get("/prices")
async def get_prices(authorization: str = Header(None)):
    if not authorization:
        raise HTTPException(status_code=401, detail="No token provided")

    uid = get_user_id(authorization)
    sb = get_supabase()

    holdings = sb.table("stock_holdings")\
        .select("*")\
        .eq("user_id", uid)\
        .eq("is_active", True)\
        .execute()

    result = []
    for h in holdings.data:
        try:
            ticker = yf.Ticker(h["ticker"])
            info = ticker.fast_info
            current_price = round(info.last_price, 2)
            avg_buy = h["avg_buy_price"] or 0
            shares = h["shares"]
            total_value = round(current_price * shares, 2)
            pl = round((current_price - avg_buy) * shares, 2)
            pl_pct = round(((current_price - avg_buy) / avg_buy) * 100, 2) if avg_buy else 0

            result.append({
                "id": h["id"],
                "ticker": h["ticker"],
                "company_name": h["company_name"],
                "shares": shares,
                "avg_buy_price": avg_buy,
                "current_price": current_price,
                "total_value": total_value,
                "pl": pl,
                "pl_pct": pl_pct,
                "currency": h["currency"]
            })
        except Exception as e:
            result.append({
                "id": h["id"],
                "ticker": h["ticker"],
                "company_name": h["company_name"],
                "shares": h["shares"],
                "avg_buy_price": h["avg_buy_price"],
                "current_price": None,
                "total_value": None,
                "pl": None,
                "pl_pct": None,
                "error": "Could not fetch price"
            })

    return result

@router.get("/search")
async def search_ticker(q: str):
    try:
        url = f"https://query1.finance.yahoo.com/v1/finance/search?q={q}&quotesCount=8&newsCount=0"
        headers = {"User-Agent": "Mozilla/5.0"}
        res = requests.get(url, headers=headers, timeout=5)
        data = res.json()
        quotes = data.get("quotes", [])
        results = []
        for item in quotes:
            if item.get("symbol"):
                results.append({
                    "symbol": item.get("symbol", ""),
                    "name": item.get("longname") or item.get("shortname") or "",
                    "exchDisp": item.get("exchDisp", ""),
                    "typeDisp": item.get("typeDisp", ""),
                })
        return results
    except:
        return []

@router.get("/market-data")
async def get_market_data(ticker: str):
    try:
        stock = yf.Ticker(ticker)
        fast = stock.fast_info
        info = stock.info

        price = round(fast.last_price, 2) if fast.last_price else 0
        prev_close = fast.previous_close or price
        change = round(price - prev_close, 2)
        change_pct = round((change / prev_close) * 100, 2) if prev_close else 0

        fifty_two_high = None
        fifty_two_low = None
        try:
            fifty_two_high = round(fast.year_high, 2) if getattr(fast, "year_high", None) else None
            fifty_two_low = round(fast.year_low, 2) if getattr(fast, "year_low", None) else None
        except:
            pass

        name = info.get("longName") or info.get("shortName") or ticker.upper()

        quote = {
            "price": price,
            "change": change,
            "changePct": change_pct,
            "high": round(fast.day_high, 2) if fast.day_high else 0,
            "low": round(fast.day_low, 2) if fast.day_low else 0,
            "volume": fmt_vol(getattr(fast, "three_month_average_volume", None)),
            "marketCap": fmt_large(getattr(fast, "market_cap", None)),
            "fiftyTwoWeekHigh": fifty_two_high,
            "fiftyTwoWeekLow": fifty_two_low,
            "name": name,
        }

        news_items = []
        try:
            raw_news = stock.news or []
            for item in raw_news[:8]:
                content = item.get("content", {})
                news_items.append({
                    "title": content.get("title", ""),
                    "link": content.get("canonicalUrl", {}).get("url", "#"),
                    "publisher": content.get("provider", {}).get("displayName", ""),
                    "published": content.get("pubDate", "")[:10] if content.get("pubDate") else "",
                })
        except:
            pass

        return {"quote": quote, "news": news_items}

    except Exception as e:
        return {"quote": None, "news": [], "error": str(e)}