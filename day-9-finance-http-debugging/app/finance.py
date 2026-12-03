from dataclasses import dataclass
from datetime import datetime
import threading
import uuid


DEFAULT_BUDGETS: dict[str, int] = {
    "groceries": 50000,      # $500.00
    "dining": 20000,         # $200.00
    "utilities": 15000,      # $150.00
    "transport": 12000,      # $120.00
    "housing": 120000,       # $1,200.00
    "entertainment": 10000,  # $100.00
    "other": 10000,          # $100.00
}

CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "groceries": ("grocery", "groceries", "supermarket", "trader joe", "whole foods", "aldi", "mart"),
    "dining": ("cafe", "coffee", "restaurant", "pizza", "burger", "dining", "lunch", "dinner"),
    "utilities": ("electric", "water", "gas bill", "internet", "fiber", "utility", "power"),
    "transport": ("uber", "lyft", "metro", "bus", "train", "fuel", "petrol", "parking", "flight"),
    "housing": ("rent", "mortgage", "hoa", "lease"),
    "entertainment": ("cinema", "movie", "concert", "netflix", "spotify", "game"),
}

WARNING_THRESHOLD_RATIO = 0.80


class FinanceError(Exception):
    status_code = 400


class ValidationError(FinanceError):
    status_code = 400


class NotFoundError(FinanceError):
    status_code = 404


def categorize_expense(description: str, explicit_category: str | None = None) -> str:
    if explicit_category is not None and explicit_category.strip():
        normalized = explicit_category.strip().lower()
        if normalized not in DEFAULT_BUDGETS:
            allowed = ", ".join(sorted(DEFAULT_BUDGETS))
            raise ValidationError(f"Unsupported category '{explicit_category}'. Allowed: {allowed}")
        return normalized

    lowered = description.lower()
    for category, keywords in CATEGORY_KEYWORDS.items():
        if any(keyword in lowered for keyword in keywords):
            return category
    return "other"


def validate_month(month_str: str) -> str:
    try:
        datetime.strptime(month_str, "%Y-%m")
    except ValueError as exc:
        raise ValidationError("Invalid month format. Expected YYYY-MM.") from exc
    return month_str


def validate_date(date_str: str) -> str:
    try:
        datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError as exc:
        raise ValidationError("Invalid date format. Expected YYYY-MM-DD.") from exc
    return date_str


@dataclass(frozen=True)
class BudgetStatus:
    category: str
    month: str
    limit_cents: int
    spent_cents: int
    remaining_cents: int
    utilization_pct: float
    alert_level: str | None
    alert_message: str | None

    def to_dict(self) -> dict:
        return {
            "category": self.category,
            "month": self.month,
            "limit_cents": self.limit_cents,
            "spent_cents": self.spent_cents,
            "remaining_cents": self.remaining_cents,
            "utilization_pct": self.utilization_pct,
            "alert_level": self.alert_level,
            "alert_message": self.alert_message,
        }


class FinanceTracker:
    """Thread-safe in-memory expense tracker with auto-categorization and budget alerts."""

    def __init__(self, initial_budgets: dict[str, int] | None = None) -> None:
        self._lock = threading.Lock()
        self._budgets = dict(initial_budgets or DEFAULT_BUDGETS)
        self._expenses: list[dict] = []

    def _compute_budget_status(self, month: str, category: str) -> BudgetStatus:
        limit_cents = self._budgets[category]
        spent_cents = sum(
            item["amount_cents"]
            for item in self._expenses
            if item["month"] == month and item["category"] == category
        )
        remaining_cents = limit_cents - spent_cents
        utilization_pct = round((spent_cents / limit_cents) * 100, 1) if limit_cents > 0 else 100.0

        alert_level: str | None = None
        alert_message: str | None = None
        if spent_cents > limit_cents:
            over_cents = spent_cents - limit_cents
            alert_level = "exceeded"
            alert_message = (
                f"{category} budget exceeded by ${over_cents / 100:.2f} "
                f"(${spent_cents / 100:.2f} / ${limit_cents / 100:.2f})."
            )
        elif limit_cents > 0 and (spent_cents / limit_cents) >= WARNING_THRESHOLD_RATIO:
            alert_level = "warning"
            alert_message = (
                f"{category} budget reached {utilization_pct:.1f}% "
                f"(${spent_cents / 100:.2f} / ${limit_cents / 100:.2f})."
            )

        return BudgetStatus(
            category=category,
            month=month,
            limit_cents=limit_cents,
            spent_cents=spent_cents,
            remaining_cents=remaining_cents,
            utilization_pct=utilization_pct,
            alert_level=alert_level,
            alert_message=alert_message,
        )

    def add_expense(
        self,
        description: str,
        amount_cents: object,
        date_str: str,
        category: str | None = None,
    ) -> dict:
        if not isinstance(description, str) or not description.strip():
            raise ValidationError("description must be a non-empty string.")
        if isinstance(amount_cents, bool) or not isinstance(amount_cents, int):
            raise ValidationError("amount_cents must be an integer number of cents.")
        if amount_cents <= 0:
            raise ValidationError("amount_cents must be greater than zero.")

        clean_date = validate_date(date_str)
        month = clean_date[:7]
        resolved_category = categorize_expense(description, category)

        with self._lock:
            expense = {
                "id": uuid.uuid4().hex[:10],
                "description": description.strip(),
                "amount_cents": amount_cents,
                "date": clean_date,
                "month": month,
                "category": resolved_category,
            }
            self._expenses.append(expense)
            budget_status = self._compute_budget_status(month, resolved_category)

        return {
            "expense": expense,
            "budget_status": budget_status.to_dict(),
        }

    def list_expenses(self, month: str | None = None, category: str | None = None) -> list[dict]:
        if month is not None:
            validate_month(month)
        if category is not None and category not in self._budgets:
            raise ValidationError(f"Unsupported category '{category}'.")

        with self._lock:
            return [
                dict(item)
                for item in self._expenses
                if (month is None or item["month"] == month)
                and (category is None or item["category"] == category)
            ]

    def get_budgets(self, month: str) -> dict:
        clean_month = validate_month(month)
        with self._lock:
            statuses = [
                self._compute_budget_status(clean_month, cat).to_dict()
                for cat in sorted(self._budgets)
            ]
        alerts = [item for item in statuses if item["alert_level"] is not None]
        return {
            "month": clean_month,
            "budgets": statuses,
            "alerts": alerts,
        }

    def update_budget(self, category: str, limit_cents: object) -> dict:
        clean_category = category.strip().lower()
        if clean_category not in self._budgets:
            raise NotFoundError(f"Budget category '{category}' not found.")
        if isinstance(limit_cents, bool) or not isinstance(limit_cents, int) or limit_cents <= 0:
            raise ValidationError("limit_cents must be a positive integer.")

        with self._lock:
            self._budgets[clean_category] = limit_cents
            return {"category": clean_category, "limit_cents": limit_cents}
