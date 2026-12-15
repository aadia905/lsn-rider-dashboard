"""The tracked document set of each market and the fields each document type carries (the build pack, 14 Dec 2026;
the AMNET sheet adds the UAE visa and labour contract).

Every document shares the core record (number, issue date, expiry date); a type's own fields live in
`Document.details`. Religion is printed on the Iqama but is deliberately not a field anywhere.
"""

import re
from dataclasses import dataclass, field
from datetime import date

import sqlalchemy as sa
from wtforms import DateField, SelectField, StringField
from wtforms.fields import SelectChoice
from wtforms.validators import DataRequired, Length, Optional

from .models import Document, DocumentType, db
from .nationalities import NATIONALITIES

EMIRATES_ID, IQAMA, LICENCE, INSURANCE = "Emirates ID", "Iqama", "Driving licence", "Insurance card"
VISA, LABOUR, MEDICAL = "Visa", "Labour contract", "Medical test"
EMIRATES = ["Abu Dhabi", "Dubai", "Sharjah", "Ajman", "Umm Al Quwain", "Ras Al Khaimah", "Fujairah"]
MOTORCYCLE = "Motorcycle"
LICENCE_CLASSES = [MOTORCYCLE, "Light vehicle", "Heavy vehicle"]
BLOOD_TYPES = ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"]
EMIRATES_ID_RE = re.compile(r"^784-\d{4}-\d{7}-\d$")
IQAMA_RE = re.compile(r"^2\d{9}$")  # resident numbers begin with 2
VISA_RE = re.compile(r"^\d{3}/\d{4}/\d{1,8}$")  # the residence file number: emirate code / year / serial


@dataclass
class Extra:
    key: str
    label: str
    choices: list[str] | None = None
    is_date: bool = False
    required: bool = False


@dataclass
class Spec:
    number_label: str = "Document number"
    number_re: re.Pattern | None = None
    number_hint: str | None = None
    issue_label: str = "Issued on"
    extras: list[Extra] = field(default_factory=list)


NAME = Extra("name", "Name")
NAME_EN, NAME_AR = Extra("name_en", "Name (English)"), Extra("name_ar", "Name (Arabic)")
NATIONALITY = Extra("nationality", "Nationality", choices=NATIONALITIES)
BIRTH = Extra("date_of_birth", "Date of birth", is_date=True)
INSURANCE_SPEC = Spec("Policy number", issue_label="Start date", extras=[
    Extra("insurer", "Insurer"), Extra("insured_party", "Insured party"), Extra("cover_type", "Cover type"),
    Extra("vehicle", "Vehicle or plate (if the policy is tied to a vehicle)"),
])

# (market, type name) -> spec. The tracked set per market, in this order; for_mode: required only for that mode.
SPECS: dict[tuple[str, str], Spec] = {
    ("UAE", EMIRATES_ID): Spec("ID number", EMIRATES_ID_RE, "784-YYYY-NNNNNNN-C", extras=[
        NAME_EN, NAME_AR, NATIONALITY, BIRTH, Extra("sex", "Sex", choices=["Male", "Female"]),
        Extra("card_number", "Card number (changes on reissue)"),
    ]),
    ("UAE", LICENCE): Spec("Licence number", extras=[
        NAME, NATIONALITY, BIRTH, Extra("licence_class", "Vehicle class", choices=LICENCE_CLASSES, required=True),
    ]),
    ("UAE", INSURANCE): INSURANCE_SPEC,
    ("UAE", VISA): Spec("File number", VISA_RE, "201/YYYY/NNNNNNN", extras=[
        Extra("uid", "UID number"), Extra("visa_type", "Visa type", choices=["Employment", "Residence", "Other"]),
        Extra("sponsor", "Sponsor"), Extra("profession", "Profession"), Extra("place_of_issue", "Place of issue", choices=EMIRATES),
    ]),
    ("UAE", LABOUR): Spec("Contract number", issue_label="Start date", extras=[
        Extra("employer", "Employer"), Extra("job_title", "Job title"),
        Extra("contract_type", "Contract type", choices=["Limited", "Unlimited"]),
    ]),
    ("KSA", IQAMA): Spec("ID number", IQAMA_RE, "10 digits, starting with 2", extras=[
        NAME_EN, NAME_AR, NATIONALITY, BIRTH, Extra("place_of_birth", "Place of birth"), Extra("occupation", "Occupation"),
        Extra("employer_id", "Employer ID"), Extra("employer_name", "Employer name"), Extra("place_of_issue", "Place of issue"),
        Extra("place_of_work", "Place of work (region)"), Extra("version_number", "Version number (goes up on reissue)"),
    ]),
    ("KSA", LICENCE): Spec("ID number (the Iqama number)", IQAMA_RE, "10 digits, starting with 2", extras=[
        Extra("licence_class", "Licence type", choices=LICENCE_CLASSES, required=True), BIRTH, NATIONALITY,
        Extra("blood_type", "Blood type", choices=BLOOD_TYPES),
    ]),
    ("KSA", INSURANCE): INSURANCE_SPEC,
    ("UAE", MEDICAL): Spec("Certificate number"),
    ("KSA", MEDICAL): Spec("Certificate number"),
}
FOR_MODE = {LICENCE: "biker"}  # cyclists need no licence
RIDER_UPLOADS = {LICENCE, MEDICAL}  # riders upload these themselves
NOT_REQUIRED = {MEDICAL}  # tracked and uploadable, but never listed as "missing"
PASSWORD_PROTECTED = {LABOUR}  # the rider's download is a PDF locked with their birthday


