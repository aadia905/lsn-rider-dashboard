from datetime import date

from flask_wtf import FlaskForm
from flask_wtf.file import FileField, FileRequired, MultipleFileField
from wtforms import (BooleanField, DateField, DateTimeLocalField, DecimalField, EmailField, FieldList, Form, FormField, IntegerField, PasswordField,
                     RadioField, SelectField, SelectMultipleField, StringField, SubmitField, TextAreaField)
from wtforms.fields import SelectChoice
from wtforms.widgets import CheckboxInput, ListWidget
from wtforms.validators import AnyOf, DataRequired, InputRequired, Email, EqualTo, Length, NumberRange, Optional, Regexp, ValidationError

from . import plates
from .imports import API_KINDS, MAX_DAILY_ORDERS
from .models import FREQUENCIES, GRIEVANCE_CATEGORIES, MODES, STATUSES, today
from .nationalities import NATIONALITIES

PASSWORD_MIN = 12


def strip(value):
    return value.strip() if value else value


def squash(value):
    return " ".join(value.split()) if value else value
UPLOAD_ACCEPT = ".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg"  # phones offer the right pickers


class LoginForm(FlaskForm):
    email = StringField("Email or phone", validators=[DataRequired(), Length(max=254)])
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



class VehicleForm(FlaskForm):
    type = SelectField("Type", choices=[SelectChoice("bike", "Motorbike"), SelectChoice("cycle", "Cycle")])
    plate_code = StringField(
        "Plate code",
        filters=[lambda v: v.replace(" ", "").upper() if v else v],
        render_kw={"maxlength": 3, "autocapitalize": "characters"},
    )
    plate_number = StringField(
        "Plate number",
        filters=[lambda v: v.strip() if v else v],
        render_kw={"inputmode": "numeric", "maxlength": 5},  # number keypad on phones
    )
    plate_markets = ["UAE"]  # the view sets the markets this vehicle can be in; NewAssetForm uses its market field

    def _plate_market(self) -> str:
        return self.plate_markets[0]

    @property
    def plate_hints(self) -> list[str]:
        if len(self.plate_markets) == 1:
            m = self.plate_markets[0]
            return [f"{plates.CODE_HINT[m]} {plates.NUMBER_HINT[m]}"]
        return [f"{m}: {plates.CODE_HINT[m]} {plates.NUMBER_HINT[m]}" for m in self.plate_markets]

    def validate(self, extra_validators=None):
        if not super().validate(extra_validators):
            return False
        code, number = self.plate_code.data or "", self.plate_number.data or ""
        if self.type.data == "cycle" and not code and not number:
            return True  # cycles carry no plate
        market = self._plate_market()
        if not code:
            self.plate_code.errors.append("Enter the plate code.")
        elif not plates.code_ok(market, code):
            self.plate_code.errors.append(f"Not a {market} plate code. {plates.CODE_HINT[market]}")
        if not number:
            self.plate_number.errors.append("Enter the plate number.")
        elif not plates.number_ok(market, number):
            self.plate_number.errors.append(plates.NUMBER_HINT[market])
        return not (self.plate_code.errors or self.plate_number.errors)

    @property
    def plate(self) -> str | None:
        return plates.join(self._plate_market(), self.plate_code.data, self.plate_number.data) if self.plate_code.data else None


class DocumentDetailsForm(FlaskForm):
    """Number and dates of a document: the same rules for one upload and for each row of a batch."""
    document_number = StringField(
        "Document number",
        filters=[lambda v: v.strip() if v else v],
        validators=[DataRequired(message="Enter the number printed on the document."), Length(max=40)],
    )
    issue_date = DateField("Issued on (if it has one)", validators=[Optional()])  # not every document has one
    expiry_date = DateField("Expires on", validators=[DataRequired(message="Enter the expiry date.")])

    def validate_issue_date(self, field):
        if field.data and field.data > today():
            raise ValidationError("The issue date can't be in the future.")
        if field.data and field.data.year < today().year - 30:
            raise ValidationError("Check the year.")

    def validate_expiry_date(self, field):
        if self.issue_date.data and field.data and field.data <= self.issue_date.data:
            raise ValidationError("The expiry date must be after the issue date.")
        if field.data and field.data.year > today().year + 15:  # no ordinary document runs longer
            raise ValidationError("Check the year.")


