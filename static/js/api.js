(() => {
  const inrFormatter = new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });

  function formatINR(paise) {
    const num = Number(paise || 0) / 100;
    return inrFormatter.format(num);
  }

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function buildQuery(params = {}) {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && String(v).trim() !== "") {
        qs.set(k, String(v));
      }
    });
    const text = qs.toString();
    return text ? `?${text}` : "";
  }

  async function request(path, options = {}) {
    const config = {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    };
    const resp = await fetch(path, config);
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      const msg = data?.error?.message || `Request failed (${resp.status})`;
      const err = new Error(msg);
      err.details = data?.error?.details;
      err.status = resp.status;
      throw err;
    }
    return data;
  }

  window.ExpenseAPI = {
    formatINR,
    escapeHtml,
    buildQuery,
    getMeta: () => request("/api/meta"),
    getDashboard: (params) => request(`/api/dashboard${buildQuery(params)}`),
    listExpenses: (params) => request(`/api/expenses${buildQuery(params)}`),
    createExpense: (payload) =>
      request("/api/expenses", { method: "POST", body: JSON.stringify(payload) }),
    updateExpense: (id, payload) =>
      request(`/api/expenses/${id}`, { method: "PUT", body: JSON.stringify(payload) }),
    deleteExpense: (id) =>
      request(`/api/expenses/${id}`, { method: "DELETE" }),
    listCategories: () => request("/api/categories"),
    createCategory: (payload) =>
      request("/api/categories", { method: "POST", body: JSON.stringify(payload) }),
    deleteCategory: (id) =>
      request(`/api/categories/${id}`, { method: "DELETE" }),
    getBudgets: (month) => request(`/api/budgets${buildQuery({ month })}`),
    saveBudget: (payload) =>
      request("/api/budgets", { method: "PUT", body: JSON.stringify(payload) }),
    deleteBudget: (id) =>
      request(`/api/budgets/${id}`, { method: "DELETE" }),
    listRecurring: () => request("/api/recurring"),
    createRecurring: (payload) =>
      request("/api/recurring", { method: "POST", body: JSON.stringify(payload) }),
    updateRecurring: (id, payload) =>
      request(`/api/recurring/${id}`, { method: "PUT", body: JSON.stringify(payload) }),
    deleteRecurring: (id) =>
      request(`/api/recurring/${id}`, { method: "DELETE" }),
    processRecurring: () =>
      request("/api/recurring/process", { method: "POST", body: "{}" }),
    importData: (payload) =>
      request("/api/import", { method: "POST", body: JSON.stringify(payload) }),
    seedDemo: (payload = {}) =>
      request("/api/demo/seed", { method: "POST", body: JSON.stringify(payload) }),
    exportUrl: (params) => `/api/export${buildQuery(params)}`,
  };
})();
