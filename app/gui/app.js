/* 鸣潮自动兑换工具 - 前端逻辑 */
const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));

let lastLogId = 0;
let pollTimer = null;

/* ---------- 工具 ---------- */
async function api(path, opts = {}) {
  const r = await fetch(path, opts);
  return r.json();
}
function post(path, body = {}) {
  return api(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}
let toastTimer;
function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove("show"), 2200);
}
const esc = (s) => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

/* ---------- 导航（支持 #hash 记忆当前页，刷新不跳回） ---------- */
const PAGES = ["redeem", "codes", "templates", "settings"];
function gotoPage(name, pushHash = true) {
  if (!PAGES.includes(name)) name = "redeem";
  $$(".nav-item").forEach(b => b.classList.remove("active"));
  $$(".page").forEach(p => p.classList.remove("active"));
  const btn = $(`.nav-item[data-page="${name}"]`);
  if (btn) btn.classList.add("active");
  const page = $("#page-" + name);
  if (page) page.classList.add("active");
  if (name === "codes") loadCodes();
  if (name === "templates") loadTemplates();
  if (name === "settings") loadSettings();
  if (pushHash && location.hash !== "#" + name) location.hash = name;
}
$$(".nav-item").forEach(btn => {
  btn.addEventListener("click", () => gotoPage(btn.dataset.page));
});
window.addEventListener("hashchange", () => gotoPage(location.hash.slice(1), false));

