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
  function context(id, height = 180) {
    const canvas = document.getElementById(id);
    if (!canvas || !canvas.clientWidth) return null;
    const width = canvas.clientWidth, scale = window.devicePixelRatio || 1;
    canvas.width = width * scale; canvas.height = height * scale;
    canvas.style.height = height + "px";
    const ctx = canvas.getContext("2d");
    ctx.scale(scale, scale); ctx.font = "11px Onest, sans-serif";
    return {ctx, width, height};
  }
  let historyPoints = [];
  function history() {
    const surface = context("history-chart", 240); if (!surface) return;
    const {ctx, width, height} = surface;
    const left = 48, right = width - 28, top = 26, bottom = height - 34;
    const rows = data.history.filter(row => row.index !== null);
    const times = rows.map(row => new Date(row.at).getTime());
    const first = Math.min(...times), last = Math.max(...times);
    ctx.fillStyle = "#777084"; ctx.strokeStyle = "#e5e1ed"; ctx.lineWidth = 1;
    for (let value = 0; value <= 100; value += 25) {
      const y = bottom - (bottom - top) * value / 100;
      ctx.beginPath(); ctx.moveTo(left,y); ctx.lineTo(right,y); ctx.stroke();
      ctx.fillText(value,0,y+4);
    }
    historyPoints = rows.map((row,i) => ({...row,
      x: left + (right-left) * (last === first ? .5 : (times[i]-first)/(last-first)),
      y: bottom - (bottom-top)*row.index/100
    }));
    ctx.strokeStyle = ctx.fillStyle = "#7960ae";
    ctx.lineWidth = 2; ctx.beginPath();
    historyPoints.forEach((p,i) => i ? ctx.lineTo(p.x,p.y) : ctx.moveTo(p.x,p.y)); ctx.stroke();
    historyPoints.forEach(p => {
      ctx.beginPath(); ctx.arc(p.x,p.y,4,0,Math.PI*2); ctx.fill();
    });
    let lastLabel = -100;
    historyPoints.forEach((p,i) => {
      if (p.x-lastLabel < 48 && i !== historyPoints.length-1) return;
      if (i !== historyPoints.length-1 && right-p.x < 45) return;
      ctx.fillStyle = "#79678f"; ctx.textAlign = "center";
      ctx.fillText(p.index.toLocaleString("ru-RU", {maximumFractionDigits:2}), p.x, p.y-12);
      ctx.fillStyle = "#777084";
      ctx.fillText(new Date(p.at).toLocaleDateString("ru-RU",{day:"2-digit",month:"2-digit"}),p.x,height-7);
      lastLabel = p.x;
    }); ctx.textAlign = "left";
    document.getElementById("history-chart").setAttribute("aria-label", "Индекс экологичности: " + rows.map(row =>
      new Date(row.at).toLocaleDateString("ru-RU") + ": " + row.index + (row.modeled ? ", модель" : ", измерение")).join("; "));
  }
  const historyCanvas = document.getElementById("history-chart"), tooltip = document.getElementById("history-tooltip");
  if (historyCanvas && tooltip) {
    historyCanvas.addEventListener("pointermove", event => {
      if (!historyPoints.length) return;
      const bounds = historyCanvas.getBoundingClientRect(), x = event.clientX-bounds.left;
      const p = historyPoints.reduce((a,b) => Math.abs(a.x-x)<Math.abs(b.x-x) ? a : b);
      tooltip.textContent = new Date(p.at).toLocaleDateString("ru-RU") + " / " + p.index.toLocaleString("ru-RU") + " из 100 / " + (p.modeled ? "Модель" : "Измерение");
      tooltip.style.left = Math.max(0, Math.min(bounds.width-210, p.x-105)) + "px";
      tooltip.style.top = Math.max(0, p.y-55) + "px"; tooltip.hidden = false;
    });
    historyCanvas.addEventListener("pointerleave", () => { tooltip.hidden = true; });
  }
  function draw() {
    history();
  }
  document.fonts.ready.then(draw);
  let frame;
  window.addEventListener("resize",()=>{cancelAnimationFrame(frame);frame=requestAnimationFrame(draw);});
  document.addEventListener("toggle",draw,true);
}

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
