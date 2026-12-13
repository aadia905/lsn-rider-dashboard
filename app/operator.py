import uuid

import sqlalchemy as sa
from flask import Blueprint, abort, g, redirect, render_template, request, url_for

from .auth import issue_temp_password
from .forms import IssueLoginForm
from .models import Rider, User, db
from .policy import audit, get_rider_or_404, riders_query, role_required

bp = Blueprint("operator", __name__, url_prefix="/operator")
bp.before_request(role_required("operator"))


@bp.get("/")
def home():
    page = db.paginate(
        riders_query(g.user).order_by(Rider.full_name),
        page=request.args.get("page", 1, type=int),
        per_page=50,
        max_per_page=50,
    )
    return render_template("operator/home.html", page=page)


@bp.route("/riders/<uuid:rider_id>/login", methods=["GET", "POST"])
def create_login(rider_id: uuid.UUID):
    rider = get_rider_or_404(g.user, rider_id)
    if rider.user is not None:
        return redirect(url_for("operator.home"))
    form = IssueLoginForm()
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        if db.session.scalar(sa.select(User.id).where(User.email == email)):
            form.email.errors.append("Another login already uses that email.")
        else:
            user = User(email=email, role="rider", rider=rider)
            temp = issue_temp_password(user)
            db.session.add(user)
            db.session.commit()
            audit("temp_password_issued", g.user.id, f"user={user.id}")
            return render_template("operator/temp_password.html", rider=rider, email=email, temp=temp)
    return render_template("operator/create_login.html", rider=rider, form=form)


@bp.post("/riders/<uuid:rider_id>/reset-password")
def reset_password(rider_id: uuid.UUID):
    rider = get_rider_or_404(g.user, rider_id)
    if rider.user is None:
        abort(404)
    temp = issue_temp_password(rider.user)  # also ends the rider's open sessions
    db.session.commit()
    audit("temp_password_issued", g.user.id, f"user={rider.user.id}")
    return render_template("operator/temp_password.html", rider=rider, email=rider.user.email, temp=temp)