/* ---------- 兑换页 ---------- */
$("#btnStop").addEventListener("click", async () => {
  const r = await post("/api/stop");
  // 取消后待兑换立即归零，不等下一次轮询
  $("#statPending").textContent = "0";
  toast(r.message);
});
$("#btnClearLog").addEventListener("click", async () => {
  // 清空显示＝日志与四个统计框一起重置（后端也会同步归零）
  await post("/api/stats/reset");
  resetStatsUI();
  $("#logBox").innerHTML = "";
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

function resetStatsUI() {
  ["statSuccess", "statFailed", "statSkipped", "statPending"].forEach(id => {
    const el = $("#" + id);
    if (el) el.textContent = "0";
  });
}

function renderState(s) {
  const running = s.running;
  const redeemBtn = $("#btnRedeemNow");
  if (redeemBtn) redeemBtn.disabled = running;
  if ($("#codeInput")) $("#codeInput").disabled = running;
  if ($("#codeExpiry")) $("#codeExpiry").disabled = running;
  $("#btnStop").disabled = !running;
  const badge = $("#runBadge");
  badge.textContent = running ? "运行中" : "就绪";
  badge.classList.toggle("running", running);
  const modeBar = $("#modeBar");
  if (modeBar) {
    if (s.background) {
      modeBar.textContent = "当前模式：真后台（消息投递 · 完全不占用鼠标键盘 · 不会把游戏切到前台 · 按 F10 停止 · 窗口不要最小化）";
    } else {
      modeBar.textContent = "当前模式：前台（会把游戏切到前台；点击与输入仍走消息投递，不动你的鼠标键盘）";
    }
    modeBar.classList.toggle("bg", !!s.background);
  }
  const st = s.stats || {};
  $("#statSuccess").textContent = st.success || 0;
  $("#statFailed").textContent = st.failed || 0;
  $("#statSkipped").textContent = st.skipped || 0;
  $("#statPending").textContent = s.pending || 0;
  // 每日额度：跨程序重启保留，只有兑换成功才 +1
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
  renderHealth(s.capture);
}

/** 渲染「真后台能力」健康条。
 *  这里对应的是之前最大的坑：游戏以管理员运行、工具不是时，Windows 会
 *  拦掉后台截图，程序却静默回退去抓屏，抓到的是压在前面的窗口，
 *  于是模板匹配拿错误画面乱判。这里直接把结论摊开给用户看。
 */
function renderHealth(cap) {
  const el = $("#healthBar");
  if (!el) return;
  if (!cap) {
    el.className = "health-bar";
    el.textContent = "真后台能力：未知";
    return;
  }
  const noAdmin = cap.game_elevated === true && cap.elevated === false;
  if (noAdmin) {
    el.className = "health-bar bad";
    el.innerHTML = "<b>⚠ 真后台不可用：权限不对。</b>"
      + "游戏以管理员身份运行，而本工具不是管理员，Windows 会拦截后台截图和消息投递。"
      + "请<b>以管理员身份重新运行本程序</b>（双击「启动工具.bat」并同意 UAC 提示）。";
    return;
  }
  if (!cap.ok) {
    el.className = "health-bar bad";
    el.innerHTML = "<b>⚠ 真后台不可用：抓不到干净的游戏画面。</b>"
      + esc(cap.reason || "未知原因")
      + (cap.game_elevated === false && cap.elevated === false
        ? "（请确认游戏已启动、窗口没有最小化，也没有被其它窗口完全挡住。）" : "");
    return;
  }
  if (cap.method === "dxcam") {
    el.className = "health-bar warn";
    el.innerHTML = "<b>⚠ 降级为抓屏方式。</b>窗口直抓不可用，已改用抓屏；"
      + "画面可信，但要求游戏窗口不要被其它窗口遮住。"
      + (cap.size ? "（" + esc(cap.size) + "）" : "");
    return;
  }
  el.className = "health-bar ok";
  el.innerHTML = "<b>✓ 真后台就绪</b>：可直接抓取游戏窗口画面"
    + (cap.size ? "（" + esc(cap.size) + "）" : "")
    + "，不占用鼠标键盘，也不需要把游戏切到前台。";
}

function appendLogs(logs) {
  const box = $("#logBox");
  logs.forEach(l => {
    lastLogId = Math.max(lastLogId, Number(l.id));
    const div = document.createElement("div");
    div.className = `log-line log-${l.level}`;
    div.innerHTML = `<span class="log-time">[${esc(l.time)}]</span><span class="log-text">${esc(l.text)}</span>`;
    box.appendChild(div);
  });
  if (logs.length) box.scrollTop = box.scrollHeight;
}

async function poll() {
  try {
    const s = await api("/api/state?since=" + lastLogId);
    renderState(s);
    appendLogs(s.logs);
  } catch (e) { /* 服务暂不可用时忽略 */ }
}

/* ---------- 兑换（一步式）+ 已用核对 ---------- */
let usedCodes = [];
async function loadCodes() {
  const d = await api("/api/codes");
  usedCodes = d.used || [];
  $("#usedCount").textContent = `${usedCodes.length} 个已用`;
  renderUsed();
}
function renderUsed() {
  const kw = ($("#usedSearch")?.value || "").trim().toLowerCase();
  const list = kw ? usedCodes.filter(u => u.toLowerCase().includes(kw)) : usedCodes;
  $("#usedList").innerHTML = list.length
    ? list.map(u => `<span class="used-tag">${esc(u)}</span>`).join("")
    : `<span class="muted">${kw ? "没有匹配的兑换码" : "暂无已使用兑换码"}</span>`;
}
$("#usedSearch")?.addEventListener("input", renderUsed);

$("#btnRedeemNow").addEventListener("click", async () => {
  // 兑换码输入格式：换行 / 空格 / 中英文逗号 / 分号 都视作分隔符。
  // 例如 "AAA BBB,CCC；DDD" 会被拆成 4 个码；后端再做去空格、去重。
  const text = $("#codeInput").value;
  const codes = text.split(/[\s,，;；]+/).filter(Boolean);
  if (!codes.length) { toast("请先粘贴兑换码"); return; }
  // 有效期是【整批统一】的一个日期：填入后，上面这批码全部打上同一个截止时间；
  // 不是给单个码分别设置。留空则该批码长期有效。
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
      // 新批次：四个框立刻重置，待兑换直接显示本批数量 n
      resetStatsUI();
      $("#statPending").textContent = String(r.count || codes.length);
      // 注意：lastLogId 不能清零，否则下一次轮询会把服务端的旧日志重新灌回来
      $("#logBox").innerHTML = "";
    }
  } catch (e) {
    toast("启动失败：" + e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
});

$("#btnClearUsed").addEventListener("click", async () => {
  if (!confirm("确定清空已使用记录？清空后已兑换过的码可能重复尝试。")) return;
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
  ["paste_button", "⑥ 粘贴图标(可选)", "弹窗输入框右侧的剪贴板粘贴小图标"],
  ["confirm", "⑦ 确认按钮", "兑换弹窗底部的「确认」两个字"],
  ["cancel_button", "⑧ 取消按钮", "兑换弹窗底部的「取消」两个字（失败时用来关弹窗）"],
  ["result_success", "⑨ 兑换成功", "「兑换成功 请前往邮箱领取奖励」提示文字"],
  ["result_used", "⑩ 已使用", "「兑换码已使用」红条文字"],
  ["result_typeused", "⑪ 同类奖励", "「已兑换过同类奖励」红条文字"],
  ["result_expired", "⑫ 已过期", "「兑换码已过期」红条文字"],
  ["result_invalid", "⑬ 无效码", "「无效兑换码」红条文字"],
  ["result_success_confirm", "⑭ 成功弹窗确认", "兑换成功弹窗里的「确认」两个字"],
  ["mail_entry", "⑮ 邮件图标", "终端页底栏的信封图标（领奖用）"],
  ["claim_all", "⑯ 全部领取", "邮件页左下的「全部领取」按钮"],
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
        ? "抓屏回退（画面可信，但要求游戏窗口不被遮挡）"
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
  ["redeem.scroll_down_steps", "下滚动格数", "number"],
  ["window.title_keyword", "游戏窗口标题关键字", "text"],
  ["window.stop_hotkey", "停止热键", "text"],
  ["ui.close_action", "点窗口×关闭时", "select", [["quit", "直接退出程序(推荐)"], ["tray", "隐藏到托盘继续运行"]]],
  ["ui.port", "服务端口", "number"],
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
  `<div class="field full"><label><input type="checkbox" data-key="window.background_mode" ${getByPath(cfg, "window.background_mode") ? "checked" : ""}> 后台操作模式(游戏窗口放后面也能兑换，全程不占用鼠标键盘，不会把游戏切到前台)</label></div>
   <div class="field full"><label><input type="checkbox" data-key="redeem.stop_on_failure" ${getByPath(cfg, "redeem.stop_on_failure") ? "checked" : ""}> 遇到失败即停止</label></div>
   <div class="field full"><label><input type="checkbox" data-key="redeem.use_clipboard" ${getByPath(cfg, "redeem.use_clipboard") ? "checked" : ""}> 使用剪贴板粘贴兑换码(推荐)</label></div>
   <div class="field full"><label><input type="checkbox" data-key="ui.floating_log" ${getByPath(cfg, "ui.floating_log") ? "checked" : ""}> 兑换时弹出悬浮日志窗(游戏在前台也能看到进度，鼠标可穿透)</label></div>`;
}
function getByPath(obj, path) {
  return path.split(".").reduce((o, k) => (o || {})[k], obj);
}
$("#btnSaveConfig").addEventListener("click", async () => {
  const updates = {};
  $$("#settingsForm [data-key]").forEach(el => {
    updates[el.dataset.key] = el.type === "checkbox" ? el.checked
      : el.type === "number" ? Number(el.value) : el.value;
  });
  await post("/api/config", updates);
  toast("设置已保存");
});

/* ---------- 启动 ---------- */
// 注意：gotoPage 必须放在文件末尾调用 —— TPL_STEPS / SETTING_FIELDS 都是
// 后声明的 const，提前调用会踩到暂时性死区（TDZ）导致模板/设置页空白。
gotoPage(location.hash.slice(1) || "redeem", false);
loadCodes();
poll();
pollTimer = setInterval(poll, 1000);
