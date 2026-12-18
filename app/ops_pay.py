"""Money pages: payroll runs (two people), payslips, bank file, rate cards, deduction heads, the liability book."""

import csv
import io
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

import sqlalchemy as sa
from flask import Response, abort, flash, g, redirect, render_template, request, url_for
from wtforms.fields import SelectChoice

from . import pay, settings, wps
from . import rates as ratebook
from .forms import ClientForm, FuelPriceForm, LiabilityForm, NoteForm, RateCardForm, RunForm
from .models import (CURRENCY, MARKET_TZ, ZERO, Client, DailyActivity, FuelPrice, LiabilityItem, Payout, PayoutPeriod, RateBucket, RateCard, Rider, User, db,
                     today)
from .operator import bp
from .policy import audit, get_rider_or_404


def _period_or_404(period_id: uuid.UUID) -> PayoutPeriod:
    period = db.session.scalar(sa.select(PayoutPeriod).where(PayoutPeriod.id == period_id, PayoutPeriod.market.in_(g.user.markets)))
    return period or abort(404)


def _market() -> str:
    """The market picked in the header (money pages, like every page, work one market at a time)."""
    return g.user.markets[0]


# --- Runs -----------------------------------------------------------------------------------

@bp.route("/pay", methods=["GET", "POST"])
def pay_runs():
    """Payroll runs, newest first; POST opens (or finds) the run for a cycle."""
    form = RunForm()
    if form.validate_on_submit():
        period = pay.period_for(_market(), form.frequency.data, form.day.data)
        db.session.commit()
        return redirect(url_for("operator.run", period_id=period.id))
    if not form.is_submitted():
        form.day.data = today()
    totals = (sa.select(Payout.period_id, sa.func.count(Payout.id).label("n"), sa.func.sum(Payout.gross).label("gross"),
                        sa.func.sum(Payout.net).label("net"), sa.func.count(Payout.flag).label("flags"))
              .group_by(Payout.period_id).subquery())
    orders = (sa.select(sa.func.coalesce(sa.func.sum(DailyActivity.orders_count), 0))  # every order delivered in the run's dates
              .join(Client, DailyActivity.client_id == Client.id)
              .where(Client.market == PayoutPeriod.market, Client.pay_frequency == PayoutPeriod.frequency,
                     DailyActivity.work_date.between(PayoutPeriod.start_date, PayoutPeriod.end_date))
              .correlate(PayoutPeriod).scalar_subquery())
    runs = db.session.execute(
        sa.select(PayoutPeriod, totals.c.n, totals.c.gross, totals.c.net, totals.c.flags, orders)
        .outerjoin(totals, totals.c.period_id == PayoutPeriod.id)
        .where(PayoutPeriod.market.in_(g.user.markets)).order_by(PayoutPeriod.start_date.desc(), PayoutPeriod.frequency)
    ).all()
    return render_template("operator/pay.html", runs=runs, form=form)


def run_steps(period: PayoutPeriod, flags: int, recon_open: int) -> list[tuple[str, str, str]]:
    """The six gates of a run: (step, state word, status key for the box)."""
    calc = period.state != "draft"
    return [
        ("Inputs", "Out of date" if period.stale else "In", "30" if period.stale else "later"),
        ("Reconcile", f"{recon_open} to resolve" if recon_open else "Done", "30" if recon_open else "later"),
        ("Calculate", "Done" if calc and not period.stale else ("Recalculate" if calc else "Ready"), "30" if period.stale else ("later" if calc else "60")),
        ("Review", f"{flags} flags" if calc else "Waiting", "60" if calc and flags else "later" if calc else "90"),
        ("Approve", "Approved" if period.state in ("approved", "paid") else
         ("Reconcile first" if calc and recon_open else "Second person" if calc else "Waiting"),
         "later" if period.state in ("approved", "paid") else ("30" if calc else "90")),
        ("Pay", "Paid" if period.state == "paid" else "Not started", "later" if period.state == "paid" else "90"),
    ]


recon_open = pay.open_disagreements


