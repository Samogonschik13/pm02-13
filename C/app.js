/* Клиент C «Инспектор отклонений». Роль C.
   Экраны: В1 Периоды, В2 Сигналы расхода, В3 Проверка замера (решение),
   В4 Акты сверки, отборы и снимки. Решение видно в B, итог — в A. */

const el = id => document.getElementById(id);
let screenId = "v1";
let renderSeq = 0;          // защита от гонки: экран должен отрисоваться последним
let selAccount = "", selMeter = "";
let caseRef = null;

/* ---------- служебное ---------- */

async function refreshDiag() {
  const st = el("status");
  try {
    const d = await apiGet("/diag", "C");
    if (d.status !== 200) throw new Error("код " + d.status);
    showStatus(st, true, "Сервис работает. Схема БД: V" + d.data.schemaVersion +
      ". Последняя команда: " + (d.data.lastCommand || "нет"));
    return d.data;
  } catch (e) {
    showStatus(st, false, "Сервис недоступен на " + API_BASE +
      " — запустите run_api.bat (" + e.message + ")");
    return null;
  }
}

async function accountsList() {
  try {
    const d = await apiGet("/state?entity=accounts", "C");
    return (d.data && d.data.items) || [];
  } catch (e) {
    return [];   // сервис недоступен — экран всё равно строится (П-08)
  }
}

async function metersList(account) {
  const q = account ? "&account=" + encodeURIComponent(account) : "";
  try {
    const d = await apiGet("/state?entity=meters" + q, "C");
    return (d.data && d.data.items) || [];
  } catch (e) {
    return [];   // сервис недоступен — экран всё равно строится (П-08)
  }
}

function accountSelect(all, value, onChange) {
  return select(all.map(a => ({ value: a.code, label: a.code + " — " + a.address })),
    value, onChange);
}

/* ---------- В1. Периоды ---------- */

async function renderV1(box, token) {
  const accounts = await accountsList();
  if (!selAccount && accounts.length) selAccount = accounts[0].code;
  const meters = await metersList(selAccount);
  if (!meters.find(m => m.code === selMeter) && meters.length) selMeter = meters[0].code;

  const q = "/state?entity=periods&account=" + encodeURIComponent(selAccount) +
    (selMeter ? "&meter=" + encodeURIComponent(selMeter) : "");
  const d = await apiGet(q, "C");
  if (token !== renderSeq) return;
  if (d.status !== 200) {
    box.append(h("p", { class: "error-box" }, errText(d.data, d.status)));
    return;
  }

  box.append(h("div", { class: "screen" }, h("h2", null, "В1. Периоды"),
    h("div", { class: "bar" },
      h("span", null, "Лицевой счёт:"),
      accountSelect(accounts, selAccount, v => { selAccount = v; selMeter = ""; showScreen(); }),
      h("span", null, "Прибор:"),
      select(meters.map(m => ({ value: m.code, label: m.code })),
        selMeter, v => { selMeter = v; showScreen(); })),
    table(
      [{ t: "Прибор", f: r => r.meter },
       { t: "Период", f: r => r.period },
       { t: "Замеры, м³", f: r => r.prevValue + " → " + r.currValue },
       { t: "Расход, м³", f: r => r.volume },
       { t: "Сумма, руб.", f: r => r.amount },
       { t: "Период", f: r => pill(r.openClosed, r.closed ? "muted" : "ok") }],
      d.data.items || [])));
}

/* ---------- В2. Сигналы расхода ---------- */