class UploadForm(DocumentDetailsForm):
    document_type = SelectField("Document")
    file = FileField("File (PDF, PNG or JPG, up to 5 MB)", render_kw={"accept": UPLOAD_ACCEPT},
                     validators=[FileRequired(message="Choose a file.")])


class DocumentForm(UploadForm):
    """An operator may record a document's details without a scan."""
    file = FileField("File (optional: PDF, PNG or JPG, up to 5 MB)", render_kw={"accept": UPLOAD_ACCEPT})
    other_name = StringField("Name of the document", filters=[lambda v: v.strip() if v else v], validators=[Optional(), Length(max=80)])


def _check_birth_year(form, field):
    if field.data and not (1940 <= field.data.year <= today().year - 16):
        raise ValidationError("Check the year.")


DEDUCTION_ROWS = 4


class DeductionForm(Form):
    """A recurring deduction under one of the market's heads (accommodation, SIM...). Blank rows are ignored."""
    head = SelectField("Deduction", default="", validate_choice=False)  # choices: the market's heads, set in the view
    amount = DecimalField("Amount a month", places=2, render_kw={"inputmode": "decimal"},
                          validators=[Optional(), NumberRange(min=0.01, max=100_000, message="Use 0.01 to 100,000.")])
    ends_on = DateField("Until (optional)", validators=[Optional()])

    def validate(self, extra_validators=None):
        if not super().validate(extra_validators):
            return False
        if bool(self.head.data) != (self.amount.data is not None):
            (self.amount if self.head.data else self.head).errors.append("Fill in both, or leave both empty.")
            return False
        return True


class RiderForm(FlaskForm):
    full_name = StringField("Full name", filters=[lambda v: v.strip() if v else v], validators=[DataRequired(message="Enter the rider's name."), Length(max=120)])
    market = SelectField("Market")
    nationality = SelectField("Nationality", validators=[DataRequired(message="Choose the nationality.")],
                              choices=[SelectChoice("", "Choose a country")] + [SelectChoice(n, n) for n in NATIONALITIES])
    phone = StringField("Phone (optional)", filters=[lambda v: v.strip() if v else v], render_kw={"inputmode": "tel", "autocomplete": "off"},
                        validators=[Optional(), Regexp(r"^\+?[0-9 ]{7,20}$", message="Use digits, spaces and an optional + at the start.")])
    date_of_birth = DateField("Date of birth (optional)", validators=[Optional(), _check_birth_year])
    deployment_date = DateField("Deployed on (optional)", validators=[Optional()])
    status = SelectField("Status", choices=[SelectChoice(k, v) for k, v in STATUSES.items() if k in ("onboarding", "active", "inactive")])
    manpower_partner = StringField("Manpower partner (optional)", filters=[strip], validators=[Optional(), Length(max=120)])
    mode = SelectField("Rides as", default="biker", choices=[SelectChoice(k, v) for k, v in MODES.items()])
    clients = SelectMultipleField("Rate cards (each rate card name applies to its orders)", widget=ListWidget(prefix_label=False),
                                  option_widget=CheckboxInput())  # choices: clients of the operator's markets, set in the view
    store = StringField("Store or hub (optional, picks a store's own rate card)", filters=[strip], validators=[Optional(), Length(max=80)])
    accommodation = StringField("Accommodation (optional)", filters=[strip], validators=[Optional(), Length(max=120)])
    visa_sponsor = StringField("Visa sponsor (optional)", filters=[strip], validators=[Optional(), Length(max=120)])
    emergency_contact_name = StringField("Emergency contact (optional)", filters=[strip], validators=[Optional(), Length(max=120)])
    emergency_contact_phone = StringField("Emergency contact's phone (optional)", filters=[strip], render_kw={"inputmode": "tel", "autocomplete": "off"},
                                          validators=[Optional(), Regexp(r"^\+?[0-9 ]{7,20}$", message="Use digits, spaces and an optional + at the start.")])
    bank_name = StringField("Bank (optional)", filters=[strip], validators=[Optional(), Length(max=80)])
    iban = StringField("IBAN (optional)", filters=[lambda v: v.replace(" ", "").upper() if v else v], render_kw={"autocomplete": "off"},
                       validators=[Optional(), Regexp(r"^(AE\d{21}|SA\d{22})$", message="Use AE and 21 digits, or SA and 22.")])
    deductions = FieldList(FormField(DeductionForm), min_entries=DEDUCTION_ROWS, max_entries=DEDUCTION_ROWS)




