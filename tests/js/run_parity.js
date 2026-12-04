// Reads [{lines, intra, inclusive, charges, round}] from stdin, prints computed totals as JSON.
const P = require("../../static/js/nexora-pricing.js");
let input = "";
process.stdin.on("data", (c) => (input += c));
process.stdin.on("end", () => {
  const cases = JSON.parse(input);
  const out = cases.map((c) => {
    const t = P.computeDocument(c.lines, c.intra, c.inclusive, c.charges, c.round);
    return {
      subtotal: P.plain(t.subtotal), discount: P.plain(t.discount), cgst: P.plain(t.cgst), sgst: P.plain(t.sgst),
      igst: P.plain(t.igst), cess: P.plain(t.cess), tax: P.plain(t.tax), roundOff: P.plain(t.roundOff),
      grand: P.plain(t.grand), lineTotals: t.lines.map((l) => P.plain(l.lineTotal)),
    };
  });
  process.stdout.write(JSON.stringify(out));
});
