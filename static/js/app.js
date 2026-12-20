function showToast(msg) {
  const t = document.getElementById("appToast");
  if (!t) return;
  t.textContent = msg;
  t.classList.add("show");
  setTimeout(() => t.classList.remove("show"), 2600);
}

function toggleSidebar() {
  const sb = document.getElementById("sidebar");
  sb.classList.toggle("collapsed");
  document.body.classList.toggle("sidebar-collapsed");
  localStorage.setItem("sanvi_sidebar_collapsed", sb.classList.contains("collapsed") ? "1" : "0");
}

function toggleSubmenu(id) {
  const el = document.getElementById(id);
  if (el) el.classList.toggle("open");
}

function openSearchModal() {
  const m = document.getElementById("searchModal");
  if (!m) return;
  m.classList.add("open");
  const inp = document.getElementById("globalSearchInput");
  if (inp) { inp.value = ""; inp.focus(); runGlobalSearch(""); }
}

function closeSearchModal() {
  const m = document.getElementById("searchModal");
  if (m) m.classList.remove("open");
}

async function runGlobalSearch(q) {
  const resBox = document.getElementById("globalSearchResults");
  if (!resBox) return;
  if (!q.trim()) {
    resBox.innerHTML = `<div style="padding:18px;text-align:center;color:#64748b;">Type a product name, barcode, style code, customer or invoice number...</div>`;
    return;
  }
  const resp = await fetch(`/api/search?q=${encodeURIComponent(q)}`);
  const data = await resp.json();
  let html = "";
  if (data.products.length) {
    html += `<div style="padding:6px 14px;font-size:11px;font-weight:700;color:#64748b;background:#f8fafc;">PRODUCTS</div>`;
    data.products.forEach(p => {
      html += `<a href="/styles/${p.style_id}" style="display:flex;justify-content:space-between;padding:8px 14px;border-bottom:1px solid #f1f5f9;">
        <div><strong>${p.style_name}</strong> <span style="color:#64748b;">(${p.item_code})</span></div>
        <div style="font-size:12px;">MRP ₹${p.mrp} · Stock: ${p.stock_qty}</div>
      </a>`;
    });
  }
  if (data.parties.length) {
    html += `<div style="padding:6px 14px;font-size:11px;font-weight:700;color:#64748b;background:#f8fafc;">PARTIES</div>`;
    data.parties.forEach(pt => {
      html += `<a href="/parties" style="display:flex;justify-content:space-between;padding:8px 14px;border-bottom:1px solid #f1f5f9;">
        <div><strong>${pt.name}</strong> <span style="color:#64748b;">(${pt.party_type})</span></div>
        <div style="font-size:12px;">${pt.phone || ""}</div>
      </a>`;
    });
  }
  if (data.invoices.length) {
    html += `<div style="padding:6px 14px;font-size:11px;font-weight:700;color:#64748b;background:#f8fafc;">INVOICES</div>`;
    data.invoices.forEach(inv => {
      html += `<a href="/sales/${inv.id}/print" style="display:flex;justify-content:space-between;padding:8px 14px;border-bottom:1px solid #f1f5f9;">
        <div><strong>${inv.invoice_no}</strong> · ${inv.party_name}</div>
        <div style="font-size:12px;">₹${inv.grand_total}</div>
      </a>`;
    });
  }
  if (!html) {
    html = `<div style="padding:18px;text-align:center;color:#64748b;">No matching records found.</div>`;
  }
  resBox.innerHTML = html;
}

document.addEventListener("DOMContentLoaded", () => {
  if (localStorage.getItem("sanvi_sidebar_collapsed") === "1") {
    const sb = document.getElementById("sidebar");
    if (sb) sb.classList.add("collapsed");
    document.body.classList.add("sidebar-collapsed");
  }
});

document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
    e.preventDefault();
    openSearchModal();
  } else if (e.key === "Escape") {
    closeSearchModal();
  }
});
