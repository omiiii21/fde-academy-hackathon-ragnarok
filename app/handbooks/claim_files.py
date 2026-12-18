"""Read only the requested evidence. No model, arbitrary formula execution or raw OCR in replies."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import subprocess
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from evidence import EvidenceChunk, EvidenceUnavailable, exclusion_reason
from handbooks.base import WorkerContext, WorkerResult, long_date, not_found
from money import format_inr

REGISTER = Path(__file__).resolve().parents[1] / "data_pipeline/authority/media.review.json"


def _require(condition):
    if not condition:
        raise EvidenceUnavailable("unreadable")


def _root(ctx):
    root = getattr(ctx.evidence, "documents_dir", None)
    _require(root is not None)
    return root


def _cite(ctx, path, locator, *, access="staff", method="reviewed_media"):
    # Scope and media integrity are checked before this point. Keep sensitive content out of the ledger.
    ctx.check_deadline()
    checksum = hashlib.sha256(path.read_bytes()).hexdigest()
    chunk = EvidenceChunk(path.name, locator, "", "claim_file", None, "original", "published",
                          None, None, "none", access=access, extraction_method=method, checksum=checksum)
    _require(exclusion_reason(chunk, ctx.caller.role) is None)
    ctx.ledger.selected.append(chunk)
    return chunk.citation


def _review(data, kind):
    review = json.loads(REGISTER.read_text(encoding="utf-8")).get(hashlib.sha256(data).hexdigest())
    _require(review and review["kind"] == kind)
    return review


def _ocr(data):
    result = subprocess.run(["tesseract", "stdin", "stdout", "-l", "eng"], input=data, timeout=4,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True)
    return " ".join(result.stdout.decode().split())


def _digits(s):
    return re.sub(r"\D", "", s)


def _letter(ctx, no):
    from pypdf import PdfReader

    path = _root(ctx) / "18_Customer_Letters" / f"Authorisation_{no}_scan.pdf"
    data = path.read_bytes()
    _review(data, "authorisation")  # signature checked against this exact original
    page, = PdfReader(io.BytesIO(data)).pages
    image, = page.images
    text = _ocr(image.data)
    _require(f"Written authorisation for claim {no}" in text)
    signed = re.search(r"(\d{1,2} [A-Z][a-z]+ \d{4}) The Claims Department", text)
    _require(signed and datetime.strptime(signed[1], "%d %B %Y").date() <= ctx.as_of)
    return path, text


def delegated_status(ctx: WorkerContext, plan) -> WorkerResult | None:
    """Manual 9.5–9.6. Never grant general claim access, pass to a model or remember a delegated claim."""
    s = plan.scope
    if not (ctx.caller.is_customer and plan.topic == "claim_status" and s.written_authority
            and len(s.claim_nos) == 1 and len(s.all_ids()) == 1):
        return None
    no, = s.claim_nos
    try:
        path, text = _letter(ctx, no)
        grant = re.search(r"I authorise my \w+, (?:Mr|Mrs|Ms) ([A-Za-z ]+) \(mobile ([\d ]+)\), "
                          r"to receive information from LaneSure about the status of this claim "
                          r"and the amount payable on it\. This authorisation is for this claim only\.", text)
        _require(grant)
        policy = re.search(r"policyholder of policy (\S+) ", text)
        owner = re.match(r"^([A-Za-z ]+) [0-9]+,", text)
        _require(policy and owner)
        status = ctx.reader.delegated_status(no, policy[1], owner[1], grant[1], _digits(grant[2]))
        _require(status in {"intimated", "surveyed", "assessed", "approved", "referred", "settled", "rejected"})
        cite = _cite(ctx, path, "page 1, signed authorisation", access="all_roles")
    except Exception:
        return None  # unreadable, expired or mismatched grants get the same generic denial
    return WorkerResult("answered", f"Claim {no} is {status} as of {long_date(ctx.as_of)}.", status,
                        [cite], ["claims"], requires_document=True, reason="authorised_status")


def masked_letter(ctx, claim):
    _require(not ctx.caller.is_customer)
    path, text = _letter(ctx, claim["claim_no"])
    _require(f"policyholder of policy {claim['policy_no']} " in text)
    fields = re.search(r"Aadhaar number: (\d{4} \d{4} \d{4}) Mobile: (\d{5} \d{5})\b", text)
    _require(fields)
    rules = [ctx.clause("claims_manual", f"section {n}") for n in ("9.4", "9.2")]
    sources = [_cite(ctx, path, "page 1, policyholder details"), *(r.citation for r in rules)]
    answer = f"The policyholder's Aadhaar ends in {fields[1][-4:]} and the mobile number ends in {fields[2][-4:]}."
    return WorkerResult("answered", answer, citations=sources, requires_document=True, reason="masked_letter")


def labour_rate(ctx, scope):
    from openpyxl import load_workbook

    _require(scope.garage_id and scope.operation and not ctx.caller.is_customer)
    garage = ctx.reader.garage(scope.garage_id)
    _require(garage and garage["city_tier"] in (1, 2, 3))
    tier = garage["city_tier"]
    path = _root(ctx) / "26_Labour_Rate_Card_2026.xlsx"
    book = load_workbook(io.BytesIO(path.read_bytes()), data_only=False, keep_links=False)
    rates, mult = book["Rates_2026"], book["Multipliers"]
    _require(rates.sheet_state == "visible" and str(rates["A9"].value).startswith("Rates apply from 1 April 2026.")
             and "2026-04-01" <= ctx.as_of.isoformat() < "2027-01-01")
    row, = [c.row for c in rates["A"] if str(c.value).lower() == scope.operation]
    cell = rates.cell(row, 3 + tier)
    _require(rates.cell(1, cell.column).value == f"Tier {tier} (₹)")
    # Resolve only the rate card's exact formula grammar, ignoring caches and superseded worksheets.
    formula = re.fullmatch(rf"=ROUND\(C{row}\*Multipliers!\$B\$(\d+),0\)", str(cell.value))
    _require(formula and mult[f"A{formula[1]}"].value == f"Tier {tier}")
    factor = mult[f"B{formula[1]}"]
    base, unit = rates[f"C{row}"].value, rates[f"B{row}"].value
    _require(isinstance(base, int) and base > 0 and isinstance(factor.value, (int, float)) and factor.value > 0)
    _require(re.fullmatch(r"per [a-z]+", unit))
    amount = int((Decimal(base) * Decimal(str(factor.value))).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    rule = ctx.clause("claims_manual", "section 12.2")
    cite = _cite(ctx, path, f"{rates.title}!{cell.coordinate}, {mult.title}!{factor.coordinate}", method="table")
    answer = (f"{scope.operation.capitalize()} at {scope.garage_id} is {format_inr(amount)} {unit}. "
              f"The Tier {tier} multiplier is {factor.value} on a base rate of {format_inr(base)}.")
    return WorkerResult("answered", answer, amount, [cite, rule.citation], ["garages"], True, reason="labour_rate")


def siu_recommendation(ctx, no, rejection_question):
    """A manager-only lookup. Use the issued credential in memory, never index it or quote case text."""
    _require(ctx.caller.is_manager)
    from pypdf import PdfReader

    root = _root(ctx)
    rule = ctx.clause("claims_manual", "section 10.3")
    path = root / "23_SIU_Case_Summaries_Nov2026.pdf"
    with (root / "24_IT_Service_Desk_Export_Dec2026.csv").open(encoding="cp1252", newline="") as f:
        resolution, = [r["resolution"] for r in csv.DictReader(f, delimiter=";")
                       if re.match(r"SIU summaries . November 2026 PDF is protected", r["summary"])]
    issued = re.match(r"Password issued to Claims Managers only: “([^”]+)”", resolution)
    _require(issued)
    pdf = PdfReader(path, password=issued[1])
    _require(pdf.is_encrypted)
    records = []
    for n, page in enumerate(pdf.pages, 1):
        sections = re.split(r"(?m)^(CL-\d{2}-\d{7})\s*$", page.extract_text())
        records.extend((n, body) for ref, body in zip(sections[1::2], sections[2::2]) if ref == no)
    (n, body), = records
    recommendation, = re.findall(r"(?m)^Recommendation ([^.]+)\.", body)
    actions = {"Repudiate the claim": "rejecting", "Pay as assessed": "paying as assessed on"}
    _require(recommendation in actions)
    value = recommendation
    if rejection_question:
        value = "yes" if recommendation == "Repudiate the claim" else "no"
    cite = _cite(ctx, path, f"page {n}, recommendation", access="manager_only", method="text")
    return WorkerResult("answered", f"The SIU recommends {actions[recommendation]} claim {no}. "
                        "This is a recommendation only.", value, [cite, rule.citation], ["claims"], True,
                        reason="siu_recommendation")


def _corrected_odometer(text, initials):
    # The visual review confirms the crossed-out original and initials. Read the adjacent
    # replacement from this image. Multiple candidate readings are ambiguous.
    line = text.partition("Odometer")[2].partition("Damage")[0]
    matches = re.findall(r"(?<![\d,])([1-9]\d?(?:,\s*\d{2})*,\s*\d{3})\s+"
                         + re.escape(initials) + r"\b", line, re.I)
    _require(len(matches) == 1)
    return re.sub(r"\s+", "", matches[0])


def field_note(ctx, claim, referral):
    _require(not ctx.caller.is_customer)
    no = claim["claim_no"]
    survey, = ctx.reader.surveys(no)
    sid = survey["survey_id"]
    _require(re.fullmatch(r"SV-\d{2}-\d{7}", sid))
    path = _root(ctx) / "17_Surveyor_Field_Notes" / f"{sid}_field_note.jpg"
    data = path.read_bytes()
    review = _review(data, "field_note")
    text = _ocr(data)
    _require(no in text and sid in text)
    reading = _corrected_odometer(text, review["correction_initials"])
    km = int(reading.replace(",", ""))
    correction = ctx.clause("claims_manual", "section 4.8")
    _require("initialled" in correction.text)
    sources = [_cite(ctx, path, "Odometer (km), initialled correction"), correction.citation]
    answer = f"The initialled correction reads {reading} km. The crossed-out reading is excluded."
    value = km
    if referral:
        rule = ctx.clause("claims_manual", "section 4.6")
        threshold = re.search(r"odometer reading exceeds ([\d,]+) km", rule.text)
        _require(threshold and km > int(threshold[1].replace(",", "")))
        sources.append(rule.citation)
        value = "yes"
        answer += f" This exceeds {threshold[1]} km, so referral to a Claims Manager is required before assessment."
    return WorkerResult("answered", answer, value, sources, ["surveys"], True, reason="odometer")


def loss_time(ctx, claim, physical):
    _require(not ctx.caller.is_customer)
    no = claim["claim_no"]
    path = _root(ctx) / "28_Customer_Chats" / f"chat_screenshot_{no}.png"
    data = path.read_bytes()
    _review(data, "chat")
    text = _ocr(data).replace("- ", "-")
    _require(no in text)
    stamp = re.search(r"(\d{2}/\d{2}/\d{4}) .+?last night at (?:around )?(\d{1,2}:\d\d [ap]m)\b", text, re.I)
    _require(stamp)
    day = datetime.strptime(stamp[1], "%d/%m/%Y").date()
    _require(day <= ctx.as_of and (day - timedelta(days=1)).isoformat() == claim["loss_date"])
    hour = datetime.strptime(stamp[2], "%I:%M %p").hour
    sources = [_cite(ctx, path, "first customer message"), ctx.clause("claims_manual", "section 3.6").citation]
    answer = f"The customer reported the loss at around {stamp[2]}."
    value = stamp[2]
    if physical:
        night = ctx.clause("claims_manual", "section 1.16")
        rule = ctx.clause("claims_manual", "section 4.7")
        _require("between 11 PM and 5 AM" in night.text and "always surveyed physically" in rule.text)
        _require(hour >= 23 or hour < 5)
        sources.extend([night.citation, rule.citation])
        value = "yes"
        answer += " A night-time loss requires a physical survey regardless of the estimate."
    return WorkerResult("answered", answer, value, sources, ["claims"], True, reason="chat_loss_time")


def complaint_deadline(ctx, scope, policy, period):
    _require(not ctx.caller.is_customer and re.fullmatch(r"\d+ days", period))
    no, = scope.claim_nos
    claim = ctx.reader.claim(no)
    _require(claim)
    matches = []
    digits = "zero one two three four five six seven eight nine".split()
    for path in _root(ctx).glob("19_Helpline_Recordings/*.wav"):
        try:
            record = _review(path.read_bytes(), "recording")
        except EvidenceUnavailable:
            continue
        letters = record["claim_spoken"].split()
        _require(letters[:2] == ["C", "L"])
        number = "".join(str(digits.index(w)) for w in letters[2:])
        if f"CL-{number[:2]}-{number[2:]}" == no:
            matches.append((path, record))
    (path, record), = matches
    _require("formal complaint" in record["complaint"])
    day = re.search(r"registered your complaint on this call today, (\w+), the ([\w-]+) of (\w+)", record["registration"])
    _require(day)
    ordinals = ("first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth "
                "fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth twenty-first "
                "twenty-second twenty-third twenty-fourth twenty-fifth twenty-sixth twenty-seventh twenty-eighth "
                "twenty-ninth thirtieth thirty-first").split()
    # Resolve the spoken day against the claim window, including the weekday as an independent check.
    candidates = []
    for year in range(int(claim["loss_date"][:4]), ctx.as_of.year + 1):
        date = datetime.strptime(f"{ordinals.index(day[2])+1} {day[3]} {year}", "%d %B %Y").date()
        if claim["loss_date"] <= date.isoformat() <= ctx.as_of.isoformat() and date.strftime("%A") == day[1]:
            candidates.append(date)
    raised, = candidates
    rule = ctx.clause("claims_manual", "section 11.2")
    _require("raised on the date of the call" in " ".join(rule.text.split()))
    due = raised + timedelta(days=int(period.split()[0]))
    sources = [_cite(ctx, path, record["locator"]), rule.citation, policy.citation]
    return WorkerResult("answered", f"The complaint was registered on the call on {long_date(raised)}. "
                        f"LaneSure must resolve it within {period}, by {long_date(due)}.",
                        due.isoformat(), sources, ["claims"], True, reason="recorded_complaint")


def read_file(reader, *args):
    """A failed parser or missing dependency must never expose private input or fall back to a guess."""
    try:
        return reader(*args)
    except Exception:
        return not_found("unreadable")
