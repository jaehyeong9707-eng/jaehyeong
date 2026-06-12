import calendar
import base64
import csv
import io
import json
import os
import re
import sqlite3
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

from flask import (
    Flask,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from ocr_config import configure_pytesseract, get_ocr_status as load_ocr_status


SOURCE_DIR = Path(__file__).resolve().parent
LAUNCH_DIR = Path.cwd()

if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
    RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR))
else:
    BASE_DIR = SOURCE_DIR
    RESOURCE_DIR = SOURCE_DIR

os.chdir(BASE_DIR)

DATABASE = BASE_DIR / "instance" / "consumption.db"

FIXED_CATEGORIES = ["월세", "관리비", "통신비", "보험", "구독료"]
VARIABLE_CATEGORIES = ["식비", "카페", "쇼핑", "교통", "여가", "배달", "편의점"]
OTHER_CATEGORIES = ["문화", "생활", "의료", "교육", "기타"]
CATEGORIES = FIXED_CATEGORIES + VARIABLE_CATEGORIES + OTHER_CATEGORIES
PAYMENT_METHODS = ["현금", "체크카드", "신용카드", "계좌이체", "간편결제", "기타"]

SORT_OPTIONS = {
    "latest": ("최신순", "spent_on DESC, id DESC"),
    "oldest": ("오래된순", "spent_on ASC, id ASC"),
    "amount_desc": ("금액 큰 순", "amount DESC, spent_on DESC, id DESC"),
    "amount_asc": ("금액 작은 순", "amount ASC, spent_on DESC, id DESC"),
}

AUTO_CATEGORY_RULES = {
    "카페": ["스타벅스", "투썸", "투썸플레이스", "메가커피", "이디야", "컴포즈", "빽다방"],
    "편의점": ["GS25", "CU", "씨유", "세븐일레븐", "이마트24", "미니스톱"],
    "배달": ["배달의민족", "요기요", "쿠팡이츠", "배민"],
    "쇼핑": ["쿠팡", "11번가", "무신사", "지그재그", "네이버쇼핑", "G마켓"],
    "교통": ["버스", "지하철", "택시", "카카오택시", "티머니"],
    "식비": ["식당", "김밥", "분식", "학식", "학생식당", "맥도날드", "버거킹", "순대", "국밥"],
    "생활": ["이마트", "마트", "다이소"],
    "구독료": ["넷플릭스", "유튜브", "스포티파이", "멜론", "웨이브", "티빙"],
    "통신비": ["SKT", "KT", "LG유플러스", "통신"],
    "월세": ["월세", "임대료"],
    "관리비": ["관리비"],
    "보험": ["보험"],
    "의료": ["약국", "병원", "의원", "치과"],
}

CSV_EXTENSIONS = {".csv"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
UPLOAD_EXTENSIONS = CSV_EXTENSIONS | IMAGE_EXTENSIONS
OPENAI_VISION_MODEL = os.environ.get("OPENAI_VISION_MODEL", "gpt-4.1")
GEMINI_VISION_MODEL = os.environ.get("GEMINI_VISION_MODEL", "gemini-2.5-flash")


app = Flask(
    __name__,
    template_folder=str(RESOURCE_DIR / "templates"),
    static_folder=str(RESOURCE_DIR / "static"),
)
app.config["SECRET_KEY"] = "dev-secret-key"
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024


@app.template_filter("won")
def format_won(value):
    return f"{int(value or 0):,}원"


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DATABASE)
        g.db.row_factory = sqlite3.Row
    return g.db


def init_db():
    DATABASE.parent.mkdir(exist_ok=True)

    db = sqlite3.connect(DATABASE)
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS expenses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            spent_on TEXT NOT NULL,
            amount INTEGER NOT NULL,
            place TEXT NOT NULL,
            category TEXT NOT NULL,
            payment_method TEXT NOT NULL,
            memo TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS budgets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT NOT NULL UNIQUE,
            monthly_limit INTEGER NOT NULL DEFAULT 0,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    ensure_expense_columns(db)
    seed_budget_categories(db)
    db.commit()
    db.close()


def ensure_expense_columns(db):
    columns = {row[1] for row in db.execute("PRAGMA table_info(expenses)").fetchall()}

    if "place" not in columns:
        db.execute("ALTER TABLE expenses ADD COLUMN place TEXT NOT NULL DEFAULT '미입력'")

    if "payment_method" not in columns:
        db.execute(
            "ALTER TABLE expenses ADD COLUMN payment_method TEXT NOT NULL DEFAULT '미입력'"
        )

    budget_columns = {row[1] for row in db.execute("PRAGMA table_info(budgets)").fetchall()}
    if "source" not in budget_columns:
        db.execute("ALTER TABLE budgets ADD COLUMN source TEXT NOT NULL DEFAULT 'manual'")


def seed_budget_categories(db):
    for category in CATEGORIES:
        db.execute(
            "INSERT OR IGNORE INTO budgets (category, monthly_limit) VALUES (?, 0)",
            (category,),
        )


