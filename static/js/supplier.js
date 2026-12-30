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
    orderFilter: "all",
    pendingUpload: null,
  };

  const $ = (id) => document.getElementById(id);

  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function inr(num) {
    return "₹" + Number(num || 0).toLocaleString("en-IN");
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

  function openModal(title, html) {
    $("modalTitle").textContent = title;
    $("modalBody").innerHTML = html;
    $("modalBackdrop").classList.remove("hidden");
  }

  function closeModal() {
    $("modalBackdrop").classList.add("hidden");
    $("modalBody").innerHTML = "";
  }

  async function bootstrap() {
    try {
      const [me, cats] = await Promise.all([api("/api/me"), api("/api/categories")]);
      state.user = me.user;
      state.categories = cats.categories || [];

      if (state.user && state.user.role === "supplier") {
        state.dashboard = await api("/api/supplier/dashboard");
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
  // Authenticated Seller Workspace
  // ---------------------------------------------------------------------------
  function renderWorkspace() {
    const dash = state.dashboard;
    const stats = dash.stats;
    const view = state.view;
    const upiId = (dash.seller && dash.seller.upi_id) || state.user.upi_id || "";
    const viewMeta = {
      overview: { title: "Seller Overview", sub: "Monitor revenue, catalog stock, and pending dispatches." },
      catalog: { title: "Catalog Manager", sub: "Add new dresses, upload photos, update stock, or pause listings." },
      orders: { title: "Orders & Fulfillment", sub: "Advance customer orders from Placed through Delivered." },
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
              <span>👗 Catalog</span>
              <span class="nav-count">${dash.products.length}</span>
            </button>
            <button type="button" class="nav-item-btn ${view === "orders" ? "active" : ""}" data-sup-view="orders">
              <span>📦 Orders</span>
              <span class="nav-count">${stats.pending_orders}</span>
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
            <div style="display:flex; gap:10px; align-items:center;">
              <button type="button" class="btn btn-secondary" data-sup-view="payments">${upiId ? "💳 Edit UPI ID" : "💳 Upload UPI ID"}</button>
              <button type="button" class="btn btn-primary" id="openAddProductBtn">+ Add New Product</button>
            </div>
          </header>

          <main class="studio-content">
            ${view === "overview" ? renderOverviewView(dash) : view === "catalog" ? renderCatalogView(dash) : view === "payments" ? renderPaymentsView(dash) : renderOrdersView(dash)}
          </main>
        </div>
      </div>
    `;
  }

  function renderPaymentsView(dash) {
    const seller = dash.seller || state.user;
    const upiId = seller.upi_id || "";
    const preview = dash.upi_preview_qr;

    return `
      <div class="overview-grid">
        <section class="panel-card">
          <div class="panel-head">
            <h3>Seller UPI Payment Details</h3>
          </div>
          <p class="muted-text" style="margin-bottom:14px;">
            Enter the UPI ID where buyers should pay when shopping your items online. Whenever a buyer picks <strong>UPI</strong> at checkout, TANVIR DRESSES generates a QR code locked to this UPI ID and their exact payable amount.
          </p>
          <form id="supplierProfileForm" class="form-grid">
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
            <button type="submit" class="btn btn-primary">Save UPI ID &amp; Update QR Preview</button>
          </form>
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
    `;
  }

  function renderOverviewView(dash) {
    const s = dash.stats;
    const pendingOrders = dash.orders.filter((o) => ["Placed", "Packed", "Shipped"].includes(o.item_status));
    const nextMap = { Placed: "Packed", Packed: "Shipped", Shipped: "Delivered" };

    return `
      <div class="kpi-grid">
        <div class="kpi-card"><span>Total Revenue (0% Fee)</span><strong>${inr(s.total_revenue)}</strong></div>
        <div class="kpi-card"><span>Active Listings</span><strong>${s.active_listings}</strong></div>
        <div class="kpi-card"><span>Pending Fulfillment</span><strong>${s.pending_orders}</strong></div>
        <div class="kpi-card"><span>Shop Rating &amp; Followers</span><strong>${s.shop_rating} ★ · ${s.shop_followers}</strong></div>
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
                            <div class="muted-text">${esc(o.customer_name)} (${esc(o.shipping_city)}) · ${o.quantity} × ${inr(o.line_total)}</div>
                          </div>
                          <div style="display:flex; align-items:center; gap:8px; flex-shrink:0;">
                            <span class="status-pill ${esc(o.item_status)}">${esc(o.item_status)}</span>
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
            <button type="button" class="btn-link" data-sup-view="catalog">Manage Catalog →</button>
          </div>
          <div class="mini-list">
            ${
              dash.products.length
                ? dash.products
                    .slice(0, 5)
                    .map(
                      (p) => `
                        <div class="mini-row">
                          <div class="prod-cell">
                            <img src="${esc(p.images[0])}" alt="" />
                            <div>
                              <strong style="font-size:0.88rem;">${esc(p.title)}</strong>
                              <div class="muted-text">${esc(p.code)} · Stock: <strong>${p.stock}</strong> · ${inr(p.price)}</div>
                            </div>
                          </div>
                          <button type="button" class="btn btn-sm btn-secondary" data-edit-sup-prod="${p.id}">Edit</button>
                        </div>`
                    )
                    .join("")
                : `<p class="muted-text">No listings yet. Click "+ Add New Product" to publish your first item.</p>`
            }
          </div>
        </section>
      </div>
    `;
  }

  function renderCatalogView(dash) {
    const q = state.catalogQuery.trim().toLowerCase();
    const filtered = dash.products.filter((p) => {
      if (state.catalogFilter === "active" && !p.is_active) return false;
      if (state.catalogFilter === "paused" && p.is_active) return false;
      if (q && !`${p.title} ${p.code} ${p.category_slug} ${p.subcategory}`.toLowerCase().includes(q)) return false;
      return true;
    });

    return `
      <div class="toolbar-row">
        <div class="filter-pills">
          <button type="button" class="chip-btn ${state.catalogFilter === "all" ? "active" : ""}" data-cat-filter="all">All (${dash.products.length})</button>
          <button type="button" class="chip-btn ${state.catalogFilter === "active" ? "active" : ""}" data-cat-filter="active">Active</button>
          <button type="button" class="chip-btn ${state.catalogFilter === "paused" ? "active" : ""}" data-cat-filter="paused">Paused</button>
        </div>
        <div class="search-box">
          <input type="search" id="supCatalogSearch" class="field-input" value="${esc(state.catalogQuery)}" placeholder="Search SKU, title, or category..." />
        </div>
      </div>

      <div class="data-table-wrap">
        <table class="data-table">
          <thead>
            <tr><th>Product</th><th>Category</th><th>Price / MRP</th><th>Stock</th><th>Status</th><th>Actions</th></tr>
          </thead>
          <tbody>
            ${
              filtered.length
                ? filtered
                    .map(
                      (p) => `
                        <tr>
                          <td>
                            <div class="prod-cell">
                              <img src="${esc(p.images[0])}" alt="" />
                              <div><strong>${esc(p.title)}</strong><div class="muted-text">${esc(p.code)} · ${esc(p.subcategory)}</div></div>
                            </div>
                          </td>
                          <td>${esc(p.category_slug)}</td>
                          <td><strong>${inr(p.price)}</strong><span class="price-mrp">${inr(p.mrp)}</span></td>
                          <td>${p.stock}</td>
                          <td><span class="status-pill ${p.is_active ? "Active" : "Paused"}">${p.is_active ? "Active" : "Paused"}</span></td>
                          <td>
                            <div style="display:flex; gap:6px;">
                              <button type="button" class="btn btn-sm btn-secondary" data-edit-sup-prod="${p.id}">Edit</button>
                              <button type="button" class="btn btn-sm btn-danger-outline" data-del-sup-prod="${p.id}">Delete</button>
                            </div>
                          </td>
                        </tr>`
                    )
                    .join("")
                : `<tr><td colspan="6" style="text-align:center; padding:28px;" class="muted-text">No products match this filter.</td></tr>`
            }
          </tbody>
        </table>
      </div>
    `;
  }

  function renderOrdersView(dash) {
    const filtered = dash.orders.filter((o) => state.orderFilter === "all" || o.item_status === state.orderFilter);
    const nextMap = { Placed: "Packed", Packed: "Shipped", Shipped: "Delivered" };
    const statuses = ["all", "Placed", "Packed", "Shipped", "Delivered", "Cancelled"];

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
            <tr><th>Order #</th><th>Product</th><th>Customer</th><th>Qty &amp; Amount</th><th>Status</th><th>Fulfillment Action</th></tr>
          </thead>
          <tbody>
            ${
              filtered.length
                ? filtered
                    .map((o) => {
                      const nextStatus = nextMap[o.item_status];
                      return `
                        <tr>
                          <td><strong>${esc(o.order_number)}</strong><div class="muted-text">${esc(o.payment_method)}</div></td>
                          <td>
                            <div class="prod-cell">
                              <img src="${esc(o.product_image)}" alt="" />
                              <div><strong>${esc(o.product_title)}</strong><div class="muted-text">Size: ${esc(o.size)}</div></div>
                            </div>
                          </td>
                          <td>${esc(o.customer_name)}<div class="muted-text">${esc(o.shipping_city)}</div></td>
                          <td>${o.quantity} × <strong>${inr(o.line_total)}</strong></td>
                          <td><span class="status-pill ${esc(o.item_status)}">${esc(o.item_status)}</span></td>
                          <td>
                            ${
                              nextStatus
                                ? `<button type="button" class="btn btn-sm btn-primary" data-advance-order-item="${o.id}" data-next-status="${nextStatus}">Mark ${nextStatus}</button>`
                                : `<span class="muted-text">—</span>`
                            }
                          </td>
                        </tr>`;
                    })
                    .join("")
                : `<tr><td colspan="6" style="text-align:center; padding:28px;" class="muted-text">No orders in this status.</td></tr>`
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

  function renderImageUploadField(prefix, currentUrl = "/api/placeholder/product-default.svg") {
    const safeUrl = currentUrl || "/api/placeholder/product-default.svg";
    return `
      <div>
        <label class="field-label">Product Photo</label>
        <div class="upload-preview-row">
          <img src="${esc(safeUrl)}" id="${prefix}ImagePreview" class="upload-preview-img" alt="Preview" />
          <div style="flex:1; display:grid; gap:6px;">
            <input type="file" id="${prefix}ImageFile" accept=".png,.jpg,.jpeg,.webp,.svg,image/*" />
            <input type="text" class="field-input" id="${prefix}ImageUrl" value="${esc(safeUrl)}" placeholder="Uploaded image URL" />
            <div id="${prefix}UploadStatus" class="muted-text" style="font-size:0.78rem;">Select a photo (auto-compressed for fast upload).</div>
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

  function startImageUpload(file, prefix) {
    const form = $(prefix === "np" ? "addProductForm" : "editProductForm");
    const submitBtn = form ? form.querySelector('button[type="submit"]') : null;
    const origBtnText = submitBtn ? submitBtn.textContent : "";
    const statusEl = $(`${prefix}UploadStatus`);

    if (submitBtn) {
      submitBtn.disabled = true;
      submitBtn.textContent = "Uploading photo...";
    }
    if (statusEl) {
      statusEl.style.color = "var(--muted)";
      statusEl.textContent = "Compressing & uploading photo...";
    }

    const job = (async () => {
      try {
        const { filename, dataUrl } = await compressAndReadDataUrl(file);
        const res = await api("/api/supplier/upload", {
          method: "POST",
          body: { filename, data_url: dataUrl },
        });
        const urlInput = $(`${prefix}ImageUrl`);
        const prev = $(`${prefix}ImagePreview`);
        if (urlInput) urlInput.value = res.url;
        if (prev) prev.src = res.url;
        if (statusEl) {
          statusEl.style.color = "var(--green)";
          statusEl.textContent = "✔ Photo uploaded! Ready to save.";
        }
        toast("Photo uploaded! Click Publish/Save to keep it.");
        return res.url;
      } catch (err) {
        if (statusEl) {
          statusEl.style.color = "var(--red)";
          statusEl.textContent = `Upload failed: ${err.message}`;
        }
        toast(err.message, "error");
        throw err;
      } finally {
        if (state.pendingUpload === job) {
          state.pendingUpload = null;
        }
        if (submitBtn) {
          submitBtn.disabled = false;
          submitBtn.textContent = origBtnText;
        }
      }
    })();

    state.pendingUpload = job;
    return job;
  }

  function openAddProductModal() {
    state.pendingUpload = null;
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
        ${renderImageUploadField("np")}
        <div>
          <label class="field-label">Description</label>
          <textarea class="field-input" id="npDesc" rows="3" required>Premium supplier-direct catalog item with easy returns.</textarea>
        </div>
        <button type="submit" class="btn btn-primary btn-lg">Publish Product</button>
      </form>
      `
    );
  }

  function openEditProductModal(prod) {
    state.pendingUpload = null;
    const currentImg = (prod.images && prod.images[0]) || "/api/placeholder/product-default.svg";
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
        ${renderImageUploadField("ep", currentImg)}
        <button type="submit" class="btn btn-primary">Save Changes</button>
      </form>
      `
    );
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

      const target = e.target.closest("[data-auth-tab], [data-sup-view], [data-cat-filter], [data-ord-filter], [data-edit-sup-prod], [data-del-sup-prod], [data-advance-order-item]");
      if (!target) return;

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
          await api(`/api/supplier/orders/${target.dataset.advanceOrderItem}/status`, {
            method: "PATCH",
            body: { status: target.dataset.nextStatus },
          });
          toast(`Order marked as ${target.dataset.nextStatus}!`);
          await bootstrap();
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
      } else if (e.target.id === "npImageUrl") {
        const prev = $("npImagePreview");
        if (prev) prev.src = e.target.value.trim() || "/api/placeholder/product-default.svg";
      }
    });

    document.addEventListener("change", (e) => {
      if (e.target.id === "npCategory") {
        const subEl = $("npSubcategory");
        if (subEl) subEl.innerHTML = renderSubcategoryOptions(e.target.value);
      } else if (e.target.id === "epCategory") {
        const subEl = $("epSubcategory");
        if (subEl) subEl.innerHTML = renderSubcategoryOptions(e.target.value);
      } else if (e.target.id === "npImageFile" && e.target.files[0]) {
        startImageUpload(e.target.files[0], "np");
      } else if (e.target.id === "epImageFile" && e.target.files[0]) {
        startImageUpload(e.target.files[0], "ep");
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
              upi_id: $("profUpiId").value.trim(),
              shop_name: $("profShopName").value.trim(),
              shop_city: $("profShopCity").value.trim(),
            },
          });
          state.user = res.user;
          state.dashboard.seller = res.user;
          state.dashboard.upi_preview_qr = res.preview_qr;
          toast(res.user.upi_id ? `Saved UPI ID: ${res.user.upi_id}` : "Seller profile updated.");
          renderWorkspace();
        } catch (err) {
          toast(err.message, "error");
        }
      }

      if (e.target.id === "addProductForm") {
        e.preventDefault();
        try {
          if (state.pendingUpload) await state.pendingUpload;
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
              images: [$("npImageUrl").value.trim() || "/api/placeholder/product-default.svg"],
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
          if (state.pendingUpload) await state.pendingUpload;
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
              images: [$("epImageUrl").value.trim() || "/api/placeholder/product-default.svg"],
            },
          });
          closeModal();
          toast("Product updated!");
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
