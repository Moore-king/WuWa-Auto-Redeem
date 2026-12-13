/* 鸣潮自动兑换工具 - 前端逻辑 */
const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));

/* ---------- 主题（深色 / 浅色） ----------
   存 localStorage：界面的 .browser-profile 是固定目录，所以重启也记得。
   图标用内联 SVG（不用 emoji，避免字体差异导致大小不一）。 */
const THEME_KEY = "wuwa_theme";
const ICON_SUN = '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="4.2"/><path d="M12 2.5v2.2M12 19.3v2.2M2.5 12h2.2M19.3 12h2.2M5.4 5.4l1.6 1.6M17 17l1.6 1.6M18.6 5.4L17 7M7 17l-1.6 1.6"/></svg>';
const ICON_MOON = '<svg viewBox="0 0 24 24"><path d="M20 14.5A8.2 8.2 0 0 1 9.5 4a8.2 8.2 0 1 0 10.5 10.5z"/></svg>';

function currentTheme() {
  return document.documentElement.dataset.theme === "light" ? "light" : "dark";
}
function applyTheme(theme, persist = true) {
  const root = document.documentElement;
  // 先禁掉过渡，避免"深色变量 -> 浅色变量"过渡期间出现白字白底
  root.classList.add("theme-switching");
  root.dataset.theme = theme;
  // 只有「用户点按钮切换」才写缓存。启动初始化不写 —— 否则第一次打开就把
  // config.yaml 里的 ui.theme 锁死了，以后改配置再也不生效。
  if (persist) {
    try { localStorage.setItem(THEME_KEY, theme); } catch (e) { /* 隐私模式忽略 */ }
  }
  const btn = $("#btnTheme");
  if (btn) {
    // 按钮显示「点它会发生什么」：深色时显示太阳（切浅色），浅色时显示月亮
    btn.innerHTML = theme === "dark" ? ICON_SUN : ICON_MOON;
    btn.title = theme === "dark" ? "切换到浅色主题" : "切换到深色主题";
  }
  requestAnimationFrame(() => requestAnimationFrame(
    () => root.classList.remove("theme-switching")));
  // 让 Windows 标题栏也跟着变（只在通过本地服务打开时有效）
  if (location.protocol === "http:" || location.protocol === "https:") {
    fetch("/api/window/theme", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ theme }),
    }).catch(() => { /* 失败无所谓，不影响界面 */ });
  }
}
(function initTheme() {
  // 优先级：?theme= 参数 > localStorage（head 里的预置脚本已应用）
  //        > 服务端注入的 data-theme（来自 config.yaml 的 ui.theme）
  // 启动时不写缓存，这样「没手动切过的人」始终跟随 config.yaml。
  let saved = currentTheme();
  // 支持 ?theme=light 直接指定（方便演示截图 / 分享）
  try {
    const q = new URLSearchParams(location.search).get("theme");
    if (q === "light" || q === "dark") saved = q;
  } catch (e) { /* ignore */ }
  applyTheme(saved === "light" ? "light" : "dark", false);
})();

let lastLogId = 0;
let pollTimer = null;
// 待兑换库的刷新签名（统计值变了才去拉码库）
let lastLibSig = "";

/* ---------- 工具 ---------- */
// 服务连通状态：以前请求失败全都静默吞掉，界面一点提示都没有，
// 用户只会觉得「按钮点了没反应 / 界面卡死了」。
let svcOnline = true;
function setSvcStatus(online) {
  if (online === svcOnline) return;
  svcOnline = online;
  const el = $("#svcStatus");
  if (!el) return;
  el.textContent = online ? "服务运行中" : "服务已断开，正在重连…";
  const dot = el.previousElementSibling;
  if (dot) dot.classList.toggle("offline", !online);
}
async function api(path, opts = {}) {
  const r = await fetch(path, opts);
  setSvcStatus(true);
  return r.json();
}
function post(path, body = {}) {
  return api(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }).catch(err => {
    setSvcStatus(false);
    throw err;
  });
}
let toastTimer;
function toast(msg, duration = 4000) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove("show"), duration);
}
const esc = (s) => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

/* ---------- 导航（支持 #hash 记忆当前页，刷新不跳回） ---------- */
const PAGES = ["redeem", "codes", "templates", "accounts", "settings"];
let firstPaint = true;   // 首屏不做淡入动画（打开即见内容，也避免截图发淡）
let currentPage = "";    // 当前所在页；用来避免 hashchange 重复加载数据
function gotoPage(name, pushHash = true) {
  if (!PAGES.includes(name)) name = "redeem";
  currentPage = name;
  $$(".nav-item").forEach(b => b.classList.remove("active"));
  $$(".page").forEach(p => p.classList.remove("active"));
  const btn = $(`.nav-item[data-page="${name}"]`);
  if (btn) btn.classList.add("active");
  const page = $("#page-" + name);
  if (page) {
    page.classList.add("active");
    if (firstPaint) page.classList.add("no-anim");
  }
  if (name === "codes") loadCodes();
  if (name === "templates") loadTemplates();
  if (name === "accounts") loadAccounts();
  if (name === "settings") loadSettings();
  if (pushHash && location.hash !== "#" + name) location.hash = name;
  firstPaint = false;
}
$$(".nav-item").forEach(btn => {
  btn.addEventListener("click", () => gotoPage(btn.dataset.page));
});
// hashchange 只切 DOM、不重新拉数据：gotoPage 点导航时已经加载过了，
// 这里再调一次会让 loadCodes/loadSettings 等跑两遍 ——
// 设置表单会被第二次渲染整个冲掉（用户刚填到一半就没了）。
window.addEventListener("hashchange", () => {
  const name = location.hash.slice(1);
  if (name !== currentPage) gotoPage(name, false);
});

/* ---------- 账号管理 ----------
   账号只是「已用记录的标签」，程序不切游戏登录态。
   侧边栏顶部那张卡显示当前账号，点它进账号页。 */
let accountsState = null;

function renderAccountCard() {
  if (!accountsState) return;
  const cur = (accountsState.list || []).find(a => a.id === accountsState.current) || {};
  const name = $("#acName"), meta = $("#acMeta");
  if (name) name.textContent = cur.name || "默认账号";
  if (meta) {
    const bits = [cur.server || "国服"];
    bits.push(cur.uid ? `UID ${cur.uid}` : "未绑定 UID");
    meta.textContent = bits.join(" · ");
  }
}

