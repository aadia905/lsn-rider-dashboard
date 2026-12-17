import re
from datetime import date, timedelta
from decimal import Decimal

from flask_wtf import FlaskForm
from flask_wtf.file import FileField, FileRequired
from wtforms import BooleanField, FieldList, Form, FormField, DateField, DecimalField, EmailField, IntegerField, PasswordField, SelectField, SelectMultipleField, StringField, SubmitField, TextAreaField
from wtforms.fields import SelectChoice
from wtforms.widgets import CheckboxInput, ListWidget
from wtforms.validators import DataRequired, Email, EqualTo, Length, NumberRange, Optional, Regexp, ValidationError

from .models import TEAMS, today
from .nationalities import NATIONALITIES

PASSWORD_MIN = 12
UPLOAD_ACCEPT = ".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg"  # phones offer the right pickers


class LoginForm(FlaskForm):
    email = EmailField("Email", validators=[DataRequired(), Length(max=254)])
    password = PasswordField("Password", validators=[DataRequired(), Length(max=128)])


class ChangePasswordForm(FlaskForm):
    current_password = PasswordField("Current or temporary password", validators=[DataRequired(), Length(max=128)])
    new_password = PasswordField(
        "New password",
        validators=[
            DataRequired(),
            Length(min=PASSWORD_MIN, max=128, message=f"Use at least {PASSWORD_MIN} characters."),
        ],
    )
    confirm = PasswordField(
        "Type the new password again",
        validators=[DataRequired(), EqualTo("new_password", message="The two passwords don't match.")],
    )


class IssueLoginForm(FlaskForm):
    email = EmailField("Rider's email", validators=[DataRequired(), Email(), Length(max=254)])


class OperatorForm(FlaskForm):
    email = EmailField("Operator's email", validators=[DataRequired(), Email(), Length(max=254)])
    markets = SelectMultipleField(
        "Markets",
        default=["UAE"],
        widget=ListWidget(prefix_label=False),
        option_widget=CheckboxInput(),
        validators=[DataRequired(message="Pick at least one market.")],
    )
    team = SelectField("Team", choices=[SelectChoice(k, v) for k, v in TEAMS.items()], default="ops")



# UAE plates: a 1-2 letter code (A-Z, or a doubled letter AA-ZZ) then up to five digits, e.g. B87444.
PLATE_CODES = [chr(c) for c in range(ord("A"), ord("Z") + 1)] + [chr(c) * 2 for c in range(ord("A"), ord("Z") + 1)]
PLATE_RE = re.compile(r"^([A-Z]{1,2})(\d{1,5})$")


class VehicleForm(FlaskForm):
    type = SelectField("Type", choices=[SelectChoice("bike", "Petrol bike"), SelectChoice("ebike", "E-bike"), SelectChoice("cycle", "Bicycle"), SelectChoice("car", "Car")])
    plate_code = SelectField(
        "Plate letters", choices=[SelectChoice("", "Choose")] + [SelectChoice(c, c) for c in PLATE_CODES], default=""
    )
    plate_number = StringField(
        "Plate number",
        filters=[lambda v: v.strip() if v else v],
        render_kw={"inputmode": "numeric", "maxlength": 5},  # number keypad on phones
        validators=[Optional(), Regexp(r"^\d{1,5}$", message="Use 1 to 5 digits.")],
    )

    def validate(self, extra_validators=None):
        if not super().validate(extra_validators):
            return False
        has_code, has_number = bool(self.plate_code.data), bool(self.plate_number.data)
        if self.type.data == "cycle" and not has_code and not has_number:
            return True  # cycles carry no plate
        if not has_code:
            self.plate_code.errors.append("Choose the plate letters.")
        if not has_number:
            self.plate_number.errors.append("Enter the plate number.")
        return has_code and has_number

    @property
    def plate(self) -> str | None:
        return f"{self.plate_code.data}{self.plate_number.data}" if self.plate_code.data else None


class UploadForm(FlaskForm):
    document_type = SelectField("Document")
    document_number = StringField(
        "Document number",
        filters=[lambda v: v.strip() if v else v],
        validators=[DataRequired(message="Enter the number printed on the document."), Length(max=40)],
    )
    issue_date = DateField("Issued on", validators=[DataRequired(message="Enter the issue date.")])
    expiry_date = DateField("Expires on", validators=[DataRequired(message="Enter the expiry date.")])
    file = FileField("File (PDF, PNG or JPG, up to 5 MB)", render_kw={"accept": UPLOAD_ACCEPT},
                     validators=[FileRequired(message="Choose a file.")])

    def validate_issue_date(self, field):
        if field.data and field.data > today():
            raise ValidationError("The issue date can't be in the future.")
        if field.data and field.data.year < today().year - 30:
            raise ValidationError("Check the year.")

    def validate_expiry_date(self, field):
        if self.issue_date.data and field.data and field.data <= self.issue_date.data:
            raise ValidationError("The expiry date must be after the issue date.")
        if field.data and field.data.year > today().year + 30:
            raise ValidationError("Check the year.")


