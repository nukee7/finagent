(() => {
  "use strict";

  const tokenKey = "portfolio_research_token";
  const userKey = "portfolio_research_user";
  const apiBaseUrl = (window.__PORTFOLIO_API_URL__ || "http://127.0.0.1:8001").replace(/\/$/, "");
  const $ = (selector) => document.querySelector(selector);
  const money = new Intl.NumberFormat("en-IN", {
    style: "currency", currency: "INR", maximumFractionDigits: 0,
  });

  const token = () => localStorage.getItem(tokenKey);
  const storedUser = () => {
    try { return JSON.parse(localStorage.getItem(userKey) || "null"); }
    catch { return null; }
  };

  function showNotice(target, message, kind = "error") {
    const notice = $(target);
    notice.textContent = message;
    notice.className = `notice ${kind}`;
    notice.hidden = false;
  }

  function clearNotice(target) {
    const notice = $(target);
    if (notice) notice.hidden = true;
  }

  async function request(url, options = {}) {
    const headers = { Accept: "application/json", ...(options.headers || {}) };
    if (token()) headers.Authorization = `Bearer ${token()}`;
    if (options.body) headers["Content-Type"] = "application/json";
    const response = await fetch(`${apiBaseUrl}${url}`, { ...options, headers });
    const body = await response.json().catch(() => ({}));
    if (response.status === 401) {
      localStorage.removeItem(tokenKey);
      localStorage.removeItem(userKey);
      window.location.assign("/");
      throw new Error("Your session has ended. Please sign in again.");
    }
    if (!response.ok) throw new Error(body.detail || "Something went wrong. Please try again.");
    return body;
  }

  function initAuth() {
    if (token()) { window.location.replace("/portfolio"); return; }
    let signUp = false;
    const form = $("#auth-form");
    const nameField = $(".name-field");
    const name = $("#name");
    const password = $("#password");

    const toggleAuth = () => {
      signUp = !signUp;
      nameField.hidden = !signUp;
      name.required = signUp;
      password.autocomplete = signUp ? "new-password" : "current-password";
      $("#auth-title").textContent = signUp ? "Create your workspace" : "Welcome back";
      $("#auth-subtitle").textContent = signUp ? "Start tracking and researching your investments." : "Sign in to understand your portfolio.";
      $("#auth-submit").textContent = signUp ? "Create account" : "Sign in";
      $("#auth-switch").innerHTML = signUp
        ? 'Already have an account? <button type="button" class="link-button" id="toggle-auth">Sign in</button>'
        : 'New to Portfolio Research? <button type="button" class="link-button" id="toggle-auth">Create an account</button>';
      $("#toggle-auth").addEventListener("click", toggleAuth);
      clearNotice("#auth-notice");
    };
    $("#toggle-auth").addEventListener("click", toggleAuth);

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (!form.reportValidity()) return;
      const submit = $("#auth-submit");
      submit.disabled = true;
      submit.textContent = signUp ? "Creating account…" : "Signing in…";
      clearNotice("#auth-notice");
      try {
        const payload = { email: $("#email").value.trim(), password: password.value };
        if (signUp) payload.name = name.value.trim();
        const result = await request(`/auth/${signUp ? "signup" : "signin"}`, {
          method: "POST", body: JSON.stringify(payload),
        });
        localStorage.setItem(tokenKey, result.token);
        localStorage.setItem(userKey, JSON.stringify({ name: result.name, email: result.email }));
        window.location.assign("/portfolio");
      } catch (error) {
        showNotice("#auth-notice", error.message);
        submit.disabled = false;
        submit.textContent = signUp ? "Create account" : "Sign in";
      }
    });
  }

  function formatReturn(invested, current) {
    if (current === null || current === undefined || !invested) return { text: "Awaiting price", className: "neutral" };
    const change = current - invested;
    const percent = (change / invested) * 100;
    return { text: `${change >= 0 ? "+" : "−"}${money.format(Math.abs(change))} (${change >= 0 ? "+" : ""}${percent.toFixed(1)}%)`, className: change >= 0 ? "positive" : "negative" };
  }

  const modeConfig = {
    portfolio: {
      title: "Ask about your portfolio",
      placeholder: "What would you like to know?",
      pending: "Looking through your portfolio…",
      empty: "Ask a question to get a clear view of your holdings, allocation, or concentration.",
      suggestions: ["What are my top holdings?", "Am I concentrated?", "How is my portfolio performing?"],
    },
    company: {
      title: "Research a company",
      placeholder: "e.g. What drives its revenue, and what are the risks?",
      pending: "Researching the company — this can take a minute…",
      empty: "Choose a company above, then ask about its business, financials, risks, or thesis.",
      suggestions: ["What does the company do and how does it make money?", "What are the key risks?", "Give me the bull and bear case"],
      picker: { label: "Company <em>(pick a holding or type any company / ticker)</em>", placeholder: "RELIANCE or Infosys", holdings: true },
    },
    mutual_fund: {
      title: "Research a mutual fund",
      placeholder: "e.g. What is its latest NAV and category?",
      pending: "Looking up the fund via AMFI…",
      empty: "Enter a fund name or AMFI scheme code, then ask about its NAV or category.",
      suggestions: ["What is the latest NAV?", "What category is this fund?", "Give me an overview of this fund"],
      picker: { label: "Fund <em>(name or AMFI scheme code)</em>", placeholder: "e.g. HDFC Flexi Cap or 118989", holdings: false },
    },
  };
  let currentMode = "portfolio";

  function renderSuggestions() {
    const box = $("#suggestions");
    box.innerHTML = "<span>Try asking</span>" + modeConfig[currentMode].suggestions
      .map((text) => `<button type="button">${escapeHtml(text)}</button>`).join("");
    box.querySelectorAll("button").forEach((button) => button.addEventListener("click", () => ask(button.textContent)));
  }

  function setMode(mode) {
    currentMode = mode;
    const config = modeConfig[mode];
    document.querySelectorAll(".mode-tab").forEach((tab) => {
      const active = tab.dataset.mode === mode;
      tab.classList.toggle("active", active);
      tab.setAttribute("aria-selected", String(active));
    });
    const picker = config.picker;
    $("#company-picker").hidden = !picker;
    if (picker) {
      $("#company-picker").querySelector(".field span").innerHTML = picker.label;
      const input = $("#company-input");
      input.placeholder = picker.placeholder;
      input.setAttribute("list", picker.holdings ? "holdings-list" : "");
      input.value = "";
    }
    $("#chat-title").textContent = config.title;
    $("#question").placeholder = config.placeholder;
    $("#chat-messages").innerHTML = `<div class="empty-chat"><span class="spark">✦</span><p>${escapeHtml(config.empty)}</p></div>`;
    renderSuggestions();
  }

  function renderPortfolio(portfolio) {
    $("#holdings-list").innerHTML = portfolio.positions
      .map((p) => `<option value="${escapeHtml(p.ticker)}">${escapeHtml(p.name)}</option>`).join("");
    $("#total-invested").textContent = money.format(portfolio.total_invested || 0);
    $("#total-current").textContent = portfolio.total_current_value == null ? "Awaiting price" : money.format(portfolio.total_current_value);
    const totalReturn = formatReturn(portfolio.total_invested, portfolio.total_current_value);
    const totalReturnElement = $("#total-return");
    totalReturnElement.textContent = totalReturn.text;
    totalReturnElement.className = totalReturn.className;
    $("#as-of").textContent = portfolio.position_count ? `${portfolio.position_count} position${portfolio.position_count === 1 ? "" : "s"}` : "No positions yet";

    const list = $("#positions");
    if (!portfolio.positions.length) {
      list.innerHTML = '<div class="empty-portfolio"><span class="spark">✦</span><h2>Your portfolio is empty</h2><p>Add your first holding to start tracking it and asking research questions.</p></div>';
      return;
    }
    const sorted = [...portfolio.positions].sort((a, b) => (b.current_value ?? b.invested_value) - (a.current_value ?? a.invested_value));
    list.innerHTML = sorted.map((position) => {
      const value = position.current_value ?? position.invested_value;
      const totalValue = (portfolio.total_current_value ?? portfolio.total_invested) || 1;
      const weight = (value / totalValue) * 100;
      const gain = formatReturn(position.invested_value, position.current_value);
      return `<article class="position-card">
        <div class="position-main"><div><h3>${escapeHtml(position.ticker)}</h3><p>${escapeHtml(position.name)} · ${escapeHtml(position.exchange)}</p></div><button class="delete-button" data-delete="${escapeHtml(position.position_id)}" aria-label="Remove ${escapeHtml(position.ticker)}">Remove</button></div>
        <div class="position-values"><strong>${money.format(value)}</strong><span>${weight.toFixed(1)}% of portfolio</span></div>
        <div class="position-meta"><span>${position.quantity} units · avg. ${money.format(position.avg_buy_price)}</span><span class="${gain.className}">${gain.text}</span></div>
      </article>`;
    }).join("");
    document.querySelectorAll("[data-delete]").forEach((button) => button.addEventListener("click", () => removePosition(button.dataset.delete)));
  }

  function escapeHtml(value) {
    return String(value ?? "").replace(/[&<>'"]/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;" })[char]);
  }

  async function loadPortfolio() {
    const portfolio = await request("/portfolio");
    renderPortfolio(portfolio);
  }

  async function removePosition(id) {
    if (!window.confirm("Remove this position from your portfolio?")) return;
    try { await request(`/portfolio/positions/${encodeURIComponent(id)}`, { method: "DELETE" }); await loadPortfolio(); }
    catch (error) { showNotice("#portfolio-notice", error.message); }
  }

  function appendMessage(role, html) {
    const messages = $("#chat-messages");
    const empty = $(".empty-chat");
    if (empty) empty.remove();
    const article = document.createElement("article");
    article.className = `message ${role}`;
    article.innerHTML = html;
    messages.append(article);
    messages.scrollTop = messages.scrollHeight;
    return article;
  }

  async function ask(question) {
    const text = question.trim();
    if (!text) return;
    const payload = { question: text, mode: currentMode };
    if (currentMode !== "portfolio") {
      const subject = $("#company-input").value.trim();
      const noun = currentMode === "mutual_fund" ? "a fund" : "a company";
      if (!subject) { $("#company-input").focus(); showNotice("#portfolio-notice", `Choose or enter ${noun} first.`); return; }
      clearNotice("#portfolio-notice");
      payload.company = subject;
    }
    const label = currentMode !== "portfolio" ? `[${payload.company}] ` : "";
    appendMessage("user", `<p>${escapeHtml(label + text)}</p>`);
    $("#question").value = "";
    const pending = appendMessage("assistant pending", `<p>${escapeHtml(modeConfig[currentMode].pending)}</p>`);
    try {
      const result = await request("/query", { method: "POST", body: JSON.stringify(payload) });
      const findings = result.key_findings?.length ? `<ul>${result.key_findings.map((item) => `<li>${escapeHtml(item)}</li>`).join("")}</ul>` : "";
      pending.className = "message assistant";
      pending.innerHTML = `<p>${escapeHtml(result.answer)}</p>${findings}`;
    } catch (error) {
      pending.className = "message assistant error-message";
      pending.innerHTML = `<p>${escapeHtml(error.message)}</p>`;
    }
  }

  function initPortfolio() {
    if (!token()) { window.location.replace("/"); return; }
    const user = storedUser();
    $("#user-name").textContent = user?.name || user?.email || "";
    loadPortfolio().catch((error) => showNotice("#portfolio-notice", error.message));
    $("#logout-button").addEventListener("click", () => { localStorage.removeItem(tokenKey); localStorage.removeItem(userKey); window.location.assign("/"); });
    $("#show-add-button").addEventListener("click", () => { $("#position-form").hidden = false; $("#show-add-button").hidden = true; $("#position-form input").focus(); });
    $("#close-add-button").addEventListener("click", () => { $("#position-form").hidden = true; $("#show-add-button").hidden = false; });
    $("#position-form").addEventListener("submit", async (event) => {
      event.preventDefault(); const form = event.currentTarget; if (!form.reportValidity()) return;
      const values = Object.fromEntries(new FormData(form));
      values.ticker = values.ticker.trim().toUpperCase(); values.name = values.name.trim(); values.quantity = Number(values.quantity); values.avg_buy_price = Number(values.avg_buy_price); if (!values.sector) delete values.sector;
      try { await request("/portfolio/positions", { method: "POST", body: JSON.stringify(values) }); form.reset(); form.hidden = true; $("#show-add-button").hidden = false; clearNotice("#portfolio-notice"); await loadPortfolio(); }
      catch (error) { showNotice("#portfolio-notice", error.message); }
    });
    $("#refresh-button").addEventListener("click", async (event) => {
      const button = event.currentTarget; button.disabled = true; button.textContent = "Refreshing…";
      try { const result = await request("/portfolio/refresh-prices", { method: "POST" }); await loadPortfolio(); showNotice("#portfolio-notice", `Prices refreshed for ${result.positions_updated} position${result.positions_updated === 1 ? "" : "s"}.`, "success"); }
      catch (error) { showNotice("#portfolio-notice", error.message); }
      finally { button.disabled = false; button.textContent = "Refresh prices"; }
    });
    $("#chat-form").addEventListener("submit", (event) => { event.preventDefault(); ask($("#question").value); });
    document.querySelectorAll(".mode-tab").forEach((tab) => tab.addEventListener("click", () => { if (!tab.disabled) setMode(tab.dataset.mode); }));
    renderSuggestions();
  }

  document.addEventListener("DOMContentLoaded", () => document.body.classList.contains("auth-page") ? initAuth() : initPortfolio());
})();