function renderAccountList() {
  const box = $("#accountList");
  if (!box || !accountsState) return;
  const list = accountsState.list || [];
  const cur = accountsState.current;
  box.innerHTML = list.map(a => `
    <div class="acc-item${a.id === cur ? " on" : ""}" data-id="${esc(a.id)}">
      <div class="acc-mark"><img src="assets/account-avatar.png" alt=""></div>
      <div class="acc-info">
        <strong>${esc(a.name)}${a.id === cur ? '<span class="acc-cur">当前</span>' : ""}</strong>
        <small>${esc(a.server || "国服")}${a.uid ? " · UID " + esc(a.uid) : " · 未绑定 UID"}${a.note ? " · " + esc(a.note) : ""}</small>
      </div>
      <div class="acc-ops">
        <button class="btn btn-mini" data-act="edit" data-id="${esc(a.id)}">编辑</button>
        ${a.id === cur ? "" : `<button class="btn btn-mini" data-act="switch" data-id="${esc(a.id)}">切换</button>`}
        ${list.length > 1 ? `<button class="btn btn-mini" data-act="del" data-id="${esc(a.id)}">删除</button>` : ""}
      </div>
    </div>`).join("");
}

async function loadAccounts() {
  try {
    accountsState = await api("/api/accounts");
    renderAccountList();
    renderAccountCard();
  } catch (e) { /* 服务没起来就算了 */ }
}

$("#btnAccountCard")?.addEventListener("click", () => gotoPage("accounts"));

function openAccountForm(acc) {
  const f = $("#accountForm");
  if (!f) return;
  f.hidden = false;
  $("#accEditId").value = acc?.id || "";
  $("#accNameInput").value = acc?.name || "";
  $("#accServerInput").value = acc?.server || "国服";
  $("#accUidInput").value = acc?.uid || "";
  $("#accSubmitBtn").textContent = acc ? "保存修改" : "保存";
  $("#accNameInput")?.focus();
}
function closeAccountForm() {
  const f = $("#accountForm");
  if (!f) return;
  f.hidden = true;
  $("#accEditId").value = "";
  $("#accNameInput").value = "";
  $("#accUidInput").value = "";
}

$("#btnAddAccount")?.addEventListener("click", () => {
  // 永远打开「新建」表单。以前是「表单显示着就关闭」，
  // 用户正在编辑某个账号时点「+ 添加账号」，编辑内容直接被关掉了。
  openAccountForm(null);
});
$("#accCancelBtn")?.addEventListener("click", closeAccountForm);

$("#accountForm")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const name = $("#accNameInput")?.value.trim();
  if (!name) { toast("给账号起个名字"); return; }
  const editId = $("#accEditId")?.value || "";
  const r = await post("/api/accounts", {
    action: editId ? "update" : "add",
    id: editId,
    name,
    server: $("#accServerInput")?.value || "国服",
    uid: $("#accUidInput")?.value.trim() || "",
  });
  if (r && r.ok) {
    if (r.list) accountsState = r; else await loadAccounts();
    renderAccountList();
    renderAccountCard();
    closeAccountForm();
    toast(editId ? `已保存「${name}」` : `已添加账号「${name}」`);
  } else {
    // 编辑失败时不能提示「添加失败」，用户会以为是新建出了问题
    toast(r?.message || (editId ? "保存修改失败" : "添加失败"));
  }
});

$("#accountList")?.addEventListener("click", async (e) => {
  const btn = e.target.closest("button[data-act]");
  if (!btn) return;
  const id = btn.dataset.id;
  const act = btn.dataset.act;
  if (act === "edit") {
    const acc = (accountsState?.list || []).find(a => a.id === id);
    openAccountForm(acc || null);
    return;
  }
  if (act === "switch") {
    const r = await post("/api/accounts", { action: "switch", id });
    if (r && r.ok) {
      accountsState = r;
      renderAccountList();
      renderAccountCard();
      toast("已切换账号，已用兑换码已按新账号过滤");
      // 必须无条件刷新并清掉签名：否则在账号页切号后回兑换页，
      // applyState 发现「待兑换数没变」就不刷新，界面还显示旧账号的码库。
      lastLibSig = "";
      try { await loadCodes(); renderUsed(); } catch (err) { /* 忽略 */ }
    } else {
      toast(r?.message || "切换失败");
    }
  } else if (act === "del") {
    const acc = (accountsState?.list || []).find(a => a.id === id);
    const name = acc?.name || "这个账号";
    if (!confirm(`删除账号「${name}」会同时删除它的全部兑换记录和待兑换码，确定吗？`)) return;
    const r = await post("/api/accounts", { action: "delete", id });
    if (r && r.ok) {
      accountsState = r;
      renderAccountList();
      renderAccountCard();
      const n = r.removed_records || 0;
      toast(n ? `已删除「${name}」，同时清掉 ${n} 条兑换记录` : `已删除「${name}」`);
      lastLibSig = "";
      try { await loadCodes(); renderUsed(); } catch (err) { /* 忽略 */ }
    } else {
      toast(r?.message || "删除失败");
    }
  }
});

/* ---------- 兑换页 ---------- */
$("#btnStop").addEventListener("click", async () => {
  const r = await post("/api/stop");
  // 取消后待兑换立即归零，不等下一次轮询
  $("#statPending").textContent = "0";
  toast(r.message);
});
$("#btnClearLog").addEventListener("click", async () => {
  // 清空显示＝**只清界面**：日志框文字 + 四个统计框归零。
  // 不碰 logs 文件夹（app.log / result_*.png 都在），也不碰「今日次数」。
  // 后端内存里那份日志缓冲同样保留 —— 刷新页面（F5）历史还会回来。
  await post("/api/stats/reset");
  resetStatsUI();
  $("#logBox").innerHTML = "";
  toast("界面已清空；logs 文件夹里的日志和截图没有动");
});

/* ---------- 主题切换按钮 ---------- */
$("#btnTheme")?.addEventListener("click", () => {
  applyTheme(currentTheme() === "dark" ? "light" : "dark");
});

/* ---------- 打开日志目录 ---------- */
$("#btnOpenLogDir")?.addEventListener("click", async () => {
  const r = await post("/api/logs/open");
  if (r && r.ok) {
    toast("已打开日志目录");
  } else {
    toast((r && r.message) || "打开日志目录失败");
  }
});

