(() => {
  const dialog = document.getElementById("invoice-preview");
  if (!dialog || !dialog.showModal) return;
  const field = (key) => dialog.querySelector("[data-" + key + "]");
  let pending;
  dialog.addEventListener("close", () => pending?.abort());
  field("close").addEventListener("click", () => dialog.close());
  document.addEventListener("click", async (event) => {
    const trigger = event.target.closest("a[data-invoice-api]");
    if (!trigger || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    pending?.abort();
    const controller = new AbortController();
    pending = controller;
    field("open").href = trigger.href;
    field("edit").hidden = field("print").hidden = field("result").hidden = true;
    field("message").textContent = "Loading invoice…";
    dialog.showModal();
    try {
      const response = await fetch(trigger.dataset.invoiceApi, {headers: {Accept:"application/json"}, signal:controller.signal});
      if (!response.ok) throw Error();
      const invoice = await response.json();
      if (controller.signal.aborted) return;
      const money = (amount) => trigger.dataset.currency + Number(amount).toLocaleString("en-IN", {minimumFractionDigits:2,maximumFractionDigits:2});
      field("message").textContent = [invoice.number || "Draft #" + invoice.id, invoice.customer_name, invoice.date, invoice.status].join(" · ");
      const list = field("lines");
      list.replaceChildren();
      for (const line of invoice.lines) {
        const row = document.createElement("li");
        row.className = "preview-line";
        const label = document.createElement("div");
        label.textContent = line.description;
        const quantity = document.createElement("small");
        quantity.textContent = Number(line.quantity) + " × " + money(line.rate);
        label.append(quantity);
        const amount = document.createElement("strong");
        amount.textContent = money(line.line_total);
        row.append(label, amount);
        list.append(row);
      }
      field("tax").textContent = money(invoice.total_tax);
      field("total").textContent = money(invoice.grand_total);
      field("balance").textContent = money(invoice.balance_due);
      field("balance-row").hidden = invoice.status !== "posted";
      field("result").hidden = false;
      if ((invoice.status === "draft" || invoice.status === "posted") && trigger.dataset.edit) {
        field("edit").href = trigger.dataset.edit;
        field("edit").hidden = false;
      }
      if (invoice.status === "draft" || invoice.status === "posted") {
        field("print").href = trigger.dataset.print;
        field("print").hidden = false;
      }
    } catch (error) {
      if (!controller.signal.aborted) field("message").textContent = "Preview unavailable. Choose Open invoice to see the full record.";
    }
  });
})();
