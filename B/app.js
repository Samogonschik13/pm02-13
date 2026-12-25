/* Клиент B «Расчётный центр». Роли: B — расчётчик, S — контролёр начислений
   (переключатель в шапке; права проверяет сервис).
   Экраны: Б1 Карточка прибора, Б2 Разбор заявки, Б3 Проверка и проведение,
   Б4 История операции. Панель диагностики (Ф-20) — постоянная, под шапкой. */

const el = id => document.getElementById(id);
let screenId = "b1";
let renderSeq = 0;          // защита от гонки: экран должен отрисоваться последним
let profile = "B";
let selAccount = "", selMeter = "";
let caseRef = null;

/* ---------- служебное ---------- */

async function refreshDiag() {
  const st = el("status"), rf = el("refusal");
  try {
    const d = await apiGet("/diag", profile);
    if (d.status !== 200) throw new Error("код " + d.status);
    showStatus(st, true, "Сервис работает. Схема БД: V" + d.data.schemaVersion +
      ". Последняя команда: " + (d.data.lastCommand || "нет"));
    rf.textContent = "Панель диагностики (Ф-20): " +
      (d.data.lastRefusal ? "последний отказ — " + d.data.lastRefusal
                          : "отказов не было");
    return d.data;
  } catch (e) {
    showStatus(st, false, "Сервис недоступен на " + API_BASE +
      " — запустите run_api.bat (" + e.message + ")");
    return null;
  }
}

async function accountsList() {
  try {
    const d = await apiGet("/state?entity=accounts", profile);
    return (d.data && d.data.items) || [];
  } catch (e) {
    return [];   // сервис недоступен — экран всё равно строится (П-08)
  }
}

async function metersList(account) {
  const q = account ? "&account=" + encodeURIComponent(account) : "";
  try {
    const d = await apiGet("/state?entity=meters" + q, profile);
    return (d.data && d.data.items) || [];
  } catch (e) {
    return [];   // сервис недоступен — экран всё равно строится (П-08)
  }
}

function accountSelect(all, value, onChange) {
  return select(all.map(a => ({ value: a.code, label: a.code + " — " + a.address })),
    value, onChange);
}

function meterSelect(meters, value, onChange) {
  return select(meters.map(m => ({ value: m.code, label: m.code })),
    value, onChange);
}

/* ---------- Б1. Карточка прибора ---------- */

async function renderB1(box, token) {
  const accounts = await accountsList();
  if (!selAccount && accounts.length) selAccount = accounts[0].code;
  const meters = await metersList(selAccount);
  if (!meters.find(m => m.code === selMeter) && meters.length) selMeter = meters[0].code;

  const rd = selMeter ? await apiGet("/state?entity=readings&meter=" +
    encodeURIComponent(selMeter), profile) : { data: { items: [] } };
  const ch = selMeter ? await apiGet("/state?entity=charges&meter=" +
    encodeURIComponent(selMeter), profile) : { data: { items: [] } };
  const cl = selAccount ? await apiGet("/state?entity=closings&account=" +
    encodeURIComponent(selAccount), profile) : { data: { items: [] } };
  if (token !== renderSeq) return;

  const actions = h("div", { class: "bar" },
    btn("Добавить лицевой счёт", addAccountDialog, "ghost"),
    btn("Добавить прибор", addMeterDialog, "ghost"),
    btn("Закрыть месяц", closeMonthDialog, "ghost"),
    btn("Замена прибора", replaceMeterDialog, "ghost"),
    h("span", { class: "muted" },
      "Справочники, закрытие месяца и замена прибора — операции контролёра (S)."));

  const card = h("div", { class: "screen" }, h("h2", null, "Б1. Карточка прибора"),
    h("div", { class: "bar" },
      h("span", null, "Лицевой счёт:"),
      accountSelect(accounts, selAccount, v => { selAccount = v; selMeter = ""; showScreen(); }),
      h("span", null, "Прибор:"),
      meterSelect(meters, selMeter, v => { selMeter = v; showScreen(); })),
    actions,
    label2("Показания"),
    table(
      [{ t: "№", f: r => r.id },
       { t: "Дата", f: r => r.rdate },
       { t: "Значение, м³", f: r => r.value },
       { t: "Источник", f: r => r.source }],
      (rd.data && rd.data.items) || [], "Выберите прибор"),
    label2("Начисления"),
    table(
      [{ t: "№", f: r => r.id },
       { t: "Период", f: r => r.period },
       { t: "Замеры, м³", f: r => r.prev_value + " → " + r.curr_value },
       { t: "Расход, м³", f: r => r.volume },
       { t: "Сумма, руб.", f: r => r.amount },
       { t: "Правило", f: r => r.rule_version == null ? "—" : "V" + r.rule_version },
       { t: "Статус", f: r => r.status || (r.closed ? "закрыто" : "действует") }],
      (ch.data && ch.data.items) || [], "Начислений нет"),
    label2("Закрытые месяцы счёта"),
    table(
      [{ t: "Месяц", f: r => r.month },
       { t: "Итог, руб.", f: r => r.total },
       { t: "Дата закрытия", f: r => r.closed_on }],
      (cl.data && cl.data.items) || [], "Месяцы не закрывались"));

  box.append(card);
}

