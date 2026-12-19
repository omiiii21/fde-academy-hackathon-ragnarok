"""Deterministic LaneSure own-damage claim payable calculator."""
from datetime import date

from db import get_claim_bundle


def _parse_date(val: str | None) -> date | None:
    if not val:
        return None
    s = str(val).strip()[:10]
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def completed_months(start: date, end: date) -> int:
    months = (end.year - start.year) * 12 + (end.month - start.month)
    if end.day < start.day:
        months -= 1
    return max(0, months)


def wording_for_policy(start_date_str: str | None, db_version: int | None) -> tuple[int, str]:
    d = _parse_date(start_date_str)
    if d is not None:
        if d < date(2026, 10, 1):
            return 3, "02_Policy_Wording_Private_Car_v3.pdf"
        if d < date(2026, 12, 15):
            return 4, "01_Policy_Wording_Private_Car_v4.pdf"
        return 5, "15_Policy_Wording_Private_Car_v5.pdf"
    v = int(db_version or 4)
    files = {
        3: "02_Policy_Wording_Private_Car_v3.pdf",
        4: "01_Policy_Wording_Private_Car_v4.pdf",
        5: "15_Policy_Wording_Private_Car_v5.pdf",
    }
    return v, files.get(v, "01_Policy_Wording_Private_Car_v4.pdf")


def metal_depreciation_pct(age_months: int) -> int:
    if age_months <= 6:
        return 0
    if age_months <= 12:
        return 5
    if age_months <= 24:
        return 10
    if age_months <= 36:
        return 15
    if age_months <= 48:
        return 25
    if age_months <= 60:
        return 35
    if age_months <= 120:
        return 40
    return 50


def base_depreciation_pct(material: str, category: str, part_name: str, age_months: int, version: int) -> int:
    mat = (material or "").strip().lower()
    cat = (category or "").strip().lower()
    name = (part_name or "").strip().lower()
    combined = f"{mat} {cat} {name}"

    if any(k in combined for k in ("tyre", "tire", "tube", "battery")):
        return 50
    if "glass" in mat and "fibre" not in mat and "fiber" not in mat:
        return 0
    if "fibre" in mat or "fiber" in mat or "spoiler" in name:
        return 30
    if any(k in mat for k in ("plastic", "rubber", "nylon")):
        return 50 if version == 3 else 40
    if "metal" in mat:
        return metal_depreciation_pct(age_months)
    if "consumable" in combined:
        return 0
    return 0