/* ---------- 悬浮日志窗 ---------- */
$("#btnFloatLog").addEventListener("click", async () => {
  const r = await post("/api/floatlog", { action: "toggle" });
  if (!r || !r.available) {
    toast("悬浮窗不可用（缺少 pywin32 组件）");
    return;
  }
  toast(r.visible ? "悬浮日志窗已显示" : "悬浮日志窗已隐藏");
});

/* 悬浮窗说明面板上的快捷操作 */
async function floatAction(action, extra = {}) {
  const r = await post("/api/floatlog", { action, ...extra });
  if (!r || !r.available) {
    toast("悬浮窗不可用（缺少 pywin32 组件）");
    return;
  }
  await poll();     // 立刻刷新面板状态
}
$("#btnFgToggle").addEventListener("click", async () => {
  const r = await post("/api/floatlog", { action: "toggle" });
  if (!r || !r.available) { toast("悬浮窗不可用"); return; }
  toast(r.visible ? "悬浮窗已显示" : "悬浮窗已隐藏");
  poll();
});
$("#btnFgReset").addEventListener("click", async () => {
  await floatAction("reset_size");
  toast("悬浮窗已恢复默认大小");
});
$("#btnFgTopmost").addEventListener("click", async () => {
  await floatAction("topmost");
  toast("已切换窗口置顶");
});
$("#btnFgThrough").addEventListener("click", async () => {
  await floatAction("through");
  toast("已切换点击穿透");
});

/* 渲染右侧「悬浮窗使用说明」面板的实时状态 */
function renderFloatGuide(s) {
  const info = s.float_info || {};
  const st = $("#fgState");
  const on = !!info.visible;
  if (st) {
    st.textContent = on ? (info.collapsed ? "已显示（收起）" : "已显示") : "未显示";
    st.classList.toggle("on", on);
  }
  const pos = info.pos || {};
  const setTxt = (id, txt, cls) => {
    const el = $("#" + id);
    if (!el) return;
    el.textContent = txt;
    el.className = "fg-v" + (cls ? " " + cls : "");
  };
  setTxt("fgPos", on && pos.x !== undefined ? `${pos.x}, ${pos.y}` : "—");
  setTxt("fgSize", on && pos.w ? `${pos.w} × ${pos.h}` : "—");
  setTxt("fgTop", on ? (info.topmost ? "开" : "关") : "—", on ? (info.topmost ? "yes" : "no") : "");
  setTxt("fgPass", on ? (info.click_through ? "开" : "关") : "—", on ? (info.click_through ? "yes" : "no") : "");

  const bt = $("#btnFgToggle");
  if (bt) {
    bt.textContent = on ? "隐藏悬浮窗" : "显示悬浮窗";
    bt.classList.toggle("on", on);
  }
  const bm = $("#btnFgTopmost");
  if (bm) {
    bm.textContent = "置顶：" + (info.topmost ? "开" : "关");
    bm.classList.toggle("on", !!info.topmost);
  }
  const bp = $("#btnFgThrough");
  if (bp) {
    bp.textContent = "穿透：" + (info.click_through ? "开" : "关");
    bp.classList.toggle("on", !!info.click_through);
  }
}

function resetStatsUI() {
  ["statSuccess", "statFailed", "statSkipped", "statPending"].forEach(id => {
    const el = $("#" + id);
    if (el) el.textContent = "0";
  });
  const abn = $("#abnormalHint");
  if (abn) abn.hidden = true;
}

function renderState(s) {
  // running 现在包含「停止中」：停止后线程还要收尾，这期间兑换按钮必须禁用，
  // 否则再点一次会起第二个线程，两个线程同时抢剪贴板、同时点游戏弹窗。
  const running = s.running;
  const stopping = s.state === "stopping";
  const redeemBtn = $("#btnRedeemNow");
  if (redeemBtn) redeemBtn.disabled = running;
  if ($("#codeInput")) $("#codeInput").disabled = running;
  if ($("#codeExpiry")) $("#codeExpiry").disabled = running;
  const stopBtn = $("#btnStop");
  if (stopBtn) {
    stopBtn.disabled = !running || stopping;
    stopBtn.textContent = stopping ? "正在停止…" : "停止";
  }
  const badge = $("#runBadge");
  badge.textContent = stopping ? "停止中" : (running ? "运行中" : "就绪");
  badge.classList.toggle("running", running);
  // 0.4.0 起只有真后台一种模式，顶部提示条为静态文案（HTML 里写死）
  const st = s.stats || {};
  $("#statSuccess").textContent = st.success || 0;
  $("#statFailed").textContent = st.failed || 0;
  $("#statSkipped").textContent = st.skipped || 0;
  $("#statPending").textContent = s.pending || 0;
  // 技术性失败 / 结果未识别：单独一行小字，**不算「失败」**
  // （失败的定义是「游戏判定码无效/已过期」，这两种根本没拿到游戏结果）
  const abnEl = $("#abnormalHint");
  if (abnEl) {
    const abn = Number(s.abnormal || 0);
    abnEl.hidden = abn <= 0;
    if (abn > 0) {
      abnEl.textContent =
        `⚠ 本批有 ${abn} 个码没拿到游戏结果（界面没准备好 / 结果没认出来），` +
        `不是失败、没有消耗额度，已原样留在待兑换库 —— 再点一次「立即兑换」会重新尝试。`;
    }
  }
  // 每日次数：跨程序重启保留，每提交一次兑换 +1（成功失败都算）
  const lim = s.daily_limit || 0;
  const used = s.daily_used || 0;
  const dailyEl = $("#statDaily");
  if (dailyEl) {
    dailyEl.textContent = lim > 0 ? `${used}/${lim}` : String(used);
    dailyEl.parentElement.classList.toggle("full", lim > 0 && used >= lim);
  }
  const bar = $("#dailyBar");
  if (bar) {
    const pct = lim > 0 ? Math.min(100, Math.round(used * 100 / lim)) : 0;
    bar.style.width = pct + "%";
  }
  const hint = $("#dailyHint");
  if (hint) {
    hint.classList.toggle("warn", lim > 0 && used >= lim);
    const ln = $("#limitNum"), iv = $("#intervalNum");
    if (ln) ln.textContent = lim > 0 ? lim : "不限";
    if (iv) iv.textContent = s.interval || 5;
    // 显示下次重置时刻（服务器日切点 = 04:00），让人知道什么时候能再试
    const resetEl = $("#dailyReset");
    if (resetEl) {
      const raw = String(s.daily_reset_at || "");
      if (raw) {
        // "2026-11-20T04:00:00" → "11-20 04:00"
        const m = raw.match(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/);
        resetEl.textContent = m ? `${m[2]}-${m[3]} ${m[4]}:${m[5]}` : raw;
      }
    }
  }
  // 撞到游戏限流 → 显示醒目提示条
  const bb = $("#blockBanner");
  if (bb) {
    if (s.blocked) {
      const left = s.blocked_remaining || 0;
      // 服务器 04:00 日切点：格式 "2026-11-20T04:00:00" → "11-20 04:00"
      const raw = String(s.blocked_reset_at || "");
      const m = raw.match(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/);
      const when = m ? `${m[2]}-${m[3]} ${m[4]}:${m[5]}` : "次日 04:00";
      $("#blockText").innerHTML =
        `游戏提示「今日尝试次数过于频繁，请于服务器时间次日 04:00 后再尝试」——` +
        `服务器今天不再受理兑换，任务已暂停。<br>` +
        (left > 0
          ? `<b>剩余 ${left} 个兑换码已保留在待兑换库</b>（没有标记为已用，不会丢失），`
          : `待兑换库里的码<b>原样保留</b>（不会丢失），`) +
        `服务器时间 <b>${when}</b> 后重新点「立即兑换」即可继续。<br>` +
        `<span style="opacity:.75">这条提示会<b>一直保留到 ${when}</b>，` +
        `关掉软件再打开也还在。</span>`;
      bb.hidden = false;
    } else {
      bb.hidden = true;
    }
  }
  // 悬浮窗按钮状态
  const fb = $("#btnFloatLog");
  if (fb) {
    if (!s.float_available) {
      fb.disabled = true;
      fb.textContent = "▣ 悬浮窗不可用";
    } else {
      fb.classList.toggle("on", !!s.float_visible);
      fb.textContent = s.float_visible ? "▣ 隐藏悬浮窗" : "▣ 悬浮窗";
    }
  }
  // 右侧说明面板的实时状态
  renderFloatGuide(s);
}