class DocumentForm(UploadForm):
    """An operator may record a document's details without a scan."""
    file = FileField("File (optional: PDF, PNG or JPG, up to 5 MB)", render_kw={"accept": UPLOAD_ACCEPT})
    other_name = StringField("Name of the document", filters=[lambda v: v.strip() if v else v], validators=[Optional(), Length(max=80)])


def _check_birth_year(form, field):
    if field.data and not (1940 <= field.data.year <= today().year - 16):
        raise ValidationError("Check the year.")


def _strip(v):
    return v.strip() if v else v


def _text(label, length, required=None, area=False):
    validators = [DataRequired(message=required), Length(max=length)] if required else [Optional(), Length(max=length)]
    return (TextAreaField if area else StringField)(label, filters=[_strip], validators=validators)


MONEY = {"places": 2, "render_kw": {"inputmode": "decimal"}}


def _money(label, required=False, top=1_000_000):
    first = DataRequired(message="Enter an amount.") if required else Optional()
    return DecimalField(label, validators=[first, NumberRange(min=0, max=top, message=f"Enter an amount from 0 to {top:,}.")], **MONEY)


def _days(label, top=366, default=None):
    return IntegerField(label, default=default, render_kw={"inputmode": "numeric"},
                        validators=[Optional(), NumberRange(min=0, max=top, message=f"Use 0 to {top}.")])


MODE_CHOICES = [SelectChoice("biker", "Biker"), SelectChoice("cyclist", "Cyclist"), SelectChoice("walker", "Walker")]
PHONE = Regexp(r"^\+?[0-9 ]{7,20}$", message="Use digits, spaces and an optional + at the start.")


class RiderForm(FlaskForm):
    full_name = StringField("Full name", filters=[_strip], validators=[DataRequired(message="Enter the rider's name."), Length(max=120)])
    market = SelectField("Market")
    nationality = SelectField("Nationality", validators=[DataRequired(message="Choose the nationality.")],
                              choices=[SelectChoice("", "Choose a country")] + [SelectChoice(n, n) for n in NATIONALITIES])
    phone = StringField("Phone (optional)", filters=[_strip], render_kw={"inputmode": "tel", "autocomplete": "off"},
                        validators=[Optional(), PHONE])
    date_of_birth = DateField("Date of birth (optional)", validators=[Optional(), _check_birth_year])
    deployment_date = DateField("Deployed on (optional)", validators=[Optional()])
    status = SelectField("Status", choices=[SelectChoice("onboarding", "Onboarding"), SelectChoice("active", "Active"),
                                            SelectChoice("inactive", "Inactive")])
    mode = SelectField("Works as", choices=MODE_CHOICES, default="biker")
    clients = SelectMultipleField("Clients", widget=ListWidget(prefix_label=False), option_widget=CheckboxInput(), default=[])
    store = StringField("Store (optional, e.g. DXB-01)", filters=[lambda v: v.strip().upper() if v else v],
                        validators=[Optional(), Length(max=32)])
    platform_id = _text("Client platform rider ID (optional; matches the orders file)", 40)
    manpower_partner = _text("Manpower partner (optional)", 120)
    visa_sponsor = _text("Visa sponsor (optional)", 120)
    accommodation = _text("Accommodation (optional)", 120)
    emergency_contact_name = _text("Emergency contact name (needed to roster)", 120)
    emergency_contact_phone = StringField("Emergency contact phone", filters=[_strip], render_kw={"inputmode": "tel"},
                                          validators=[Optional(), PHONE])
    bank_name = _text("Bank (optional)", 80)
    iban = StringField("IBAN (needed to pay)", filters=[lambda v: v.replace(" ", "").upper() if v else v],
                       validators=[Optional(), Regexp(r"^[A-Z]{2}[0-9A-Z]{13,32}$", message="Check the IBAN: AE and 21 digits for the UAE.")])
    iban_verified = BooleanField("IBAN checked against the bank letter")
    wps_person_id = StringField("MOHRE person code (14 digits, for WPS)", filters=[lambda v: v.replace(" ", "") if v else v],
                                render_kw={"inputmode": "numeric"},
                                validators=[Optional(), Regexp(r"^[0-9]{14}$", message="The person code is 14 digits.")])
    bank_routing_code = StringField("Bank routing code (9 digits, for WPS)", filters=[lambda v: v.replace(" ", "") if v else v],
                                    render_kw={"inputmode": "numeric"},
                                    validators=[Optional(), Regexp(r"^[0-9]{9}$", message="The routing code is 9 digits.")])
    sim_assigned = BooleanField("SIM handed over")
    bag_assigned = BooleanField("Bag handed over")
    uniform_assigned = BooleanField("Uniform handed over")


