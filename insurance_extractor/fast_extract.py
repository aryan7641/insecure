from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

from .models import (
    AddOn, ExtractionEnvelope, ExtractedField, HealthBasicDetails, HealthExtraction,
    HealthPolicy, HealthPremium, InsuredCustomer, MotorExtraction, MotorPolicy,
    MotorPremium, MotorVehicle, Nominee, PaymentDetails, Evidence,
)
from .preprocess import PageProfile
from .business_rules import motor_zone_for_city


@dataclass(frozen=True)
class Match:
    value: str
    page: int
    quote: str
    confidence: float = 0.99


def _search(profiles: Iterable[PageProfile], patterns: list[str], *, flags: int = re.I, group: int = 1) -> Match | None:
    for p in profiles:
        for pattern in patterns:
            m = re.search(pattern, p.text, flags)
            if m:
                try:
                    value = m.group(group)
                except IndexError:
                    continue
                value = value.strip()
                if value:
                    return Match(value=value, page=p.page, quote=m.group(0).strip()[:480])
    return None


def _field(match: Match | None, *, source: str = "document", note: str | None = None) -> ExtractedField:
    if not match:
        return ExtractedField()
    return ExtractedField(
        value=match.value,
        raw_value=match.value,
        source=source,  # type: ignore[arg-type]
        confidence=match.confidence,
        evidence=[Evidence(page=match.page, quote=match.quote)],
        notes=note,
    )


def _clean_money(s: str) -> str:
    m = re.search(r"\d[\d,]*(?:\.\d+)?", s)
    return m.group(0).replace(",", "") if m else s.strip()


def _clean_date(s: str) -> str:
    parts = re.split(r"[./-]", s.strip())
    if len(parts) == 3 and len(parts[2]) == 4:
        return f"{parts[0].zfill(2)}-{parts[1].zfill(2)}-{parts[2]}"
    return s.strip()


def _line_match(profiles: Iterable[PageProfile], patterns: list[str]) -> Match | None:
    return _search(profiles, patterns, flags=re.I | re.M)


def _pages_with(profiles: Iterable[PageProfile], *terms: str) -> list[PageProfile]:
    """Return pages that contain at least one evidence-bearing section term."""
    return [p for p in profiles if any(term.lower() in p.normalized for term in terms)]


def _vehicle_schedule_fields(profiles: Iterable[PageProfile]) -> dict[str, Match]:
    """Recover an unlabeled vehicle-table row without assuming an insurer or model."""
    pattern = re.compile(
        r"\b(?P<engine>[A-Z0-9]{10,25})\s+(?P<chassis>[A-Z0-9]{10,25})\s*\n"
        r"(?P<make>[A-Z][A-Z0-9 .&'-]{1,40})\s*\n"
        r"(?P<model>[A-Z0-9][A-Z0-9 .&'-]{1,40})\s*\n"
        r"(?P<variant>\d+(?:\.\d+)?)\s*\n"
        r"(?:[A-Z][A-Z -]*\s+)?(?P<year>19\d{2}|20\d{2})\s*\n"
        r"(?P<cc>\d{3,5})\s*\n(?P<seats>\d{1,2})\b",
        re.I,
    )
    for page in profiles:
        match = pattern.search(page.text)
        if match:
            quote = match.group(0).strip()[:480]
            return {
                name: Match(match.group(name).strip(), page.page, quote)
                for name in ("engine", "chassis", "make", "model", "variant", "year", "cc", "seats")
            }
    return {}


