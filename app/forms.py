import re

from flask_wtf import FlaskForm
from wtforms import EmailField, PasswordField, SelectField, StringField
from wtforms.fields import SelectChoice
from wtforms.validators import DataRequired, Email, EqualTo, Length, Optional, Regexp

PASSWORD_MIN = 12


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
