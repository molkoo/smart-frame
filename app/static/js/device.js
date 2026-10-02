"use strict";

let device = null;

function showToken(token) {
  $("#token-value").textContent = token;
  $("#token-box").hidden = false;
}

function renderTimes() {
  const box = $("#times");
  box.innerHTML = "";
  device.refresh_times.forEach((t, i) => {
    const chip = document.createElement("span");
    chip.className = "chip";
    const input = Object.assign(document.createElement("input"), { type: "time", value: t, required: true });
    input.setAttribute("aria-label", `${i + 1}번째 시각`);
    input.onchange = () => { device.refresh_times[i] = input.value; };
    const rm = Object.assign(document.createElement("button"), { type: "button", textContent: "×" });
    rm.setAttribute("aria-label", `${t} 삭제`);
    rm.onclick = () => {
      if (device.refresh_times.length === 1) return toast("시각은 하나 이상 있어야 해요.", true);
      device.refresh_times.splice(i, 1);
      renderTimes();
    };
    chip.append(input, rm);
    box.append(chip);
  });
  const add = Object.assign(document.createElement("button"), { className: "btn small", type: "button", textContent: "시각 추가" });
  add.onclick = () => { device.refresh_times.push("12:00"); renderTimes(); };
  box.append(add);
}

function renderFacts() {
  const rows = [
    ["마지막 접속", formatKst(device.last_seen_at)],
    ["배터리", device.battery_mv != null ? `${(device.battery_mv / 1000).toFixed(2)} V` : "—"],
    ["Wi-Fi 신호", device.rssi != null ? `${device.rssi} dBm` : "—"],
    ["펌웨어", device.fw_version || "—"],
  ];
  const dl = $("#facts");
  dl.innerHTML = "";
  for (const [k, v] of rows) {
    const dt = Object.assign(document.createElement("dt"), { textContent: k });
    const dd = Object.assign(document.createElement("dd"), { textContent: v });
    dl.append(dt, dd);
  }
}

function render() {
  $("#loading").hidden = true;
  $("#create-form").hidden = !!device;
  $("#device-view").hidden = !device;
  if (!device) return;
  $("#device-name").textContent = device.name;
  $("#test-pattern").checked = device.test_pattern;
  $("#frame-url").textContent = $("#device-root").dataset.frameUrl;
  renderFacts();
  renderTimes();
}

async function load() {
  const list = await api("/api/v1/devices");
  device = list[0] || null;  // 지금은 액자 1대
  render();
}

$("#create-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const created = await api("/api/v1/devices", { method: "POST", json: { name: $("#new-name").value.trim() } });
    showToken(created.token);
    device = created;
    render();
  } catch (err) { toast(err.message, true); }
});

$("#save-times").addEventListener("click", async () => {
  try {
    device = await api(`/api/v1/devices/${device.id}`, { method: "PATCH", json: { refresh_times: device.refresh_times } });
    renderTimes();
    toast("시각을 저장했어요.");
  } catch (err) { toast(err.message, true); }
});

$("#test-pattern").addEventListener("change", async (e) => {
  try {
    device = await api(`/api/v1/devices/${device.id}`, { method: "PATCH", json: { test_pattern: e.target.checked } });
    toast(device.test_pattern ? "6색 줄무늬를 보내요." : "사진을 보내요.");
  } catch (err) { e.target.checked = !e.target.checked; toast(err.message, true); }
});

$("#reissue").addEventListener("click", async () => {
  if (!(await confirmDialog("이전 토큰은 바로 쓸 수 없게 돼요. 액자에도 새 토큰을 넣어야 해요.", "다시 만들기"))) return;
  try {
    const { token } = await api(`/api/v1/devices/${device.id}/token`, { method: "POST" });
    showToken(token);
  } catch (err) { toast(err.message, true); }
});

$("#copy-token").addEventListener("click", async () => {
  try { await navigator.clipboard.writeText($("#token-value").textContent); toast("복사했어요."); }
  catch (_) { toast("복사하지 못했어요. 직접 선택해서 복사해 주세요.", true); }
});

load().catch((err) => toast(err.message, true));