def fast_motor(profiles: list[PageProfile]) -> ExtractionEnvelope:
    header = profiles[:6]
    insurer = _search(header, [r"^\s*(UNITED INDIA INSURANCE COMPANY LIMITED)\s*$", r"^\s*([A-Z][A-Z .&'-]+INSURANCE COMPANY LIMITED)\s*$"], flags=re.I | re.M)
    policy_title = _line_match(header, [r"^\s*((?:PRIVATE|COMMERCIAL) CAR[^\n]{0,90}POLICY)\s*$"])
    policy_number = _search(header, [r"POLICY\s*NO\.?\s*[:.-]\s*([A-Z0-9/-]+)", r"POLICY\s*NUMBER\s*[:.-]\s*([A-Z0-9/-]+)"])
    reg = _search(header, [r"VEHICLE\s*NO\.?\s*[:.-]\s*([A-Z]{2}\s*-?\s*\d{1,3}\s*-?\s*[A-Z]{1,3}\s*-?\s*\d{3,4})"])
    insured_name = _search(header, [r"^\s*(?:MR\.?|MRS\.?|MS\.?|DR\.?)\s+([A-Z][A-Z .'-]+)\s*$"], flags=re.I | re.M)
    if not insured_name:
        insured_name = _search(header, [r"INSURED\s*\n\s*(?:MR\.?|MRS\.?|MS\.?|DR\.?)?\s*([A-Z][A-Z .'-]{2,})"], flags=re.I)
    email = _search(header, [r"EMAIL\s*:\s*([A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,})"], flags=re.I)
    mobile = _search(header, [r"CONTACT NUMBER\s*:\s*(?:\+91\s*)?([6-9]\d{9})", r"MOBILE\s*[:.-]\s*(?:\+91\s*)?([6-9]\d{9})"])

    address = _search(header, [
        r"INSURED\s*\n\s*(?:MR\.?|MRS\.?|MS\.?|DR\.?)?\s*[A-Z][A-Z .'-]+\s*\n\s*([^\n]+\n[^\n]+(?:JAIPUR|DELHI|MUMBAI|PUNE|BENGALURU|HYDERABAD|KOLKATA|CHENNAI)[^\n]*)",
        r"Name\s+MR\.[^\n]+\n.*?\n\s*([^\n]+\n[^\n]+)",
    ], flags=re.I | re.S)

    city_match = None
    state_match = None
    # Prefer the city/state contained in the insured address; the insurer's registered office must never win.
    if address:
        am = re.search(r"\b(JAIPUR|DELHI|MUMBAI|PUNE|BENGALURU|HYDERABAD|KOLKATA|CHENNAI)\b", address.value, re.I)
        sm = re.search(r"\b(RAJASTHAN|MAHARASHTRA|DELHI|KARNATAKA|TELANGANA|WEST BENGAL|TAMIL NADU|GUJARAT|UTTAR PRADESH|MADHYA PRADESH)\b", address.value, re.I)
        if am: city_match = Match(am.group(1).upper(), address.page, am.group(0))
        if sm: state_match = Match(sm.group(1).upper(), address.page, sm.group(0))
    if city_match is None:
        # Registration Authority is a much safer source than insurer office/header text.
        for p in profiles:
            m = re.search(r"Registration Authority.*?\b(JAIPUR|DELHI|MUMBAI|PUNE|BENGALURU|HYDERABAD|KOLKATA|CHENNAI)\b", p.text, re.I | re.S)
            if m:
                city_match = Match(m.group(1).upper(), p.page, m.group(0)[:480])
                break
    # Sample and common insurer schedules frequently give only the RTO city. Derive state from the configured city map.
    if state_match is None and city_match:
        city_to_state = {
            "JAIPUR": "RAJASTHAN", "MUMBAI": "MAHARASHTRA", "PUNE": "MAHARASHTRA",
            "BENGALURU": "KARNATAKA", "BANGALORE": "KARNATAKA", "HYDERABAD": "TELANGANA",
            "CHENNAI": "TAMIL NADU", "KOLKATA": "WEST BENGAL", "DELHI": "DELHI",
        }
        state = city_to_state.get(city_match.value.upper())
        if state:
            state_match = Match(state, city_match.page, f"{city_match.value} -> {state}", 0.90)
    zone_match = Match(motor_zone_for_city(city_match.value), city_match.page, "Zone derived from registration city", 0.94) if city_match and motor_zone_for_city(city_match.value) else None
    start = _search(header, [r"From\s+00:00\s*Hrs\s+of\s+(\d{1,2}[/-]\d{1,2}[/-]\d{4})", r"PERIOD OF INSURANCE.*?From[^0-9]*(\d{1,2}[/-]\d{1,2}[/-]\d{4})"], flags=re.I | re.S)
    end = _search(header, [r"To\s+Midnight\s+of\s+(\d{1,2}[/-]\d{1,2}[/-]\d{4})", r"PERIOD OF INSURANCE.*?To[^0-9]*(\d{1,2}[/-]\d{1,2}[/-]\d{4})"], flags=re.I | re.S)
    issue = _search(header, [r"Document Date:\s*(\d{1,2}[/-]\d{1,2}[/-]\d{4})", r"@\s*(\d{1,2}[/-]\d{1,2}[/-]\d{4})\s+00:00"], flags=re.I)
    idv = _search(header, [r"INSURED['’]?S DECLARED VALUE.*?TOTAL VALUE\s*\n\s*([\d,]+)", r"For Vehicle.*?Total Value\s*\n\s*([\d,]+)"], flags=re.I | re.S)

    vehicle_page = [p for p in profiles if "cubic" in p.normalized and "chassis" in p.normalized][:2] or header
    vehicle_row = _vehicle_schedule_fields(vehicle_page)
    make = vehicle_row.get("make")
    model = vehicle_row.get("model")
    variant = vehicle_row.get("variant")
    mfg_year = vehicle_row.get("year") or _search(vehicle_page, [r"(?:YEAR\s+OF\s+MFG|MFG\s+YEAR)\s*[:.-]*\s*(\d{4})"], flags=re.I)
    cc = vehicle_row.get("cc") or _search(vehicle_page, [r"(?:CUBIC\s*CAPACITY/?KW|CUBIC CAPACITY)\s*[:.-]*\s*(\d{3,5})"], flags=re.I)
    seats = vehicle_row.get("seats") or _search(vehicle_page, [r"(?:SEATING\s+INCLUDING\s+DRIVER|SEATING)\s*[:.-]*\s*(\d{1,2})"], flags=re.I)
    engine = vehicle_row.get("engine") or _search(vehicle_page, [r"\b([A-Z0-9]{10,25})\b"], flags=re.I)
    chassis = vehicle_row.get("chassis")

    financier = _search(profiles, [
        r"(?:VOLUNTARY|COMPULSORY)\s+EXCESS\s+\d+\s+([A-Z][A-Z .&\'-]*(?:BANK|FINANCE)(?:\s+(?:LTD\.?|LIMITED))?)\s+[A-Z][A-Z .\'-]+\s+(?:HYPOTHECATION|HIRE PURCHASE)",
        r"Financier Name.*?\n.*?\b([A-Z][A-Z .&\'-]*(?:BANK|FINANCE)(?:\s+(?:LTD\.?|LIMITED))?)\b.*?Hypothecation",
    ], flags=re.I | re.S)

    tp_section = [p for p in profiles if "existing tp policy details" in p.normalized]
    tp_num = _search(tp_section, [r"Existing TP Policy Details.*?Policy end date\s*\n\s*([A-Z0-9/-]{8,})\s+"], flags=re.I | re.S)
    tp_insurer = _search(tp_section, [r"Existing TP Policy Details.*?Policy end date\s*\n\s*[A-Z0-9/-]{8,}\s+(.+?)\s+([A-Z][A-Z .'-]{2,})\s+(\d{1,2}[/-]\d{1,2}[/-]\d{4})\s+(\d{1,2}[/-]\d{1,2}[/-]\d{4})"], flags=re.I | re.S, group=1)
    tp_start = None
    tp_end = None
    if tp_section:
        for p in tp_section:
            m = re.search(r"Existing TP Policy Details.*?Policy end date\s*\n\s*([A-Z0-9/-]{8,})\s+(.+?)\s+([A-Z][A-Z .'-]{2,})\s+(\d{1,2}[/-]\d{1,2}[/-]\d{4})\s+(\d{1,2}[/-]\d{1,2}[/-]\d{4})", p.text, re.I | re.S)
            if m:
                tp_num = Match(m.group(1).strip(), p.page, m.group(0)[:480], .99)
                insurer_text = re.sub(r"\s+", " ", m.group(2)).strip()
                # Avoid accidentally capturing the address as the insurer by using the final date anchors.
                if insurer_text:
                    tp_insurer = Match(insurer_text, p.page, m.group(0)[:480], .98)
                tp_start = Match(m.group(4), p.page, m.group(0)[:480], .99)
                tp_end = Match(m.group(5), p.page, m.group(0)[:480], .99)
                break

    od = _search(profiles, [r"Gross OD\(A\)\s+([\d,]+(?:\.\d+)?)", r"^Premium\s+([\d,]+(?:\.\d+)?)$"], flags=re.I | re.M)
    gst = _search(profiles, [r"IGST\(18%\):\s*([\d,]+(?:\.\d+)?)", r"GST\s*&?\s*CESS\s*[:.-]\s*([\d,]+(?:\.\d+)?)"], flags=re.I)
    final = _search(profiles, [r"Total\s*\(Rounded Off\):\s*([\d,]+(?:\.\d+)?)", r"Final Premium\s*[:.-]\s*([\d,]+(?:\.\d+)?)"], flags=re.I)
    receipt = _search(profiles, [r"Receipt Number\s*:\s*([A-Z0-9/-]+)"], flags=re.I)
    receipt_date = _search(profiles, [r"Receipt Date\s*:\s*(\d{1,2}[/-]\d{1,2}[/-]\d{4})"], flags=re.I)

    addons_def = [
        ("Road Side Assistance", ["road side assistance", "24x7 rsa", "rsa"]),
        ("Zero Depreciation", ["nil depreciation", "zero depreciation"]),
        ("Engine Protector", ["engine and gearbox protection", "engine protector"]),
        ("Return to Invoice", ["return to invoice"]),
        ("Key Replacement", ["loss of key cover", "key replacement"]),
        ("Consumables", ["consumables cover", "consumables"]),
        ("NCB Protector", ["ncb protector"]),
        ("Tyre Protector", ["tyre protector"]),
        ("Personal Belongings", ["personal belongings"]),
    ]
    addon_source_pages = [p for p in profiles if "schedule of premium" in p.normalized or "add-on" in p.normalized or "add on" in p.normalized]
    addon_source_pages = addon_source_pages or [p for p in profiles if "gross od" in p.normalized or "basic - od" in p.normalized]
    addons: list[AddOn] = []
    premium_patterns = {
        "Road Side Assistance": r"Road Side Assistance\s+([\d,]+(?:\.\d+)?)",
        "Zero Depreciation": r"Nil Depreciation(?: Without Excess)?\s+([\d,]+(?:\.\d+)?)",
        "Engine Protector": r"Engine and Gearbox Protection.*?\s+([\d,]+(?:\.\d+)?)",
        "Return to Invoice": r"Return to Invoice\s+([\d,]+(?:\.\d+)?)",
        "Key Replacement": r"Loss Of Key Cover\s*\(SI\s+[^)]*\)\s+([\d,]+(?:\.\d+)?)",
        "Consumables": r"Consumables Cover\s+([\d,]+(?:\.\d+)?)",
    }
    for canonical, aliases in addons_def:
        for p in addon_source_pages:
            alias = next((a for a in aliases if a in p.normalized), None)
            if alias:
                pm = re.search(premium_patterns.get(canonical, r"\bNO_MATCH\b"), p.text, re.I)
                addons.append(AddOn(name=canonical, selected=True, premium=_clean_money(pm.group(1)) if pm else None, evidence=[Evidence(page=p.page, quote=pm.group(0)[:480] if pm else alias)]))
                break

    motor = MotorExtraction(
        vehicle=MotorVehicle(
            type_of_vehicle=_field(Match("Private Car / 4 Wheeler", 1, "Private Car policy wording"), source="derived") if any("private car" in p.normalized for p in header) else ExtractedField(),
            vehicle_category=_field(Match("Private Car / 4 Wheeler", 1, "Private Car policy wording"), source="derived") if any("private car" in p.normalized for p in header) else ExtractedField(),
            make=_field(make, note="Vehicle make recovered from vehicle schedule"), model=_field(model, note="Vehicle model recovered from vehicle schedule"), variant=_field(variant, note="Vehicle variant recovered from combined vehicle description"),
            fuel_type=ExtractedField(), cubic_capacity=_field(cc), seats_including_driver=_field(seats), registration_no=_field(reg), zone=_field(zone_match, source="derived") if zone_match else ExtractedField(), registration_date=ExtractedField(), mfg_month=ExtractedField(), mfg_year=_field(mfg_year), engine_no=_field(engine), chassis_no=_field(chassis), vehicle_color=ExtractedField(), number_of_tire=ExtractedField(), financier=_field(financier),
            financed=_field(Match("Yes", financier.page, "Financier/hypothecation is present"), source="derived") if financier else ExtractedField(), previous_policy_available=_field(Match("Yes", tp_num.page, "Existing TP Policy Details present"), source="derived") if tp_num else ExtractedField(),
        ),
        policy=MotorPolicy(
            insurer_name=_field(insurer), policy_type=_field(Match("OD ONLY POLICY", policy_title.page, policy_title.quote), source="derived") if policy_title else ExtractedField(), business_type=_field(Match("RENEWAL / ROLLOVER", tp_num.page, "Existing TP Policy Details present"), source="derived") if tp_num else _field(Match("NEW", 1, "No existing/previous policy evidence found"), source="derived"), policy_number=_field(policy_number), policy_issue_date=_field(Match(_clean_date(issue.value), issue.page, issue.quote) if issue else None), policy_start_date=_field(Match(_clean_date(start.value), start.page, start.quote) if start else None), policy_end_date=_field(Match(_clean_date(end.value), end.page, end.quote) if end else None), idv_sum_assured=_field(Match(_clean_money(idv.value), idv.page, idv.quote) if idv else None), current_ncb=ExtractedField(), active_tp_insurer_name=_field(tp_insurer), active_tp_policy_number=_field(tp_num), active_tp_policy_start_date=_field(Match(_clean_date(tp_start.value), tp_start.page, tp_start.quote) if tp_start else None), active_tp_policy_end_date=_field(Match(_clean_date(tp_end.value), tp_end.page, tp_end.quote) if tp_end else None), financed=_field(Match("Yes", financier.page, "Financier/hypothecation is present"), source="derived") if financier else ExtractedField(), financed_by=_field(financier), add_ons=addons,
        ),
        premium=MotorPremium(od_premium=_field(Match(_clean_money(od.value), od.page, od.quote) if od else None), net_premium=_field(Match(_clean_money(od.value), od.page, od.quote) if od else None), gst_cess=_field(Match(_clean_money(gst.value), gst.page, gst.quote) if gst else None), final_premium=_field(Match(_clean_money(final.value), final.page, final.quote) if final else None)),
        insured_customer=InsuredCustomer(customer_type=_field(Match("Individual", 1, "Private passenger car policy"), source="derived"), title=_field(Match("Mr.", insured_name.page, "MR.") if insured_name and re.search(r"\bMR\.?\b", insured_name.quote, re.I) else None, source="derived"), name=_field(insured_name), mobile=_field(mobile), email=_field(email), dob=ExtractedField(), pan=ExtractedField(), aadhaar=ExtractedField(), gst_number=ExtractedField(), address=_field(address), pincode=ExtractedField(), city_district=_field(city_match, source="derived") if city_match else ExtractedField(), state=_field(state_match, source="derived") if state_match else ExtractedField()),
        nominee=Nominee(),
        payment=PaymentDetails(status=ExtractedField(), mode=ExtractedField(), payer_name=ExtractedField(), amount_paid=ExtractedField(), receipt_number=_field(receipt), receipt_date=_field(Match(_clean_date(receipt_date.value), receipt_date.page, receipt_date.quote) if receipt_date else None)),
    )
    return ExtractionEnvelope(document_type="motor", document_type_confidence=.99, motor=motor)