class ClientForm(FlaskForm):
    name = _text("Client name", 80, "Enter the client's name.")
    pay_frequency = SelectField("Riders are paid", choices=[SelectChoice("weekly", "Weekly (Monday to Sunday)"),
                                                            SelectChoice("monthly", "Monthly")])
    orders_automatic = BooleanField("Orders arrive automatically from LSN (no upload)")
    working_days_week = _days("Working days in a week", 7, 6)
    working_days_month = _days("Working days in a month", 31, 26)


BUCKET_ROWS = 6  # the vendor sheet uses 5; one spare


class BucketRow(Form):
    """One orders-a-day bucket: from this many orders a day, this rate (it runs up to the next bucket's start)."""
    start = IntegerField("Orders a day from", render_kw={"inputmode": "numeric"}, validators=[Optional(), NumberRange(min=0, max=100_000)])
    rate = DecimalField("Rate per order", places=2, render_kw={"inputmode": "decimal"}, validators=[Optional(), NumberRange(min=0, max=1000)])


class RateCardForm(FlaskForm):
    client = SelectField("Client")
    name = _text("Name, e.g. Weekly Biker", 80, "Name the card.")
    mode = SelectField("Mode", choices=MODE_CHOICES)
    store = StringField("Store (leave empty for every store of the client; a store card overrides the client card)",
                        filters=[lambda v: v.strip().upper() if v else v], validators=[Optional(), Length(max=32)])
    effective_from = DateField("In force from", validators=[DataRequired(message="Enter the date it starts.")])
    change_note = StringField("What changed and why (shown in the version history)", filters=[_strip],
                              validators=[Optional(), Length(max=200)])
    fixed_salary = _money("Fixed salary per cycle (pro-rated by days present)")
    rate_kind = SelectField("Per-order rate", choices=[SelectChoice("flat", "One flat rate"),
                                                       SelectChoice("buckets", "Buckets by the store's average orders a day, for this mode")])
    per_order_rate = _money("Flat rate per order")
    buckets = FieldList(FormField(BucketRow), min_entries=BUCKET_ROWS, max_entries=BUCKET_ROWS)
    fuel_percent = DecimalField("Fuel component %, e.g. 7 (leave empty: no fuel surcharge)", places=2, render_kw={"inputmode": "decimal"},
                                validators=[Optional(), NumberRange(min=0, max=100)])
    fuel_baseline = DecimalField("Fuel baseline: Special 95, AED a litre at signing, e.g. 2.40", places=2,
                                 render_kw={"inputmode": "decimal"}, validators=[Optional(), NumberRange(min=0.01, max=100)])
    mg_amount = _money("Minimum guarantee per cycle (0: none)")
    mg_qualifying_days = _days("Days present before the guarantee applies", 31, 4)
    attendance_incentive = _money("Attendance incentive (0: none)")
    attendance_target_days = _days("Days present to earn it", 31, 6)
    milestone_orders = _days("Order milestone: orders in the cycle (0: none)", 100_000, 0)
    milestone_bonus = _money("Milestone bonus")

    def validate(self, extra_validators=None):
        ok = super().validate(extra_validators)
        if self.rate_kind.data == "buckets":
            rows, problem = [], None
            for row in self.buckets:
                start, rate = row.form.start.data, row.form.rate.data
                if start is None and rate is None:
                    continue
                if start is None or rate is None:
                    problem = "Each bucket needs both its orders a day and its rate."
                    break
                rows.append((start, rate))
            starts = [a for a, _ in rows]
            if problem is None and not rows:
                problem = "Add at least one bucket, starting from 0 orders a day."
            elif problem is None and starts[0] != 0:
                problem = "The first bucket starts at 0 orders a day, so every day has a rate."
            elif problem is None and any(b <= a for a, b in zip(starts, starts[1:])):
                problem = "Each bucket starts above the one before it."
            if problem:
                self.rate_kind.errors.append(problem)
                ok = False
        elif not self.per_order_rate.data and not self.fixed_salary.data:
            self.per_order_rate.errors.append("Enter a rate per order, or a fixed salary.")
            ok = False
        if bool(self.fuel_percent.data) != bool(self.fuel_baseline.data):
            self.fuel_baseline.errors.append("A fuel surcharge needs both the percentage and the baseline price.")
            ok = False
        if self.mg_amount.data and not self.mg_qualifying_days.data:
            self.mg_qualifying_days.errors.append("Say how many days present the guarantee needs.")
            ok = False
        if bool(self.milestone_orders.data) != bool(self.milestone_bonus.data):
            self.milestone_bonus.errors.append("A milestone needs both the orders and the bonus.")
            ok = False
        return ok

    def bucket_rows(self) -> list[tuple[int, Decimal]]:
        return [(r.form.start.data, r.form.rate.data) for r in self.buckets if r.form.start.data is not None and r.form.rate.data is not None]

    def fill_buckets(self, pairs) -> None:
        for row, (start, rate) in zip(self.buckets, list(pairs) + [(None, None)] * BUCKET_ROWS):
            row.form.start.data, row.form.rate.data = start, rate