@app.teardown_appcontext
def close_db(error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def classify_category(place):
    text = (place or "").lower()
    for category, keywords in AUTO_CATEGORY_RULES.items():
        for keyword in keywords:
            if keyword.lower() in text:
                return category
    return "기타"


def classify_expense_type(category):
    if category in FIXED_CATEGORIES:
        return "고정지출"
    if category in VARIABLE_CATEGORIES:
        return "변동지출"
    return "기타"


def detect_payment_method(text):
    source = (text or "").lower()
    if "체크" in source:
        return "체크카드"
    if "신용" in source or "카드" in source:
        return "신용카드"
    if "현금" in source:
        return "현금"
    if "이체" in source:
        return "계좌이체"
    if "페이" in source or "pay" in source or "간편" in source:
        return "간편결제"
    return ""


def get_ocr_status():
    return load_ocr_status(BASE_DIR)


def get_openai_api_key():
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if api_key:
        return api_key

    key_files = [
        LAUNCH_DIR / "openai_api_key.txt",
        BASE_DIR / "openai_api_key.txt",
        BASE_DIR.parent / "openai_api_key.txt",
        BASE_DIR.parent.parent / "openai_api_key.txt",
        SOURCE_DIR / "openai_api_key.txt",
    ]
    seen = set()
    for key_file in key_files:
        key_file = key_file.resolve()
        if key_file in seen:
            continue
        seen.add(key_file)
        if key_file.exists():
            for line in key_file.read_text(encoding="utf-8").splitlines():
                candidate = line.strip()
                if not candidate or candidate.startswith("#"):
                    continue
                if candidate.lower().startswith(("paste", "sk-...")):
                    continue
                return candidate

    return ""


def get_gemini_api_key():
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if api_key:
        return api_key

    key_files = [
        LAUNCH_DIR / "gemini_api_key.txt",
        BASE_DIR / "gemini_api_key.txt",
        BASE_DIR.parent / "gemini_api_key.txt",
        BASE_DIR.parent.parent / "gemini_api_key.txt",
        SOURCE_DIR / "gemini_api_key.txt",
    ]
    seen = set()
    for key_file in key_files:
        key_file = key_file.resolve()
        if key_file in seen:
            continue
        seen.add(key_file)
        if key_file.exists():
            for line in key_file.read_text(encoding="utf-8").splitlines():
                candidate = line.strip()
                if not candidate or candidate.startswith("#"):
                    continue
                if candidate.lower().startswith(("paste", "your-", "AIza...".lower())):
                    continue
                return candidate

    return ""


def get_openai_status():
    return {
        "available": bool(get_openai_api_key()),
        "model": OPENAI_VISION_MODEL,
    }


def get_gemini_status():
    return {
        "available": bool(get_gemini_api_key()),
        "model": GEMINI_VISION_MODEL,
    }


def build_ocr_config(ocr_status, page_segmentation_mode):
    parts = []
    tessdata = ocr_status.get("tessdata")
    if tessdata:
        tessdata_path = Path(tessdata)
        try:
            tessdata_path = tessdata_path.relative_to(Path.cwd())
        except ValueError:
            pass
        parts.extend(["--tessdata-dir", str(tessdata_path)])
    parts.extend(["--psm", str(page_segmentation_mode)])
    return " ".join(parts)


def validate_expense_form(form):
    errors = {}
    data = {
        "spent_on": form.get("spent_on", "").strip(),
        "amount": form.get("amount", "").strip().replace(",", ""),
        "place": form.get("place", "").strip(),
        "category": form.get("category", "").strip(),
        "payment_method": form.get("payment_method", "").strip(),
        "memo": form.get("memo", "").strip(),
    }

    if not data["spent_on"]:
        errors["spent_on"] = "소비한 날짜를 선택해주세요."
    else:
        try:
            datetime.strptime(data["spent_on"], "%Y-%m-%d")
        except ValueError:
            errors["spent_on"] = "날짜 형식이 올바르지 않습니다. 예: 2026-04-17"

    if not data["place"]:
        errors["place"] = "사용처를 입력해주세요. 예: 학생식당, 편의점"

    if not data["category"] and data["place"]:
        data["category"] = classify_category(data["place"])

    if data["category"] not in CATEGORIES:
        errors["category"] = "카테고리를 선택해주세요."

    if data["payment_method"] not in PAYMENT_METHODS:
        errors["payment_method"] = "결제수단을 선택해주세요."

    if not data["amount"]:
        errors["amount"] = "금액을 입력해주세요."
    elif not data["amount"].isdigit():
        errors["amount"] = "금액은 숫자만 입력해주세요. 예: 12000"
    else:
        data["amount"] = int(data["amount"])
        if data["amount"] <= 0:
            errors["amount"] = "금액은 1원 이상이어야 합니다."

    return data, errors


def get_expense_or_404(expense_id):
    expense = get_db().execute(
        """
        SELECT id, spent_on, amount, place, category, payment_method, memo, created_at
        FROM expenses
        WHERE id = ?
        """,
        (expense_id,),
    ).fetchone()

    if expense is None:
        abort(404)

    return expense


def get_category_summary():
    return get_db().execute(
        """
        SELECT category, COUNT(*) AS count, COALESCE(SUM(amount), 0) AS total_amount
        FROM expenses
        GROUP BY category
        ORDER BY total_amount DESC, count DESC, category ASC
        """
    ).fetchall()


def get_monthly_summary():
    return get_db().execute(
        """
        SELECT substr(spent_on, 1, 7) AS month, COALESCE(SUM(amount), 0) AS total_amount
        FROM expenses
        GROUP BY substr(spent_on, 1, 7)
        ORDER BY month ASC
        """
    ).fetchall()


def get_available_months(selected_month=None):
    rows = get_db().execute(
        """
        SELECT substr(spent_on, 1, 7) AS month
        FROM expenses
        GROUP BY substr(spent_on, 1, 7)
        ORDER BY month DESC
        """
    ).fetchall()
    months = [row["month"] for row in rows]
    for month in [selected_month, get_previous_month_date().strftime("%Y-%m"), date.today().strftime("%Y-%m")]:
        if month and month not in months:
            months.append(month)
    return sorted(months, reverse=True)


def get_month_category_summary(month_key):
    return get_db().execute(
        """
        SELECT category, COUNT(*) AS count, COALESCE(SUM(amount), 0) AS total_amount
        FROM expenses
        WHERE substr(spent_on, 1, 7) = ?
        GROUP BY category
        ORDER BY total_amount DESC
        """,
        (month_key,),
    ).fetchall()


def get_monthly_category_stack():
    monthly_rows = get_monthly_summary()
    month_labels = [row["month"] for row in monthly_rows[-6:]]
    if not month_labels:
        return {"labels": [], "datasets": []}

    category_rows = get_db().execute(
        """
        SELECT category, COALESCE(SUM(amount), 0) AS total_amount
        FROM expenses
        WHERE substr(spent_on, 1, 7) IN ({})
        GROUP BY category
        ORDER BY total_amount DESC
        LIMIT 6
        """.format(",".join("?" for _ in month_labels)),
        month_labels,
    ).fetchall()
    categories = [row["category"] for row in category_rows]

    value_rows = get_db().execute(
        """
        SELECT substr(spent_on, 1, 7) AS month, category, COALESCE(SUM(amount), 0) AS total_amount
        FROM expenses
        WHERE substr(spent_on, 1, 7) IN ({})
        GROUP BY substr(spent_on, 1, 7), category
        """.format(",".join("?" for _ in month_labels)),
        month_labels,
    ).fetchall()
    value_map = {(row["month"], row["category"]): row["total_amount"] for row in value_rows}

    return {
        "labels": month_labels,
        "datasets": [
            {
                "label": category,
                "data": [value_map.get((month, category), 0) for month in month_labels],
            }
            for category in categories
        ],
    }


def build_month_category_insights(month_key, rows):
    total = sum(row["total_amount"] for row in rows)
    count = sum(row["count"] for row in rows)
    top = rows[0] if rows else None
    top_share = round((top["total_amount"] / total) * 100, 1) if top and total else 0
    return {
        "month": month_key,
        "total": total,
        "count": count,
        "top_category": top,
        "top_share": top_share,
    }


def get_type_summary():
    rows = get_db().execute("SELECT category, amount FROM expenses").fetchall()
    summary = {
        "고정지출": {"count": 0, "total_amount": 0},
        "변동지출": {"count": 0, "total_amount": 0},
        "기타": {"count": 0, "total_amount": 0},
    }
    for row in rows:
        expense_type = classify_expense_type(row["category"])
        summary[expense_type]["count"] += 1
        summary[expense_type]["total_amount"] += row["amount"]
    return summary


def get_period_total(days):
    start_date = date.today() - timedelta(days=days - 1)
    return get_db().execute(
        """
        SELECT COUNT(*) AS count, COALESCE(SUM(amount), 0) AS total_amount
        FROM expenses
        WHERE spent_on >= ?
        """,
        (start_date.isoformat(),),
    ).fetchone()


def get_budget_status():
    current_month = date.today().strftime("%Y-%m")
    budgets = get_db().execute(
        "SELECT category, monthly_limit, source FROM budgets ORDER BY category ASC"
    ).fetchall()
    spent_rows = get_db().execute(
        """
        SELECT category, COALESCE(SUM(amount), 0) AS spent_amount
        FROM expenses
        WHERE substr(spent_on, 1, 7) = ?
        GROUP BY category
        """,
        (current_month,),
    ).fetchall()
    spent_map = {row["category"]: row["spent_amount"] for row in spent_rows}

    result = []
    for budget in budgets:
        limit = budget["monthly_limit"]
        source = budget["source"] or "manual"
        spent = spent_map.get(budget["category"], 0)
        usage_rate = round((spent / limit) * 100, 1) if limit else 0
        if limit and usage_rate >= 100:
            status = "danger"
            message = "예산 초과"
        elif limit and usage_rate >= 80:
            status = "warning"
            message = "예산 주의"
        elif limit:
            status = "safe"
            message = "정상"
        else:
            status = "empty"
            message = "미설정"
        result.append(
            {
                "category": budget["category"],
                "monthly_limit": limit,
                "source": source,
                "source_label": get_budget_source_label(source),
                "spent_amount": spent,
                "usage_rate": usage_rate,
                "status": status,
                "message": message,
            }
        )
    return result


def get_budget_source_label(source):
    labels = {
        "manual": "직접 설정",
        "average": "전월 기록 기반",
        "ai": "AI 추천",
        "template": "기본 추천",
    }
    return labels.get(source or "manual", "직접 설정")


DEFAULT_BUDGET_TEMPLATE = {
    "식비": 250000,
    "카페": 60000,
    "의류": 100000,
    "교통": 70000,
    "여가": 100000,
    "배달": 120000,
    "편의점": 70000,
    "문화": 50000,
    "생활": 120000,
    "의료": 50000,
    "교육": 50000,
    "기타": 70000,
}


def round_budget_amount(value):
    if isinstance(value, str):
        value = re.sub(r"[^0-9]", "", value)
    value = max(int(value or 0), 0)
    if value <= 0:
        return 0
    return int(round(value / 10000) * 10000)


def get_template_budget(category):
    return DEFAULT_BUDGET_TEMPLATE.get(category, 50000)


def get_previous_month_date(reference_date=None):
    reference_date = reference_date or date.today()
    return shift_month(reference_date.replace(day=1), -1)


def get_average_budget_recommendations():
    previous_month = get_previous_month_date()
    last_day = calendar.monthrange(previous_month.year, previous_month.month)[1]
    start_date = previous_month
    end_date = date(previous_month.year, previous_month.month, last_day)
    rows = get_db().execute(
        """
        SELECT category, COALESCE(SUM(amount), 0) AS total_amount
        FROM expenses
        WHERE spent_on BETWEEN ? AND ?
        GROUP BY category
        """,
        (start_date.isoformat(), end_date.isoformat()),
    ).fetchall()

    totals = {row["category"]: row["total_amount"] for row in rows}

    recommendations = {}
    for category in CATEGORIES:
        total = totals.get(category, 0)
        if total:
            recommendations[category] = round_budget_amount(total * 1.1)
        else:
            recommendations[category] = get_template_budget(category)
    return recommendations


def build_ai_budget_prompt(recent_rows, average_recommendations):
    payload = {
        "categories": CATEGORIES,
        "recent_expenses": [
            {
                "date": row["spent_on"],
                "category": row["category"],
                "place": row["place"],
                "amount": row["amount"],
                "payment_method": row["payment_method"],
            }
            for row in recent_rows
        ],
        "previous_month_recommendations": average_recommendations,
    }
    return (
        "You are a budgeting assistant for a Korean personal spending analysis app. "
        "Recommend this month's budget for each category in Korean won. "
        "Prioritize the previous month's category totals. If a category has no previous-month spending, use the provided default recommendation. "
        "Return only JSON with a budgets object whose keys are category names and values are non-negative integers. "
        f"Input data: {json.dumps(payload, ensure_ascii=False)}"
    )


def get_ai_budget_recommendations():
    api_key = get_gemini_api_key()
    if not api_key:
        return None, "Gemini API 키가 설정되어 있지 않습니다. gemini_api_key.txt를 확인해주세요."

    previous_month = get_previous_month_date()
    last_day = calendar.monthrange(previous_month.year, previous_month.month)[1]
    start_date = previous_month
    end_date = date(previous_month.year, previous_month.month, last_day)
    recent_rows = get_db().execute(
        """
        SELECT spent_on, amount, place, category, payment_method
        FROM expenses
        WHERE spent_on BETWEEN ? AND ?
        ORDER BY spent_on DESC, id DESC
        LIMIT 120
        """,
        (start_date.isoformat(), end_date.isoformat()),
    ).fetchall()
    average_recommendations = get_average_budget_recommendations()

    payload = {
        "contents": [{"parts": [{"text": build_ai_budget_prompt(recent_rows, average_recommendations)}]}],
        "generationConfig": {"responseMimeType": "application/json"},
    }
    request_body = json.dumps(payload).encode("utf-8")
    api_request = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_VISION_MODEL}:generateContent",
        data=request_body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
    )

    try:
        with urllib.request.urlopen(api_request, timeout=30) as response:
            response_payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        return None, f"Gemini 추천 예산 요청 실패: HTTP {error.code} {detail[:200]}"
    except Exception as error:
        return None, f"Gemini 추천 예산 요청 실패: {error}"

    output_text = ""
    for candidate in response_payload.get("candidates", []):
        for part in candidate.get("content", {}).get("parts", []):
            output_text += part.get("text", "")

    try:
        parsed = json.loads(output_text)
    except json.JSONDecodeError:
        return None, "Gemini 추천 예산 응답을 읽을 수 없습니다."

    raw_budgets = parsed.get("budgets", parsed)
    recommendations = {}
    for category in CATEGORIES:
        value = raw_budgets.get(category, average_recommendations.get(category, 0))
        recommendations[category] = round_budget_amount(value)

    return recommendations, "Gemini가 최근 소비 기록을 바탕으로 추천 예산을 만들었습니다."