def fast_health(profiles: list[PageProfile]) -> ExtractionEnvelope:
    header = profiles[:12]
    # Policy schedules vary in page position. Find them from their headings rather
    # than assuming a particular insurer's document layout.
    schedule = _pages_with(profiles, "policyholder", "policy number", "policy period", "sum insured", "premium amount")
    proposal = _pages_with(profiles, "date of birth", "proposed policy commencement", "pan card", "medical history")
    coverage = _pages_with(profiles, "sum insured", "cumulative bonus", "net premium", "gross premium")
    premium_pages = _pages_with(profiles, "net premium", "gross premium", "premium amount")
    nominee_pages = _pages_with(profiles, "nominee details", "percentage share for", "share % of nominee")
    payment_pages = _pages_with(profiles, "receipt no", "premium payer", "payment mode", "total amount paid")
    anchor_page = schedule[0].page if schedule else (profiles[0].page if profiles else 1)
    premium_page = premium_pages[0].page if premium_pages else anchor_page

    insurer = _search(profiles, [
        r"^\s*([A-Z][A-Z0-9 .&'\-]*?GENERAL INSURANCE COMPANY LIMITED)\s*$",
        r"\b([A-Z][A-Z0-9 .&'\-]*?GENERAL INSURANCE COMPANY LIMITED)\b",
    ], flags=re.I | re.M)
    if insurer:
        legal_name = re.sub(r"^\s*for\s+and\s+on\s+behalf\s+of\s+", "", insurer.value, flags=re.I)
        insurer = Match(legal_name.strip(), insurer.page, insurer.quote, insurer.confidence)
    policy_number = _search(schedule, [r"Policyholder['’]s Name\s*:\s*[A-Z][A-Z .'-]+.*?Policy Number\s*:\s*([A-Z0-9/-]+)", r"Policy Number\s*:\s*([A-Z0-9/-]+)"], flags=re.I | re.S)
    name = _search(schedule, [r"Policyholder['’ʼ]s Name\s*:\s*([A-Z][A-Z .'-]+)\s*\n", r"Policyholder['’ʼ]s Name\s*:\s*([A-Z][A-Z .'-]+)"], flags=re.I)
    mobile = _search(schedule, [r"Mobile\s*:\s*(\d{10})"], flags=re.I)
    email = _search(schedule, [r"Email ID\s*:\s*([A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,})"], flags=re.I)
    dob = _search(proposal, [r"Date Of Birth\s+(\d{1,2}/\d{1,2}/\d{4})"], flags=re.I)
    addr = _search(schedule, [r"Policyholder['’ʼ]s Permanent Address in India:\s*(.+?)\n\s*Policyholder[’ʼ']s Nationality", r"Policyholder['’]s Permanent Address in India:\s*(.+?)\n\s*Policyholder['’]s Nationality"], flags=re.I | re.S)
    pin = _search(schedule, [r"City/Town\s+[A-Z][A-Z .'-]+\s+PIN Code\s+(\d{6})"], flags=re.I | re.S)
    city = _search(schedule, [r"City/Town\s+([A-Z][A-Z .'-]+?)\s+PIN Code"], flags=re.I)
    state = _search(schedule, [r"District\s*-\s*State\s+([A-Z][A-Z .'-]+?)\s+\d{6}\b", r"City/Town.*?\bState\s+([A-Z][A-Z .'-]+)"], flags=re.I | re.S)
    if addr:
        pm = re.search(r"\b(\d{6})\b", addr.value)
        cm = re.search(r"\b(JAIPUR|DELHI|MUMBAI|PUNE|BENGALURU|HYDERABAD|KOLKATA|CHENNAI)\b", addr.value, re.I)
        sm = re.search(r"\b(RAJASTHAN|MAHARASHTRA|DELHI|KARNATAKA|TELANGANA|WEST BENGAL|TAMIL NADU|GUJARAT|UTTAR PRADESH|MADHYA PRADESH)\b", addr.value, re.I)
        if pm: pin = Match(pm.group(1), addr.page, pm.group(0))
        if cm: city = Match(cm.group(1).upper(), addr.page, cm.group(0))
        if sm: state = Match(sm.group(1).upper(), addr.page, sm.group(0))
    if state is None and city:
        city_to_state = {"JAIPUR":"RAJASTHAN", "MUMBAI":"MAHARASHTRA", "PUNE":"MAHARASHTRA", "BENGALURU":"KARNATAKA", "HYDERABAD":"TELANGANA", "CHENNAI":"TAMIL NADU", "KOLKATA":"WEST BENGAL", "DELHI":"DELHI"}
        sname = city_to_state.get(city.value.upper())
        if sname:
            state = Match(sname, city.page, f"{city.value} -> {sname}", .90)
    plan = _search(header, [
        r"^\s*([A-Z][A-Za-z0-9 .&'\-]+(?:MediCare|Health|Care|Protect|Shield|Policy)[A-Za-z0-9 .&'\-]*)\s*(?:•|$)",
    ], flags=re.I | re.M)
    zone = _search(schedule, [r"\b(Zone\s+[A-Z])\b"], flags=re.I)
    policy_start = _search(schedule, [r"Policy Period\s*:\s*Valid From\s+(\d{1,2}/\d{1,2}/\d{4})"], flags=re.I)
    policy_end = _search(schedule, [r"Valid Till\s+(\d{1,2}/\d{1,2}/\d{4})"], flags=re.I)
    policy_issue = _search(proposal, [r"Proposed Policy Commencement\s*Date\s*\n?\s*(\d{1,2}/\d{1,2}/\d{4})"], flags=re.I)
    gross = _search(schedule, [r"Premium Amount\s*:\s*₹\s*([\d,]+(?:\.\d+)?)"], flags=re.I)
    total_base = _search(premium_pages, [r"\n\s*(\d[\d,]*(?:\.\d+)?)\s+\d[\d,]*(?:\.\d+)?\s+\d[\d,]*(?:\.\d+)?\s+\d[\d,]*(?:\.\d+)?\s+-\s+\d[\d,]*(?:\.\d+)?"], flags=re.I)
    net = _search(premium_pages, [
        r"\n\s*(\d[\d,]*(?:\.\d+)?)\s*\n\s*-\s*\n",
        r"Net Premium.*?\n.*?(\d[\d,]*(?:\.\d+)?)\s+-\s+\d[\d,]*(?:\.\d+)?",
    ], flags=re.I | re.S)
    nominee_name = _search(nominee_pages, [r"Details/Particulars\s+([A-Z][A-Z .'-]+)"], flags=re.I)
    nominee_dob = _search(nominee_pages, [r"Date of Birth\*\s+(\d{1,2}/\d{1,2}/\d{4})"], flags=re.I)
    nominee_rel = _search(nominee_pages, [r"Relationship\s*\n\s*([A-Z][A-Za-z .'-]+)"], flags=re.I)
    nominee_share = _search(nominee_pages, [r"Percentage Share for\s+Claim Amount\s+Payable\s+(\d{1,3})"], flags=re.I | re.S)
    pay_online = _search(payment_pages, [r"\b(Online|Cheque|Cash|Credit Card|Debit Card|Net Banking)\b"], flags=re.I)
    pay_mode = _search(payment_pages, [r"Payment Mode:.*?\b(Single Payment mode|Instalment Facility|Limited Payment Facility)\b"], flags=re.I | re.S)
    payer = _search(payment_pages, [r"Name of the Premium Payer\s*:\s*([A-Z][A-Z .'-]+)", r"Payer Name:-\s*([A-Z][A-Z .'-]+)"], flags=re.I)
    paid = _search(payment_pages, [r"Total Amount Paid\s+₹\s*([\d,]+(?:\.\d+)?)", r"Online\s+₹\s*([\d,]+(?:\.\d+)?)"], flags=re.I)
    receipt = _search(payment_pages, [r"Receipt No\.\s+([A-Z0-9/-]+)"], flags=re.I)
    receipt_date = _search(payment_pages, [r"Receipt Date\s+(\d{1,2}/\d{1,2}/\d{4})"], flags=re.I)

    # The UI's "Basic Premium" represents the billed premium for this section; preserve the printed billed amount.
    billed = gross
    net_match = net

    h = HealthExtraction(
        basic_details=HealthBasicDetails(
            lob_category=_field(Match("Health", anchor_page, "Health insurance policy"), source="derived"),
            sub_lob_category=_field(Match("Basic Health", anchor_page, "Health insurance policy"), source="derived"),
            business_type=_field(Match("New", anchor_page, "Business Type: New Business"), source="derived") if any("new business" in p.normalized for p in schedule) else ExtractedField(),
            policy_type=_field(Match("Family Floater", anchor_page, "Plan Type: Floater and four insured members"), source="derived") if any("floater" in p.normalized for p in schedule) else ExtractedField(),
            senior_citizen_policy=ExtractedField(), number_of_adult=ExtractedField(), number_of_child=ExtractedField(), number_of_parent=ExtractedField(), eldest_person_age_type=ExtractedField(), eldest_person_dob=ExtractedField(), treatment_zone=_field(zone), ped=ExtractedField(), previous_policy_available=ExtractedField(),
        ),
        policy=HealthPolicy(
            insurer_name=_field(insurer), plan_name=_field(plan, note="Product name identified from policy header"), policy_number=_field(policy_number), policy_tenure=_field(Match("1 Year", schedule[0].page, "Policy Tenure: 1 year"), source="derived") if schedule and any("1 year" in p.normalized for p in schedule) else ExtractedField(),
            policy_issue_date=_field(Match(_clean_date(policy_issue.value), policy_issue.page, policy_issue.quote) if policy_issue else None), policy_start_date=_field(Match(_clean_date(policy_start.value), policy_start.page, policy_start.quote) if policy_start else None), policy_end_date=_field(Match(_clean_date(policy_end.value), policy_end.page, policy_end.quote) if policy_end else None), base_sum_assured=_field(_search(coverage, [r"Sum Insured#.*?\b([\d,]{5,})\b", r"Sum Insured.*?([\d]{5,})"], flags=re.I | re.S)), bonus_sum_assured=_field(_search(coverage, [r"Cumulative\s*Bonus\(\s*₹\s*\)\s*\^\^?\s*([\d,]+(?:\.\d+)?)"], flags=re.I | re.S)), total_sum_assured=_field(_search(coverage, [r"Total\s+Sum\s+Insured\s*\n\s*([\d,]+(?:\.\d+)?)"], flags=re.I)), ppt=_field(Match("1", schedule[0].page, "Policy Tenure: 1 year"), source="derived") if schedule else ExtractedField(), renewal=ExtractedField(), ppm_frequency=_field(Match("Yearly", schedule[0].page, "One time Premium Payment"), source="derived") if schedule else ExtractedField(), optional_covers=[], riders=[], previous_policies=[]),
        insured_customer=InsuredCustomer(customer_type=_field(Match("Individual", anchor_page, "Individual policyholder"), source="derived"), title=ExtractedField(), name=_field(name), mobile=_field(mobile), email=_field(email), dob=_field(Match(_clean_date(dob.value), dob.page, dob.quote) if dob else None), pan=_field(_search(proposal, [r"Pan Card No\.\s*([A-Z0-9]+)"], flags=re.I)), aadhaar=ExtractedField(), gst_number=ExtractedField(), address=_field(addr), pincode=_field(pin), city_district=_field(city), state=_field(state)),
        members=[], nominee=Nominee(name=_field(nominee_name), dob=_field(Match(_clean_date(nominee_dob.value), nominee_dob.page, nominee_dob.quote) if nominee_dob else None), relationship=_field(nominee_rel), share_percent=_field(nominee_share)),
        premium=HealthPremium(basic_premium=_field(billed), other_premium=_field(Match("0", premium_page, "No other billed premium identified"), source="derived"), net_premium=_field(net_match), gst_percent=ExtractedField(), final_premium=_field(billed), installment_amount=_field(billed), number_of_installment=_field(Match("1", anchor_page, "One time Premium Payment"), source="derived"), initial_installment=_field(Match("1", anchor_page, "One time Premium Payment"), source="derived"), initial_received_amount=_field(paid)),
        payment=PaymentDetails(status=_field(Match("Online", pay_online.page, pay_online.quote)) if pay_online and pay_online.value.lower() == "online" else ExtractedField(), mode=_field(pay_online) if pay_online and pay_online.value.lower() == "online" else _field(pay_mode), payer_name=_field(payer), amount_paid=_field(paid), receipt_number=_field(receipt), receipt_date=_field(Match(_clean_date(receipt_date.value), receipt_date.page, receipt_date.quote) if receipt_date else None)),
        medical_questions=[],
    )
    return ExtractionEnvelope(document_type="health", document_type_confidence=.99, health=h)