@bp.get("/pay/<uuid:period_id>")
def run(period_id: uuid.UUID):
    period = _period_or_404(period_id)
    query = sa.select(Payout).join(Rider).where(Payout.period_id == period.id).order_by(Payout.flag.is_(None), Rider.staff_id)
    if request.args.get("flags"):
        query = query.where(Payout.flag.is_not(None))
    rows = db.session.scalars(query).all()
    every = db.session.scalars(sa.select(Payout).where(Payout.period_id == period.id)).all()
    totals = {k: sum((p.total(*kinds) for p in every), ZERO) for k, kinds in
              {"fixed": ("fixed",), "orders": ("orders", "fuel"), "extra": ("mg", "incentive")}.items()}
    totals |= {"gross": sum((p.gross for p in every), ZERO), "net": sum((p.net for p in every), ZERO),
               "deductions": sum((p.gross - p.net for p in every), ZERO)}
    activity = db.session.execute(sa.select(Client.name, Client.orders_automatic, sa.func.count(DailyActivity.id),
                                            sa.func.sum(DailyActivity.orders_count))
                                  .join(DailyActivity, DailyActivity.client_id == Client.id)
                                  .where(Client.market == period.market, Client.pay_frequency == period.frequency,
                                         DailyActivity.work_date.between(period.start_date, period.end_date))
                                  .group_by(Client.name, Client.orders_automatic)).all()
    scheduled = db.session.scalar(sa.select(sa.func.count(LiabilityItem.id)).join(Rider).where(
        Rider.market == period.market, LiabilityItem.status == "active", LiabilityItem.outstanding > 0)) or 0
    flags = sum(p.flag is not None for p in every)
    totals["order_count"] = sum(a[3] or 0 for a in activity)  # "orders" is the money for them
    rider_orders = dict(db.session.execute(sa.select(DailyActivity.rider_id, sa.func.sum(DailyActivity.orders_count))
                                           .join(Client, DailyActivity.client_id == Client.id)
                                           .where(Client.market == period.market, Client.pay_frequency == period.frequency,
                                                  DailyActivity.work_date.between(period.start_date, period.end_date))
                                           .group_by(DailyActivity.rider_id)).all())
    return render_template("operator/run.html", period=period, rows=rows, rider_orders=rider_orders, totals=totals, activity=activity, scheduled=scheduled,
                           steps=run_steps(period, flags, recon_open(period)), flags_only=bool(request.args.get("flags")),
                           count=len(every), note_form=NoteForm(), users=_names([period.prepared_by, period.approved_by]),
                           wps=_file_gaps(period) if period.state in ("approved", "paid") else None)


def _file_gaps(period: PayoutPeriod) -> tuple[list[str], list, Decimal]:
    """Who the pay file leaves out: the WPS file in the UAE, the bank file elsewhere (no IBAN)."""
    if period.market == "UAE":
        return wps.summary(period)
    left = [(p, "No IBAN") for p in wps.payable(period) if not p.rider.iban]
    return [], left, sum((p.net for p, _ in left), ZERO)


def _names(ids) -> dict:
    from .models import User
    return {u.id: u.email for u in db.session.scalars(sa.select(User).where(User.id.in_([i for i in ids if i])))}


@bp.post("/pay/<uuid:period_id>/calculate")
def calculate(period_id: uuid.UUID):
    period = _period_or_404(period_id)
    error = pay.calculate(period, g.user.id)
    if not error:
        audit("payroll_calculated", g.user.id, f"period={period.id}")
    flash(error or ("Calculated. Review the flags, then approve it." if g.user.is_super else "Calculated. Review the flags, then a second Finance user approves."))
    return redirect(url_for("operator.run", period_id=period.id))


@bp.post("/pay/<uuid:period_id>/approve")
def approve(period_id: uuid.UUID):
    period = _period_or_404(period_id)
    error = pay.approve(period, g.user)
    if not error:  # a mega operator approving their own run is logged as such
        audit("payroll_self_approved" if period.prepared_by == g.user.id else "payroll_approved", g.user.id, f"period={period.id}")
    flash(error or f"Approved. Download the {'WPS or bank' if period.market == 'UAE' else 'bank'} file, then mark the run paid.")
    return redirect(url_for("operator.run", period_id=period.id))


@bp.post("/pay/<uuid:period_id>/send-back")
def send_back(period_id: uuid.UUID):
    period = _period_or_404(period_id)
    form = NoteForm()
    if period.state != "calculated" or not form.validate_on_submit():
        flash(form.note.errors[0] if form.note.errors else "Only a calculated run can be sent back.")
    else:
        pay.send_back(period, form.note.data)
        audit("payroll_sent_back", g.user.id, f"period={period.id}")
        flash("Sent back to the maker with your note.")
    return redirect(url_for("operator.run", period_id=period.id))


