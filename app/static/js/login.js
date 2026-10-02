"use strict";

/** 로그인에는 성공했는데 쿠키가 저장되지 않은 경우의 원인을 알려준다. */
function cookieHint() {
  if (location.protocol === "http:") {
    return "로그인은 됐지만 브라우저가 로그인 쿠키를 저장하지 않았어요. HTTP 로 접속했는데 서버가 보안 쿠키(Secure)를 강제하고 있을 수 있어요. "
      + "서버 설정 SESSION_COOKIE_SECURE 를 비우거나, HTTPS 주소(NPM 도메인)로 접속해 주세요.";
  }
  return "로그인은 됐지만 브라우저가 로그인 쿠키를 저장하지 않았어요. 브라우저의 쿠키 차단 설정을 확인해 주세요.";
}

$("#login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const error = $("#login-error");
  const button = e.target.querySelector("button");
  error.textContent = "";
  button.disabled = true;
  try {
    await api("/api/v1/auth/login", { method: "POST", json: { password: e.target.password.value } });
    try {
      await api("/api/v1/auth/me");  // 쿠키가 실제로 저장됐는지 확인한다 (실패하면 api() 가 로그인 화면으로 이동시킨다)
    } catch (_) {
      error.textContent = cookieHint();
      return;
    }
    location.href = "/";
  } catch (err) {
    if (err.status === 401) error.textContent = "비밀번호가 맞지 않아요.";
    else if (err.status === 429) error.textContent = `시도가 너무 많아요. ${Math.ceil((err.retryAfter || 900) / 60)}분 뒤에 다시 해 주세요.`;
    else if (err.status === 503) error.textContent = "관리자 비밀번호가 설정되지 않았어요. .env 의 ADMIN_PASSWORD_HASH 를 확인하세요.";
    else error.textContent = err.message;
    e.target.password.select();
  } finally {
    button.disabled = false;
  }
});
