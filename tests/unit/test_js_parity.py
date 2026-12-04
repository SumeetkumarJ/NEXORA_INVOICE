"""The browser pricing preview must agree with the server engine to the paisa."""
import json
import random
import shutil
import subprocess
from decimal import Decimal as D
from pathlib import Path

import pytest

from apps.core.money import money
from apps.core.pricing import LineInput, compute_document

NODE = shutil.which("node")
RUNNER = Path(__file__).resolve().parents[1] / "js" / "run_parity.js"

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")


def _random_case(rng: random.Random) -> dict:
    lines = []
    for _ in range(rng.randint(1, 6)):
        lines.append(
            {
                "qty": f"{rng.randint(1, 5000) / 1000:.3f}" if rng.random() < 0.5 else str(rng.randint(1, 200)),
                "rate": f"{rng.randint(0, 2_000_000) / 100:.2f}",
                "discountPercent": rng.choice(["0", "0", "5", "12.5", "33.33", "100"]),
                "discountAmount": rng.choice(["0", "0", "1.50", "10", "999999"]),
                "taxRate": rng.choice(["0", "0.25", "3", "5", "12", "18", "28"]),
                "cessRate": rng.choice(["0", "0", "0", "12", "1.5"]),
            }
        )
    return {
        "lines": lines,
        "intra": rng.random() < 0.5,
        "inclusive": rng.random() < 0.5,
        "charges": rng.choice(["0", "10", "99.99", "250.50"]),
        "round": rng.random() < 0.8,
    }


def _python_result(case: dict) -> dict:
    lines = [
        LineInput(
            quantity=D(ln["qty"]), rate=D(ln["rate"]), discount_percent=D(ln["discountPercent"]),
            discount_amount=D(ln["discountAmount"]), tax_rate=D(ln["taxRate"]), cess_rate=D(ln["cessRate"]),
            tax_inclusive=case["inclusive"],
        )
        for ln in case["lines"]
    ]
    t = compute_document(lines, case["intra"], D(case["charges"]), case["round"])
    return {
        "subtotal": str(money(t.subtotal)), "discount": str(money(t.total_discount)), "cgst": str(money(t.cgst)),
        "sgst": str(money(t.sgst)), "igst": str(money(t.igst)), "cess": str(money(t.cess)),
        "tax": str(money(t.total_tax)), "roundOff": str(money(t.round_off)), "grand": str(money(t.grand_total)),
        "lineTotals": [str(money(r.line_total)) for r in t.lines],
    }


def test_js_matches_python_on_random_documents():
    rng = random.Random(20261114)
    cases = [_random_case(rng) for _ in range(1500)]
    proc = subprocess.run(
        [NODE, str(RUNNER)], input=json.dumps(cases), capture_output=True, text=True, timeout=60, check=True
    )
    js_results = json.loads(proc.stdout)
    assert len(js_results) == len(cases)
    for case, js in zip(cases, js_results, strict=True):
        assert js == _python_result(case), case