class OrdersForm(FlaskForm):
    file = FileField("Orders CSV (rider,date,client = rate card name,orders,hours; up to 2 MB)", render_kw={"accept": ".csv,text/csv"},
                     validators=[FileRequired(message="Choose the CSV file.")])


class DayOrdersForm(FlaskForm):
    rider = SelectField("Rider")  # choices and the date's range: set in the view
    client = SelectField("Rate card")
    date = DateField("Date", validators=[DataRequired(message="Enter the date.")])
    orders = IntegerField("Orders (0 with no hours or figures removes the day)", render_kw={"inputmode": "numeric"},
                          validators=[InputRequired(message="Enter the orders, or 0."), NumberRange(min=0, max=MAX_DAILY_ORDERS, message=f"Use 0 to {MAX_DAILY_ORDERS}.")])
    hours = StringField("Hours (optional; blank keeps the saved hours)", filters=[strip], render_kw={"inputmode": "decimal"})
    figures = StringField("Other figures (optional), like km=42.5, tips=10; untyped ones are kept, type km=0 to clear one", filters=[strip], validators=[Length(max=500)])


class ImportForm(FlaskForm):
    kind = SelectField("What's in the file")  # choices: imports.KINDS, set in the view
    file = FileField("CSV file (up to 2 MB)", render_kw={"accept": ".csv,text/csv"}, validators=[FileRequired(message="Choose the CSV file.")])


class NameSettingsForm(FlaskForm):
    """A rate card name's own settings: edited on the card page."""
    name = StringField("Rate card name", filters=[squash], validators=[DataRequired(message="Enter the rate card name."), Length(max=80)])
    frequency = SelectField("Paid", choices=[SelectChoice(k, v) for k, v in FREQUENCIES.items()])
    billing_rate = DecimalField("Billed per order (empty means none; for the margin report)", places=2,
                                render_kw={"inputmode": "decimal"}, validators=[Optional(), NumberRange(min=0, max=10_000)])


MONEY = {"places": 2, "render_kw": {"inputmode": "decimal"}}


class MgForm(FlaskForm):
    minimum_guarantee = DecimalField("Minimum guarantee a cycle (0 for none)", default=0,
                                     validators=[InputRequired(message="Enter the MG, or 0."), NumberRange(min=0, max=1_000_000)], **MONEY)
    mg_min_days = IntegerField("Days present to qualify for the MG", render_kw={"inputmode": "numeric"},
                               validators=[DataRequired(message="Enter the days."), NumberRange(min=1, max=31, message="Use 1 to 31.")])
    mg_min_orders = IntegerField("Orders to qualify for the MG (optional)", render_kw={"inputmode": "numeric"},
                                 validators=[Optional(), NumberRange(min=0, max=100_000)])