function addAccountDialog() {
  form("Новый лицевой счёт", [
    { name: "code", label: "Код счёта", type: "text", required: true },
    { name: "address", label: "Адрес", type: "text", required: true },
  ], async v => {
    const r = await runCmd("add_account", { code: v.code, address: v.address }, profile);
    if (r) showScreen();
  });
}

function addMeterDialog() {
  form("Новый прибор учёта", [
    { name: "code", label: "Код прибора", type: "text", required: true },
    { name: "account", label: "Лицевой счёт", type: "text", required: true,
      value: selAccount },
    { name: "installedOn", label: "Дата установки", type: "date", required: true },
  ], async v => {
    const r = await runCmd("add_meter",
      { code: v.code, account: v.account, installedOn: v.installedOn }, profile);
    if (r) { selMeter = v.code; showScreen(); }
  });
}

function closeMonthDialog() {
  form("Закрытие месяца (Ф-07)", [
    { name: "account", label: "Лицевой счёт", type: "text", value: selAccount,
      required: true },
    { name: "month", label: "Месяц", type: "text", hint: "формат ГГГГ-ММ, например 2027-02" },
  ], async v => {
    const r = await runCmd("close_month", { account: v.account, month: v.month }, profile);
    if (r) showScreen();
  });
}

function replaceMeterDialog() {
  form("Замена прибора (Ф-25)", [
    { name: "account", label: "Лицевой счёт", type: "text", value: selAccount, required: true },
    { name: "oldMeter", label: "Старый прибор", type: "text", value: selMeter, required: true },
    { name: "newMeter", label: "Новый прибор", type: "text", required: true },
    { name: "rdate", label: "Дата замены", type: "date", required: true },
    { name: "oldLastValue", label: "Последний замер старого, м³", type: "number", required: true },
    { name: "newFirstValue", label: "Первый замер нового, м³", type: "number", required: true },
  ], async v => {
    const r = await runCmd("replace_meter", {
      account: v.account, oldMeter: v.oldMeter, newMeter: v.newMeter,
      rdate: v.rdate, oldLastValue: Number(v.oldLastValue),
      newFirstValue: Number(v.newFirstValue),
    }, profile);
    if (r) { selMeter = v.newMeter; showScreen(); }
  });
}

/* ---------- Б2. Разбор заявки ---------- */

let filterState = "", filterKind = "", filterQ = "";

