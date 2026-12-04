/*
 * NEXORA pricing (browser + Node). Mirrors apps/core/pricing.py exactly.
 *
 * All money is handled as BigInt integers (paise) and all rates as hundredths of
 * a percent, so there is no floating point anywhere. Half-up rounding matches
 * Python's Decimal ROUND_HALF_UP. The server recomputes every total on save; this
 * code only drives the live preview.
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.NexoraPricing = factory();
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  const ZERO = 0n;

  /** a / b rounded half-up, for a >= 0 and b > 0. */
  function divRound(a, b) {
    return (2n * a + b) / (2n * b);
  }

  /** Parse "1,234.567" into a BigInt scaled by 10^scale, half-up, never negative. */
  function parse(value, scale) {
    let text = String(value == null ? "" : value).replace(/,/g, "").trim();
    if (text === "" || text === "." || text === "-") return ZERO;
    if (text[0] === "-" || text[0] === "+") text = text.slice(1);
    if (!/^\d*\.?\d*$/.test(text)) return ZERO;
    const [wholeRaw, fracRaw = ""] = text.split(".");
    const whole = wholeRaw === "" ? "0" : wholeRaw;
    const padded = (fracRaw + "0".repeat(scale + 1)).slice(0, scale + 1);
    let digits = BigInt(whole + padded.slice(0, scale));
    if (padded.charCodeAt(scale) - 48 >= 5) digits += 1n;
    return digits;
  }

  /**
   * Price one line.
   * line: {qty, rate, discountPercent, discountAmount, taxRate, cessRate} (strings or numbers as typed)
   * returns BigInt paise for every component.
   */
  function computeLine(line, intraState, taxInclusive) {
    const qtyM = parse(line.qty, 3);
    const rateP = parse(line.rate, 2);
    const discBp = parse(line.discountPercent, 2) > 10000n ? 10000n : parse(line.discountPercent, 2);
    const discFlat = parse(line.discountAmount, 2);
    const taxBp = parse(line.taxRate, 2);
    const cessBp = parse(line.cessRate, 2);

    const gross = divRound(qtyM * rateP, 1000n);
    let discount = divRound(gross * discBp, 10000n) + discFlat;
    if (discount > gross) discount = gross;
    const net = gross - discount;

    let taxable, gst, cess, taxTotal, lineTotal;
    if (taxInclusive) {
      taxable = divRound(net * 10000n, 10000n + taxBp + cessBp);
      taxTotal = net - taxable;
      cess = divRound(taxable * cessBp, 10000n);
      if (cess > taxTotal) cess = taxTotal;
      gst = taxTotal - cess;
      lineTotal = net;
    } else {
      taxable = net;
      gst = divRound(taxable * taxBp, 10000n);
      cess = divRound(taxable * cessBp, 10000n);
      taxTotal = gst + cess;
      lineTotal = taxable + taxTotal;
    }

    let cgst = ZERO, sgst = ZERO, igst = ZERO;
    if (intraState) {
      cgst = divRound(gst, 2n);
      sgst = gst - cgst;
    } else {
      igst = gst;
    }
    return { gross, discount, taxable, cgst, sgst, igst, cess, taxTotal, lineTotal };
  }

  /** Price a whole document. Returns BigInt paise values. */
  function computeDocument(lines, intraState, taxInclusive, additionalCharges, roundTotal) {
    const t = {
      lines: [], subtotal: ZERO, discount: ZERO, cgst: ZERO, sgst: ZERO, igst: ZERO, cess: ZERO,
      tax: ZERO, charges: parse(additionalCharges, 2), beforeRound: ZERO, roundOff: ZERO, grand: ZERO,
    };
    for (const line of lines) {
      const r = computeLine(line, intraState, taxInclusive);
      t.lines.push(r);
      t.subtotal += r.taxable;
      t.discount += r.discount;
      t.cgst += r.cgst;
      t.sgst += r.sgst;
      t.igst += r.igst;
      t.cess += r.cess;
    }
    t.tax = t.cgst + t.sgst + t.igst + t.cess;
    t.beforeRound = t.subtotal + t.tax + t.charges;
    t.grand = roundTotal ? divRound(t.beforeRound, 100n) * 100n : t.beforeRound;
    t.roundOff = t.grand - t.beforeRound;
    return t;
  }

  /** BigInt paise -> "1,23,456.78" (Indian grouping) or "123,456.78" (international). */
  function format(paise, system) {
    const negative = paise < 0n;
    const abs = negative ? -paise : paise;
    const whole = (abs / 100n).toString();
    const frac = (abs % 100n).toString().padStart(2, "0");
    let grouped;
    if (system === "international" || whole.length <= 3) {
      grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
    } else {
      const head = whole.slice(0, -3);
      grouped = head.replace(/\B(?=(\d{2})+(?!\d))/g, ",") + "," + whole.slice(-3);
    }
    return (negative ? "-" : "") + grouped + "." + frac;
  }

  /** BigInt paise -> plain "1234.50" (for hidden inputs / tests). */
  function plain(paise) {
    const negative = paise < 0n;
    const abs = negative ? -paise : paise;
    return (negative ? "-" : "") + (abs / 100n).toString() + "." + (abs % 100n).toString().padStart(2, "0");
  }

  return { parse, divRound, computeLine, computeDocument, format, plain };
});