def save_budget_values(values, source):
    db = get_db()
    for category in CATEGORIES:
        db.execute(
            """
            INSERT INTO budgets (category, monthly_limit, source, updated_at)
            VALUES (?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(category) DO UPDATE SET
                monthly_limit = excluded.monthly_limit,
                source = excluded.source,
                updated_at = CURRENT_TIMESTAMP
            """,
            (category, int(values.get(category, 0)), source),
        )
    db.commit()


def parse_calendar_month(value):
    if not value:
        return date.today().replace(day=1)

    try:
        return datetime.strptime(value, "%Y-%m").date().replace(day=1)
    except ValueError:
        return date.today().replace(day=1)


def shift_month(month_date, offset):
    month_index = month_date.year * 12 + (month_date.month - 1) + offset
    year = month_index // 12
    month = month_index % 12 + 1
    return date(year, month, 1)


def get_expense_calendar(display_month=None):
    today = date.today()
    month_date = display_month or today.replace(day=1)
    year = month_date.year
    month = month_date.month
    start_date = date(year, month, 1)
    last_day = calendar.monthrange(year, month)[1]
    end_date = date(year, month, last_day)

    rows = get_db().execute(
        """
        SELECT id, spent_on, amount, place, category, payment_method
        FROM expenses
        WHERE spent_on BETWEEN ? AND ?
        ORDER BY spent_on ASC, id ASC
        """,
        (start_date.isoformat(), end_date.isoformat()),
    ).fetchall()

    by_date = {}
    for row in rows:
        day = row["spent_on"]
        by_date.setdefault(day, {"total": 0, "count": 0, "expenses": []})
        by_date[day]["total"] += row["amount"]
        by_date[day]["count"] += 1
        by_date[day]["expenses"].append(row)

    weeks = []
    for week in calendar.Calendar(firstweekday=6).monthdatescalendar(year, month):
        week_days = []
        for day in week:
            iso = day.isoformat()
            day_data = by_date.get(iso, {"total": 0, "count": 0, "expenses": []})
            week_days.append(
                {
                    "date": iso,
                    "day": day.day,
                    "in_month": day.month == month,
                    "is_today": day == today,
                    "total": day_data["total"],
                    "count": day_data["count"],
                    "expenses": day_data["expenses"],
                }
            )
        weeks.append(week_days)

    selected_date = (
        today.isoformat()
        if today.year == year and today.month == month
        else start_date.isoformat()
    )
    if selected_date not in by_date and by_date:
        selected_date = max(by_date.keys())

    previous_month = shift_month(start_date, -1)
    next_month = shift_month(start_date, 1)
    current_month = today.replace(day=1)

    return {
        "year": year,
        "month": month,
        "month_key": start_date.strftime("%Y-%m"),
        "previous_month": previous_month.strftime("%Y-%m"),
        "next_month": next_month.strftime("%Y-%m"),
        "current_month": current_month.strftime("%Y-%m"),
        "is_current_month": start_date == current_month,
        "label": f"{year}년 {month}월",
        "weekday_labels": ["일", "월", "화", "수", "목", "금", "토"],
        "weeks": weeks,
        "selected_date": selected_date,
        "month_total": sum(item["total"] for item in by_date.values()),
        "active_days": len(by_date),
    }