async function renderB2(box, token) {
  const q = ["entity=cases"];
  if (filterState) q.push("state=" + filterState);
  if (filterKind) q.push("kind=" + filterKind);
  if (filterQ) q.push("q=" + encodeURIComponent(filterQ));
  const d = await apiGet("/state?" + q.join("&"), profile);
  const rows = (d.data && d.data.items) || [];
  if (token !== renderSeq) return;

  const stSel = select([
    { value: "", label: "все состояния" },
    ...Object.keys(STATE_RU).map(s => ({ value: s, label: STATE_RU[s] })),
  ], filterState, v => { filterState = v; showScreen(); });
  const kindSel = select([
    { value: "", label: "все типы" },
    { value: "reading", label: "показание" },
    { value: "correction", label: "исправление" },
  ], filterKind, v => { filterKind = v; showScreen(); });
  const qInp = h("input", { type: "text", placeholder: "№, счёт или прибор",
    value: filterQ });
  qInp.addEventListener("change", () => { filterQ = qInp.value.trim(); showScreen(); });

  box.append(h("div", { class: "screen" }, h("h2", null, "Б2. Разбор заявки"),
    h("div", { class: "bar" },
      h("span", null, "Состояние:"), stSel, h("span", null, "Тип:"), kindSel,
      h("span", null, "Поиск:"), qInp),
    table(
      [{ t: "№", f: r => r.id },
       { t: "Тип", f: r => r.kind === "correction" ? "исправление" : "показание" },
       { t: "Счёт", f: r => r.account_code },
       { t: "Прибор", f: r => r.meter_code },
       { t: "Дата", f: r => r.rdate || "—" },
       { t: "Значение, м³", f: r => r.value == null ? "—" : r.value },
       { t: "Причина", f: r => r.reason || "—" },
       { t: "Состояние", f: r => statePill(r.state) },
       { t: "Ред.", f: r => r.version },
       { t: "Действия", f: r => caseButtons(r) }],
      rows)));
}

function caseButtons(r) {
  const allowed = r.allowedActions || [];
  const wrap = h("div");
  wrap.append(btn("Карточка", async () => { caseRef = r.id; screenId = "b3"; showScreen(); }, "ghost"));
  if (allowed.includes("return_req")) {
    wrap.append(btn("Вернуть", () => reasonDialog(r, "return_req"), "ghost"));
  }
  if (allowed.includes("reject_req")) {
    wrap.append(btn("Отклонить", () => reasonDialog(r, "reject_req"), "ghost"));
  }
  if (allowed.includes("accept_req")) {
    if (r.kind === "correction" && profile !== "S") {
      wrap.append(pill("проведение — контролёр (S)", "warn"));
    } else {
      wrap.append(btn("Провести", () => acceptDialog(r), ""));
    }
  }
  return wrap;
}

function reasonDialog(r, action) {
  form(action === "return_req" ? "Возврат дела №" + r.id : "Отказ по делу №" + r.id, [
    { name: "reason", label: "Причина", type: "textarea", required: true,
      value: action === "return_req" ? "Уточните показание" : "" },
  ], async v => {
    const r2 = await runCmd(action,
      { reqId: r.id, expected_version: r.version, reason: v.reason }, profile);
    if (r2) showScreen();
  });
}

function acceptDialog(r) {
  form("Проведение дела №" + r.id, [
    { name: "ver", label: "Ожидаемая версия", type: "number", value: r.version,
      required: true, hint: "Версия из таблицы; при устаревании сервис вернёт 409" },
  ], async v => {
    const r2 = await runCmd("accept_req",
      { reqId: r.id, expected_version: Number(v.ver) }, profile);
    if (r2) {
      const parts = [];
      if (r2.charge) parts.push("квитанция: " + r2.charge.volume + " м³, " +
        r2.charge.amount + " руб.");
      if (r2.recalculated) parts.push("пересчитано интервалов: " + r2.recalculated.length);
      if (r2.diffLines) parts.push("строк разницы: " + r2.diffLines.length);
      toast("Дело №" + r.id + " проведено (версия " + r2.version + ")" +
        (parts.length ? ". " + parts.join("; ") : ""), true);
      showScreen();
    }
  });
}

/* ---------- Б3. Проверка и проведение ---------- */

