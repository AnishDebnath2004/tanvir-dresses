(() => {
  "use strict";

  const state = {
    user: null,
    categories: [],
    dashboard: null,
    view: "overview",
    authTab: "login",
    catalogFilter: "all",
    catalogQuery: "",
    lowStockThreshold: 10,
    orderFilter: "all",
    returnsFilter: "all",
    txnMethodFilter: "all",
    txnPayStatusFilter: "all",
    txnDateFrom: "",
    txnDateTo: "",
    txnQuery: "",
    pendingUploads: [],
    productDraftImages: { np: [], ep: [] },
  };

  const DEFAULT_PRODUCT_PLACEHOLDER = "/api/placeholder/product-default.svg";
  const MAX_PRODUCT_IMAGES = 10;

  const $ = (id) => document.getElementById(id);

  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function inr(num, forceDecimals = false) {
    const n = Number(num || 0);
    if (forceDecimals || !Number.isInteger(n)) {
      return "₹" + n.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    }
    return "₹" + n.toLocaleString("en-IN");
  }

  function fmtDateTime(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso);
    return d.toLocaleString("en-IN", {
      day: "2-digit",
      month: "short",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      hour12: true,
    });
  }

  function isoDatePart(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso).slice(0, 10);
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
  }

  function todayIsoDate() {
    return isoDatePart(new Date().toISOString());
  }

  function statusClass(val) {
    return String(val || "").replace(/[^a-zA-Z0-9_-]/g, "");
  }

  function stockStatusMeta(stock, threshold = state.lowStockThreshold) {
    const qty = Number(stock || 0);
    if (qty <= 0) return { key: "out", label: "Out of Stock", css: "OutOfStock" };
    if (qty <= threshold) return { key: "low", label: `Low Stock (${qty})`, css: "LowStock" };
    return { key: "ok", label: "In Stock", css: "InStock" };
  }

  function formatFullAddress(o) {
    const a = o.shipping_address || {};
    const line1 = [a.house, a.street].filter(Boolean).join(", ");
    const line2 = a.landmark ? `Near ${a.landmark}` : "";
    const line3 = [a.city || o.shipping_city, a.state].filter(Boolean).join(", ");
    const pin = a.pincode ? `PIN: ${a.pincode}` : "";
    return {
      recipient: a.full_name || o.customer_name || "Customer",
      phone: a.phone || o.customer_phone || "",
      addressType: a.address_type || "Home",
      line1,
      line2,
      line3: [line3, pin].filter(Boolean).join(" — "),
    };
  }

  function csvCell(val) {
    let s = String(val ?? "");
    if (/^[=+@]/.test(s)) s = `'${s}`;
    return `"${s.replace(/"/g, '""')}"`;
  }

  function downloadCsv(filename, headers, rows) {
    const lines = [headers.map(csvCell).join(",")];
    rows.forEach((row) => {
      lines.push(row.map(csvCell).join(","));
    });
    const blob = new Blob(["\uFEFF" + lines.join("\r\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function printHtmlDocument(html) {
    const root = $("printReportRoot");
    if (!root) return;
    root.innerHTML = html;
    window.print();
  }

  function toast(message, type = "success") {
    const box = $("toastContainer");
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = message;
    box.appendChild(el);
    setTimeout(() => el.remove(), 3400);
  }

  async function api(url, options = {}) {
    const opts = {
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    };
    if (opts.body && typeof opts.body !== "string") {
      opts.body = JSON.stringify(opts.body);
    }
    const res = await fetch(url, opts);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || `Request failed (${res.status})`);
    }
    return data;
  }

  function openModal(title, html, wide = false) {
    $("modalTitle").textContent = title;
    $("modalBody").innerHTML = html;
    $("modalDialog")?.classList.toggle("wide", Boolean(wide));
    $("modalBackdrop").classList.remove("hidden");
  }

  function closeModal() {
    $("modalBackdrop").classList.add("hidden");
    $("modalDialog")?.classList.remove("wide");
    $("modalBody").innerHTML = "";
  }

  async function bootstrap() {
    try {
      // When refreshing an authenticated seller workspace, /api/supplier/dashboard
      // already returns both seller profile and categories in a single roundtrip.
      if (state.user && state.user.role === "supplier" && state.dashboard) {
        state.dashboard = await api("/api/supplier/dashboard");
        state.user = state.dashboard.seller || state.user;
        if (Array.isArray(state.dashboard.categories) && state.dashboard.categories.length) {
          state.categories = state.dashboard.categories;
        }
        if (state.dashboard?.stats?.low_stock_threshold != null) {
          state.lowStockThreshold = Number(state.dashboard.stats.low_stock_threshold);
        }
        renderWorkspace();
        return;
      }

      const me = await api("/api/me");
      state.user = me.user;

      if (state.user && state.user.role === "supplier") {
        const hadDashboard = Boolean(state.dashboard);
        state.dashboard = await api("/api/supplier/dashboard");
        if (Array.isArray(state.dashboard.categories) && state.dashboard.categories.length) {
          state.categories = state.dashboard.categories;
        } else {
          const cats = await api("/api/categories");
          state.categories = cats.categories || [];
        }
        if (!hadDashboard && state.dashboard?.stats?.low_stock_threshold != null) {
          state.lowStockThreshold = Number(state.dashboard.stats.low_stock_threshold);
        }
        renderWorkspace();
      } else {
        state.dashboard = null;
        renderLanding();
      }
    } catch (err) {
      $("supplierRoot").innerHTML = `
        <div class="loading-shell">
          <h3>Unable to load Supplier Studio</h3>
          <p class="muted-text">${esc(err.message)}</p>
          <a href="/" class="btn btn-outline">Back to Storefront</a>
        </div>`;
      toast(err.message, "error");
    }
  }

  // ---------------------------------------------------------------------------
  // Landing / Onboarding (Guest or Buyer)
  // ---------------------------------------------------------------------------
  function renderLanding() {
    const isBuyer = state.user && state.user.role !== "supplier";
    const tab = state.authTab;

    $("supplierRoot").innerHTML = `
      <header class="portal-header">
        <div class="portal-header-inner">
          <div class="portal-brand-lockup">
            <a href="/supplier" aria-label="TANVIR DRESSES Supplier Studio">
              <img src="/static/images/tanvir-dresses-logo.png" alt="TANVIR DRESSES" class="brand-logo-img" />
            </a>
            <span class="studio-badge">Supplier Studio</span>
          </div>
          <a href="/" class="btn btn-secondary btn-sm">← Back to Storefront</a>
        </div>
      </header>

      <main class="landing-wrap">
        <section class="landing-hero">
          <div class="landing-kicker">✨ Dedicated Seller &amp; Catalog Platform</div>
          <h1>Grow Your Dress &amp; Apparel Brand at 0% Commission</h1>
          <p>List ethnic sarees, kurtis, western dresses, menswear, and kids collections directly to shoppers and WhatsApp resellers nationwide — keep 100% of your selling price.</p>

          <div class="pillar-grid">
            <div class="pillar-card">
              <strong>0% Commission</strong>
              <span>Keep every rupee you earn with transparent direct payouts.</span>
            </div>
            <div class="pillar-card">
              <strong>Live Catalog Sync</strong>
              <span>Products and stock updates appear immediately on the storefront.</span>
            </div>
            <div class="pillar-card">
              <strong>4-Stage Dispatch</strong>
              <span>Track Placed → Packed → Shipped → Delivered in real time.</span>
            </div>
          </div>

          <div class="steps-strip">
            <div class="step-mini"><b>1. Open Your Shop</b>Sign in or register your boutique/loom in 30 seconds.</div>
            <div class="step-mini"><b>2. Upload Catalog</b>Add photos, sizes, colors, and competitive pricing.</div>
            <div class="step-mini"><b>3. Fulfill Orders</b>Mark orders packed and shipped as buyers check out.</div>
          </div>
        </section>

        <section class="auth-panel">
          ${
            isBuyer
              ? `
                <h2>Activate Your Seller Shop</h2>
                <p class="muted-text" style="margin-bottom:16px;">Signed in as <strong>${esc(state.user.name)}</strong> (${esc(state.user.email)}). Upgrade this account to start selling at 0% commission.</p>
                <form id="activateSupplierForm" class="form-grid">
                  <div class="form-grid-2">
                    <div>
                      <label class="field-label">Shop / Brand Name</label>
                      <input class="field-input" id="actShopName" placeholder="e.g. Kashi Silk House" required />
                    </div>
                    <div>
                      <label class="field-label">City &amp; State</label>
                      <input class="field-input" id="actShopCity" value="Surat, Gujarat" required />
                    </div>
                  </div>
                  <div>
                    <label class="field-label">Seller UPI ID (for Online QR Payments)</label>
                    <input class="field-input" id="actUpiId" placeholder="e.g. yourshop@okicici" />
                  </div>
                  <button type="submit" class="btn btn-primary btn-lg">Launch Supplier Studio</button>
                  <button type="button" class="btn btn-secondary" id="logoutSupplierBtn">Sign Out &amp; Switch Account</button>
                </form>
              `
              : `
                <h2>Supplier Studio Access</h2>
                <p class="muted-text">Sign in to your seller dashboard or register a new shop.</p>

                <div class="tabs-row">
                  <button type="button" class="chip-btn ${tab === "login" ? "active" : ""}" data-auth-tab="login">Seller Sign In</button>
                  <button type="button" class="chip-btn ${tab === "register" ? "active" : ""}" data-auth-tab="register">Register New Shop</button>
                </div>

                <form id="supplierLoginForm" class="form-grid ${tab === "login" ? "" : "hidden"}">
                  <div>
                    <label class="field-label">Seller Email or Phone</label>
                    <input type="text" class="field-input" id="supLoginId" placeholder="seller@yourshop.com" required />
                  </div>
                  <div>
                    <label class="field-label">Password</label>
                    <input type="password" class="field-input" id="supLoginPassword" placeholder="Minimum 6 characters" required />
                  </div>
                  <button type="submit" class="btn btn-primary btn-lg">Sign In to Supplier Studio</button>
                </form>

                <form id="supplierRegisterForm" class="form-grid ${tab === "register" ? "" : "hidden"}">
                  <div class="form-grid-2">
                    <div>
                      <label class="field-label">Your Full Name</label>
                      <input type="text" class="field-input" id="supRegName" required />
                    </div>
                    <div>
                      <label class="field-label">Mobile (Optional)</label>
                      <input type="tel" class="field-input" id="supRegPhone" maxlength="10" placeholder="9876543210" />
                    </div>
                  </div>
                  <div class="form-grid-2">
                    <div>
                      <label class="field-label">Shop / Brand Name</label>
                      <input type="text" class="field-input" id="supRegShop" placeholder="e.g. Vastra Couture" required />
                    </div>
                    <div>
                      <label class="field-label">City &amp; State</label>
                      <input type="text" class="field-input" id="supRegCity" value="Surat, Gujarat" required />
                    </div>
                  </div>
                  <div class="form-grid-2">
                    <div>
                      <label class="field-label">Business Email</label>
                      <input type="email" class="field-input" id="supRegEmail" required />
                    </div>
                    <div>
                      <label class="field-label">Password</label>
                      <input type="password" class="field-input" id="supRegPassword" minlength="6" required />
                    </div>
                  </div>
                  <div>
                    <label class="field-label">Seller UPI ID (Optional — needed for buyer UPI QR)</label>
                    <input type="text" class="field-input" id="supRegUpi" placeholder="e.g. vastra@okicici" />
                  </div>
                  <button type="submit" class="btn btn-primary btn-lg">Create Supplier Account</button>
                </form>
              `
          }
        </section>
      </main>
    `;
  }

  // ---------------------------------------------------------------------------
  // Stock & Transaction Aggregation Helpers
  // ---------------------------------------------------------------------------
  function computeStockSummary(products, threshold = state.lowStockThreshold) {
    let activeCount = 0;
    let totalUnits = 0;
    let inventoryValue = 0;
    let inventoryMrpValue = 0;
    let lowStockCount = 0;
    let outOfStockCount = 0;

    products.forEach((p) => {
      const stock = Math.max(0, Number(p.stock || 0));
      const price = Number(p.price || 0);
      const mrp = Number(p.mrp || price);
      if (p.is_active) activeCount += 1;
      totalUnits += stock;
      inventoryValue += price * stock;
      inventoryMrpValue += mrp * stock;
      if (stock <= 0) outOfStockCount += 1;
      else if (stock <= threshold) lowStockCount += 1;
    });

    return {
      totalSkus: products.length,
      activeCount,
      totalUnits,
      inventoryValue,
      inventoryMrpValue,
      lowStockCount,
      outOfStockCount,
      alertCount: lowStockCount + outOfStockCount,
    };
  }

  function getFilteredProducts(dash) {
    const q = state.catalogQuery.trim().toLowerCase();
    const threshold = state.lowStockThreshold;
    return dash.products.filter((p) => {
      const stock = Number(p.stock || 0);
      if (state.catalogFilter === "active" && !p.is_active) return false;
      if (state.catalogFilter === "paused" && p.is_active) return false;
      if (state.catalogFilter === "low_stock" && !(stock > 0 && stock <= threshold)) return false;
      if (state.catalogFilter === "out_of_stock" && stock > 0) return false;
      if (q && !`${p.title} ${p.code} ${p.category_slug} ${p.subcategory}`.toLowerCase().includes(q)) return false;
      return true;
    });
  }

  function computeTransactionSummary(orders) {
    let nonCancelledCount = 0;
    let grossRevenue = 0;
    let paidRevenue = 0;
    let pendingRevenue = 0;
    let upiRevenue = 0;
    let codRevenue = 0;
    let cardRevenue = 0;
    let cancelledCount = 0;
    let cancelledRevenue = 0;

    orders.forEach((o) => {
      const amt = Number(o.line_total || 0);
      if (o.item_status === "Cancelled" || o.item_status === "Returned") {
        cancelledCount += 1;
        cancelledRevenue += amt;
        return;
      }
      nonCancelledCount += 1;
      grossRevenue += amt;
      if (o.payment_status === "Paid") paidRevenue += amt;
      else pendingRevenue += amt;
      if (o.payment_method === "UPI") upiRevenue += amt;
      else if (o.payment_method === "COD") codRevenue += amt;
      else cardRevenue += amt;
    });

    return {
      count: orders.length,
      nonCancelledCount,
      grossRevenue,
      paidRevenue,
      pendingRevenue,
      upiRevenue,
      codRevenue,
      cardRevenue,
      cancelledCount,
      cancelledRevenue,
    };
  }

  function getFilteredTransactions(dash) {
    const q = state.txnQuery.trim().toLowerCase();
    return dash.orders.filter((o) => {
      if (state.txnMethodFilter !== "all" && o.payment_method !== state.txnMethodFilter) return false;
      if (state.txnPayStatusFilter !== "all" && o.payment_status !== state.txnPayStatusFilter) return false;
      const dPart = isoDatePart(o.created_at);
      if (state.txnDateFrom && dPart && dPart < state.txnDateFrom) return false;
      if (state.txnDateTo && dPart && dPart > state.txnDateTo) return false;
      if (
        q &&
        !`${o.order_number} ${o.product_title} ${o.product_code} ${o.customer_name} ${o.customer_phone || ""} ${o.shipping_city}`
          .toLowerCase()
          .includes(q)
      ) {
        return false;
      }
      return true;
    });
  }

  function exportStockCsv(dash) {
    const rows = getFilteredProducts(dash);
    const threshold = state.lowStockThreshold;
    const summary = computeStockSummary(rows, threshold);
    const headers = [
      "SKU Code",
      "Product Title",
      "Category",
      "Subcategory",
      "Selling Price (INR)",
      "MRP (INR)",
      "Stock Qty",
      "Stock Alert Status",
      "Listing Status",
      "Stock Value at Selling Price (INR)",
      "Stock Value at MRP (INR)",
    ];
    const dataRows = rows.map((p) => {
      const qty = Math.max(0, Number(p.stock || 0));
      const statusLabel = qty <= 0 ? "Out of Stock" : qty <= threshold ? `Low Stock (<= ${threshold})` : "In Stock";
      return [
        p.code,
        p.title,
        p.category_slug,
        p.subcategory,
        p.price,
        p.mrp,
        qty,
        statusLabel,
        p.is_active ? "Active" : "Paused",
        Number(p.price || 0) * qty,
        Number(p.mrp || p.price || 0) * qty,
      ];
    });
    dataRows.push([
      "TOTAL",
      `${summary.totalSkus} SKUs (${summary.activeCount} Active)`,
      "",
      "",
      "",
      "",
      summary.totalUnits,
      `${summary.lowStockCount} Low / ${summary.outOfStockCount} Out`,
      "",
      summary.inventoryValue,
      summary.inventoryMrpValue,
    ]);
    downloadCsv(`tanvir-dresses-stock-report-${todayIsoDate()}.csv`, headers, dataRows);
    toast(`Downloaded Stock Report CSV (${rows.length} SKUs).`);
  }

  function printStockPdf(dash) {
    const rows = getFilteredProducts(dash);
    const threshold = state.lowStockThreshold;
    const summary = computeStockSummary(rows, threshold);
    const shop = dash.seller?.shop_name || state.user.shop_name || state.user.name;

    printHtmlDocument(`
      <div class="print-header">
        <div>
          <h1>TANVIR DRESSES — Stock &amp; Inventory Report</h1>
          <div>Seller: <strong>${esc(shop)}</strong> (${esc(dash.seller?.shop_city || state.user.shop_city || "")})</div>
        </div>
        <div class="print-meta">
          <div>Generated: ${esc(fmtDateTime(new Date().toISOString()))}</div>
          <div>Filter: ${esc(state.catalogFilter)} · Low-Stock Threshold: &le; ${threshold}</div>
        </div>
      </div>

      <div class="print-kpi-row">
        <div class="print-kpi"><span>Total SKUs</span><strong>${summary.totalSkus} (${summary.activeCount} active)</strong></div>
        <div class="print-kpi"><span>Total Stock Units</span><strong>${summary.totalUnits}</strong></div>
        <div class="print-kpi"><span>Inventory Value (Selling)</span><strong>${esc(inr(summary.inventoryValue))}</strong></div>
        <div class="print-kpi"><span>Low / Out Alerts</span><strong>${summary.lowStockCount} Low / ${summary.outOfStockCount} Out</strong></div>
      </div>

      <table class="print-table">
        <thead>
          <tr>
            <th>SKU</th><th>Product</th><th>Category</th><th>Price / MRP</th><th>Stock</th><th>Alert</th><th>Status</th><th>Stock Value</th>
          </tr>
        </thead>
        <tbody>
          ${
            rows.length
              ? rows
                  .map((p) => {
                    const qty = Math.max(0, Number(p.stock || 0));
                    const st = stockStatusMeta(qty, threshold);
                    return `
                      <tr>
                        <td>${esc(p.code)}</td>
                        <td><strong>${esc(p.title)}</strong><br/>${esc(p.subcategory)}</td>
                        <td>${esc(p.category_slug)}</td>
                        <td>${esc(inr(p.price))} / ${esc(inr(p.mrp))}</td>
                        <td>${qty}</td>
                        <td>${esc(st.label)}</td>
                        <td>${p.is_active ? "Active" : "Paused"}</td>
                        <td>${esc(inr(Number(p.price || 0) * qty))}</td>
                      </tr>`;
                  })
                  .join("")
              : `<tr><td colspan="8">No matching catalog products.</td></tr>`
          }
        </tbody>
      </table>
    `);
  }

  function exportTransactionsCsv(dash) {
    const rows = getFilteredTransactions(dash);
    const summary = computeTransactionSummary(rows);
    const headers = [
      "Order Date",
      "Order #",
      "Item Status",
      "SKU Code",
      "Product Title",
      "Size",
      "Color",
      "Qty",
      "Unit Effective Price (INR)",
      "Seller Line Total (INR)",
      "Payment Method",
      "Payment Status",
      "Customer Name",
      "Customer Phone",
      "City",
      "PIN Code",
      "Order Delivery Fee (INR)",
      "Order Packaging Fee (INR)",
      "Customer Order Total Payable (INR)",
    ];
    const dataRows = rows.map((o) => {
      const addr = formatFullAddress(o);
      return [
        fmtDateTime(o.created_at),
        o.order_number,
        o.item_status,
        o.product_code,
        o.product_title,
        o.size,
        o.color,
        o.quantity,
        o.unit_effective_price || o.unit_price || o.line_total,
        o.line_total,
        o.payment_method,
        o.payment_status,
        addr.recipient,
        addr.phone,
        o.shipping_address?.city || o.shipping_city || "",
        o.shipping_address?.pincode || "",
        o.order_delivery_fee ?? 0,
        o.order_packaging_fee ?? 0,
        o.order_total_payable ?? o.line_total,
      ];
    });
    dataRows.push([
      "SUMMARY",
      `${summary.nonCancelledCount} Active / ${summary.cancelledCount} Cancelled`,
      "",
      "",
      "",
      "",
      "",
      "",
      "Gross Revenue (Non-Cancelled)",
      summary.grossRevenue,
      `UPI: ${summary.upiRevenue} | COD: ${summary.codRevenue}`,
      `Paid: ${summary.paidRevenue} | Pending: ${summary.pendingRevenue}`,
      "",
      "",
      "",
      "",
      "",
      "",
      "",
    ]);
    downloadCsv(`tanvir-dresses-transactions-${todayIsoDate()}.csv`, headers, dataRows);
    toast(`Downloaded Transactions CSV (${rows.length} rows).`);
  }

  function printTransactionsPdf(dash) {
    const rows = getFilteredTransactions(dash);
    const summary = computeTransactionSummary(rows);
    const shop = dash.seller?.shop_name || state.user.shop_name || state.user.name;
    const rangeLabel =
      state.txnDateFrom || state.txnDateTo
        ? `${state.txnDateFrom || "Start"} to ${state.txnDateTo || "Today"}`
        : "All Dates";

    printHtmlDocument(`
      <div class="print-header">
        <div>
          <h1>TANVIR DRESSES — Transactions &amp; Payout Statement</h1>
          <div>Seller: <strong>${esc(shop)}</strong> · UPI: <code>${esc(dash.seller?.upi_id || "Not set")}</code></div>
        </div>
        <div class="print-meta">
          <div>Generated: ${esc(fmtDateTime(new Date().toISOString()))}</div>
          <div>Period: ${esc(rangeLabel)} · Method: ${esc(state.txnMethodFilter)} · Pay Status: ${esc(state.txnPayStatusFilter)}</div>
        </div>
      </div>

      <div class="print-kpi-row">
        <div class="print-kpi"><span>Gross Revenue (0% Fee)</span><strong>${esc(inr(summary.grossRevenue))}</strong></div>
        <div class="print-kpi"><span>Paid / Verified</span><strong>${esc(inr(summary.paidRevenue))}</strong></div>
        <div class="print-kpi"><span>UPI vs COD</span><strong>${esc(inr(summary.upiRevenue))} / ${esc(inr(summary.codRevenue))}</strong></div>
        <div class="print-kpi"><span>Pending / Cancelled</span><strong>${esc(inr(summary.pendingRevenue))} / ${esc(inr(summary.cancelledRevenue))}</strong></div>
      </div>

      <table class="print-table">
        <thead>
          <tr>
            <th>Date</th><th>Order #</th><th>Product &amp; Variant</th><th>Customer</th><th>Method</th><th>Pay Status</th><th>Order Status</th><th>Line Total</th>
          </tr>
        </thead>
        <tbody>
          ${
            rows.length
              ? rows
                  .map(
                    (o) => `
                      <tr>
                        <td>${esc(fmtDateTime(o.created_at))}</td>
                        <td><strong>${esc(o.order_number)}</strong></td>
                        <td>${esc(o.product_title)} (${esc(o.product_code)})<br/>${esc(o.size)} · ${esc(o.color)} × ${o.quantity}</td>
                        <td>${esc(o.customer_name)}<br/>${esc(o.shipping_city)}</td>
                        <td>${esc(o.payment_method)}</td>
                        <td>${esc(o.payment_status)}</td>
                        <td>${esc(o.item_status)}</td>
                        <td><strong>${esc(inr(o.line_total))}</strong></td>
                      </tr>`
                  )
                  .join("")
              : `<tr><td colspan="8">No transactions match these filters.</td></tr>`
          }
        </tbody>
      </table>
    `);
  }

  function printOrderShippingSlip(o) {
    const addr = formatFullAddress(o);
    const seller = state.dashboard?.seller || state.user;
    const shop = seller.shop_name || seller.name || "TANVIR DRESSES Seller";
    const codCollect =
      o.payment_method === "COD" && o.payment_status !== "Paid"
        ? `Collect on Delivery (Order Total: ${inr(o.order_total_payable || o.line_total, true)})`
        : `${o.payment_method} (${o.payment_status || "Recorded"})`;

    printHtmlDocument(`
      <div class="print-header">
        <div>
          <h1>TANVIR DRESSES — Packing &amp; Shipping Slip</h1>
          <div>Order <strong>${esc(o.order_number)}</strong> · Status: <strong>${esc(o.item_status)}</strong></div>
        </div>
        <div class="print-meta">
          <div>Order Date: ${esc(fmtDateTime(o.created_at))}</div>
          ${o.estimated_delivery ? `<div>Est. Delivery: ${esc(o.estimated_delivery)}</div>` : ""}
        </div>
      </div>

      <div class="slip-grid">
        <div class="slip-box">
          <h3>Deliver To (Buyer)</h3>
          <div><strong>${esc(addr.recipient)}</strong> (${esc(addr.addressType)})</div>
          <div>Phone: <strong>${esc(addr.phone || "N/A")}</strong></div>
          <div>${esc(addr.line1 || o.shipping_city)}</div>
          ${addr.line2 ? `<div>${esc(addr.line2)}</div>` : ""}
          <div><strong>${esc(addr.line3)}</strong></div>
        </div>

        <div class="slip-box">
          <h3>Ship From (Seller) &amp; Payment</h3>
          <div><strong>${esc(shop)}</strong></div>
          <div>${esc(seller.shop_city || "Surat, Gujarat")}</div>
          ${seller.upi_id ? `<div>Seller UPI: ${esc(seller.upi_id)}</div>` : ""}
          <div style="margin-top:6px;"><strong>Payment:</strong> ${esc(codCollect)}</div>
        </div>
      </div>

      <table class="print-table">
        <thead>
          <tr>
            <th>SKU</th><th>Item Description</th><th>Size</th><th>Color</th><th>Qty</th><th>Unit Price</th><th>Item Total</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td>${esc(o.product_code)}</td>
            <td><strong>${esc(o.product_title)}</strong></td>
            <td>${esc(o.size)}</td>
            <td>${esc(o.color)}</td>
            <td>${o.quantity}</td>
            <td>${esc(inr(o.unit_effective_price || o.unit_price || o.line_total))}</td>
            <td><strong>${esc(inr(o.line_total))}</strong></td>
          </tr>
        </tbody>
      </table>

      <div class="slip-footer">
        <div>Order Charges — Delivery: ${esc(inr(o.order_delivery_fee || 0))} · Packaging: ${esc(inr(o.order_packaging_fee || 0, true))} · Order Payable: ${esc(inr(o.order_total_payable || o.line_total, true))}</div>
        <div>Dispatched via TANVIR DRESSES</div>
      </div>
    `);
  }

  function openRefundModal(reqOrOrder) {
    const isReq = Boolean(reqOrOrder.request_type);
    const amount = Number(isReq ? reqOrOrder.refund_amount : reqOrOrder.order_total_payable || reqOrOrder.line_total || 0);
    const upi = isReq ? reqOrOrder.refund_upi_id : "";
    const qr = isReq ? reqOrOrder.refund_qr : null;
    const orderNum = reqOrOrder.order_number || "";

    openModal(
      `Send Refund — Order #${orderNum}`,
      `
      <form id="sellerRefundForm" data-req-id="${isReq ? reqOrOrder.id : ""}" data-order-item-id="${isReq ? "" : reqOrOrder.id}" class="form-grid">
        <div class="detail-box">
          <div>Customer: <strong>${esc(reqOrOrder.customer_name || "Buyer")}</strong></div>
          <div>Refund Amount: <strong style="color:var(--brand-dark); font-size:1.1rem;">${inr(amount, true)}</strong></div>
          ${upi ? `<div>Buyer Refund UPI ID: <code>${esc(upi)}</code></div>` : `<div class="muted-text" style="color:var(--amber);">Buyer did not attach a Refund UPI ID — confirm transfer method directly before marking refunded.</div>`}
        </div>

        ${
          qr
            ? `
              <div class="upi-qr-preview-box">
                <img src="${esc(qr.qr_data_uri)}" alt="Refund UPI QR" class="upi-qr-img" />
                <div><strong>Scan to Pay ${inr(qr.amount, true)}</strong> to <code>${esc(qr.upi_id)}</code></div>
                <a href="${esc(qr.upi_uri)}" class="btn btn-sm btn-outline">📲 Open UPI App to Refund</a>
              </div>`
            : ""
        }

        <div>
          <label class="field-label">UPI Transaction ID / UTR Reference (Optional)</label>
          <input type="text" class="field-input" id="refundRefInput" placeholder="e.g. UTR402918273645" maxlength="60" />
        </div>

        <div style="display:flex; gap:10px; justify-content:flex-end;">
          <button type="button" class="btn btn-secondary" data-close-modal="1">Cancel</button>
          <button type="submit" class="btn btn-primary">✔ Mark Refund Sent</button>
        </div>
      </form>
      `
    );
  }

  function openOrderDetailModal(o) {
    const addr = formatFullAddress(o);
    const nextMap = { Placed: "Packed", Packed: "Shipped", Shipped: "Delivered" };
    const nextStatus = nextMap[o.item_status];
    const payCls = statusClass(o.payment_status);
    const steps = Array.isArray(o.tracking_steps) ? o.tracking_steps : [];
    const matchingReq = (state.dashboard?.requests || []).find((r) => Number(r.order_id) === Number(o.order_id) && r.refund_status === "Initiated");

    openModal(
      `Order ${o.order_number} · Details & Shipping Slip`,
      `
      <div class="order-detail-grid">
        <div class="detail-box">
          <h4>Customer &amp; Delivery Address</h4>
          <div class="address-lines">
            <div><strong>${esc(addr.recipient)}</strong> <span class="status-pill MethodBadge">${esc(addr.addressType)}</span></div>
            <div>📞 ${addr.phone ? `<a href="tel:${esc(addr.phone)}" style="color:var(--brand); font-weight:600;">${esc(addr.phone)}</a>` : "Not provided"}</div>
            <div>${esc(addr.line1 || o.shipping_city || "Address unavailable")}</div>
            ${addr.line2 ? `<div class="muted-text">${esc(addr.line2)}</div>` : ""}
            <div><strong>${esc(addr.line3 || o.shipping_city)}</strong></div>
          </div>
        </div>

        <div class="detail-box">
          <h4>Payment &amp; Fulfillment Summary</h4>
          <div class="bill-row"><span>Order Date</span><span>${esc(fmtDateTime(o.created_at))}</span></div>
          <div class="bill-row"><span>Item Status</span><span class="status-pill ${esc(o.item_status)}">${esc(o.item_status)}</span></div>
          <div class="bill-row"><span>Payment Method</span><span><strong>${esc(o.payment_method)}</strong></span></div>
          <div class="bill-row"><span>Payment Status</span><span class="status-pill ${payCls}">${esc(o.payment_status || "Pending")}</span></div>
          ${o.estimated_delivery ? `<div class="bill-row"><span>Est. Delivery</span><span>${esc(o.estimated_delivery)}</span></div>` : ""}
        </div>
      </div>

      <div class="detail-box" style="margin-bottom:14px;">
        <h4>Ordered Item &amp; Billing Breakdown</h4>
        <div class="prod-cell" style="margin-bottom:10px;">
          <img src="${esc(o.product_image)}" alt="" />
          <div>
            <strong>${esc(o.product_title)}</strong>
            <div class="muted-text">SKU: ${esc(o.product_code)} · Size: <strong>${esc(o.size)}</strong> · Color: <strong>${esc(o.color)}</strong></div>
            <div class="muted-text">Return Policy: ${o.return_type === "defect_only" ? "Wrong / Defect Only" : "All Returns"}</div>
          </div>
        </div>
        <div class="bill-row"><span>Quantity × Unit Price</span><span>${o.quantity} × ${inr(o.unit_effective_price || o.unit_price || o.line_total)}</span></div>
        <div class="bill-row total"><span>Your Item Payout (0% Commission)</span><span>${inr(o.line_total)}</span></div>
        <div class="bill-row muted-text"><span>Customer Order Delivery Fee</span><span>${inr(o.order_delivery_fee || 0)}</span></div>
        <div class="bill-row muted-text"><span>Customer Order Packaging Fee</span><span>${inr(o.order_packaging_fee || 0, true)}</span></div>
        <div class="bill-row muted-text"><span>Total Customer Order Payable</span><span>${inr(o.order_total_payable || o.line_total, true)}</span></div>
      </div>

      ${
        steps.length
          ? `
            <div class="detail-box">
              <h4>Tracking Timeline</h4>
              <div class="tracking-list">
                ${steps
                  .map(
                    (st) => `
                      <div class="tracking-step">
                        <div><strong>${esc(st.step)}</strong> — <span class="muted-text">${esc(st.note || "")}</span></div>
                        <span class="muted-text">${esc(fmtDateTime(st.time))}</span>
                      </div>`
                  )
                  .join("")}
              </div>
            </div>`
          : ""
      }

      <div class="modal-actions-bar">
        <button type="button" class="btn btn-outline" data-print-order-item="${o.id}">🖨 Print Packing / Shipping Slip</button>
        <div style="display:flex; gap:8px; flex-wrap:wrap;">
          ${
            o.payment_status === "Refund Initiated"
              ? `<button type="button" class="btn btn-primary" data-open-refund-order="${o.id}" data-open-refund-req="${matchingReq ? matchingReq.id : ""}">💸 Send / Mark Refund</button>`
              : ""
          }
          ${
            nextStatus
              ? `<button type="button" class="btn btn-primary" data-advance-order-item="${o.id}" data-next-status="${nextStatus}">Mark ${nextStatus}</button>`
              : ""
          }
          <button type="button" class="btn btn-secondary" data-close-modal="1">Close</button>
        </div>
      </div>
      `,
      true
    );
  }

  // ---------------------------------------------------------------------------
  // Authenticated Seller Workspace
  // ---------------------------------------------------------------------------
  function renderWorkspace() {
    const dash = state.dashboard;
    const stats = dash.stats;
    const view = state.view;
    const stockSummary = computeStockSummary(dash.products, state.lowStockThreshold);
    const openAfterSales = (stats.pending_returns_count || 0) + (stats.pending_exchanges_count || 0) + (dash.requests || []).filter((r) => r.refund_status === "Initiated").length;
    const upiId = (dash.seller && dash.seller.upi_id) || state.user.upi_id || "";
    const viewMeta = {
      overview: { title: "Seller Overview", sub: "Monitor revenue, catalog stock alerts, and pending dispatches." },
      catalog: { title: "Catalog & Stock Report", sub: "Manage listings, track low-stock thresholds, and export inventory reports." },
      orders: { title: "Orders & Fulfillment", sub: "Inspect full customer addresses, print packing slips, and update dispatch stages." },
      returns: { title: "Returns, Exchanges & Refunds", sub: "Approve returns/exchanges, restore returned stock, and send buyer UPI refunds." },
      transactions: { title: "Transactions & Payouts", sub: "Track payment statuses, UPI vs COD splits, dates, and export statements." },
      payments: { title: "UPI & Payouts", sub: "Upload your Seller UPI ID to generate automatic payment QR codes for buyers." },
    }[view];

    $("supplierRoot").innerHTML = `
      <div class="studio-shell">
        <aside class="studio-sidebar">
          <div class="sidebar-brand-card">
            <img src="/static/images/tanvir-dresses-logo.png" alt="TANVIR DRESSES" class="brand-logo-img" />
            <span class="studio-badge">Seller</span>
          </div>

          <div class="shop-profile-card">
            <strong>🏪 ${esc(state.user.shop_name || state.user.name)}</strong>
            <div class="shop-profile-meta">${esc(state.user.shop_city)} · ${stats.shop_rating} ★ · ${stats.shop_followers} Followers</div>
            <div class="upi-pill-badge ${upiId ? "" : "missing"}">${upiId ? `✔ UPI: ${esc(upiId)}` : "⚠ Upload UPI ID"}</div>
          </div>

          <nav class="sidebar-nav" aria-label="Supplier Navigation">
            <button type="button" class="nav-item-btn ${view === "overview" ? "active" : ""}" data-sup-view="overview">
              <span>📊 Overview</span>
            </button>
            <button type="button" class="nav-item-btn ${view === "catalog" ? "active" : ""}" data-sup-view="catalog">
              <span>👗 Catalog &amp; Stock</span>
              <span class="nav-count ${stockSummary.alertCount > 0 ? "warn" : ""}" title="${stockSummary.alertCount} stock alerts">${stockSummary.alertCount > 0 ? `${stockSummary.alertCount} ⚠` : dash.products.length}</span>
            </button>
            <button type="button" class="nav-item-btn ${view === "orders" ? "active" : ""}" data-sup-view="orders">
              <span>📦 Orders</span>
              <span class="nav-count">${stats.pending_orders}</span>
            </button>
            <button type="button" class="nav-item-btn ${view === "returns" ? "active" : ""}" data-sup-view="returns">
              <span>🔁 Returns &amp; Refunds</span>
              <span class="nav-count ${openAfterSales > 0 ? "warn" : ""}">${openAfterSales}</span>
            </button>
            <button type="button" class="nav-item-btn ${view === "transactions" ? "active" : ""}" data-sup-view="transactions">
              <span>🧾 Transactions</span>
              <span class="nav-count">${dash.orders.length}</span>
            </button>
            <button type="button" class="nav-item-btn ${view === "payments" ? "active" : ""}" data-sup-view="payments">
              <span>💳 UPI Settings</span>
            </button>
          </nav>

          <div class="sidebar-footer">
            <a href="/" target="_blank" rel="noopener" class="sidebar-link-btn">View Live Storefront ↗</a>
            <button type="button" class="sidebar-link-btn" id="logoutSupplierBtn">Sign Out</button>
          </div>
        </aside>

        <div class="studio-main">
          <header class="studio-topbar">
            <div>
              <h2>${viewMeta.title}</h2>
              <p class="muted-text">${viewMeta.sub}</p>
            </div>
            <div style="display:flex; gap:10px; align-items:center; flex-wrap:wrap;">
              <button type="button" class="btn btn-secondary" data-sup-view="payments">${upiId ? "💳 Edit UPI ID" : "💳 Upload UPI ID"}</button>
              <button type="button" class="btn btn-primary" id="openAddProductBtn">+ Add New Product</button>
            </div>
          </header>

          <main class="studio-content">
            ${
              view === "overview"
                ? renderOverviewView(dash)
                : view === "catalog"
                ? renderCatalogView(dash)
                : view === "returns"
                ? renderReturnsView(dash)
                : view === "transactions"
                ? renderTransactionsView(dash)
                : view === "payments"
                ? renderPaymentsView(dash)
                : renderOrdersView(dash)
            }
          </main>
        </div>
      </div>
    `;
  }

  function renderPaymentsView(dash) {
    const seller = dash.seller || state.user;
    const upiId = seller.upi_id || "";
    const emailAddr = seller.email || "";
    const emailDelivery = dash.email_delivery || {};
    const emailLogs = Array.isArray(dash.email_logs) ? dash.email_logs : [];
    const preview = dash.upi_preview_qr;
    const eventLabels = {
      placed: "Order Placed",
      payment_confirmed: "UPI Confirmed",
      test: "Test Email",
    };

    return `
      <div class="overview-grid">
        <section class="panel-card">
          <div class="panel-head">
            <h3>Seller UPI &amp; Order Email Settings</h3>
          </div>
          <p class="muted-text" style="margin-bottom:14px;">
            Enter the UPI ID for online buyer QR payments and the email address where new order &amp; shipping details should be delivered automatically.
          </p>
          <form id="supplierProfileForm" class="form-grid">
            <div>
              <label class="field-label">Order Notification Email *</label>
              <input type="email" class="field-input" id="profEmail" value="${esc(emailAddr)}" placeholder="orders@yourshop.com" required />
            </div>
            <div>
              <label class="field-label">Seller UPI ID *</label>
              <input type="text" class="field-input" id="profUpiId" value="${esc(upiId)}" placeholder="e.g. yourshop@okicici or 9876543210@ybl" />
            </div>
            <div class="form-grid-2">
              <div>
                <label class="field-label">Shop Display Name (shown in UPI app)</label>
                <input type="text" class="field-input" id="profShopName" value="${esc(seller.shop_name || seller.name)}" required />
              </div>
              <div>
                <label class="field-label">City &amp; State</label>
                <input type="text" class="field-input" id="profShopCity" value="${esc(seller.shop_city || "Surat, Gujarat")}" required />
              </div>
            </div>
            <div style="display:flex; gap:10px; flex-wrap:wrap;">
              <button type="submit" class="btn btn-primary">Save Settings &amp; Update QR Preview</button>
              <button type="button" class="btn btn-outline" id="sendTestEmailBtn">📧 Send Test Order Email</button>
            </div>
          </form>

          <div class="detail-box" style="margin-top:16px;">
            <h4>Automatic Order Email Status</h4>
            ${
              emailDelivery.configured
                ? `<div style="font-size:0.88rem;"><span class="status-pill Paid">Active (${esc(emailDelivery.provider)})</span> New orders will be emailed to <strong>${esc(emailAddr)}</strong>.</div>`
                : `<div style="font-size:0.88rem;"><span class="status-pill PendingUPI">Env Setup Required</span> Add <code>SMTP_USER</code> + <code>SMTP_PASS</code> (Gmail App Password) or <code>RESEND_API_KEY</code> in your <code>.env</code> / Vercel Environment Variables so order emails deliver to <strong>${esc(emailAddr)}</strong>.</div>`
            }
          </div>
        </section>

        <section class="panel-card">
          <div class="panel-head">
            <h3>₹200 Checkout QR Preview</h3>
          </div>
          <div class="upi-qr-preview-box">
            ${
              preview
                ? `
                  <img src="${esc(preview.qr_data_uri)}" alt="₹200 UPI QR Preview" class="upi-qr-img" />
                  <div><strong>Pay ${inr(preview.amount)}</strong> to <code>${esc(preview.upi_id)}</code></div>
                  <div class="muted-text" style="font-size:0.84rem;">Attached URI encodes your UPI ID and amount automatically for GPay, PhonePe, Paytm, and BHIM.</div>
                `
                : `
                  <div style="font-size:2rem;">📲</div>
                  <strong>No UPI ID Uploaded Yet</strong>
                  <div class="muted-text" style="font-size:0.86rem;">Save your UPI ID on the left to generate your scannable ₹200 payment QR preview.</div>
                `
            }
          </div>
        </section>
      </div>

      <section class="panel-card">
        <div class="panel-head">
          <h3>Order Email Delivery Logs</h3>
          <span class="muted-text" style="font-size:0.84rem;">Stored in database (latest ${emailLogs.length})</span>
        </div>
        <div class="data-table-wrap">
          <table class="data-table">
            <thead>
              <tr><th>Date &amp; Time</th><th>Order / Event</th><th>Recipient Email</th><th>Subject</th><th>Provider</th><th>Delivery Status</th></tr>
            </thead>
            <tbody>
              ${
                emailLogs.length
                  ? emailLogs
                      .map((lg) => {
                        const stCls = statusClass(lg.status);
                        return `
                          <tr>
                            <td>${esc(fmtDateTime(lg.created_at))}</td>
                            <td>
                              <strong>${esc(lg.order_number || "—")}</strong>
                              <div class="muted-text" style="font-size:0.78rem;">${esc(eventLabels[lg.event_type] || lg.event_type)}</div>
                            </td>
                            <td>${esc(lg.recipient_email || "—")}</td>
                            <td style="max-width:260px;">${esc(lg.subject || "—")}</td>
                            <td><code>${esc(lg.provider || "unconfigured")}</code></td>
                            <td>
                              <span class="status-pill ${stCls}">${esc(lg.status)}</span>
                              ${lg.error_message ? `<div class="muted-text" style="font-size:0.76rem; margin-top:3px;">${esc(lg.error_message)}</div>` : ""}
                            </td>
                          </tr>`;
                      })
                      .join("")
                  : `<tr><td colspan="6" style="text-align:center; padding:22px;" class="muted-text">No order email logs recorded yet. Place an order or click "Send Test Order Email".</td></tr>`
              }
            </tbody>
          </table>
        </div>
      </section>
    `;
  }

  function renderOverviewView(dash) {
    const s = dash.stats;
    const pendingOrders = dash.orders.filter((o) => ["Placed", "Packed", "Shipped"].includes(o.item_status));
    const stockSummary = computeStockSummary(dash.products, state.lowStockThreshold);
    const txnSummary = computeTransactionSummary(dash.orders);
    const nextMap = { Placed: "Packed", Packed: "Shipped", Shipped: "Delivered" };

    return `
      <div class="kpi-grid">
        <div class="kpi-card">
          <span>Total Revenue (0% Fee)</span>
          <strong>${inr(s.total_revenue)}</strong>
          <div class="muted-text" style="font-size:0.78rem; margin-top:4px;">UPI: ${inr(txnSummary.upiRevenue)} · COD: ${inr(txnSummary.codRevenue)}</div>
        </div>
        <div class="kpi-card">
          <span>Inventory Valuation</span>
          <strong>${inr(stockSummary.inventoryValue)}</strong>
          <div class="muted-text" style="font-size:0.78rem; margin-top:4px;">${stockSummary.totalUnits} units · ${s.active_listings} active SKUs</div>
        </div>
        <div class="kpi-card">
          <span>Pending Fulfillment</span>
          <strong>${s.pending_orders}</strong>
          <div class="muted-text" style="font-size:0.78rem; margin-top:4px;">Paid: ${inr(txnSummary.paidRevenue)} · Pending: ${inr(txnSummary.pendingRevenue)}</div>
        </div>
        <div class="kpi-card">
          <span>Shop Rating &amp; Followers</span>
          <strong>${s.shop_rating} ★ · ${s.shop_followers}</strong>
        </div>
      </div>

      <div class="overview-grid">
        <section class="panel-card">
          <div class="panel-head">
            <h3>Orders Needing Dispatch</h3>
            <button type="button" class="btn-link" data-sup-view="orders">View All (${dash.orders.length}) →</button>
          </div>
          <div class="mini-list">
            ${
              pendingOrders.length
                ? pendingOrders
                    .slice(0, 5)
                    .map((o) => {
                      const nextStatus = nextMap[o.item_status];
                      return `
                        <div class="mini-row">
                          <div>
                            <strong>${esc(o.order_number)} · ${esc(o.product_title)}</strong>
                            <div class="muted-text">${esc(o.customer_name)} (${esc(o.shipping_city)}) · ${esc(o.size)} / ${esc(o.color)} · ${o.quantity} × ${inr(o.line_total)}</div>
                            <div class="muted-text" style="font-size:0.78rem;">${esc(fmtDateTime(o.created_at))} · ${esc(o.payment_method)} (${esc(o.payment_status || "Pending")})</div>
                          </div>
                          <div style="display:flex; align-items:center; gap:6px; flex-shrink:0; flex-wrap:wrap;">
                            <button type="button" class="btn btn-sm btn-secondary" data-view-order-item="${o.id}">Details</button>
                            ${
                              nextStatus
                                ? `<button type="button" class="btn btn-sm btn-primary" data-advance-order-item="${o.id}" data-next-status="${nextStatus}">Mark ${nextStatus}</button>`
                                : ""
                            }
                          </div>
                        </div>`;
                    })
                    .join("")
                : `<p class="muted-text" style="margin:8px 0;">All orders have been delivered or fulfilled.</p>`
            }
          </div>
        </section>

        <section class="panel-card">
          <div class="panel-head">
            <h3>Catalog Health</h3>
            <button type="button" class="btn-link" data-sup-view="catalog">Stock Report →</button>
          </div>
          ${
            stockSummary.alertCount > 0
              ? `
                <div class="stock-alert-banner">
                  <span><strong>⚠ Stock Alert:</strong> ${stockSummary.outOfStockCount} out of stock, ${stockSummary.lowStockCount} low stock (&le; ${state.lowStockThreshold} units)</span>
                  <button type="button" class="btn btn-sm btn-outline" data-jump-low-stock="1">Review Alerts →</button>
                </div>`
              : ""
          }
          <div class="mini-list">
            ${
              dash.products.length
                ? dash.products
                    .slice(0, 5)
                    .map((p) => {
                      const st = stockStatusMeta(p.stock);
                      return `
                        <div class="mini-row">
                          <div class="prod-cell">
                            <img src="${esc(p.images[0])}" alt="" />
                            <div>
                              <strong style="font-size:0.88rem;">${esc(p.title)}</strong>
                              <div class="muted-text">${esc(p.code)} · <span class="status-pill ${st.css}">${esc(st.label)}</span> · ${inr(p.price)}${p.images && p.images.length > 1 ? ` · 📷 ${p.images.length}` : ""}</div>
                            </div>
                          </div>
                          <button type="button" class="btn btn-sm btn-secondary" data-edit-sup-prod="${p.id}">Edit</button>
                        </div>`;
                    })
                    .join("")
                : `<p class="muted-text">No listings yet. Click "+ Add New Product" to publish your first item.</p>`
            }
          </div>
        </section>
      </div>
    `;
  }

  function renderCatalogView(dash) {
    const threshold = state.lowStockThreshold;
    const allSummary = computeStockSummary(dash.products, threshold);
    const filtered = getFilteredProducts(dash);
    const filteredSummary = computeStockSummary(filtered, threshold);

    return `
      <div class="summary-strip">
        <div class="summary-card">
          <span>Total Stock Units</span>
          <strong>${filteredSummary.totalUnits} units</strong>
          <small>${filteredSummary.totalSkus} SKUs shown (${filteredSummary.activeCount} active)</small>
        </div>
        <div class="summary-card">
          <span>Inventory Value (Selling)</span>
          <strong>${inr(filteredSummary.inventoryValue)}</strong>
          <small>MRP Value: ${inr(filteredSummary.inventoryMrpValue)}</small>
        </div>
        <div class="summary-card ${allSummary.lowStockCount > 0 ? "warn" : ""}">
          <span>Low Stock Alerts (&le; ${threshold})</span>
          <strong>${allSummary.lowStockCount} SKUs</strong>
          <small>Adjust threshold on the right</small>
        </div>
        <div class="summary-card ${allSummary.outOfStockCount > 0 ? "danger" : ""}">
          <span>Out of Stock (0 Qty)</span>
          <strong>${allSummary.outOfStockCount} SKUs</strong>
          <small>Restock to stay visible to buyers</small>
        </div>
      </div>

      <div class="toolbar-row">
        <div class="filter-pills">
          <button type="button" class="chip-btn ${state.catalogFilter === "all" ? "active" : ""}" data-cat-filter="all">All (${allSummary.totalSkus})</button>
          <button type="button" class="chip-btn ${state.catalogFilter === "active" ? "active" : ""}" data-cat-filter="active">Active (${allSummary.activeCount})</button>
          <button type="button" class="chip-btn ${state.catalogFilter === "paused" ? "active" : ""}" data-cat-filter="paused">Paused</button>
          <button type="button" class="chip-btn ${state.catalogFilter === "low_stock" ? "active" : ""}" data-cat-filter="low_stock">Low Stock (${allSummary.lowStockCount})</button>
          <button type="button" class="chip-btn ${state.catalogFilter === "out_of_stock" ? "active" : ""}" data-cat-filter="out_of_stock">Out of Stock (${allSummary.outOfStockCount})</button>
        </div>

        <div class="toolbar-actions">
          <label class="threshold-control" title="Low-stock alert threshold">
            Low Alert &le;
            <input type="number" id="lowStockThresholdInput" class="threshold-input" min="0" max="1000" value="${threshold}" />
          </label>
          <div class="search-box">
            <input type="search" id="supCatalogSearch" class="field-input" value="${esc(state.catalogQuery)}" placeholder="Search SKU, title, or category..." />
          </div>
          <button type="button" class="btn btn-sm btn-outline" id="exportStockCsvBtn">⬇ Stock CSV</button>
          <button type="button" class="btn btn-sm btn-secondary" id="printStockPdfBtn">🖨 Print / PDF</button>
        </div>
      </div>

      <div class="data-table-wrap">
        <table class="data-table">
          <thead>
            <tr><th>Product</th><th>Category</th><th>Price / MRP</th><th>Stock &amp; Alert</th><th>Stock Value</th><th>Status</th><th>Actions</th></tr>
          </thead>
          <tbody>
            ${
              filtered.length
                ? filtered
                    .map((p) => {
                      const qty = Math.max(0, Number(p.stock || 0));
                      const st = stockStatusMeta(qty, threshold);
                      return `
                        <tr>
                          <td>
                            <div class="prod-cell">
                              <img src="${esc(p.images[0])}" alt="" />
                              <div>
                                <strong>${esc(p.title)}</strong>
                                <div class="muted-text">${esc(p.code)} · ${esc(p.subcategory)}${p.images && p.images.length > 1 ? ` · <span class="photo-count-pill">📷 ${p.images.length} photos</span>` : ""}</div>
                              </div>
                            </div>
                          </td>
                          <td>${esc(p.category_slug)}</td>
                          <td><strong>${inr(p.price)}</strong><span class="price-mrp">${inr(p.mrp)}</span></td>
                          <td>
                            <strong>${qty}</strong>
                            <div><span class="status-pill ${st.css}">${esc(st.label)}</span></div>
                          </td>
                          <td><strong>${inr(Number(p.price || 0) * qty)}</strong></td>
                          <td><span class="status-pill ${p.is_active ? "Active" : "Paused"}">${p.is_active ? "Active" : "Paused"}</span></td>
                          <td>
                            <div style="display:flex; gap:6px;">
                              <button type="button" class="btn btn-sm btn-secondary" data-edit-sup-prod="${p.id}">Edit</button>
                              <button type="button" class="btn btn-sm btn-danger-outline" data-del-sup-prod="${p.id}">Delete</button>
                            </div>
                          </td>
                        </tr>`;
                    })
                    .join("")
                : `<tr><td colspan="7" style="text-align:center; padding:28px;" class="muted-text">No products match this filter.</td></tr>`
            }
          </tbody>
        </table>
      </div>
    `;
  }

  function renderOrdersView(dash) {
    const filtered = dash.orders.filter((o) => state.orderFilter === "all" || o.item_status === state.orderFilter);
    const nextMap = { Placed: "Packed", Packed: "Shipped", Shipped: "Delivered" };
    const statuses = [
      "all",
      "Placed",
      "Packed",
      "Shipped",
      "Delivered",
      "Cancelled",
      "Return Requested",
      "Exchange Requested",
      "Returned",
      "Exchanged",
    ];

    return `
      <div class="filter-pills">
        ${statuses
          .map(
            (st) => `<button type="button" class="chip-btn ${state.orderFilter === st ? "active" : ""}" data-ord-filter="${st}">${st === "all" ? `All Orders (${dash.orders.length})` : st}</button>`
          )
          .join("")}
      </div>

      <div class="data-table-wrap">
        <table class="data-table">
          <thead>
            <tr><th>Order # &amp; Date</th><th>Product &amp; Variant</th><th>Customer &amp; Location</th><th>Payment</th><th>Qty &amp; Amount</th><th>Status</th><th>Actions</th></tr>
          </thead>
          <tbody>
            ${
              filtered.length
                ? filtered
                    .map((o) => {
                      const nextStatus = nextMap[o.item_status];
                      const addr = formatFullAddress(o);
                      const payCls = statusClass(o.payment_status);
                      const stCls = statusClass(o.item_status);
                      return `
                        <tr>
                          <td>
                            <strong>${esc(o.order_number)}</strong>
                            <div class="muted-text" style="font-size:0.78rem;">${esc(fmtDateTime(o.created_at))}</div>
                          </td>
                          <td>
                            <div class="prod-cell">
                              <img src="${esc(o.product_image)}" alt="" />
                              <div>
                                <strong>${esc(o.product_title)}</strong>
                                <div class="muted-text">${esc(o.product_code)} · Size: <strong>${esc(o.size)}</strong> · Color: <strong>${esc(o.color)}</strong></div>
                              </div>
                            </div>
                          </td>
                          <td>
                            <strong>${esc(addr.recipient)}</strong>
                            ${addr.phone ? `<div class="muted-text" style="font-size:0.8rem;">📞 ${esc(addr.phone)}</div>` : ""}
                            <div class="muted-text" style="font-size:0.8rem;">${esc(addr.line3 || o.shipping_city)}</div>
                          </td>
                          <td>
                            <div><span class="status-pill MethodBadge">${esc(o.payment_method)}</span></div>
                            <div style="margin-top:4px;"><span class="status-pill ${payCls}">${esc(o.payment_status || "Pending")}</span></div>
                          </td>
                          <td>
                            <div>${o.quantity} × ${inr(o.unit_effective_price || o.unit_price || o.line_total)}</div>
                            <strong>${inr(o.line_total)}</strong>
                          </td>
                          <td><span class="status-pill ${stCls}">${esc(o.item_status)}</span></td>
                          <td>
                            <div style="display:flex; gap:6px; flex-wrap:wrap;">
                              <button type="button" class="btn btn-sm btn-secondary" data-view-order-item="${o.id}">Details / Slip</button>
                              ${
                                nextStatus
                                  ? `<button type="button" class="btn btn-sm btn-primary" data-advance-order-item="${o.id}" data-next-status="${nextStatus}">Mark ${nextStatus}</button>`
                                  : ""
                              }
                            </div>
                          </td>
                        </tr>`;
                    })
                    .join("")
                : `<tr><td colspan="7" style="text-align:center; padding:28px;" class="muted-text">No orders in this status.</td></tr>`
            }
          </tbody>
        </table>
      </div>
    `;
  }

  function renderReturnsView(dash) {
    const reqs = Array.isArray(dash.requests) ? dash.requests : [];
    const s = dash.stats || {};
    const filtered = reqs.filter((r) => {
      if (state.returnsFilter === "return") return r.request_type === "return";
      if (state.returnsFilter === "exchange") return r.request_type === "exchange";
      if (state.returnsFilter === "cancel") return r.request_type === "cancel";
      if (state.returnsFilter === "refund_due") return r.refund_status === "Initiated";
      return true;
    });
    const typeLabel = { cancel: "Cancelled", return: "Return", exchange: "Exchange" };

    return `
      <div class="summary-strip">
        <div class="summary-card ${(s.pending_returns_count || 0) > 0 ? "warn" : ""}">
          <span>Open Return Requests</span>
          <strong>${s.pending_returns_count || 0}</strong>
          <small>Approve, receive item, &amp; refund</small>
        </div>
        <div class="summary-card ${(s.pending_exchanges_count || 0) > 0 ? "warn" : ""}">
          <span>Open Exchange Requests</span>
          <strong>${s.pending_exchanges_count || 0}</strong>
          <small>Confirm &amp; ship new size/color</small>
        </div>
        <div class="summary-card ${(s.pending_refund_amount || 0) > 0 ? "danger" : ""}">
          <span>Pending Buyer Refunds</span>
          <strong>${inr(s.pending_refund_amount || 0, true)}</strong>
          <small>Transfer to buyer Refund UPI ID</small>
        </div>
        <div class="summary-card">
          <span>Completed Refunds</span>
          <strong>${inr(s.refunded_revenue || 0, true)}</strong>
          <small>Total settled to buyers</small>
        </div>
      </div>

      <div class="filter-pills">
        <button type="button" class="chip-btn ${state.returnsFilter === "all" ? "active" : ""}" data-ret-filter="all">All Requests (${reqs.length})</button>
        <button type="button" class="chip-btn ${state.returnsFilter === "return" ? "active" : ""}" data-ret-filter="return">Returns</button>
        <button type="button" class="chip-btn ${state.returnsFilter === "exchange" ? "active" : ""}" data-ret-filter="exchange">Exchanges</button>
        <button type="button" class="chip-btn ${state.returnsFilter === "cancel" ? "active" : ""}" data-ret-filter="cancel">Cancellations</button>
        <button type="button" class="chip-btn ${state.returnsFilter === "refund_due" ? "active" : ""}" data-ret-filter="refund_due">Pending Refund</button>
      </div>

      <div class="data-table-wrap">
        <table class="data-table">
          <thead>
            <tr><th>Date &amp; Order #</th><th>Type</th><th>Product &amp; Details</th><th>Customer</th><th>Refund &amp; UPI</th><th>Status</th><th>Seller Action</th></tr>
          </thead>
          <tbody>
            ${
              filtered.length
                ? filtered
                    .map((r) => {
                      const stCls = statusClass(r.status);
                      const refCls = statusClass(r.refund_status);
                      let actions = "";
                      if (r.request_type === "return" && r.status === "Requested") {
                        actions += `<button type="button" class="btn btn-sm btn-primary" data-req-action="approve" data-req-id="${r.id}">Approve</button>`;
                        actions += `<button type="button" class="btn btn-sm btn-danger-outline" data-req-action="reject" data-req-id="${r.id}">Reject</button>`;
                      } else if (r.request_type === "return" && r.status === "Approved") {
                        actions += `<button type="button" class="btn btn-sm btn-secondary" data-req-action="complete" data-req-id="${r.id}">Mark Picked Up</button>`;
                      } else if (r.request_type === "exchange" && r.status === "Requested") {
                        actions += `<button type="button" class="btn btn-sm btn-primary" data-req-action="approve" data-req-id="${r.id}">Approve</button>`;
                        actions += `<button type="button" class="btn btn-sm btn-danger-outline" data-req-action="reject" data-req-id="${r.id}">Reject</button>`;
                      } else if (r.request_type === "exchange" && r.status === "Approved") {
                        actions += `<button type="button" class="btn btn-sm btn-primary" data-req-action="complete" data-req-id="${r.id}">Mark Exchanged</button>`;
                      }
                      if (r.refund_status === "Initiated") {
                        actions += `<button type="button" class="btn btn-sm btn-outline" data-open-refund-req="${r.id}">💸 Refund QR / Mark Paid</button>`;
                      }

                      const variantInfo =
                        r.request_type === "exchange"
                          ? `<div><strong>${esc(r.current_size)}/${esc(r.current_color)} → ${esc(r.exchange_size)}/${esc(r.exchange_color)}</strong></div>`
                          : "";
                      return `
                        <tr>
                          <td>
                            <strong>${esc(r.order_number)}</strong>
                            <div class="muted-text" style="font-size:0.78rem;">${esc(fmtDateTime(r.created_at))}</div>
                          </td>
                          <td><span class="status-pill MethodBadge">${esc(typeLabel[r.request_type] || r.request_type)}</span></td>
                          <td>
                            <strong>${esc(r.product_title)}</strong>
                            ${variantInfo}
                            <div class="muted-text" style="font-size:0.8rem;">${esc(r.reason)}${r.notes ? ` — ${esc(r.notes)}` : ""}</div>
                          </td>
                          <td>
                            <div>${esc(r.customer_name)}</div>
                            <div class="muted-text" style="font-size:0.78rem;">${esc(r.customer_phone || r.shipping_city)}</div>
                          </td>
                          <td>
                            ${
                              r.refund_amount > 0
                                ? `<strong>${inr(r.refund_amount, true)}</strong>
                                   <div style="margin-top:3px;"><span class="status-pill ${refCls}">${esc(r.refund_status)}</span></div>
                                   ${r.refund_upi_id ? `<div class="muted-text" style="font-size:0.76rem;"><code>${esc(r.refund_upi_id)}</code></div>` : ""}
                                   ${r.refund_reference ? `<div class="muted-text" style="font-size:0.76rem;">Ref: ${esc(r.refund_reference)}</div>` : ""}`
                                : `<span class="muted-text">${esc(r.refund_status === "Not Required" ? "Unpaid (₹0)" : "—")}</span>`
                            }
                          </td>
                          <td><span class="status-pill ${stCls}">${esc(r.status)}</span></td>
                          <td>
                            <div style="display:flex; gap:6px; flex-wrap:wrap;">${actions || `<span class="muted-text">—</span>`}</div>
                          </td>
                        </tr>`;
                    })
                    .join("")
                : `<tr><td colspan="7" style="text-align:center; padding:28px;" class="muted-text">No return, exchange, or refund requests yet.</td></tr>`
            }
          </tbody>
        </table>
      </div>
    `;
  }

  function renderTransactionsView(dash) {
    const filtered = getFilteredTransactions(dash);
    const summary = computeTransactionSummary(filtered);

    return `
      <div class="summary-strip">
        <div class="summary-card">
          <span>Filtered Gross Revenue</span>
          <strong>${inr(summary.grossRevenue)}</strong>
          <small>${summary.nonCancelledCount} non-cancelled items (0% fee)</small>
        </div>
        <div class="summary-card">
          <span>Paid vs Pending</span>
          <strong>${inr(summary.paidRevenue)}</strong>
          <small>Pending Collection: ${inr(summary.pendingRevenue)}</small>
        </div>
        <div class="summary-card">
          <span>UPI vs COD Split</span>
          <strong>UPI: ${inr(summary.upiRevenue)}</strong>
          <small>COD: ${inr(summary.codRevenue)}${summary.cardRevenue ? ` · Card: ${inr(summary.cardRevenue)}` : ""}</small>
        </div>
        <div class="summary-card ${summary.cancelledCount > 0 ? "danger" : ""}">
          <span>Cancelled / Voided</span>
          <strong>${inr(summary.cancelledRevenue)}</strong>
          <small>${summary.cancelledCount} cancelled items</small>
        </div>
      </div>

      <div class="toolbar-row">
        <div class="date-filter-row">
          <label class="muted-text" style="font-size:0.82rem;">From <input type="date" id="txnDateFrom" class="compact-input" value="${esc(state.txnDateFrom)}" /></label>
          <label class="muted-text" style="font-size:0.82rem;">To <input type="date" id="txnDateTo" class="compact-input" value="${esc(state.txnDateTo)}" /></label>
          <select id="txnMethodFilter" class="compact-input">
            <option value="all" ${state.txnMethodFilter === "all" ? "selected" : ""}>All Methods</option>
            <option value="UPI" ${state.txnMethodFilter === "UPI" ? "selected" : ""}>UPI</option>
            <option value="COD" ${state.txnMethodFilter === "COD" ? "selected" : ""}>COD</option>
            <option value="CARD" ${state.txnMethodFilter === "CARD" ? "selected" : ""}>CARD</option>
          </select>
          <select id="txnPayStatusFilter" class="compact-input">
            <option value="all" ${state.txnPayStatusFilter === "all" ? "selected" : ""}>All Pay Status</option>
            <option value="Paid" ${state.txnPayStatusFilter === "Paid" ? "selected" : ""}>Paid</option>
            <option value="Pending UPI" ${state.txnPayStatusFilter === "Pending UPI" ? "selected" : ""}>Pending UPI</option>
            <option value="Pending COD" ${state.txnPayStatusFilter === "Pending COD" ? "selected" : ""}>Pending COD</option>
            <option value="Refund Initiated" ${state.txnPayStatusFilter === "Refund Initiated" ? "selected" : ""}>Refund Initiated</option>
            <option value="Refunded" ${state.txnPayStatusFilter === "Refunded" ? "selected" : ""}>Refunded</option>
          </select>
          ${
            state.txnDateFrom || state.txnDateTo || state.txnMethodFilter !== "all" || state.txnPayStatusFilter !== "all" || state.txnQuery
              ? `<button type="button" class="btn btn-sm btn-secondary" id="clearTxnFiltersBtn">Clear</button>`
              : ""
          }
        </div>

        <div class="toolbar-actions">
          <div class="search-box">
            <input type="search" id="txnSearch" class="field-input" value="${esc(state.txnQuery)}" placeholder="Search Order #, buyer, SKU..." />
          </div>
          <button type="button" class="btn btn-sm btn-outline" id="exportTxnCsvBtn">⬇ Transactions CSV</button>
          <button type="button" class="btn btn-sm btn-secondary" id="printTxnPdfBtn">🖨 Print / PDF</button>
        </div>
      </div>

      <div class="data-table-wrap">
        <table class="data-table">
          <thead>
            <tr><th>Date &amp; Time</th><th>Order #</th><th>Product &amp; Variant</th><th>Customer</th><th>Payment</th><th>Seller Payout</th><th>Order Status</th><th>Action</th></tr>
          </thead>
          <tbody>
            ${
              filtered.length
                ? filtered
                    .map((o) => {
                      const payCls = statusClass(o.payment_status);
                      return `
                        <tr>
                          <td>${esc(fmtDateTime(o.created_at))}</td>
                          <td><button type="button" class="btn-link" data-view-order-item="${o.id}"><strong>${esc(o.order_number)}</strong></button></td>
                          <td>
                            <strong>${esc(o.product_title)}</strong>
                            <div class="muted-text">${esc(o.product_code)} · ${esc(o.size)} · ${esc(o.color)} × ${o.quantity}</div>
                          </td>
                          <td>
                            <div>${esc(o.customer_name)}</div>
                            <div class="muted-text">${esc(o.shipping_city)}</div>
                          </td>
                          <td>
                            <span class="status-pill MethodBadge">${esc(o.payment_method)}</span>
                            <div style="margin-top:4px;"><span class="status-pill ${payCls}">${esc(o.payment_status || "Pending")}</span></div>
                          </td>
                          <td>
                            <strong>${inr(o.line_total)}</strong>
                            <div class="muted-text" style="font-size:0.78rem;">Order Payable: ${inr(o.order_total_payable || o.line_total, true)}</div>
                          </td>
                          <td><span class="status-pill ${esc(o.item_status)}">${esc(o.item_status)}</span></td>
                          <td><button type="button" class="btn btn-sm btn-secondary" data-view-order-item="${o.id}">Details</button></td>
                        </tr>`;
                    })
                    .join("")
                : `<tr><td colspan="8" style="text-align:center; padding:28px;" class="muted-text">No transactions match these filters.</td></tr>`
            }
          </tbody>
        </table>
      </div>
    `;
  }

  // ---------------------------------------------------------------------------
  // Product Modals
  // ---------------------------------------------------------------------------
  function getCategorySubcategories(categorySlug, includeValue = "") {
    const cat = state.categories.find((c) => c.slug === categorySlug);
    const list = Array.isArray(cat?.subcategories) && cat.subcategories.length ? [...cat.subcategories] : ["General"];
    if (includeValue && !list.includes(includeValue)) {
      list.unshift(includeValue);
    }
    return list;
  }

  function renderSubcategoryOptions(categorySlug, selectedSubcategory = "") {
    const subs = getCategorySubcategories(categorySlug, selectedSubcategory);
    const active = selectedSubcategory && subs.includes(selectedSubcategory) ? selectedSubcategory : subs[0];
    return subs
      .map((s) => `<option value="${esc(s)}" ${s === active ? "selected" : ""}>${esc(s)}</option>`)
      .join("");
  }

  function initDraftImages(prefix, rawImages) {
    const arr = Array.isArray(rawImages)
      ? rawImages
      : rawImages
        ? [String(rawImages)]
        : [];
    const cleaned = [];
    arr.forEach((u) => {
      const s = String(u || "").trim();
      if (s && s !== DEFAULT_PRODUCT_PLACEHOLDER && !cleaned.includes(s)) {
        cleaned.push(s);
      }
    });
    state.productDraftImages[prefix] = cleaned.slice(0, MAX_PRODUCT_IMAGES);
    return state.productDraftImages[prefix];
  }

  function addDraftImageUrl(prefix, url) {
    const list = state.productDraftImages[prefix] || (state.productDraftImages[prefix] = []);
    const s = String(url || "").trim();
    if (!s || s === DEFAULT_PRODUCT_PLACEHOLDER) return false;
    if (list.includes(s)) return false;
    if (list.length >= MAX_PRODUCT_IMAGES) return false;
    list.push(s);
    return true;
  }

  function refreshDraftImagesGrid(prefix) {
    const grid = $(`${prefix}ImagesGrid`);
    const countBadge = $(`${prefix}PhotoCount`);
    const list = state.productDraftImages[prefix] || [];
    if (countBadge) {
      countBadge.textContent = `${list.length}/${MAX_PRODUCT_IMAGES} added`;
    }
    if (!grid) return;
    if (!list.length) {
      grid.innerHTML = `
        <div class="multi-photo-empty">
          <img src="${esc(DEFAULT_PRODUCT_PLACEHOLDER)}" alt="Default preview" />
          <div>
            <strong>No photos uploaded yet</strong>
            <div class="muted-text" style="font-size:0.78rem;">Select up to ${MAX_PRODUCT_IMAGES} photos above (select multiple at once, or add more anytime).</div>
          </div>
        </div>
      `;
      return;
    }
    grid.innerHTML = list
      .map(
        (url, idx) => `
          <div class="multi-photo-card ${idx === 0 ? "is-cover" : ""}">
            <img src="${esc(url)}" alt="Product photo ${idx + 1}" />
            <span class="multi-photo-badge">${idx === 0 ? "Cover #1" : `#${idx + 1}`}</span>
            <div class="multi-photo-actions">
              ${
                idx > 0
                  ? `<button type="button" class="photo-mini-btn" data-set-cover-img="${prefix}" data-img-idx="${idx}" title="Make Cover Photo">★ Cover</button>`
                  : `<span class="photo-cover-tag">Main</span>`
              }
              <button type="button" class="photo-mini-btn danger" data-remove-draft-img="${prefix}" data-img-idx="${idx}" title="Remove photo">✕</button>
            </div>
          </div>
        `
      )
      .join("");
  }

  function addImageUrlsFromInput(prefix) {
    const input = $(`${prefix}ImageUrlInput`);
    if (!input) return 0;
    const raw = input.value.trim();
    if (!raw) return 0;
    const parts = raw
      .split(/[\n,]+/)
      .map((s) => s.trim())
      .filter(Boolean);
    let added = 0;
    parts.forEach((u) => {
      if (addDraftImageUrl(prefix, u)) added += 1;
    });
    input.value = "";
    refreshDraftImagesGrid(prefix);
    if (added > 0) {
      const total = (state.productDraftImages[prefix] || []).length;
      const statusEl = $(`${prefix}UploadStatus`);
      if (statusEl) {
        statusEl.style.color = "var(--green)";
        statusEl.textContent = `✔ ${total} photo(s) ready to save (Photo #1 is Cover).`;
      }
      toast(`Added ${added} photo URL(s)!`);
    } else if ((state.productDraftImages[prefix] || []).length >= MAX_PRODUCT_IMAGES) {
      toast(`Maximum ${MAX_PRODUCT_IMAGES} photos allowed per product.`, "error");
    }
    return added;
  }

  function renderImageUploadField(prefix, initialImages = []) {
    const list = initDraftImages(prefix, initialImages);
    return `
      <div class="multi-upload-box">
        <div class="multi-upload-head">
          <label class="field-label" style="margin-bottom:0;">Product Photos (up to ${MAX_PRODUCT_IMAGES})</label>
          <span id="${prefix}PhotoCount" class="photo-count-pill">${list.length}/${MAX_PRODUCT_IMAGES} added</span>
        </div>
        <div id="${prefix}ImagesGrid" class="multi-upload-grid"></div>
        <div class="multi-upload-controls">
          <input type="file" id="${prefix}ImageFile" accept=".png,.jpg,.jpeg,.webp,.svg,image/*" multiple />
          <div class="multi-url-row">
            <input type="text" class="field-input" id="${prefix}ImageUrlInput" placeholder="Or paste image URL(s) and click + Add URL" />
            <button type="button" class="btn btn-sm btn-secondary" data-add-img-url="${prefix}">+ Add URL</button>
          </div>
          <div id="${prefix}UploadStatus" class="muted-text" style="font-size:0.78rem;">
            ${list.length ? `✔ ${list.length} photo(s) loaded. Add more or reorder Cover #1.` : "Select 1 or multiple photos (auto-compressed for fast upload)."}
          </div>
        </div>
      </div>
    `;
  }

  function readFileAsDataUrl(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ""));
      reader.onerror = () => reject(new Error("Could not read selected image file."));
      reader.readAsDataURL(file);
    });
  }

  async function compressAndReadDataUrl(file) {
    const rawUrl = await readFileAsDataUrl(file);
    const lowerName = (file.name || "").toLowerCase();
    if (lowerName.endsWith(".svg") || file.size <= 1.2 * 1024 * 1024) {
      return { filename: file.name, dataUrl: rawUrl };
    }
    try {
      const img = await new Promise((resolve, reject) => {
        const el = new Image();
        el.onload = () => resolve(el);
        el.onerror = () => reject(new Error("decode failed"));
        el.src = rawUrl;
      });
      const maxDim = 1200;
      const scale = Math.min(1, maxDim / Math.max(img.width || 1, img.height || 1));
      const w = Math.max(1, Math.round((img.width || 800) * scale));
      const h = Math.max(1, Math.round((img.height || 800) * scale));
      const canvas = document.createElement("canvas");
      canvas.width = w;
      canvas.height = h;
      const ctx = canvas.getContext("2d");
      if (!ctx) return { filename: file.name, dataUrl: rawUrl };
      ctx.drawImage(img, 0, 0, w, h);
      const outUrl = canvas.toDataURL("image/jpeg", 0.85);
      const baseName = (file.name || "photo").replace(/\.[^.]+$/, "") + ".jpg";
      return { filename: baseName, dataUrl: outUrl };
    } catch {
      return { filename: file.name, dataUrl: rawUrl };
    }
  }

  function startMultipleImageUploads(fileList, prefix) {
    const filesAll = Array.from(fileList || []).filter(Boolean);
    if (!filesAll.length) return Promise.resolve([]);
    const existingCount = (state.productDraftImages[prefix] || []).length;
    const remainingSlots = Math.max(0, MAX_PRODUCT_IMAGES - existingCount);
    if (remainingSlots <= 0) {
      toast(`Maximum ${MAX_PRODUCT_IMAGES} photos allowed per product.`, "error");
      return Promise.resolve([]);
    }
    const files = filesAll.slice(0, remainingSlots);
    if (filesAll.length > remainingSlots) {
      toast(`Only ${remainingSlots} more photo slot(s) available (max ${MAX_PRODUCT_IMAGES}).`);
    }

    const form = $(prefix === "np" ? "addProductForm" : "editProductForm");
    const submitBtn = form ? form.querySelector('button[type="submit"]') : null;
    if (submitBtn && !submitBtn.dataset.origLabel) {
      submitBtn.dataset.origLabel = submitBtn.textContent;
    }
    const statusEl = $(`${prefix}UploadStatus`);

    if (submitBtn) {
      submitBtn.disabled = true;
      submitBtn.textContent = `Uploading 1 of ${files.length}...`;
    }

    const job = (async () => {
      const uploadedUrls = [];
      let failedCount = 0;
      try {
        for (let i = 0; i < files.length; i += 1) {
          const f = files[i];
          if (statusEl) {
            statusEl.style.color = "var(--muted)";
            statusEl.textContent = `Compressing & uploading photo ${i + 1} of ${files.length}...`;
          }
          if (submitBtn) {
            submitBtn.textContent = `Uploading ${i + 1} of ${files.length}...`;
          }
          try {
            const { filename, dataUrl } = await compressAndReadDataUrl(f);
            const res = await api("/api/supplier/upload", {
              method: "POST",
              body: { filename, data_url: dataUrl },
            });
            if (!$(prefix === "np" ? "addProductForm" : "editProductForm")) {
              return uploadedUrls;
            }
            addDraftImageUrl(prefix, res.url);
            uploadedUrls.push(res.url);
            refreshDraftImagesGrid(prefix);
          } catch (err) {
            failedCount += 1;
            toast(`${f.name || "Photo"}: ${err.message}`, "error");
          }
        }
        const totalNow = (state.productDraftImages[prefix] || []).length;
        if (statusEl) {
          if (uploadedUrls.length > 0 && failedCount === 0) {
            statusEl.style.color = "var(--green)";
            statusEl.textContent = `✔ ${totalNow} photo(s) ready to save (Photo #1 is Cover).`;
          } else if (uploadedUrls.length > 0) {
            statusEl.style.color = "var(--amber)";
            statusEl.textContent = `⚠ Uploaded ${uploadedUrls.length}, ${failedCount} failed. ${totalNow} photo(s) ready.`;
          } else {
            statusEl.style.color = "var(--red)";
            statusEl.textContent = "Upload failed. Try another image under 2 MB.";
          }
        }
        if (uploadedUrls.length > 0) {
          toast(`Uploaded ${uploadedUrls.length} photo(s)! Click Publish/Save to keep them.`);
        }
        return uploadedUrls;
      } finally {
        state.pendingUploads = state.pendingUploads.filter((p) => p !== job);
        if (!state.pendingUploads.length && submitBtn) {
          submitBtn.disabled = false;
          submitBtn.textContent = submitBtn.dataset.origLabel || "Save";
        }
      }
    })();

    state.pendingUploads.push(job);
    return job;
  }

  function openAddProductModal() {
    state.pendingUploads = [];
    const defaultCat = state.categories[0]?.slug || "women-ethnic";
    openModal(
      "Add New Catalog Product",
      `
      <form id="addProductForm" class="form-grid">
        <div>
          <label class="field-label">Product Title</label>
          <input class="field-input" id="npTitle" placeholder="e.g. Banarasi Organza Embroidered Saree" required />
        </div>
        <div class="form-grid-2">
          <div>
            <label class="field-label">Category</label>
            <select class="field-input" id="npCategory">
              ${state.categories.map((c) => `<option value="${esc(c.slug)}" ${c.slug === defaultCat ? "selected" : ""}>${esc(c.name)}</option>`).join("")}
            </select>
          </div>
          <div>
            <label class="field-label">Subcategory</label>
            <select class="field-input" id="npSubcategory" required>
              ${renderSubcategoryOptions(defaultCat)}
            </select>
          </div>
        </div>
        <div class="form-grid-2">
          <div><label class="field-label">Selling Price (₹)</label><input type="number" class="field-input" id="npPrice" min="49" value="499" required /></div>
          <div><label class="field-label">MRP (₹)</label><input type="number" class="field-input" id="npMrp" min="49" value="1299" required /></div>
        </div>
        <div><label class="field-label">Stock Quantity</label><input type="number" class="field-input" id="npStock" min="1" value="35" required /></div>
        <div class="form-grid-2">
          <div><label class="field-label">Sizes (comma separated)</label><input class="field-input" id="npSizes" value="S, M, L, XL" /></div>
          <div><label class="field-label">Colors (comma separated)</label><input class="field-input" id="npColors" value="Magenta, Royal Blue" /></div>
        </div>
        <div>
          <label class="field-label">Fabric / Material</label>
          <input class="field-input" id="npFabric" value="Pure Cotton Blend" />
        </div>
        ${renderImageUploadField("np", [])}
        <div>
          <label class="field-label">Description</label>
          <textarea class="field-input" id="npDesc" rows="3" required>Premium supplier-direct catalog item with easy returns.</textarea>
        </div>
        <button type="submit" class="btn btn-primary btn-lg">Publish Product</button>
      </form>
      `
    );
    refreshDraftImagesGrid("np");
  }

  function openEditProductModal(prod) {
    state.pendingUploads = [];
    const currentImgs = Array.isArray(prod.images) ? prod.images : [];
    openModal(
      `Edit ${prod.code}`,
      `
      <form id="editProductForm" data-prod-id="${prod.id}" class="form-grid">
        <div><label class="field-label">Title</label><input class="field-input" id="epTitle" value="${esc(prod.title)}" required /></div>
        <div class="form-grid-2">
          <div>
            <label class="field-label">Category</label>
            <select class="field-input" id="epCategory">
              ${state.categories.map((c) => `<option value="${esc(c.slug)}" ${c.slug === prod.category_slug ? "selected" : ""}>${esc(c.name)}</option>`).join("")}
            </select>
          </div>
          <div>
            <label class="field-label">Subcategory</label>
            <select class="field-input" id="epSubcategory" required>
              ${renderSubcategoryOptions(prod.category_slug, prod.subcategory)}
            </select>
          </div>
        </div>
        <div class="form-grid-2">
          <div><label class="field-label">Price (₹)</label><input type="number" class="field-input" id="epPrice" value="${prod.price}" min="49" required /></div>
          <div><label class="field-label">MRP (₹)</label><input type="number" class="field-input" id="epMrp" value="${prod.mrp}" min="49" required /></div>
        </div>
        <div class="form-grid-2">
          <div><label class="field-label">Stock</label><input type="number" class="field-input" id="epStock" value="${prod.stock}" min="0" required /></div>
          <div>
            <label class="field-label">Listing Status</label>
            <select class="field-input" id="epActive">
              <option value="1" ${prod.is_active ? "selected" : ""}>Active</option>
              <option value="0" ${!prod.is_active ? "selected" : ""}>Paused</option>
            </select>
          </div>
        </div>
        ${renderImageUploadField("ep", currentImgs)}
        <button type="submit" class="btn btn-primary">Save Changes</button>
      </form>
      `
    );
    refreshDraftImagesGrid("ep");
  }

  // ---------------------------------------------------------------------------
  // Event Wiring
  // ---------------------------------------------------------------------------
  function wireEvents() {
    $("closeModalBtn").addEventListener("click", closeModal);
    $("modalBackdrop").addEventListener("click", (e) => {
      if (e.target === $("modalBackdrop")) closeModal();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") closeModal();
    });

    document.addEventListener("click", async (e) => {
      if (e.target.id === "openAddProductBtn") {
        openAddProductModal();
        return;
      }
      if (e.target.id === "logoutSupplierBtn") {
        await api("/api/auth/logout", { method: "POST", body: {} });
        toast("Signed out of Supplier Studio.");
        await bootstrap();
        return;
      }

      if (e.target.id === "exportStockCsvBtn" && state.dashboard) {
        exportStockCsv(state.dashboard);
        return;
      }
      if (e.target.id === "printStockPdfBtn" && state.dashboard) {
        printStockPdf(state.dashboard);
        return;
      }
      if (e.target.id === "exportTxnCsvBtn" && state.dashboard) {
        exportTransactionsCsv(state.dashboard);
        return;
      }
      if (e.target.id === "printTxnPdfBtn" && state.dashboard) {
        printTransactionsPdf(state.dashboard);
        return;
      }
      if (e.target.id === "sendTestEmailBtn") {
        const btn = e.target;
        const origText = btn.textContent;
        btn.disabled = true;
        btn.textContent = "Sending...";
        try {
          const res = await api("/api/supplier/test-email", { method: "POST", body: {} });
          toast(`Test order email sent to ${res.to} via ${res.provider}!`);
        } catch (err) {
          toast(err.message, "error");
        } finally {
          btn.disabled = false;
          btn.textContent = origText;
          if (state.user && state.user.role === "supplier") {
            await bootstrap();
          }
        }
        return;
      }
      if (e.target.id === "clearTxnFiltersBtn") {
        state.txnDateFrom = "";
        state.txnDateTo = "";
        state.txnMethodFilter = "all";
        state.txnPayStatusFilter = "all";
        state.txnQuery = "";
        renderWorkspace();
        return;
      }

      const target = e.target.closest(
        "[data-auth-tab], [data-sup-view], [data-jump-low-stock], [data-cat-filter], [data-ord-filter], [data-ret-filter], [data-edit-sup-prod], [data-del-sup-prod], [data-advance-order-item], [data-view-order-item], [data-print-order-item], [data-req-action], [data-open-refund-req], [data-open-refund-order], [data-add-img-url], [data-set-cover-img], [data-remove-draft-img], [data-close-modal]"
      );
      if (!target) return;

      if (target.dataset.closeModal) {
        closeModal();
        return;
      }
      if (target.dataset.addImgUrl) {
        addImageUrlsFromInput(target.dataset.addImgUrl);
        return;
      }
      if (target.dataset.setCoverImg) {
        const prefix = target.dataset.setCoverImg;
        const idx = Number(target.dataset.imgIdx);
        const list = state.productDraftImages[prefix] || [];
        if (idx > 0 && idx < list.length) {
          const [picked] = list.splice(idx, 1);
          list.unshift(picked);
          refreshDraftImagesGrid(prefix);
          toast("Updated main cover photo (#1).");
        }
        return;
      }
      if (target.dataset.removeDraftImg) {
        const prefix = target.dataset.removeDraftImg;
        const idx = Number(target.dataset.imgIdx);
        const list = state.productDraftImages[prefix] || [];
        if (idx >= 0 && idx < list.length) {
          list.splice(idx, 1);
          refreshDraftImagesGrid(prefix);
        }
        return;
      }

      if (target.dataset.authTab) {
        state.authTab = target.dataset.authTab;
        renderLanding();
        return;
      }
      if (target.dataset.supView) {
        state.view = target.dataset.supView;
        renderWorkspace();
        return;
      }
      if (target.dataset.jumpLowStock) {
        state.view = "catalog";
        state.catalogFilter = "low_stock";
        renderWorkspace();
        return;
      }
      if (target.dataset.catFilter) {
        state.catalogFilter = target.dataset.catFilter;
        renderWorkspace();
        return;
      }
      if (target.dataset.ordFilter) {
        state.orderFilter = target.dataset.ordFilter;
        renderWorkspace();
        return;
      }
      if (target.dataset.retFilter) {
        state.returnsFilter = target.dataset.retFilter;
        renderWorkspace();
        return;
      }
      if (target.dataset.openRefundReq) {
        const req = state.dashboard?.requests?.find((r) => r.id === Number(target.dataset.openRefundReq));
        if (req) {
          openRefundModal(req);
          return;
        }
      }
      if (target.dataset.openRefundOrder) {
        const ord = state.dashboard?.orders?.find((o) => o.id === Number(target.dataset.openRefundOrder));
        if (ord) openRefundModal(ord);
        return;
      }
      if (target.dataset.reqAction) {
        try {
          const action = target.dataset.reqAction;
          const reqId = Number(target.dataset.reqId);
          await api(`/api/supplier/requests/${reqId}`, {
            method: "PATCH",
            body: { action },
          });
          toast(`Request updated (${action})!`);
          await bootstrap();
        } catch (err) {
          toast(err.message, "error");
        }
        return;
      }
      if (target.dataset.viewOrderItem) {
        const orderItem = state.dashboard?.orders?.find((o) => o.id === Number(target.dataset.viewOrderItem));
        if (orderItem) openOrderDetailModal(orderItem);
        return;
      }
      if (target.dataset.printOrderItem) {
        const orderItem = state.dashboard?.orders?.find((o) => o.id === Number(target.dataset.printOrderItem));
        if (orderItem) printOrderShippingSlip(orderItem);
        return;
      }
      if (target.dataset.editSupProd) {
        const prod = state.dashboard.products.find((p) => p.id === Number(target.dataset.editSupProd));
        if (prod) openEditProductModal(prod);
        return;
      }
      if (target.dataset.delSupProd) {
        try {
          const res = await api(`/api/supplier/products/${target.dataset.delSupProd}`, { method: "DELETE" });
          toast(res.archived ? "Product archived (had prior orders)." : "Product deleted.");
          await bootstrap();
        } catch (err) {
          toast(err.message, "error");
        }
        return;
      }
      if (target.dataset.advanceOrderItem) {
        try {
          const itemId = Number(target.dataset.advanceOrderItem);
          const nextStatus = target.dataset.nextStatus;
          await api(`/api/supplier/orders/${itemId}/status`, {
            method: "PATCH",
            body: { status: nextStatus },
          });
          const modalWasOpen = !$("modalBackdrop").classList.contains("hidden");
          toast(`Order marked as ${nextStatus}!`);
          await bootstrap();
          if (modalWasOpen) {
            const refreshed = state.dashboard?.orders?.find((o) => o.id === itemId);
            if (refreshed) openOrderDetailModal(refreshed);
          }
        } catch (err) {
          toast(err.message, "error");
        }
      }
    });

    document.addEventListener("input", (e) => {
      if (e.target.id === "supCatalogSearch") {
        state.catalogQuery = e.target.value;
        const selStart = e.target.selectionStart;
        renderWorkspace();
        const nextInput = $("supCatalogSearch");
        if (nextInput) {
          nextInput.focus();
          nextInput.setSelectionRange(selStart, selStart);
        }
      } else if (e.target.id === "txnSearch") {
        state.txnQuery = e.target.value;
        const selStart = e.target.selectionStart;
        renderWorkspace();
        const nextInput = $("txnSearch");
        if (nextInput) {
          nextInput.focus();
          nextInput.setSelectionRange(selStart, selStart);
        }
      }
    });

    document.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && (e.target.id === "npImageUrlInput" || e.target.id === "epImageUrlInput")) {
        e.preventDefault();
        addImageUrlsFromInput(e.target.id.startsWith("np") ? "np" : "ep");
      }
    });

    document.addEventListener("change", (e) => {
      if (e.target.id === "npCategory") {
        const subEl = $("npSubcategory");
        if (subEl) subEl.innerHTML = renderSubcategoryOptions(e.target.value);
      } else if (e.target.id === "epCategory") {
        const subEl = $("epSubcategory");
        if (subEl) subEl.innerHTML = renderSubcategoryOptions(e.target.value);
      } else if (e.target.id === "npImageFile" && e.target.files?.length) {
        startMultipleImageUploads(e.target.files, "np");
        e.target.value = "";
      } else if (e.target.id === "epImageFile" && e.target.files?.length) {
        startMultipleImageUploads(e.target.files, "ep");
        e.target.value = "";
      } else if (e.target.id === "lowStockThresholdInput") {
        const val = Math.max(0, Math.min(1000, Math.round(Number(e.target.value || 0))));
        const cleanVal = Number.isNaN(val) ? 10 : val;
        state.lowStockThreshold = cleanVal;
        renderWorkspace();
        api("/api/supplier/profile", {
          method: "PATCH",
          body: { low_stock_threshold: cleanVal },
        })
          .then((res) => {
            if (res?.user) {
              state.user = res.user;
              if (state.dashboard) {
                state.dashboard.seller = res.user;
                if (state.dashboard.stats) {
                  state.dashboard.stats.low_stock_threshold = cleanVal;
                }
              }
            }
            toast(`Saved Low-Stock alert threshold (≤ ${cleanVal}).`);
          })
          .catch((err) => {
            toast(err.message, "error");
          });
      } else if (e.target.id === "txnDateFrom") {
        state.txnDateFrom = e.target.value;
        renderWorkspace();
      } else if (e.target.id === "txnDateTo") {
        state.txnDateTo = e.target.value;
        renderWorkspace();
      } else if (e.target.id === "txnMethodFilter") {
        state.txnMethodFilter = e.target.value;
        renderWorkspace();
      } else if (e.target.id === "txnPayStatusFilter") {
        state.txnPayStatusFilter = e.target.value;
        renderWorkspace();
      }
    });

    document.addEventListener("submit", async (e) => {
      if (e.target.id === "supplierLoginForm") {
        e.preventDefault();
        try {
          const res = await api("/api/auth/login", {
            method: "POST",
            body: {
              identifier: $("supLoginId").value.trim(),
              password: $("supLoginPassword").value,
            },
          });
          toast(`Welcome back, ${res.user.shop_name || res.user.name}!`);
          await bootstrap();
        } catch (err) {
          toast(err.message, "error");
        }
      }

      if (e.target.id === "supplierRegisterForm") {
        e.preventDefault();
        try {
          const res = await api("/api/auth/register", {
            method: "POST",
            body: {
              name: $("supRegName").value.trim(),
              phone: $("supRegPhone").value.trim(),
              email: $("supRegEmail").value.trim(),
              password: $("supRegPassword").value,
              role: "supplier",
              shop_name: $("supRegShop").value.trim(),
              shop_city: $("supRegCity").value.trim(),
              upi_id: $("supRegUpi").value.trim(),
            },
          });
          toast(`Welcome to Supplier Studio, ${res.user.shop_name}!`);
          await bootstrap();
        } catch (err) {
          toast(err.message, "error");
        }
      }

      if (e.target.id === "activateSupplierForm") {
        e.preventDefault();
        try {
          const res = await api("/api/auth/become-supplier", {
            method: "POST",
            body: {
              shop_name: $("actShopName").value.trim(),
              shop_city: $("actShopCity").value.trim(),
              upi_id: $("actUpiId").value.trim(),
            },
          });
          state.user = res.user;
          toast("Supplier Studio activated!");
          await bootstrap();
        } catch (err) {
          toast(err.message, "error");
        }
      }

      if (e.target.id === "supplierProfileForm") {
        e.preventDefault();
        try {
          const res = await api("/api/supplier/profile", {
            method: "PATCH",
            body: {
              email: $("profEmail").value.trim(),
              upi_id: $("profUpiId").value.trim(),
              shop_name: $("profShopName").value.trim(),
              shop_city: $("profShopCity").value.trim(),
            },
          });
          state.user = res.user;
          state.dashboard.seller = res.user;
          state.dashboard.upi_preview_qr = res.preview_qr;
          if (state.dashboard.email_delivery) {
            state.dashboard.email_delivery.recipient_email = res.user.email || "";
          }
          toast(res.user.upi_id ? `Saved settings (Orders -> ${res.user.email})` : "Seller profile updated.");
          renderWorkspace();
        } catch (err) {
          toast(err.message, "error");
        }
      }

      if (e.target.id === "addProductForm") {
        e.preventDefault();
        try {
          while (state.pendingUploads.length) {
            await Promise.allSettled([...state.pendingUploads]);
          }
          addImageUrlsFromInput("np");
          const finalImages = (state.productDraftImages.np || []).length
            ? [...state.productDraftImages.np]
            : [DEFAULT_PRODUCT_PLACEHOLDER];
          await api("/api/supplier/products", {
            method: "POST",
            body: {
              title: $("npTitle").value.trim(),
              category_slug: $("npCategory").value,
              subcategory: $("npSubcategory").value.trim(),
              price: Number($("npPrice").value),
              mrp: Number($("npMrp").value),
              stock: Number($("npStock").value),
              wrong_defect_discount: 0,
              sizes: $("npSizes").value,
              colors: $("npColors").value,
              fabric: $("npFabric").value.trim(),
              images: finalImages,
              description: $("npDesc").value.trim(),
            },
          });
          closeModal();
          toast("Product published to storefront!");
          state.view = "catalog";
          await bootstrap();
        } catch (err) {
          toast(err.message, "error");
        }
      }

      if (e.target.id === "editProductForm") {
        e.preventDefault();
        const pid = e.target.dataset.prodId;
        try {
          while (state.pendingUploads.length) {
            await Promise.allSettled([...state.pendingUploads]);
          }
          addImageUrlsFromInput("ep");
          const finalImages = (state.productDraftImages.ep || []).length
            ? [...state.productDraftImages.ep]
            : [DEFAULT_PRODUCT_PLACEHOLDER];
          await api(`/api/supplier/products/${pid}`, {
            method: "PATCH",
            body: {
              title: $("epTitle").value.trim(),
              category_slug: $("epCategory").value,
              subcategory: $("epSubcategory").value,
              price: Number($("epPrice").value),
              mrp: Number($("epMrp").value),
              stock: Number($("epStock").value),
              is_active: $("epActive").value === "1",
              images: finalImages,
            },
          });
          closeModal();
          toast("Product updated!");
          await bootstrap();
        } catch (err) {
          toast(err.message, "error");
        }
      }

      if (e.target.id === "sellerRefundForm") {
        e.preventDefault();
        const reqId = e.target.dataset.reqId;
        const ordItemId = e.target.dataset.orderItemId;
        const refVal = $("refundRefInput")?.value.trim() || "";
        try {
          if (reqId) {
            await api(`/api/supplier/requests/${reqId}`, {
              method: "PATCH",
              body: { action: "refund", refund_reference: refVal },
            });
          } else if (ordItemId) {
            await api(`/api/supplier/orders/${ordItemId}/refund`, {
              method: "POST",
              body: { refund_reference: refVal },
            });
          }
          closeModal();
          toast("Refund marked as completed!");
          await bootstrap();
        } catch (err) {
          toast(err.message, "error");
        }
      }
    });
  }

  wireEvents();
  bootstrap();
})();