def build_feedback(summary, category_summary, type_summary, period_30, budget_status):
    feedback = []
    total = summary["total_amount"] or 0

    if summary["count"] == 0:
        return ["소비 데이터를 입력하면 맞춤형 피드백이 표시됩니다."]

    if category_summary:
        top = category_summary[0]
        feedback.append(f"이번 기간 가장 많은 지출은 {top['category']}입니다.")

    cafe_total = next(
        (row["total_amount"] for row in category_summary if row["category"] == "카페"), 0
    )
    if total and cafe_total / total >= 0.2:
        feedback.append("카페 지출 비중이 높습니다. 작은 소비가 자주 반복되는지 확인해보세요.")

    fixed_total = type_summary["고정지출"]["total_amount"]
    if total and fixed_total / total >= 0.5:
        feedback.append("고정지출 비율이 높습니다. 매달 반복되는 비용을 점검해보세요.")

    if period_30["total_amount"] >= 500000:
        feedback.append("최근 30일 소비가 많은 편입니다. 예산과 비교해보세요.")

    over_budget = [item for item in budget_status if item["status"] == "danger"]
    if over_budget:
        feedback.append("예산을 초과한 카테고리가 있습니다.")

    if not feedback:
        feedback.append("현재 소비 흐름은 안정적입니다. 데이터를 더 쌓으면 분석이 더 정확해집니다.")

    return feedback


def build_dashboard_data(calendar_month=None, analysis_month=None):
    db = get_db()
    summary = db.execute(
        "SELECT COUNT(*) AS count, COALESCE(SUM(amount), 0) AS total_amount FROM expenses"
    ).fetchone()
    average = round(summary["total_amount"] / summary["count"]) if summary["count"] else 0
    recent_expense = db.execute(
        """
        SELECT id, spent_on, amount, place, category, payment_method
        FROM expenses
        ORDER BY spent_on DESC, id DESC
        LIMIT 1
        """
    ).fetchone()
    recent_expenses = db.execute(
        """
        SELECT id, spent_on, amount, place, category, payment_method
        FROM expenses
        ORDER BY spent_on DESC, id DESC
        LIMIT 5
        """
    ).fetchall()
    category_summary = get_category_summary()
    monthly_summary = get_monthly_summary()
    if analysis_month:
        selected_analysis_month = parse_calendar_month(analysis_month).strftime("%Y-%m")
    else:
        selected_analysis_month = get_previous_month_date().strftime("%Y-%m")
    month_category_summary = get_month_category_summary(selected_analysis_month)
    month_category_insights = build_month_category_insights(
        selected_analysis_month, month_category_summary
    )
    monthly_category_stack = get_monthly_category_stack()
    type_summary = get_type_summary()
    period_7 = get_period_total(7)
    period_30 = get_period_total(30)
    budget_status = get_budget_status()
    expense_calendar = get_expense_calendar(parse_calendar_month(calendar_month))
    feedback = build_feedback(
        summary, category_summary, type_summary, period_30, budget_status
    )

    chart_data = {
        "category": {
            "labels": [row["category"] for row in category_summary],
            "values": [row["total_amount"] for row in category_summary],
        },
        "monthly": {
            "labels": [row["month"] for row in monthly_summary],
            "values": [row["total_amount"] for row in monthly_summary],
        },
        "type": {
            "labels": list(type_summary.keys()),
            "values": [value["total_amount"] for value in type_summary.values()],
        },
        "monthCategory": {
            "labels": [row["category"] for row in month_category_summary],
            "values": [row["total_amount"] for row in month_category_summary],
        },
        "monthlyCategoryStack": monthly_category_stack,
    }

    return {
        "summary": summary,
        "average": average,
        "recent_expense": recent_expense,
        "recent_expenses": recent_expenses,
        "category_summary": category_summary,
        "monthly_summary": monthly_summary,
        "available_months": get_available_months(selected_analysis_month),
        "selected_analysis_month": selected_analysis_month,
        "month_category_summary": month_category_summary,
        "month_category_insights": month_category_insights,
        "type_summary": type_summary,
        "period_7": period_7,
        "period_30": period_30,
        "top_category": category_summary[0] if category_summary else None,
        "budget_status": budget_status,
        "expense_calendar": expense_calendar,
        "feedback": feedback,
        "chart_data": chart_data,
    }


def normalize_amount(value):
    return re.sub(r"[^0-9]", "", value or "")


def normalize_date(value):
    original = (value or "").strip()
    full_match = re.search(
        r"(\d{4})\s*[년./-]\s*(\d{1,2})\s*[월./-]\s*(\d{1,2})\s*일?",
        original,
    )
    if full_match:
        year, month, day = map(int, full_match.groups())
        try:
            return date(year, month, day).isoformat()
        except ValueError:
            return ""

    korean_match = re.search(r"(\d{1,2})\s*월\s*(\d{1,2})\s*일", original)
    if korean_match:
        current_year = date.today().year
        month, day = map(int, korean_match.groups())
        try:
            return date(current_year, month, day).isoformat()
        except ValueError:
            return ""

    raw = original
    raw = raw.replace("년", "-").replace("월", "-").replace("일", "")
    raw = " ".join(raw.split())
    candidates = [
        ("%Y-%m-%d", raw),
        ("%Y.%m.%d", raw),
        ("%Y/%m/%d", raw),
        ("%Y-%m-%d", raw.replace(".", "-").replace("/", "-")),
    ]
    for fmt, candidate in candidates:
        try:
            return datetime.strptime(candidate, fmt).date().isoformat()
        except ValueError:
            pass

    match = re.search(r"(\d{1,2})\s*[./-]\s*(\d{1,2})", raw)
    if match:
        current_year = date.today().year
        month, day = int(match.group(1)), int(match.group(2))
        try:
            return date(current_year, month, day).isoformat()
        except ValueError:
            return ""
    return ""


def make_preview_row(spent_on="", amount="", place="", category="", payment_method="", memo=""):
    place = (place or "").strip()
    category = (category or "").strip() or classify_category(place)
    return {
        "spent_on": normalize_date(spent_on) or spent_on,
        "amount": normalize_amount(str(amount)),
        "place": place,
        "category": category if category in CATEGORIES else "기타",
        "payment_method": payment_method if payment_method in PAYMENT_METHODS else "",
        "memo": (memo or "").strip(),
    }


def clear_generated_memo(row):
    row = dict(row)
    memo = (row.get("memo") or "").strip()
    generated_prefixes = (
        "원본:",
        "원본 OCR:",
        "source:",
        "time:",
        "GPT image extraction",
        "붙여넣기 입력",
    )
    if any(memo.startswith(prefix) for prefix in generated_prefixes):
        row["memo"] = ""
    return row


def parse_csv_upload(uploaded_file):
    raw_bytes = uploaded_file.stream.read()
    text = None
    for encoding in ["utf-8-sig", "cp949", "euc-kr"]:
        try:
            text = raw_bytes.decode(encoding)
            break
        except UnicodeDecodeError:
            pass
    if text is None:
        raise ValueError("CSV 파일 인코딩을 읽을 수 없습니다. UTF-8 또는 CP949 CSV로 저장해 다시 업로드해주세요.")

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("CSV 첫 줄에 컬럼명이 필요합니다.")

    required = {"spent_on", "amount", "place"}
    if not required.issubset(set(reader.fieldnames)):
        raise ValueError("CSV에는 spent_on, amount, place 컬럼이 필요합니다.")

    rows = []
    for row in reader:
        rows.append(
            make_preview_row(
                spent_on=row.get("spent_on", ""),
                amount=row.get("amount", ""),
                place=row.get("place", ""),
                category=row.get("category", ""),
                payment_method=row.get("payment_method", ""),
                memo=row.get("memo", ""),
            )
        )
    return rows, "CSV에서 소비 내역을 추출했습니다. 저장 전 내용을 확인해주세요."