@bp.post("/pay/<uuid:period_id>/paid")
def mark_paid(period_id: uuid.UUID):
    period = _period_or_404(period_id)
    if not g.user.in_team("finance"):
        abort(403)
    error = pay.mark_paid(period)
    if not error:
        audit("payroll_paid", g.user.id, f"period={period.id}")
    flash(error or "Paid. The figures are final and the liability book is updated.")
    return redirect(url_for("operator.run", period_id=period.id))


def csv_cell(value) -> str:
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text  # spreadsheet formula injection


@bp.get("/pay/<uuid:period_id>/bank.csv")
def bank_file(period_id: uuid.UUID):
    """Approved runs only. shortcut: a plain CSV; the WPS SIF layout is still to be chosen (open question)."""
    period = _period_or_404(period_id)
    if period.state not in ("approved", "paid") or not g.user.in_team("finance"):
        abort(404)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["staff_id", "name", "bank", "iban", "amount", "currency", "reference"])
    rows = db.session.scalars(sa.select(Payout).join(Rider).where(Payout.period_id == period.id, ~Payout.held, Payout.net > 0,
                                                                  Payout.bank_status != "rejected").order_by(Rider.staff_id)).all()
    rows = [p for p in rows if p.rider.iban]  # no IBAN, nothing a bank can pay: the run page lists them
    for p in rows:
        writer.writerow([csv_cell(v) for v in (p.rider.code, p.rider.full_name, p.rider.bank_name, p.rider.iban, f"{p.net:.2f}", CURRENCY[period.market],
                                                f"PAY {period.start_date:%Y%m%d}")])
        if p.bank_status == "ready":
            p.bank_status = "exported"
    db.session.commit()
    audit("bank_file_downloaded", g.user.id, f"period={period.id} rows={len(rows)}")
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=bank-{period.frequency}-{period.start_date}.csv"})


@bp.get("/pay/<uuid:period_id>/wps.sif")
def wps_file(period_id: uuid.UUID):
    """The WPS salary file for an approved run. Riders without a person code, routing code or IBAN stay out (the run page lists them)."""
    period = _period_or_404(period_id)
    if period.state not in ("approved", "paid") or not g.user.in_team("finance") or period.market != "UAE":
        abort(404)  # the SIF is the UAE's; Saudi Arabia's WPS goes through Mudad, not built yet
    gaps = wps.employer_gaps(period.market)
    if gaps:
        flash(f"Add {' and '.join(gaps)} under Deduction rules first.")
        return redirect(url_for("operator.run", period_id=period.id))
    sif = wps.build(period, datetime.now(timezone.utc).astimezone(MARKET_TZ[period.market]))
    if not sif.paid:
        flash("No rider in this run has everything WPS needs yet.")
        return redirect(url_for("operator.run", period_id=period.id))
    for p in sif.paid:
        if p.bank_status == "ready":
            p.bank_status = "exported"
    db.session.commit()
    audit("wps_file_downloaded", g.user.id, f"period={period.id} rows={len(sif.paid)} left_out={len(sif.left_out)}")
    return Response(sif.text, mimetype="text/plain", headers={"Content-Disposition": f"attachment; filename={sif.name}"})


@bp.get("/pay/<uuid:period_id>/register.csv")
def register_file(period_id: uuid.UUID):
    """The register as the run page shows it, for checking in a spreadsheet. No bank details: those go only in the bank file."""
    period = _period_or_404(period_id)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["staff_id", "fixed", "per_order_and_fuel", "guarantee_and_incentives", "gross", "deductions", "net", "flag"])
    for p in db.session.scalars(sa.select(Payout).join(Rider).where(Payout.period_id == period.id).order_by(Rider.staff_id)):
        writer.writerow([csv_cell(v) for v in (p.rider.code, f"{p.total('fixed'):.2f}", f"{p.total('orders', 'fuel'):.2f}",
                                                f"{p.total('mg', 'incentive'):.2f}", f"{p.gross:.2f}", f"{p.gross - p.net:.2f}",
                                                f"{p.net:.2f}", p.flag or "")])
    audit("register_exported", g.user.id, f"period={period.id}")
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=register-{period.frequency}-{period.start_date}.csv"})