class AdvanceForm(FlaskForm):
    amount = _money("Amount to draw (AED)", required=True, top=100_000)


class FuelPriceForm(FlaskForm):
    month = DateField("Month (any day in it)", validators=[DataRequired(message="Enter the month.")])
    price = DecimalField("Special 95, AED a litre", places=2, render_kw={"inputmode": "decimal"},
                         validators=[DataRequired(message="Enter the price."), NumberRange(min=0.01, max=100)])


class LiabilityForm(FlaskForm):
    head = SelectField("Kind")
    description = _text("What it is, e.g. Licence loan", 140, "Describe it.")
    amount = _money("Amount", required=True)
    monthly_instalment = _money("Monthly instalment (leave empty to take it in one go, within limits)")
    start_date = DateField("From", validators=[DataRequired(message="Enter the date.")])
    moratorium_days = _days("Moratorium: days before the first instalment", 365, 0)
    consent_on_file = BooleanField("Written consent from the rider is on file")


class RunForm(FlaskForm):
    frequency = SelectField("Cycle", choices=[SelectChoice("weekly", "Weekly"), SelectChoice("monthly", "Monthly")])
    day = DateField("Any day in the cycle", validators=[DataRequired(message="Pick a day.")])


class NoteForm(FlaskForm):
    note = _text("Note for the maker", 240, "Say what needs fixing.", area=True)


class CaseForm(FlaskForm):
    workflow = SelectField("Workflow")
    rider = SelectField("Rider")
    title = _text("What happened", 140, "Describe it in a few words.")
    due = DateField("Due, or the last working day for an exit", validators=[DataRequired(message="Enter the date.")])


class OverrideForm(FlaskForm):
    condition = SelectField("Let the rider past")
    reason = _text("Reason", 200, "Give the reason: it is kept with your name.")
    until = DateField("Until", validators=[DataRequired(message="Enter the date.")])

    def validate_until(self, field):
        if field.data and not (today() <= field.data <= today() + timedelta(days=31)):
            raise ValidationError("Pick a date in the next 31 days.")


class PerformanceForm(FlaskForm):
    rider = SelectField("Rider")
    flag = _text("What was noticed", 140, "Say what was noticed.")
    intervention = _text("Intervention logged (e.g. Call on 12 Dec)", 140)
    action_plan = _text("Action plan", 140)
    review_date = DateField("Review on (optional)", validators=[Optional()])


class LeaveForm(FlaskForm):
    start_date = DateField("First day", validators=[DataRequired(message="Enter the first day.")])
    end_date = DateField("Last day", validators=[DataRequired(message="Enter the last day.")])
    notes = _text("Notes (optional)", 200)

    def validate_end_date(self, field):
        if self.start_date.data and field.data and field.data < self.start_date.data:
            raise ValidationError("The last day can't be before the first.")


class GrievanceForm(FlaskForm):
    category = SelectField("About", choices=[SelectChoice(c, c.capitalize()) for c in ("pay", "incentive", "deduction", "fine", "roster", "other")])
    subject = _text("Subject", 140, "Write a short subject.")
    message = _text("What happened", 2000, "Tell us what happened.", area=True)


class ReplyForm(FlaskForm):
    reply = _text("Reply to the rider", 2000, "Write the reply.", area=True)


TIME_RE = Regexp(r"^([01]\d|2[0-3]):[0-5]\d$", message="Use 24-hour time, like 08:00.")