def extract_text_from_image(uploaded_file):
    try:
        from PIL import Image
        from PIL import ImageEnhance
        from PIL import ImageFilter
        import pytesseract
    except ImportError:
        return "", "이미지 OCR 모듈이 설치되어 있지 않아 자동 텍스트 추출은 건너뛰었습니다."

    ocr_status = configure_pytesseract(pytesseract, BASE_DIR)
    if not ocr_status["available"]:
        return "", ocr_status["message"]

    try:
        image = Image.open(uploaded_file.stream)
        image = image.convert("L")
        width, height = image.size
        if width < 1400:
            ratio = 1400 / max(width, 1)
            image = image.resize((int(width * ratio), int(height * ratio)))
        image = ImageEnhance.Contrast(image).enhance(1.8)
        image = image.filter(ImageFilter.SHARPEN)

        text = ""
        for page_segmentation_mode in [6, 4, 11]:
            config = build_ocr_config(ocr_status, page_segmentation_mode)
            extracted = pytesseract.image_to_string(image, lang="kor+eng", config=config)
            if extracted.strip():
                text = extracted
                break
    except Exception as error:
        return "", f"이미지 OCR 처리 중 문제가 발생했습니다: {error}"

    return text, "이미지에서 텍스트를 추출했습니다. OCR 결과는 꼭 미리보기에서 확인해주세요."


def image_upload_to_data_url(uploaded_file, extension):
    uploaded_file.stream.seek(0)
    image_bytes = uploaded_file.stream.read()
    uploaded_file.stream.seek(0)

    mime_types = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
    }

    if extension == ".bmp":
        try:
            from PIL import Image
        except ImportError as error:
            raise RuntimeError("BMP image conversion requires Pillow.") from error

        with Image.open(io.BytesIO(image_bytes)) as image:
            converted = io.BytesIO()
            image.convert("RGB").save(converted, format="PNG")
            image_bytes = converted.getvalue()
            mime_type = "image/png"
    else:
        mime_type = mime_types.get(extension, "image/png")

    encoded = base64.b64encode(image_bytes).decode("ascii")
    return f"data:{mime_type};base64,{encoded}"


def image_upload_to_inline_data(uploaded_file, extension):
    uploaded_file.stream.seek(0)
    image_bytes = uploaded_file.stream.read()
    uploaded_file.stream.seek(0)

    mime_types = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
    }

    if extension == ".bmp":
        try:
            from PIL import Image
        except ImportError as error:
            raise RuntimeError("BMP image conversion requires Pillow.") from error

        with Image.open(io.BytesIO(image_bytes)) as image:
            converted = io.BytesIO()
            image.convert("RGB").save(converted, format="PNG")
            image_bytes = converted.getvalue()
            mime_type = "image/png"
    else:
        mime_type = mime_types.get(extension, "image/png")

    return {
        "mimeType": mime_type,
        "data": base64.b64encode(image_bytes).decode("ascii"),
    }


def parse_openai_json_rows(output_text):
    text = (output_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)

    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"(\{.*\}|\[.*\])", text, re.DOTALL)
        if not match:
            return []
        payload = json.loads(match.group(1))

    if isinstance(payload, dict):
        items = payload.get("transactions") or payload.get("rows") or []
    elif isinstance(payload, list):
        items = payload
    else:
        items = []

    rows = []
    for item in items:
        if not isinstance(item, dict):
            continue

        spent_on = item.get("spent_on") or item.get("date") or ""
        amount = item.get("amount") or item.get("price") or ""
        place = item.get("place") or item.get("merchant") or item.get("store") or ""
        payment_method = item.get("payment_method") or ""
        if payment_method not in PAYMENT_METHODS:
            payment_method = detect_payment_method(payment_method) or ""
        row = make_preview_row(
            spent_on=spent_on,
            amount=amount,
            place=place,
            category=item.get("category") or "",
            payment_method=payment_method,
            memo="",
        )
        if row["spent_on"] and row["amount"] and row["place"]:
            rows.append(row)

    return rows


def build_ai_transaction_prompt():
    category_list = ", ".join(CATEGORIES)
    payment_method_list = ", ".join(PAYMENT_METHODS)
    return (
        "You are the image-to-import engine for a Korean personal spending-pattern analysis app. "
        "Your job is not OCR transcription. Your job is to understand the screenshot layout and return only real spending rows "
        "in the exact columns used by the app.\n\n"
        "App columns:\n"
        "- spent_on: purchase date as YYYY-MM-DD\n"
        "- place: merchant/store name only\n"
        "- amount: spent amount as a positive integer\n"
        "- category: one app category\n"
        "- payment_method: one app payment method\n"
        "- memo: always an empty string\n\n"
        f"Allowed category values: {category_list}\n"
        f"Allowed payment_method values: {payment_method_list}\n\n"
        "Extraction rules:\n"
        "1. Extract only visible purchase/payment transaction rows.\n"
        "2. Each visual row has one merchant, one date/time, and one amount. Merge those into one transaction.\n"
        "3. Never make a separate transaction from a date/time line.\n"
        "4. Never use a year such as 2026 as an amount.\n"
        "5. Ignore app title, card name, card number lines like 본인 1536, 신용/일시불 description lines by themselves, icons, bullets, scrollbars, buttons, balances, ads, and headers.\n"
        "6. If a row says 신용 or 일시불, choose 신용카드. If it says 체크, choose 체크카드. If unsure in a card-app screenshot, choose 신용카드.\n"
        "7. Infer category for the app: restaurants/fast food/noodles/kimbap/burger -> 식비; coffee/cafe -> 카페; convenience store -> 편의점; market/mart/daily goods -> 생활; transport -> 교통; shopping/online store -> 쇼핑; subscriptions -> 구독료; medical -> 의료; education/school -> 교육; otherwise 기타.\n"
        "8. Preserve Korean merchant names, but remove obvious OCR garbage such as isolated punctuation, bullets, W/₩ symbols, and duplicated date fragments.\n"
        "9. Return JSON only."
    )


def build_transaction_schema():
    return {
        "type": "object",
        "properties": {
            "transactions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "spent_on": {"type": "string"},
                        "place": {"type": "string"},
                        "amount": {"type": "integer"},
                        "category": {"type": "string", "enum": CATEGORIES},
                        "payment_method": {"type": "string", "enum": PAYMENT_METHODS},
                        "memo": {"type": "string"},
                    },
                    "required": [
                        "spent_on",
                        "place",
                        "amount",
                        "category",
                        "payment_method",
                        "memo",
                    ],
                },
            }
        },
        "required": ["transactions"],
    }


def extract_transactions_with_gemini_image(uploaded_file, extension):
    api_key = get_gemini_api_key()
    if not api_key:
        return [], "Gemini 이미지 분석용 API 키가 설정되어 있지 않습니다. 프로젝트 폴더에 gemini_api_key.txt를 만들거나 GEMINI_API_KEY 환경변수를 설정해주세요."

    inline_data = image_upload_to_inline_data(uploaded_file, extension)
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": build_ai_transaction_prompt()},
                    {"inline_data": inline_data},
                ]
            }
        ],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": build_transaction_schema(),
        },
    }
    request_body = json.dumps(payload).encode("utf-8")
    api_request = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_VISION_MODEL}:generateContent",
        data=request_body,
        method="POST",
        headers={
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
        },
    )

    try:
        with urllib.request.urlopen(api_request, timeout=60) as response:
            response_payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        return [], f"Gemini image analysis failed: HTTP {error.code} {detail[:300]}"
    except Exception as error:
        return [], f"Gemini image analysis failed: {error}"

    output_text = ""
    for candidate in response_payload.get("candidates", []):
        for part in candidate.get("content", {}).get("parts", []):
            output_text += part.get("text", "")

    try:
        rows = parse_openai_json_rows(output_text)
    except (json.JSONDecodeError, TypeError, ValueError) as error:
        return [], f"Gemini image analysis returned unreadable JSON: {error}"

    if not rows:
        return [], "Gemini image analysis did not find transaction rows."

    return rows, "Gemini 이미지 분석으로 소비내역을 추출했습니다. 저장 전 미리보기에서 확인해주세요."