@bp.post("/payouts/<uuid:payout_id>/rejected")
def bank_rejected(payout_id: uuid.UUID):
    """The bank sent a row back: it comes back here to be fixed and re-sent."""
    payout = db.session.scalar(sa.select(Payout).join(PayoutPeriod).where(Payout.id == payout_id, PayoutPeriod.market.in_(g.user.markets)))
    if payout is None:
        abort(404)
    payout.bank_status = "ready" if payout.bank_status == "rejected" else "rejected"
    db.session.commit()
    audit("bank_row_" + payout.bank_status, g.user.id, f"payout={payout.id}")
    return redirect(url_for("operator.payslip", payout_id=payout.id))


@bp.get("/payouts/<uuid:payout_id>")
def payslip(payout_id: uuid.UUID):
    payout = db.session.scalar(sa.select(Payout).join(PayoutPeriod).where(Payout.id == payout_id, PayoutPeriod.market.in_(g.user.markets)))
    if payout is None:
        abort(404)
    return render_template("operator/payslip.html", payout=payout, period=payout.period, rider=payout.rider)


# --- Rate cards and clients -----------------------------------------------------------------

@bp.route("/pay/rates", methods=["GET", "POST"])
def rates():
    """Pay plans by client and mode, and the clients themselves."""
    market = _market()
    form = ClientForm(prefix="client")
    if form.validate_on_submit():
        if db.session.scalar(sa.select(Client.id).where(Client.market == market, Client.name == form.name.data)):
            form.name.errors.append("That client is already here.")
        else:
            client = Client(market=market)
            form.populate_obj(client)
            db.session.add(client)
            db.session.commit()
            audit("client_added", g.user.id, f"client={client.id}")
            return redirect(url_for("operator.rates"))
    clients = db.session.scalars(sa.select(Client).where(Client.market == market).order_by(Client.name)).all()
    day = today()
    cards = db.session.scalars(sa.select(RateCard).where(RateCard.market == market)).all()
    # One line per pay plan (client, mode, store): the version in force, plus anything waiting or coming.
    plans: dict[tuple, list[RateCard]] = {}
    for card in cards:
        plans.setdefault((card.side != "pay", card.client.name, ratebook.MODES_ORDER.get(card.mode, 9), card.store or ""), []).append(card)
    lines = []
    for key in sorted(plans):
        group = sorted(plans[key], key=lambda c: (c.version, c.created_at), reverse=True)
        live = pay.card_for(group[0].client_id, group[0].mode, group[0].store, day, group[0].side)
        live = live if live in group else None
        waiting = [c for c in group if c.status in ("draft", "pending_approval") or (c.status == "active" and c.effective_from > day)]
        if live is None and not waiting:
            continue  # only archived or superseded versions: kept in the history, not on the board
        lines.append((live or waiting[0], live, waiting))
    pending = sum(1 for c in cards if c.status == "pending_approval")
    return render_template("operator/rates.html", lines=[ln for ln in lines if ln[0].side == "pay"],
                           bill_lines=[ln for ln in lines if ln[0].side == "bill"], clients=clients, form=form, market=market, pending=pending,
                           missing=ratebook.missing([market], day),
                           prices=db.session.scalars(sa.select(FuelPrice).where(FuelPrice.market == market)
                                                     .order_by(FuelPrice.month.desc()).limit(6)).all(),
                           fuel_form=FuelPriceForm(prefix="fuel"))


@bp.post("/pay/fuel")
def fuel_price():
    form = FuelPriceForm(prefix="fuel")
    if form.validate_on_submit():
        market, month = _market(), form.month.data.replace(day=1)
        row = db.session.get(FuelPrice, (market, month)) or FuelPrice(market=market, month=month)
        row.price = form.price.data
        db.session.merge(row)
        pay.mark_stale(market, month, month.replace(day=28))
        db.session.commit()
        audit("fuel_price_set", g.user.id, f"month={month}")
        flash(f"Fuel price for {month:%B %Y} set to {form.price.data:.2f}.")
    else:
        flash(next(iter(form.errors.values()))[0])
    return redirect(url_for("operator.rates"))


CARD_FIELDS = ("name", "mode", "side", "effective_from", "rate_kind", "mg_qualifying_days", "attendance_target_days", "milestone_orders",
               "fixed_salary", "per_order_rate", "mg_amount", "attendance_incentive", "milestone_bonus")  # empty numbers mean 0


