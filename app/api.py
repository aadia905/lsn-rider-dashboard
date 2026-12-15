"""A small API for client systems: POST a CSV (the same columns as the upload templates) with a key from Integrations.

    curl -X POST -H "Authorization: Bearer lsn_..." -H "Content-Type: text/csv" --data-binary @orders.csv \\
         https://<host>/api/v1/orders

Keys are per market and stored only as a hash. Each call is rate-limited and audit-logged.
"""

import hmac

import sqlalchemy as sa
from flask import Blueprint, abort, jsonify, request

from . import csrf, imports, limiter
from .models import ApiKey, db, utcnow
from .ops_admin import hash_token
from .policy import audit

bp = Blueprint("api", __name__, url_prefix="/api/v1")
csrf.exempt(bp)  # no browser session here: the bearer key is the credential


def _key() -> ApiKey:
    header = request.headers.get("Authorization", "")
    token = header[7:] if header.startswith("Bearer ") else ""
    key = db.session.scalar(sa.select(ApiKey).where(ApiKey.token_hash == hash_token(token), ApiKey.revoked_at.is_(None))) if token else None
    if key is None or not hmac.compare_digest(key.token_hash, hash_token(token)):
        audit("api_denied", None, request.endpoint)
        abort(401)
    return key


@bp.post("/<kind>")
@limiter.limit("30 per minute")
def upload(kind: str):
    if kind not in imports.API_KINDS:
        abort(404)
    key = _key()
    loaded, problems = imports.run(kind, request.get_data(cache=False)[: imports.MAX_CSV_BYTES + 1], [key.market], None)
    key.last_used_at = utcnow()
    db.session.commit()
    audit("api_" + kind, None, f"key={key.id} rows={loaded} problems={len(problems)}")
    return jsonify(loaded=loaded, problems=problems)
