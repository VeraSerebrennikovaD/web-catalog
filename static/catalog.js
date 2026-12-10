const navigation = document.getElementById("main-nav");
document.querySelectorAll(".password-toggle").forEach(button => {
  const input = document.getElementById(button.getAttribute("aria-controls"));
  button.hidden = false;
  button.addEventListener("click", () => {
    const visible = input.type === "password";
    input.type = visible ? "text" : "password";
    button.setAttribute("aria-pressed", String(visible));
    button.setAttribute("aria-label", visible ? "Скрыть пароль" : "Показать пароль");
    button.title = button.getAttribute("aria-label");
    button.querySelector("[data-password-hidden]").toggleAttribute("hidden", visible);
    button.querySelector("[data-password-visible]").toggleAttribute("hidden", !visible);
  });
});
const navToggle = document.querySelector(".nav-toggle");
if (navigation && navToggle) {
  document.body.classList.add("js");
  navToggle.setAttribute("aria-expanded", "false");
  navToggle.addEventListener("click", () => {
    const open = navToggle.getAttribute("aria-expanded") !== "true";
    navToggle.setAttribute("aria-expanded", String(open));
    navigation.classList.toggle("is-open", open);
  });
}
// Native forms and disclosures keep the interface usable without JavaScript.
document.querySelectorAll("[data-submit-on-change]").forEach(select => {
  select.addEventListener("change", () => select.form.requestSubmit());
});
const menus = document.querySelectorAll(".nav-menu, .report-menu");
document.addEventListener("click", event => menus.forEach(menu => {
  if (!menu.contains(event.target)) menu.open = false;
}));
document.addEventListener("keydown", event => {
  if (event.key === "Escape") menus.forEach(menu => {
    if (menu.open) { menu.open = false; menu.querySelector("summary").focus(); }
  });
});
const source = document.getElementById("chart-data");
// Suggestions follow the same server-side visibility rules as the selected page.
document.querySelectorAll("[data-autocomplete-url]").forEach((input, number) => {
  const wrapper = document.createElement("div"), list = document.createElement("div");
  wrapper.className = "autocomplete";
  input.before(wrapper); wrapper.append(input, list);
  list.id = "suggestions-" + number; list.className = "suggestions"; list.hidden = true;
  list.setAttribute("role", "listbox");
  input.setAttribute("role", "combobox"); input.setAttribute("aria-autocomplete", "list");
  input.setAttribute("aria-controls", list.id); input.setAttribute("aria-expanded", "false");
  input.setAttribute("autocomplete", "off");
  let items = [], active = -1, timer, controller;
  function close() {
    list.hidden = true; input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant"); active = -1;
  }
  function choose(index) {
    const item = items[index]; if (!item) return;
    input.value = item.value; close();
    if (item.href) window.location.assign(item.href + "#person-card");
    else input.form.requestSubmit();
  }
  function highlight(index) {
    active = index;
    [...list.children].forEach((node,i) => node.setAttribute("aria-selected", String(i === active)));
    const node = list.children[active];
    if (node) { input.setAttribute("aria-activedescendant", node.id); node.scrollIntoView({block:"nearest"}); }
  }
  input.addEventListener("input", () => {
    clearTimeout(timer); controller?.abort(); close();
    const q = input.value.trim(); if (!q) return;
    timer = setTimeout(async () => {
      controller = new AbortController();
      try {
        const url = new URL(input.dataset.autocompleteUrl, window.location.origin); url.searchParams.set("q", q);
        const response = await fetch(url, {signal: controller.signal}); if (!response.ok) return;
        const result = await response.json(); if (input.value.trim() !== q) return;
        items = result.items; list.replaceChildren();
        items.forEach((item,i) => {
          const option = document.createElement("div"), label = document.createElement("span"), detail = document.createElement("small");
          option.id = list.id + "-" + i; option.setAttribute("role", "option"); option.setAttribute("aria-selected", "false");
          label.textContent = item.label; detail.textContent = item.detail;
          option.append(label, detail); option.addEventListener("pointerdown", e => { e.preventDefault(); choose(i); });
          list.append(option);
        });
        list.hidden = !items.length; input.setAttribute("aria-expanded", String(!!items.length));
      } catch (error) { if (error.name !== "AbortError") close(); }
    }, 180);
  });
  input.addEventListener("keydown", event => {
    if (list.hidden) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault(); highlight((active + (event.key === "ArrowDown" ? 1 : -1) + items.length) % items.length);
    } else if (event.key === "Enter" && active >= 0) { event.preventDefault(); choose(active); }
    else if (event.key === "Escape") close();
  });
  input.addEventListener("blur", close);
});
if (source) {
  const data = JSON.parse(source.textContent);
  const number = value => value.toLocaleString("ru-RU", {maximumFractionDigits: 2});
  const largest = Math.max(0, ...data.history.map(row => row.bytes || 0));
  const unit = largest >= 1024 ** 3 ? [1024 ** 3, "ГБ"] : largest >= 1024 ** 2 ? [1024 ** 2, "МБ"] : largest >= 1024 ? [1024, "КБ"] : [1, "байт"];
  function lineChart(id, key, label, format) {
    const canvas = document.getElementById(id + "-chart"), tooltip = document.getElementById(id + "-tooltip");
    if (!canvas || !tooltip) return () => {};
    const rows = data.history.filter(row => typeof row[key] === "number" && Number.isFinite(row[key]));
    let points = [], selected = rows.length - 1;
    const describe = row => new Date(row.at).toLocaleDateString("ru-RU") + " / " + format(row[key]) + " / " + (row.modeled ? "Модель" : "Измерение");
    canvas.setAttribute("aria-label", label + ": " + (rows.map(describe).join("; ") || "Нет измерений"));
    function show(index) {
      const point = points[index]; if (!point) return;
      selected = index;
      tooltip.textContent = describe(point);
      tooltip.style.left = Math.max(0, Math.min(canvas.clientWidth - 210, point.x - 105)) + "px";
      tooltip.style.top = Math.max(0, point.y - 60) + "px";
      tooltip.hidden = false;
    }
    canvas.addEventListener("pointermove", event => {
      if (!points.length) return;
      const x = event.clientX - canvas.getBoundingClientRect().left;
      const nearest = points.reduce((best, point, index) => Math.abs(point.x - x) < Math.abs(points[best].x - x) ? index : best, 0);
      show(nearest);
    });
    canvas.addEventListener("pointerleave", () => { tooltip.hidden = true; });
    canvas.addEventListener("focus", () => show(selected));
    canvas.addEventListener("blur", () => { tooltip.hidden = true; });
    canvas.addEventListener("keydown", event => {
      if (event.key === "Escape") tooltip.hidden = true;
      if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
        event.preventDefault();
        show(Math.max(0, Math.min(points.length - 1, selected + (event.key === "ArrowLeft" ? -1 : 1))));
      }
    });
    return function draw() {
      const width = canvas.clientWidth, height = 240, scale = window.devicePixelRatio || 1;
      if (!width) return;
      canvas.width = width * scale; canvas.height = height * scale; canvas.style.height = height + "px";
      const ctx = canvas.getContext("2d");
      ctx.scale(scale, scale); ctx.font = "11px Onest, sans-serif";
      const divisor = key === "bytes" ? unit[0] : 1;
      const values = rows.map(row => row[key] / divisor);
      const max = Math.max(1, ...values);
      const step = 10 ** Math.floor(Math.log10(max / 4));
      const ceiling = key === "index" ? 100 : Math.ceil(max / 4 / step) * step * 4;
      const left = key === "bytes" ? 56 : 40, right = width - 28, top = 30, bottom = height - 34;
      ctx.fillStyle = "#777084"; ctx.strokeStyle = "#e5e1ed"; ctx.lineWidth = 1;
      for (let i = 0; i <= 4; i++) {
        const y = bottom - (bottom - top) * i / 4;
        ctx.beginPath(); ctx.moveTo(left, y); ctx.lineTo(right, y); ctx.stroke();
        ctx.fillText(number(ceiling * i / 4), 0, y + 4);
      }
      if (key === "bytes") ctx.fillText(unit[1], 0, 12);
      const times = rows.map(row => new Date(row.at).getTime());
      const first = Math.min(...times), last = Math.max(...times);
      points = rows.map((row, i) => ({...row,
        x: left + (right - left) * (last === first ? .5 : (times[i] - first) / (last - first)),
        y: bottom - (bottom - top) * values[i] / ceiling
      }));
      ctx.strokeStyle = ctx.fillStyle = "#7960ae"; ctx.lineWidth = 2; ctx.beginPath();
      points.forEach((point, i) => i ? ctx.lineTo(point.x, point.y) : ctx.moveTo(point.x, point.y)); ctx.stroke();
      points.forEach(point => {ctx.beginPath(); ctx.arc(point.x, point.y, 4, 0, Math.PI * 2); ctx.fill();});
      let lastLabel = -100;
      points.forEach((point, i) => {
        if (point.x - lastLabel < 62 && i !== points.length - 1) return;
        if (i !== points.length - 1 && right - point.x < 60) return;
        ctx.fillStyle = "#79678f"; ctx.textAlign = "center";
        ctx.fillText(number(point[key] / divisor), point.x, point.y - 12);
        ctx.fillStyle = "#777084";
        ctx.fillText(new Date(point.at).toLocaleDateString("ru-RU", {day: "2-digit", month: "2-digit"}), point.x, height - 7);
        lastLabel = point.x;
      });
      tooltip.hidden = true;
    };
  }
  const charts = [lineChart("history", "index", "Индекс экологичности", value => number(value) + " из 100"),
                  lineChart("volume", "bytes", "Объём файлов", value => number(value / unit[0]) + " " + unit[1])];
  const draw = () => charts.forEach(chart => chart());
  document.fonts.ready.then(draw);
  let frame;
  window.addEventListener("resize", () => {cancelAnimationFrame(frame); frame = requestAnimationFrame(draw);});
}