def _card_or_404(card_id: uuid.UUID) -> RateCard:
    return db.session.scalar(sa.select(RateCard).where(RateCard.id == card_id, RateCard.market.in_(g.user.markets))) or abort(404)


def _client_choices(market: str) -> list[SelectChoice]:
    return [SelectChoice(str(c.id), c.name) for c in db.session.scalars(sa.select(Client).where(Client.market == market).order_by(Client.name))]


def _fill_card(card: RateCard, form: RateCardForm) -> None:
    card.client_id, card.store = uuid.UUID(form.client.data), form.store.data or None
    for f in CARD_FIELDS:
        setattr(card, f, 0 if getattr(form, f).data is None else getattr(form, f).data)
    card.change_note = form.change_note.data or None
    card.fuel_percent, card.fuel_baseline = form.fuel_percent.data, form.fuel_baseline.data
    card.buckets = [RateBucket(min_opd=a, rate=r) for a, r in form.bucket_rows()] if form.rate_kind.data == "buckets" else []
    if card.rate_kind == "buckets":
        card.per_order_rate = ZERO


def _load_card(form: RateCardForm, card: RateCard) -> None:
    form.process(obj=card)
    form.client.data, form.store.data = str(card.client_id), card.store
    form.fill_buckets((b.min_opd, b.rate) for b in sorted(card.buckets, key=lambda b: b.min_opd))


def _starts_a_cycle(form: RateCardForm) -> bool:
    """A card starts on the first day of a pay cycle: a cycle is priced on the card in force on its first day."""
    client = db.session.get(Client, uuid.UUID(form.client.data))
    start = pay.period_bounds(client.pay_frequency, form.effective_from.data)[0]
    if form.effective_from.data != start:
        form.effective_from.errors.append(f"{client.name} pays {client.pay_frequency}: start on the first day of a cycle, "
                                          f"such as {start:%a %d %b %Y}.")
        return False
    return True


def _this_cycle(client_id) -> date:
    client = db.session.get(Client, uuid.UUID(str(client_id)))
    return pay.period_bounds(client.pay_frequency, today())[0] if client else today()


@bp.route("/pay/rates/new", methods=["GET", "POST"])
def new_rate_card():
    """A new card; ?from= a new version of one (the old version keeps paying the cycles before the new date);
    ?copy= the same plan for another client, mode or store; ?client=&mode=&store= a missing rate, prefilled."""
    market = _market()
    base = _card_or_404(uuid.UUID(request.args["from"])) if request.args.get("from") else None
    copy = _card_or_404(uuid.UUID(request.args["copy"])) if request.args.get("copy") else None
    form = RateCardForm()
    form.client.choices = _client_choices(market)
    if not form.client.choices:
        flash("Add a client first.")
        return redirect(url_for("operator.rates"))
    if not form.is_submitted():
        if base or copy:
            _load_card(form, base or copy)
            form.change_note.data = None
            form.effective_from.data = pay.period_bounds(base.client.pay_frequency, today() + timedelta(days=7))[0] if base \
                else _this_cycle(copy.client_id)
            if copy:
                form.name.data = f"{copy.name} (copy)"
        else:
            form.client.data = request.args.get("client") or form.client.choices[0].value
            form.mode.data = request.args.get("mode") or "biker"
            form.side.data = request.args.get("side") if request.args.get("side") in ("pay", "bill") else "pay"
            form.store.data = request.args.get("store") or None
            form.effective_from.data = _this_cycle(form.client.data)
    if base:  # a new version keeps its scope: change the scope by copying instead
        form.client.data, form.mode.data, form.store.data, form.side.data = str(base.client_id), base.mode, base.store, base.side
    if form.validate_on_submit() and _starts_a_cycle(form):
        card = RateCard(market=market, status="draft", submitted_by=None)
        _fill_card(card, form)
        card.version = ratebook.next_version(card.client_id, card.mode, card.store, market, card.side)
        db.session.add(card)
        db.session.commit()
        audit("rate_card_drafted", g.user.id, f"card={card.id}")
        flash("Saved as a draft. Check it with Test on last week, then submit it: a second person makes it active.")
        return redirect(url_for("operator.rate_card", card_id=card.id))
    return render_template("operator/rate_form.html", form=form, base=base, copy=copy, card=None)


