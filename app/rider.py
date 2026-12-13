import sqlalchemy as sa
from flask import Blueprint, g, render_template

from .models import Asset, Document, db, today
from .policy import riders_query, role_required

bp = Blueprint("rider", __name__, url_prefix="/me")
bp.before_request(role_required("rider"))


@bp.get("/")
def home():
    # Never takes an id: everything hangs off the logged-in rider.
    rider = db.session.scalar(riders_query(g.user))
    documents = db.session.scalars(
        sa.select(Document)
        .where(Document.rider_id == rider.id, Document.state == "current")
        .order_by(Document.expiry_date)
    ).all()
    assets = db.session.scalars(sa.select(Asset).where(Asset.rider_id == rider.id)).all()
    return render_template("rider/home.html", rider=rider, documents=documents, assets=assets, today=today(rider.market))