// All consequential forms share one confirmation dialog; the server still requires confirm=yes.
const confirmation = document.getElementById("action-confirmation");
let pendingAction = null, approvedForm = null;
function submitConfirmed(form, button) {
  const flag = document.createElement("input");
  flag.type = "hidden"; flag.name = "confirm"; flag.value = "yes";
  form.append(flag);
  try {
    approvedForm = form;
    form.requestSubmit(button || undefined);
  } finally {
    approvedForm = null;
    flag.remove();
  }
}
document.addEventListener("submit", event => {
  const form = event.target;
  if (!(form instanceof HTMLFormElement) || form === approvedForm) return;
  const button = event.submitter || form.querySelector("button[data-confirm]");
  const message = button?.dataset.confirm;
  if (!message) return;
  event.preventDefault();
  if (!confirmation || typeof confirmation.showModal !== "function") {
    if (window.confirm(message)) submitConfirmed(form, button);
    return;
  }
  pendingAction = {form, button};
  document.getElementById("confirmation-message").textContent = message;
  confirmation.querySelector("[data-confirm-accept]").classList.toggle("danger", button.classList.contains("danger"));
  confirmation.showModal();
});
if (confirmation) {
  confirmation.querySelector("[data-confirm-cancel]").addEventListener("click", () => confirmation.close());
  confirmation.querySelector("[data-confirm-accept]").addEventListener("click", () => {
    const action = pendingAction;
    pendingAction = null;
    confirmation.close();
    if (action?.form.isConnected && action.button.isConnected) submitConfirmed(action.form, action.button);
  });
  confirmation.addEventListener("close", () => { pendingAction = null; });
  confirmation.addEventListener("click", event => {
    if (event.target !== confirmation) return;
    const bounds = confirmation.getBoundingClientRect();
    if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) confirmation.close();
  });
}