@bp.route("/pay/rates/<uuid:card_id>/edit", methods=["GET", "POST"])
def edit_rate_card(card_id: uuid.UUID):
    """Only a draft can change; an approved card changes by a new version, so cycles already paid keep their figures."""
    card = _card_or_404(card_id)
    if card.status != "draft":
        flash("Only a draft can be edited. Make a new version instead.")
        return redirect(url_for("operator.rate_card", card_id=card.id))
    form = RateCardForm()
    form.client.choices = _client_choices(card.market)
    if not form.is_submitted():
        _load_card(form, card)
    if form.validate_on_submit() and _starts_a_cycle(form):
        scope = (card.client_id, card.mode, card.store, card.side)
        _fill_card(card, form)
        if (card.client_id, card.mode, card.store, card.side) != scope:
            card.version = ratebook.next_version(card.client_id, card.mode, card.store, card.market, card.side)
        db.session.commit()
        audit("rate_card_edited", g.user.id, f"card={card.id}")
        flash("Draft saved.")
        return redirect(url_for("operator.rate_card", card_id=card.id))
    return render_template("operator/rate_form.html", form=form, base=None, copy=None, card=card)


@bp.get("/pay/rates/<uuid:card_id>")
def rate_card(card_id: uuid.UUID):
    """One pay plan version: its components, buckets, fuel worked out, versions with what changed, and Test on last week."""
    card = _card_or_404(card_id)
    day = today()
    history = ratebook.versions(card)
    diffs = {v.id: ratebook.changes(history[i + 1] if i + 1 < len(history) else None, v) for i, v in enumerate(history)}
    store_card = pay.card_for(card.client_id, card.mode, None, day, card.side) if card.store else None
    people = {u.id: u.email for u in db.session.scalars(sa.select(User).where(User.id.in_(
        [i for i in (card.submitted_by, card.approved_by) if i])))}
    start, end, tests = ratebook.test_on_last_cycle(card, day)
    return render_template("operator/rate_card.html", card=card, history=history, diffs=diffs, standing=ratebook.standing,
                           buckets=ratebook.bucket_table(card), fuel=ratebook.fuel_rows(card), now=ratebook.bucket_now(card, day),
                           client_card=store_card, people=people, test_start=start, test_end=end, tests=tests,
                           test_total=(sum((t.now for t in tests), ZERO), sum((t.with_card for t in tests), ZERO)),
                           can_approve=g.user.in_team("finance") and card.submitted_by != g.user.id)


@bp.get("/pay/margin")
def margin():
    """What each client is billed against what its riders earn, by store, for a complete cycle. Finance only."""
    if not g.user.in_team("finance"):
        abort(403)
    market = _market()
    back = max(0, min(52, request.args.get("back", 0, type=int)))  # cycles before the last complete one
    day = today()
    rows = []
    for client in db.session.scalars(sa.select(Client).where(Client.market == market).order_by(Client.name)):
        start, end = ratebook.last_cycle(client, day)
        for _ in range(back):
            start, end = ratebook.last_cycle(client, start)
        rows += ratebook.margin(client, start, end)
    total = (sum((r.billed for r in rows), ZERO), sum((r.paid for r in rows), ZERO))
    return render_template("operator/margin.html", rows=rows, total=total, back=back, market=market)


@bp.post("/pay/rates/<uuid:card_id>/<any(submit, approve, send_back, archive):action>")
def rate_card_action(card_id: uuid.UUID, action: str):
    card = _card_or_404(card_id)
    if action == "submit" and card.status == "draft":
        card.status, card.submitted_by = "pending_approval", g.user.id
        flash("Submitted. A different Finance user approves it.")
    elif action == "approve" and card.status == "pending_approval":
        if card.submitted_by == g.user.id or not g.user.in_team("finance"):
            flash("A different Finance user approves a rate card.")
            return redirect(url_for("operator.rate_card", card_id=card.id))
        card.status, card.approved_by = "active", g.user.id
        if card.side == "pay":
            pay.mark_stale(card.market, card.effective_from, date.max)  # unpaid runs from its date need recalculating
            flash(f"Approved: in force from {card.effective_from:%d %b %Y}. Calculated runs from then are marked out of date.")
        else:
            flash(f"Approved: the client is billed on it from {card.effective_from:%d %b %Y}. Rider pay is unchanged.")
    elif action == "send_back" and card.status == "pending_approval":
        if not g.user.in_team("finance"):
            abort(403)
        card.status, card.submitted_by = "draft", None
        flash("Sent back as a draft.")
    elif action == "archive" and card.status in ("draft", "active"):
        card.status = "archived"
        flash("Archived. Cycles it already paid keep their figures.")
    else:
        abort(409)
    db.session.commit()
    audit(f"rate_card_{action}", g.user.id, f"card={card.id}")
    return redirect(url_for("operator.rate_card", card_id=card.id))


