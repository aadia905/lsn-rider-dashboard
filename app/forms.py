from flask_wtf import FlaskForm
from wtforms import EmailField, PasswordField, SelectField, StringField
from wtforms.fields import SelectChoice
from wtforms.validators import DataRequired, Email, EqualTo, Length, Regexp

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



class VehicleForm(FlaskForm):
    type = SelectField("Type", choices=[SelectChoice("bike", "Bike"), SelectChoice("cycle", "Cycle"), SelectChoice("car", "Car")])
    plate = StringField(
        "Number plate",
        filters=[lambda v: " ".join(v.upper().split()) if v else v],
        validators=[
            DataRequired(message="Enter the number plate."),
            Length(min=2, max=20, message="Use 2 to 20 characters."),
            Regexp(r"^[A-Z0-9 -]+$", message="Use letters, numbers, spaces and dashes only."),
        ],
    )
