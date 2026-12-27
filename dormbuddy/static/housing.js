"use strict";

const results = document.querySelector("#results");
const { view, user, match } = results.dataset;
const feedback = document.querySelector(".feedback");
const channel = "BroadcastChannel" in window ? new BroadcastChannel("housing") : null;
const pending = new Set();
let revision = 0;
let refreshNeeded = false;
let feedbackTimer;

function report(message, error = false, login = false) {
  clearTimeout(feedbackTimer);
  feedback.classList.toggle("danger", error);
  feedback.replaceChildren(message);
  if (login) {
    const link = document.createElement("a");
    link.href = "/login";
    link.textContent = "Войти";
    feedback.append(" ", link);
  }
  feedbackTimer = setTimeout(() => feedback.replaceChildren(), error ? 10000 : 2500);
}

function removeCard(card) {
  const neighbor = card.nextElementSibling || card.previousElementSibling;
  const target = neighbor?.querySelector(".favorite button");
  const rect = target?.getBoundingClientRect();
  const bottom = document.querySelector(".user-nav")?.getBoundingClientRect().top;
  const available = bottom > innerHeight / 2 ? bottom : innerHeight;
  const visible = rect && rect.top >= 0 && rect.bottom <= available;
  const y = visible ? rect.top : card.querySelector(".favorite button").getBoundingClientRect().top;
  const focused = card.contains(document.activeElement);
  card.remove();
  if (!target) {
    results.replaceChildren(document.querySelector("#empty").content.cloneNode(true));
    if (focused) results.querySelector("h2").focus();
    return;
  }
  // Вернуть соседа на прежнюю высоту, насколько позволяет конец списка.
  window.scrollBy(0, target.getBoundingClientRect().top - y);
  if (focused) target.focus({preventScroll: true});
}

function showState(form, state) {
  const card = form.closest(".listing-card");
  if ((view === "favorites" && !state.favorite) ||
      (view === "shared" && !state.shared_match_ids.includes(Number(match)))) {
    removeCard(card);
    return;
  }
  const button = form.elements.action;
  const label = button.querySelectorAll(".favorite-labels span")[Number(state.favorite)];
  button.value = state.favorite ? "remove" : "add";
  button.setAttribute("aria-pressed", String(state.favorite));
  button.setAttribute("aria-label", label.textContent + " · " + card.querySelector("h1,h2").textContent);
}

class Refusal extends Error {
  constructor(status, detail) {
    super(status === 401 ? "Время сеанса истекло." : detail || "Обнови страницу и попробуй снова.");
    this.login = status === 401;
  }
}

async function requestState(form, body) {
  const response = await fetch(form.getAttribute("action"), {
    method: body ? "POST" : "GET", body, headers: {Accept: "application/json"},
    signal: AbortSignal.timeout(12000), cache: "no-store", redirect: "error"
  });
  if (response.status >= 400 && response.status < 500) {
    const data = await response.json().catch(() => ({}));
    throw new Refusal(response.status, data.detail);
  }
  // Между отправкой и повторным чтением в другой вкладке могли сменить аккаунт.
  if (response.ok && response.headers.get("X-DormBuddy-User") !== user) throw new Refusal(401);
  const data = await response.json();
  if (!response.ok || String(data.listing_id) !== form.dataset.id ||
      typeof data.favorite !== "boolean" || !Array.isArray(data.shared_match_ids)) {
    throw new Error();
  }
  return data;
}