# --- Deductions, protections and the calculator ---------------------------------------------

LEGAL_MAX = {code: Decimal(cap) for code, _, _, _, kind, cap, *_ in pay.DEFAULT_HEADS if kind != "total_only"}
PROTECTIONS = ("net_floor_monthly", "deduction_total_pct")


@bp.route("/pay/deductions", methods=["GET", "POST"])
def deductions():
    """Heads in the order they are taken. A head never exceeds its legal limit, whatever is typed."""
    market = _market()
    heads = pay.heads(market)
    if request.method == "POST":
        if not g.user.in_team("finance"):
            abort(403)
        try:
            for h in heads:
                if f"priority-{h.code}" in request.form:
                    h.priority = max(1, min(99, int(request.form[f"priority-{h.code}"])))
                if h.code in LEGAL_MAX and f"cap-{h.code}" in request.form:
                    h.cap_value = min(LEGAL_MAX[h.code], max(Decimal(0), Decimal(request.form[f"cap-{h.code}"])))
            floor = max(Decimal(0), Decimal(request.form.get("net_floor_monthly", "500")))
            total = min(Decimal(50), max(Decimal(0), Decimal(request.form.get("deduction_total_pct", "50"))))  # Article 25
        except (ValueError, InvalidOperation):
            flash("Use whole numbers for the order and amounts for the limits.")
            return redirect(url_for("operator.deductions"))
        settings.put(market, "net_floor_monthly", str(floor))
        settings.put(market, "deduction_total_pct", str(total))
        for key in ("wps_employer_id", "wps_bank_code"):
            value = request.form.get(key, "").replace(" ", "")
            if value and not (value.isdigit() and len(value) == (13 if key == "wps_employer_id" else 9)):
                flash(f"{settings.SETTINGS[key][0].split(': ', 1)[1].capitalize()}: check the digits.")
                return redirect(url_for("operator.deductions"))
            settings.put(market, key, value)
        db.session.commit()
        audit("deduction_rules_changed", g.user.id, f"market={market}")
        flash("Saved. Recalculate open runs to apply it.")
        return redirect(url_for("operator.deductions"))
    db.session.commit()  # the defaults made on first use
    return render_template("operator/deductions.html", heads=heads, market=market, floor=settings.number(market, "net_floor_monthly"),
                           total_pct=settings.number(market, "deduction_total_pct"), weekly_floor=pay.floor_for(market, "weekly"),
                           legal_max=LEGAL_MAX, wps_employer=settings.get(market, "wps_employer_id"),
                           wps_bank=settings.get(market, "wps_bank_code"))


CALC_HEADS = [("court", "Court-ordered debt"), ("penalty", "Violation penalty"), ("overpayment", "Overpayment"),
              ("loan", "Loan instalment"), ("damage", "Damage recovery")]


@bp.get("/pay/rules")
def rules():
    """How every dirham is worked out, with the deduction rules to try (a form: no scripts)."""
    def num(key, default):
        try:
            return max(Decimal(0), Decimal(request.args.get(key, default) or 0))
        except InvalidOperation:
            return Decimal(default)
    values = {"wage": num("wage", "2000"), "floor": num("floor", "500"), "court": num("court", "0"), "penalty": num("penalty", "150"),
              "overpayment": num("overpayment", "0"), "loan": num("loan", "500"), "damage": num("damage", "600")}
    heads = {h.code: h for h in pay.heads(_market())}
    db.session.commit()
    taken = pay.deduct(values["wage"], values["floor"], Decimal(50), "monthly",
                       [pay.Ask(heads[code], name, values[code]) for code, name in CALC_HEADS])
    limits = {code: pay.head_cap(heads[code], values["wage"], "monthly") for code, _ in CALC_HEADS}
    return render_template("operator/rules.html", values=values, rows=taken, limits=limits, heads=CALC_HEADS,
                           total=sum((t.taken for t in taken), ZERO), carried=sum((t.carried for t in taken), ZERO))


