(() => {
  "use strict";

  const state = {
    user: null,
    categories: [],
    products: [],
    totalProducts: 0,
    cart: null,
    orders: [],
    savedAddresses: [],
    wishlistIds: new Set(),
    followedSellerIds: new Set(),
    deliveryPincode: "",
    checkoutPayment: "COD",
    selectedAddressId: null,
    filters: {
      q: "",
      category: "all",
      subcategory: "",
      seller_id: "",
      seller_name: "",
      min_price: "",
      max_price: "",
      min_rating: "",
      min_discount: "",
      m_trusted: false,
      cod: false,
      sort: "relevance",
    },
    detail: {
      data: null,
      size: "",
      color: "",
      returnType: "all",
      activeImageIndex: 0,
    },
  };

  // ---------------------------------------------------------------------------
  // Utilities & API Client
  // ---------------------------------------------------------------------------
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
    const n = Math.round(Number(num || 0) * 100) / 100;
    const hasFraction = Math.abs(n - Math.trunc(n)) > 1e-6;
    return (
      "₹" +
      n.toLocaleString("en-IN", {
        minimumFractionDigits: hasFraction ? 2 : 0,
        maximumFractionDigits: 2,
      })
    );
  }

  function toast(message, type = "success") {
    const box = $("toastContainer");
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = message;
    box.appendChild(el);
    setTimeout(() => {
      el.remove();
    }, 3400);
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

  // ---------------------------------------------------------------------------
  // Navigation & Views
  // ---------------------------------------------------------------------------
  function showView(viewId) {
    ["viewHome", "viewProduct", "viewWishlist", "viewOrders"].forEach((id) => {
      $(id).classList.toggle("hidden", id !== viewId);
    });
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function navigateTo(hash) {
    if (window.location.hash !== hash) {
      window.location.hash = hash;
    } else {
      handleRoute();
    }
  }

  async function handleRoute() {
    const raw = window.location.hash || "#home";
    if (raw.startsWith("#product/")) {
      const pid = raw.split("/")[1];
      await openProductDetail(pid);
      return;
    }
    if (raw.startsWith("#category/")) {
      const slug = raw.split("/")[1] || "all";
      state.filters.category = slug;
      state.filters.subcategory = "";
      state.filters.seller_id = "";
      state.filters.seller_name = "";
      showView("viewHome");
      renderCategoryControls();
      await loadProducts();
      return;
    }
    if (raw === "#wishlist") {
      await openWishlistView();
      return;
    }
    if (raw === "#orders") {
      await openOrdersView();
      return;
    }
    showView("viewHome");
  }

  // ---------------------------------------------------------------------------
  // Bootstrap & Header State
  // ---------------------------------------------------------------------------
  async function bootstrap() {
    try {
      const rawHash = window.location.hash || "#home";
      let initialCat = "all";
      if (rawHash.startsWith("#category/")) {
        initialCat = rawHash.split("/")[1] || "all";
        state.filters.category = initialCat;
        state.filters.subcategory = "";
        state.filters.seller_id = "";
        state.filters.seller_name = "";
      }

      const qs = buildProductQueryString();
      const boot = await api(qs ? `/api/storefront?${qs}` : "/api/storefront");

      state.user = boot.user;
      state.wishlistIds = new Set(boot.wishlist_ids || []);
      state.followedSellerIds = new Set(boot.followed_seller_ids || []);
      state.categories = boot.categories || [];
      state.cart = boot.cart;
      state.products = boot.products || [];
      state.totalProducts = boot.total || 0;

      updateHeaderBadges();
      renderCategoryControls();
      renderCatalog();

      if (rawHash.startsWith("#product/") || rawHash === "#wishlist" || rawHash === "#orders") {
        await handleRoute();
      } else {
        showView("viewHome");
      }
    } catch (err) {
      $("resultCountLabel").textContent = "Failed to load catalog";
      $("productGrid").innerHTML = `<div class="empty-state" style="grid-column:1/-1;"><h3>Unable to load products</h3><p class="muted-text">${esc(err.message)}</p></div>`;
      toast(err.message, "error");
    }
  }

  function getCartItemCount(cart = state.cart) {
    if (!cart || !Array.isArray(cart.items) || !cart.items.length) return 0;
    return Number(cart.item_count ?? cart.items.reduce((sum, it) => sum + Number(it.quantity || 1), 0)) || 0;
  }

  function updateHeaderBadges() {
    const cartCount = getCartItemCount();
    $("cartBadge").textContent = String(cartCount);
    $("drawerCartCount").textContent = `(${cartCount} ${cartCount === 1 ? "item" : "items"})`;

    const wCount = state.wishlistIds.size;
    const wBadge = $("wishlistBadge");
    wBadge.textContent = String(wCount);
    wBadge.classList.toggle("hidden", wCount === 0);

    if (state.user) {
      const first = state.user.name.split(" ")[0];
      $("navProfileLabel").textContent = first;
    } else {
      $("navProfileLabel").textContent = "Sign In";
    }
  }

  // ---------------------------------------------------------------------------
  // Categories & Filters
  // ---------------------------------------------------------------------------
  function renderCategoryControls() {
    const strip = $("categoryStrip");
    const sideCats = $("filterCategoryList");
    const countLabel = $("categoryCountLabel");
    if (countLabel) {
      countLabel.textContent = `${state.categories.length} curated collections`;
    }

    strip.innerHTML = state.categories
      .map(
        (c) => `
      <div class="cat-card ${state.filters.category === c.slug ? "active" : ""}" data-cat="${esc(c.slug)}">
        <img src="${esc(c.image)}" alt="${esc(c.name)}" loading="lazy" />
        <div class="cat-card-title">${esc(c.name)}</div>
      </div>`
      )
      .join("");

    sideCats.innerHTML = [
      `<button type="button" class="chip-btn ${state.filters.category === "all" ? "active" : ""}" data-cat="all">All</button>`,
      ...state.categories.map(
        (c) => `<button type="button" class="chip-btn ${state.filters.category === c.slug ? "active" : ""}" data-cat="${esc(c.slug)}">${esc(c.name)}</button>`
      ),
    ].join("");

    const activeCat = state.categories.find((c) => c.slug === state.filters.category);
    const subGroup = $("filterSubcategoryGroup");
    const subList = $("filterSubcategoryList");
    if (activeCat && activeCat.subcategories.length) {
      subGroup.classList.remove("hidden");
      subList.innerHTML = [
        `<button type="button" class="chip-btn ${!state.filters.subcategory ? "active" : ""}" data-subcat="">All</button>`,
        ...activeCat.subcategories.map(
          (s) => `<button type="button" class="chip-btn ${state.filters.subcategory === s ? "active" : ""}" data-subcat="${esc(s)}">${esc(s)}</button>`
        ),
      ].join("");
    } else {
      subGroup.classList.add("hidden");
    }
  }

  function buildProductQueryString() {
    const p = new URLSearchParams();
    const f = state.filters;
    if (f.q) p.set("q", f.q);
    if (f.category && f.category !== "all") p.set("category", f.category);
    if (f.subcategory) p.set("subcategory", f.subcategory);
    if (f.seller_id) p.set("seller_id", f.seller_id);
    if (f.min_price !== "") p.set("min_price", f.min_price);
    if (f.max_price !== "") p.set("max_price", f.max_price);
    if (f.min_rating) p.set("min_rating", f.min_rating);
    if (f.min_discount) p.set("min_discount", f.min_discount);
    if (f.m_trusted) p.set("m_trusted", "1");
    if (f.cod) p.set("cod", "1");
    if (f.sort) p.set("sort", f.sort);
    return p.toString();
  }

  async function loadProducts() {
    const label = $("resultCountLabel");
    if (label && state.products.length === 0) {
      label.textContent = "Loading products...";
    }
    const qs = buildProductQueryString();
    const data = await api(`/api/products?${qs}`);
    state.products = data.products || [];
    state.totalProducts = data.total || 0;
    renderCatalog();
  }

  function renderCatalog() {
    const grid = $("productGrid");
    const empty = $("emptyCatalogState");
    const countLabel = $("resultCountLabel");
    countLabel.textContent = `Showing ${state.products.length} of ${state.totalProducts} products`;

    renderActiveChips();

    const sellerBanner = $("sellerFilterBanner");
    if (state.filters.seller_id) {
      sellerBanner.classList.remove("hidden");
      sellerBanner.innerHTML = `
        <div>
          <strong>🏪 Shopping from Supplier Store: ${esc(state.filters.seller_name || "Supplier")}</strong>
          <div class="muted-text">Verified direct-from-factory catalog with Free Delivery</div>
        </div>
        <button type="button" class="btn btn-sm btn-secondary" id="clearSellerFilterBtn">View All Shops</button>
      `;
    } else {
      sellerBanner.classList.add("hidden");
    }

    if (state.products.length === 0) {
      grid.innerHTML = "";
      const isCatalogEmpty =
        state.totalProducts === 0 &&
        !state.filters.q &&
        state.filters.category === "all" &&
        !state.filters.subcategory &&
        !state.filters.seller_id;
      $("emptyCatalogEmoji").textContent = isCatalogEmpty ? "🛍️" : "🔎";
      $("emptyCatalogTitle").textContent = isCatalogEmpty ? "No products listed yet" : "No matching products found";
      $("emptyCatalogText").textContent = isCatalogEmpty
        ? "Fresh clothing collections are being added—check back soon!"
        : "Try clearing some filters or searching another keyword like Saree, Kurti, or Shirt.";
      $("emptyResetBtn").classList.toggle("hidden", isCatalogEmpty);
      empty.classList.remove("hidden");
      return;
    }
    empty.classList.add("hidden");
    grid.innerHTML = state.products.map(renderProductCard).join("");
  }

  function renderProductCard(p) {
    const wish = state.wishlistIds.has(p.id);
    const outOfStock = p.stock <= 0;
    const photoCount = Array.isArray(p.images) ? p.images.length : 1;
    return `
      <article class="product-card" data-product-id="${p.id}">
        <div class="product-thumb-wrap" data-open-product="${p.id}">
          <img src="${esc(p.images[0])}" alt="${esc(p.title)}" loading="lazy" />
          ${p.m_trusted ? `<span class="trusted-badge">✔ TD-Trusted</span>` : ""}
          ${photoCount > 1 ? `<span class="photo-count-badge">📷 ${photoCount}</span>` : ""}
          <button type="button" class="wishlist-heart-btn ${wish ? "active" : ""}" data-toggle-wish="${p.id}" aria-label="Save to wishlist">
            ${wish ? "♥" : "♡"}
          </button>
        </div>
        <div class="product-card-body">
          <div class="product-title" data-open-product="${p.id}">${esc(p.title)}</div>
          <div class="price-row">
            <span class="price-now">${inr(p.price)}</span>
            ${p.mrp > p.price ? `<span class="price-mrp">${inr(p.mrp)}</span>` : ""}
            ${p.discount_pct > 0 ? `<span class="price-off">${p.discount_pct}% off</span>` : ""}
          </div>
          <div class="card-meta-row">
            <span class="delivery-pill">PIN-based Delivery</span>
            <span class="rating-pill">${p.rating} ★ <small>(${p.rating_count})</small></span>
          </div>
          <div class="card-actions">
            <button type="button" class="btn btn-sm btn-outline" data-open-product="${p.id}">View</button>
            <button type="button" class="btn btn-sm btn-primary" data-quick-add="${p.id}" ${outOfStock ? "disabled" : ""}>
              ${outOfStock ? "Sold Out" : "+ Add to Bag"}
            </button>
          </div>
        </div>
      </article>
    `;
  }

  function renderActiveChips() {
    const f = state.filters;
    const chips = [];
    if (f.q) chips.push({ key: "q", label: `Search: "${f.q}"` });
    if (f.category !== "all") {
      const cat = state.categories.find((c) => c.slug === f.category);
      chips.push({ key: "category", label: cat ? cat.name : f.category });
    }
    if (f.subcategory) chips.push({ key: "subcategory", label: f.subcategory });
    if (f.min_price !== "" || f.max_price !== "") {
      chips.push({ key: "price", label: `Price: ₹${f.min_price || 0} – ${f.max_price ? "₹" + f.max_price : "Any"}` });
    }
    if (f.min_rating) chips.push({ key: "min_rating", label: `${f.min_rating}★ & above` });
    if (f.min_discount) chips.push({ key: "min_discount", label: `${f.min_discount}%+ Off` });
    if (f.m_trusted) chips.push({ key: "m_trusted", label: "TD-Trusted" });
    if (f.cod) chips.push({ key: "cod", label: "COD Available" });

    $("activeFilterCount").textContent = chips.length ? `${chips.length} active` : "No filters applied";
    const bar = $("activeChipsBar");
    if (!chips.length) {
      bar.classList.add("hidden");
      bar.innerHTML = "";
      return;
    }
    bar.classList.remove("hidden");
    bar.innerHTML = chips
      .map(
        (c) => `<span class="active-chip">${esc(c.label)} <button type="button" data-clear-chip="${c.key}" aria-label="Remove filter">✕</button></span>`
      )
      .join("");
  }

  function resetAllFilters() {
    state.filters = {
      q: "",
      category: "all",
      subcategory: "",
      seller_id: "",
      seller_name: "",
      min_price: "",
      max_price: "",
      min_rating: "",
      min_discount: "",
      m_trusted: false,
      cod: false,
      sort: "relevance",
    };
    $("searchInput").value = "";
    $("clearSearchBtn").classList.add("hidden");
    $("minPriceInput").value = "";
    $("maxPriceInput").value = "";
    $("mTrustedCheck").checked = false;
    $("codCheck").checked = false;
    $("sortSelect").value = "relevance";
    document.querySelectorAll("#pricePresetList .chip-btn, #ratingFilterList .chip-btn, #discountFilterList .chip-btn").forEach((el) => {
      el.classList.remove("active");
    });
    renderCategoryControls();
    loadProducts();
  }

  // ---------------------------------------------------------------------------
  // Product Detail View
  // ---------------------------------------------------------------------------
  async function openProductDetail(productId) {
    try {
      const data = await api(`/api/products/${productId}`);
      const p = data.product;
      state.detail = {
        data,
        size: (p.sizes && p.sizes[0]) || "Free Size",
        color: (p.colors && p.colors[0]) || "",
        returnType: "all",
        resellEnabled: false,
        resellMargin: 80,
        activeImageIndex: 0,
      };
      showView("viewProduct");
      renderProductDetail();
    } catch (err) {
      toast(err.message, "error");
      navigateTo("#home");
    }
  }

  function setDetailGalleryIndex(nextIdx) {
    const imgs = state.detail?.data?.product?.images;
    if (!Array.isArray(imgs) || !imgs.length) return;
    const len = imgs.length;
    const idx = ((Number(nextIdx) || 0) % len + len) % len;
    state.detail.activeImageIndex = idx;
    const mainImg = $("detailMainImg");
    if (mainImg) mainImg.src = imgs[idx];
    const counter = $("detailPhotoCounter");
    if (counter) counter.textContent = `${idx + 1} / ${len}`;
    document.querySelectorAll("#detailThumbsRow .detail-thumb-btn").forEach((btn) => {
      btn.classList.toggle("active", Number(btn.dataset.pickImage) === idx);
    });
  }

  function renderProductDetail() {
    const { data, size, color, resellEnabled, resellMargin, activeImageIndex } = state.detail;
    const p = data.product;
    const reviews = data.reviews || [];
    const breakdown = data.rating_breakdown || {};
    const related = data.related_products || [];
    const wish = state.wishlistIds.has(p.id);
    const activePrice = p.price;
    const totalReviews = Math.max(1, reviews.length);
    const galleryImages = Array.isArray(p.images) && p.images.length ? p.images : ["/api/placeholder/product-default.svg"];
    const imgIdx = Math.max(0, Math.min(Number(activeImageIndex || 0), galleryImages.length - 1));

    $("productDetailContainer").innerHTML = `
      <div class="breadcrumb">
        <a href="#home">Home</a> <span>›</span>
        <a href="#category/${esc(p.category_slug)}">${esc(p.category_slug.replace("-", " "))}</a> <span>›</span>
        <span>${esc(p.subcategory)}</span> <span>›</span>
        <code>${esc(p.code)}</code>
      </div>

      <div class="detail-grid">
        <div class="detail-gallery-card">
          <div class="detail-image-box">
            <img src="${esc(galleryImages[imgIdx])}" alt="${esc(p.title)}" id="detailMainImg" />
            ${
              galleryImages.length > 1
                ? `<button type="button" class="gallery-nav-btn prev" data-step-image="-1" aria-label="Previous photo">‹</button>
                   <button type="button" class="gallery-nav-btn next" data-step-image="1" aria-label="Next photo">›</button>
                   <span class="gallery-counter-pill" id="detailPhotoCounter">${imgIdx + 1} / ${galleryImages.length}</span>`
                : ""
            }
          </div>
          ${
            galleryImages.length > 1
              ? `<div class="detail-thumbs-row" id="detailThumbsRow">
                  ${galleryImages
                    .map(
                      (src, idx) => `
                        <button type="button" class="detail-thumb-btn ${idx === imgIdx ? "active" : ""}" data-pick-image="${idx}" aria-label="View photo ${idx + 1}">
                          <img src="${esc(src)}" alt="" />
                        </button>`
                    )
                    .join("")}
                </div>`
              : ""
          }
          <div class="detail-cta-pair">
            <button type="button" class="btn btn-outline btn-lg" id="detailAddCartBtn" ${p.stock <= 0 ? "disabled" : ""}>
              🛍️ ${p.stock <= 0 ? "Out of Stock" : "Add to Bag"}
            </button>
            <button type="button" class="btn btn-primary btn-lg" id="detailBuyNowBtn" ${p.stock <= 0 ? "disabled" : ""}>
              ⚡ Buy Now
            </button>
          </div>
          <div style="margin-top:10px; display:flex; gap:10px;">
            <button type="button" class="btn btn-secondary btn-sm" style="flex:1" id="detailWishBtn">
              ${wish ? "♥ Saved in Wishlist" : "♡ Save to Wishlist"}
            </button>
            <button type="button" class="btn btn-secondary btn-sm" style="flex:1" id="detailShareBtn">
              🔗 Copy Share Link
            </button>
          </div>
        </div>

        <div class="detail-stack">
          <div class="detail-card">
            <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; margin-bottom:6px;">
              <span class="muted-text"><strong>${esc(p.brand || p.seller.shop_name)}</strong> · ${esc(p.code)}</span>
              ${p.m_trusted ? `<span class="delivery-pill" style="background:var(--brand-soft);color:var(--brand-dark)">✔ TD-Trusted Quality</span>` : ""}
            </div>
            <h2 style="font-size:1.35rem; margin-bottom:10px;">${esc(p.title)}</h2>

            <div class="price-row" style="margin-bottom:10px;">
              <span class="price-now" style="font-size:1.8rem;" id="detailActivePrice">${inr(activePrice)}</span>
              ${p.mrp > activePrice ? `<span class="price-mrp" style="font-size:1.05rem;">${inr(p.mrp)}</span>` : ""}
              ${p.discount_pct > 0 ? `<span class="price-off" style="font-size:1rem;">${p.discount_pct}% off</span>` : ""}
            </div>

            <div style="display:flex; align-items:center; gap:10px; flex-wrap:wrap;">
              <span class="rating-pill">${p.rating} ★</span>
              <span class="muted-text">${p.rating_count} Ratings · ${reviews.length} Reviews</span>
              <span class="delivery-pill">🚚 PIN-Based Delivery</span>
              <span class="delivery-pill">↩️ 7-Day Easy Returns</span>
              <span class="delivery-pill">${p.stock > 5 ? `In Stock (${p.stock})` : p.stock > 0 ? `Only ${p.stock} left!` : "Out of Stock"}</span>
            </div>
          </div>

          <!-- Size & Color Selectors -->
          <div class="detail-card">
            <div style="margin-bottom:14px;">
              <div class="field-label">Select Size</div>
              <div class="selector-row">
                ${(p.sizes || ["Free Size"])
                  .map(
                    (s) => `<button type="button" class="option-pill ${size === s ? "active" : ""}" data-pick-size="${esc(s)}">${esc(s)}</button>`
                  )
                  .join("")}
              </div>
            </div>
            ${
              p.colors && p.colors.length
                ? `<div>
                    <div class="field-label">Color / Variant</div>
                    <div class="selector-row">
                      ${p.colors
                        .map(
                          (c) => `<button type="button" class="option-pill ${color === c ? "active" : ""}" data-pick-color="${esc(c)}">${esc(c)}</button>`
                        )
                        .join("")}
                    </div>
                  </div>`
                : ""
            }
          </div>

          <!-- Delivery Pincode Check -->
          <div class="detail-card">
            <div class="field-label">Check Delivery Fee, ETA &amp; Cash on Delivery</div>
            <div class="pincode-row">
              <input type="text" id="pincodeInput" maxlength="6" value="${esc(state.deliveryPincode)}" placeholder="Enter 6-digit Pincode (e.g. 560038)" />
              <button type="button" class="btn btn-secondary" id="checkPincodeBtn">Check</button>
            </div>
            <div id="pincodeResult" class="muted-text" style="margin-top:8px;">Enter PIN code to check delivery charge · Dispatches within ${p.dispatch_days} days</div>
          </div>

          <!-- Supplier / Sold By -->
          <div class="detail-card">
            <div class="seller-card-row">
              <div>
                <div class="muted-text" style="font-size:0.8rem;">SOLD BY SUPPLIER</div>
                <h4 style="font-size:1.05rem;">🏪 ${esc(p.seller.shop_name || "Verified Supplier")}</h4>
                <div class="muted-text">${esc(p.seller.shop_city)} · <strong style="color:var(--green)">${p.seller.shop_rating} ★</strong> · <span id="detailSellerFollowers">${p.seller.shop_followers}</span> Followers</div>
              </div>
              <div style="display:flex; gap:8px;">
                <button type="button" class="btn btn-sm ${p.seller.is_following ? "btn-primary" : "btn-outline"}" id="followSellerBtn" data-seller-id="${p.seller.id}">
                  ${p.seller.is_following ? "✔ Following" : "+ Follow"}
                </button>
                <button type="button" class="btn btn-sm btn-secondary" id="viewSellerShopBtn" data-seller-id="${p.seller.id}" data-seller-name="${esc(p.seller.shop_name)}">
                  View Shop
                </button>
              </div>
            </div>
          </div>

          <!-- Product Details -->
          <div class="detail-card">
            <h4>Product Details</h4>
            <p style="margin:8px 0 12px;">${esc(p.description)}</p>
            <table class="spec-table">
              <tr><td>Product Code</td><td><code>${esc(p.code)}</code></td></tr>
              <tr><td>Material / Fabric</td><td>${esc(p.fabric || "Standard")}</td></tr>
              <tr><td>Dispatch Time</td><td>Within ${p.dispatch_days} business days</td></tr>
              <tr><td>Country of Origin</td><td>${esc(p.country_of_origin)}</td></tr>
              <tr><td>Cash on Delivery</td><td>${p.cod_available ? "Available" : "Prepaid Only"}</td></tr>
            </table>
          </div>

          <!-- Ratings & Reviews -->
          <div class="detail-card">
            <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px;">
              <h4>Product Ratings &amp; Reviews</h4>
              <button type="button" class="btn btn-sm btn-outline" id="toggleReviewFormBtn">✍ Write a Review</button>
            </div>

            <form id="reviewForm" class="hidden form-grid" style="margin-top:14px; padding:14px; background:#fafafc; border-radius:10px; border:1px solid var(--border);">
              <div class="form-grid-2">
                <div>
                  <label class="field-label">Your Name</label>
                  <input type="text" class="field-input" id="revName" value="${esc(state.user ? state.user.name : "")}" required />
                </div>
                <div>
                  <label class="field-label">Star Rating</label>
                  <select class="field-input" id="revRating">
                    <option value="5">5 ★ — Loved it</option>
                    <option value="4">4 ★ — Very Good</option>
                    <option value="3">3 ★ — Average</option>
                    <option value="2">2 ★ — Below Average</option>
                    <option value="1">1 ★ — Poor</option>
                  </select>
                </div>
              </div>
              <div>
                <label class="field-label">Review Title</label>
                <input type="text" class="field-input" id="revTitle" placeholder="Short summary (optional)" />
              </div>
              <div>
                <label class="field-label">Your Experience</label>
                <textarea class="field-input" id="revComment" rows="3" placeholder="Tell others about quality, fit, and delivery..." required></textarea>
              </div>
              <div>
                <button type="submit" class="btn btn-primary btn-sm">Submit Review</button>
              </div>
            </form>

            <div class="rating-summary">
              <div class="rating-big">
                <strong>${p.rating} ★</strong>
                <div class="muted-text">${p.rating_count} Ratings</div>
                <div class="muted-text">${reviews.length} Reviews</div>
              </div>
              <div>
                ${[5, 4, 3, 2, 1]
                  .map((star) => {
                    const cnt = breakdown[String(star)] || 0;
                    const pct = reviews.length ? Math.round((cnt / totalReviews) * 100) : 0;
                    return `
                      <div class="bar-row">
                        <span>${star} ★</span>
                        <div class="bar-track"><div class="bar-fill" style="width:${pct}%"></div></div>
                        <span class="muted-text">${cnt}</span>
                      </div>`;
                  })
                  .join("")}
              </div>
            </div>

            <div>
              ${
                reviews.length
                  ? reviews
                      .map(
                        (rv) => `
                  <div class="review-item">
                    <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap; margin-bottom:4px;">
                      <span class="rating-pill">${rv.rating} ★</span>
                      <strong>${esc(rv.title || rv.reviewer_name)}</strong>
                      ${rv.verified_purchase ? `<span class="delivery-pill" style="background:var(--green-soft); color:var(--green)">✔ Verified Buyer</span>` : ""}
                    </div>
                    <p style="margin:6px 0;">${esc(rv.comment)}</p>
                    <div style="display:flex; justify-content:space-between; align-items:center;">
                      <span class="muted-text">By ${esc(rv.reviewer_name)}</span>
                      <button type="button" class="btn btn-sm btn-secondary" data-helpful-review="${rv.id}">👍 Helpful (${rv.helpful_count})</button>
                    </div>
                  </div>`
                      )
                      .join("")
                  : `<p class="muted-text">No written reviews yet. Be the first to review this item!</p>`
              }
            </div>
          </div>
        </div>
      </div>

      ${
        related.length
          ? `<div style="margin-top:34px;">
              <div class="section-head"><h3>Similar Products You May Like</h3></div>
              <div class="product-grid">${related.map(renderProductCard).join("")}</div>
            </div>`
          : ""
      }
    `;
  }

  // ---------------------------------------------------------------------------
  // Cart Drawer & Coupons
  // ---------------------------------------------------------------------------
  async function openCartDrawer({ skipRefresh = false } = {}) {
    $("cartDrawerBackdrop").classList.remove("hidden");
    $("cartDrawer").classList.remove("hidden");
    renderCartDrawer();
    if (!skipRefresh) {
      try {
        await refreshCart();
      } catch {
        // Keep currently rendered cart state if background sync fails.
      }
    }
  }

  function closeCartDrawer() {
    $("cartDrawerBackdrop").classList.add("hidden");
    $("cartDrawer").classList.add("hidden");
  }

  async function refreshCart(paymentMethod = state.checkoutPayment, pincode = state.deliveryPincode) {
    const qs = new URLSearchParams();
    if (pincode && /^[1-9]\d{5}$/.test(pincode)) qs.set("pincode", pincode);
    if (paymentMethod) qs.set("payment_method", paymentMethod);
    state.cart = await api(`/api/cart?${qs.toString()}`);
    updateHeaderBadges();
    renderCartDrawer();
  }

  function formatDeliveryFeeValue(c) {
    if (c && c.delivery_pincode) {
      return `${inr(c.delivery_fee)}${c.delivery_zone ? ` <span class="muted-text" style="font-weight:400;">(${esc(c.delivery_zone)})</span>` : ""}`;
    }
    return `<span class="muted-text">Calculated by PIN</span>`;
  }

  function renderCartDrawer() {
    updateHeaderBadges();
    const c = state.cart;
    const body = $("cartDrawerBody");
    const foot = $("cartDrawerFooter");
    if (!c || !Array.isArray(c.items) || !c.items.length) {
      body.innerHTML = `
        <div class="empty-state" style="margin:auto 0;">
          <div class="empty-emoji">🛍️</div>
          <h3>Your Bag is Empty</h3>
          <p class="muted-text">Add products from the catalog to start shopping.</p>
          <button type="button" class="btn btn-primary" id="emptyCartShopBtn">Start Shopping</button>
        </div>
      `;
      foot.innerHTML = "";
      return;
    }

    body.innerHTML = c.items
      .map(
        (it) => `
        <div class="cart-item-card">
          <img src="${esc(it.image)}" alt="${esc(it.title)}" />
          <div style="display:flex; flex-direction:column; gap:6px;">
            <div style="display:flex; justify-content:space-between; gap:8px;">
              <strong style="font-size:0.9rem; line-height:1.3;">${esc(it.title)}</strong>
              <button type="button" class="btn-link" style="color:var(--red); font-size:0.82rem;" data-remove-cart="${it.id}">Remove</button>
            </div>
            <div class="muted-text" style="font-size:0.8rem;">
              Size: <strong>${esc(it.size)}</strong>${it.color ? ` · ${esc(it.color)}` : ""} · ${esc(it.shop_name)}
            </div>
            <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
              <strong>${inr(it.unit_effective_price)}</strong>
            </div>
            <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; margin-top:2px;">
              <div class="qty-stepper">
                <button type="button" data-cart-qty="${it.id}" data-delta="-1">−</button>
                <span>${it.quantity}</span>
                <button type="button" data-cart-qty="${it.id}" data-delta="1">+</button>
              </div>
              <span class="muted-text" style="font-size:0.78rem;">7-Day Easy Returns</span>
            </div>
          </div>
        </div>
      `
      )
      .join("");

    const itemsTotal = Number(c.selling_total || 0) - Number(c.return_type_discount || 0);
    foot.innerHTML = `
      <div class="price-breakdown">
        <div class="price-breakdown-row"><span>Items (${c.item_count})</span><span>${inr(itemsTotal)}</span></div>
        <div class="price-breakdown-row"><span>Packaging Price</span><span>${inr(c.packaging_fee ?? 21.75)}</span></div>
        <div class="price-breakdown-row"><span>Delivery Fee${c.delivery_pincode ? ` (PIN ${esc(c.delivery_pincode)})` : ""}</span><span>${formatDeliveryFeeValue(c)}</span></div>
        <div class="price-breakdown-row" style="font-size:1.05rem; font-weight:800; padding-top:6px; border-top:1px solid var(--border);">
          <span>Order Total</span><span>${inr(c.total_payable)}</span>
        </div>
      </div>
      <button type="button" class="btn btn-primary btn-lg" style="width:100%;" id="openCheckoutBtn">Continue to Checkout →</button>
    `;
  }

  // ---------------------------------------------------------------------------
  // Modal System (Auth, Checkout, Product Editor)
  // ---------------------------------------------------------------------------
  function openModal(title, html, { wide = false } = {}) {
    $("modalTitle").textContent = title;
    $("modalBody").innerHTML = html;
    $("modalDialog").classList.toggle("modal-dialog-wide", Boolean(wide));
    $("modalBackdrop").classList.remove("hidden");
  }

  function closeModal() {
    document.body.classList.remove("printing-invoice");
    $("modalBackdrop").classList.add("hidden");
    $("modalDialog").classList.remove("modal-dialog-wide");
    $("modalBody").innerHTML = "";
  }

  function openAuthModal(defaultTab = "login") {
    const user = state.user;
    if (user) {
      openModal(
        "My Account",
        `
        <div class="detail-card" style="margin-bottom:14px;">
          <h4>${esc(user.name)}</h4>
          <p class="muted-text">${esc(user.email)} · ${esc(user.phone || "No phone added")}</p>
          <span class="status-pill">Signed-in Account</span>
        </div>
        <div style="display:grid; gap:10px;">
          <button type="button" class="btn btn-secondary" id="accountOrdersBtn">📦 View My Orders</button>
          <button type="button" class="btn btn-secondary" id="accountWishlistBtn">♡ View Wishlist</button>
          <button type="button" class="btn btn-danger-outline" id="logoutBtn">Sign Out</button>
        </div>
      `
      );
      return;
    }

    openModal(
      "Welcome to TANVIR DRESSES",
      `
      <div class="tabs-row">
        <button type="button" class="chip-btn ${defaultTab === "login" ? "active" : ""}" data-auth-tab="login">Sign In</button>
        <button type="button" class="chip-btn ${defaultTab === "register" ? "active" : ""}" data-auth-tab="register">Create Account</button>
      </div>

      <form id="loginForm" class="form-grid ${defaultTab === "login" ? "" : "hidden"}">
        <div>
          <label class="field-label">Email or 10-Digit Phone</label>
          <input type="text" class="field-input" id="loginIdentifier" placeholder="you@example.com" required />
        </div>
        <div>
          <label class="field-label">Password</label>
          <input type="password" class="field-input" id="loginPassword" placeholder="Minimum 6 characters" required />
        </div>
        <button type="submit" class="btn btn-primary btn-lg">Sign In</button>
      </form>

      <form id="registerForm" class="form-grid ${defaultTab === "register" ? "" : "hidden"}">
        <div class="form-grid-2">
          <div>
            <label class="field-label">Full Name</label>
            <input type="text" class="field-input" id="regName" required />
          </div>
          <div>
            <label class="field-label">Phone (Optional)</label>
            <input type="tel" class="field-input" id="regPhone" maxlength="10" placeholder="9876543210" />
          </div>
        </div>
        <div class="form-grid-2">
          <div>
            <label class="field-label">Email</label>
            <input type="email" class="field-input" id="regEmail" required />
          </div>
          <div>
            <label class="field-label">Password</label>
            <input type="password" class="field-input" id="regPassword" minlength="6" required />
          </div>
        </div>
        <button type="submit" class="btn btn-primary btn-lg">Create Account</button>
      </form>
    `
    );
  }

  // ---------------------------------------------------------------------------
  // Checkout Flow
  // ---------------------------------------------------------------------------
  async function openCheckoutModal() {
    closeCartDrawer();
    const { addresses } = await api("/api/addresses");
    state.savedAddresses = addresses;
    if (!state.selectedAddressId && addresses.length) {
      state.selectedAddressId = addresses[0].id;
    }
    const activeAddr = addresses.find((a) => a.id === Number(state.selectedAddressId)) || addresses[0];
    const activePin = activeAddr?.pincode || state.deliveryPincode || "";
    if (activePin) state.deliveryPincode = activePin;

    const pinQs = activePin && /^[1-9]\d{5}$/.test(activePin) ? `&pincode=${encodeURIComponent(activePin)}` : "";
    const cartData = await api(`/api/cart?payment_method=${encodeURIComponent(state.checkoutPayment)}${pinQs}`);
    state.cart = cartData;
    updateHeaderBadges();
    if (!cartData.items.length) {
      renderCartDrawer();
      toast("Your bag is empty.", "error");
      return;
    }

    const renderBody = (addrs, showNewAddrForm = !addrs.length) => {
      const c = state.cart;
      return `
        <div style="display:flex; flex-direction:column; gap:16px;">
          <div>
            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:8px;">
              <h4>1. Delivery Address</h4>
              ${addrs.length ? `<button type="button" class="btn-link" id="toggleNewAddrBtn">${showNewAddrForm ? "Use Saved Address" : "+ Add New Address"}</button>` : ""}
            </div>

            <div id="savedAddrList" class="${showNewAddrForm ? "hidden" : ""}" style="display:grid; gap:8px;">
              ${addrs
                .map(
                  (a) => `
                <label class="return-option-card ${Number(state.selectedAddressId) === a.id ? "active" : ""}" style="display:block;">
                  <div style="display:flex; justify-content:space-between; align-items:center;">
                    <span><input type="radio" name="selectedAddress" value="${a.id}" ${Number(state.selectedAddressId) === a.id ? "checked" : ""} /> <strong>${esc(a.full_name)}</strong> (${esc(a.address_type)})</span>
                    <span class="muted-text">${esc(a.phone)}</span>
                  </div>
                  <div class="muted-text" style="margin-top:4px;">${esc(a.house)}, ${esc(a.street)}${a.landmark ? `, ${esc(a.landmark)}` : ""}, ${esc(a.city)}, ${esc(a.state)} - <strong>${esc(a.pincode)}</strong></div>
                </label>`
                )
                .join("")}
            </div>

            <form id="newAddrForm" class="form-grid ${showNewAddrForm ? "" : "hidden"}" style="background:#fafafc; padding:14px; border-radius:10px; border:1px solid var(--border);">
              <div class="form-grid-2">
                <div><label class="field-label">Full Name</label><input class="field-input" id="addrName" value="${esc(state.user ? state.user.name : "")}" required /></div>
                <div><label class="field-label">10-Digit Phone</label><input class="field-input" id="addrPhone" maxlength="10" value="${esc(state.user ? state.user.phone || "" : "")}" required /></div>
              </div>
              <div class="form-grid-2">
                <div><label class="field-label">House / Flat No.</label><input class="field-input" id="addrHouse" required /></div>
                <div><label class="field-label">Road / Area / Colony</label><input class="field-input" id="addrStreet" required /></div>
              </div>
              <div class="form-grid-2">
                <div><label class="field-label">6-Digit Pincode</label><input class="field-input" id="addrPincode" maxlength="6" required /></div>
                <div><label class="field-label">City</label><input class="field-input" id="addrCity" required /></div>
              </div>
              <div class="form-grid-2">
                <div><label class="field-label">State</label><input class="field-input" id="addrState" required /></div>
                <div><label class="field-label">Address Type</label><select class="field-input" id="addrType"><option>Home</option><option>Work</option><option>Other</option></select></div>
              </div>
              <button type="submit" class="btn btn-secondary btn-sm">Save Address</button>
            </form>
          </div>

          <div>
            <h4 style="margin-bottom:8px;">2. Payment Method</h4>
            <div style="display:grid; gap:8px;">
              <label class="return-option-card ${state.checkoutPayment === "UPI" ? "active" : ""}">
                <input type="radio" name="payMethod" value="UPI" ${state.checkoutPayment === "UPI" ? "checked" : ""} />
                <strong>UPI (GPay / PhonePe / Paytm)</strong>
                <span class="delivery-pill" style="background:var(--brand-soft); color:var(--brand-dark); margin-left:6px;">Scan Seller UPI QR</span>
              </label>
              <label class="return-option-card ${state.checkoutPayment === "COD" ? "active" : ""}">
                <input type="radio" name="payMethod" value="COD" ${state.checkoutPayment === "COD" ? "checked" : ""} />
                <strong>Cash on Delivery (COD)</strong> — Pay when order arrives
              </label>
              <label class="return-option-card ${state.checkoutPayment === "CARD" ? "active" : ""}">
                <input type="radio" name="payMethod" value="CARD" ${state.checkoutPayment === "CARD" ? "checked" : ""} />
                <strong>Credit / Debit Card</strong>
              </label>
            </div>
            <div id="checkoutUpiBox" class="${state.checkoutPayment === "UPI" ? "" : "hidden"}">${renderCheckoutUpiHtml(c)}</div>
          </div>

          <div class="detail-card" style="padding:14px; background:#fafafc;" id="checkoutPriceBreakdown">
            ${renderCheckoutBreakdownHtml(c)}
          </div>

          <button type="button" class="btn btn-primary btn-lg" id="placeOrderBtn">${
            state.checkoutPayment === "UPI" ? `Proceed to Pay · ${inr(c.total_payable)}` : `Place Order · ${inr(c.total_payable)}`
          }</button>
        </div>
      `;
    };

    openModal("Checkout & Payment", renderBody(addresses));
  }

  function renderCheckoutBreakdownHtml(c) {
    return `
      <div class="price-breakdown" style="margin-bottom:0;">
        <div class="price-breakdown-row"><span>Items (${c.item_count})</span><span>${inr(c.selling_total - c.return_type_discount)}</span></div>
        <div class="price-breakdown-row"><span>Packaging Price</span><span>${inr(c.packaging_fee ?? 21.75)}</span></div>
        <div class="price-breakdown-row"><span>Delivery Fee${c.delivery_pincode ? ` (PIN ${esc(c.delivery_pincode)})` : ""}</span><span>${formatDeliveryFeeValue(c)}</span></div>
        <div class="price-breakdown-row" style="font-weight:800; font-size:1.1rem; border-top:1px solid var(--border); padding-top:6px;">
          <span>Total Payable</span><span id="checkoutPayableAmount">${inr(c.total_payable)}</span>
        </div>
      </div>
    `;
  }

  async function syncCheckoutPricingUI(pincodeOverride) {
    if (pincodeOverride !== undefined) {
      state.deliveryPincode = String(pincodeOverride || "").trim();
    }
    await refreshCart(state.checkoutPayment, state.deliveryPincode);
    if (!state.cart) return;
    const bdEl = $("checkoutPriceBreakdown");
    if (bdEl) bdEl.innerHTML = renderCheckoutBreakdownHtml(state.cart);
    const upiBox = $("checkoutUpiBox");
    if (upiBox) {
      upiBox.classList.toggle("hidden", state.checkoutPayment !== "UPI");
      upiBox.innerHTML = state.checkoutPayment === "UPI" ? renderCheckoutUpiHtml(state.cart) : "";
    }
    const btn = $("placeOrderBtn");
    if (btn) {
      btn.textContent =
        state.checkoutPayment === "UPI"
          ? `Proceed to Pay · ${inr(state.cart.total_payable)}`
          : `Place Order · ${inr(state.cart.total_payable)}`;
    }
  }

  function renderCheckoutUpiHtml(c) {
    const list = (c && Array.isArray(c.upi_payments) ? c.upi_payments : []);
    if (!list.length) return "";
    return `
      <div class="upi-qr-box">
        ${list
          .map((p) =>
            p.available
              ? `
            <div class="upi-qr-card">
              <img src="${esc(p.qr_data_uri)}" alt="UPI QR for ${esc(p.shop_name)}" class="upi-qr-img" />
              <div style="flex:1; min-width:180px;">
                <div style="font-weight:700; margin-bottom:4px;">Scan &amp; Pay ${inr(p.amount)}</div>
                <div class="muted-text">Seller: <strong>${esc(p.shop_name)}</strong></div>
                <div class="muted-text" style="margin:4px 0 8px;">UPI ID: <code>${esc(p.upi_id)}</code> <button type="button" class="btn-link" style="font-size:0.8rem;" data-copy-upi="${esc(p.upi_id)}">Copy</button></div>
                <div class="muted-text" style="font-size:0.8rem;">Amount <strong>${inr(p.amount)}</strong> is pre-attached in this QR. Click below to place order &amp; confirm payment.</div>
              </div>
            </div>`
              : `<div class="muted-text" style="color:var(--red);">${esc(p.reason)}</div>`
          )
          .join("")}
      </div>
    `;
  }

  function openUpiPaymentModal(order) {
    const list = Array.isArray(order.upi_payments) && order.upi_payments.length
      ? order.upi_payments
      : order.upi_payment
        ? [order.upi_payment]
        : [];
    const available = list.filter((p) => p && p.available);
    openModal(
      "Scan & Pay Online (UPI)",
      `
      <div style="text-align:center; padding:8px 4px;">
        <p class="muted-text" style="margin-bottom:12px;">Order <code>${esc(order.order_number)}</code> created · Total Payable: <strong style="color:var(--brand-dark);">${inr(order.total_payable)}</strong></p>
        ${
          available.length
            ? available
                .map(
                  (p) => `
              <div class="detail-card" style="background:#fff9f5; margin-bottom:14px;">
                <img src="${esc(p.qr_data_uri)}" alt="UPI QR Code" class="upi-qr-modal-img" />
                <div style="margin-top:10px; font-weight:800; font-size:1.15rem; color:var(--brand-dark);">Pay ${inr(p.amount)}</div>
                <div class="muted-text" style="margin-top:4px;">To <strong>${esc(p.shop_name)}</strong></div>
                <div style="margin:6px 0 12px;">UPI ID: <code>${esc(p.upi_id)}</code> <button type="button" class="btn btn-sm btn-secondary" data-copy-upi="${esc(p.upi_id)}">Copy UPI ID</button></div>
                <a href="${esc(p.upi_uri)}" class="btn btn-outline btn-sm">📲 Open UPI App</a>
              </div>`
                )
                .join("")
            : `<p class="muted-text" style="color:var(--red);">Seller UPI ID unavailable for this order.</p>`
        }
        <div style="display:flex; gap:10px; justify-content:center; flex-wrap:wrap; margin-top:10px;">
          <button type="button" class="btn btn-primary" id="confirmUpiPaidBtn">✔ I Have Paid — Confirm &amp; Track</button>
          <button type="button" class="btn btn-outline" id="upiViewBillBtn">🧾 View / Print Bill</button>
          <button type="button" class="btn btn-secondary" id="deferUpiPaidBtn">View Orders</button>
        </div>
      </div>
    `
    );

    $("confirmUpiPaidBtn")?.addEventListener("click", async () => {
      try {
        await api(`/api/orders/${order.id}/confirm-payment`, { method: "POST", body: {} });
        closeModal();
        toast("UPI payment confirmed!");
        navigateTo("#orders");
      } catch (err) {
        toast(err.message, "error");
      }
    });
    $("upiViewBillBtn")?.addEventListener("click", () => openInvoiceModal(order));
    $("deferUpiPaidBtn")?.addEventListener("click", () => {
      closeModal();
      navigateTo("#orders");
    });
  }

  function openInvoiceModal(order) {
    const addr = order.shipping_address || {};
    const addrLines = [
      addr.house,
      addr.street,
      addr.landmark ? `Near ${addr.landmark}` : "",
      [addr.city, addr.state].filter(Boolean).join(", "),
      addr.pincode ? `PIN - ${addr.pincode}` : "",
    ]
      .filter(Boolean)
      .join(", ");

    const sellers = Array.from(
      new Set(
        (order.items || [])
          .map((it) => it.seller_shop_name)
          .filter(Boolean)
      )
    );
    const soldBy = sellers.length ? sellers.join(", ") : "TANVIR DRESSES Verified Supplier";
    const orderDate = (order.created_at || "").slice(0, 10);

    openModal(
      `Bill / Invoice — #${order.order_number}`,
      `
      <div class="invoice-sheet" id="invoiceSheet">
        <div class="invoice-header">
          <div>
            <div class="invoice-brand">TANVIR DRESSES</div>
            <div class="muted-text">Order Retail Bill &amp; Summary</div>
          </div>
          <div style="text-align:right;">
            <div style="font-weight:800; font-size:0.95rem;">Invoice #INV-${esc(order.order_number)}</div>
            <div class="muted-text">Order: <code>${esc(order.order_number)}</code> · Date: ${esc(orderDate)}</div>
            <div style="margin-top:4px;">
              <span class="status-pill ${esc(order.status)}">${esc(order.status)}</span>
              <span class="muted-text" style="margin-left:6px;">${esc(order.payment_method)} · <strong>${esc(order.payment_status)}</strong></span>
            </div>
          </div>
        </div>

        <div class="invoice-meta-grid">
          <div class="invoice-meta-box">
            <div class="invoice-meta-label">Billed &amp; Delivered To</div>
            <div style="font-weight:700;">${esc(order.customer_name)}</div>
            <div class="muted-text">Phone: ${esc(order.customer_phone)}</div>
            <div class="muted-text">${esc(addrLines)}</div>
          </div>
          <div class="invoice-meta-box">
            <div class="invoice-meta-label">Sold By &amp; Dispatch</div>
            <div style="font-weight:700;">${esc(soldBy)}</div>
            <div class="muted-text">Est. Delivery: ${esc(order.estimated_delivery || "Standard Dispatch")}</div>
          </div>
        </div>

        <table class="invoice-table">
          <thead>
            <tr>
              <th>Item Details</th>
              <th style="text-align:center;">Qty</th>
              <th style="text-align:right;">Rate</th>
              <th style="text-align:right;">Amount</th>
            </tr>
          </thead>
          <tbody>
            ${(order.items || [])
              .map(
                (it) => `
              <tr>
                <td>
                  <div style="font-weight:600;">${esc(it.product_title)}</div>
                  <div class="muted-text" style="font-size:0.78rem;">Code: ${esc(it.product_code)} · Size: ${esc(it.size)}${it.color ? ` · ${esc(it.color)}` : ""}${it.seller_shop_name ? ` · Seller: ${esc(it.seller_shop_name)}` : ""}</div>
                </td>
                <td style="text-align:center;">${it.quantity}</td>
                <td style="text-align:right;">${inr(it.unit_effective_price)}</td>
                <td style="text-align:right; font-weight:700;">${inr(it.line_total)}</td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>

        <div class="invoice-totals">
          <div class="price-breakdown" style="margin-bottom:0;">
            <div class="price-breakdown-row"><span>Items Subtotal</span><span>${inr(order.subtotal)}</span></div>
            <div class="price-breakdown-row"><span>Packaging Price</span><span>${inr(order.packaging_fee || 0)}</span></div>
            <div class="price-breakdown-row"><span>Delivery Fee${addr.pincode ? ` (PIN ${esc(addr.pincode)})` : ""}</span><span>${inr(order.delivery_fee || 0)}</span></div>
            <div class="price-breakdown-row invoice-grand-row">
              <span>Grand Total (${esc(order.payment_status)})</span>
              <span>${inr(order.total_payable)}</span>
            </div>
          </div>
        </div>

        <div class="invoice-footer muted-text">
          This is a computer-generated order bill from TANVIR DRESSES and requires no physical signature.
        </div>

        <div class="invoice-actions no-print">
          <button type="button" class="btn btn-primary" id="printInvoiceBtn">🖨 Print / Save as PDF</button>
          <button type="button" class="btn btn-secondary" id="closeInvoiceBtn">Close</button>
        </div>
      </div>
    `,
      { wide: true }
    );

    document.body.classList.add("printing-invoice");
    $("printInvoiceBtn")?.addEventListener("click", () => window.print());
    $("closeInvoiceBtn")?.addEventListener("click", closeModal);
  }

  // ---------------------------------------------------------------------------
  // Wishlist & Orders Views
  // ---------------------------------------------------------------------------
  async function openWishlistView() {
    showView("viewWishlist");
    const data = await api("/api/wishlist");
    const grid = $("wishlistGrid");
    const items = data.items || [];
    if (!items.length) {
      grid.innerHTML = `
        <div class="empty-state" style="grid-column:1 / -1;">
          <div class="empty-emoji">♡</div>
          <h3>Your Wishlist is Empty</h3>
          <p class="muted-text">Tap the heart icon on any product to save it here.</p>
          <button type="button" class="btn btn-primary" data-nav="home">Browse Products</button>
        </div>
      `;
      return;
    }
    grid.innerHTML = items.map(renderProductCard).join("");
  }

  function statusClass(val) {
    return String(val || "").replace(/[^a-zA-Z0-9_-]/g, "");
  }

  function openCancelOrderModal(order) {
    const isPaid = order.payment_status === "Paid";
    openModal(
      `Cancel Order #${order.order_number}`,
      `
      <form id="cancelOrderForm" data-order-id="${order.id}" class="form-grid">
        <div class="detail-card" style="background:#fafafc;">
          <div><strong>${order.items.length} item(s)</strong> · Order Total: <strong>${inr(order.total_payable)}</strong></div>
          <div class="muted-text" style="margin-top:4px;">Payment: ${esc(order.payment_method)} (${esc(order.payment_status)})</div>
        </div>

        ${
          isPaid
            ? `
              <div class="refund-banner">
                <strong>Refund Information:</strong> You paid <strong>${inr(order.total_payable)}</strong> online. Since payment goes directly to the seller, enter your UPI ID below so the seller sends a full refund within 3–5 business days.
              </div>
              <div>
                <label class="field-label">Your Refund UPI ID *</label>
                <input type="text" class="field-input" id="cancelRefundUpi" placeholder="e.g. yourname@okicici or 9876543210@ybl" required />
              </div>`
            : `
              <div class="refund-banner neutral">
                <strong>No Refund Needed:</strong> No money was collected for this ${esc(order.payment_method)} (${esc(order.payment_status)}) order. Cancelling will release your order immediately at ₹0 charge.
              </div>`
        }

        <div>
          <label class="field-label">Reason for Cancellation *</label>
          <select class="field-input" id="cancelReason" required>
            <option value="Ordered by mistake">Ordered by mistake</option>
            <option value="Need a different size or color">Need a different size or color</option>
            <option value="Delivery taking too long">Delivery taking too long</option>
            <option value="Need to change delivery address">Need to change delivery address</option>
            <option value="Found a better alternative">Found a better alternative</option>
          </select>
        </div>

        <div>
          <label class="field-label">Additional Notes (Optional)</label>
          <textarea class="field-input" id="cancelNotes" rows="2" placeholder="Any extra note for the seller..."></textarea>
        </div>

        <div style="display:flex; gap:10px; justify-content:flex-end; flex-wrap:wrap;">
          <button type="button" class="btn btn-secondary" data-close-modal="1">Keep Order</button>
          <button type="submit" class="btn btn-danger-outline">Confirm Cancellation</button>
        </div>
      </form>
      `
    );
  }

  function openReturnItemModal(order, item) {
    const isDefectOnly = item.return_type === "defect_only";
    const reasons = isDefectOnly
      ? [
          "Defective / Damaged product received",
          "Wrong item / wrong size delivered",
          "Parts / items missing from package",
        ]
      : [
          "Size / Fit does not match",
          "Quality / fabric not as expected",
          "Defective / Damaged product received",
          "Wrong item / wrong size delivered",
          "Product looks different from photos",
        ];

    openModal(
      `Return & Refund — #${order.order_number}`,
      `
      <form id="returnItemForm" data-order-id="${order.id}" data-item-id="${item.id}" class="form-grid">
        <div class="detail-card" style="background:#fafafc; display:flex; gap:12px; align-items:center;">
          <img src="${esc(item.product_image)}" alt="" style="width:52px; height:64px; object-fit:cover; border-radius:8px;" />
          <div>
            <strong>${esc(item.product_title)}</strong>
            <div class="muted-text">Size: ${esc(item.size)} · Color: ${esc(item.color)} · Qty: ${item.quantity}</div>
            <div>Item Refund Amount: <strong>${inr(item.line_total)}</strong></div>
          </div>
        </div>

        ${
          isDefectOnly
            ? `<div class="refund-banner">This item was bought under <strong>Wrong / Defect Only</strong> return protection — only wrong, damaged, or defective reasons are eligible.</div>`
            : `<div class="refund-banner completed"><strong>7-Day Easy Return:</strong> Once approved and picked up by the seller, <strong>${inr(item.line_total)}</strong> will be refunded directly to your UPI ID.</div>`
        }

        <div>
          <label class="field-label">Reason for Return *</label>
          <select class="field-input" id="returnReason" required>
            ${reasons.map((r) => `<option value="${esc(r)}">${esc(r)}</option>`).join("")}
          </select>
        </div>

        <div>
          <label class="field-label">Your Refund UPI ID *</label>
          <input type="text" class="field-input" id="returnRefundUpi" placeholder="e.g. yourname@oksbi or 9876543210@ybl" required />
          <div class="muted-text" style="font-size:0.78rem; margin-top:4px;">Required for both Prepaid UPI and Cash on Delivery (COD) returns so the seller can send your refund via UPI.</div>
        </div>

        <div>
          <label class="field-label">Pickup Note / Issue Details (Optional)</label>
          <textarea class="field-input" id="returnNotes" rows="2" placeholder="Describe any defect or pickup preference..."></textarea>
        </div>

        <div style="display:flex; gap:10px; justify-content:flex-end;">
          <button type="button" class="btn btn-secondary" data-close-modal="1">Cancel</button>
          <button type="submit" class="btn btn-primary">Submit Return Request</button>
        </div>
      </form>
      `
    );
  }

  function openExchangeItemModal(order, item) {
    const sizes = Array.isArray(item.available_sizes) && item.available_sizes.length ? item.available_sizes : [item.size || "Free Size"];
    const colors = Array.isArray(item.available_colors) && item.available_colors.length ? item.available_colors : [item.color || "Standard"];

    openModal(
      `Exchange Item — #${order.order_number}`,
      `
      <form id="exchangeItemForm" data-order-id="${order.id}" data-item-id="${item.id}" class="form-grid">
        <div class="detail-card" style="background:#fafafc; display:flex; gap:12px; align-items:center;">
          <img src="${esc(item.product_image)}" alt="" style="width:52px; height:64px; object-fit:cover; border-radius:8px;" />
          <div>
            <strong>${esc(item.product_title)}</strong>
            <div class="muted-text">Current Variant: Size <strong>${esc(item.size)}</strong> · Color <strong>${esc(item.color)}</strong></div>
            <div class="muted-text">No extra payment needed for direct size/color replacement.</div>
          </div>
        </div>

        <div class="form-grid-2">
          <div>
            <label class="field-label">Select New Size *</label>
            <select class="field-input" id="exchangeSize" required>
              ${sizes.map((s) => `<option value="${esc(s)}" ${s === item.size ? "selected" : ""}>${esc(s)}${s === item.size ? " (Current)" : ""}</option>`).join("")}
            </select>
          </div>
          <div>
            <label class="field-label">Select New Color *</label>
            <select class="field-input" id="exchangeColor" required>
              ${colors.map((c) => `<option value="${esc(c)}" ${c === item.color ? "selected" : ""}>${esc(c)}${c === item.color ? " (Current)" : ""}</option>`).join("")}
            </select>
          </div>
        </div>

        <div>
          <label class="field-label">Reason for Exchange *</label>
          <select class="field-input" id="exchangeReason" required>
            <option value="Need a different size">Need a different size (Too tight / loose)</option>
            <option value="Need a different color">Need a different color</option>
            <option value="Wrong size or color delivered">Wrong size or color delivered</option>
            <option value="Damaged / Defective item — replacement">Damaged / Defective item — want replacement</option>
          </select>
        </div>

        <div>
          <label class="field-label">Notes for Seller (Optional)</label>
          <textarea class="field-input" id="exchangeNotes" rows="2" placeholder="Any extra instructions..."></textarea>
        </div>

        <div style="display:flex; gap:10px; justify-content:flex-end;">
          <button type="button" class="btn btn-secondary" data-close-modal="1">Cancel</button>
          <button type="submit" class="btn btn-primary">Request Exchange</button>
        </div>
      </form>
      `
    );
  }

  async function openOrdersView() {
    showView("viewOrders");
    const data = await api("/api/orders");
    const list = $("ordersList");
    const orders = data.orders || [];
    state.orders = orders;
    if (!orders.length) {
      list.innerHTML = `
        <div class="empty-state">
          <div class="empty-emoji">📦</div>
          <h3>No Orders Yet</h3>
          <p class="muted-text">Once you place an order, you can track dispatch and delivery status here.</p>
          <button type="button" class="btn btn-primary" data-nav="home">Shop Now</button>
        </div>
      `;
      return;
    }

    const stepsOrder = ["Placed", "Packed", "Shipped", "Delivered"];
    list.innerHTML = orders
      .map((o) => {
        const doneSteps = new Set((o.tracking_steps || []).map((t) => t.step));
        const canCancel = o.status === "Placed" || o.status === "Packed";
        const ordClass = statusClass(o.status);
        const payClass = statusClass(o.payment_status);

        let refundHtml = "";
        if (o.refund_info) {
          if (o.refund_info.status === "Completed") {
            refundHtml = `
              <div class="refund-banner completed">
                ✔ <strong>Refund Completed:</strong> ${inr(o.refund_info.amount)} sent ${o.refund_info.upi_id ? `to <code>${esc(o.refund_info.upi_id)}</code>` : "by seller"}${o.refund_info.reference ? ` · Ref: <code>${esc(o.refund_info.reference)}</code>` : ""}.
              </div>`;
          } else {
            refundHtml = `
              <div class="refund-banner">
                ⏳ <strong>Refund Initiated:</strong> Seller will refund <strong>${inr(o.refund_info.amount)}</strong>${o.refund_info.upi_id ? ` directly to <code>${esc(o.refund_info.upi_id)}</code>` : ""} within 3–5 business days.
              </div>`;
          }
        } else if (o.status === "Cancelled") {
          refundHtml = `<div class="refund-banner neutral">Order cancelled — ₹0 collected (unpaid order) and product stock restored.</div>`;
        }

        const reqNotes = (o.requests || [])
          .filter((r) => r.request_type !== "cancel")
          .map((r) => {
            const detail =
              r.request_type === "exchange"
                ? `Exchange → <strong>${esc(r.exchange_size)}${r.exchange_color ? ` / ${esc(r.exchange_color)}` : ""}</strong>`
                : `Return (${inr(r.refund_amount)} refund)`;
            return `<div class="muted-text" style="font-size:0.82rem; margin:4px 0;">• ${detail}: <strong>${esc(r.status)}</strong> — ${esc(r.reason)}</div>`;
          })
          .join("");

        return `
        <article class="order-card">
          <div class="order-card-head">
            <div>
              <strong>Order #${esc(o.order_number)}</strong>
              <span class="muted-text"> · ${esc(o.created_at.slice(0, 10))} · ${esc(o.payment_method)}</span>
              <span class="status-pill ${payClass}" style="margin-left:6px; font-size:0.75rem;">${esc(o.payment_status)}</span>
            </div>
            <div style="display:flex; align-items:center; gap:10px;">
              <span class="status-pill ${ordClass}">${esc(o.status)}</span>
            </div>
          </div>

          ${
            o.status !== "Cancelled"
              ? `<div class="stepper">
                  ${stepsOrder
                    .map((st) => `<div class="step-node ${doneSteps.has(st) ? "done" : ""}">${doneSteps.has(st) ? "✔ " : ""}${st}</div>`)
                    .join("")}
                </div>`
              : ""
          }
          ${refundHtml}
          ${reqNotes ? `<div style="margin-bottom:10px;">${reqNotes}</div>` : ""}

          <div style="display:grid; gap:10px;">
            ${o.items
              .map((it) => {
                const isDelivered = it.item_status === "Delivered";
                return `
                  <div class="order-item-row">
                    <div style="display:flex; gap:12px; align-items:center; flex:1; min-width:220px;">
                      <img src="${esc(it.product_image)}" alt="${esc(it.product_title)}" style="width:56px; height:68px; object-fit:cover; border-radius:8px;" />
                      <div style="flex:1;">
                        <div style="font-weight:600;">${esc(it.product_title)}</div>
                        <div class="muted-text">Size: <strong>${esc(it.size)}</strong>${it.color ? ` · Color: <strong>${esc(it.color)}</strong>` : ""} · Qty: ${it.quantity} · Status: <strong>${esc(it.item_status)}</strong></div>
                      </div>
                    </div>
                    <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
                      <strong>${inr(it.line_total)}</strong>
                      ${
                        isDelivered
                          ? `
                            <button type="button" class="btn btn-sm btn-outline" data-exchange-item="${it.id}" data-order-id="${o.id}">🔄 Exchange</button>
                            <button type="button" class="btn btn-sm btn-secondary" data-return-item="${it.id}" data-order-id="${o.id}">↩ Return</button>
                          `
                          : ""
                      }
                    </div>
                  </div>`;
              })
              .join("")}
          </div>

          <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px; margin-top:14px; padding-top:12px; border-top:1px solid #f0f1f6;">
            <div class="muted-text">Deliver to: <strong>${esc(o.customer_name)}</strong> (${esc(o.shipping_address.city || "")} ${esc(o.shipping_address.pincode || "")}) · Est: ${esc(o.estimated_delivery)}</div>
            <div style="display:flex; align-items:center; gap:10px; flex-wrap:wrap;">
              <strong>Total: ${inr(o.total_payable)}</strong>
              <button type="button" class="btn btn-sm btn-secondary" data-view-bill="${o.id}">🧾 View / Print Bill</button>
              ${
                o.payment_method === "UPI" && o.payment_status !== "Paid" && !["Cancelled", "Refund Initiated", "Refunded"].includes(o.status) && o.payment_status !== "Cancelled" && o.upi_payment?.available
                  ? `<button type="button" class="btn btn-sm btn-primary" data-pay-order="${o.id}">📲 Pay via UPI QR</button>`
                  : ""
              }
              ${canCancel ? `<button type="button" class="btn btn-sm btn-danger-outline" data-cancel-order="${o.id}">Cancel Order</button>` : ""}
            </div>
          </div>
        </article>`;
      })
      .join("");
  }

  // ---------------------------------------------------------------------------
  // Global Event Wiring
  // ---------------------------------------------------------------------------
  let searchTimer = null;

  function wireEvents() {
    window.addEventListener("hashchange", handleRoute);

    // Search input + live suggestions
    const searchInput = $("searchInput");
    const clearBtn = $("clearSearchBtn");
    const dropdown = $("searchDropdown");

    searchInput.addEventListener("input", () => {
      const val = searchInput.value.trim();
      clearBtn.classList.toggle("hidden", !val);
      clearTimeout(searchTimer);
      searchTimer = setTimeout(async () => {
        if (!val) {
          dropdown.classList.add("hidden");
          state.filters.q = "";
          await loadProducts();
          return;
        }
        try {
          const res = await api(`/api/products?q=${encodeURIComponent(val)}&limit=5`);
          if (res.products.length) {
            dropdown.innerHTML = res.products
              .map(
                (p) => `
              <div class="search-suggest-item" data-open-product="${p.id}">
                <img src="${esc(p.images[0])}" alt="" />
                <div>
                  <div style="font-weight:600; font-size:0.88rem;">${esc(p.title)}</div>
                  <div class="muted-text">${inr(p.price)} · ${esc(p.subcategory)}</div>
                </div>
              </div>`
              )
              .join("");
            dropdown.classList.remove("hidden");
          } else {
            dropdown.classList.add("hidden");
          }
        } catch {
          dropdown.classList.add("hidden");
        }
      }, 220);
    });

    searchInput.addEventListener("keydown", async (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        dropdown.classList.add("hidden");
        state.filters.q = searchInput.value.trim();
        showView("viewHome");
        await loadProducts();
      }
    });

    clearBtn.addEventListener("click", async () => {
      searchInput.value = "";
      clearBtn.classList.add("hidden");
      dropdown.classList.add("hidden");
      state.filters.q = "";
      await loadProducts();
    });

    document.addEventListener("click", (e) => {
      if (!$("searchWrap").contains(e.target)) {
        dropdown.classList.add("hidden");
      }
    });

    // Header actions
    $("brandLogo").addEventListener("click", (e) => {
      e.preventDefault();
      resetAllFilters();
      navigateTo("#home");
    });
    $("navOrdersBtn").addEventListener("click", () => navigateTo("#orders"));
    $("navWishlistBtn").addEventListener("click", () => navigateTo("#wishlist"));
    $("navProfileBtn").addEventListener("click", () => openAuthModal("login"));
    $("navCartBtn").addEventListener("click", openCartDrawer);

    $("heroShopBtn").addEventListener("click", () => {
      $("catalogAnchor").scrollIntoView({ behavior: "smooth" });
    });

    $("closeCartBtn").addEventListener("click", closeCartDrawer);
    $("cartDrawerBackdrop").addEventListener("click", closeCartDrawer);
    $("closeModalBtn").addEventListener("click", closeModal);
    $("modalBackdrop").addEventListener("click", (e) => {
      if (e.target === $("modalBackdrop")) closeModal();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        closeCartDrawer();
        closeModal();
      }
    });

    // Sidebar filter controls
    $("clearFiltersBtn").addEventListener("click", resetAllFilters);
    $("emptyResetBtn").addEventListener("click", resetAllFilters);
    $("mobileFilterToggle").addEventListener("click", () => {
      $("filterSidebar").classList.toggle("open");
    });

    $("applyPriceBtn").addEventListener("click", () => {
      state.filters.min_price = $("minPriceInput").value;
      state.filters.max_price = $("maxPriceInput").value;
      loadProducts();
    });

    $("mTrustedCheck").addEventListener("change", (e) => {
      state.filters.m_trusted = e.target.checked;
      loadProducts();
    });
    $("codCheck").addEventListener("change", (e) => {
      state.filters.cod = e.target.checked;
      loadProducts();
    });
    $("sortSelect").addEventListener("change", (e) => {
      state.filters.sort = e.target.value;
      loadProducts();
    });

    // Delegated clicks across the app
    document.addEventListener("click", async (e) => {
      const target = e.target.closest("[data-cat], [data-subcat], [data-min], [data-rating], [data-discount], [data-clear-chip], [data-open-product], [data-toggle-wish], [data-quick-add], [data-nav], [data-return-type], [data-pick-size], [data-pick-color], [data-pick-image], [data-step-image], [data-helpful-review], [data-remove-cart], [data-cart-qty], [data-toggle-cart-return], [data-cancel-order], [data-return-item], [data-exchange-item], [data-pay-order], [data-view-bill], [data-copy-upi], [data-auth-tab], [data-close-modal]");

      if (target?.dataset.closeModal) {
        closeModal();
        return;
      }

      // Simple ID-targeted actions
      const btnId = e.target.id;
      if (btnId === "clearSellerFilterBtn") {
        state.filters.seller_id = "";
        state.filters.seller_name = "";
        await loadProducts();
        return;
      }
      if (btnId === "emptyCartShopBtn") {
        closeCartDrawer();
        navigateTo("#home");
        return;
      }
      if (btnId === "openCheckoutBtn") {
        await openCheckoutModal();
        return;
      }
      if (btnId === "toggleNewAddrBtn") {
        $("savedAddrList").classList.toggle("hidden");
        $("newAddrForm").classList.toggle("hidden");
        const showingNew = !$("newAddrForm").classList.contains("hidden");
        e.target.textContent = showingNew ? "Use Saved Address" : "+ Add New Address";
        if (showingNew) {
          await syncCheckoutPricingUI($("addrPincode")?.value.trim() || "");
        } else {
          const picked = (state.savedAddresses || []).find((a) => a.id === Number(state.selectedAddressId));
          await syncCheckoutPricingUI(picked?.pincode || "");
        }
        return;
      }
      if (btnId === "placeOrderBtn") {
        await submitCheckoutOrder();
        return;
      }
      if (btnId === "detailAddCartBtn" || btnId === "detailBuyNowBtn") {
        const { data, size, color, returnType } = state.detail;
        try {
          state.cart = await api("/api/cart", {
            method: "POST",
            body: {
              product_id: data.product.id,
              size,
              color,
              return_type: returnType,
              quantity: 1,
            },
          });
          updateHeaderBadges();
          if (btnId === "detailBuyNowBtn") {
            await openCheckoutModal();
          } else {
            toast("Added to your bag!");
            openCartDrawer({ skipRefresh: true });
          }
        } catch (err) {
          toast(err.message, "error");
        }
        return;
      }
      if (btnId === "detailWishBtn") {
        await toggleWishlist(state.detail.data.product.id);
        renderProductDetail();
        return;
      }
      if (btnId === "detailShareBtn") {
        const url = window.location.href;
        navigator.clipboard?.writeText(url).catch(() => {});
        toast("Product link copied to clipboard!");
        return;
      }
      if (btnId === "checkPincodeBtn") {
        const pin = $("pincodeInput").value.trim();
        if (!pin) {
          $("pincodeResult").innerHTML = `<span style="color:var(--red);">Enter a valid 6-digit Indian pincode.</span>`;
          return;
        }
        $("pincodeResult").innerHTML = `<span class="muted-text">Checking delivery for ${esc(pin)}...</span>`;
        try {
          const info = await resolvePincodeDetails(pin);
          state.deliveryPincode = info.pincode;
          if (state.cart?.items?.length) {
            await refreshCart(state.checkoutPayment, info.pincode);
          }
          const covers =
            Array.isArray(info.post_offices) && info.post_offices.length > 1
              ? `<div class="muted-text" style="margin-top:4px; font-size:12px;">Post Offices: ${esc(info.post_offices.join(", "))}</div>`
              : "";
          const feeLabel = Number(info.delivery_fee || 0) > 0 ? `${inr(info.delivery_fee)} (${esc(info.delivery_zone || "Standard")})` : "FREE";
          $("pincodeResult").innerHTML = `<span style="color:var(--green); font-weight:700;">✔ Deliverable to ${esc(info.region)} (${esc(info.pincode)})</span> — Delivery Fee: <strong>${feeLabel}</strong> · Est. by <strong>${esc(info.estimated_date)}</strong> · COD Available${covers}`;
        } catch (err) {
          $("pincodeResult").innerHTML = `<span style="color:var(--red);">${esc(err.message)}</span>`;
        }
        return;
      }
      if (btnId === "followSellerBtn") {
        const sid = e.target.dataset.sellerId;
        try {
          const res = await api(`/api/sellers/${sid}/follow`, { method: "POST", body: {} });
          state.detail.data.product.seller.is_following = res.following;
          state.detail.data.product.seller.shop_followers = res.shop_followers;
          renderProductDetail();
          toast(res.following ? "Following supplier shop!" : "Unfollowed shop.");
        } catch (err) {
          toast(err.message, "error");
        }
        return;
      }
      if (btnId === "viewSellerShopBtn") {
        state.filters.seller_id = e.target.dataset.sellerId;
        state.filters.seller_name = e.target.dataset.sellerName;
        state.filters.category = "all";
        navigateTo("#home");
        showView("viewHome");
        await loadProducts();
        return;
      }
      if (btnId === "toggleReviewFormBtn") {
        $("reviewForm").classList.toggle("hidden");
        return;
      }
      if (btnId === "accountOrdersBtn") {
        closeModal();
        navigateTo("#orders");
        return;
      }
      if (btnId === "accountWishlistBtn") {
        closeModal();
        navigateTo("#wishlist");
        return;
      }
      if (btnId === "logoutBtn") {
        await api("/api/auth/logout", { method: "POST", body: {} });
        closeModal();
        toast("Signed out.");
        await bootstrap();
        return;
      }

      if (!target) return;

      if (target.dataset.nav) {
        navigateTo(`#${target.dataset.nav}`);
        return;
      }
      if (target.dataset.cat !== undefined) {
        state.filters.category = target.dataset.cat;
        state.filters.subcategory = "";
        showView("viewHome");
        renderCategoryControls();
        await loadProducts();
        return;
      }
      if (target.dataset.subcat !== undefined) {
        state.filters.subcategory = target.dataset.subcat;
        renderCategoryControls();
        await loadProducts();
        return;
      }
      if (target.dataset.min !== undefined && target.dataset.max !== undefined) {
        document.querySelectorAll("#pricePresetList .chip-btn").forEach((b) => b.classList.remove("active"));
        target.classList.add("active");
        state.filters.min_price = target.dataset.min;
        state.filters.max_price = target.dataset.max;
        $("minPriceInput").value = target.dataset.min;
        $("maxPriceInput").value = target.dataset.max;
        await loadProducts();
        return;
      }
      if (target.dataset.rating !== undefined) {
        document.querySelectorAll("#ratingFilterList .chip-btn").forEach((b) => b.classList.remove("active"));
        target.classList.add("active");
        state.filters.min_rating = target.dataset.rating;
        await loadProducts();
        return;
      }
      if (target.dataset.discount !== undefined) {
        document.querySelectorAll("#discountFilterList .chip-btn").forEach((b) => b.classList.remove("active"));
        target.classList.add("active");
        state.filters.min_discount = target.dataset.discount;
        await loadProducts();
        return;
      }
      if (target.dataset.clearChip) {
        const k = target.dataset.clearChip;
        if (k === "price") {
          state.filters.min_price = "";
          state.filters.max_price = "";
          $("minPriceInput").value = "";
          $("maxPriceInput").value = "";
        } else if (k === "category") {
          state.filters.category = "all";
          state.filters.subcategory = "";
        } else if (k === "m_trusted") {
          state.filters.m_trusted = false;
          $("mTrustedCheck").checked = false;
        } else if (k === "cod") {
          state.filters.cod = false;
          $("codCheck").checked = false;
        } else if (k === "q") {
          state.filters.q = "";
          $("searchInput").value = "";
          $("clearSearchBtn").classList.add("hidden");
        } else {
          state.filters[k] = "";
        }
        renderCategoryControls();
        await loadProducts();
        return;
      }
      if (target.dataset.toggleWish) {
        e.stopPropagation();
        await toggleWishlist(Number(target.dataset.toggleWish));
        return;
      }
      if (target.dataset.openProduct) {
        $("searchDropdown").classList.add("hidden");
        navigateTo(`#product/${target.dataset.openProduct}`);
        return;
      }
      if (target.dataset.quickAdd) {
        e.stopPropagation();
        try {
          state.cart = await api("/api/cart", {
            method: "POST",
            body: { product_id: Number(target.dataset.quickAdd), quantity: 1 },
          });
          updateHeaderBadges();
          toast("Added to bag!");
        } catch (err) {
          toast(err.message, "error");
        }
        return;
      }
      if (target.dataset.returnType) {
        state.detail.returnType = target.dataset.returnType;
        renderProductDetail();
        return;
      }
      if (target.dataset.pickSize) {
        state.detail.size = target.dataset.pickSize;
        renderProductDetail();
        return;
      }
      if (target.dataset.pickColor) {
        state.detail.color = target.dataset.pickColor;
        renderProductDetail();
        return;
      }
      if (target.dataset.pickImage !== undefined) {
        setDetailGalleryIndex(Number(target.dataset.pickImage));
        return;
      }
      if (target.dataset.stepImage !== undefined) {
        setDetailGalleryIndex(Number(state.detail.activeImageIndex || 0) + Number(target.dataset.stepImage));
        return;
      }
      if (target.dataset.helpfulReview) {
        const rid = target.dataset.helpfulReview;
        const res = await api(`/api/reviews/${rid}/helpful`, { method: "POST", body: {} });
        target.textContent = `👍 Helpful (${res.helpful_count})`;
        return;
      }
      if (target.dataset.removeCart) {
        try {
          state.cart = await api(`/api/cart/${target.dataset.removeCart}`, { method: "DELETE" });
          renderCartDrawer();
        } catch (err) {
          toast(err.message, "error");
        }
        return;
      }
      if (target.dataset.cartQty) {
        const cid = Number(target.dataset.cartQty);
        const delta = Number(target.dataset.delta);
        const item = state.cart.items.find((i) => i.id === cid);
        if (!item) return;
        try {
          state.cart = await api(`/api/cart/${cid}`, {
            method: "PATCH",
            body: { quantity: Math.max(0, item.quantity + delta) },
          });
          renderCartDrawer();
        } catch (err) {
          toast(err.message, "error");
        }
        return;
      }
      if (target.dataset.toggleCartReturn) {
        const cid = target.dataset.toggleCartReturn;
        try {
          state.cart = await api(`/api/cart/${cid}`, {
            method: "PATCH",
            body: { return_type: target.dataset.nextReturn },
          });
          renderCartDrawer();
        } catch (err) {
          toast(err.message, "error");
        }
        return;
      }
      if (target.dataset.copyUpi) {
        navigator.clipboard?.writeText(target.dataset.copyUpi).catch(() => {});
        toast("UPI ID copied!");
        return;
      }
      if (target.dataset.payOrder) {
        const oid = Number(target.dataset.payOrder);
        const ord = (state.orders || []).find((o) => o.id === oid);
        if (ord) openUpiPaymentModal(ord);
        return;
      }
      if (target.dataset.viewBill) {
        const oid = Number(target.dataset.viewBill);
        const ord = (state.orders || []).find((o) => o.id === oid);
        if (ord) openInvoiceModal(ord);
        return;
      }
      if (target.dataset.cancelOrder) {
        const oid = Number(target.dataset.cancelOrder);
        const ord = (state.orders || []).find((o) => o.id === oid);
        if (ord) openCancelOrderModal(ord);
        return;
      }
      if (target.dataset.returnItem) {
        const itemId = Number(target.dataset.returnItem);
        const oid = Number(target.dataset.orderId);
        const ord = (state.orders || []).find((o) => o.id === oid);
        const item = ord?.items?.find((i) => i.id === itemId);
        if (ord && item) openReturnItemModal(ord, item);
        return;
      }
      if (target.dataset.exchangeItem) {
        const itemId = Number(target.dataset.exchangeItem);
        const oid = Number(target.dataset.orderId);
        const ord = (state.orders || []).find((o) => o.id === oid);
        const item = ord?.items?.find((i) => i.id === itemId);
        if (ord && item) openExchangeItemModal(ord, item);
        return;
      }
      if (target.dataset.authTab) {
        openAuthModal(target.dataset.authTab);
        return;
      }
    });

    // Dynamic input / change handlers
    document.addEventListener("change", async (e) => {
      if (e.target.name === "selectedAddress") {
        state.selectedAddressId = Number(e.target.value);
        document.querySelectorAll("#savedAddrList .return-option-card").forEach((el) => {
          el.classList.toggle("active", el.querySelector("input").checked);
        });
        const picked = (state.savedAddresses || []).find((a) => a.id === state.selectedAddressId);
        await syncCheckoutPricingUI(picked?.pincode || "");
      }
      if (e.target.name === "payMethod") {
        state.checkoutPayment = e.target.value;
        document.querySelectorAll("[name='payMethod']").forEach((radio) => {
          radio.closest(".return-option-card").classList.toggle("active", radio.checked);
        });
        await syncCheckoutPricingUI();
      }
    });

    document.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && e.target.id === "pincodeInput") {
        e.preventDefault();
        $("checkPincodeBtn")?.click();
      }
    });

    document.addEventListener("input", async (e) => {
      if (e.target.id === "addrCity" || e.target.id === "addrState") {
        delete e.target.dataset.autofilled;
      }
      if (e.target.id === "addrPincode") {
        const pin = e.target.value.trim();
        const hint = ensureAddrPincodeHint(e.target);
        if (pin.length < 6) {
          if (hint) hint.innerHTML = "";
          if (state.deliveryPincode) await syncCheckoutPricingUI("");
          return;
        }
        if (!/^[1-9]\d{5}$/.test(pin)) {
          if (hint) hint.innerHTML = `<span style="color:var(--red);">Enter a valid 6-digit Indian pincode (cannot start with 0).</span>`;
          return;
        }
        if (hint) hint.textContent = "Detecting city & state...";
        try {
          const info = await resolvePincodeDetails(pin);
          if ($("addrPincode")?.value.trim() !== pin) return;
          const cityEl = $("addrCity");
          const stateEl = $("addrState");
          if (cityEl && info.city && (!cityEl.value.trim() || cityEl.dataset.autofilled === "1")) {
            cityEl.value = info.city;
            cityEl.dataset.autofilled = "1";
          }
          if (stateEl && info.state && (!stateEl.value.trim() || stateEl.dataset.autofilled === "1")) {
            stateEl.value = info.state;
            stateEl.dataset.autofilled = "1";
          }
          await syncCheckoutPricingUI(pin);
          const feeNote = Number(info.delivery_fee || 0) > 0 ? ` · Delivery Fee: ${inr(info.delivery_fee)}` : "";
          if (hint) hint.innerHTML = `<span style="color:var(--green);">✔ ${esc(info.region)}${esc(feeNote)}</span>`;
        } catch (err) {
          if ($("addrPincode")?.value.trim() !== pin) return;
          if (hint) hint.innerHTML = `<span style="color:var(--red);">${esc(err.message)}</span>`;
        }
      }
    });

    // Dynamic form submissions
    document.addEventListener("submit", async (e) => {
      if (e.target.id === "loginForm") {
        e.preventDefault();
        try {
          const res = await api("/api/auth/login", {
            method: "POST",
            body: {
              identifier: $("loginIdentifier").value.trim(),
              password: $("loginPassword").value,
            },
          });
          closeModal();
          toast(`Welcome back, ${res.user.name}!`);
          await bootstrap();
        } catch (err) {
          toast(err.message, "error");
        }
      }

      if (e.target.id === "registerForm") {
        e.preventDefault();
        try {
          const res = await api("/api/auth/register", {
            method: "POST",
            body: {
              name: $("regName").value.trim(),
              phone: $("regPhone").value.trim(),
              email: $("regEmail").value.trim(),
              password: $("regPassword").value,
              role: "buyer",
            },
          });
          closeModal();
          toast(`Welcome to TANVIR DRESSES, ${res.user.name}!`);
          await bootstrap();
        } catch (err) {
          toast(err.message, "error");
        }
      }

      if (e.target.id === "reviewForm") {
        e.preventDefault();
        const pid = state.detail.data.product.id;
        try {
          await api(`/api/products/${pid}/reviews`, {
            method: "POST",
            body: {
              reviewer_name: $("revName").value.trim(),
              rating: Number($("revRating").value),
              title: $("revTitle").value.trim(),
              comment: $("revComment").value.trim(),
            },
          });
          toast("Thank you! Review published.");
          await openProductDetail(pid);
        } catch (err) {
          toast(err.message, "error");
        }
      }

      if (e.target.id === "newAddrForm") {
        e.preventDefault();
        try {
          const res = await api("/api/addresses", {
            method: "POST",
            body: {
              full_name: $("addrName").value.trim(),
              phone: $("addrPhone").value.trim(),
              house: $("addrHouse").value.trim(),
              street: $("addrStreet").value.trim(),
              pincode: $("addrPincode").value.trim(),
              city: $("addrCity").value.trim(),
              state: $("addrState").value.trim(),
              address_type: $("addrType").value,
              is_default: true,
            },
          });
          state.selectedAddressId = res.address.id;
          toast("Delivery address saved!");
          await openCheckoutModal();
        } catch (err) {
          toast(err.message, "error");
        }
      }

      if (e.target.id === "cancelOrderForm") {
        e.preventDefault();
        const oid = e.target.dataset.orderId;
        const refundInput = $("cancelRefundUpi");
        try {
          const res = await api(`/api/orders/${oid}/cancel`, {
            method: "POST",
            body: {
              reason: $("cancelReason").value,
              notes: $("cancelNotes").value.trim(),
              refund_upi_id: refundInput ? refundInput.value.trim() : "",
            },
          });
          closeModal();
          const ord = res.order;
          toast(
            ord.payment_status === "Refund Initiated"
              ? `Order cancelled! Refund of ${inr(ord.total_payable)} initiated.`
              : "Order cancelled & stock restored."
          );
          await openOrdersView();
          await loadProducts();
        } catch (err) {
          toast(err.message, "error");
        }
      }

      if (e.target.id === "returnItemForm") {
        e.preventDefault();
        const oid = e.target.dataset.orderId;
        const itemId = Number(e.target.dataset.itemId);
        try {
          await api(`/api/orders/${oid}/return`, {
            method: "POST",
            body: {
              item_id: itemId,
              reason: $("returnReason").value,
              refund_upi_id: $("returnRefundUpi").value.trim(),
              notes: $("returnNotes").value.trim(),
            },
          });
          closeModal();
          toast("Return & refund request submitted!");
          await openOrdersView();
        } catch (err) {
          toast(err.message, "error");
        }
      }

      if (e.target.id === "exchangeItemForm") {
        e.preventDefault();
        const oid = e.target.dataset.orderId;
        const itemId = Number(e.target.dataset.itemId);
        try {
          await api(`/api/orders/${oid}/exchange`, {
            method: "POST",
            body: {
              item_id: itemId,
              exchange_size: $("exchangeSize").value,
              exchange_color: $("exchangeColor").value,
              reason: $("exchangeReason").value,
              notes: $("exchangeNotes").value.trim(),
            },
          });
          closeModal();
          toast("Exchange request submitted to the seller!");
          await openOrdersView();
        } catch (err) {
          toast(err.message, "error");
        }
      }
    });
  }

  function formatPincodeParts(...parts) {
    const seen = [];
    for (const raw of parts) {
      const val = String(raw || "").trim();
      if (!val || val.toLowerCase() === "na") continue;
      if (seen.some((s) => s.toLowerCase() === val.toLowerCase())) continue;
      seen.push(val);
    }
    return seen.join(", ");
  }

  function ensureAddrPincodeHint(inputEl) {
    let hint = $("addrPincodeHint");
    if (!hint && inputEl && inputEl.parentNode) {
      hint = document.createElement("div");
      hint.id = "addrPincodeHint";
      hint.className = "muted-text";
      hint.style.cssText = "font-size:12px; margin-top:4px;";
      inputEl.parentNode.appendChild(hint);
    }
    return hint;
  }

  async function resolvePincodeDetails(pin) {
    const info = await api(`/api/pincode/${encodeURIComponent(pin)}`);
    if (info.source !== "fallback" || info.city) return info;

    // If the server only had circle-level fallback (e.g. India Post unreachable from server), try browser fetch cleanly.
    const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    const timer = ctrl ? setTimeout(() => ctrl.abort(), 2000) : null;
    try {
      const resp = await fetch(`https://api.postalpincode.in/pincode/${encodeURIComponent(pin)}`, ctrl ? { signal: ctrl.signal } : {});
      if (!resp.ok) return info;
      const data = await resp.json();
      const entry = Array.isArray(data) ? data[0] : null;
      if (entry?.Status === "Error" && !entry.PostOffice) {
        throw new Error(`No India Post records found for PIN code ${pin}. Please verify your PIN code.`);
      }
      if (entry?.Status !== "Success" || !Array.isArray(entry.PostOffice) || !entry.PostOffice.length) {
        return info;
      }
      const rankPo = (po) => {
        const d = String(po.DeliveryStatus || "").toLowerCase() === "delivery" ? 0 : 1;
        const bt = String(po.BranchType || "").toLowerCase();
        const b = bt.includes("head") ? 0 : bt.includes("sub") ? 1 : 2;
        return d * 10 + b;
      };
      const sorted = [...entry.PostOffice].sort((a, b) => rankPo(a) - rankPo(b));
      const chosen = sorted[0];
      const area = String(chosen.Name || "").trim();
      const district = String(chosen.District || "").trim();
      const stateName = String(chosen.State || "").trim();
      const names = [...new Set(entry.PostOffice.map((p) => String(p.Name || "").trim()).filter(Boolean))];
      return {
        ...info,
        area,
        city: district || area,
        state: stateName,
        region: formatPincodeParts(area, district, stateName) || info.region,
        post_offices: names.slice(0, 6),
        source: "india_post_client",
      };
    } catch (err) {
      if (err && err.message && err.message.startsWith("No India Post records")) throw err;
      return info;
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  async function toggleWishlist(productId) {
    try {
      const res = await api("/api/wishlist/toggle", {
        method: "POST",
        body: { product_id: productId },
      });
      state.wishlistIds = new Set(res.wishlist_ids || []);
      updateHeaderBadges();
      document.querySelectorAll(`[data-toggle-wish="${productId}"]`).forEach((btn) => {
        btn.classList.toggle("active", res.wishlisted);
        btn.textContent = res.wishlisted ? "♥" : "♡";
      });
      if (window.location.hash === "#wishlist") {
        await openWishlistView();
      }
      toast(res.wishlisted ? "Saved to Wishlist!" : "Removed from Wishlist.");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function submitCheckoutOrder() {
    const newFormVisible = !$("newAddrForm").classList.contains("hidden");
    const body = {
      payment_method: state.checkoutPayment,
    };

    if (newFormVisible) {
      body.address = {
        full_name: $("addrName").value.trim(),
        phone: $("addrPhone").value.trim(),
        house: $("addrHouse").value.trim(),
        street: $("addrStreet").value.trim(),
        pincode: $("addrPincode").value.trim(),
        city: $("addrCity").value.trim(),
        state: $("addrState").value.trim(),
        address_type: $("addrType").value,
      };
    } else if (state.selectedAddressId) {
      body.address_id = state.selectedAddressId;
    } else {
      toast("Please select or add a delivery address.", "error");
      return;
    }

    try {
      const res = await api("/api/orders", { method: "POST", body });
      const order = res.order;
      await refreshCart();
      await loadProducts();

      if (order.payment_method === "UPI" && order.upi_payment?.available) {
        openUpiPaymentModal(order);
        return;
      }

      openModal(
        "Order Confirmed!",
        `
        <div style="text-align:center; padding:12px 6px;">
          <div style="font-size:3rem; margin-bottom:8px;">🎉</div>
          <h3>Thank you, ${esc(order.customer_name)}!</h3>
          <p class="muted-text" style="margin:6px 0 16px;">Your order <code>${esc(order.order_number)}</code> is placed and confirmed.</p>
          <div class="detail-card" style="text-align:left; background:#fafafc; margin-bottom:18px;">
            <div class="price-breakdown" style="margin-bottom:0;">
              <div class="price-breakdown-row"><span>Payment Method</span><strong>${esc(order.payment_method)} (${esc(order.payment_status)})</strong></div>
              <div class="price-breakdown-row"><span>Packaging Price</span><strong>${inr(order.packaging_fee || 0)}</strong></div>
              <div class="price-breakdown-row"><span>Delivery Fee</span><strong>${inr(order.delivery_fee || 0)}</strong></div>
              <div class="price-breakdown-row"><span>Total Amount</span><strong>${inr(order.total_payable)}</strong></div>
              <div class="price-breakdown-row"><span>Estimated Delivery</span><strong>${esc(order.estimated_delivery)}</strong></div>
            </div>
          </div>
          <div style="display:flex; gap:10px; justify-content:center; flex-wrap:wrap;">
            <button type="button" class="btn btn-primary" id="goTrackOrderBtn">📦 Track Order</button>
            <button type="button" class="btn btn-outline" id="viewOrderBillBtn">🧾 View / Print Bill</button>
            <button type="button" class="btn btn-secondary" id="continueShopAfterOrderBtn">Continue Shopping</button>
          </div>
        </div>
      `
      );
      $("goTrackOrderBtn").addEventListener("click", () => {
        closeModal();
        navigateTo("#orders");
      });
      $("viewOrderBillBtn").addEventListener("click", () => openInvoiceModal(order));
      $("continueShopAfterOrderBtn").addEventListener("click", () => {
        closeModal();
        navigateTo("#home");
      });
    } catch (err) {
      toast(err.message, "error");
    }
  }

  wireEvents();
  bootstrap();
})();
