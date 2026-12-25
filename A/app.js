/* Клиент A «Кабинет абонента». Роль A.
   Экраны: А1 Мои приборы, А2 Ввод показаний, А3 История расхода,
   А4 Обращения (подача, исправления, карточка дела с редакциями). */

const ROLE = "A";
const el = id => document.getElementById(id);
let screenId = "a1";
let renderSeq = 0;          // защита от гонки: экран должен отрисоваться последним
let selAccount = "", selMeter = "";
let caseRef = null;          // номер дела для открытой карточки на А4

/* ---------- служебное ---------- */

async function refreshDiag() {
  const st = el("status");
  try {
    const d = await apiGet("/diag", ROLE);
    if (d.status !== 200) throw new Error("код " + d.status);
    showStatus(st, true, "Сервис работает. Схема БД: V" +
      d.data.schemaVersion + ". Последняя команда: " +
      (d.data.lastCommand || "нет"));
    return d.data;
  } catch (e) {
    showStatus(st, false, "Сервис недоступен на " + API_BASE +
      " — запустите run_api.bat (" + e.message + ")");
    return null;
  }
}

async function accountsList() {
  try {
    const d = await apiGet("/state?entity=accounts", ROLE);
    return (d.data && d.data.items) || [];
  } catch (e) {
    return [];   // сервис недоступен — экран всё равно строится (П-08)
  }
}

async function metersList(account) {
  const q = account ? "&account=" + encodeURIComponent(account) : "";
  try {
    const d = await apiGet("/state?entity=meters" + q, ROLE);
    return (d.data && d.data.items) || [];
  } catch (e) {
    return [];   // сервис недоступен — экран всё равно строится (П-08)
  }
}

function accountSelect(all, value, onChange) {
  return select(
    all.map(a => ({ value: a.code, label: a.code + " — " + a.address })),
    value, onChange);
}

/* ---------- А1. Мои приборы ---------- */

async function renderA1(box, token) {
  const accounts = await accountsList();
  const meters = await metersList(selAccount);
  if (!selAccount && accounts.length) selAccount = accounts[0].code;
  const cur = meters.find(m => m.code === selMeter) || meters[0];
  if (cur) selMeter = cur.code;
  if (token !== renderSeq) return;
  const pick = h("div", { class: "bar" },
    h("span", null, "Лицевой счёт:"),
    accountSelect(accounts, selAccount, v => { selAccount = v; selMeter = ""; showScreen(); }));

  const card = h("div", { class: "screen" }, h("h2", null, "А1. Мои приборы"), pick);

  if (cur) {
    card.append(h("p", null,
      "Прибор ", h("b", null, cur.code),
      " установлен " + cur.installed_on,
      cur.removed_on ? ", выведен " + cur.removed_on : ", действует"));
    const rd = await apiGet("/state?entity=readings&meter=" +
      encodeURIComponent(cur.code), ROLE);
    card.append(label2("Показания прибора " + cur.code),
      table(
        [{ t: "Дата", f: r => r.rdate },
         { t: "Значение, м³", f: r => r.value },
         { t: "Источник", f: r => r.source }],
        (rd.data && rd.data.items) || []));
  } else {
    card.append(h("p", { class: "muted" }, "По счёту нет приборов"));
  }
  box.append(card);
}

/* ---------- А2. Ввод показаний ---------- */

const DRAFT_KEY = "pm02-draft-a2";

function saveDraft(f) { localStorage.setItem(DRAFT_KEY, JSON.stringify(f)); }
function loadDraft() { try { return JSON.parse(localStorage.getItem(DRAFT_KEY)) || {}; } catch (e) { return {}; } }
function clearDraft() { localStorage.removeItem(DRAFT_KEY); }