# --- The liability book ---------------------------------------------------------------------

def liability_heads(market: str) -> list[SelectChoice]:
    return [SelectChoice(h.code, h.name + ("" if h.legal_basis == "listed" else " (held until legal decides)"))
            for h in pay.heads(market) if h.legal_basis != "not_allowed"]


@bp.route("/riders/<uuid:rider_id>/liabilities", methods=["GET", "POST"])
def new_liability(rider_id: uuid.UUID):
    """A loan, penalty, overpayment, court order or other amount the rider owes, recovered by the deduction rules."""
    rider = get_rider_or_404(g.user, rider_id)
    form = LiabilityForm()
    form.head.choices = liability_heads(rider.market)
    if not form.is_submitted():
        form.start_date.data = today()
        form.head.data = request.args.get("head", "loan")
        form.moratorium_days.data = 30 if form.head.data == "loan" else 0
    if form.validate_on_submit():
        if form.head.data == "loan" and not form.consent_on_file.data:
            form.consent_on_file.errors.append("A loan needs the rider's written consent (Article 25). Get it signed first.")
        else:
            item = LiabilityItem(market=rider.market, rider_id=rider.id, head_code=form.head.data, description=form.description.data,
                                 original_amount=form.amount.data, outstanding=form.amount.data,
                                 monthly_instalment=form.monthly_instalment.data or None, start_date=form.start_date.data,
                                 moratorium_days=form.moratorium_days.data or 0, consent_on_file=form.consent_on_file.data)
            db.session.add(item)
            db.session.commit()
            audit("liability_added", g.user.id, f"rider={rider.id} item={item.id}")
            flash(f"Added: {item.description}, {item.original_amount:.2f}. It is recovered by the deduction rules.")
            return redirect(url_for("operator.rider", rider_id=rider.id))
    return render_template("operator/form_page.html", form=form, title=f"Money owed by {rider.code}",
                           intro="Loans carry no interest. Recovery follows the deduction rules: each head within its limit, "
                                 "all together at most half the wage, and never below the net-pay floor.",
                           back=url_for("operator.rider", rider_id=rider.id), submit="Add")


@bp.get("/liabilities")
def liabilities():
    """Everything riders owe, absconded riders included; write-offs waiting for a second person."""
    items = db.session.scalars(sa.select(LiabilityItem).join(Rider).where(
        LiabilityItem.market.in_(g.user.markets), LiabilityItem.status.in_(("active", "frozen")))
        .order_by(LiabilityItem.writeoff_requested_by.is_(None), Rider.staff_id, LiabilityItem.created_at)).all()
    by_head = {}
    for i in items:
        by_head[i.head_code] = by_head.get(i.head_code, ZERO) + i.outstanding
    return render_template("operator/liabilities.html", items=items, by_head=by_head,
                           total=sum((i.outstanding for i in items), ZERO), heads={h.code: h.name for h in pay.heads(g.user.markets[0])})


@bp.post("/liabilities/<uuid:item_id>/<any(request, approve):step>")
def write_off(item_id: uuid.UUID, step: str):
    """A write-off needs two people: one asks, a different Finance user approves."""
    item = db.session.scalar(sa.select(LiabilityItem).where(LiabilityItem.id == item_id, LiabilityItem.market.in_(g.user.markets)))
    if item is None or item.status not in ("active", "frozen"):
        abort(404)
    if step == "request":
        item.writeoff_requested_by = g.user.id
        flash("Write-off asked for. A different Finance user approves it.")
    elif item.writeoff_requested_by is None or item.writeoff_requested_by == g.user.id or not g.user.in_team("finance"):
        flash("A write-off needs a different Finance user to approve it.")
        return redirect(url_for("operator.liabilities"))
    else:
        item.writeoff_approved_by, item.status = g.user.id, "written_off"
        flash(f"Written off: {item.description}, {item.outstanding:.2f}.")
    db.session.commit()
    audit(f"writeoff_{'requested' if step == 'request' else 'approved'}", g.user.id, f"rider={item.rider_id} item={item.id}")
    return redirect(url_for("operator.liabilities"))