def calculate_claim_payable(claim_no: str, role: str, user_id: str, authorized_override: bool = False) -> dict:
    bundle = get_claim_bundle(claim_no, role, user_id, authorized_override=authorized_override)
    if "error" in bundle:
        return bundle

    claim = bundle["claim"]
    policy = bundle["policy"]
    items = bundle["claim_items"]
    history = bundle["policy_claims_history"]

    version, wording_file = wording_for_policy(policy.get("start_date"), policy.get("wording_version"))
    reg_date = _parse_date(policy.get("registration_date"))
    loss_date = _parse_date(claim.get("loss_date"))
    age_months = completed_months(reg_date, loss_date) if (reg_date and loss_date) else 0

    addons = {a.strip().upper() for a in (policy.get("addons") or "").split(",") if a.strip()}
    has_zd = "ZD" in addons
    has_con = "CON" in addons
    has_ep = "EP" in addons

    # Clause N3: Nil Depreciation applies to the first two own-damage claims
    # intimated in a policy year, counted in order of intimation.
    ordered_claims = sorted(
        history,
        key=lambda c: (c.get("intimation_date") or "", c.get("claim_no") or ""),
    )
    claim_rank = next(
        (i + 1 for i, c in enumerate(ordered_claims) if c["claim_no"].upper() == claim["claim_no"].upper()),
        1,
    )
    zd_active = has_zd and claim_rank <= 2

    engine_cc = int(policy.get("engine_cc") or 0)
    if version == 3:
        compulsory_deductible = 1000 if engine_cc <= 1500 else 2000
    else:
        compulsory_deductible = 1500 if engine_cc <= 1500 else 2500
    voluntary_deductible = int(round(float(policy.get("voluntary_deductible") or 0)))
    idv = int(round(float(policy.get("idv") or 0)))

    total_repair_before_dep = sum(float(it.get("part_cost") or 0) + float(it.get("labour_cost") or 0) for it in items)
    is_total_loss = idv > 0 and total_repair_before_dep > 0.75 * idv

    sources = [
        f"{wording_file}, clause C8",
        f"{wording_file}, Schedule A",
        f"{wording_file}, Schedule B",
        "database: claims, claim_items, policies",
    ]
    if has_zd or has_con or has_ep:
        sources.append("03_Addon_Covers_Wording.pdf, clause N1-N3")

    if claim.get("cause") == "flood_engine" and not has_ep:
        return {
            "claim_no": claim["claim_no"],
            "wording_version": version,
            "wording_file": wording_file,
            "payable_amount": 0,
            "reason": "Engine water damage (flood_engine) is excluded without the Engine Protect (EP) add-on.",
            "sources": sources,
        }

    if is_total_loss:
        payable = max(0, idv - compulsory_deductible - voluntary_deductible)
        sources.append(f"{wording_file}, clause C7")
        return {
            "claim_no": claim["claim_no"],
            "wording_version": version,
            "wording_file": wording_file,
            "settlement_basis": "constructive_total_loss",
            "idv": idv,
            "total_repair_before_depreciation": round(total_repair_before_dep, 2),
            "ctl_threshold_75pct": round(0.75 * idv, 2),
            "compulsory_deductible": compulsory_deductible,
            "voluntary_deductible": voluntary_deductible,
            "payable_amount": payable,
            "sources": sources,
        }

    parts_after_dep = 0.0
    labour_total = 0.0
    consumables_raw = 0.0
    breakdown = []

    for it in items:
        p_cost = float(it.get("part_cost") or 0)
        l_cost = float(it.get("labour_cost") or 0)
        mat = (it.get("material") or "").strip().lower()
        cat = (it.get("category") or "").strip().lower()
        name = (it.get("part_name") or "").strip()
        combined = f"{mat} {cat} {name.lower()}"

        labour_total += l_cost
        is_consumable = "consumable" in combined
        if is_consumable:
            consumables_raw += p_cost
            breakdown.append({
                "part_name": name,
                "category": "consumable",
                "part_cost": p_cost,
                "labour_cost": l_cost,
                "dep_pct": 0,
                "admissible_part": p_cost if has_con else 0.0,
            })
            continue

        dep_pct = base_depreciation_pct(mat, cat, name, age_months, version)
        is_tyre_battery = any(k in combined for k in ("tyre", "tire", "tube", "battery"))
        if zd_active and not is_tyre_battery:
            dep_pct = 0

        admissible_part = p_cost * (1.0 - dep_pct / 100.0)
        parts_after_dep += admissible_part
        breakdown.append({
            "part_name": name,
            "material": mat,
            "part_cost": p_cost,
            "labour_cost": l_cost,
            "dep_pct": dep_pct,
            "admissible_part": round(admissible_part, 2),
        })

    if has_con:
        admissible_consumables = min(consumables_raw, 5000.0) if version == 5 else consumables_raw
        if version == 5:
            sources.append("15_Policy_Wording_Private_Car_v5.pdf, clause C4A")
    else:
        admissible_consumables = 0.0

    gross = parts_after_dep + labour_total + admissible_consumables
    payable = max(0, int(round(gross - compulsory_deductible - voluntary_deductible)))

    return {
        "claim_no": claim["claim_no"],
        "wording_version": version,
        "wording_file": wording_file,
        "settlement_basis": "repair",
        "vehicle_age_completed_months": age_months,
        "addons": sorted(addons),
        "claim_rank_in_policy_year": claim_rank,
        "nil_dep_applied": zd_active,
        "parts_after_depreciation": round(parts_after_dep, 2),
        "labour_total": round(labour_total, 2),
        "consumables_admissible": round(admissible_consumables, 2),
        "compulsory_deductible": compulsory_deductible,
        "voluntary_deductible": voluntary_deductible,
        "payable_amount": payable,
        "db_payable_amount": claim.get("payable_amount"),
        "items": breakdown,
        "sources": sources,
    }
