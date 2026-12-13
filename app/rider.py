import sqlalchemy as sa
from flask import Blueprint, g, redirect, render_template, url_for

from .forms import VehicleForm
from .models import Asset, Document, Rider, db, today
from .policy import audit, riders_query, role_required

bp = Blueprint("rider", __name__, url_prefix="/me")
bp.before_request(role_required("rider"))


# Never takes an id: everything hangs off the logged-in rider.
def _me() -> Rider:
    return db.session.scalar(riders_query(g.user))


def _my_vehicle(rider: Rider) -> Asset | None:
    # shortcut: one vehicle per rider, upgrade to a list if riders ever run two
    return db.session.scalar(sa.select(Asset).where(Asset.rider_id == rider.id).order_by(Asset.identifier).limit(1))


@bp.get("/")
def home():
    rider = _me()
    documents = db.session.scalars(
        sa.select(Document)
        .where(Document.rider_id == rider.id, Document.state == "current")
        .order_by(Document.expiry_date)
    ).all()
    return render_template(
        "rider/home.html",
        rider=rider,
        documents=documents,
        ready_cards=[d for d in documents if d.card_ready_at],
        vehicle=_my_vehicle(rider),
        today=today(rider.market),
    )


@bp.route("/vehicle", methods=["GET", "POST"])
def vehicle():
    rider = _me()
    asset = _my_vehicle(rider)
    form = VehicleForm()
    if not form.is_submitted() and asset:
        form.type.data, form.plate.data = asset.type, asset.identifier
    if form.validate_on_submit():
        taken = db.session.scalar(
            sa.select(Asset.id).where(Asset.identifier == form.plate.data, Asset.id != (asset.id if asset else None))
        )
        if taken:
            form.plate.errors.append("This number plate is already registered. Ask your operator.")
        else:
            if asset is None:
                asset = Asset(market=rider.market, rider_id=rider.id, owner="unknown")
                db.session.add(asset)
            # Only these two fields come from the form: no mass assignment.
            asset.type, asset.identifier = form.type.data, form.plate.data
            db.session.commit()
            audit("vehicle_saved", g.user.id, f"asset={asset.id}")
            return redirect(url_for("rider.home"))
    return render_template("rider/vehicle.html", form=form, is_new=asset is None)
