/* Общая обёртка HTTP-запросов к сервису для всех трёх клиентов.
   Роль передаётся в заголовке X-Profile: A, B, S (контролёр начислений), C.
   Коды ответов: 200 успех, 400 формат, 403 права, 409 конфликт, 422 отказ
   по предметному правилу, 500 технический сбой. */

/* Адрес сервиса: по умолчанию 8150; тесты и второй экземпляр комплекса
   задают свой порт параметром ?api=http://127.0.0.1:8162 в адресе страницы. */
const API_BASE = new URLSearchParams(location.search).get("api")
  || "http://127.0.0.1:8150";

async function apiGet(path, profile) {
  const headers = { "X-Profile": profile };
  const r = await fetch(API_BASE + path, { headers });
  const text = await r.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch (e) { data = text; }
  return { status: r.status, data };
}

/* Команда с кодом commandId: повтор с тем же кодом и тем же телом
   возвращает сохранённый ответ, а не создаёт новую запись (П-09). */
let _seq = 0;
async function apiCommand(action, args, profile) {
  _seq += 1;
  const r = await fetch(API_BASE + "/command", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Profile": profile },
    body: JSON.stringify({
      commandId: "ui-" + Date.now() + "-" + _seq,
      action: action,
      args: args,
    }),
  });
  const text = await r.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch (e) { data = text; }
  return { status: r.status, data };
}

function showStatus(el, ok, text) {
  el.textContent = text;
  el.className = ok ? "ok" : "bad";
}

function esc(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}
