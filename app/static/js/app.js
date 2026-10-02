"use strict";

const $ = (sel, root = document) => root.querySelector(sel);

/** JSON API 호출. 401 이면 로그인 화면으로, 실패하면 서버 메시지를 담은 Error 를 던진다. */
async function api(path, { method = "GET", json, body, raw = false } = {}) {
  const opts = { method, credentials: "same-origin", headers: {} };
  if (json !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(json);
  } else if (body) {
    opts.body = body;
  }
  const res = await fetch(path, opts);
  if (res.status === 401 && !path.includes("/auth/login") && location.pathname !== "/login") {
    location.href = "/login";
    throw new Error("로그인이 필요해요.");
  }
  if (!res.ok) {
    let msg = "요청을 처리하지 못했어요.";
    try {
      const data = await res.json();
      msg = data.error?.message || (Array.isArray(data.detail) ? "입력값이 올바르지 않아요." : msg);
    } catch (_) { /* 본문 없음 */ }
    const err = new Error(msg);
    err.status = res.status;
    err.retryAfter = res.headers.get("Retry-After");
    throw err;
  }
  if (raw) return res;
  return res.status === 204 ? null : res.json();
}

let toastTimer;
function toast(message, isError = false) {
  document.querySelector(".toast")?.remove();
  const el = document.createElement("div");
  el.className = "toast" + (isError ? " error" : "");
  el.setAttribute("role", isError ? "alert" : "status");
  el.textContent = message;
  document.body.append(el);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.remove(), isError ? 6000 : 2500);
}

/** <dialog id="confirm"> 로 확인을 받는다. */
function confirmDialog(text, okLabel) {
  const dlg = $("#confirm");
  $("#confirm-text").textContent = text;
  if (okLabel) $("#confirm-yes").textContent = okLabel;
  return new Promise((resolve) => {
    const done = (v) => { dlg.close(); resolve(v); };
    $("#confirm-yes").onclick = () => done(true);
    $("#confirm-no").onclick = () => done(false);
    dlg.oncancel = () => resolve(false);
    dlg.showModal();
  });
}

/** 서버가 naive UTC ISO 문자열을 주므로 Z 를 붙여 한국 시각으로 표시한다. */
function formatKst(iso) {
  if (!iso) return "—";
  return new Intl.DateTimeFormat("ko-KR", {
    timeZone: "Asia/Seoul", month: "long", day: "numeric", hour: "numeric", minute: "2-digit",
  }).format(new Date(iso + "Z"));
}

$("#logout")?.addEventListener("click", async () => {
  try { await api("/api/v1/auth/logout", { method: "POST" }); } finally { location.href = "/login"; }
});