results.addEventListener("submit", async event => {
  const form = event.target;
  const button = event.submitter;
  if (!form.matches(".favorite") || !button || !AbortSignal.timeout) return;
  event.preventDefault();
  if (pending.has(form)) return;
  const body = new FormData(form, button);
  const desired = button.value === "add";
  revision++;
  pending.add(form);
  form.setAttribute("aria-busy", "true");
  button.setAttribute("aria-disabled", "true");
  button.focus({preventScroll: true});
  let reconciled = false;
  try {
    let state;
    try {
      state = await requestState(form, body);
    } catch (error) {
      if (error instanceof Refusal) throw error;
      // Сервер мог завершить транзакцию до разрыва соединения. POST не повторяем.
      reconciled = true;
      state = await requestState(form);
    }
    if (!form.isConnected) return;
    showState(form, state);
    channel?.postMessage({user, id: form.dataset.id});
    if (state.favorite !== desired) {
      report("Изменение не подтверждено. Проверь состояние и попробуй ещё раз.", true);
    } else {
      const shared = state.shared_match_ids.length ? " Есть в общем жилье." : "";
      report(state.favorite ? "В избранном." + shared : "Убрано из избранного.");
    }
  } catch (error) {
    if (error instanceof Refusal && !reconciled) report(error.message, true, error.login);
    else report("Не удалось проверить сохранение. Обнови страницу перед повтором.", true, error.login);
  } finally {
    button.removeAttribute("aria-disabled");
    form.removeAttribute("aria-busy");
    pending.delete(form);
    revision++;
    if (refreshNeeded && !pending.size) refresh();
  }
});

async function fetchResults(url) {
  const response = await fetch(url, {cache: "no-store", signal: AbortSignal.timeout(12000)});
  if (response.redirected) throw new Refusal(401);
  if (!response.ok) throw new Refusal(response.status);
  const html = new DOMParser().parseFromString(await response.text(), "text/html");
  const next = html.querySelector("#results");
  if (!next || next.dataset.user !== user || next.dataset.view !== view) throw new Refusal(401);
  return next;
}

// Перечитываем списки с сервера при возврате из другой вкладки или истории.
// Между окнами передаётся только сигнал об изменении, без состояния пары.
async function refresh() {
  refreshNeeded = pending.size > 0;
  if (refreshNeeded) return;
  const current = ++revision;
  try {
    const next = await fetchResults(location.href);
    if (revision !== current) return;
    if (view === "feed" || view === "detail") {
      for (const form of results.querySelectorAll(".favorite")) {
        const updated = next.querySelector(`.favorite[data-id="${form.dataset.id}"] button`);
        if (updated) showState(form, {favorite: updated.value === "remove"});
      }
    } else {
      const focused = document.activeElement.closest(".listing-card");
      const nextId = focused?.nextElementSibling?.id || focused?.previousElementSibling?.id;
      results.replaceChildren(...next.childNodes);
      setupGalleries();
      if (focused) {
        const anchor = document.getElementById(focused.id) || document.getElementById(nextId);
        (anchor?.querySelector(".favorite button") || results.querySelector("h2"))?.focus({preventScroll:true});
      }
    }
  } catch (error) {
    if (revision === current) report("Список мог измениться. Обнови страницу.", true, error.login);
  }
}

channel?.addEventListener("message", event => {
  if (event.data.user === user) refresh();
});
window.addEventListener("pageshow", event => { if (event.persisted) refresh(); });
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });

results.addEventListener("click", async event => {
  const more = event.target.closest(".more");
  if (!more || event.ctrlKey || event.metaKey || event.shiftKey || !AbortSignal.timeout) return;
  event.preventDefault();
  if (more.hasAttribute("aria-busy")) return;
  more.setAttribute("aria-busy", "true");
  try {
    const next = await fetchResults(more.href);
    const grid = results.querySelector(".listing-grid");
    const count = grid.childElementCount;
    for (const card of next.querySelectorAll(".listing-card")) {
      const existing = document.getElementById(card.id);
      if (existing) {
        for (const link of existing.querySelectorAll("h2 a,.actions a")) link.href = card.querySelector("h2 a").href;
        existing.querySelector("form").setAttribute("action", card.querySelector("form").getAttribute("action"));
      } else {
        grid.append(card);
      }
    }
    revision++;
    history.replaceState(null, "", more.href);
    const following = next.querySelector(".more");
    if (following) more.replaceWith(following);
    else more.remove();
    setupGalleries();
    grid.children[count]?.querySelector("h2 a").focus();
  } catch (error) {
    report("Не удалось загрузить объявления. Попробуй ещё раз.", true, error.login);
  } finally {
    more.removeAttribute("aria-busy");
  }
});