async function renderA2(box, token) {
  const accounts = await accountsList();
  if (!selAccount && accounts.length) selAccount = accounts[0].code;
  const meters = await metersList(selAccount);
  if (!selMeter && meters.length) selMeter = meters[0].code;
  const draft = loadDraft();
  if (token !== renderSeq) return;

  const accSel = accountSelect(accounts, selAccount,
    v => { selAccount = v; selMeter = ""; showScreen(); });
  const metSel = select(meters.map(m => ({ value: m.code, label: m.code })),
    selMeter, v => { selMeter = v; showScreen(); });

  const date = h("input", { type: "date", value: draft.rdate || "" });
  const value = h("input", { type: "number", min: "0", step: "1",
    value: draft.value == null ? "" : draft.value });
  const basis = h("input", { type: "text", value: draft.basis || "ежемесячный замер" });
  [date, value, basis].forEach(i => i.addEventListener("input", () =>
    saveDraft({ rdate: date.value, value: value.value, basis: basis.value })));

  const prevBox = h("div");
  const resultBox = h("div");

  async function doPreview() {
    prevBox.textContent = "";
    if (!selMeter || !value.value || !date.value) {
      prevBox.append(h("p", { class: "error-box" }, "Заполните прибор, дату и значение"));
      return;
    }
    const q = "/preview_charge?meter=" + encodeURIComponent(selMeter) +
      "&value=" + encodeURIComponent(value.value) +
      "&rdate=" + encodeURIComponent(date.value);
    const d = await apiGet(q, ROLE);
    if (d.status !== 200) {
      prevBox.append(h("p", { class: "error-box" }, errText(d.data, d.status)));
      return;
    }
    const res = d.data.result;
    if (!res || !res.ok) {
      prevBox.append(h("p", { class: "error-box" },
        "Расчёт невозможен: " + (res && res.reason || "нет предыдущего замера")));
      return;
    }
    prevBox.append(
      h("p", { class: "ok-box" },
        "Предварительный расчёт (без записи в базу). Правило V" +
        d.data.ruleVersion + ". Предыдущий замер: " +
        (d.data.prev ? d.data.prev.rdate + " — " + d.data.prev.value + " м³" : "нет")),
      table(
        [{ t: "Расход, м³", f: () => res.volume },
         { t: "В норме, м³", f: () => res.base_volume },
         { t: "Сверх нормы, м³", f: () => res.over_volume },
         { t: "Плата в норме, руб.", f: () => res.base_amount },
         { t: "Плата сверх, руб.", f: () => res.over_amount },
         { t: "Итого, руб.", f: () => h("b", null, res.amount) }],
        [res]));
  }

  async function doSubmit() {
    resultBox.textContent = "";
    if (!selAccount || !selMeter || !value.value || !date.value) {
      resultBox.append(h("p", { class: "error-box" }, "Заполните все поля"));
      return;
    }
    const r = await runCmd("submit_reading", {
      account: selAccount, meter: selMeter, rdate: date.value,
      value: Number(value.value), basis: basis.value,
    }, ROLE);
    if (r) {
      clearDraft();
      date.value = ""; value.value = "";
      resultBox.append(h("p", { class: "ok-box" },
        "Заявка подана: дело №" + r.caseId + ", версия " + r.version +
        ". Состояние видно на экране А4."));
    }
    refreshDiag();
  }

  box.append(h("div", { class: "screen" },
    h("h2", null, "А2. Ввод показаний"),
    h("p", { class: "muted" }, "Черновик сохраняется локально и подставляется при повторном открытии."),
    h("div", { class: "bar" },
      h("span", null, "Лицевой счёт:"), accSel,
      h("span", null, "Прибор:"), metSel),
    h("div", { class: "bar" },
      h("span", null, "Дата замера:"), date,
      h("span", null, "Значение, м³:"), value,
      h("span", null, "Основание:"), basis),
    h("div", { class: "bar" },
      btn("Рассчитать (без записи)", doPreview, "ghost"),
      btn("Подать заявку", doSubmit)),
    prevBox, resultBox));
}

/* ---------- А3. История расхода ---------- */

