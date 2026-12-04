/* NEXORA UI behaviour: Alpine components for document forms, journal form and the command palette. */
document.addEventListener("alpine:init", () => {
  const P = window.NexoraPricing;

  /** Parent component for invoice / bill forms: collects row events and computes totals. */
  Alpine.data("docForm", (cfg) => ({
    lines: {},
    lineTotals: {},
    inclusive: !!cfg.inclusive,
    partyState: cfg.partyState || "",
    pos: cfg.pos || "",
    businessState: cfg.businessState || "",
    charges: cfg.charges || "0",
    roundTotal: cfg.roundTotal !== false,
    system: cfg.system || "indian",
    received: cfg.received || "0",
    t: { subtotal: "0.00", discount: "0.00", cgst: "0.00", sgst: "0.00", igst: "0.00", cess: "0.00", tax: "0.00", roundOff: "0.00", grand: "0.00", balance: "0.00" },

    get intra() {
      const place = this.pos || this.partyState;
      return !place || !this.businessState || place === this.businessState;
    },
    onLine(detail) {
      this.lines[detail.index] = detail.line;
      this.recalc();
    },
    onRemove(detail) {
      delete this.lines[detail.index];
      delete this.lineTotals[detail.index];
      this.recalc();
    },
    recalc() {
      const indexes = Object.keys(this.lines).map(Number).sort((a, b) => a - b);
      const doc = P.computeDocument(indexes.map((i) => this.lines[i]), this.intra, this.inclusive, this.charges, this.roundTotal);
      const f = (v) => P.format(v, this.system);
      const lineTotals = {};
      indexes.forEach((idx, n) => (lineTotals[idx] = f(doc.lines[n].lineTotal)));
      this.lineTotals = lineTotals;
      const received = P.parse(this.received, 2);
      this.t = {
        subtotal: f(doc.subtotal), discount: f(doc.discount), cgst: f(doc.cgst), sgst: f(doc.sgst),
        igst: f(doc.igst), cess: f(doc.cess), tax: f(doc.tax), roundOff: f(doc.roundOff), grand: f(doc.grand),
        balance: f(doc.grand - received),
      };
    },
    setParty(select) {
      const opt = select.selectedOptions[0];
      this.partyState = opt ? opt.dataset.state || "" : "";
      this.recalc();
    },
    onIncl(detail) {
      // The first picked line decides the tax-inclusive switch; later lines never flip it.
      if (Object.keys(this.lines).length <= 1) {
        this.inclusive = !!detail.inclusive;
        this.recalc();
      }
    },
    submit(action) {
      this.$root.querySelector("input[name=action]").value = action;
      this.$root.requestSubmit();
    },
    init() {
      this.$nextTick(() => this.recalc());
    },
  }));

  /** One invoice/bill line. Emits events; the parent owns the arithmetic. */
  Alpine.data("lineRow", () => ({
    idx: 0,
    q: "",
    open: false,
    stock: "",
    tracked: false,
    f: { item: "", description: "", hsn_sac: "", quantity: "1", unit: "", rate: "0", discount_percent: "0", discount_amount: "0", tax_rate: "0", cess_rate: "0" },
    init() {
      let init = {};
      try { init = JSON.parse(this.$el.dataset.init || "{}"); } catch (e) { init = {}; }
      this.idx = Number(init.index || 0);
      for (const key of Object.keys(this.f)) {
        if (init[key] !== undefined && init[key] !== null && init[key] !== "") this.f[key] = String(init[key]);
      }
      this.q = this.f.description;
      this.$watch("f", () => this.emit(), { deep: true });
      this.emit();
    },
    emit() {
      this.$dispatch("line-changed", {
        index: this.idx,
        line: {
          qty: this.f.quantity, rate: this.f.rate, discountPercent: this.f.discount_percent,
          discountAmount: this.f.discount_amount, taxRate: this.f.tax_rate, cessRate: this.f.cess_rate,
        },
      });
    },
    pick(ds) {
      this.f.item = ds.id;
      this.f.description = ds.name;
      this.f.hsn_sac = ds.hsn || "";
      this.f.unit = ds.unit || "";
      this.f.rate = ds.rate || "0";
      this.f.tax_rate = ds.tax || "0";
      this.f.cess_rate = ds.cess || "0";
      this.stock = ds.stock || "";
      this.tracked = ds.tracked === "1";
      this.q = ds.name;
      this.open = false;
      this.$dispatch("item-incl", { inclusive: ds.inclusive === "1" });
    },
    typed() {
      // Free-text line: clear the linked item when the user edits the name by hand.
      this.f.description = this.q;
      if (this.f.item) { this.f.item = ""; }
    },
    get lowStock() {
      return this.tracked && this.stock !== "" && Number(this.f.quantity) > Number(this.stock);
    },
    remove() {
      this.$dispatch("line-removed", { index: this.idx });
      this.$root.remove();
    },
  }));

  /** Manual journal voucher: live debit/credit totals. */
  Alpine.data("journalForm", () => ({
    debit: "0.00",
    credit: "0.00",
    diff: "0.00",
    balanced: true,
    recalc() {
      let d = 0n, c = 0n;
      this.$root.querySelectorAll("[data-debit]").forEach((el) => (d += P.parse(el.value, 2)));
      this.$root.querySelectorAll("[data-credit]").forEach((el) => (c += P.parse(el.value, 2)));
      this.debit = P.format(d, "indian");
      this.credit = P.format(c, "indian");
      this.diff = P.format(d - c, "indian");
      this.balanced = d === c && d > 0n;
    },
    init() { this.$nextTick(() => this.recalc()); },
  }));

  /** Ctrl/Cmd+K command palette. */
  Alpine.data("palette", (links) => ({
    open: false,
    q: "",
    sel: 0,
    links,
    get results() {
      const q = this.q.trim().toLowerCase();
      return q ? this.links.filter((l) => l.label.toLowerCase().includes(q)) : this.links;
    },
    toggle() {
      this.open = !this.open;
      this.q = "";
      this.sel = 0;
      if (this.open) this.$nextTick(() => this.$refs.input.focus());
    },
    go() {
      const hit = this.results[this.sel];
      if (hit) window.location.href = hit.url;
    },
  }));
});

// Close HTMX item dropdowns when clicking elsewhere is handled with Alpine's @click.outside.
document.body && document.body.addEventListener("htmx:responseError", (e) => {
  const box = document.getElementById("toast-area");
  if (box) box.insertAdjacentHTML("beforeend", '<div class="rounded bg-red-600 px-4 py-2 text-sm text-white shadow">Request failed (' + e.detail.xhr.status + ")</div>");
});

document.addEventListener("DOMContentLoaded", () => {
  const current = location.pathname + location.search;
  for (const link of document.querySelectorAll("aside nav a")) {
    if (link.pathname + link.search === current) link.setAttribute("aria-current", "page");
  }
});
