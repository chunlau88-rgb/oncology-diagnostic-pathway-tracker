from datetime import date
from typing import Literal

from pydantic import BaseModel


DEMO_WATCH_DAYS = 21
DEMO_REVIEW_DAYS = 28


class WaitingTimeSnapshot(BaseModel):
    status: Literal["unknown", "open", "watch", "over_28_days", "communicated"]
    days: int | None = None


def parse_iso_date(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = date.fromisoformat(value.strip())
    except ValueError:
        return None
    return parsed if parsed.isoformat() == value.strip() else None


def assess_demo_wait(
    referral_date: str,
    supplied_days: int | None,
    communication_date: object,
    workflow_completed: bool,
) -> WaitingTimeSnapshot:
    """Summarise the supplied, unadjusted scenario dates at the time of the snapshot."""
    start = parse_iso_date(referral_date)
    if start is None or (
        supplied_days is not None and not 0 <= supplied_days <= (date.max - start).days
    ):
        return WaitingTimeSnapshot(status="unknown")

    if communication_date not in (None, ""):
        stop = parse_iso_date(communication_date)
        if stop is None or stop < start:
            return WaitingTimeSnapshot(status="unknown")
        elapsed = (stop - start).days
        if supplied_days is not None and elapsed > supplied_days:
            return WaitingTimeSnapshot(status="unknown")
        return WaitingTimeSnapshot(status="communicated", days=elapsed)

    if workflow_completed or supplied_days is None:
        return WaitingTimeSnapshot(status="unknown")
    if supplied_days > DEMO_REVIEW_DAYS:
        return WaitingTimeSnapshot(status="over_28_days", days=supplied_days)
    if supplied_days >= DEMO_WATCH_DAYS:
        return WaitingTimeSnapshot(status="watch", days=supplied_days)
    return WaitingTimeSnapshot(status="open", days=supplied_days)