async function renderV2(box, token) {
  const thr = h("input", { type: "number", min: "0", step: "1", value: "5" });
  const out = h("div");

  async function load(tk) {
    out.textContent = "";
    const d = await apiGet("/state?entity=signals&threshold=" +
      encodeURIComponent(thr.value || "5"), "C");
    if (tk !== renderSeq) return;
    if (d.status !== 200) {
      out.append(h("p", { class: "error-box" }, errText(d.data, d.status)));
      return;
    }
    out.append(table(
      [{ t: "Счёт", f: r => r.account },
       { t: "Прибор", f: r => r.meter },
       { t: "Период", f: r => r.period },
       { t: "Было, м³", f: r => r.prevVolume },
       { t: "Стало, м³", f: r => r.volume },
       { t: "Скачок, м³", f: r => h("b", null, "+" + r.jump) },
       { t: "Порог", f: r => r.threshold },
       { t: "Месяц", f: r => r.closed ? "закрыт" : "открыт" },
       { t: "", f: r => btn("К проверке", () => {
           selAccount = r.account; selMeter = r.meter;
           screenId = "v3"; showScreen();
         }, "ghost") }],
      d.data.items || [], "Скачков выше порога нет (Ф-15)"));
  }

  box.append(h("div", { class: "screen" }, h("h2", null, "В2. Сигналы расхода"),
    h("div", { class: "bar" },
      h("span", null, "Порог скачка, м³:"), thr,
      btn("Обновить", () => load(token), "ghost"),
      h("span", { class: "muted" },
        "Скачок считается строго выше порога, только внутри одного прибора.")),
    out));
  await load(token);
}

/* ---------- В3. Проверка замера ---------- */

async function renderV3(box, token) {
  const accounts = await accountsList();
  if (!selAccount && accounts.length) selAccount = accounts[0].code;
  const meters = await metersList(selAccount);
  if (!meters.find(m => m.code === selMeter) && meters.length) selMeter = meters[0].code;

  const rd = selMeter ? await apiGet("/state?entity=readings&meter=" +
    encodeURIComponent(selMeter), "C") : { data: { items: [] } };
  const cs = await apiGet("/state?entity=cases&account=" +
    encodeURIComponent(selAccount || ""), "C");
  const cases = (cs.data && cs.data.items) || [];
  const accepted = cases.filter(c => c.state === "accepted" || c.state === "decided");
  if (token !== renderSeq) return;

  const card = h("div", { class: "screen" }, h("h2", null, "В3. Проверка замера"),
    h("div", { class: "bar" },
      h("span", null, "Лицевой счёт:"),
      accountSelect(accounts, selAccount, v => { selAccount = v; selMeter = ""; showScreen(); }),
      h("span", null, "Прибор:"),
      select(meters.map(m => ({ value: m.code, label: m.code })),
        selMeter, v => { selMeter = v; showScreen(); })),
    label2("Замеры прибора " + (selMeter || "—")),
    table(
      [{ t: "№ замера", f: r => r.id },
       { t: "Дата", f: r => r.rdate },
       { t: "Значение, м³", f: r => r.value },
       { t: "Источник", f: r => r.source }],
      (rd.data && rd.data.items) || [], "Выберите прибор"),
    label2("Дела, ожидающие решения (accepted)"),
    table(
      [{ t: "№", f: r => r.id },
       { t: "Тип", f: r => r.kind === "correction" ? "исправление" : "показание" },
       { t: "Прибор", f: r => r.meter_code },
       { t: "Значение, м³", f: r => r.value == null ? "—" : r.value },
       { t: "Ред.", f: r => r.version },
       { t: "", f: r => btn("Проверить", () => { caseRef = r.id; showScreen(); }, "ghost") }],
      accepted, "Нет дел в состоянии «проведено»"));

  if (caseRef) {
    const c = await apiGet("/case?id=" + caseRef, "C");
    if (token !== renderSeq) return;
    if (c.status === 200) {
      const req = c.data.req;
      card.append(label2("Решение по делу №" + req.id),
        h("p", null, "Прибор ", h("b", null, req.meter_code),
          ", значение " + (req.value == null ? "—" : req.value) + " м³, дата " +
          (req.rdate || "—"), ", редакция " + req.version,
          req.reason ? ", причина: " + req.reason : ""),
        btn("Принять решение",
          () => decideDialog(req), ""),
        h("span", { class: "muted" },
          "  Вердикты: подтвердить замер или перечитать (Ф-15)."));
      const dl = c.data.decisions;
      if (dl && dl.length) {
        card.append(label2("Решения по делу"),
          table(
            [{ t: "№", f: d => d.id },
             { t: "Вердикт", f: d => VERDICT_RU[d.verdict] || d.verdict },
             { t: "Пояснение", f: d => d.comment || "—" }],
            dl));
      }
    } else {
      card.append(h("p", { class: "error-box" }, errText(c.data, c.status)));
    }
  }

  box.append(card);
}