class ShiftForm(FlaskForm):
    rider = SelectField("Rider")
    shift_date = DateField("Day", validators=[DataRequired(message="Pick the day.")])
    start = StringField("Start", default="08:00", validators=[DataRequired(), TIME_RE])
    end = StringField("End", default="17:00", validators=[DataRequired(), TIME_RE])
    break_at = StringField("Break at (optional)", validators=[Optional(), TIME_RE])


class CsvForm(FlaskForm):
    file = FileField("CSV file", render_kw={"accept": ".csv,text/csv"}, validators=[FileRequired(message="Choose a CSV file.")])


class DamageForm(FlaskForm):
    asset = SelectField("Vehicle")
    description = _text("Damage, e.g. Mirror", 120, "Say what was damaged.")
    event_date = DateField("Date", validators=[DataRequired(message="Enter the date.")])
    repair_cost = _money("Repair cost", required=True)
    rider_charge = _money("Charge the rider (taken within the 5 days' wage limit)")


class ClaimForm(FlaskForm):
    policy_label = _text("Policy, e.g. Vehicle, A 12345", 120, "Name the policy.")
    incident_date = DateField("Incident date", validators=[DataRequired(message="Enter the date.")])
    claimed_amount = _money("Claimed", required=True)
    recovered_amount = _money("Recovered so far")
    state = SelectField("State", choices=[SelectChoice("to_file", "To file"), SelectChoice("filed", "Filed"), SelectChoice("closed", "Closed")])




def _not_future(form, field):
    if field.data and field.data > today():
        raise ValidationError("That date is in the future.")


SERVICE_INTERVAL = {"validators": [Optional(), NumberRange(min=1, max=730, message="Use 1 to 730 days.")],
                    "render_kw": {"inputmode": "numeric"}}
OWNERS = [SelectChoice("unknown", "Not known"), SelectChoice("operator", "Operator"), SelectChoice("leased", "Leased"), SelectChoice("lsn", "LSN"), SelectChoice("partner", "Partner"), SelectChoice("rider", "Rider")]


class VehicleDetails:
    owner = SelectField("Owner", choices=OWNERS)
    service_interval_days = IntegerField("Service every (days, optional)", **SERVICE_INTERVAL)
    odometer_km = IntegerField("Odometer, km (optional)", render_kw={"inputmode": "numeric"}, validators=[Optional(), NumberRange(min=0, max=2_000_000)])
    service_due_km = IntegerField("Next service at, km (optional)", render_kw={"inputmode": "numeric"}, validators=[Optional(), NumberRange(min=0, max=2_000_000)])
    insurance_expiry = DateField("Insurance valid to (optional)", validators=[Optional()])
    registration_expiry = DateField("Registration valid to (optional)", validators=[Optional()])


class AssetForm(VehicleDetails, FlaskForm):
    rider = SelectField("Custodian", default="")  # choices: the pool plus riders of the vehicle's market, set in the view
    status = SelectField("Status", choices=[SelectChoice("ok", "In use"), SelectChoice("in_repair", "In repair"), SelectChoice("retired", "Retired")], default="ok")


class NewAssetForm(VehicleDetails, VehicleForm):
    last_service_date = DateField("Last serviced (optional)", validators=[Optional(), _not_future])


class ServiceForm(FlaskForm):
    event_date = DateField("Date", validators=[DataRequired(message="Enter the date."), _not_future])
    type = SelectField("What was done", choices=[SelectChoice("service", "Service"), SelectChoice("repair", "Repair"),
                                                 SelectChoice("inspection", "Inspection"), SelectChoice("other", "Other")])
    notes = TextAreaField("Notes (optional)", filters=[lambda v: v.strip() if v else v], validators=[Optional(), Length(max=500)])
    cost = DecimalField("Cost in AED (optional)", places=2, render_kw={"inputmode": "decimal"},
                        validators=[Optional(), NumberRange(min=0, max=100000, message="Use 0 to 100,000.")])
    odometer_km = IntegerField("Odometer now, km (optional)", render_kw={"inputmode": "numeric"}, validators=[Optional(), NumberRange(min=0, max=2_000_000)])
    next_due_km = IntegerField("Next service at, km (optional)", render_kw={"inputmode": "numeric"}, validators=[Optional(), NumberRange(min=0, max=2_000_000)])


class ReviewForm(FlaskForm):
    reason = StringField("Reason, if turning it down", filters=[lambda v: v.strip() if v else v], validators=[Length(max=200)])
    approve = SubmitField("Looks right")
    reject = SubmitField("Turn down")

    def validate_reason(self, field):
        if self.reject.data and not field.data:
            raise ValidationError("Tell the rider why, so they can fix it.")


class UnlockForm(FlaskForm):
    password = PasswordField("Your account password", validators=[DataRequired(), Length(max=128)])