class RateCardForm(MgForm):
    name = StringField("Rate card name (usually the client company)", filters=[squash],
                       render_kw={"list": "card-names"}, validators=[DataRequired(message="Enter the rate card name."), Length(max=80)])
    market = SelectField("Market")
    frequency = SelectField("Paid", choices=[SelectChoice("", "Keep (new: monthly)")] + [SelectChoice(k, v) for k, v in FREQUENCIES.items()],
                            validate_choice=False, validators=[Optional(), AnyOf(list(FREQUENCIES), message="Choose weekly or monthly.")])
    billing_rate = DecimalField("Billed per order (empty keeps the current value; for the margin report)", places=2,
                                render_kw={"inputmode": "decimal"}, validators=[Optional(), NumberRange(min=0, max=10_000)])
    mode = SelectField("Mode", choices=[SelectChoice(k, v) for k, v in MODES.items()])
    store = StringField("Store or hub (optional: empty means every store)", filters=[strip], validators=[Optional(), Length(max=80)])
    effective_from = DateField("In force from", validators=[DataRequired(message="Enter the date the card starts.")])


RULE_KINDS = {"per_order": "Per order", "tiers": "Bands", "per_km": "Per km", "fixed": "Fixed amount a cycle",
              "fuel_per_order": "Fuel per order", "fuel_stipend": "Fuel stipend (motorcyclists only)",
              "incentive": "Incentive on top of the guarantee", "formula": "Your own formula"}
# Which of the form's fields each kind reads (the params ratecards.build gets)
RULE_PARAMS = {"per_order": ("rate",), "tiers": ("figure", "tiers", "mode"), "per_km": ("rate", "after"), "fixed": ("amount",),
               "fuel_per_order": ("amount",), "fuel_stipend": ("amount", "per"), "incentive": ("amount", "min_orders", "min_days"),
               "formula": ("formula", "after_mg")}


class RuleForm(FlaskForm):
    kind = RadioField("Kind of rule", choices=[SelectChoice(k, v) for k, v in RULE_KINDS.items()], validators=[InputRequired(message="Choose the kind of rule.")])
    label = StringField("Name on the payslip (optional)", filters=[strip], validators=[Optional(), Length(max=80)])
    rate = StringField("Rate", filters=[strip], render_kw={"inputmode": "decimal"})
    after = StringField("Pay only for km beyond this distance (optional)", filters=[strip], render_kw={"inputmode": "decimal"})
    figure = StringField("What the bands count", default="orders", filters=[strip])
    tiers = TextAreaField("Bands, one per line", filters=[strip])
    mode = RadioField("How the bands pay", validate_choice=False, default="slab",
                      choices=[SelectChoice("slab", "Each band at its own rate"), SelectChoice("whole", "The band reached sets the rate for every one")])
    amount = StringField("Amount", filters=[strip], render_kw={"inputmode": "decimal"})
    per = RadioField("How often the fuel stipend is paid", validate_choice=False, default="cycle",
                     choices=[SelectChoice("cycle", "A cycle, less unpaid leave"), SelectChoice("day", "A day worked")])
    min_orders = StringField("Pay only if orders reach (optional)", filters=[strip], render_kw={"inputmode": "numeric"})
    min_days = StringField("and days present reach (optional)", filters=[strip], render_kw={"inputmode": "numeric"})
    formula = TextAreaField("Formula", filters=[strip], validators=[Length(max=500)])
    after_mg = BooleanField("Pay it on top of the guarantee")

    def params(self) -> dict[str, str]:
        return {name: ("y" if self[name].data else "") if name == "after_mg" else (self[name].data or "")
                for name in RULE_PARAMS.get(self.kind.data, ())}


class TryForm(FlaskForm):
    figures = StringField("Figures", default="orders=400, days=26, km=900, share=1", filters=[strip],
                          validators=[DataRequired(message="Enter some figures, like orders=400."), Length(max=500)])


class OverrideForm(FlaskForm):
    amount = DecimalField("Final payout", validators=[InputRequired(message="Enter the amount."), NumberRange(min=0, max=1_000_000)], **MONEY)
    reason = StringField("Reason (riders don't see it)", filters=[lambda v: v.strip() if v else v],
                         validators=[DataRequired(message="Say why the calculated figure is wrong."), Length(max=200)])