function appendLogs(logs) {
  const box = $("#logBox");
  // 去重：SSE 断线重连时服务端会按旧的 since 重发，过滤掉已经显示过的
  // （id 单调递增，比拼文本更可靠）
  const fresh = (logs || []).filter(l => Number(l.id) > lastLogId);
  fresh.forEach(l => {
    lastLogId = Math.max(lastLogId, Number(l.id));
    const div = document.createElement("div");
    div.className = `log-line log-${l.level}`;
    div.innerHTML = `<span class="log-time">[${esc(l.time)}]</span><span class="log-text">${esc(l.text)}</span>`;
    box.appendChild(div);
  });
  if (fresh.length) box.scrollTop = box.scrollHeight;
}

/* 一次状态渲染：SSE 推送和（兜底）轮询共用同一套逻辑，避免两份代码走偏 */
function applyState(s) {
  renderState(s);
  appendLogs(s.logs);
  // 兑换结果一变，待兑换库就跟着变（成功的码移出）→ 刷新一次。
  // 用统计值做签名，没变化就不请求，避免每次都拉一遍码库。
  const sig = JSON.stringify([s.stats, s.pending]);
  if (sig !== lastLibSig) {
    lastLibSig = sig;
    // 不加 catch 的话，服务断开时每次状态变化都抛一个 unhandledrejection
    loadCodes().catch(() => setSvcStatus(false));
  }
}

async function poll() {
  try {
    const s = await api("/api/state?since=" + lastLogId);
    applyState(s);
  } catch (e) {
    // 服务不可用时把侧栏状态改成「已断开」，否则用户以为界面卡死了
    setSvcStatus(false);
  }
}

/* ---------- 实时推送：SSE（v0.6.0 起替代 1 秒轮询） ----------
   以前每秒 GET 一次 /api/state；现在后端 /api/events 挂一条长连接，
   状态一变就推（没变化就不发，空闲时几乎零流量）。
   SSE 断了会自己重连；连不上就自动退回 1 秒轮询，保证界面不会"卡死"。 */
let es = null;

function startEvents() {
  if (!("EventSource" in window)) { startPolling(); return; }
  try {
    es = new EventSource("/api/events?since=" + lastLogId);
  } catch (e) {
    startPolling();
    return;
  }
  es.onopen = () => stopPolling();          // 连上了就停掉兜底轮询
  es.onmessage = (ev) => {
    try {
      stopPolling();
      applyState(JSON.parse(ev.data));
    } catch (e) { /* 单帧解析失败不影响后续 */ }
  };
  es.onerror = () => { /* EventSource 会自动重连，看门狗负责兜底 */ };
}

function startPolling() {
  if (pollTimer) return;
  pollTimer = setInterval(poll, 1000);
}

function stopPolling() {
  if (!pollTimer) return;
  clearInterval(pollTimer);
  pollTimer = null;
}

/* 看门狗：长连接不是 OPEN（断了/被系统挂起）就退回轮询；恢复后 onopen 再切回推送 */
setInterval(() => {
  if (es && es.readyState === EventSource.OPEN) { stopPolling(); return; }
  startPolling();
}, 3000);

/* ---------- 兑换（一步式）+ 已用核对 ---------- */
// 结果类型 → 显示用的短标签 + 颜色 class 后缀
const RESULT_MARKS = {
  success:  { label: "成功",    cls: "ut-success" },
  used:     { label: "已使用",  cls: "ut-used" },
  typeused: { label: "同类奖励", cls: "ut-typeused" },
  expired:  { label: "已过期",  cls: "ut-expired" },
  invalid:  { label: "无效",    cls: "ut-invalid" },
};

let usedCodes = [];
let usedRecords = [];
let pendingCodes = [];

