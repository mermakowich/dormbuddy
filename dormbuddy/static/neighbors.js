"use strict";

const deck = document.querySelector("#deck");
const decision = document.querySelector("#decision");
const reduced = matchMedia("(prefers-reduced-motion: reduce)");
let saving = false;

function approve(button) {
  if (saving || decision.open) return;
  const name = deck.querySelector("#candidate-name").textContent;
  decision.querySelector("h2").textContent = button.value === "skip"
    ? "Пропустить анкету навсегда? " + name
    : "Предложить знакомство? " + name;
  decision.returnValue = "";
  decision.addEventListener("close", () => {
    if (decision.returnValue === "confirm") save(button);
  }, {once: true});
  decision.showModal();
}

function setupCandidate() {
  const card = deck.querySelector(".candidate");
  const skip = card?.querySelector("button[value=skip]");
  if (!skip) return;
  skip.hidden = false;
  deck.querySelector(".gesture-hint").hidden = false;
  const choose = direction => approve(direction < 0 ? skip : card.querySelector("button[value=like]"));
  card.addEventListener("keydown", event => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    choose(event.key === "ArrowLeft" ? -1 : 1);
  });
  horizontalSwipe(card, choose, dx => {
    if (!reduced.matches && !saving) {
      card.style.transform = dx ? "translateX(" + Math.max(-12, Math.min(12, dx / 6)) + "px)" : "";
    }
  });
  card.querySelector("form").addEventListener("submit", event => {
    event.preventDefault();
    if (event.submitter === skip) approve(skip);
    else if (event.submitter) save(event.submitter);
  });
}

async function save(button) {
  if (saving || !button.isConnected) return;
  const form = button.form;
  const card = form.closest(".candidate");
  const body = new FormData(form, button);
  saving = true;
  form.setAttribute("aria-busy", "true");
  for (const control of form.querySelectorAll("button")) control.setAttribute("aria-disabled", "true");
  const alert = form.querySelector("[role=alert]");
  alert.hidden = true;
  try {
    const response = await fetch(form.getAttribute("action"), {
      method:"POST", headers:{Accept:"application/json"}, body, redirect:"error", signal:AbortSignal.timeout(12000)
    });
    const data = await response.json();
    if (!response.ok || String(data.target_id) !== card.dataset.target) throw new Error();
    const next = await fetch(data.next_url, {cache:"no-store", signal:AbortSignal.timeout(12000)});
    if (!next.ok || next.redirected) throw new Error();
    const html = new DOMParser().parseFromString(await next.text(), "text/html");
    const updated = html.querySelector("#deck");
    if (updated?.dataset.user !== deck.dataset.user) throw new Error();
    const position = card.getBoundingClientRect().top;
    deck.replaceChildren(...updated.childNodes);
    history.replaceState(null, "", data.next_url);
    setupCandidate();
    const target = deck.querySelector(".notice.success,.candidate,.empty");
    if (!target.matches(".candidate")) target.tabIndex = -1;
    target.focus({preventScroll:true});
    const y = target.getBoundingClientRect().top;
    if (y < 0 || y > innerHeight - 100) window.scrollBy(0, y - Math.max(12, position));
    if (!reduced.matches) target.animate([{opacity:.65, transform:"translateX(12px)"}, {opacity:1, transform:"none"}], {duration:190});
  } catch {
    // Даже при потере ответа первое решение могло сохраниться.
    const link = document.createElement("a");
    link.href = "/neighbors";
    link.textContent = "Обновить подбор";
    alert.replaceChildren("Не удалось проверить результат. Решение могло сохраниться. ", link);
    alert.hidden = false;
    link.focus();
    return;
  }
  saving = false;
}

setupCandidate();
