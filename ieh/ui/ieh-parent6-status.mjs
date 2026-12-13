/** Read-only six-seat Goal status. A trusted host supplies the current-scope loader. */
const SCHEMA = "ieh.parent6-status/v1";
const SEATS = [6, 1, 2, 3, 4, 5];
const REFRESH_MS = 1000;
const REQUEST_BUDGET_MS = 900;
const FRAME_TTL_MS = 3000;
const OPERATION = /^[a-f0-9]{32}$/;
const REF = /^r-[a-f0-9]{32}$/;
const GOAL = /^(?:[a-f0-9]{24}|[a-f0-9]{64})$/;
const COUNTER = /^[1-9][0-9]{0,18}$/;
const LABEL = {working: "工作中", idle: "空闲", unknown: "无法确认"};
const NOTE = {
  awaiting_start: "未收到本轮开工回执",
  awaiting_reconciliation: "等待确认上次派发",
  unauthorized: "无当前授权",
  offline: "状态源未连接",
  expired: "回执已过期",
  scope_mismatch: "回执范围不匹配",
};
const RECEIPT_LABEL = {
  STARTED: "已启动",
  PROGRESS: "已更新",
  SUCCEEDED: "已完成",
  RETRYABLE_FAILED: "本轮待重试",
  FAILED: "本轮失败",
};
const SOURCE = {host: "宿主回执", manual_relay: "6 号验证转达"};
const handle = (pattern, value) => typeof value === "string" && pattern.test(value);
const own = (obj, key) => typeof key === "string" && Object.prototype.hasOwnProperty.call(obj, key);
// Keep the full SQLite counter range without a lossy Number conversion.
const counter = value => handle(COUNTER, value) &&
  (value.length < 19 || value <= "9223372036854775807");
const epochMs = value => Number.isSafeInteger(value) && value > 0 && value <= 8.64e15;

function scopeFrame(data, goalId, now) {
  if (!data || data.schema !== SCHEMA || data.goal_id !== goalId ||
      !epochMs(data.observed_at_ms) || !epochMs(data.valid_until_ms) ||
      data.observed_at_ms > now || now >= data.valid_until_ms ||
      data.valid_until_ms - data.observed_at_ms > FRAME_TTL_MS ||
      !Array.isArray(data.seats) || data.seats.length !== SEATS.length) return null;
  const seats = new Map();
  for (const row of data.seats) {
    if (!row || !SEATS.includes(row.seat) || seats.has(row.seat)) return null;
    if (row.status === "unknown") {
      seats.set(row.seat, {status: "unknown", reason: own(NOTE, row.reason) ? row.reason : null});
      continue;
    }
    const receipt = row.receipt;
    const validReceipt = receipt && own(RECEIPT_LABEL, receipt.kind) && own(SOURCE, receipt.source) &&
      handle(OPERATION, receipt.operation_id) && handle(REF, receipt.receipt_ref) &&
      counter(receipt.round) && counter(receipt.sequence) &&
      epochMs(receipt.at_ms) && receipt.at_ms <= data.observed_at_ms;
    const working = row.status === "working" && validReceipt &&
      ((receipt.kind === "STARTED" && receipt.sequence === "1" && row.started_at_ms === receipt.at_ms) ||
        (receipt.kind === "PROGRESS" && receipt.sequence !== "1" &&
        epochMs(row.started_at_ms) && row.started_at_ms <= receipt.at_ms));
    const idle = row.status === "idle" && validReceipt &&
      ["SUCCEEDED", "RETRYABLE_FAILED", "FAILED"].includes(receipt.kind) && receipt.sequence !== "1";
    if ((!working && !idle) || !epochMs(row.valid_until_ms) || row.valid_until_ms > data.valid_until_ms) {
      seats.set(row.seat, {status: "unknown", reason: "scope_mismatch"});
      continue;
    }
    if (now >= row.valid_until_ms) {
      seats.set(row.seat, {status: "unknown", reason: "expired"});
      continue;
    }
    // Copy the exposed values. The host's object is not a trusted DOM template.
    seats.set(row.seat, {status: row.status, until: row.valid_until_ms, receipt: receipt && {
      kind: receipt.kind, round: receipt.round, sequence: receipt.sequence,
      operation: receipt.operation_id, id: receipt.receipt_ref, at: receipt.at_ms, source: receipt.source,
    }});
  }
  return {seats, until: data.valid_until_ms, observed: data.observed_at_ms};
}

/**
 * `loadStatus({goalId, signal})` reads current status for this goal.
 * There is no default transport, credential storage, or start/resume action.
 */