async function loadCodes() {
  const d = await api("/api/codes");
  usedCodes = d.used || [];
  usedRecords = d.used_records || [];
  // 待兑换库：服务端返回的就是「还没出结果的码」（出了结果的已被移出码库）
  pendingCodes = d.library || [];
  renderUsed();
  renderPending();
}
function renderUsed() {
  const kw = ($("#usedSearch")?.value || "").trim().toLowerCase();
  // 优先用带结果的记录（能着色）；旧数据没有结果时退回纯码列表
  let items = usedRecords.length
    ? usedRecords.map(r => ({ code: r.code, result: r.result, account: r.account || "" }))
    : usedCodes.map(c => ({ code: c, result: "success", account: "" }));
  // 账号联动：只显示「当前账号」的记录；老记录（没账号标记）归到默认账号
  if (accountsState && accountsState.current) {
    const cur = accountsState.current;
    const list = accountsState.list || [];
    const firstId = list[0]?.id || "";
    const known = new Set(list.map(a => a.id));
    // 记录的账号 id 可能已经不存在（账号被删掉 / 数据重置过）——
    // 这种「孤记录」归到第一个账号，绝不能因为 id 失配就从列表里消失。
    items = items.filter(i => {
      const owner = known.has(i.account) && i.account ? i.account : firstId;
      return owner === cur;
    });
  }
  // 「N 个已用」必须和下面这个列表同口径（只看当前账号）。
  // 以前直接用 usedCodes.length（全部账号总数），数字和列表对不上。
  // 搜索时两个数字必须同口径：以前 usedCount 取过滤前、usedStatMini 取过滤后，
  // 搜一下就出现「30 个已用 / 2 条记录」这种自相矛盾的画面。
  const total = items.length;
  if (kw) items = items.filter(i => i.code.toLowerCase().includes(kw));
  const countEl = $("#usedCount");
  if (countEl) {
    countEl.textContent = kw && items.length !== total
      ? `${items.length} / ${total} 个已用`
      : `${total} 个已用`;
  }
  const mini = $("#usedStatMini");
  if (mini) {
    const n = items.length;
    mini.textContent = n ? `${n} 条记录` : "";
  }
  $("#usedList").innerHTML = items.length
    ? items.map(i => {
        const m = RESULT_MARKS[i.result] || RESULT_MARKS.success;
        const accName = (accountsState?.list || []).find(a => a.id === i.account)?.name;
        const acc = accName ? `<span class="ut-acc">${esc(accName)}</span>` : "";
        return `<span class="used-tag ${m.cls}" title="${esc(m.label)}${accName ? " · " + esc(accName) : ""}">${esc(i.code)}<span class="ut-mark">${esc(m.label)}</span>${acc}</span>`;
      }).join("")
    : `<span class="muted">${kw ? "没有匹配的兑换码" : "暂无已使用兑换码"}</span>`;
}
$("#usedSearch")?.addEventListener("input", renderUsed);

/* ---------- 待兑换库 ---------- */
function renderPending() {
  const kw = ($("#pendingSearch")?.value || "").trim().toLowerCase();
  let items = pendingCodes;
  if (kw) items = items.filter(i => (i.code || "").toLowerCase().includes(kw));
  // 待兑换库里的码 = 还没出结果的（服务端已把出了结果的移出码库）。
  // 已过期的码还留在库里（提示用户可以删掉），但不算「待兑换」。
  const nPending = pendingCodes.filter(i => !i.status || i.status === "pending").length;
  const cnt = $("#pendingCount");
  if (cnt) cnt.textContent = `${nPending} 个待兑换`;
  // 提示文案：告诉用户「不用粘贴也能兑」，并且报出具体有几个码
  const hint = $("#redeemHintText");
  if (hint) {
    hint.innerHTML = nPending > 0
      ? `输入框留空也可以点 —— 会直接兑换<b>待兑换库</b>里这 <b>${nPending}</b> 个码。`
      : `输入框留空也可以点 —— 会直接兑换<b>待兑换库</b>里已有的码。`;
  }
  const box = $("#pendingList");
  if (!box) return;
  box.innerHTML = items.length
    ? items.map(i => {
        const expired = i.status === "expired";
        const mark = expired ? "已过期" : "";
        const cls = expired ? "pd-expired" : "";
        const title = expired ? `title="${esc(i.status_label || mark)}"` : "";
        // 待兑换的码给删除按钮（×），过期的也给（可以清理掉）
        const x = `<span class="x" data-code="${esc(i.code)}" title="从待兑换库移除">×</span>`;
        return `<span class="pd-tag ${cls}" ${title}>${esc(i.code)}${mark ? `<span class="pd-mark">${esc(mark)}</span>` : ""}${x}</span>`;
      }).join("")
    : `<span class="muted">${kw ? "没有匹配的兑换码" : "暂无待兑换码"}</span>`;
  // 单个移除
  box.querySelectorAll(".x").forEach(x => {
    x.addEventListener("click", async () => {
      const code = x.dataset.code;
      await post("/api/codes/remove", { code });
      toast(`已从待兑换库移除 ${code}`);
      loadCodes();
    });
  });
}
$("#pendingSearch")?.addEventListener("input", renderPending);

$("#btnClearPending")?.addEventListener("click", async () => {
  if (!confirm("确定清空待兑换库？所有待兑换的码都会被移除（已用记录不受影响）。")) return;
  await post("/api/codes/clear");
  toast("待兑换库已清空");
  loadCodes();
});

/* 撞墙提示：允许用户手动忽略（万一识别错了还想继续试） */
$("#btnBlockDismiss")?.addEventListener("click", async () => {
  const r = await post("/api/blocked/dismiss");
  toast(r.ok ? "已忽略限流提示，可以继续尝试" : (r.message || "操作失败"));
  poll();
});

/* 今日次数手动重置：只清本地计数（服务器限流不受影响） */
$("#btnDailyReset")?.addEventListener("click", async () => {
  if (!confirm("确定重置「今日次数」？\n\n" +
    "· 只清空本工具记录的今日尝试计数（data/daily_usage.json）\n" +
    "· 游戏服务器那边的限流状态不受影响——服务器真限了你，重置后还是会撞墙\n" +
    "· 正常情况下每天服务器时间 04:00 会自动清零，无需手动重置")) return;
  try {
    const r = await post("/api/daily/reset");
    if (r.ok) {
      toast(`已重置，当前今日次数 ${r.daily_used}/${r.daily_limit}`);
      poll();  // 立刻刷新统计框与进度条
    } else {
      toast(r.message || "重置失败");
    }
  } catch (e) {
    toast("重置失败：" + e.message);
  }
});