def _not_future(form, field):
    if field.data and field.data > today():
        raise ValidationError("That date is in the future.")


SERVICE_INTERVAL = {"validators": [Optional(), NumberRange(min=1, max=730, message="Use 1 to 730 days.")],
                    "render_kw": {"inputmode": "numeric"}}
OWNERS = [SelectChoice("unknown", "Not known"), SelectChoice("lsn", "LSN"), SelectChoice("partner", "Partner"), SelectChoice("rider", "Rider")]


ASSET_STATUSES = [SelectChoice("active", "In use"), SelectChoice("in_repair", "In repair"), SelectChoice("off_road", "Off road"),
                  SelectChoice("retired", "Retired")]
KM = {"render_kw": {"inputmode": "numeric"}, "validators": [Optional(), NumberRange(min=0, max=2_000_000)]}


class AssetForm(FlaskForm):
    rider = SelectField("Rider", default="")  # choices: the pool plus riders of the vehicle's market, set in the view
    owner = SelectField("Owner", choices=OWNERS)
    status = SelectField("Status", choices=ASSET_STATUSES, default="active")
    service_interval_days = IntegerField("Service every (days, optional)", **SERVICE_INTERVAL)
    service_interval_km = IntegerField("…or every (km, optional)", render_kw={"inputmode": "numeric"},
                                       validators=[Optional(), NumberRange(min=1, max=100_000)])
    odometer_km = IntegerField("Odometer now (km, optional)", **KM)
    service_booked_on = DateField("Booked in for service on (optional: off the roster that day)", validators=[Optional()])
    registration_expiry = DateField("Registration expires (optional)", validators=[Optional()])
    insurance_policy = StringField("Insurance policy (optional)", filters=[strip], validators=[Optional(), Length(max=60)])
    insurance_expiry = DateField("Insurance expires (optional)", validators=[Optional()])


class NewAssetForm(VehicleForm):
    market = SelectField("Market")  # choices: the operator's markets, set in the view

    def _plate_market(self) -> str:
        return self.market.data if self.market.data in plates.RULES else self.plate_markets[0]
    owner = SelectField("Owner", choices=OWNERS)
    service_interval_days = IntegerField("Service every (days, optional)", **SERVICE_INTERVAL)
    last_service_date = DateField("Last serviced (optional)", validators=[Optional(), _not_future])


class ServiceForm(FlaskForm):
    event_date = DateField("Date", validators=[DataRequired(message="Enter the date."), _not_future])
    type = SelectField("What was done", choices=[SelectChoice("service", "Service"), SelectChoice("repair", "Repair"),
                                                 SelectChoice("inspection", "Inspection"), SelectChoice("other", "Other")])
    notes = TextAreaField("Notes (optional)", filters=[lambda v: v.strip() if v else v], validators=[Optional(), Length(max=500)])
    cost = DecimalField("Cost (optional)", places=2, render_kw={"inputmode": "decimal"},
                        validators=[Optional(), NumberRange(min=0, max=100000, message="Use 0 to 100,000.")])
    km = IntegerField("Odometer at the time (km, optional)", **KM)


class ReviewForm(FlaskForm):
    reason = StringField("Reason, if turning it down", filters=[lambda v: v.strip() if v else v], validators=[Length(max=200)])
    approve = SubmitField("Looks right")
    reject = SubmitField("Turn down")

    def validate_reason(self, field):
        if self.reject.data and not field.data:
            raise ValidationError("Tell the rider why, so they can fix it.")


class BulkUploadForm(FlaskForm):
    files = MultipleFileField("Scans (PDF, PNG or JPG, up to 5 MB each)",
                              render_kw={"accept": UPLOAD_ACCEPT, "multiple": True})
    rider = SelectField("Whose scans are these? (optional)", default="")  # choices set in the view


class UnlockForm(FlaskForm):
    password = PasswordField("Your account password", validators=[DataRequired(), Length(max=128)])