async function renderB3(box, token) {
  const accounts = await accountsList();
  if (!selAccount && accounts.length) selAccount = accounts[0].code;
  const meters = await metersList(selAccount);
  if (!meters.find(m => m.code === selMeter) && meters.length) selMeter = meters[0].code;

  const card = h("div", { class: "screen" }, h("h2", null, "Б3. Проверка и проведение"));

  if (caseRef) {
    const c = await apiGet("/case?id=" + caseRef, profile);
    if (token !== renderSeq) return;
    if (c.status === 200) {
      const req = c.data.req;
      card.append(h("p", null, "Дело №" + req.id + " (",
        req.kind === "correction" ? "исправление" : "показание", "), прибор ",
        h("b", null, req.meter_code), ", состояние ", statePill(req.state),
        ", редакция " + req.version));
      if (req.reason) card.append(h("p", { class: "muted" }, "Причина: " + req.reason));
      if (req.return_reason) {
        card.append(h("p", { class: "error-box" }, "Возврат/отказ: " + req.return_reason));
      }
      card.append(label2("Редакции"),
        table(
          [{ t: "Версия", f: e => e.version },
           { t: "Дата", f: e => e.rdate || "—" },
           { t: "Значение, м³", f: e => e.value == null ? "—" : e.value },
           { t: "Основание", f: e => e.basis || e.reason || "—" }],
          c.data.editions));

      if (req.state === "submitted" && req.kind === "reading") {
        const pv = await apiGet("/preview_charge?meter=" +
          encodeURIComponent(req.meter_code) + "&value=" + req.value +
          "&rdate=" + (req.rdate || ""), profile);
        if (pv.status === 200 && pv.data.result && pv.data.result.ok) {
          const res = pv.data.result;
          card.append(h("p", { class: "ok-box" },
            "Проверочный расчёт (Ф-03): " + res.volume + " м³ — в норме " +
            res.base_volume + " м³ (" + res.base_amount + " руб.), сверх " +
            res.over_volume + " м³ (" + res.over_amount + " руб.). Итого: " +
            res.amount + " руб. Правило V" + pv.data.ruleVersion + "."));
        } else {
          card.append(h("p", { class: "error-box" }, "Проведение отклонит заявку: " +
            (pv.data.result && pv.data.result.reason || "нет предыдущего замера")));
        }
        card.append(btn("Провести (записать начисление)", () => acceptDialog(req), ""));
      } else if (req.state === "submitted" && req.kind === "correction") {
        card.append(btn("Провести исправление (контролёр S)",
          () => acceptDialog(req), profile === "S" ? "" : "ghost"));
      }

      if (req.state === "decided" && (c.data.allowedActions || []).includes("confirm_outcome")) {
        card.append(h("p", null, "Инспектор принял решение, итог подтверждается в B."),
          btn("Подтвердить итог (версия " + req.version + ")",
            async () => {
              const r2 = await runCmd("confirm_outcome",
                { reqId: req.id, expected_version: req.version }, profile);
              if (r2) showScreen();
            }, ""));
      }

      card.append(label2("События дела"),
        table(
          [{ t: "Момент", f: e => e.ts.replace("T", " ").slice(0, 19) },
           { t: "Роль", f: e => e.profile },
           { t: "Событие", f: e => e.new_state || e.old_state || "" }],
          c.data.events));
    } else {
      card.append(h("p", { class: "error-box" }, errText(c.data, c.status)));
    }
    card.append(btn("Закрыть карточку", () => { caseRef = null; showScreen(); }, "ghost"));
  }

  const d = await apiGet("/state?entity=cases", profile);
  const rows = (d.data && d.data.items) || [];
  if (token !== renderSeq) return;
  card.append(label2("Выберите дело"),
    table(
      [{ t: "№", f: r => r.id },
       { t: "Тип", f: r => r.kind === "correction" ? "исправление" : "показание" },
       { t: "Прибор", f: r => r.meter_code },
       { t: "Значение, м³", f: r => r.value == null ? "—" : r.value },
       { t: "Состояние", f: r => statePill(r.state) },
       { t: "Ред.", f: r => r.version },
       { t: "", f: r => btn("Открыть", () => { caseRef = r.id; showScreen(); }, "ghost") }],
      rows));

  box.append(card);
}

/* ---------- Б4. История операции ---------- */

