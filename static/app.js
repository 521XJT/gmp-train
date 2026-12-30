(function () {
  "use strict";
  const App = {};
  window.App = App;

  App.esc = function (s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  };

  App.toast = function (msg, type) {
    let wrap = document.querySelector(".toast-wrap");
    if (!wrap) {
      wrap = document.createElement("div");
      wrap.className = "toast-wrap";
      document.body.appendChild(wrap);
    }
    const el = document.createElement("div");
    el.className = "toast" + (type ? " " + type : "");
    el.textContent = msg;
    wrap.appendChild(el);
    setTimeout(() => { el.style.opacity = "0"; el.style.transform = "translateY(6px)"; }, 3200);
    setTimeout(() => el.remove(), 3600);
  };

  const PREFIX = window.__PREFIX__ || "";
  App.prefix = PREFIX;
  // 反代到子路径时，页面内的绝对地址统一走这里
  App.url = function (path) {
    if (!PREFIX || !path || path.charAt(0) !== "/" || path.indexOf(PREFIX + "/") === 0) return path;
    return PREFIX + path;
  };

  App.api = async function (path, opts) {
    opts = opts || {};
    const conf = { ...opts, headers: { ...(opts.headers || {}) } };
    const uid = App.currentUserId();
    if (uid) conf.headers["X-User-Id"] = uid;
    if (conf.body && !(conf.body instanceof FormData) && typeof conf.body !== "string") {
      conf.headers["Content-Type"] = "application/json";
      conf.body = JSON.stringify(conf.body);
    }
    const res = await fetch(App.url(path), conf);
    let data = null;
    const text = await res.text();
    try { data = text ? JSON.parse(text) : null; } catch (e) { data = { message: text }; }
    if (!res.ok) {
      const msg = (data && (data.message || data.detail)) || ("请求失败 " + res.status);
      throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
    }
    return data;
  };

  App.kindTags = function (kinds) {
    return (kinds || []).map(k => '<span class="tag ' + App.esc(k) + '">' + App.labelKind(k) + "</span>").join("");
  };

  App.labelKind = function (k) {
    return ({
      shall: "应当/禁止", threshold: "数值阈值", approval: "审批", deadline: "时限",
      record: "记录", training: "培训", role: "职责", penalty: "追责", general: "未归类"
    })[k] || k;
  };

  App.labelStatus = function (s) {
    return ({ draft: "草稿", ok: "已确认", needs_review: "待复核", retired: "已退役" })[s] || s;
  };

  App.labelType = function (t) {
    return ({ judge: "判断", single: "单选", multi: "多选" })[t] || t;
  };

  App.labelDiff = function (t) {
    return ({ added: "新增", removed: "删除", changed: "修改", moved: "编号平移", unchanged: "未变" })[t] || t;
  };

  App.currentUserId = function () {
    return localStorage.getItem("gmp_user_id") || "";
  };

  App.setCurrentUserId = function (id) {
    localStorage.setItem("gmp_user_id", id);
  };

  App.roleLabel = { trainee: "受训人员", trainer: "培训师", admin: "管理员" };

  App.currentRole = function () {
    return localStorage.getItem("gmp_role") || "admin";
  };

  App.setCurrentUser = function (id, role) {
    localStorage.setItem("gmp_user_id", id);
    localStorage.setItem("gmp_role", role || "trainee");
  };

  App.applyRole = function (role) {
    role = role || App.currentRole();
    document.body.dataset.role = role;
    const badge = document.getElementById("role-badge");
    if (badge) badge.textContent = App.roleLabel[role] || role;
    const page = document.body.dataset.page || "";
    if (role === "trainee" && (page === "bank" || page === "records")) {
      location.href = App.url("/");
    }
  };

  App.qs = function (name) {
    return new URLSearchParams(location.search).get(name);
  };

  App.scoreClass = function (s) {
    if (s >= 90) return "ok";
    if (s >= 80) return "draft";
    return "needs_review";
  };

  App.copy = function (text) {
    navigator.clipboard && navigator.clipboard.writeText(text).then(
      () => App.toast("已复制"),
      () => App.toast("复制失败，请手动选择", "warn")
    );
  };

  document.addEventListener("DOMContentLoaded", function () {
    const select = document.getElementById("global-user");
    if (select) {
      const saved = App.currentUserId();
      let opt = saved ? [...select.options].find(o => o.value === saved) : null;
      if (!opt) opt = [...select.options].find(o => o.dataset.role === "admin") || select.options[0];
      if (opt) {
        select.value = opt.value;
        App.setCurrentUser(opt.value, opt.dataset.role);
        App.applyRole(opt.dataset.role);
      }
      select.addEventListener("change", () => {
        const chosen = select.options[select.selectedIndex];
        App.setCurrentUser(chosen.value, chosen.dataset.role);
        App.applyRole(chosen.dataset.role);
        App.toast("当前演示用户：" + chosen.text + "（" + (App.roleLabel[chosen.dataset.role] || chosen.dataset.role) + "）");
      });
    }
    const reset = document.getElementById("demo-reset");
    if (reset) {
      reset.addEventListener("click", async function () {
        if (!confirm("将清空当前业务数据并重新灌入固定演示数据，确定继续？")) return;
        reset.disabled = true;
        reset.textContent = "正在重置…";
        try {
          await App.api("/api/demo/reset", { method: "POST" });
          App.toast("演示数据已重置");
          setTimeout(() => location.href = App.url("/"), 500);
        } catch (e) {
          App.toast(e.message, "err");
          reset.disabled = false;
          reset.textContent = "重置演示数据";
        }
      });
    }
  });
})();