MONEY_REQUIRED = {"places": 2, "render_kw": {"inputmode": "decimal"}}


def _amount(label, low=0.01, required=True):
    return DecimalField(label, validators=[DataRequired(message="Enter the amount.") if required else Optional(),
                                           NumberRange(min=low, max=1_000_000)], **MONEY_REQUIRED)


def _text(label, max_len, required=True, area=False):
    field = TextAreaField if area else StringField
    return field(label, filters=[strip], validators=[DataRequired(message=f"Fill in: {label.lower()}.") if required else Optional(),
                                                     Length(max=max_len)])


class LoanForm(FlaskForm):
    name = _text("What the loan is for", 80)
    principal = _amount("Amount lent")
    instalment = _amount("Deducted each pay cycle")
    start_date = DateField("Lent on", validators=[DataRequired(message="Enter the date.")])
    moratorium_days = IntegerField("Days before the first deduction (moratorium)", default=30, render_kw={"inputmode": "numeric"},
                                   validators=[InputRequired(message="Enter the days, or 0."), NumberRange(min=0, max=365)])


class HeadForm(FlaskForm):
    name = _text("Name", 80)
    priority = IntegerField("Priority (1 is taken first)", render_kw={"inputmode": "numeric"},
                            validators=[DataRequired(message="Enter the priority."), NumberRange(min=1, max=999)])
    cap = DecimalField("Most taken a pay cycle (optional)", validators=[Optional(), NumberRange(min=0, max=1_000_000)], **MONEY_REQUIRED)


class NoteForm(FlaskForm):
    note = _text("Note", 300)


class FineDecisionForm(FlaskForm):
    rider = SelectField("Rider (for a fine no one was matched to)", default="", validate_choice=False)
    note = _text("Note (optional)", 300, required=False)
    charge = SubmitField("Charge the rider")
    waive = SubmitField("Waive it")


class DamageForm(FlaskForm):
    rider = SelectField("Rider responsible", default="")  # choices set in the view
    event_date = DateField("Date", validators=[DataRequired(message="Enter the date."), _not_future])
    description = _text("What happened", 300)
    repair_cost = _amount("Repair cost", low=0)
    chargeable = _amount("Chargeable to the rider", low=0)

    def validate_chargeable(self, field):
        if self.repair_cost.data is not None and field.data is not None and field.data > self.repair_cost.data:
            raise ValidationError("Can't charge more than the repair cost.")


class DecisionForm(FlaskForm):
    approve = SubmitField("Approve")
    reject = SubmitField("Turn down")


class IncidentForm(FlaskForm):
    occurred_on = DateField("Date of the accident", validators=[DataRequired(message="Enter the date."), _not_future])
    asset = SelectField("Vehicle involved", default="")  # choices set in the view
    description = _text("What happened", 2000, area=True)
    evidence = FileField("Photo or report (optional: PDF, PNG or JPG, up to 5 MB)", render_kw={"accept": UPLOAD_ACCEPT})


class ClaimForm(FlaskForm):
    insurer = _text("Insurer", 80)
    claim_number = _text("Claim number", 60)
    claim_amount = _amount("Amount claimed", low=0)
    status = SelectField("Status", choices=[SelectChoice(s, s.capitalize()) for s in ("filed", "approved", "rejected", "settled")])
    settled_amount = _amount("Amount paid by the insurer (optional)", low=0, required=False)
    rider_recovery = _amount("Rider's share, recovered through deductions (optional)", low=0, required=False)


class TaskDoneForm(FlaskForm):
    cost = _amount("What the renewal cost (optional)", low=0, required=False)
    to_loan = BooleanField("Recover the cost from the rider as a loan")
    instalment = _amount("Instalment a pay cycle (if a loan)", required=False)
    moratorium_days = IntegerField("Days before the first deduction", default=30, render_kw={"inputmode": "numeric"},
                                   validators=[Optional(), NumberRange(min=0, max=365)])

    def validate(self, extra_validators=None):
        ok = super().validate(extra_validators)
        if self.to_loan.data and not (self.cost.data and self.instalment.data):
            self.instalment.errors.append("A loan needs the cost and an instalment.")
            ok = False
        return ok