async function renderA3(box, token) {
  const accounts = await accountsList();
  if (!selAccount && accounts.length) selAccount = accounts[0].code;
  const meters = await metersList(selAccount);
  if (!meters.find(m => m.code === selMeter) && meters.length) selMeter = meters[0].code;

  const q = selMeter ? "&meter=" + encodeURIComponent(selMeter) :
    "&account=" + encodeURIComponent(selAccount);
  const d = await apiGet("/state?entity=charges" + q, ROLE);
  const rows = (d.data && d.data.items) || [];
  if (token !== renderSeq) return;

  const card = h("div", { class: "screen" }, h("h2", null, "А3. История расхода"),
    h("div", { class: "bar" },
      h("span", null, "Лицевой счёт:"),
      accountSelect(accounts, selAccount, v => { selAccount = v; selMeter = ""; showScreen(); }),
      h("span", null, "Прибор:"),
      select(meters.map(m => ({ value: m.code, label: m.code })),
        selMeter, v => { selMeter = v; showScreen(); })),
    table(
      [{ t: "Прибор", f: r => r.meter_code },
       { t: "Период", f: r => r.period },
       { t: "Замеры, м³", f: r => r.prev_value + " → " + r.curr_value },
       { t: "Расход, м³", f: r => r.volume },
       { t: "В норме, руб.", f: r => r.base_amount },
       { t: "Сверх, руб.", f: r => r.over_amount },
       { t: "Итого, руб.", f: r => h("b", null, r.amount) },
       { t: "Месяц", f: r => r.closed ? "закрыт" : "открыт" }],
      rows),
    lineChart(rows.map(r => r.volume), rows.map(r => r.period.slice(5)),
      "Расход по месяцам, м³"));

  box.append(card);
}

/* ---------- А4. Обращения ---------- */

function caseCard(c, onClose) {
  const box = h("div", { class: "screen" },
    h("h2", null, "Карточка дела №" + c.id),
    h("p", null,
      "Тип: " + (c.req.kind === "correction" ? "исправление замера" : "показание"),
      " · Прибор " + c.req.meter_code + " · состояние ",
      statePill(c.req.state), " · редакция " + c.req.version));

  if (c.req.return_reason) {
    box.append(h("p", { class: "error-box" },
      "Причина возврата/отказа: " + c.req.return_reason));
  }

  box.append(label2("Редакции (сравнение значений)"),
    table(
      [{ t: "Версия", f: e => e.version },
       { t: "Дата", f: e => e.rdate || "—" },
       { t: "Значение, м³", f: e => e.value == null ? "—" : e.value },
       { t: "Основание", f: e => e.basis || "—" },
       { t: "Изменения", f: e => {
           if (e.version === 1) return "первая редакция";
           const p = c.editions.find(x => x.version === e.version - 1);
           const diff = [];
           if (p && p.value !== e.value) diff.push("значение " + p.value + "→" + e.value);
           if (p && p.rdate !== e.rdate) diff.push("дата " + (p.rdate || "—") + "→" + (e.rdate || "—"));
           return diff.join("; ") || "без изменений";
         } }],
      c.editions));

  if (c.decisions.length) {
    box.append(label2("Решения инспектора"),
      table(
        [{ t: "№", f: d => d.id },
         { t: "Вердикт", f: d => VERDICT_RU[d.verdict] || d.verdict }],
        c.decisions),
      h("p", { class: "muted" },
        "Пояснения инспектора абоненту не раскрываются (профиль A)."));
  }

  if (c.charges.length) {
    box.append(label2("Начисления по делу"),
      table(
        [{ t: "№", f: r => r.id },
         { t: "Период", f: r => r.period },
         { t: "Расход, м³", f: r => r.volume },
         { t: "Сумма, руб.", f: r => r.amount },
         { t: "Статус", f: r => r.status || (r.closed ? "закрыто" : "действует") }],
        c.charges));
  }

  box.append(label2("История дела"),
    table(
      [{ t: "Момент", f: e => e.ts.replace("T", " ").slice(0, 19) },
       { t: "Событие", f: e => e.new_state || e.old_state || "" }],
      c.events));

  if (c.req.state === "returned" && (c.allowedActions || []).includes("revise")) {
    box.append(btn("Исправить и отправить снова", () => reviseDialog(c.req), ""));
  }
  box.append(btn("Закрыть карточку", onClose || (() => {}), "ghost"));
  return box;
}

