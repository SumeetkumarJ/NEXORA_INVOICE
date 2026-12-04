"""GST helpers: state codes, GSTIN validation, place-of-supply logic (pure Python)."""
from __future__ import annotations

import re

STATE_CODES: dict[str, str] = {
    "01": "Jammu & Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh",
    "05": "Uttarakhand", "06": "Haryana", "07": "Delhi", "08": "Rajasthan",
    "09": "Uttar Pradesh", "10": "Bihar", "11": "Sikkim", "12": "Arunachal Pradesh",
    "13": "Nagaland", "14": "Manipur", "15": "Mizoram", "16": "Tripura",
    "17": "Meghalaya", "18": "Assam", "19": "West Bengal", "20": "Jharkhand",
    "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh", "24": "Gujarat",
    "26": "Dadra & Nagar Haveli and Daman & Diu", "27": "Maharashtra", "29": "Karnataka",
    "30": "Goa", "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu",
    "34": "Puducherry", "35": "Andaman & Nicobar Islands", "36": "Telangana",
    "37": "Andhra Pradesh", "38": "Ladakh", "97": "Other Territory", "99": "Other Country",
}
STATE_CHOICES = [(code, f"{code} - {name}") for code, name in STATE_CODES.items()]

GST_SLABS = ["0", "0.25", "3", "5", "12", "18", "28"]

_GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
_CHARSET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def gstin_checksum(first14: str) -> str:
    total = 0
    for i, ch in enumerate(first14):
        value = _CHARSET.index(ch)
        product = value * (1 if i % 2 == 0 else 2)
        total += product // 36 + product % 36
    return _CHARSET[(36 - total % 36) % 36]


def validate_gstin(gstin: str) -> bool:
    """Format + state code + checksum validation."""
    gstin = (gstin or "").strip().upper()
    if not _GSTIN_RE.match(gstin):
        return False
    if gstin[:2] not in STATE_CODES:
        return False
    return gstin_checksum(gstin[:14]) == gstin[14]


def state_from_gstin(gstin: str) -> str:
    gstin = (gstin or "").strip()
    return gstin[:2] if len(gstin) >= 2 and gstin[:2] in STATE_CODES else ""


def is_intra_state(business_state: str, place_of_supply: str) -> bool:
    """CGST+SGST apply when supply is within the business's state.

    If either side is unknown we default to intra-state (the common case for
    walk-in counter sales).
    """
    if not business_state or not place_of_supply:
        return True
    return business_state == place_of_supply