class TaskForm(FlaskForm):
    title = _text("Task", 200)
    due_date = DateField("Due", validators=[DataRequired(message="Enter the date.")])
    owner = SelectField("Owner", default="")  # choices: operators of the market, set in the view


class OwnerForm(FlaskForm):
    owner = SelectField("Owner", default="")


class LeaveForm(FlaskForm):
    start_date = DateField("From", validators=[DataRequired(message="Enter the first day.")])
    end_date = DateField("To (the last day off)", validators=[DataRequired(message="Enter the last day.")])
    reason = _text("Reason (optional)", 200, required=False)

    def validate_end_date(self, field):
        if self.start_date.data and field.data and field.data < self.start_date.data:
            raise ValidationError("The last day can't be before the first.")
        if self.start_date.data and field.data and (field.data - self.start_date.data).days > 90:
            raise ValidationError("At most 90 days at a time.")


class LeaveDecisionForm(FlaskForm):
    paid = BooleanField("Paid leave (counts as days present; unpaid leave reduces any fixed salary)")
    approve = SubmitField("Approve")
    reject = SubmitField("Turn down")


class InterventionForm(FlaskForm):
    flag = _text("Why (the flag)", 120)
    action_plan = _text("What was agreed", 500, area=True)
    follow_up_on = DateField("Follow up on (optional)", validators=[Optional()])
    outcome = _text("Outcome (optional)", 300, required=False)


class BlockForm(FlaskForm):
    reason = _text("Reason", 200)


class AdjustmentForm(FlaskForm):
    kind = SelectField("What", choices=[SelectChoice("recovery", "Money recovered outside payroll"),
                                        SelectChoice("write_off", "Write off (another operator must approve)")])
    amount = _amount("Amount")
    note = _text("Note", 200)


class ExitForm(FlaskForm):
    exit_date = DateField("Last working day", validators=[DataRequired(message="Enter the last working day.")])


class ChecksForm(FlaskForm):
    checks = SelectMultipleField("Checklist", widget=ListWidget(prefix_label=False), option_widget=CheckboxInput())


class GrievanceForm(FlaskForm):
    category = SelectField("About", choices=[SelectChoice(k, v) for k, v in GRIEVANCE_CATEGORIES.items()])
    subject = _text("Subject", 120)
    body = _text("Tell us what happened", 2000, area=True)


class ReplyForm(FlaskForm):
    reply = _text("Reply to the rider", 2000, area=True)
    close = BooleanField("Close the issue")


class AdvanceForm(FlaskForm):
    amount = _amount("Amount")


class ApiKeyForm(FlaskForm):
    name = _text("Who uses this key (the client system)", 80)
    market = SelectField("Market")
    kinds = SelectMultipleField("What this key may send", widget=ListWidget(prefix_label=False), option_widget=CheckboxInput(),
                                choices=[SelectChoice(k, k) for k in API_KINDS])  # none ticked: the key can't send anything


class TransferForm(FlaskForm):
    note = _text("Note", 200)
    action = SelectField("What happened", choices=[SelectChoice("rejected", "The bank rejected it"),
                                                   SelectChoice("pending", "Fixed: send it in the next bank file"),
                                                   SelectChoice("resolved", "Paid another way: close it")])


class LookupForm(FlaskForm):
    class Meta:
        csrf = False  # a GET search
    plate = StringField("Plate", filters=[lambda v: v.strip().upper() if v else v], validators=[DataRequired(), Length(max=40)])
    at = DateTimeLocalField("Date and time", format="%Y-%m-%dT%H:%M", validators=[DataRequired()])


class OperatorLeaveForm(LeaveForm):
    paid = BooleanField("Paid leave")


class TaskMarketForm(TaskForm):
    market = SelectField("Market")