function reviseDialog(req) {
  form("Исправление дела №" + req.id, [
    { name: "value", label: "Значение, м³", type: "number", required: true,
      value: req.value == null ? "" : req.value },
    { name: "rdate", label: "Дата замера", type: "date", value: req.rdate || "" },
    { name: "basis", label: "Основание", type: "text", value: "уточнённый замер" },
  ], async vals => {
    const r = await runCmd("revise", {
      reqId: req.id, expected_version: req.version,
      value: Number(vals.value), rdate: vals.rdate, basis: vals.basis,
    }, ROLE);
    if (r) { caseRef = req.id; showScreen(); }
  });
}

async function renderA4(box, token) {
  const accounts = await accountsList();
  const meters = await metersList(selAccount);
  if (!selAccount && accounts.length) selAccount = accounts[0].code;
  if (!meters.find(m => m.code === selMeter) && meters.length) selMeter = meters[0].code;

  const d = await apiGet("/state?entity=cases", ROLE);
  const rows = (d.data && d.data.items) || [];
  if (token !== renderSeq) return;

  const card = h("div", { class: "screen" }, h("h2", null, "А4. Обращения"),
    h("div", { class: "bar" },
      btn("Подать показание", () => { screenId = "a2"; showScreen(); }, "ghost"),
      btn("Исправить замер", () => correctionDialog(accounts, meters)),
      h("span", { class: "muted" },
        "Исправление подаётся по номеру конкретного замера (Ф-25).")),
    table(
      [{ t: "№", f: r => r.id },
       { t: "Тип", f: r => r.kind === "correction" ? "исправление" : "показание" },
       { t: "Прибор", f: r => r.meter_code },
       { t: "Дата", f: r => r.rdate || "—" },
       { t: "Значение, м³", f: r => r.value == null ? "—" : r.value },
       { t: "Состояние", f: r => statePill(r.state) },
       { t: "Ред.", f: r => r.version },
       { t: "", f: r => btn("Карточка", async () => { caseRef = r.id; showScreen(); }, "ghost") }],
      rows));

  if (caseRef) {
    const c = await apiGet("/case?id=" + caseRef, ROLE);
    if (token !== renderSeq) return;
    if (c.status === 200) card.append(caseCard(c.data, () => { caseRef = null; showScreen(); }));
    else card.append(h("p", { class: "error-box" }, errText(c.data, c.status)));
  }

  box.append(card);
}

async function correctionDialog(accounts, meters) {
  form("Исправление замера", [
    { name: "account", label: "Лицевой счёт", type: "select",
      options: accounts.map(a => ({ value: a.code, label: a.code + " — " + a.address })),
      value: selAccount },
    { name: "meter", label: "Прибор", type: "select",
      options: meters.map(m => ({ value: m.code, label: m.code })), value: selMeter },
    { name: "readingId", label: "№ замера", type: "number", required: true,
      hint: "Номер показания из таблицы экрана А1" },
    { name: "newValue", label: "Верное значение, м³", type: "number", required: true },
    { name: "reason", label: "Причина", type: "text", required: true,
      value: "техническая ошибка замера" },
  ], async vals => {
    const r = await runCmd("request_correction", {
      account: vals.account, meter: vals.meter,
      readingId: Number(vals.readingId),
      newValue: Number(vals.newValue), reason: vals.reason,
    }, ROLE);
    if (r) { caseRef = r.caseId; showScreen(); }
  });
}

/* ---------- каркас ---------- */

const SCREENS = [
  { id: "a1", title: "А1 Мои приборы", render: renderA1 },
  { id: "a2", title: "А2 Ввод показаний", render: renderA2 },
  { id: "a3", title: "А3 История расхода", render: renderA3 },
  { id: "a4", title: "А4 Обращения", render: renderA4 },
];

function showScreen() {
  const box = el("screen");
  const token = ++renderSeq;
  box.textContent = "";
  el("nav").textContent = "";
  SCREENS.forEach(s => el("nav").append(
    h("button", { class: s.id === screenId ? "act" : "",
      onclick: () => { screenId = s.id; showScreen(); } }, s.title)));
  SCREENS.find(s => s.id === screenId).render(box, token);
}

showScreen();
refreshDiag();
setInterval(refreshDiag, 20000);