def extract_transactions_with_openai_image(uploaded_file, extension):
    api_key = get_openai_api_key()
    if not api_key:
        return [], "GPT 이미지 분석용 API 키가 설정되어 있지 않습니다. 프로젝트 폴더에 openai_api_key.txt를 만들거나 OPENAI_API_KEY 환경변수를 설정해주세요."

    data_url = image_upload_to_data_url(uploaded_file, extension)
    category_list = ", ".join(CATEGORIES)
    payment_method_list = ", ".join(PAYMENT_METHODS)
    prompt = (
        "You are the image-to-import engine for a Korean personal spending-pattern analysis app. "
        "Your job is not OCR transcription. Your job is to understand the screenshot layout and return only real spending rows "
        "in the exact columns used by the app.\n\n"
        "App columns:\n"
        "- spent_on: purchase date as YYYY-MM-DD\n"
        "- place: merchant/store name only\n"
        "- amount: spent amount as a positive integer\n"
        "- category: one app category\n"
        "- payment_method: one app payment method\n"
        "- memo: always an empty string\n\n"
        f"Allowed category values: {category_list}\n"
        f"Allowed payment_method values: {payment_method_list}\n\n"
        "Extraction rules:\n"
        "1. Extract only visible purchase/payment transaction rows.\n"
        "2. Each visual row has one merchant, one date/time, and one amount. Merge those into one transaction.\n"
        "3. Never make a separate transaction from a date/time line.\n"
        "4. Never use a year such as 2026 as an amount.\n"
        "5. Ignore app title, card name, card number lines like 본인 1536, 신용/일시불 description lines by themselves, icons, bullets, scrollbars, buttons, balances, ads, and headers.\n"
        "6. If a row says 신용 or 일시불, choose 신용카드. If it says 체크, choose 체크카드. If unsure in a card-app screenshot, choose 신용카드.\n"
        "7. Infer category for the app: restaurants/fast food/noodles/kimbap/burger -> 식비; coffee/cafe -> 카페; convenience store -> 편의점; market/mart/daily goods -> 생활; transport -> 교통; shopping/online store -> 쇼핑; subscriptions -> 구독료; medical -> 의료; education/school -> 교육; otherwise 기타.\n"
        "8. Preserve Korean merchant names, but remove obvious OCR garbage such as isolated punctuation, bullets, W/₩ symbols, and duplicated date fragments.\n"
        "9. Return JSON only."
    )
    transaction_schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "transactions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "spent_on": {"type": "string"},
                        "place": {"type": "string"},
                        "amount": {"type": "integer"},
                        "category": {"type": "string", "enum": CATEGORIES},
                        "payment_method": {"type": "string", "enum": PAYMENT_METHODS},
                        "memo": {"type": "string"},
                    },
                    "required": [
                        "spent_on",
                        "place",
                        "amount",
                        "category",
                        "payment_method",
                        "memo",
                    ],
                },
            }
        },
        "required": ["transactions"],
    }
    payload = {
        "model": OPENAI_VISION_MODEL,
        "input": [
            {
                "role": "user",
                "content": [
                    {"type": "input_text", "text": prompt},
                    {"type": "input_image", "image_url": data_url, "detail": "high"},
                ],
            }
        ],
        "text": {
            "format": {
                "type": "json_schema",
                "name": "consumption_pattern_import",
                "strict": True,
                "schema": transaction_schema,
            }
        },
    }
    request_body = json.dumps(payload).encode("utf-8")
    api_request = urllib.request.Request(
        "https://api.openai.com/v1/responses",
        data=request_body,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
    )

    try:
        with urllib.request.urlopen(api_request, timeout=60) as response:
            response_payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        return [], f"OpenAI image analysis failed: HTTP {error.code} {detail[:300]}"
    except Exception as error:
        return [], f"OpenAI image analysis failed: {error}"

    output_text = response_payload.get("output_text", "")
    if not output_text:
        for item in response_payload.get("output", []):
            for content in item.get("content", []):
                if content.get("type") == "output_text":
                    output_text += content.get("text", "")

    try:
        rows = parse_openai_json_rows(output_text)
    except (json.JSONDecodeError, TypeError, ValueError) as error:
        return [], f"OpenAI image analysis returned unreadable JSON: {error}"

    if not rows:
        return [], "OpenAI image analysis did not find transaction rows."

    return rows, "GPT image analysis extracted transactions. Please review before saving."


def parse_transactions_from_text(text):
    def clean_ocr_line(line):
        replacements = {
            "₩": "원",
            "￦": "원",
            "O": "0",
            "o": "0",
        }
        cleaned = line.strip()
        for old, new in replacements.items():
            cleaned = cleaned.replace(old, new)
        return " ".join(cleaned.split())

    def find_date_in_line(line):
        patterns = [
            r"\d{4}\s*[년./-]\s*\d{1,2}\s*[월./-]\s*\d{1,2}\s*일?",
            r"\d{1,2}\s*월\s*\d{1,2}\s*일",
            r"\d{1,2}\s*[./-]\s*\d{1,2}",
        ]
        for pattern in patterns:
            match = re.search(pattern, line)
            if match:
                return match.group(0), normalize_date(match.group(0))
        return "", ""

    def find_amount_in_line(line):
        matches = []
        pattern = r"(?:[₩￦\\]|(?<![A-Za-z])W)\s*(\d{1,3}(?:,\d{3})+|\d{4,})|(\d{1,3}(?:,\d{3})+|\d{4,})\s*원"
        for match in re.finditer(pattern, line):
            raw_amount = match.group(1) or match.group(2)
            if raw_amount:
                matches.append((match.group(0), raw_amount))

        if not matches:
            for match in re.finditer(r"\d{1,3}(?:,\d{3})+", line):
                matches.append((match.group(0), match.group(0)))

        amounts = [normalize_amount(match[1]) for match in matches]
        amounts = [amount for amount in amounts if amount and int(amount) > 0]
        if not amounts:
            return "", ""
        amount_text = matches[-1][0]
        amount = amounts[-1]
        if int(amount) >= 50000 and amount.endswith("02") and re.search(r"\d2[!lI|]?$", line.strip()):
            amount = amount[:-1]
        return amount_text, amount

    def is_payment_detail_line(line):
        text = (line or "").strip()
        if not text:
            return False

        has_payment_words = any(
            word in text
            for word in ["본인", "신용", "체크", "일시불", "할부", "카드", "승인"]
        )
        has_store_marker = "@" in text
        has_won_marker = "원" in text
        digit_groups = re.findall(r"\d+", text)

        if has_payment_words and not has_store_marker and not has_won_marker:
            return True

        if len(digit_groups) == 1 and digit_groups[0].endswith("1536"):
            return True

        return False

    def payment_method_from_detail(line):
        payment_method = detect_payment_method(line)
        if payment_method:
            return payment_method
        if "일시불" in line or "할부" in line:
            return "신용카드"
        return ""

    def clean_place(line, date_text, amount_text):
        place = line
        for token in [date_text, amount_text]:
            if token:
                place = place.replace(token, " ")
        if "@" in place:
            place = place.split("@", 1)[1]
        place = re.sub(r"\d{1,2}:\d{2}", " ", place)
        place = re.sub(r"(?<![A-Za-z])W\s*$", " ", place)
        place = re.sub(r"승인|결제|출금|입금|이용|카드|체크|신용|현금|잔액|원|취소", " ", place)
        place = re.sub(r"\b[AIS]+\b", " ", place)
        place = re.sub(r"[\"'“”‘’=ㅋㅎ!ㅣ|<>]", " ", place)
        place = re.sub(r"\b\d+\b\s*$", " ", place)
        place = re.sub(r"[-+]", " ", place)
        place = re.sub(r"\s+", " ", place).strip(" -·|")
        return place

    rows = []
    current_date = ""
    pending_place = ""
    pending_row_needs_date = False
    lines = [clean_ocr_line(line) for line in (text or "").splitlines()]

    for clean_line in lines:
        if not clean_line:
            continue

        date_text, parsed_date = find_date_in_line(clean_line)
        amount_text, amount = find_amount_in_line(clean_line)

        if parsed_date and not amount and pending_row_needs_date and rows:
            rows[-1]["spent_on"] = parsed_date
            pending_row_needs_date = False
            current_date = parsed_date
            continue
        elif parsed_date:
            current_date = parsed_date

        if is_payment_detail_line(clean_line):
            payment_method = payment_method_from_detail(clean_line)
            if payment_method and rows and not rows[-1]["payment_method"]:
                rows[-1]["payment_method"] = payment_method
            continue

        if not amount:
            if not parsed_date and len(clean_line) >= 2:
                pending_place = clean_line
            continue

        spent_on = parsed_date or current_date or date.today().isoformat()
        place = clean_place(clean_line, date_text, amount_text)
        if not place or place.isdigit():
            place = pending_place or "미확인 사용처"
        payment_method = detect_payment_method(clean_line)

        rows.append(
            make_preview_row(
                spent_on=spent_on,
                amount=amount,
                place=place,
                payment_method=payment_method,
                memo="",
            )
        )
        pending_row_needs_date = not parsed_date
        pending_place = ""

    if not rows and text:
        amount_text, amount = find_amount_in_line(text)
        first_line = next((line for line in lines if line), "")
        date_text, parsed_date = find_date_in_line(text)
        rows.append(
            make_preview_row(
                spent_on=parsed_date or date.today().isoformat(),
                amount=amount,
                place=clean_place(first_line, date_text, amount_text) or "미확인 사용처",
                payment_method=detect_payment_method(text),
                memo="",
            )
        )
    return rows