/* 「切到鸣潮窗口」：把游戏窗口切到前台方便观察（不影响后台流程） */
$("#btnToGame")?.addEventListener("click", async () => {
  const r = await post("/api/window/foreground");
  toast(r.message || (r.ok ? "已切换" : "切换失败"));
});

$("#btnRedeemNow").addEventListener("click", async () => {
  // 兑换码输入格式：换行 / 空格 / 中英文逗号 / 分号 都视作分隔符。
  // 例如 "AAA BBB,CCC；DDD" 会被拆成 4 个码；后端再做去空格、去重。
  const text = $("#codeInput").value;
  const codes = text.split(/[\s,，;；]+/).filter(Boolean);
  // ⚠️ 输入框为空**不代表**没有码可兑 —— 待兑换库里可能还留着
  //    昨天撞墙没兑完的码。所以这里不拦，交给后端判断：
  //    后端会先并入新码，没有新码就用库里已有的。
  //    只有「输入框空 + 库里也空」才是真的没码可兑。
  const dateVal = $("#codeExpiry").value; // YYYY-MM-DD 或空
  const btn = $("#btnRedeemNow");
  const old = btn.textContent;
  btn.disabled = true;
  btn.textContent = "正在启动…";
  try {
    const r = await post("/api/codes/redeem-now", { codes, expires_at: dateVal || null });
    toast(r.message || (r.ok ? "已开始兑换" : "启动失败"));
    if (r.ok) {
      $("#codeInput").value = "";
      $("#codeExpiry").value = "";
      // 新批次：四个框立刻重置，待兑换显示库里实际待兑换的总数
      resetStatsUI();
      $("#statPending").textContent = String(r.count || codes.length);
      // 注意：lastLogId 不能清零，否则下一次轮询会把服务端的旧日志重新灌回来
      $("#logBox").innerHTML = "";
      // 待兑换库已并入这批新码 → 立刻刷新
      lastLibSig = "";
      loadCodes();
    }
  } catch (e) {
    toast("启动失败：" + e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
});

$("#btnClearUsed").addEventListener("click", async () => {
  if (!confirm("确定清空【当前账号】的已使用记录吗？其他账号的记录不受影响。\n清空后已兑换过的码可能重复尝试。")) return;
  await post("/api/codes/clear_used");
  toast("已使用记录已清空"); loadCodes();
});

/* ---------- 模板引导 ---------- */
const TPL_STEPS = [
  ["terminal_entry", "① 终端入口", "主界面右上角带红点的圆形终端图标（备用，实测点击无效）"],
  ["settings_gear", "② 设置齿轮", "终端界面右下角的白色齿轮图标"],
  ["other_settings", "③ 其他设置", "设置界面左侧的扳手图标"],
  ["redeem_button", "④ 兑换按钮", "其他设置页最底部的「兑换」按钮"],
  ["input_box", "⑤ 兑换输入框", "弹窗里「请输入兑换码」那行提示文字"],
  ["paste_button", "⑥ 粘贴图标", "输入框为空时出现在输入框右端的剪贴板小图标（点它游戏会从系统剪贴板粘贴整串兑换码）"],
  ["confirm", "⑦ 确认按钮", "兑换弹窗底部的「确认」两个字"],
  ["cancel_button", "⑧ 取消按钮", "兑换弹窗底部的「取消」两个字（失败时用来关弹窗）"],
  ["result_success", "⑨ 兑换成功", "「兑换成功 请前往邮箱领取奖励」提示文字"],
  ["result_used", "⑩ 已使用", "「兑换码已使用」红条文字"],
  ["result_typeused", "⑪ 同类奖励", "「已兑换过同类奖励」红条文字"],
  ["result_expired", "⑫ 已过期", "「兑换码已过期」红条文字"],
  ["result_invalid", "⑬ 无效码", "「无效兑换码」红条文字"],
  ["result_too_frequent", "⑭ 尝试次数过多", "「今日尝试次数过于频繁」红条文字（识别到就暂停任务，剩余码保留在待兑换库）"],
  ["result_success_confirm", "⑮ 成功弹窗确认", "兑换成功弹窗里的「确认」两个字"],
  ["result_confirm", "⑯ 结果确认（兼容名）", "与 result_success_confirm 同位置同样式，代码不依赖它，二选一即可"],
  ["mail_entry", "⑰ 邮件图标", "终端页底栏的信封图标（领奖用）"],
  ["claim_all", "⑱ 全部领取", "邮件页左下的「全部领取」按钮（有可领奖励时才会出现）"],
  ["mail_empty", "⑲ 暂无邮件", "邮箱页中间的「暂无邮件」四个字（说明邮箱里什么都没有，没东西可点）"],
];

async function loadTemplates() {
  const list = $("#tplList");
  list.innerHTML = TPL_STEPS.map(([id, name, desc]) =>
    `<div class="tpl-item">
       <div class="info"><strong>${esc(name)}</strong><small>${esc(id)}.png · ${esc(desc)}</small></div>
       <span class="tpl-status" id="tpl-${id}">检测中…</span>
     </div>`
  ).join("");
  // 通过尝试加载图片判断是否存在
  TPL_STEPS.forEach(([id]) => {
    const img = new Image();
    const st = $("#tpl-" + id);
    img.onload = () => { st.className = "tpl-status ok"; st.textContent = "✓ 已配置"; };
    img.onerror = () => { st.className = "tpl-status miss"; st.textContent = "缺模板"; };
    img.src = "/static/" + id + ".png?t=" + Date.now();
  });
}
$("#btnRefreshTpl").addEventListener("click", loadTemplates);

$("#btnSnap").addEventListener("click", async () => {
  const btn = $("#btnSnap");
  const old = btn.textContent;
  btn.disabled = true;
  btn.textContent = "截取中…";
  try {
    const r = await api("/api/screenshot");
    const meta = $("#snapMeta");
    if (r.ok && r.url) {
      $("#snapImg").src = r.url + "?t=" + Date.now();
      $("#snapImg").classList.add("show");
      $("#snapHint").style.display = "none";
      meta.className = r.warning ? "snap-meta bad" : "snap-meta";
      const src = r.method === "dxcam"
        ? "抓屏回退（可能被前排窗口挡住）"
        : (String(r.target || "").includes("鸣潮") ? "鸣潮游戏窗口" : "整个屏幕");
      meta.textContent = `截图来源：${src} — ${r.target || "未知"}${r.warning ? " ⚠ " + r.warning : ""}`;
      toast(r.warning ? "截图可用，但不是真正的后台窗口画面" : "截图已更新");
    } else {
      meta.className = "snap-meta bad";
      meta.textContent = "截图失败：" + (r.error || r.target || "未知原因");
      toast("截图失败：" + (r.error || "未知原因"));
    }
  } catch (e) {
    toast("截图失败：" + e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
});

/* ---------- 设置 ---------- */
const SETTING_FIELDS = [
  ["redeem.server", "服务器", "select", [["cn", "国服"], ["global", "国际服"]]],
  ["redeem.delay_after_click", "点击后延时(秒)", "number"],
  ["redeem.delay_after_input", "输入后延时(秒)", "number"],
  ["redeem.per_code_timeout", "单码超时(秒)", "number"],
  ["redeem.interval_between_codes", "码间隔(秒,建议5)", "number"],
  ["redeem.daily_limit", "每日兑换上限(个)", "number"],
  ["redeem.recognition_threshold", "识别阈值(0~1)", "number"],
  ["redeem.confirm_frames", "多帧确认(连续N帧算命中,1=关)", "number"],
  ["redeem.scroll_down_steps", "下滚动格数", "number"],
  ["window.title_keyword", "游戏窗口标题关键字", "text"],
  ["window.stop_hotkey", "停止热键", "text"],
  ["ui.close_action", "点窗口×关闭时", "select", [["quit", "直接退出程序(推荐)"], ["tray", "隐藏到托盘继续运行"]]],
  ["ui.port", "服务端口", "number"],
  ["storage.keep_result_shots", "结果截图最多保留(张,0=不限)", "number"],
];

async function loadSettings() {
  const cfg = await api("/api/config");
  const form = $("#settingsForm");
  form.innerHTML = SETTING_FIELDS.map(([key, label, type, options]) => {
    const val = getByPath(cfg, key);
    let input;
    if (type === "select") {
      input = `<select data-key="${key}">${options.map(([v, t]) =>
        `<option value="${v}" ${String(val) === v ? "selected" : ""}>${t}</option>`).join("")}</select>`;
    } else {
      const step = type === "number" ? 'step="any"' : "";
      input = `<input type="${type}" ${step} data-key="${key}" value="${esc(val)}">`;
    }
  return `<div class="field"><label>${label}</label>${input}</div>`;
  }).join("") +
  `<div class="field full"><label><input type="checkbox" data-key="window.foreground_when_running" ${getByPath(cfg, "window.foreground_when_running") ? "checked" : ""}> 运行时把鸣潮窗口切到前台（观察用：只是方便盯着看，流程仍是真后台，不受影响）</label></div>
   <div class="field full"><label><input type="checkbox" data-key="redeem.stop_on_failure" ${getByPath(cfg, "redeem.stop_on_failure") ? "checked" : ""}> 遇到失败即停止</label></div>
   <div class="field full"><label><input type="checkbox" data-key="ui.floatlog_auto_show" ${getByPath(cfg, "ui.floatlog_auto_show") ? "checked" : ""}> 任务开始时自动打开悬浮窗</label></div>
   <div class="field full"><label><input type="checkbox" data-key="ui.floatlog_auto_hide" ${getByPath(cfg, "ui.floatlog_auto_hide") ? "checked" : ""}> 任务停止后自动隐藏悬浮窗(不勾选则一直留在屏幕上)</label></div>`;
}
function getByPath(obj, path) {
  return path.split(".").reduce((o, k) => (o || {})[k], obj);
}
$("#btnResetConfig")?.addEventListener("click", async () => {
  const ok = confirm("把所有设置参数恢复成出厂默认值吗？\n当前修改会立即被覆盖。");
  if (!ok) return;
  // 从表单实际渲染出来的字段收集（14 个输入框 + 4 个复选框都在内）。
  // 以前只取 SETTING_FIELDS 的 14 个 key，四个复选框永远不会被重置，
  // 「把下面所有参数改回默认值」名不副实。以后加字段也会自动覆盖。
  const keys = $$("#settingsForm [data-key]").map(el => el.dataset.key);
  const r = await post("/api/config/reset", { keys });
  if (r && r.ok) {
    toast(`已恢复默认值（${r.reset.length} 项）`);
    loadSettings();
  } else {
    toast("恢复失败");
  }
});

$("#btnSaveConfig").addEventListener("click", async () => {
  const updates = {};
  $$("#settingsForm [data-key]").forEach(el => {
    updates[el.dataset.key] = el.type === "checkbox" ? el.checked
      : el.type === "number" ? Number(el.value) : el.value;
  });
  // 以前不看返回值一律提示「设置已保存」：后端校验失败（比如端口填了 0）
  // 也照样提示成功，用户重启后界面直接打不开，却以为保存成功了。
  let r;
  try {
    r = await post("/api/config", updates);
  } catch (e) {
    toast("保存失败：服务无响应");
    return;
  }
  if (!r || !r.ok) {
    toast((r && r.message) || "保存失败");
    return;
  }
  const portChanged = "ui.port" in updates;
  toast(portChanged ? "设置已保存（端口已改，需重启程序才生效）" : "设置已保存");
});

/* ---------- 关于（版本 / 反馈 / 检查更新） ---------- */
let versionInfo = null;

// 侧边栏版本号 + 关于区块文案，都从 /api/version 取（唯一来源 app/version.py）
function notifyStartupCheck(sc) {
  if (sc.has_update) {
    const autoBtn = $("#btnAutoUpdate");
    const channel = $("#updateChannel");
    if (autoBtn) {
      autoBtn.hidden = false;
      autoBtn.textContent = `一键更新到 ${sc.latest}`;
      autoBtn.dataset.latest = sc.latest;
      autoBtn.disabled = false;
    }
    if (channel) {
      channel.hidden = false;
      channel.value = localStorage.getItem("wwa_update_channel") || "";
    }
    const guide = $("#updateGuide");
    if (guide) guide.open = true;
    toast(`发现新版本 ${sc.latest}（当前 ${sc.current}），可一键更新`, 6000);
  } else if (!sc.error) {
    toast(`已是最新版本 ${sc.current}`, 4000);
  }
}

function pollStartupCheck(attempt) {
  if (attempt > 12) return; // 服务端最多查 ~30 秒，超了就不再打扰
  setTimeout(async () => {
    try {
      const v = await api("/api/version");
      const sc = v && v.startup_check;
      if (sc && sc.done) { notifyStartupCheck(sc); return; }
    } catch (err) { /* 服务未就绪，继续等 */ }
    pollStartupCheck(attempt + 1);
  }, 2500);
}

async function loadVersion() {
  try {
    const v = await api("/api/version");
    versionInfo = v;
    const vl = $("#verLabel");
    if (vl) vl.textContent = v.version;
    const cp = $("#aboutCopyright");
    if (cp) cp.textContent = v.copyright;
    const gh = $("#linkGithub");
    if (gh) gh.href = v.github_url;
    const feedback = $("#linkFeedback");
    if (feedback) feedback.href = `${v.github_url}/issues/new`;
    // 启动自动检查结果：服务端开屏起后台线程查，GUI 轮询等它完成再弹提示
    // （v0.11.12 直接读一次，检查还没完成就永远不弹——实测）
    const sc = v.startup_check;
    if (sc && sc.done) {
      notifyStartupCheck(sc);
    } else if (sc && !sc.done) {
      pollStartupCheck(0);
    }
    const av = $("#ahVer");
    if (av) av.textContent = v.version;
    const qq = $("#btnCopyQQ");
    if (qq) qq.textContent = `QQ 交流群 ${v.qq}`;
    const nt = $("#aboutNote");
    if (nt) nt.textContent = "非官方工具，与库洛游戏无关";
  } catch (e) { /* 服务没起来时忽略，界面用默认占位 */ }
}

// 复制到剪贴板（http 环境下 navigator.clipboard 不可用，退回 execCommand）
async function copyText(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch (e) { /* 落到下面的兜底 */ }
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(ta);
    return ok;
  } catch (e) {
    return false;
  }
}

$("#btnCopyQQ")?.addEventListener("click", async () => {
  const qq = versionInfo?.qq || "";
  if (!qq) { toast("联系方式尚未加载，请稍后再试"); return; }
  const ok = await copyText(qq);
  toast(ok ? `QQ 交流群 ${qq} 已复制` : `QQ 交流群：${qq}`);
});

$("#btnCheckUpdate")?.addEventListener("click", async () => {
  const latestLink = $("#linkLatestRelease");
  const guide = $("#updateGuide");
  if (latestLink) latestLink.hidden = true;
  toast("正在检查更新…");
  let r;
  try {
    r = await api("/api/update/check");
  } catch (e) {
    toast("检查更新失败：服务无响应");
    return;
  }
  if (!r || !r.ok) {
    toast(r?.message || "检查更新失败");
    return;
  }
  // 一键更新按钮与渠道选择**始终显示**（v0.11.11）：已是最新时按钮置灰，
  // 用户能直接看到这两个能力存在，不会以为"说明里写了一键更新却没有按钮"
  const autoBtn = $("#btnAutoUpdate");
  if (autoBtn) {
    autoBtn.hidden = false;
    if (r.has_update) {
      autoBtn.textContent = `一键更新到 ${r.latest}`;
      autoBtn.dataset.latest = r.latest;
      autoBtn.disabled = false;
    } else {
      autoBtn.textContent = `当前已是最新（v${r.current || ""}）`;
      autoBtn.disabled = true;
      delete autoBtn.dataset.latest;
    }
  }
  // 更新渠道选择（WWA 式）：记住上次选择
  const channel = $("#updateChannel");
  if (channel) {
    channel.hidden = false;
    channel.value = localStorage.getItem("wwa_update_channel") || "";
  }
  if (r.has_update) {
    if (guide) {
      guide.open = true;
      guide.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
    toast(`发现新版本 ${r.latest}（当前 ${r.current}），可点「一键更新」`);
  } else {
    toast(`已是最新版本 ${r.current}`);
  }
});

$("#btnAutoUpdate")?.addEventListener("click", async () => {
  const btn = $("#btnAutoUpdate");
  if (!btn || btn.dataset.busy === "1") return;
  btn.dataset.busy = "1";
  btn.disabled = true;
  try {
    const channel = $("#updateChannel");
    const source = channel ? channel.value : "";
    if (channel) localStorage.setItem("wwa_update_channel", source);
    let r = await post("/api/update/start", source ? { source } : {});
    if (!r.ok) { toast(r.message || "启动更新失败"); return; }
    // 轮询下载进度
    while (true) {
      await new Promise(res => setTimeout(res, 800));
      r = await api("/api/update/status");
      if (r.state === "downloading") {
        const pct = r.total ? Math.round((r.got / r.total) * 100) : 0;
        btn.textContent = `下载中 ${pct}%`;
        continue;
      }
      break;
    }
    if (r.state === "error") { toast(r.message || "更新失败"); return; }
    if (r.state !== "ready") { toast(r.message || "更新状态异常"); return; }
    if (!confirm(`${r.message}\n\n程序将退出并自动完成更新，随后自动重启。继续吗？`)) {
      toast("已取消（更新包已下载，下次点「一键更新」可直接用）");
      return;
    }
    r = await post("/api/update/apply");
    if (!r.ok) { toast(r.message || "应用更新失败"); return; }
    btn.textContent = "更新中…";
    toast("程序即将退出，更新完成后会自动重启");
  } catch (e) {
    toast("更新失败：服务无响应");
  } finally {
    if (btn) { btn.dataset.busy = "0"; btn.disabled = false; }
  }
});

/* ---------- 启动 ---------- */
// 注意：gotoPage 必须放在文件末尾调用 —— TPL_STEPS / SETTING_FIELDS 都是
// 后声明的 const，提前调用会踩到暂时性死区（TDZ）导致模板/设置页空白。
gotoPage(location.hash.slice(1) || "redeem", false);
// 账号必须和码库一起在启动时加载：侧边栏账号卡、以及「已用」的按账号过滤都依赖它。
// 用 Promise.all 等两边都回来再渲染，避免"账号先到、码库还没到"时渲染出空列表。
Promise.all([loadCodes(), loadAccounts()]).then(() => {
  try { renderUsed(); } catch (e) { /* 忽略 */ }
}).catch(() => {});
loadVersion();
poll();            // 先同步拉一次，首屏不空白
startEvents();     // 之后交给推送（连不上会自动退回轮询）