const notificationForm = document.querySelector("[data-dismiss-notification]");
if (notificationForm) notificationForm.addEventListener("submit", async event => {
  event.preventDefault();
  const button = notificationForm.querySelector("button"); button.disabled = true;
  try {
    const response = await fetch(notificationForm.action, {method: "POST", body: new FormData(notificationForm), headers: {Accept: "application/json"}});
    if (response.ok) notificationForm.closest(".request-toast").remove();
  } catch {
    // Keep the notification available for a retry if the connection is interrupted.
  } finally { button.disabled = false; }
});

// Department and system role determine the permissions offered in the employee form.
const employeeForm = document.querySelector(".employee-form form");
if (employeeForm) {
  const department = employeeForm.querySelector("[name=department]");
  const role = employeeForm.querySelector("[name=role]");
  const create = employeeForm.querySelector("[name=can_create_data]");
  const roleHelp = JSON.parse(document.getElementById("employee-role-help").textContent);
  const groups = ["laboratories", "managed_laboratories"].map(name => {
    const container = document.getElementById("id_" + name);
    const hint = document.createElement("p"); hint.className = "caption";
    hint.setAttribute("role", "status"); container.after(hint);
    return {name, container, hint, inputs: [...container.querySelectorAll("input")]};
  });
  function updateEmployeeOptions() {
    const readOnly = role.value === "auditor", admin = role.value === "admin";
    create.disabled = readOnly || admin;
    if (readOnly || admin) create.checked = admin;
    document.getElementById("id_role_helptext").textContent = roleHelp[role.value] || "";
    groups.forEach(group => {
      const permission = group.name === "managed_laboratories";
      group.container.closest(".form-field").hidden = permission && (readOnly || admin);
      let visible = 0;
      group.inputs.forEach(input => {
        const matches = !!department.value && input.dataset.department === department.value;
        input.closest("label").parentElement.hidden = !matches;
        input.disabled = !matches || (permission && (readOnly || admin));
        if (input.disabled) input.checked = false;
        if (matches) visible++;
      });
      group.hint.hidden = visible > 0;
      group.hint.textContent = department.value ? "В этом подразделении пока нет лабораторий." : "Сначала выберите подразделение.";
      group.container.hidden = visible === 0;
    });
  }
  department.addEventListener("change", updateEmployeeOptions);
  role.addEventListener("change", updateEmployeeOptions);
  updateEmployeeOptions();
}
