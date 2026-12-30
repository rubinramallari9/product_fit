"""Strict validation of product profiles coming from the browser.

Everything the web app accepts goes through `clean_profile`, which returns a new
dict built only from known keys with checked types and ranges. Anything else is
rejected with a ValueError whose message is safe to show to the user.
"""
import math
import re

ID_RE = re.compile(r"[a-z0-9_]{2,40}")
GENDERS = ("total", "male", "female")
DEFAULT_SETS = ("retail", "business")
RESERVED_IDS = {"defaults"}

MAX_NAME = 120
MAX_DESCRIPTION = 2000
MAX_WHY = 300
MAX_SEGMENT = 200
MAX_CRITERIA = 40
MAX_SEGMENT_LIST = 300


def _num(value, where, lo, hi, integer=False):
    # bool is a subclass of int in Python; a checkbox value must not pass as a number
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{where} must be a number")
    if not math.isfinite(value):
        raise ValueError(f"{where} must be a finite number")
    if not lo <= value <= hi:
        raise ValueError(f"{where} must be between {lo:g} and {hi:g}")
    if integer:
        if value != int(value):
            raise ValueError(f"{where} must be a whole number")
        return int(value)
    return float(value)


def _text(value, where, max_len, required=False):
    if value is None and not required:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{where} must be text")
    value = value.strip()
    if required and not value:
        raise ValueError(f"{where} is required")
    if len(value) > max_len:
        raise ValueError(f"{where} is longer than {max_len} characters")
    # control characters have no business in names; newlines/tabs are fine in free text
    if any(ord(ch) < 32 and ch not in "\n\t" for ch in value):
        raise ValueError(f"{where} contains control characters")
    return value


def _dict(value, where):
    if not isinstance(value, dict):
        raise ValueError(f"{where} must be an object")
    return value


def _list(value, where, max_len):
    if not isinstance(value, list):
        raise ValueError(f"{where} must be a list")
    if len(value) > max_len:
        raise ValueError(f"{where} has more than {max_len} items")
    return value


def _get(obj, key, default):
    """obj[key], or the default when the key is missing or null (but not when it is an empty list or "")."""
    v = obj.get(key)
    return default if v is None else v


def clean_gender(value):
    if value not in GENDERS:
        raise ValueError("gender must be one of " + ", ".join(GENDERS))
    return value


def clean_profile(p, catalog, default_sets=DEFAULT_SETS):
    """catalog: {dimension: set(indicator names)}; default_sets: names of the sets in defaults.json."""
    p = _dict(p, "profile")
    out = {}
    pid = p.get("id")
    if not isinstance(pid, str) or not ID_RE.fullmatch(pid):
        raise ValueError("ID may only use lowercase letters, digits and _ (2–40 characters)")
    if pid in RESERVED_IDS:
        raise ValueError(f"'{pid}' is a reserved ID")
    out["id"] = pid
    out["name"] = _text(p.get("name"), "Name", MAX_NAME, required=True)
    if "\n" in out["name"]:
        raise ValueError("Name must be a single line")
    out["description"] = _text(p.get("description"), "Description", MAX_DESCRIPTION)

    if p.get("loan") is not None:
        loan = _dict(p["loan"], "loan")
        out["loan"] = {
            "amount": _num(loan.get("amount"), "Amount", 1, 1e12),
            "down_payment_pct": _num(loan.get("down_payment_pct", 0), "Down payment", 0, 99.9),
            "annual_rate_pct": _num(loan.get("annual_rate_pct"), "Interest rate", 0, 100),
            "term_months": _num(loan.get("term_months"), "Term", 1, 600, integer=True),
        }
        if loan.get("max_payment_to_income_pct") is not None:
            out["loan"]["max_payment_to_income_pct"] = _num(
                loan["max_payment_to_income_pct"], "Max payment / income", 1, 100)

    elig = _dict(_get(p, "eligibility", {}), "eligibility")
    out["eligibility"] = {"age_min": _num(elig.get("age_min", 18), "Minimum age", 14, 100, integer=True)}
    if elig.get("age_max_at_maturity") is not None:
        out["eligibility"]["age_max_at_maturity"] = _num(
            elig["age_max_at_maturity"], "Max age at loan end", 15, 120, integer=True)
    if elig.get("age_max") is not None:
        out["eligibility"]["age_max"] = _num(elig["age_max"], "Max age", 15, 120, integer=True)

    defaults = _list(_get(p, "defaults", []), "defaults", len(default_sets))
    if any(d not in default_sets for d in defaults):
        raise ValueError("defaults may only contain " + ", ".join(default_sets))
    out["defaults"] = list(dict.fromkeys(defaults))

    skip = _list(_get(p, "skip_dimensions", []), "skip_dimensions", len(catalog))
    if any(d not in catalog for d in skip):
        raise ValueError("skip_dimensions contains an unknown attribute")
    if skip:
        out["skip_dimensions"] = list(dict.fromkeys(skip))

    out["dimensions"] = {}
    for dim, spec in _dict(_get(p, "dimensions", {}), "dimensions").items():
        if dim not in catalog:
            raise ValueError(f"unknown attribute '{str(dim)[:40]}'")
        out["dimensions"][dim] = _clean_spec(dim, _dict(spec, dim), catalog[dim])
    return out


def _clean_spec(dim, spec, indicators):
    def indicator(value, where):
        if value not in indicators:
            raise ValueError(f"{dim}: unknown indicator in {where}")
        return value

    crit = []
    for i, c in enumerate(_list(_get(spec, "criteria", []), f"{dim}: criteria", MAX_CRITERIA), 1):
        c = _dict(c, f"{dim}: criterion {i}")
        direction = c.get("direction", "higher")
        if direction not in ("higher", "lower"):
            raise ValueError(f"{dim}: direction must be higher or lower")
        item = {"indicator": indicator(c.get("indicator"), f"criterion {i}"),
                "weight": _num(c.get("weight"), f"{dim}: weight", 0, 10),
                "direction": direction}
        why = _text(c.get("why"), f"{dim}: note", MAX_WHY)
        if why:
            item["why"] = why
        crit.append(item)
    out = {"criteria": crit}

    if spec.get("income_indicator"):
        out["income_indicator"] = indicator(spec["income_indicator"], "the affordability check")
    if spec.get("size_indicator"):
        out["size_indicator"] = indicator(spec["size_indicator"], "the size indicator")
    if spec.get("weight_in_joint") is not None:
        out["weight_in_joint"] = _num(spec["weight_in_joint"], f"{dim}: weight in age × county", 0, 10)
    prefer = _dict(_get(spec, "prefer", {}), f"{dim}: bonus points")
    if len(prefer) > MAX_SEGMENT_LIST:
        raise ValueError(f"{dim}: too many bonus entries")
    if prefer:
        out["prefer"] = {_text(k, f"{dim}: segment", MAX_SEGMENT, required=True):
                         _num(v, f"{dim}: bonus", -100, 100) for k, v in prefer.items()}
    exclude = _list(_get(spec, "exclude", []), f"{dim}: excluded segments", MAX_SEGMENT_LIST)
    if exclude:
        out["exclude"] = list(dict.fromkeys(_text(s, f"{dim}: segment", MAX_SEGMENT, required=True)
                                            for s in exclude))
    return out
