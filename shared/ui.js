/* Общие элементы интерфейса трёх клиентов: таблицы, статусы, формы,
   диаграммы, сообщения. Без фреймворков (общий модуль shared/). */

const STATE_RU = {
  submitted: "подано", returned: "возвращено", accepted: "проведено",
  decided: "решено", completed: "завершено", rejected: "отклонено",
};
const STATE_KIND = {
  submitted: "warn", returned: "warn", accepted: "ok",
  decided: "ok", completed: "ok", rejected: "bad",
};

const VERDICT_RU = { confirmed: "замер подтверждён", reread: "нужно перечитать" };

function h(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v);
  }
  for (const kid of kids.flat(2)) {
    if (kid == null || kid === false) continue;
    e.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return e;
}

function pill(text, kind) {
  return h("span", { class: "pill " + (kind || "") }, text);
}

function statePill(s) {
  return pill(STATE_RU[s] || s, STATE_KIND[s] || "");
}

function btn(label, onClick, kind) {
  return h("button", { class: kind || "", onclick: onClick }, label);
}

/* cols: [{t: "Заголовок", f: r => узел|строка, cls: ""}] */
function table(cols, rows, emptyMsg) {
  const t = h("table");
  t.append(h("tr", null, ...cols.map(c => h("th", null, c.t))));
  if (!rows || !rows.length) {
    t.append(h("tr", null,
      h("td", { colspan: cols.length, class: "muted" }, emptyMsg || "Записей нет")));
    return t;
  }
  rows.forEach(r => t.append(h("tr", null,
    ...cols.map(c => h("td", { class: c.cls || "" }, c.f(r))))));
  return t;
}

/* Модальная форма. fields: {name, label, type, value, options, required, hint} */
function form(title, fields, onOk) {
  const overlay = h("div", { class: "overlay" });
  const box = h("form", { class: "dialog" });
  box.append(h("h2", null, title));
  const inputs = {};
  fields.forEach(f => {
    let inp;
    if (f.type === "select") {
      inp = h("select", null, ...f.options.map(o =>
        h("option", { value: o.value }, o.label)));
      if (f.value != null) inp.value = f.value;
    } else if (f.type === "textarea") {
      inp = h("textarea", { rows: 6 });
      if (f.value != null) inp.value = f.value;
    } else {
      inp = h("input", { type: f.type || "text", step: "1" });
      if (f.value != null) inp.value = f.value;
    }
    inputs[f.name] = inp;
    box.append(h("label", { class: "frow" },
      h("span", null, f.label + (f.required ? " *" : "")), inp,
      f.hint ? h("small", { class: "muted" }, f.hint) : null));
  });
  const err = h("p", { class: "ferr" });
  box.append(err,
    h("div", { class: "fbtns" },
      btn("Отмена", () => overlay.remove(), "ghost"),
      h("button", { type: "submit" }, "OK")));
  box.addEventListener("submit", ev => {
    ev.preventDefault();
    const vals = {};
    for (const [k, inp] of Object.entries(inputs)) vals[k] = inp.value;
    try { onOk(vals); overlay.remove(); }
    catch (e) { err.textContent = e.message || String(e); }
  });
  overlay.append(box);
  document.body.append(overlay);
}

function toast(msg, ok) {
  const t = h("div", { class: "toast " + (ok ? "ok" : "bad") }, msg);
  document.body.append(t);
  setTimeout(() => t.remove(), 5000);
}

function errText(d, status) {
  return (d && (d.message || d.reason)) || ("код " + status);
}

/* Команда к сервису: успех — тост и данные; отказ — тост с причиной.
   Недоступный сервис — явный отказ без ложного успеха (П-08): ввод
   остаётся на экране, черновик не очищается. */
async function runCmd(action, args, profile) {
  let r;
  try {
    r = await apiCommand(action, args, profile);
  } catch (e) {
    toast("Сервис недоступен (" + e.message + "). Команда не отправлена.", false);
    return null;
  }
  if (r.status >= 200 && r.status < 300) {
    toast("Выполнено: " + action, true);
    return r.data;
  }
  toast("Отказ " + r.status + ": " + errText(r.data, r.status), false);
  return null;
}

/* Простая линейная диаграмма SVG: значения по месяцам. */
function lineChart(values, labels, title) {
  const W = 660, H = 230, P = 46;
  if (!values.length) return h("p", { class: "muted" }, "Нет данных для графика");
  const max = Math.max(...values, 1), n = values.length;
  const x = i => P + (n === 1 ? W / 2 : i * (W - P * 2) / (n - 1));
  const y = v => H - P - v * (H - P * 2) / max;
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 0 " + W + " " + H);
  svg.setAttribute("class", "chart");
  const put = (tag, attrs, text) => {
    const e = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    if (text != null) e.textContent = text;
    svg.append(e);
  };
  put("line", { x1: P, y1: H - P, x2: W - P + 10, y2: H - P, stroke: "#b7c3cd" });
  put("line", { x1: P, y1: P - 14, x2: P, y2: H - P, stroke: "#b7c3cd" });
  const pts = values.map((v, i) => x(i) + "," + y(v)).join(" ");
  put("polyline", { points: pts, fill: "none", stroke: "#1565c0", "stroke-width": 2 });
  values.forEach((v, i) => {
    put("circle", { cx: x(i), cy: y(v), r: 4, fill: "#1565c0" });
    put("text", { x: x(i), y: y(v) - 10, "text-anchor": "middle",
      "font-size": 11, fill: "#1f2933" }, v);
    put("text", { x: x(i), y: H - P + 16, "text-anchor": "middle",
      "font-size": 10, fill: "#61707d" }, labels[i]);
  });
  if (title) put("text", { x: P, y: 20, "font-size": 12, fill: "#61707d" }, title);
  return svg;
}

function select(options, value, onChange) {
  const s = h("select", { onchange: e => onChange(e.target.value) },
    ...options.map(o => h("option", { value: o.value }, o.label)));
  if (value != null) s.value = value;
  return s;
}

function label2(text) {
  return h("h2", null, text);
}
