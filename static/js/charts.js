(() => {
  const { formatINR, escapeHtml } = window.ExpenseAPI;

  function clearContainer(el) {
    el.innerHTML = "";
  }

  function renderDailyTrendChart(container, series, avgDailyPaise = 0) {
    clearContainer(container);
    if (!series || series.length === 0 || series.every((d) => d.total_paise === 0)) {
      container.innerHTML =
        '<div class="empty-state">No expenses recorded in this period. Add an expense or load sample data above.</div>';
      return;
    }

    const width = 620;
    const height = 240;
    const pad = { top: 20, right: 20, bottom: 32, left: 60 };
    const plotW = width - pad.left - pad.right;
    const plotH = height - pad.top - pad.bottom;

    const maxPaise = Math.max(...series.map((d) => d.total_paise), avgDailyPaise || 0, 100);
    const stepW = plotW / series.length;
    const barW = Math.max(4, Math.min(26, stepW * 0.68));

    const svgNS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(svgNS, "svg");
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.setAttribute("width", "100%");
    svg.setAttribute("height", "240");

    const defs = document.createElementNS(svgNS, "defs");
    const grad = document.createElementNS(svgNS, "linearGradient");
    grad.setAttribute("id", "daily-bar-gradient");
    grad.setAttribute("x1", "0");
    grad.setAttribute("y1", "0");
    grad.setAttribute("x2", "0");
    grad.setAttribute("y2", "1");
    const stopTop = document.createElementNS(svgNS, "stop");
    stopTop.setAttribute("offset", "0%");
    stopTop.setAttribute("stop-color", "var(--primary)");
    const stopBot = document.createElementNS(svgNS, "stop");
    stopBot.setAttribute("offset", "100%");
    stopBot.setAttribute("stop-color", "#0ea5e9");
    stopBot.setAttribute("stop-opacity", "0.65");
    grad.appendChild(stopTop);
    grad.appendChild(stopBot);
    defs.appendChild(grad);
    svg.appendChild(defs);

    const tooltip = document.createElement("div");
    tooltip.className = "chart-tooltip hidden";
    container.appendChild(tooltip);

    // Horizontal grid lines (0, 50%, 100%)
    [0, 0.5, 1].forEach((ratio) => {
      const y = pad.top + plotH * (1 - ratio);
      const line = document.createElementNS(svgNS, "line");
      line.setAttribute("x1", String(pad.left));
      line.setAttribute("x2", String(width - pad.right));
      line.setAttribute("y1", String(y));
      line.setAttribute("y2", String(y));
      line.setAttribute("stroke", "var(--border)");
      line.setAttribute("stroke-dasharray", ratio === 0 ? "" : "3 3");
      svg.appendChild(line);

      const valLabel = document.createElementNS(svgNS, "text");
      valLabel.setAttribute("x", String(pad.left - 8));
      valLabel.setAttribute("y", String(y + 4));
      valLabel.setAttribute("text-anchor", "end");
      valLabel.setAttribute("font-size", "10.5");
      valLabel.setAttribute("fill", "var(--text-muted)");
      const approxRupees = Math.round((maxPaise * ratio) / 100);
      valLabel.textContent = `₹${approxRupees.toLocaleString("en-IN")}`;
      svg.appendChild(valLabel);
    });

    const labelEvery = Math.max(1, Math.ceil(series.length / 8));
    series.forEach((pt, idx) => {
      const barH = (pt.total_paise / maxPaise) * plotH;
      const x = pad.left + idx * stepW + (stepW - barW) / 2;
      const y = pad.top + plotH - barH;

      const rect = document.createElementNS(svgNS, "rect");
      rect.setAttribute("x", String(x));
      rect.setAttribute("y", String(pt.total_paise > 0 ? Math.min(y, pad.top + plotH - 2) : pad.top + plotH));
      rect.setAttribute("width", String(barW));
      rect.setAttribute("height", String(pt.total_paise > 0 ? Math.max(2, barH) : 0));
      rect.setAttribute("rx", "4");
      rect.setAttribute("fill", "url(#daily-bar-gradient)");
      rect.style.cursor = "pointer";

      rect.addEventListener("mouseenter", (evt) => {
        rect.setAttribute("fill", "var(--primary-hover)");
        const txLabel = pt.count === 1 ? "1 txn" : `${pt.count} txns`;
        tooltip.textContent = `${pt.label}: ${formatINR(pt.total_paise)} (${txLabel})`;
        const boxRect = container.getBoundingClientRect();
        tooltip.style.left = `${evt.clientX - boxRect.left}px`;
        tooltip.style.top = `${evt.clientY - boxRect.top}px`;
        tooltip.classList.remove("hidden");
      });
      rect.addEventListener("mouseleave", () => {
        rect.setAttribute("fill", "url(#daily-bar-gradient)");
        tooltip.classList.add("hidden");
      });
      svg.appendChild(rect);

      if (idx % labelEvery === 0 || idx === series.length - 1) {
        const lbl = document.createElementNS(svgNS, "text");
        lbl.setAttribute("x", String(x + barW / 2));
        lbl.setAttribute("y", String(height - 10));
        lbl.setAttribute("text-anchor", "middle");
        lbl.setAttribute("font-size", "10.5");
        lbl.setAttribute("fill", "var(--text-muted)");
        lbl.textContent = pt.label;
        svg.appendChild(lbl);
      }
    });

    // Average daily spend reference line
    if (avgDailyPaise > 0 && avgDailyPaise <= maxPaise) {
      const avgY = pad.top + plotH * (1 - avgDailyPaise / maxPaise);
      const avgLine = document.createElementNS(svgNS, "line");
      avgLine.setAttribute("x1", String(pad.left));
      avgLine.setAttribute("x2", String(width - pad.right));
      avgLine.setAttribute("y1", String(avgY));
      avgLine.setAttribute("y2", String(avgY));
      avgLine.setAttribute("stroke", "#f59e0b");
      avgLine.setAttribute("stroke-width", "1.5");
      avgLine.setAttribute("stroke-dasharray", "5 4");
      svg.appendChild(avgLine);

      const avgTag = document.createElementNS(svgNS, "text");
      avgTag.setAttribute("x", String(width - pad.right - 4));
      avgTag.setAttribute("y", String(Math.max(pad.top + 10, avgY - 4)));
      avgTag.setAttribute("text-anchor", "end");
      avgTag.setAttribute("font-size", "10");
      avgTag.setAttribute("font-weight", "700");
      avgTag.setAttribute("fill", "#f59e0b");
      avgTag.textContent = `Avg ${formatINR(avgDailyPaise)}`;
      svg.appendChild(avgTag);
    }

    container.appendChild(svg);
  }

  function renderDonutChart(container, legendContainer, items, totalPaise) {
    clearContainer(container);
    clearContainer(legendContainer);

    if (!items || items.length === 0 || totalPaise <= 0) {
      container.innerHTML = '<div class="empty-state">No category spend</div>';
      legendContainer.innerHTML =
        '<div class="muted-label">Add expenses to view category distribution.</div>';
      return;
    }

    const size = 200;
    const cx = 100;
    const cy = 100;
    const r = 74;
    const strokeW = 24;
    const circumference = 2 * Math.PI * r;

    const svgNS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(svgNS, "svg");
    svg.setAttribute("viewBox", `0 0 ${size} ${size}`);
    svg.setAttribute("width", "200");
    svg.setAttribute("height", "200");

    const centerSub = document.createElementNS(svgNS, "text");
    centerSub.setAttribute("x", String(cx));
    centerSub.setAttribute("y", String(cy - 8));
    centerSub.setAttribute("text-anchor", "middle");
    centerSub.setAttribute("font-size", "11");
    centerSub.setAttribute("fill", "var(--text-muted)");
    centerSub.textContent = "Total";

    const centerVal = document.createElementNS(svgNS, "text");
    centerVal.setAttribute("x", String(cx));
    centerVal.setAttribute("y", String(cy + 13));
    centerVal.setAttribute("text-anchor", "middle");
    centerVal.setAttribute("font-size", "13.5");
    centerVal.setAttribute("font-weight", "700");
    centerVal.setAttribute("fill", "var(--text)");
    centerVal.textContent = formatINR(totalPaise);

    const circles = [];
    let offset = 0;

    items.forEach((item, idx) => {
      const fraction = item.total_paise / totalPaise;
      const dash = fraction * circumference;

      const circle = document.createElementNS(svgNS, "circle");
      circle.setAttribute("cx", String(cx));
      circle.setAttribute("cy", String(cy));
      circle.setAttribute("r", String(r));
      circle.setAttribute("fill", "none");
      circle.setAttribute("stroke", item.category_color || "#64748b");
      circle.setAttribute("stroke-width", String(strokeW));
      circle.setAttribute("stroke-dasharray", `${dash} ${circumference - dash}`);
      circle.setAttribute("stroke-dashoffset", String(-offset));
      circle.setAttribute("transform", `rotate(-90 ${cx} ${cy})`);
      circle.style.cursor = "pointer";
      circle.style.transition = "stroke-width 0.15s ease, opacity 0.15s ease";

      const title = document.createElementNS(svgNS, "title");
      title.textContent = `${item.category_name}: ${formatINR(item.total_paise)} (${item.share_pct}%)`;
      circle.appendChild(title);

      circles.push(circle);
      svg.appendChild(circle);
      offset += dash;
    });

    svg.appendChild(centerSub);
    svg.appendChild(centerVal);
    container.appendChild(svg);

    legendContainer.innerHTML = items
      .map(
        (item, idx) => `
      <div class="legend-row" data-slice-idx="${idx}">
        <div class="legend-left">
          <span class="legend-dot" style="background:${escapeHtml(item.category_color)}"></span>
          <span class="legend-name">${escapeHtml(item.category_icon)} ${escapeHtml(item.category_name)}</span>
        </div>
        <span class="tabular"><strong>${formatINR(item.total_paise)}</strong> <span class="muted-label">(${item.share_pct}%)</span></span>
      </div>
    `
      )
      .join("");

    const legendRows = Array.from(legendContainer.querySelectorAll(".legend-row"));

    function highlightSlice(activeIdx) {
      if (activeIdx === null) {
        circles.forEach((c) => {
          c.setAttribute("stroke-width", String(strokeW));
          c.style.opacity = "1";
        });
        legendRows.forEach((row) => row.classList.remove("active"));
        centerSub.textContent = "Total";
        centerVal.textContent = formatINR(totalPaise);
        return;
      }

      const item = items[activeIdx];
      circles.forEach((c, i) => {
        c.setAttribute("stroke-width", String(i === activeIdx ? strokeW + 4 : strokeW));
        c.style.opacity = i === activeIdx ? "1" : "0.38";
      });
      legendRows.forEach((row, i) => row.classList.toggle("active", i === activeIdx));
      const label = item.category_name.length > 16
        ? `${item.category_name.slice(0, 15)}…`
        : item.category_name;
      centerSub.textContent = `${label} (${item.share_pct}%)`;
      centerVal.textContent = formatINR(item.total_paise);
    }

    circles.forEach((circle, idx) => {
      circle.addEventListener("mouseenter", () => highlightSlice(idx));
      circle.addEventListener("mouseleave", () => highlightSlice(null));
    });
    legendRows.forEach((row, idx) => {
      row.addEventListener("mouseenter", () => highlightSlice(idx));
      row.addEventListener("mouseleave", () => highlightSlice(null));
    });
  }

  window.ExpenseCharts = {
    renderDailyTrendChart,
    renderDonutChart,
  };
})();