async function renderB4(box, token) {
  const ev = await apiGet("/state?entity=events", profile);
  const imp = await apiGet("/state?entity=imports", profile);
  const dg = await refreshDiag();
  if (token !== renderSeq) return;

  const fileInp = h("input", { type: "file", accept: ".csv,text/csv" });
  const previewBox = h("div");

  fileInp.addEventListener("change", () => {
    const f = fileInp.files[0];
    if (!f) return;
    const reader = new FileReader();
    reader.onload = async () => {
      previewBox.textContent = "";
      const r = await runCmd("preview_import",
        { filename: f.name, text: reader.result }, profile);
      if (!r) return;
      previewBox.append(
        h("p", { class: r.valid ? "ok-box" : "error-box" },
          (r.valid ? "Файл корректен" : "Найдены ошибки") + ": строк " + r.totalRows +
          (r.errors.length ? "; первая: строка " + r.errors[0].row + ", поле " +
            r.errors[0].field + " — " + r.errors[0].reason : "")),
        table(
          [{ t: "Строка", f: r => r.row },
           { t: "Прибор", f: r => r.meter },
           { t: "Дата", f: r => r.date },
           { t: "Значение, м³", f: r => r.value }],
          r.rows || [], "Строк нет"));
      previewBox.append(btn("Импортировать пакет (S)",
        async () => {
          const imp2 = await runCmd("import_readings",
            { filename: f.name, text: reader.result }, profile);
          if (imp2) {
            toast("Импорт: принято " + imp2.accepted + ", пропущено " +
              imp2.skipped + ", отклонено " + imp2.rejected, true);
            showScreen();
          }
          /* отказ: экран не перерисовывается — выбранный файл и превью
             остаются на месте (Ф-27: отказ с сохранением ввода, П-04) */
        }, profile === "S" ? "" : "ghost"));
    };
    reader.readAsText(f, "utf-8");
  });

  const card = h("div", { class: "screen" }, h("h2", null, "Б4. История операции"),
    label2("Импорт показаний из CSV (Ф-08, П-04)"),
    h("div", { class: "bar" }, fileInp),
    previewBox,
    label2("Журнал импорта"),
    table(
      [{ t: "№", f: r => r.id },
       { t: "Файл", f: r => r.filename },
       { t: "Принято", f: r => r.accepted },
       { t: "Пропущено", f: r => r.skipped },
       { t: "Отклонено", f: r => r.rejected },
       { t: "Причина отказа", f: r => r.reason || "—" }],
      (imp.data && imp.data.items) || []),
    label2("Обновление схемы (П-11)"),
    h("div", { class: "bar" },
      h("span", null, "Текущая версия схемы: V" + (dg ? dg.schemaVersion : "?")),
      btn("Миграция V1 → V2",
        async () => {
          const r = await runCmd("migrate", {}, profile);
          if (r) { toast("Схема обновлена: V" + r.schemaVersion, true); showScreen(); }
        }, profile === "S" ? "" : "ghost"),
      h("span", { class: "muted" }, "Повтор безопасен: ключи и записи не меняются")),
    label2("Выгрузка сводки по снимку (S, Ф-20)"),
    h("div", { class: "bar" },
      h("input", { type: "number", id: "snapId", placeholder: "№ снимка", min: "1" }),
      btn("Скачать report.csv", async () => {
        const n = document.getElementById("snapId").value;
        if (!n) { toast("Укажите номер снимка", false); return; }
        const r = await apiGet("/report?snapshot=" + encodeURIComponent(n), profile);
        if (r.status !== 200) {
          toast("Отказ " + r.status + ": " + errText(r.data, r.status), false);
          return;
        }
        const blob = new Blob([r.data], { type: "text/csv;charset=utf-8" });
        const a = h("a", { href: URL.createObjectURL(blob), download: "report.csv" });
        document.body.append(a); a.click(); a.remove();
        toast("Файл report.csv скачан", true);
      }, profile === "S" ? "" : "ghost"),
      h("span", { class: "muted" },
        "Снимки создаёт инспектор (клиент C, экран В4).")),
    label2("Журнал событий"),
    table(
      [{ t: "№", f: r => r.id },
       { t: "Момент", f: r => r.ts.replace("T", " ").slice(0, 19) },
       { t: "Роль", f: r => r.profile },
       { t: "Объект", f: r => r.object_type + " №" + r.object_id },
       { t: "Событие", f: r => r.new_state || r.old_state || "" }],
      ((ev.data && ev.data.items) || []).slice(-25).reverse()));

  box.append(card);
}

/* ---------- каркас ---------- */

const SCREENS = [
  { id: "b1", title: "Б1 Карточка прибора", render: renderB1 },
  { id: "b2", title: "Б2 Разбор заявки", render: renderB2 },
  { id: "b3", title: "Б3 Проверка и проведение", render: renderB3 },
  { id: "b4", title: "Б4 История операции", render: renderB4 },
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

el("profile").addEventListener("change", e => {
  profile = e.target.value;
  toast("Профиль: " + profile, true);
  showScreen();
  refreshDiag();
});

showScreen();
refreshDiag();
setInterval(refreshDiag, 20000);