function decideDialog(req) {
  form("Решение по делу №" + req.id, [
    { name: "verdict", label: "Вердикт", type: "select", options: [
      { value: "confirmed", label: "confirmed — замер подтверждён" },
      { value: "reread", label: "reread — требуется перечитать" },
    ] },
    { name: "comment", label: "Пояснение", type: "textarea",
      hint: "Внутренняя заметка: видна B и C, абоненту не раскрывается" },
  ], async v => {
    const r = await runCmd("decide", {
      reqId: req.id, basisVersion: req.version,
      verdict: v.verdict, comment: v.comment || null,
    }, "C");
    if (r) showScreen();
  });
}

/* ---------- В4. Акты сверки, отборы и снимки ---------- */

async function renderV4(box, token) {
  const accounts = await accountsList();
  if (!selAccount && accounts.length) selAccount = accounts[0].code;

  const rc = selAccount ? await apiGet("/state?entity=reconciliation&account=" +
    encodeURIComponent(selAccount), "C") : { data: { items: [] } };
  if (token !== renderSeq) return;
  if (rc.status !== 200) {
    box.append(h("p", { class: "error-box" }, errText(rc.data, rc.status)));
    return;
  }

  const flt = await apiGet("/state?entity=filters", "C");
  const snp = await apiGet("/state?entity=snapshots", "C");

  const card = h("div", { class: "screen" }, h("h2", null, "В4. Акты сверки"),
    h("div", { class: "bar" },
      h("span", null, "Лицевой счёт:"),
      accountSelect(accounts, selAccount, v => { selAccount = v; showScreen(); })),
    table(
      [{ t: "Дело", f: r => r.caseId },
       { t: "Счёт", f: r => r.account },
       { t: "Причина", f: r => r.reason || "—" },
       { t: "Было, руб.", f: r => r.before },
       { t: "Стало, руб.", f: r => r.after },
       { t: "Выдано разниц, руб.", f: r => r.diffIssued },
       { t: "Баланс", f: r => r.balance === 0
           ? pill("сходится", "ok") : h("b", null, r.balance) }],
      rc.data.items || [], "Исправлений (Ф-06/Ф-07) по счёту нет"),
    h("p", { class: "muted" },
      "Баланс = стало + выданные разницы − было. Ненулевой баланс — признак ошибки."));

  const codeInp = h("input", { type: "text", placeholder: "код отбора, например F1" });
  const snapBox = h("div", { class: "bar" });

  box.append(h("div", { class: "screen" }, h("h2", null, "Отборы и снимки"),
    h("div", { class: "bar" },
      codeInp,
      btn("Сохранить отбор (текущий счёт)", async () => {
        const code = codeInp.value.trim();
        if (!code) { toast("Введите код отбора", false); return; }
        const r = await runCmd("save_filter",
          { code, filter: { account: selAccount } }, "C");
        if (r) showScreen();
      }, "ghost"),
      btn("Сделать снимок", async () => {
        const code = codeInp.value.trim();
        if (!code) { toast("Введите код отбора", false); return; }
        const r = await runCmd("make_snapshot",
          { code, filter: { account: selAccount } }, "C");
        if (r) { toast("Снимок №" + r.snapshotId + " создан", true); showScreen(); }
      }, "ghost"),
      h("span", { class: "muted" },
        "Выгрузку report.csv по снимку выполняет контролёр (S) в экране Б4.")),
    snapBox,
    label2("Сохранённые отборы"),
    table(
      [{ t: "Код", f: r => r.code },
       { t: "Отбор", f: r => r.filter_json },
       { t: "Автор", f: r => r.author }],
      (flt.data && flt.data.items) || []),
    label2("Снимки"),
    table(
      [{ t: "№", f: r => r.id },
       { t: "Код отбора", f: r => r.filter_code },
       { t: "Автор", f: r => r.author },
       { t: "Момент", f: r => (r.created_at || "").replace("T", " ").slice(0, 19) }],
      (snp.data && snp.data.items) || [])));

  box.append(card);
}

/* ---------- каркас ---------- */

const SCREENS = [
  { id: "v1", title: "В1 Периоды", render: renderV1 },
  { id: "v2", title: "В2 Сигналы расхода", render: renderV2 },
  { id: "v3", title: "В3 Проверка замера", render: renderV3 },
  { id: "v4", title: "В4 Акты сверки и снимки", render: renderV4 },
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
