from apscheduler.schedulers.asyncio import AsyncIOScheduler
from supabase import create_client
import os
from datetime import date, datetime
from dotenv import load_dotenv

load_dotenv()

def get_supabase():
    return create_client(os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_SERVICE_KEY"))

def start_scheduler():
    scheduler = AsyncIOScheduler()
    scheduler.add_job(daily_jobs, "cron", hour=0, minute=5)
    scheduler.start()

async def daily_jobs():
    sb = get_supabase()
    print(f"[Scheduler] Running daily jobs at {datetime.now().isoformat()}")

    try:
        await process_expenses(sb)
    except Exception as e:
        print(f"[Scheduler] Error in process_expenses: {e}")

    users_res = sb.table("savings_accounts").select("user_id, workspace_id").execute()
    seen = set()
    unique_users = []
    for u in users_res.data:
        key = (u["user_id"], u.get("workspace_id"))
        if key not in seen:
            seen.add(key)
            unique_users.append({"user_id": u["user_id"], "workspace_id": u.get("workspace_id")})

    for u in unique_users:
        uid = u["user_id"]
        wid = u["workspace_id"]
        await take_daily_snapshot(sb, uid, wid)
        await check_matured_savings(sb, uid, wid)
        await apply_flexible_daily_interest(sb, uid)


async def process_expenses(sb):
    """
    Handles two types of expenses:
    1. One-time expenses with deduct_from_balance=true — deduct on their expense_date
    2. Recurring monthly expenses — deduct on same day each month and create new expense row
    """
    today = date.today()
    today_str = today.isoformat()
    today_day = today.day
    print(f"[Scheduler] Processing expenses for {today_str}")

    # --- ONE-TIME EXPENSES: deduct on their expense_date ---
    try:
        one_time = sb.table("expenses")\
            .select("*")\
            .eq("deduct_from_balance", True)\
            .eq("is_recurring", False)\
            .eq("is_processed", False)\
            .lte("expense_date", today_str)\
            .execute()

        for expense in (one_time.data or []):
            try:
                await _deduct_and_mark(sb, expense, today_str, is_new_row=False)
            except Exception as e:
                print(f"[Scheduler] Error processing one-time expense {expense.get('id')}: {e}")

    except Exception as e:
        print(f"[Scheduler] Error fetching one-time expenses: {e}")

    # --- RECURRING EXPENSES: run on same day each month ---
    try:
        recurring = sb.table("expenses")\
            .select("*")\
            .eq("is_recurring", True)\
            .eq("recurrence_interval", "monthly")\
            .execute()

        for expense in (recurring.data or []):
            try:
                expense_day = int(expense["expense_date"].split("-")[2])
                if expense_day != today_day:
                    continue

                # Skip if we already created a row for today
                existing = sb.table("expenses")\
                    .select("id")\
                    .eq("workspace_id", expense["workspace_id"])\
                    .eq("expense_date", today_str)\
                    .eq("category", expense["category"])\
                    .eq("amount", expense["amount"])\
                    .eq("is_recurring", False)\
                    .eq("is_processed", True)\
                    .execute()

                if existing.data:
                    print(f"[Scheduler] Recurring already processed today: {expense['category']} workspace {expense['workspace_id']}")
                    continue

                await _deduct_and_mark(sb, expense, today_str, is_new_row=True)

            except Exception as e:
                print(f"[Scheduler] Error processing recurring expense {expense.get('id')}: {e}")

    except Exception as e:
        print(f"[Scheduler] Error fetching recurring expenses: {e}")


async def _deduct_and_mark(sb, expense: dict, today_str: str, is_new_row: bool):
    """
    Deducts from balance (if deduct_from_balance=true and account exists),
    inserts a new expense row for recurring ones, marks the expense as processed.
    """
    amount = float(expense["amount"])
    account_id = expense.get("account_id")
    deduct = expense.get("deduct_from_balance", False)
    user_id = expense["user_id"]
    workspace_id = expense["workspace_id"]
    label = expense.get("description") or expense["category"]

    account = None
    new_balance = None

    if deduct and account_id:
        acc_res = sb.table("checking_accounts")\
            .select("*")\
            .eq("id", account_id)\
            .execute()

        if acc_res.data:
            account = acc_res.data[0]
            current_balance = float(account["balance"])

            if current_balance < amount:
                # Insufficient balance — notify and skip deduction
                sb.table("notifications").insert({
                    "user_id": user_id,
                    "workspace_id": workspace_id,
                    "title": "Expense Failed — Insufficient Balance",
                    "message": f"Could not process expense '{label}' of {amount:.2f} {expense['currency']} — insufficient balance in {account['bank_name']} {account['account_name']}.",
                    "type": "alert",
                    "is_read": False,
                }).execute()

                # Still mark one-time as processed so we don't retry forever
                if not is_new_row:
                    sb.table("expenses")\
                        .update({"is_processed": True})\
                        .eq("id", expense["id"])\
                        .execute()
                return

            new_balance = round(current_balance - amount, 2)

            sb.table("checking_accounts")\
                .update({"balance": new_balance})\
                .eq("id", account_id)\
                .execute()

            sb.table("checking_history").insert({
                "account_id": account_id,
                "user_id": user_id,
                "old_balance": current_balance,
                "new_balance": new_balance,
                "change_reason": f"Expense — {label}",
                "updated_by_name": "Scheduler",
                "recorded_at": datetime.now().isoformat(),
            }).execute()

    if is_new_row:
        # Create a new expense row for this month's recurring entry
        sb.table("expenses").insert({
            "workspace_id": workspace_id,
            "user_id": user_id,
            "account_id": account_id,
            "amount": amount,
            "currency": expense["currency"],
            "category": expense["category"],
            "description": expense.get("description"),
            "expense_date": today_str,
            "deduct_from_balance": deduct,
            "is_recurring": False,
            "recurrence_interval": None,
            "is_processed": True,
            "added_by_name": "Scheduler (Auto)",
        }).execute()
    else:
        # Mark original one-time expense as processed
        sb.table("expenses")\
            .update({"is_processed": True})\
            .eq("id", expense["id"])\
            .execute()

    # Send success notification
    account_info = f" from {account['bank_name']} {account['account_name']}" if account else ""
    deducted_info = " — balance deducted" if deduct and new_balance is not None else ""
    recurring_info = " (recurring monthly)" if is_new_row else ""

    sb.table("notifications").insert({
        "user_id": user_id,
        "workspace_id": workspace_id,
        "title": "Expense Processed",
        "message": f"'{label}' ({expense['category']}) — {amount:.2f} {expense['currency']} recorded{account_info}{deducted_info}{recurring_info}.",
        "type": "info",
        "is_read": False,
    }).execute()

    print(f"[Scheduler] Processed expense: {label} {amount} {expense['currency']} workspace {workspace_id}")


async def take_daily_snapshot(sb, uid: str, wid: str):
    try:
        savings = sb.table("savings_accounts")\
            .select("*")\
            .eq("user_id", uid)\
            .execute()

        savings_total = sum(float(s["balance"]) for s in savings.data)

        checking = sb.table("checking_accounts")\
            .select("balance, currency")\
            .eq("workspace_id", wid)\
            .eq("is_active", True)\
            .execute()

        checking_total = sum(float(a["balance"]) for a in (checking.data or []))

        sb.table("earnings_snapshots").upsert({
            "user_id": uid,
            "workspace_id": wid,
            "snapshot_date": str(date.today()),
            "savings_total": round(savings_total, 2),
            "checking_total": round(checking_total, 2),
            "net_worth": round(savings_total + checking_total, 2),
        }).execute()

    except Exception as e:
        print(f"[Scheduler] Error taking snapshot for {uid}: {e}")


async def check_matured_savings(sb, uid: str, wid: str):
    today = date.today().isoformat()
    try:
        matured = sb.table("savings_accounts")\
            .select("*")\
            .eq("user_id", uid)\
            .eq("matured", False)\
            .not_.is_("lock_end_date", "null")\
            .not_.is_("linked_account_id", "null")\
            .lte("lock_end_date", today)\
            .neq("lock_period", "flexible")\
            .execute()

        for savings in matured.data:
            lock_period = savings.get("lock_period", "flexible")
            months_map = {"1month": 1, "3months": 3, "6months": 6, "1year": 12}
            months = months_map.get(lock_period, 0)
            interest_rate = float(savings.get("interest_rate", 0)) / 100
            balance = float(savings.get("balance", 0))
            interest_earned = round(balance * interest_rate * (months / 12), 2)
            total_return = round(balance + interest_earned, 2)

            checking = sb.table("checking_accounts")\
                .select("*")\
                .eq("id", savings["linked_account_id"])\
                .execute()

            if not checking.data:
                continue

            checking_acc = checking.data[0]
            new_balance = round(float(checking_acc["balance"]) + total_return, 2)

            sb.table("checking_accounts")\
                .update({"balance": new_balance})\
                .eq("id", checking_acc["id"])\
                .execute()

            sb.table("savings_accounts")\
                .update({"matured": True})\
                .eq("id", savings["id"])\
                .execute()

            sb.table("notifications").insert({
                "user_id": uid,
                "workspace_id": wid,
                "title": "Savings Account Matured",
                "message": (
                    f"Your savings '{savings['account_name']}' at {savings['bank_name']} matured. "
                    f"{balance:,.2f} {savings.get('currency', 'USD')} principal + "
                    f"{interest_earned:,.2f} interest = {total_return:,.2f} "
                    f"has been added to {checking_acc['account_name']}."
                ),
                "type": "success",
                "is_read": False,
            }).execute()

    except Exception as e:
        print(f"[Scheduler] Error checking maturity for {uid}: {e}")


async def apply_flexible_daily_interest(sb, uid: str):
    try:
        flexible = sb.table("savings_accounts")\
            .select("*")\
            .eq("user_id", uid)\
            .eq("lock_period", "flexible")\
            .eq("matured", False)\
            .execute()

        for savings in flexible.data:
            interest_rate = float(savings.get("interest_rate", 0))
            if interest_rate <= 0:
                continue

            balance = float(savings.get("balance", 0))
            daily_rate = interest_rate / 100 / 365
            daily_interest = round(balance * daily_rate, 6)

            if daily_interest <= 0:
                continue

            new_balance = round(balance + daily_interest, 6)

            sb.table("savings_accounts")\
                .update({"balance": new_balance})\
                .eq("id", savings["id"])\
                .execute()

    except Exception as e:
        print(f"[Scheduler] Error applying flexible interest for {uid}: {e}")