def parse_pasted_text_upload(text):
    def clean_line(line):
        return " ".join((line or "").strip().split())

    def is_payment_detail(line):
        detail_words = ["본인", "신용", "체크", "일시불", "할부", "카드", "승인"]
        text = line or ""
        return any(word in text for word in detail_words)

    def find_amount(line):
        if is_payment_detail(line) and "원" not in (line or ""):
            return "", ""

        match = re.search(r"(\d{1,3}(?:[,\.]\d{3})+|\d+)\s*원", line or "")
        if not match:
            return "", ""
        raw = match.group(0)
        return raw, normalize_amount(raw)

    def looks_like_place(line):
        if not line:
            return False
        if find_amount(line)[1] or normalize_date(line):
            return False
        ignored_words = ["이용안내", "승인", "일시불", "할부", "본인", "카드", "포인트", "신용", "체크"]
        return not any(word in line for word in ignored_words)

    rows = []
    current = {"spent_on": "", "amount": "", "place": "", "payment_method": ""}
    lines = [clean_line(line) for line in (text or "").splitlines()]

    def flush_current():
        if current["amount"] and current["place"]:
            rows.append(
                make_preview_row(
                    spent_on=current["spent_on"] or date.today().isoformat(),
                    amount=current["amount"],
                    place=current["place"],
                    payment_method=current["payment_method"] or "신용카드",
                    memo="",
                )
            )
            current.update({"spent_on": "", "amount": "", "place": "", "payment_method": ""})

    for line in lines:
        if not line:
            flush_current()
            continue

        date_text, parsed_date = "", normalize_date(line)
        if parsed_date:
            if current["amount"] and current["place"] and current["spent_on"]:
                flush_current()
            current["spent_on"] = parsed_date

        amount_text, amount = find_amount(line)
        if amount:
            if current["amount"] and current["place"]:
                flush_current()
            current["amount"] = amount

        payment_method = detect_payment_method(line)
        if payment_method:
            current["payment_method"] = payment_method
        elif "일시불" in line or "할부" in line:
            current["payment_method"] = "신용카드"

        place_line = line
        if amount_text:
            place_line = place_line.replace(amount_text, " ")
        place_line = re.sub(r"\d{1,2}:\d{2}", " ", place_line)
        place_line = re.sub(r"일시불|할부|승인|취소", " ", place_line)
        place_line = clean_line(place_line)

        if looks_like_place(place_line):
            if current["amount"] and current["place"]:
                flush_current()
            current["place"] = place_line

    flush_current()

    if not rows:
        rows = parse_transactions_from_text(text)

    return rows, "붙여넣은 텍스트에서 소비 내역을 추출했습니다. 저장 전 내용을 확인해주세요."


def save_preview_rows(form):
    saved_count = 0
    errors = {}
    rows = []
    try:
        row_count = int(form.get("row_count", 0))
    except (TypeError, ValueError):
        row_count = 0
    db = get_db()

    for index in range(row_count):
        if form.get(f"include_{index}") != "on":
            continue

        row_form = {
            "spent_on": form.get(f"spent_on_{index}", ""),
            "amount": form.get(f"amount_{index}", ""),
            "place": form.get(f"place_{index}", ""),
            "category": form.get(f"category_{index}", ""),
            "payment_method": form.get(f"payment_method_{index}", ""),
            "memo": clear_generated_memo({"memo": form.get(f"memo_{index}", "")})["memo"],
        }
        data, row_errors = validate_expense_form(row_form)
        rows.append(data)
        if row_errors:
            errors[index] = row_errors
            continue

        db.execute(
            """
            INSERT INTO expenses
                (spent_on, amount, place, category, payment_method, memo)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                data["spent_on"],
                data["amount"],
                data["place"],
                data["category"],
                data["payment_method"],
                data["memo"],
            ),
        )
        saved_count += 1

    if errors:
        db.rollback()
        return saved_count, errors, rows

    db.commit()
    return saved_count, errors, rows


@app.route("/")
def index():
    data = build_dashboard_data(request.args.get("month"))
    return render_template("index.html", **data)


@app.route("/analysis")
def analysis():
    data = build_dashboard_data(analysis_month=request.args.get("month"))
    return render_template("analysis.html", **data)


@app.route("/expenses")
def expense_list():
    filters = {
        "q": request.args.get("q", "").strip(),
        "category": request.args.get("category", "").strip(),
        "payment_method": request.args.get("payment_method", "").strip(),
        "sort": request.args.get("sort", "latest").strip(),
    }

    if filters["sort"] not in SORT_OPTIONS:
        filters["sort"] = "latest"

    where_clauses = []
    params = []

    if filters["q"]:
        where_clauses.append("(place LIKE ? OR category LIKE ? OR memo LIKE ?)")
        keyword = f"%{filters['q']}%"
        params.extend([keyword, keyword, keyword])

    if filters["category"] in CATEGORIES:
        where_clauses.append("category = ?")
        params.append(filters["category"])
    else:
        filters["category"] = ""

    if filters["payment_method"] in PAYMENT_METHODS:
        where_clauses.append("payment_method = ?")
        params.append(filters["payment_method"])
    else:
        filters["payment_method"] = ""

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    order_sql = SORT_OPTIONS[filters["sort"]][1]

    db = get_db()
    expenses = db.execute(
        f"""
        SELECT id, spent_on, amount, place, category, payment_method, memo, created_at
        FROM expenses
        {where_sql}
        ORDER BY {order_sql}
        """,
        params,
    ).fetchall()
    filtered_summary = db.execute(
        f"""
        SELECT COUNT(*) AS count, COALESCE(SUM(amount), 0) AS total_amount
        FROM expenses
        {where_sql}
        """,
        params,
    ).fetchone()

    return render_template(
        "expense_list.html",
        expenses=expenses,
        filters=filters,
        filtered_summary=filtered_summary,
        categories=CATEGORIES,
        payment_methods=PAYMENT_METHODS,
        sort_options=SORT_OPTIONS,
    )


@app.route("/expenses/new", methods=["GET", "POST"])
def new_expense():
    expense = {
        "spent_on": date.today().isoformat(),
        "amount": "",
        "place": "",
        "category": "",
        "payment_method": "",
        "memo": "",
    }
    errors = {}

    if request.method == "POST":
        expense, errors = validate_expense_form(request.form)

        if not errors:
            db = get_db()
            db.execute(
                """
                INSERT INTO expenses
                    (spent_on, amount, place, category, payment_method, memo)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    expense["spent_on"],
                    expense["amount"],
                    expense["place"],
                    expense["category"],
                    expense["payment_method"],
                    expense["memo"],
                ),
            )
            db.commit()
            flash("소비 내역이 추가되었습니다.")
            return redirect(url_for("expense_list"))

    return render_template(
        "expense_form.html",
        expense=expense,
        errors=errors,
        categories=CATEGORIES,
        payment_methods=PAYMENT_METHODS,
        auto_category_rules=json.dumps(AUTO_CATEGORY_RULES, ensure_ascii=False),
        form_title="소비 내역 추가",
        submit_label="추가하기",
        help_text="사용처를 입력하면 일부 항목은 카테고리가 자동 추천됩니다.",
    )