export function mountParent6Status(root, binding = null) {
  const doc = root?.ownerDocument;
  if (!doc?.defaultView) throw new TypeError("DOM root required");
  const w = doc.defaultView;
  const element = (tag, name) => {
    const node = doc.createElement(tag);
    node.className = "ieh-p6-" + name;
    return node;
  };
  const section = element("section", "status");
  section.setAttribute("aria-label", "目标工位");
  const title = element("h2", "title");
  title.textContent = "目标工位";
  const list = element("ul", "list");
  section.append(title, list);
  const rows = new Map();
  for (const seat of SEATS) {
    const li = element("li", "row");
    li.dataset.seat = String(seat);
    li.dataset.role = seat === 6 ? "parent" : "child";
    const name = element("span", "seat");
    name.textContent = seat === 6 ? "6 号 · 父工位" : seat + " 号 · 子工位";
    const badge = element("span", "badge");
    const note = element("span", "note");
    const ref = element("code", "ref");
    const detail = element("span", "detail");
    detail.append(note, ref);
    li.append(name, badge, detail);
    list.append(li);
    rows.set(seat, {li, badge, detail, note, ref});
  }
  root.append(section);

  let current = null, frame = null, pending = null, lastObservation = -1;
  let periodic, expiry;
  let networkUp = w.navigator.onLine !== false, pageActive = true, disposed = false;
  const setText = (el, text) => { if (el.textContent !== text) el.textContent = text; };

  function render(fallbackReason = null) {
    w.clearTimeout(expiry);
    const now = w.Date.now();
    let nextExpiry = Infinity;
    if (frame && now >= frame.until) {
      frame = null;
      fallbackReason = "expired";
    }
    for (const [seat, dom] of rows) {
      let row = frame?.seats.get(seat);
      if (row?.until) {
        if (now >= row.until) row = {status: "unknown", reason: "expired"};
        else nextExpiry = Math.min(nextExpiry, row.until);
      }
      const status = row?.status ?? "unknown";
      const receipt = row?.receipt;
      dom.li.dataset.status = status;
      setText(dom.badge, LABEL[status]);
      setText(dom.note, receipt
        ? "第 " + receipt.round + " 轮 · " + RECEIPT_LABEL[receipt.kind]
        : NOTE[row?.reason ?? fallbackReason] ?? "");
      setText(dom.ref, receipt?.id ?? "");
      dom.detail.hidden = !dom.note.textContent && !dom.ref.textContent;
      if (receipt) {
        dom.ref.title = SOURCE[receipt.source] + " · 操作 " + receipt.operation + " · 序号 " + receipt.sequence +
          " · " + new w.Date(receipt.at).toISOString();
      } else {
        dom.ref.removeAttribute("title");
      }
    }
    if (Number.isFinite(nextExpiry)) {
      expiry = w.setTimeout(() => render(), Math.max(1, nextExpiry - w.Date.now()));
    }
  }

  function clear(reason) {
    frame = null;
    render(reason);
  }
  function cancel() {
    const item = pending;
    pending = null;
    if (item) {
      w.clearTimeout(item.deadline);
      item.controller.abort();
    }
  }
  function stop(reason) {
    w.clearInterval(periodic);
    cancel();
    clear(reason);
  }
  function poll() {
    if (disposed || !current || !pageActive || !networkUp || pending) return;
    const {goalId, loadStatus} = current;
    const item = {controller: new w.AbortController()};
    pending = item;
    item.deadline = w.setTimeout(() => {
      if (pending !== item) return;
      cancel();
      clear("offline");
    }, REQUEST_BUDGET_MS);
    Promise.resolve().then(() => {
      if (pending !== item) return null;
      return loadStatus({goalId, signal: item.controller.signal});
    }).then(data => {
      if (pending !== item) return;
      const next = scopeFrame(data, goalId, w.Date.now());
      w.clearTimeout(item.deadline);
      pending = null;
      if (!next || next.observed < lastObservation) {
        clear(data?.goal_id !== goalId ? "scope_mismatch" : null);
        return;
      }
      lastObservation = next.observed;
      frame = next;
      render();
    }).catch(() => {
      if (pending === item) {
        w.clearTimeout(item.deadline);
        pending = null;
        clear("offline");
      }
    });
  }
  function start() {
    if (!current || !networkUp || !pageActive || disposed) return;
    w.clearInterval(periodic);
    poll();
    periodic = w.setInterval(poll, REFRESH_MS);
  }
  function attach(next) {
    if (disposed) throw new Error("component disposed");
    current = null;
    lastObservation = -1;
    stop("unauthorized");
    if (!handle(GOAL, next?.goalId) || typeof next.loadStatus !== "function") return false;
    current = {goalId: next.goalId, loadStatus: next.loadStatus};
    clear(networkUp ? null : "offline");
    start();
    return true;
  }
  function offline() { networkUp = false; stop("offline"); }
  function online() { networkUp = true; start(); }
  function hide() { pageActive = false; stop("offline"); }
  function show() { pageActive = true; start(); }
  w.addEventListener("offline", offline);
  w.addEventListener("online", online);
  w.addEventListener("pagehide", hide);
  w.addEventListener("pageshow", show);
  attach(binding);
  return Object.freeze({
    attach,
    disconnect() { current = null; stop("offline"); },
    destroy() {
      if (disposed) return;
      disposed = true;
      current = null;
      stop(null);
      w.removeEventListener("offline", offline);
      w.removeEventListener("online", online);
      w.removeEventListener("pagehide", hide);
      w.removeEventListener("pageshow", show);
      section.remove();
    },
  });
}
