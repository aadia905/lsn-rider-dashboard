import re
from datetime import date

from flask_wtf import FlaskForm
from flask_wtf.file import FileField, FileRequired, MultipleFileField
from wtforms import DateField, DecimalField, EmailField, IntegerField, PasswordField, SelectField, SelectMultipleField, StringField, SubmitField, TextAreaField
from wtforms.fields import SelectChoice
from wtforms.widgets import CheckboxInput, ListWidget
from wtforms.validators import DataRequired, Email, EqualTo, Length, NumberRange, Optional, Regexp, ValidationError

from .models import today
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



# UAE plates: a 1-2 letter code (A-Z, or a doubled letter AA-ZZ) then up to five digits, e.g. B87444.
PLATE_CODES = [chr(c) for c in range(ord("A"), ord("Z") + 1)] + [chr(c) * 2 for c in range(ord("A"), ord("Z") + 1)]
PLATE_RE = re.compile(r"^([A-Z]{1,2})(\d{1,5})$")


class VehicleForm(FlaskForm):
    type = SelectField("Type", choices=[SelectChoice("bike", "Bike"), SelectChoice("cycle", "Cycle"), SelectChoice("car", "Car")])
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


class DocumentDetailsForm(FlaskForm):
    """Number and dates of a document: the same rules for one upload and for each row of a batch."""
    document_number = StringField(
        "Document number",
        filters=[lambda v: v.strip() if v else v],
        validators=[DataRequired(message="Enter the number printed on the document."), Length(max=40)],
    )
    issue_date = DateField("Issued on", validators=[DataRequired(message="Enter the issue date.")])
    expiry_date = DateField("Expires on", validators=[DataRequired(message="Enter the expiry date.")])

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


class RiderForm(FlaskForm):
    full_name = StringField("Full name", filters=[lambda v: v.strip() if v else v], validators=[DataRequired(message="Enter the rider's name."), Length(max=120)])
    market = SelectField("Market")
    nationality = SelectField("Nationality", validators=[DataRequired(message="Choose the nationality.")],
                              choices=[SelectChoice("", "Choose a country")] + [SelectChoice(n, n) for n in NATIONALITIES])
    phone = StringField("Phone (optional)", filters=[lambda v: v.strip() if v else v], render_kw={"inputmode": "tel", "autocomplete": "off"},
                        validators=[Optional(), Regexp(r"^\+?[0-9 ]{7,20}$", message="Use digits, spaces and an optional + at the start.")])
    date_of_birth = DateField("Date of birth (optional)", validators=[Optional(), _check_birth_year])
    deployment_date = DateField("Deployed on (optional)", validators=[Optional()])
    status = SelectField("Status", choices=[SelectChoice("onboarding", "Onboarding"), SelectChoice("active", "Active"),
                                            SelectChoice("inactive", "Inactive")])
    manpower_partner = StringField("Manpower partner (optional)", filters=[lambda v: v.strip() if v else v], validators=[Optional(), Length(max=120)])
    salary = DecimalField("Salary in AED (optional)", places=2, render_kw={"inputmode": "decimal"},
                          validators=[Optional(), NumberRange(min=0, max=10_000_000, message="Enter an amount from 0 to 10,000,000.")])
    salary_period = SelectField("Salary is", default="monthly", choices=[SelectChoice("monthly", "Monthly"), SelectChoice("yearly", "Yearly")])
    recovery_amount = DecimalField("Onboarding cost to recover in AED (optional; taken off in 12 equal months)", places=2,
                                   render_kw={"inputmode": "decimal"},
                                   validators=[Optional(), NumberRange(min=0, max=1_000_000, message="Enter an amount from 0 to 1,000,000.")])




def _not_future(form, field):
    if field.data and field.data > today():
        raise ValidationError("That date is in the future.")


SERVICE_INTERVAL = {"validators": [Optional(), NumberRange(min=1, max=730, message="Use 1 to 730 days.")],
                    "render_kw": {"inputmode": "numeric"}}
OWNERS = [SelectChoice("unknown", "Not known"), SelectChoice("lsn", "LSN"), SelectChoice("partner", "Partner"), SelectChoice("rider", "Rider")]


class AssetForm(FlaskForm):
    rider = SelectField("Rider", default="")  # choices: the pool plus riders of the vehicle's market, set in the view
    owner = SelectField("Owner", choices=OWNERS)
    service_interval_days = IntegerField("Service every (days, optional)", **SERVICE_INTERVAL)


class NewAssetForm(VehicleForm):
    owner = SelectField("Owner", choices=OWNERS)
    service_interval_days = IntegerField("Service every (days, optional)", **SERVICE_INTERVAL)
    last_service_date = DateField("Last serviced (optional)", validators=[Optional(), _not_future])


class ServiceForm(FlaskForm):
    event_date = DateField("Date", validators=[DataRequired(message="Enter the date."), _not_future])
    type = SelectField("What was done", choices=[SelectChoice("service", "Service"), SelectChoice("repair", "Repair"),
                                                 SelectChoice("inspection", "Inspection"), SelectChoice("other", "Other")])
    notes = TextAreaField("Notes (optional)", filters=[lambda v: v.strip() if v else v], validators=[Optional(), Length(max=500)])
    cost = DecimalField("Cost in AED (optional)", places=2, render_kw={"inputmode": "decimal"},
                        validators=[Optional(), NumberRange(min=0, max=100000, message="Use 0 to 100,000.")])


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