@app.route("/expenses/<int:expense_id>/edit", methods=["GET", "POST"])
def edit_expense(expense_id):
    expense = get_expense_or_404(expense_id)
    errors = {}

    if request.method == "POST":
        expense, errors = validate_expense_form(request.form)

        if not errors:
            db = get_db()
            db.execute(
                """
                UPDATE expenses
                SET spent_on = ?,
                    amount = ?,
                    place = ?,
                    category = ?,
                    payment_method = ?,
                    memo = ?
                WHERE id = ?
                """,
                (
                    expense["spent_on"],
                    expense["amount"],
                    expense["place"],
                    expense["category"],
                    expense["payment_method"],
                    expense["memo"],
                    expense_id,
                ),
            )
            db.commit()
            flash("소비 내역이 수정되었습니다.")
            return redirect(url_for("expense_list"))

    return render_template(
        "expense_form.html",
        expense=expense,
        errors=errors,
        categories=CATEGORIES,
        payment_methods=PAYMENT_METHODS,
        auto_category_rules=json.dumps(AUTO_CATEGORY_RULES, ensure_ascii=False),
        form_title="소비 내역 수정",
        submit_label="수정하기",
        help_text="자동 추천된 카테고리도 직접 수정할 수 있습니다.",
    )


@app.route("/expenses/<int:expense_id>/delete", methods=["POST"])
def delete_expense(expense_id):
    get_expense_or_404(expense_id)

    db = get_db()
    db.execute("DELETE FROM expenses WHERE id = ?", (expense_id,))
    db.commit()
    flash("소비 내역이 삭제되었습니다.")

    return redirect(url_for("expense_list"))


@app.route("/budgets", methods=["GET", "POST"])
def budgets():
    if request.method == "POST":
        action = request.form.get("action", "manual")

        if action == "average":
            save_budget_values(get_average_budget_recommendations(), "average")
            flash("최근 소비 기록 기반 추천 예산을 적용했습니다.")
            return redirect(url_for("budgets"))

        if action == "ai":
            recommendations, message = get_ai_budget_recommendations()
            if recommendations is None:
                flash(message)
                return redirect(url_for("budgets"))
            save_budget_values(recommendations, "ai")
            flash(message)
            return redirect(url_for("budgets"))

        values = {}
        for category in CATEGORIES:
            raw_value = request.form.get(category, "0").replace(",", "").strip()
            if not raw_value:
                raw_value = "0"
            if not raw_value.isdigit():
                flash(f"{category} 예산은 숫자만 입력해주세요.")
                return redirect(url_for("budgets"))
            values[category] = int(raw_value)
        save_budget_values(values, "manual")
        flash("카테고리별 예산이 저장되었습니다.")
        return redirect(url_for("budgets"))

    return render_template(
        "budgets.html",
        budget_status=get_budget_status(),
        gemini_status=get_gemini_status(),
    )


@app.route("/upload", methods=["GET", "POST"])
def upload_csv():
    if request.method == "POST":
        pasted_text = request.form.get("paste_text", "").strip()
        uploaded_file = request.files.get("upload_file")
        if pasted_text:
            rows, message = parse_pasted_text_upload(pasted_text)
            if not rows:
                flash("붙여넣은 텍스트에서 소비 내역을 찾지 못했습니다. 금액, 날짜, 사용처가 포함되어 있는지 확인해주세요.")
                return redirect(url_for("upload_csv"))

            session["upload_preview_rows"] = rows
            session["upload_preview_meta"] = {
                "filename": "붙여넣기 입력",
                "source_type": "텍스트",
                "message": message,
            }
            return redirect(url_for("upload_preview"))

        if not uploaded_file or uploaded_file.filename == "":
            flash("붙여넣을 텍스트를 입력하거나 업로드할 파일을 선택해주세요.")
            return redirect(url_for("upload_csv"))

        extension = Path(uploaded_file.filename).suffix.lower()
        if extension not in UPLOAD_EXTENSIONS:
            flash("CSV 또는 이미지 파일만 업로드할 수 있습니다.")
            return redirect(url_for("upload_csv"))

        try:
            if extension in CSV_EXTENSIONS:
                rows, message = parse_csv_upload(uploaded_file)
                source_type = "CSV"
            else:
                use_local_ocr = request.form.get("use_local_ocr") == "on"
                rows, message = extract_transactions_with_gemini_image(uploaded_file, extension)
                source_type = "Gemini 이미지"
                if not rows:
                    if not use_local_ocr:
                        flash(message)
                        flash("Gemini 이미지 분석을 사용할 수 없습니다. gemini_api_key.txt를 설정하거나, 업로드 화면에서 기존 OCR 사용을 선택해주세요.")
                        return redirect(url_for("upload_csv"))
                    raw_text, message = extract_text_from_image(uploaded_file)
                    rows = parse_transactions_from_text(raw_text)
                    source_type = "이미지 OCR"
                if not rows:
                    flash(message)
                    flash("자동으로 분리된 거래 내역이 없습니다. OCR 엔진 설치 상태와 스크린샷 선명도를 확인한 뒤 다시 업로드해주세요.")
                    return redirect(url_for("upload_csv"))
        except (UnicodeDecodeError, ValueError) as error:
            flash(str(error))
            return redirect(url_for("upload_csv"))

        session["upload_preview_rows"] = rows
        session["upload_preview_meta"] = {
            "filename": uploaded_file.filename,
            "source_type": source_type,
            "message": message,
        }
        return redirect(url_for("upload_preview"))

    session.pop("upload_preview_rows", None)
    session.pop("upload_preview_meta", None)
    return render_template(
        "upload_csv.html",
        ocr_status=get_ocr_status(),
        openai_status=get_openai_status(),
        gemini_status=get_gemini_status(),
    )


@app.route("/upload/preview", methods=["GET", "POST"])
def upload_preview():
    rows = session.get("upload_preview_rows", [])
    meta = session.get("upload_preview_meta", {})
    if not rows:
        flash("미리보기할 업로드 데이터가 없습니다. 파일을 먼저 업로드해주세요.")
        return redirect(url_for("upload_csv"))

    if request.method == "GET":
        rows = [clear_generated_memo(row) for row in rows]
        session["upload_preview_rows"] = rows

    if request.method == "POST":
        saved_count, errors, edited_rows = save_preview_rows(request.form)
        if errors:
            flash("저장하지 못한 항목이 있습니다. 빨간 안내 문구를 확인해주세요.")
            edited_rows = [clear_generated_memo(row) for row in edited_rows]
            return render_template(
                "upload_preview.html",
                rows=edited_rows,
                errors=errors,
                meta=meta,
                categories=CATEGORIES,
                payment_methods=PAYMENT_METHODS,
            )

        session.pop("upload_preview_rows", None)
        session.pop("upload_preview_meta", None)
        flash(f"검수한 소비 내역 {saved_count}건을 저장했습니다.")
        return redirect(url_for("expense_list"))

    return render_template(
        "upload_preview.html",
        rows=rows,
        errors={},
        meta=meta,
        categories=CATEGORIES,
        payment_methods=PAYMENT_METHODS,
    )


if __name__ == "__main__":
    init_db()
    app.run(debug=True, use_reloader=False)
