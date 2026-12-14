(() => {
  const api = window.ExpenseAPI;
  const charts = window.ExpenseCharts;
  const { formatINR, escapeHtml } = api;

  function currentMonthKey() {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
  }

  function todayIso() {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  }

  function daysAgoIso(days) {
    const d = new Date();
    d.setDate(d.getDate() - days);
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  }

  function shiftMonth(monthKey, delta) {
    const [y, m] = monthKey.split("-").map(Number);
    const dt = new Date(y, m - 1 + delta, 1);
    return `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}`;
  }

  function formatMonthLabel(monthKey) {
    const [y, m] = monthKey.split("-").map(Number);
    return new Date(y, m - 1, 1).toLocaleDateString("en-IN", { month: "long", year: "numeric" });
  }

  const state = {
    month: currentMonthKey(),
    activeTab: "overview",
    dashStartDate: "",
    dashEndDate: "",
    categories: [],
    paymentMethods: [],
    ledger: {
      q: "",
      preset: "month",
      start_date: "",
      end_date: "",
      category_id: "",
      payment_method: "",
      min_amount: "",
      max_amount: "",
      sort_by: "expense_date",
      sort_dir: "desc",
      limit: 20,
      offset: 0,
      total_count: 0,
    },
    expenseCache: new Map(),
    recurringCache: new Map(),
  };

  function toast(message, type = "info") {
    const container = document.getElementById("toast-container");
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = message;
    container.appendChild(el);
    setTimeout(() => el.remove(), 3600);
  }

  function openModal(id) {
    document.getElementById(id).classList.remove("hidden");
  }

  function closeModal(id) {
    document.getElementById(id).classList.add("hidden");
  }

  function initTheme() {
    const saved = localStorage.getItem("rupeeledger_theme") || "light";
    document.documentElement.setAttribute("data-theme", saved);
    document.getElementById("btn-theme-toggle").textContent = saved === "dark" ? "☀️" : "🌙";
  }

  function toggleTheme() {
    const cur = document.documentElement.getAttribute("data-theme") || "light";
    const next = cur === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("rupeeledger_theme", next);
    document.getElementById("btn-theme-toggle").textContent = next === "dark" ? "☀️" : "🌙";
  }

  function populateSelects() {
    const catSelectors = ["qa-category", "em-category", "rec-category"];
    catSelectors.forEach((id) => {
      const sel = document.getElementById(id);
      const prev = sel.value;
      sel.innerHTML = state.categories
        .map((c) => `<option value="${c.id}">${escapeHtml(c.icon)} ${escapeHtml(c.name)}</option>`)
        .join("");
      if (prev && state.categories.some((c) => String(c.id) === prev)) {
        sel.value = prev;
      }
    });

    const filterCat = document.getElementById("filter-category");
    const prevFilterCat = filterCat.value;
    filterCat.innerHTML =
      '<option value="">All Categories</option>' +
      state.categories
        .map((c) => `<option value="${c.id}">${escapeHtml(c.icon)} ${escapeHtml(c.name)}</option>`)
        .join("");
    filterCat.value = prevFilterCat;

    const budgetScope = document.getElementById("budget-scope");
    const prevScope = budgetScope.value;
    budgetScope.innerHTML =
      '<option value="overall">🎯 Overall Monthly Budget</option>' +
      state.categories
        .map((c) => `<option value="${c.id}">${escapeHtml(c.icon)} ${escapeHtml(c.name)}</option>`)
        .join("");
    if (prevScope) budgetScope.value = prevScope;

    ["qa-payment", "em-payment", "rec-payment"].forEach((id) => {
      const sel = document.getElementById(id);
      const prev = sel.value;
      sel.innerHTML = state.paymentMethods
        .map((pm) => `<option value="${escapeHtml(pm)}">${escapeHtml(pm)}</option>`)
        .join("");
      if (prev) sel.value = prev;
    });

    const filterPm = document.getElementById("filter-payment");
    const prevPm = filterPm.value;
    filterPm.innerHTML =
      '<option value="">All Methods</option>' +
      state.paymentMethods
        .map((pm) => `<option value="${escapeHtml(pm)}">${escapeHtml(pm)}</option>`)
        .join("");
    filterPm.value = prevPm;
  }

  function renderAlerts(alerts) {
    const banner = document.getElementById("alert-banner");
    if (!alerts || alerts.length === 0) {
      banner.classList.add("hidden");
      banner.innerHTML = "";
      return;
    }

    banner.classList.remove("hidden");
    banner.innerHTML = alerts
      .map((a) => {
        const label = a.status === "exceeded" ? "Budget Exceeded" : "Budget Warning";
        return `
        <div class="alert-item ${escapeHtml(a.status)}">
          <span>
            <strong>${label}:</strong> ${escapeHtml(a.category_icon)} ${escapeHtml(a.category_name)}
            is at <strong>${a.utilization_pct}%</strong> (${formatINR(a.spent_paise)} of ${formatINR(a.limit_paise)})
          </span>
          <button type="button" class="btn btn-ghost btn-sm" data-goto-tab="budgets">Review</button>
        </div>
      `;
      })
      .join("");
  }

  const PAYMENT_METHOD_ICONS = {
    UPI: "⚡",
    Cash: "💵",
    "Credit Card": "💳",
    "Debit Card": "🏧",
    "Net Banking": "🏦",
    Wallet: "👛",
    Other: "📦",
  };

  function formatFriendlyDate(isoDate) {
    if (!isoDate) return "";
    if (isoDate === todayIso()) return "Today";
    if (isoDate === daysAgoIso(1)) return "Yesterday";
    const [y, m, d] = isoDate.split("-").map(Number);
    return new Date(y, m - 1, d).toLocaleDateString("en-IN", { day: "numeric", month: "short" });
  }

  async function refreshDashboard() {
    const params = { month: state.month };
    if (state.dashStartDate) params.start_date = state.dashStartDate;
    if (state.dashEndDate) params.end_date = state.dashEndDate;

    const data = await api.getDashboard(params);
    renderAlerts(data.alerts);

    // Hero summary & conditional Sample Data CTA
    const heroTitle = document.getElementById("overview-hero-title");
    const heroInsight = document.getElementById("overview-hero-insight");
    const heroEyebrow = document.getElementById("hero-eyebrow");
    const seedBtn = document.getElementById("btn-seed-demo");
    heroEyebrow.textContent = data.is_custom_range ? "Custom Date Range" : "Monthly Financial Pulse";
    heroTitle.textContent = data.is_custom_range
      ? `${data.start_date} → ${data.end_date}`
      : `${formatMonthLabel(state.month)} Overview`;

    if (data.kpis.transaction_count > 0) {
      const topCat = data.by_category[0];
      const topCatText = topCat
        ? ` · Top category: ${topCat.category_icon} ${topCat.category_name} (${topCat.share_pct}%)`
        : "";
      heroInsight.textContent = `${formatINR(data.kpis.total_paise)} spent across ${data.kpis.transaction_count} transaction(s)${topCatText}.`;
      seedBtn.classList.add("hidden");
    } else {
      heroInsight.textContent =
        "No expenses in this period yet. Log an expense or load a realistic sample month to explore charts and budgets.";
      const anyCheck = await api.listExpenses({ limit: 1 }).catch(() => ({ total_count: 1 }));
      seedBtn.classList.toggle("hidden", anyCheck.total_count > 0);
    }

    // KPI Cards
    document.getElementById("kpi-total-spent").textContent = formatINR(data.kpis.total_paise);
    const momEl = document.getElementById("kpi-mom-delta");
    if (data.kpis.mom_change_pct !== null && data.kpis.mom_change_pct !== undefined) {
      const arrow = data.kpis.mom_change_pct > 0 ? "▲ +" : data.kpis.mom_change_pct < 0 ? "▼ " : "";
      momEl.textContent = `${arrow}${data.kpis.mom_change_pct}% vs prev month`;
      momEl.className = `kpi-sub ${data.kpis.mom_change_pct > 0 ? "up" : "down"}`;
    } else {
      momEl.textContent = data.is_custom_range ? `${data.start_date} → ${data.end_date}` : "No prior month baseline";
      momEl.className = "kpi-sub";
    }

    const budgetVal = document.getElementById("kpi-budget-status");
    const budgetSub = document.getElementById("kpi-budget-sub");
    const budgetTrack = document.getElementById("kpi-budget-track");
    const budgetFill = document.getElementById("kpi-budget-fill");
    if (data.overall_budget) {
      const ob = data.overall_budget;
      budgetVal.textContent =
        ob.remaining_paise >= 0 ? `${formatINR(ob.remaining_paise)} left` : `${formatINR(Math.abs(ob.remaining_paise))} over`;
      budgetSub.textContent = `${ob.utilization_pct}% of ${formatINR(ob.limit_paise)} used`;
      budgetTrack.classList.remove("hidden");
      budgetFill.style.width = `${Math.min(100, Math.max(0, ob.utilization_pct))}%`;
      budgetFill.className = `progress-fill ${ob.status}`;
    } else {
      budgetVal.textContent = "Not set";
      budgetSub.textContent = "Configure in Budgets & Alerts";
      budgetTrack.classList.add("hidden");
    }

    document.getElementById("kpi-tx-count").textContent = String(data.kpis.transaction_count);
    document.getElementById("kpi-highest-tx").textContent = `Highest: ${formatINR(data.kpis.max_paise)}`;
    document.getElementById("kpi-avg-daily").textContent = formatINR(data.kpis.avg_daily_paise);
    if (!data.is_custom_range && state.month === currentMonthKey() && data.kpis.avg_daily_paise > 0) {
      const [y, m] = state.month.split("-").map(Number);
      const daysInMonth = new Date(y, m, 0).getDate();
      document.getElementById("kpi-period-label").textContent = `Est. month: ${formatINR(data.kpis.avg_daily_paise * daysInMonth)}`;
    } else {
      document.getElementById("kpi-period-label").textContent = data.is_custom_range
        ? `${data.start_date} to ${data.end_date}`
        : formatMonthLabel(state.month);
    }

    // Charts
    document.getElementById("trend-subtitle").textContent = `${data.start_date} → ${data.end_date}`;
    const peakBadge = document.getElementById("trend-peak-badge");
    const peakDay = data.daily_trend.reduce(
      (best, cur) => (cur.total_paise > (best?.total_paise || 0) ? cur : best),
      null
    );
    if (peakDay && peakDay.total_paise > 0) {
      peakBadge.textContent = `Peak: ${peakDay.label} · ${formatINR(peakDay.total_paise)}`;
      peakBadge.classList.remove("hidden");
    } else {
      peakBadge.classList.add("hidden");
    }

    document.getElementById("category-subtitle").textContent = `${data.by_category.length} active categories`;

    charts.renderDailyTrendChart(
      document.getElementById("daily-trend-chart"),
      data.daily_trend,
      data.kpis.avg_daily_paise
    );
    charts.renderDonutChart(
      document.getElementById("category-donut-chart"),
      document.getElementById("category-legend"),
      data.by_category,
      data.kpis.total_paise
    );

    // Payment methods
    const pmBox = document.getElementById("payment-breakdown");
    if (data.by_payment_method.length === 0) {
      pmBox.innerHTML = '<div class="empty-state">No payment method activity yet.</div>';
    } else {
      pmBox.innerHTML = data.by_payment_method
        .map(
          (pm) => `
        <div class="pm-row">
          <div class="pm-meta">
            <span>${PAYMENT_METHOD_ICONS[pm.payment_method] || "💳"} <strong>${escapeHtml(pm.payment_method)}</strong> <span class="muted-label">(${pm.count})</span></span>
            <span class="tabular">${formatINR(pm.total_paise)} · ${pm.share_pct}%</span>
          </div>
          <div class="progress-track">
            <div class="progress-fill" style="width:${Math.min(100, pm.share_pct)}%"></div>
          </div>
        </div>
      `
        )
        .join("");
    }

    // Budget health snapshot
    const obList = document.getElementById("overview-budgets-list");
    if (data.budgets.length === 0) {
      obList.innerHTML =
        '<div class="empty-state">No budgets set for this month. Click Manage → to add spending limits.</div>';
    } else {
      obList.innerHTML = data.budgets
        .slice(0, 4)
        .map((b) => {
          const pctW = Math.min(100, Math.max(0, b.utilization_pct));
          return `
        <div class="ob-item">
          <div class="ob-top">
            <span>${escapeHtml(b.category_icon)} <strong>${escapeHtml(b.category_name)}</strong></span>
            <span class="status-badge ${escapeHtml(b.status)} tabular">${b.utilization_pct}%</span>
          </div>
          <div class="progress-track">
            <div class="progress-fill ${escapeHtml(b.status)}" style="width:${pctW}%"></div>
          </div>
          <div class="ob-meta tabular">
            <span>${formatINR(b.spent_paise)} spent</span>
            <span>Limit ${formatINR(b.limit_paise)}</span>
          </div>
        </div>
      `;
        })
        .join("");
    }

    // Recent expenses (click to edit)
    const recentBox = document.getElementById("recent-expenses-list");
    if (data.recent_expenses.length === 0) {
      recentBox.innerHTML = '<div class="empty-state">No expenses recorded yet. Click "+ Log Expense" to start!</div>';
    } else {
      data.recent_expenses.forEach((e) => state.expenseCache.set(e.id, e));
      recentBox.innerHTML = data.recent_expenses
        .map(
          (e) => `
        <div class="recent-item" data-edit-recent="${e.id}" title="Click to edit">
          <div class="recent-left">
            <span class="cat-pill" style="border-color:${escapeHtml(e.category_color)}">
              ${escapeHtml(e.category_icon)} ${escapeHtml(e.category_name)}
            </span>
            <div>
              <div><strong>${escapeHtml(e.merchant || e.note || e.category_name)}</strong></div>
              <div class="muted-label">${escapeHtml(formatFriendlyDate(e.expense_date))} · ${escapeHtml(e.payment_method)}</div>
            </div>
          </div>
          <strong class="tabular">${formatINR(e.amount_paise)}</strong>
        </div>
      `
        )
        .join("");
    }
  }

  function buildLedgerQueryParams(includePagination = true) {
    const l = state.ledger;
    const params = {
      q: l.q,
      category_id: l.category_id,
      payment_method: l.payment_method,
      min_amount: l.min_amount,
      max_amount: l.max_amount,
      sort_by: l.sort_by,
      sort_dir: l.sort_dir,
    };
    if (l.preset === "month") {
      params.month = state.month;
    } else if (l.preset === "last7") {
      params.start_date = daysAgoIso(6);
      params.end_date = todayIso();
    } else if (l.preset === "last30") {
      params.start_date = daysAgoIso(29);
      params.end_date = todayIso();
    } else if (l.preset === "custom") {
      if (l.start_date) params.start_date = l.start_date;
      if (l.end_date) params.end_date = l.end_date;
    }
    if (includePagination) {
      params.limit = l.limit;
      params.offset = l.offset;
    }
    return params;
  }

  async function refreshLedger() {
    const data = await api.listExpenses(buildLedgerQueryParams(true));
    state.ledger.total_count = data.total_count;

    document.getElementById("ledger-summary-text").textContent =
      `Showing ${data.items.length} of ${data.total_count} matching expense(s)`;
    document.getElementById("ledger-summary-total").textContent =
      `Total: ${formatINR(data.total_paise)}`;

    const tbody = document.getElementById("ledger-tbody");
    if (data.items.length === 0) {
      tbody.innerHTML =
        '<tr><td colspan="6"><div class="empty-state">No expenses match your filters.</div></td></tr>';
    } else {
      data.items.forEach((e) => state.expenseCache.set(e.id, e));
      tbody.innerHTML = data.items
        .map(
          (e) => `
        <tr>
          <td class="tabular">${escapeHtml(e.expense_date)}</td>
          <td>
            <span class="cat-pill" style="border-color:${escapeHtml(e.category_color)}">
              ${escapeHtml(e.category_icon)} ${escapeHtml(e.category_name)}
            </span>
          </td>
          <td>
            <div><strong>${escapeHtml(e.merchant || "—")}</strong>${
            e.recurring_rule_id ? ' <span class="muted-label">🔁 Auto</span>' : ""
          }</div>
            ${e.note ? `<div class="muted-label">${escapeHtml(e.note)}</div>` : ""}
          </td>
          <td>${escapeHtml(e.payment_method)}</td>
          <td class="text-right tabular"><strong>${formatINR(e.amount_paise)}</strong></td>
          <td class="text-right">
            <div class="row-actions">
              <button type="button" class="btn btn-secondary btn-sm" data-edit-expense="${e.id}">Edit</button>
              <button type="button" class="btn btn-danger btn-sm" data-delete-expense="${e.id}">Delete</button>
            </div>
          </td>
        </tr>
      `
        )
        .join("");
    }

    const totalPages = Math.max(1, Math.ceil(data.total_count / state.ledger.limit));
    const currentPage = Math.floor(state.ledger.offset / state.ledger.limit) + 1;
    document.getElementById("pagination-info").textContent = `Page ${currentPage} of ${totalPages}`;
    document.getElementById("btn-page-prev").disabled = state.ledger.offset <= 0;
    document.getElementById("btn-page-next").disabled =
      state.ledger.offset + state.ledger.limit >= data.total_count;
  }

  async function refreshBudgets() {
    document.getElementById("budget-month-label").textContent = `Active month: ${formatMonthLabel(state.month)}`;
    const data = await api.getBudgets(state.month);
    const grid = document.getElementById("budgets-grid");

    if (data.items.length === 0) {
      grid.innerHTML = '<div class="card empty-state">No budgets set for this month yet.</div>';
      return;
    }

    grid.innerHTML = data.items
      .map((b) => {
        const pctWidth = Math.min(100, Math.max(0, b.utilization_pct));
        const remText =
          b.remaining_paise >= 0
            ? `${formatINR(b.remaining_paise)} left`
            : `${formatINR(Math.abs(b.remaining_paise))} over`;
        return `
        <article class="budget-card ${b.is_overall ? "overall" : ""}">
          <div class="budget-head">
            <div>
              <strong>${escapeHtml(b.category_icon)} ${escapeHtml(b.category_name)}</strong>
              <div class="muted-label">Alert at ${b.alert_threshold_pct}%</div>
            </div>
            <span class="status-badge ${escapeHtml(b.status)}">${b.utilization_pct}%</span>
          </div>
          <div class="progress-track">
            <div class="progress-fill ${escapeHtml(b.status)}" style="width:${pctWidth}%"></div>
          </div>
          <div class="budget-numbers tabular">
            <span>Spent: <strong>${formatINR(b.spent_paise)}</strong></span>
            <span>Limit: <strong>${formatINR(b.limit_paise)}</strong></span>
          </div>
          <div class="budget-head">
            <span class="muted-label tabular">${remText}</span>
            <button type="button" class="btn btn-danger btn-sm" data-delete-budget="${b.id}">Remove</button>
          </div>
        </article>
      `;
      })
      .join("");
  }

  async function refreshRecurring() {
    const data = await api.listRecurring();
    const grid = document.getElementById("recurring-list");
    if (data.items.length === 0) {
      grid.innerHTML = '<div class="card empty-state">No recurring expenses configured yet.</div>';
      return;
    }

    state.recurringCache.clear();
    data.items.forEach((r) => state.recurringCache.set(r.id, r));

    grid.innerHTML = data.items
      .map(
        (r) => `
      <article class="recurring-card">
        <div class="recurring-head">
          <span class="cat-pill" style="border-color:${escapeHtml(r.category_color)}">
            ${escapeHtml(r.category_icon)} ${escapeHtml(r.category_name)}
          </span>
          <span class="status-badge ${r.is_active ? "ok" : "warning"}">
            ${r.is_active ? "Active" : "Paused"} · ${escapeHtml(r.frequency)}
          </span>
        </div>
        <div>
          <strong class="tabular" style="font-size:18px">${formatINR(r.amount_paise)}</strong>
          <span class="muted-label"> · ${escapeHtml(r.payment_method)}</span>
        </div>
        <div>${escapeHtml(r.merchant || r.note || "Recurring Expense")}</div>
        <div class="muted-label">
          Next due: <strong>${escapeHtml(r.next_due_date)}</strong>
          ${r.end_date ? ` · Ends ${escapeHtml(r.end_date)}` : ""}
        </div>
        <div class="row-actions">
          <button type="button" class="btn btn-secondary btn-sm" data-toggle-recurring="${r.id}">
            ${r.is_active ? "Pause" : "Resume"}
          </button>
          <button type="button" class="btn btn-danger btn-sm" data-delete-recurring="${r.id}">Delete</button>
        </div>
      </article>
    `
      )
      .join("");
  }

  const CATEGORY_ICON_RULES = [
    { keywords: ["pet", "dog", "cat", "vet", "animal", "puppy", "kitten"], icons: ["🐾", "🐶", "🐱", "🦴"] },
    { keywords: ["gift", "present", "birthday", "anniversary", "wedding"], icons: ["🎁", "🎉", "💐", "🎂"] },
    { keywords: ["coffee", "cafe", "tea", "chai", "espresso", "latte"], icons: ["☕", "🫖", "🥐", "🧋"] },
    { keywords: ["food", "dining", "lunch", "dinner", "breakfast", "restaurant", "meal", "snack", "bakery", "pizza", "burger"], icons: ["🍽️", "🍕", "🍔", "🍰", "🥗"] },
    { keywords: ["grocery", "groceries", "vegetable", "fruit", "milk", "supermarket", "mart", "kirana"], icons: ["🛒", "🥦", "🥛", "🧺"] },
    { keywords: ["gym", "fitness", "workout", "sport", "yoga", "run", "swim"], icons: ["🏋️", "🏃", "🧘", "⚽"] },
    { keywords: ["book", "study", "course", "tuition", "school", "college", "exam", "stationery"], icons: ["📚", "🎓", "✏️", "📝"] },
    { keywords: ["music", "concert", "spotify", "audio", "podcast"], icons: ["🎵", "🎧", "🎸", "🎤"] },
    { keywords: ["game", "gaming", "playstation", "xbox", "steam", "esports"], icons: ["🎮", "🕹️", "👾", "🎲"] },
    { keywords: ["movie", "cinema", "film", "netflix", "theatre", "show", "entertainment"], icons: ["🎬", "🍿", "🎭", "📺"] },
    { keywords: ["salon", "hair", "beauty", "spa", "grooming", "skincare", "cosmetic"], icons: ["💇", "💅", "🧴", "✨"] },
    { keywords: ["cloth", "fashion", "apparel", "shirt", "shoe", "wear", "dress", "laundry"], icons: ["👕", "👟", "👗", "🧥"] },
    { keywords: ["home", "house", "rent", "furniture", "repair", "clean", "garden", "decor"], icons: ["🏠", "🛋️", "🔧", "🪴"] },
    { keywords: ["phone", "mobile", "internet", "wifi", "broadband", "recharge", "tech", "laptop", "gadget"], icons: ["📱", "🌐", "💻", "🔌"] },
    { keywords: ["bill", "utility", "utilities", "electric", "power", "water", "gas"], icons: ["⚡", "💡", "💧", "🔥"] },
    { keywords: ["health", "medical", "doctor", "medicine", "pharmacy", "hospital", "dental", "clinic"], icons: ["🩺", "💊", "🏥", "🩹"] },
    { keywords: ["travel", "flight", "hotel", "trip", "vacation", "holiday", "train", "ticket"], icons: ["✈️", "🏨", "🚆", "🧳"] },
    { keywords: ["car", "fuel", "petrol", "diesel", "cab", "taxi", "uber", "ola", "auto", "metro", "bus", "bike", "parking", "toll"], icons: ["🚗", "⛽", "🚕", "🚇", "🏍️"] },
    { keywords: ["sub", "subscription", "membership", "cloud", "saas"], icons: ["🔁", "☁️", "💳", "📦"] },
    { keywords: ["tax", "bank", "fee", "loan", "emi", "insurance", "invest", "saving", "sip", "stock", "mutual"], icons: ["🏦", "📈", "🛡️", "🧾"] },
    { keywords: ["charity", "donation", "ngo", "temple", "church", "help"], icons: ["🤝", "❤️", "🙏", "🌟"] },
    { keywords: ["baby", "kid", "child", "toy", "diaper"], icons: ["🧸", "🍼", "👶", "🎨"] },
    { keywords: ["party", "drink", "bar", "pub", "wine", "beer"], icons: ["🍻", "🥂", "🎉", "🍸"] },
    { keywords: ["work", "office", "business", "freelance", "client"], icons: ["💼", "🗂️", "🖥️", "📎"] },
  ];
  const DEFAULT_CATEGORY_ICONS = ["🏷️", "✨", "💼", "🛍️", "💳", "📌"];

  function suggestCategoryIcons(name) {
    const clean = String(name || "").trim().toLowerCase();
    if (!clean) return DEFAULT_CATEGORY_ICONS;

    const tokens = clean.split(/[^a-z0-9]+/).filter(Boolean);
    const matched = [];
    for (const rule of CATEGORY_ICON_RULES) {
      const hit = rule.keywords.some(
        (kw) => clean.includes(kw) || tokens.some((tok) => tok.length >= 2 && kw.startsWith(tok))
      );
      if (hit) {
        for (const icon of rule.icons) {
          if (!matched.includes(icon)) matched.push(icon);
        }
      }
    }

    for (const fallback of DEFAULT_CATEGORY_ICONS) {
      if (matched.length >= 6) break;
      if (!matched.includes(fallback)) matched.push(fallback);
    }
    return matched.slice(0, 8);
  }

  function renderCategoryIconSuggestions(name, activeIcon) {
    const container = document.getElementById("cat-icon-suggestions");
    if (!container) return;
    const icons = suggestCategoryIcons(name);
    const hasMatch = Boolean(String(name || "").trim());
    container.innerHTML =
      `<span class="muted-label">${hasMatch ? "Suggested icons:" : "Popular icons:"}</span>` +
      icons
        .map(
          (icon) =>
            `<button type="button" class="icon-chip${icon === activeIcon ? " active" : ""}" data-suggest-icon="${escapeHtml(icon)}" title="Use ${escapeHtml(icon)}">${escapeHtml(icon)}</button>`
        )
        .join("");
  }

  function renderCategoriesModalList() {
    const list = document.getElementById("categories-list");
    list.innerHTML = state.categories
      .map(
        (c) => `
      <div class="cat-manage-row">
        <span>
          <span class="legend-dot" style="display:inline-block;background:${escapeHtml(c.color)}"></span>
          ${escapeHtml(c.icon)} <strong>${escapeHtml(c.name)}</strong>
          <span class="muted-label">(${c.expense_count})</span>
        </span>
        ${
          c.is_default
            ? '<span class="muted-label">Default</span>'
            : `<button type="button" class="btn btn-danger btn-sm" data-delete-category="${c.id}">Delete</button>`
        }
      </div>
    `
      )
      .join("");
  }

  async function refreshCategories() {
    const data = await api.listCategories();
    state.categories = data.items;
    populateSelects();
    renderCategoriesModalList();
  }

  async function refreshAllViews() {
    await Promise.all([refreshDashboard(), refreshLedger(), refreshBudgets(), refreshRecurring()]);
  }

  function openAddExpenseModal() {
    document.getElementById("expense-modal-title").textContent = "Add Expense";
    document.getElementById("em-id").value = "";
    document.getElementById("em-amount").value = "";
    document.getElementById("em-date").value = todayIso();
    document.getElementById("em-merchant").value = "";
    document.getElementById("em-note").value = "";
    openModal("expense-modal");
    document.getElementById("em-amount").focus();
  }

  function openEditExpenseModal(id) {
    const item = state.expenseCache.get(id);
    if (!item) return;
    document.getElementById("expense-modal-title").textContent = "Edit Expense";
    document.getElementById("em-id").value = String(item.id);
    document.getElementById("em-amount").value = item.amount_inr;
    document.getElementById("em-date").value = item.expense_date;
    document.getElementById("em-category").value = String(item.category_id);
    document.getElementById("em-payment").value = item.payment_method;
    document.getElementById("em-merchant").value = item.merchant || "";
    document.getElementById("em-note").value = item.note || "";
    openModal("expense-modal");
  }

  function switchTab(tabName) {
    state.activeTab = tabName;
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      const active = btn.dataset.tab === tabName;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", String(active));
    });
    document.querySelectorAll(".tab-panel").forEach((panel) => {
      panel.classList.toggle("active", panel.id === `tab-${tabName}`);
    });
  }

  function bindEvents() {
    document.getElementById("btn-theme-toggle").addEventListener("click", toggleTheme);

    // Month switcher
    const monthPicker = document.getElementById("month-picker");
    monthPicker.value = state.month;
    const onMonthChange = async (newMonth) => {
      if (!newMonth) return;
      state.month = newMonth;
      monthPicker.value = newMonth;
      state.dashStartDate = "";
      state.dashEndDate = "";
      document.getElementById("dash-start-date").value = "";
      document.getElementById("dash-end-date").value = "";
      document.getElementById("btn-dash-reset-range").classList.add("hidden");
      state.ledger.offset = 0;
      await refreshAllViews();
    };
    monthPicker.addEventListener("change", (e) => onMonthChange(e.target.value));
    document.getElementById("btn-prev-month").addEventListener("click", () => onMonthChange(shiftMonth(state.month, -1)));
    document.getElementById("btn-next-month").addEventListener("click", () => onMonthChange(shiftMonth(state.month, 1)));
    document.getElementById("btn-today-month").addEventListener("click", () => onMonthChange(currentMonthKey()));

    // Tabs
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });
    document.getElementById("btn-view-all-ledger").addEventListener("click", () => switchTab("ledger"));
    document.getElementById("btn-hero-add").addEventListener("click", openAddExpenseModal);
    document.getElementById("btn-hero-budgets").addEventListener("click", () => switchTab("budgets"));
    document.getElementById("btn-manage-budgets").addEventListener("click", () => switchTab("budgets"));
    document.getElementById("btn-seed-demo").addEventListener("click", async () => {
      try {
        const res = await api.seedDemo({ month_key: state.month });
        toast(`Loaded ${res.created_expenses} sample expenses and ${res.created_budgets} budgets.`, "success");
        await refreshAllViews();
      } catch (err) {
        toast(err.message, "error");
      }
    });
    document.getElementById("recent-expenses-list").addEventListener("click", (e) => {
      const row = e.target.closest("[data-edit-recent]");
      if (row) openEditExpenseModal(Number(row.dataset.editRecent));
    });
    document.getElementById("alert-banner").addEventListener("click", (e) => {
      const target = e.target.closest("[data-goto-tab]");
      if (target) switchTab(target.dataset.gotoTab);
    });

    // Dashboard range
    document.getElementById("btn-dash-apply-range").addEventListener("click", async () => {
      state.dashStartDate = document.getElementById("dash-start-date").value;
      state.dashEndDate = document.getElementById("dash-end-date").value;
      document.getElementById("btn-dash-reset-range").classList.toggle(
        "hidden",
        !state.dashStartDate && !state.dashEndDate
      );
      try {
        await refreshDashboard();
      } catch (err) {
        toast(err.message, "error");
      }
    });
    document.getElementById("btn-dash-reset-range").addEventListener("click", async () => {
      state.dashStartDate = "";
      state.dashEndDate = "";
      document.getElementById("dash-start-date").value = "";
      document.getElementById("dash-end-date").value = "";
      document.getElementById("btn-dash-reset-range").classList.add("hidden");
      await refreshDashboard();
    });

    // Global search jumps/syncs with ledger search
    let searchTimer;
    const globalSearch = document.getElementById("global-search");
    const filterQ = document.getElementById("filter-q");
    const syncSearch = (value) => {
      globalSearch.value = value;
      filterQ.value = value;
      state.ledger.q = value;
      state.ledger.offset = 0;
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => refreshLedger().catch((e) => toast(e.message, "error")), 220);
    };
    globalSearch.addEventListener("input", (e) => {
      syncSearch(e.target.value);
      if (e.target.value.trim() && state.activeTab !== "ledger") {
        switchTab("ledger");
      }
    });
    filterQ.addEventListener("input", (e) => syncSearch(e.target.value));

    // Modals close
    document.querySelectorAll("[data-close-modal]").forEach((el) => {
      el.addEventListener("click", () => closeModal(el.dataset.closeModal));
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        document.querySelectorAll(".modal:not(.hidden)").forEach((m) => m.classList.add("hidden"));
      }
    });
    document.getElementById("btn-add-expense").addEventListener("click", openAddExpenseModal);
    document.getElementById("btn-open-categories").addEventListener("click", () => {
      renderCategoriesModalList();
      const catNameInput = document.getElementById("cat-name");
      const catIconInput = document.getElementById("cat-icon");
      renderCategoryIconSuggestions(catNameInput.value, catIconInput.value);
      openModal("categories-modal");
    });
    document.getElementById("btn-open-io").addEventListener("click", () => openModal("io-modal"));

    // Quick Add Form
    document.getElementById("qa-date").value = todayIso();
    document.getElementById("quick-add-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api.createExpense({
          amount: document.getElementById("qa-amount").value,
          category_id: document.getElementById("qa-category").value,
          payment_method: document.getElementById("qa-payment").value,
          expense_date: document.getElementById("qa-date").value,
          merchant: document.getElementById("qa-merchant").value,
          note: document.getElementById("qa-note").value,
        });
        document.getElementById("qa-amount").value = "";
        document.getElementById("qa-merchant").value = "";
        document.getElementById("qa-note").value = "";
        toast("Expense recorded.", "success");
        await refreshAllViews();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Expense Modal Form (Create / Edit)
    document.getElementById("expense-modal-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const id = document.getElementById("em-id").value;
      const payload = {
        amount: document.getElementById("em-amount").value,
        expense_date: document.getElementById("em-date").value,
        category_id: document.getElementById("em-category").value,
        payment_method: document.getElementById("em-payment").value,
        merchant: document.getElementById("em-merchant").value,
        note: document.getElementById("em-note").value,
      };
      try {
        if (id) {
          await api.updateExpense(Number(id), payload);
          toast("Expense updated.", "success");
        } else {
          await api.createExpense(payload);
          toast("Expense added.", "success");
        }
        closeModal("expense-modal");
        await refreshAllViews();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Ledger Filters & Actions
    const triggerFilterRefresh = () => {
      state.ledger.offset = 0;
      refreshLedger().catch((err) => toast(err.message, "error"));
    };
    document.getElementById("filter-preset").addEventListener("change", (e) => {
      state.ledger.preset = e.target.value;
      triggerFilterRefresh();
    });
    document.getElementById("filter-start").addEventListener("change", (e) => {
      state.ledger.start_date = e.target.value;
      state.ledger.preset = "custom";
      document.getElementById("filter-preset").value = "custom";
      triggerFilterRefresh();
    });
    document.getElementById("filter-end").addEventListener("change", (e) => {
      state.ledger.end_date = e.target.value;
      state.ledger.preset = "custom";
      document.getElementById("filter-preset").value = "custom";
      triggerFilterRefresh();
    });
    document.getElementById("filter-category").addEventListener("change", (e) => {
      state.ledger.category_id = e.target.value;
      triggerFilterRefresh();
    });
    document.getElementById("filter-payment").addEventListener("change", (e) => {
      state.ledger.payment_method = e.target.value;
      triggerFilterRefresh();
    });
    document.getElementById("filter-min").addEventListener("change", (e) => {
      state.ledger.min_amount = e.target.value;
      triggerFilterRefresh();
    });
    document.getElementById("filter-max").addEventListener("change", (e) => {
      state.ledger.max_amount = e.target.value;
      triggerFilterRefresh();
    });
    document.getElementById("btn-clear-filters").addEventListener("click", () => {
      Object.assign(state.ledger, {
        q: "",
        preset: "month",
        start_date: "",
        end_date: "",
        category_id: "",
        payment_method: "",
        min_amount: "",
        max_amount: "",
        offset: 0,
      });
      globalSearch.value = "";
      filterQ.value = "";
      document.getElementById("filter-preset").value = "month";
      document.getElementById("filter-start").value = "";
      document.getElementById("filter-end").value = "";
      document.getElementById("filter-category").value = "";
      document.getElementById("filter-payment").value = "";
      document.getElementById("filter-min").value = "";
      document.getElementById("filter-max").value = "";
      refreshLedger();
    });

    document.querySelectorAll(".sort-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const col = btn.dataset.sort;
        if (state.ledger.sort_by === col) {
          state.ledger.sort_dir = state.ledger.sort_dir === "desc" ? "asc" : "desc";
        } else {
          state.ledger.sort_by = col;
          state.ledger.sort_dir = "desc";
        }
        document.querySelectorAll(".sort-ind").forEach((el) => (el.textContent = ""));
        btn.querySelector(".sort-ind").textContent = state.ledger.sort_dir === "desc" ? "▼" : "▲";
        refreshLedger();
      });
    });

    document.getElementById("btn-page-prev").addEventListener("click", () => {
      state.ledger.offset = Math.max(0, state.ledger.offset - state.ledger.limit);
      refreshLedger();
    });
    document.getElementById("btn-page-next").addEventListener("click", () => {
      state.ledger.offset += state.ledger.limit;
      refreshLedger();
    });

    document.getElementById("ledger-tbody").addEventListener("click", async (e) => {
      const editBtn = e.target.closest("[data-edit-expense]");
      if (editBtn) {
        openEditExpenseModal(Number(editBtn.dataset.editExpense));
        return;
      }
      const delBtn = e.target.closest("[data-delete-expense]");
      if (delBtn) {
        const id = Number(delBtn.dataset.deleteExpense);
        try {
          await api.deleteExpense(id);
          toast("Expense deleted.", "success");
          await refreshAllViews();
        } catch (err) {
          toast(err.message, "error");
        }
      }
    });

    // Budgets
    document.getElementById("budget-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const scope = document.getElementById("budget-scope").value;
      try {
        await api.saveBudget({
          month_key: state.month,
          category_id: scope === "overall" ? null : Number(scope),
          limit_amount: document.getElementById("budget-limit").value,
          alert_threshold_pct: Number(document.getElementById("budget-threshold").value),
        });
        document.getElementById("budget-limit").value = "";
        toast("Budget saved.", "success");
        await Promise.all([refreshBudgets(), refreshDashboard()]);
      } catch (err) {
        toast(err.message, "error");
      }
    });

    document.getElementById("budgets-grid").addEventListener("click", async (e) => {
      const delBtn = e.target.closest("[data-delete-budget]");
      if (!delBtn) return;
      try {
        await api.deleteBudget(Number(delBtn.dataset.deleteBudget));
        toast("Budget removed.", "success");
        await Promise.all([refreshBudgets(), refreshDashboard()]);
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Recurring
    document.getElementById("rec-start").value = todayIso();
    document.getElementById("recurring-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api.createRecurring({
          amount: document.getElementById("rec-amount").value,
          category_id: document.getElementById("rec-category").value,
          payment_method: document.getElementById("rec-payment").value,
          frequency: document.getElementById("rec-frequency").value,
          start_date: document.getElementById("rec-start").value,
          end_date: document.getElementById("rec-end").value || null,
          merchant: document.getElementById("rec-merchant").value,
          note: document.getElementById("rec-note").value,
        });
        document.getElementById("rec-amount").value = "";
        document.getElementById("rec-merchant").value = "";
        document.getElementById("rec-note").value = "";
        toast("Recurring rule created.", "success");
        await refreshAllViews();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    document.getElementById("btn-run-recurring").addEventListener("click", async () => {
      try {
        const res = await api.processRecurring();
        toast(`Processed due recurring rules: ${res.created_count} expense(s) added.`, "success");
        await refreshAllViews();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    document.getElementById("recurring-list").addEventListener("click", async (e) => {
      const toggleBtn = e.target.closest("[data-toggle-recurring]");
      if (toggleBtn) {
        const id = Number(toggleBtn.dataset.toggleRecurring);
        const rule = state.recurringCache.get(id);
        if (!rule) return;
        try {
          await api.updateRecurring(id, { is_active: !rule.is_active });
          toast(`Recurring rule ${rule.is_active ? "paused" : "resumed"}.`, "success");
          await refreshRecurring();
        } catch (err) {
          toast(err.message, "error");
        }
        return;
      }
      const delBtn = e.target.closest("[data-delete-recurring]");
      if (delBtn) {
        try {
          await api.deleteRecurring(Number(delBtn.dataset.deleteRecurring));
          toast("Recurring rule deleted.", "success");
          await refreshRecurring();
        } catch (err) {
          toast(err.message, "error");
        }
      }
    });

    // Categories modal
    let catIconManuallyEdited = false;
    const catNameInput = document.getElementById("cat-name");
    const catIconInput = document.getElementById("cat-icon");
    const catSuggestBox = document.getElementById("cat-icon-suggestions");

    catNameInput.addEventListener("input", () => {
      const suggestions = suggestCategoryIcons(catNameInput.value);
      if (!catIconManuallyEdited) {
        catIconInput.value = catNameInput.value.trim() ? suggestions[0] : "🏷️";
      }
      renderCategoryIconSuggestions(catNameInput.value, catIconInput.value);
    });

    catIconInput.addEventListener("input", () => {
      catIconManuallyEdited = Boolean(catIconInput.value.trim());
      renderCategoryIconSuggestions(catNameInput.value, catIconInput.value);
    });

    catSuggestBox.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-suggest-icon]");
      if (!btn) return;
      catIconInput.value = btn.dataset.suggestIcon;
      catIconManuallyEdited = true;
      renderCategoryIconSuggestions(catNameInput.value, catIconInput.value);
    });

    document.getElementById("category-create-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api.createCategory({
          name: catNameInput.value,
          icon: catIconInput.value,
          color: document.getElementById("cat-color").value,
        });
        catNameInput.value = "";
        catIconInput.value = "🏷️";
        catIconManuallyEdited = false;
        renderCategoryIconSuggestions("", catIconInput.value);
        toast("Category added.", "success");
        await refreshCategories();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    document.getElementById("categories-list").addEventListener("click", async (e) => {
      const delBtn = e.target.closest("[data-delete-category]");
      if (!delBtn) return;
      try {
        await api.deleteCategory(Number(delBtn.dataset.deleteCategory));
        toast("Category deleted.", "success");
        await refreshCategories();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Export / Import
    document.getElementById("btn-export-csv-filtered").addEventListener("click", () => {
      const params = { ...buildLedgerQueryParams(false), format: "csv" };
      window.location.href = api.exportUrl(params);
    });
    document.getElementById("btn-export-csv-all").addEventListener("click", () => {
      window.location.href = api.exportUrl({ format: "csv" });
    });
    document.getElementById("btn-export-json-all").addEventListener("click", () => {
      window.location.href = api.exportUrl({ format: "json" });
    });

    document.getElementById("import-file").addEventListener("change", async (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      const text = await file.text();
      document.getElementById("import-content").value = text;
      if (file.name.toLowerCase().endsWith(".json")) {
        document.getElementById("import-format").value = "json";
      } else if (file.name.toLowerCase().endsWith(".csv")) {
        document.getElementById("import-format").value = "csv";
      }
      document.getElementById("btn-import-confirm").disabled = true;
    });

    document.getElementById("import-content").addEventListener("input", () => {
      document.getElementById("btn-import-confirm").disabled = true;
    });

    document.getElementById("btn-import-preview").addEventListener("click", async () => {
      const previewBox = document.getElementById("import-preview-box");
      const confirmBtn = document.getElementById("btn-import-confirm");
      try {
        const res = await api.importData({
          format: document.getElementById("import-format").value,
          content: document.getElementById("import-content").value,
          dry_run: true,
        });
        previewBox.classList.remove("hidden");
        const errHtml = res.errors.length
          ? `<div style="color:var(--danger);margin-top:6px"><strong>Errors:</strong><ul>${res.errors
              .map((err) => `<li>Row ${err.row_number}: ${escapeHtml(err.error)}</li>`)
              .join("")}</ul></div>`
          : "";
        const newCatHtml = res.new_categories.length
          ? `<div class="muted-label">New categories to create: ${res.new_categories.map(escapeHtml).join(", ")}</div>`
          : "";
        previewBox.innerHTML = `
          <div><strong>Total rows:</strong> ${res.total_rows} · <strong>Valid:</strong> ${res.valid_count} · <strong>Errors:</strong> ${res.error_count}</div>
          ${newCatHtml}
          ${errHtml}
        `;
        confirmBtn.disabled = res.error_count > 0 || res.valid_count === 0;
      } catch (err) {
        previewBox.classList.remove("hidden");
        previewBox.innerHTML = `<span style="color:var(--danger)">${escapeHtml(err.message)}</span>`;
        confirmBtn.disabled = true;
      }
    });

    document.getElementById("btn-import-confirm").addEventListener("click", async () => {
      try {
        const res = await api.importData({
          format: document.getElementById("import-format").value,
          content: document.getElementById("import-content").value,
          dry_run: false,
        });
        toast(`Imported ${res.imported_count} expense(s).`, "success");
        document.getElementById("import-content").value = "";
        document.getElementById("import-preview-box").classList.add("hidden");
        document.getElementById("btn-import-confirm").disabled = true;
        closeModal("io-modal");
        await refreshCategories();
        await refreshAllViews();
      } catch (err) {
        toast(err.message, "error");
      }
    });
  }

  async function bootstrap() {
    initTheme();
    try {
      const [meta, catData] = await Promise.all([api.getMeta(), api.listCategories()]);
      state.paymentMethods = meta.payment_methods;
      state.categories = catData.items;
      populateSelects();
      bindEvents();
      await refreshAllViews();
    } catch (err) {
      toast(`Failed to load app: ${err.message}`, "error");
    }
  }

  document.addEventListener("DOMContentLoaded", bootstrap);
})();
