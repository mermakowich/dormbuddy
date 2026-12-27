const buddyQuestion = document.querySelector("#question");

if (buddyQuestion) {
  for (const prompt of document.querySelectorAll("[data-prompt]")) {
    prompt.addEventListener("click", () => {
      buddyQuestion.value = prompt.textContent.trim();
      buddyQuestion.focus();
    });
  }
}

for (const form of document.querySelectorAll("[data-wait]")) {
  form.addEventListener("submit", () => {
    const button = form.querySelector("button[type='submit']");
    button.disabled = true;
    button.textContent = form.dataset.wait;
    form.setAttribute("aria-busy", "true");
  });
}

const conversation = document.querySelector(".conversation");
if (conversation) conversation.scrollTop = conversation.scrollHeight;

const profile = document.querySelector("[data-profile]");
if (profile) {
  const {mode, university_id: university, dormitory_id: dormitory,
    published, lives_elsewhere: consent, category} = profile.elements;
  const search = profile.querySelector("#dorm-search");
  const rows = [...profile.querySelectorAll("[data-address]")];
  const clean = text => text.toLowerCase().replace(/ё/g, "е").replace(/[^а-яa-z0-9]/g, "");

  function updateDirectory() {
    const term = clean(search.value);
    for (const row of rows) {
      row.hidden = (university.value && row.dataset.university !== university.value) ||
        !clean(row.querySelector("div").textContent + row.dataset.aliases).includes(term);
    }
    profile.querySelector("[data-empty]").hidden = rows.some(row => !row.hidden);
  }

  function updateProfile() {
    for (const panel of profile.querySelectorAll("[data-mode]")) {
      panel.hidden = panel.dataset.mode !== mode.value;
      for (const control of panel.querySelectorAll("input, select, button")) control.disabled = panel.hidden;
    }
    university.required = mode.value === "dorm";
    for (const group of dormitory.querySelectorAll("optgroup")) {
      group.hidden = group.disabled = group.dataset.university !== university.value;
    }
    if (dormitory.selectedOptions[0]?.closest("optgroup")?.disabled) dormitory.value = "";
    const assigned = profile.dataset.assigned;
    const available = mode.value === "dorm" && published.value === "yes" && dormitory.value &&
      (!assigned || assigned === dormitory.value);
    consent.disabled = profile.querySelector("[data-consent]").hidden = !available;
    if (!available) consent.checked = false;

    const row = rows.find(row => row.dataset.address === dormitory.value);
    profile.querySelector("[data-address-label]").textContent = row?.querySelector("p")?.textContent || "";
    const hint = profile.querySelector("#category-note");
    hint.textContent = ({
      applicant: "Если корпус ещё не назначили, выбери вуз и разреши поиск по всему вузу.",
      postgraduate: "Расскажи, какие условия нужны для учёбы и исследовательской работы.",
      teacher: "Расскажи, в какое время дома нужна тишина для подготовки к занятиям.",
      staff: "Расскажи, как совмещаешь работу и домашние дела."
    })[category.value] || "";
    updateDirectory();
  }
  profile.querySelector("[data-search]").hidden = false;
  for (const row of rows) {
    const choose = row.querySelector("button");
    choose.hidden = false;
    choose.addEventListener("click", () => {
      university.value = row.dataset.university;
      dormitory.value = row.dataset.address;
      updateProfile();
      row.closest("details").open = false;
      dormitory.focus();
    });
  }
  for (const field of [mode, university, dormitory, category, published]) field.addEventListener("change", updateProfile);
  search.addEventListener("input", updateDirectory);
  search.addEventListener("keydown", event => { if (event.key === "Enter") event.preventDefault(); });
  updateProfile();
}

// Вертикальное движение навсегда отменяет горизонтальный жест.
function horizontalSwipe(element, done, move = () => {}) {
  let start;
  element.addEventListener("pointerdown", event => {
    if (!event.isPrimary || event.button || event.target.closest("button,a,input,select,textarea")) return;
    start = {id:event.pointerId, x:event.clientX, y:event.clientY};
    element.setPointerCapture(start.id);
  });
  element.addEventListener("pointermove", event => {
    if (start?.id !== event.pointerId) return;
    const dx = event.clientX - start.x, dy = event.clientY - start.y;
    if (Math.abs(dy) > 10 && Math.abs(dy) >= Math.abs(dx)) {
      start = null;
      move(0);
    } else if (Math.abs(dx) > 8) move(dx);
  });
  element.addEventListener("pointerup", event => {
    if (start?.id !== event.pointerId) return;
    const dx = event.clientX - start.x, dy = event.clientY - start.y;
    start = null;
    move(0);
    if (Math.abs(dx) >= 70 && Math.abs(dx) > 2 * Math.abs(dy)) done(Math.sign(dx));
  });
  element.addEventListener("lostpointercapture", () => { start = null; move(0); });
}

function setupGallery(controls) {
  if (!controls.hidden) return;
  controls.hidden = false;
  const gallery = controls.parentElement;
  const img = gallery.querySelector("img");
  const frames = gallery.querySelector("template").content.querySelectorAll("a");
  img.draggable = false;
  let index = 0;
  let request = 0;
  function show(direction) {
    const next = (index + direction + frames.length) % frames.length;
    const id = ++request;
    const image = new Image();
    const status = controls.querySelector("span");
    image.onload = () => {
      if (id !== request) return;
      index = next;
      img.src = image.src;
      img.alt = frames[next].textContent;
      status.textContent = (next + 1) + " / " + frames.length;
      if (!matchMedia("(prefers-reduced-motion: reduce)").matches) {
        img.animate([{opacity:.55}, {opacity:1}], {duration:180});
      }
    };
    image.onerror = () => { if (id === request) status.textContent = "Нет фото"; };
    image.src = frames[next].href;
  }
  controls.addEventListener("click", event => {
    if (event.target.dataset.direction) show(Number(event.target.dataset.direction));
  });
  horizontalSwipe(gallery, direction => show(-direction));
}
function setupGalleries() {
  for (const controls of document.querySelectorAll(".gallery-controls[hidden]")) setupGallery(controls);
}
setupGalleries();

const library = document.querySelector("#media_key");
if (library) {
  const preview = document.querySelector(".admin-preview");
  library.addEventListener("change", () => {
    const item = library.selectedOptions[0].dataset;
    preview.hidden = !item.preview;
    preview.alt = item.alt || "";
    preview.src = item.preview || "/static/media/fallback.svg";
  });
}