def tracked(market: str) -> list[str]:
    return [name for m, name in SPECS if m == market]


def ensure_types(market: str) -> list[DocumentType]:
    """The market's document types, creating its tracked set first if any are missing (a fresh install has none).
    Runs on every start and on both upload pages."""
    types = db.session.scalars(sa.select(DocumentType).where(DocumentType.market == market).order_by(DocumentType.name)).all()
    missing = [name for name in tracked(market) if name not in {t.name for t in types}]
    if missing:  # shortcut: two first-time requests at the same instant could clash on the unique name; a reload fixes it
        db.session.add_all(DocumentType(market=market, name=n, for_mode=FOR_MODE.get(n), rider_uploads=n in RIDER_UPLOADS, required=n not in NOT_REQUIRED,
                                        password_protected=n in PASSWORD_PROTECTED) for n in missing)
        db.session.commit()
        types = db.session.scalars(sa.select(DocumentType).where(DocumentType.market == market).order_by(DocumentType.name)).all()
    return list(types)


def spec_for(market: str, name: str) -> Spec:
    return SPECS.get((market, name), Spec())


def form_class(base, spec: Spec):
    """`base` plus a field for each of the type's own fields, with the core labels the type uses."""
    attrs = {
        "document_number": StringField(
            spec.number_label + (f" ({spec.number_hint})" if spec.number_hint else ""),
            filters=[lambda v: v.strip() if v else v],
            validators=[DataRequired(message="Enter the number printed on the document."), Length(max=40)]),
        "issue_date": DateField(spec.issue_label + " (if it has one)", validators=[Optional()]),
    }
    for extra in spec.extras:
        check = [DataRequired(message=f"Choose the {extra.label.lower()}.")] if extra.required else [Optional()]
        name = f"x_{extra.key}"
        if extra.choices:
            attrs[name] = SelectField(extra.label, choices=[SelectChoice("", "Choose")] + [SelectChoice(c, c) for c in extra.choices],
                                      validators=check)
        elif extra.is_date:
            attrs[name] = DateField(extra.label, validators=check)
        else:
            attrs[name] = StringField(extra.label, filters=[lambda v: v.strip() if v else v], validators=check + [Length(max=120)])
    return type("TypedDocumentForm", (base,), attrs)


def details_from(form, spec: Spec) -> dict[str, str]:
    out = {}
    for extra in spec.extras:
        value = getattr(form, f"x_{extra.key}").data
        if value:
            out[extra.key] = value.isoformat() if isinstance(value, date) else value
    return out


def fill(form, spec: Spec, details: dict[str, str]) -> None:
    """Prefill the type's own fields, e.g. from the document being renewed."""
    for extra in spec.extras:
        if extra.key in details:
            value = details[extra.key]
            getattr(form, f"x_{extra.key}").data = date.fromisoformat(value) if extra.is_date else value


def current(rider, name: str):
    """The rider's current document of the named type, or None."""
    return db.session.scalar(sa.select(Document).join(DocumentType).where(
        Document.rider_id == rider.id, Document.state == "current", DocumentType.name == name))


def typed_form(base, rider, doc_type, picked: str):
    """The upload form for the picked type: its own fields, prefilled from the document it renews."""
    spec = spec_for(rider.market, doc_type.name) if doc_type else Spec()
    form = form_class(base, spec)()
    if not form.is_submitted():
        form.document_type.data = picked
        if doc_type and (old := current(rider, doc_type.name)):
            fill(form, spec, old.details)
    return form, spec


def check(form, spec: Spec, rider, name: str) -> bool:
    """The rules a form field can't see on its own: number format, licence class against the rider's mode,
    a KSA licence carrying the Iqama number. Errors go on the form."""
    iqama = current(rider, IQAMA) if (rider.market, name) == ("KSA", LICENCE) else None
    iqama_number = iqama.document_number if iqama else None
    ok = True
    number = form.document_number.data or ""
    if spec.number_re and not spec.number_re.match(number):
        form.document_number.errors.append(f"Write it as {spec.number_hint}.")
        ok = False
    if name == LICENCE and rider.mode == "biker" and getattr(form, "x_licence_class").data not in (None, "", MOTORCYCLE):
        form.x_licence_class.errors.append("A motorcyclist needs a motorcycle licence.")
        ok = False
    if (rider.market, name) == ("KSA", LICENCE) and iqama_number and number != iqama_number:
        form.document_number.errors.append("A Saudi licence carries the Iqama number. This doesn't match the rider's Iqama.")
        ok = False
    return ok


def shown(market: str, name: str, details: dict[str, str]) -> list[tuple[str, str]]:
    """(label, value) for a document's own fields, in the spec's order."""
    out = []
    for extra in spec_for(market, name).extras:
        if extra.key in details:
            value = details[extra.key]
            out.append((extra.label, date.fromisoformat(value).strftime("%d %b %Y") if extra.is_date else value))
    return out
