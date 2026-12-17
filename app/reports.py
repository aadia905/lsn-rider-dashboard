"""Attrition (who left, after how long) and aging (how old open cases and money owed are), per the operator's markets."""

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from statistics import median

import sqlalchemy as sa
from flask import g, render_template

from .compliance import WORKFLOWS
from .models import ZERO, ComplianceCase, LiabilityItem, Rider, db, today
from .operator import bp

AGES = (("0–7 days", 7), ("8–30 days", 30), ("31–90 days", 90), ("Over 90 days", None))
LEFT = ("exited", "absconded")


def age_bucket(days: int) -> int:
    return next(i for i, (_, top) in enumerate(AGES) if top is None or days <= top)


@dataclass
class Month:
    first: date
    left: int = 0
    absconded: int = 0
    days: list[int] = field(default_factory=list)  # days served by each leaver with a deployment date

    @property
    def median_days(self) -> int | None:
        return int(median(self.days)) if self.days else None


def attrition(markets: list[str], day: date, months: int = 12) -> tuple[list[Month], int, list[int]]:
    """Leavers by month of their exit date, newest first, for the last `months` months; riders still working; days served."""
    firsts = []
    first = day.replace(day=1)
    for _ in range(months):
        firsts.append(first)
        first = (first - timedelta(days=1)).replace(day=1)
    rows = {f: Month(f) for f in firsts}
    served = []
    for r in db.session.scalars(sa.select(Rider).where(Rider.market.in_(markets), Rider.status.in_(LEFT),
                                                       Rider.exit_date >= firsts[-1])):
        m = rows[r.exit_date.replace(day=1)] if r.exit_date <= day else None
        if m is None:
            continue
        m.left += 1
        m.absconded += r.status == "absconded"
        if r.deployment_date:
            m.days.append((r.exit_date - r.deployment_date).days)
            served.append((r.exit_date - r.deployment_date).days)
    working = db.session.scalar(sa.select(sa.func.count(Rider.id)).where(Rider.market.in_(markets), Rider.status.not_in(LEFT + ("inactive",))))
    return [rows[f] for f in firsts], working, served


def case_aging(markets: list[str], day: date) -> tuple[dict[str, list[int]], int]:
    """Open cases per workflow by age since opened; and how many are past their due date."""
    out: dict[str, list[int]] = {}
    overdue = 0
    for c in db.session.scalars(sa.select(ComplianceCase).where(ComplianceCase.market.in_(markets), ComplianceCase.status == "open")):
        out.setdefault(c.workflow, [0] * len(AGES))[age_bucket((day - c.created_at.date()).days)] += 1
        overdue += bool(c.due_date and c.due_date < day)
    return dict(sorted(out.items(), key=lambda kv: list(WORKFLOWS).index(kv[0]))), overdue


def money_aging(markets: list[str], day: date) -> list[tuple[int, Decimal]]:
    """Money still owed (active or frozen liabilities) by age since it started: (count, outstanding) per age bucket."""
    out = [(0, ZERO)] * len(AGES)
    for item in db.session.scalars(sa.select(LiabilityItem).where(LiabilityItem.market.in_(markets),
                                                                  LiabilityItem.status.in_(("active", "frozen")))):
        i = age_bucket(max(0, (day - item.start_date).days))
        out[i] = (out[i][0] + 1, out[i][1] + item.outstanding)
    return out


@bp.get("/reports")
def reports():
    day = today()
    months, working, served = attrition(g.user.markets, day)
    cases, overdue = case_aging(g.user.markets, day)
    left = sum(m.left for m in months)
    return render_template("operator/reports.html", months=months, working=working, left=left,
                           median_served=int(median(served)) if served else None,
                           rate=round(left * 100 / (working + left)) if working + left else None,
                           cases=cases, overdue=overdue, money=list(zip(AGES, money_aging(g.user.markets, day))), ages=AGES, workflows=WORKFLOWS)
