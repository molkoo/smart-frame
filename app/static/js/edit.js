"use strict";

const root = $("#editor-root");
const photoId = root.dataset.photoId;
const cropImg = $("#crop-img");
const resultImg = $("#result-img");
const frame = $("#frame");
const saveBtn = $("#save");

// 서버 RenderIn 기본값/범위와 같아야 한다 (app/schemas.py)
const SLIDERS = [
  { key: "brightness", label: "밝기", min: 0.5, max: 1.5, step: 0.05, def: 1.0 },
  { key: "contrast", label: "대비", min: 0.5, max: 2.0, step: 0.05, def: 1.0 },
  { key: "saturation", label: "채도", min: 0, max: 2.5, step: 0.05, def: 1.2 },
  { key: "gamma", label: "감마", min: 0.5, max: 2.0, step: 0.05, def: 1.0 },
  { key: "clarity", label: "입체감", min: 0, max: 200, step: 5, def: 0 },
  { key: "sharpen", label: "선명도", min: 0, max: 300, step: 10, def: 0 },
];

let cropper = null;
let photo = null;
let seq = 0;
let timer = null;
let objectUrl = null;

function buildSliders() {
  const box = $("#sliders");
  for (const s of SLIDERS) {
    const row = document.createElement("div");
    row.className = "slider";
    row.innerHTML = `<label for="s-${s.key}">${s.label}</label><output id="o-${s.key}"></output>
      <input type="range" id="s-${s.key}" min="${s.min}" max="${s.max}" step="${s.step}">`;
    box.append(row);
    $(`#s-${s.key}`).addEventListener("input", () => { showValue(s); schedulePreview(); });
  }
}
/** commercial 방식은 자체 보정을 쓰므로 슬라이더를 잠근다 (서버도 무시한다). */
function syncMode() {
  const own = $("#dither").value === "commercial";
  for (const s of SLIDERS) $(`#s-${s.key}`).disabled = own;
  $("#mode-note").hidden = !own;
}
function showValue(s) { $(`#o-${s.key}`).textContent = Number($(`#s-${s.key}`).value).toFixed(s.step < 1 ? 2 : 0); }
function setSliders(values) {
  for (const s of SLIDERS) { $(`#s-${s.key}`).value = values[s.key]; showValue(s); }
}

/** 현재 크롭 영역을 0~1 정규화 좌표로 바꾼다. 서버는 3:5 비율과 범위를 검증한다. */
function collect() {
  const d = cropper.getData();
  const W = photo.src_width, H = photo.src_height;
  const w = Math.min(d.width / W, 1), h = Math.min(d.height / H, 1);
  const x = Math.min(Math.max(d.x / W, 0), 1 - w), y = Math.min(Math.max(d.y / H, 0), 1 - h);
  const body = { crop: { x, y, w, h }, dither: $("#dither").value };
  for (const s of SLIDERS) body[s.key] = Number($(`#s-${s.key}`).value);
  return body;
}

function schedulePreview() {
  clearTimeout(timer);
  timer = setTimeout(preview, 250);
}

async function preview() {
  if (!cropper) return;
  const mine = ++seq;
  frame.classList.add("busy");
  try {
    const res = await api(`/api/v1/photos/${photoId}/preview`, { method: "POST", json: collect(), raw: true });
    const blob = await res.blob();
    if (mine !== seq) return;  // 더 최근 요청이 있으면 버린다
    if (objectUrl) URL.revokeObjectURL(objectUrl);
    objectUrl = URL.createObjectURL(blob);
    resultImg.src = objectUrl;
    saveBtn.disabled = false;
    $("#save-hint").textContent = "";
  } catch (err) {
    if (mine === seq) $("#save-hint").textContent = err.message;
  } finally {
    if (mine === seq) frame.classList.remove("busy");
  }
}

function startCropper() {
  const W = photo.src_width, H = photo.src_height, c = photo.crop;
  cropper = new Cropper(cropImg, {
    aspectRatio: photo.crop_ratio,
    viewMode: 1,
    dragMode: "move",
    autoCropArea: 1,
    background: false,
    guides: true,
    highlight: false,
    toggleDragModeOnDblclick: false,
    data: { x: c.x * W, y: c.y * H, width: c.w * W, height: c.h * H },
    ready: preview,
    cropend: schedulePreview,
    zoom: schedulePreview,
  });
}

async function init() {
  buildSliders();
  photo = await api(`/api/v1/photos/${photoId}`);
  $("#filename").textContent = photo.original_filename;
  setSliders(photo);
  $("#dither").value = photo.dither;
  syncMode();
  cropImg.hidden = false;
  cropImg.onload = startCropper;
  cropImg.src = `/api/v1/photos/${photoId}/work.jpg?v=${photo.created_at}`;
}

$("#dither").addEventListener("change", () => { syncMode(); schedulePreview(); });

$("#reset").addEventListener("click", () => {
  setSliders(Object.fromEntries(SLIDERS.map((s) => [s.key, s.def])));
  $("#dither").value = "commercial";
  syncMode();
  const W = photo.src_width, H = photo.src_height;
  const r = photo.crop_ratio;
  const w = Math.min(W, H * r), h = w / r;  // 가장 큰 사진 영역 비율을 가운데에
  cropper.setData({ x: (W - w) / 2, y: (H - h) / 2, width: w, height: h });
  schedulePreview();
});

saveBtn.addEventListener("click", async () => {
  saveBtn.disabled = true;
  saveBtn.textContent = "저장하는 중…";
  try {
    await api(`/api/v1/photos/${photoId}/render`, { method: "PUT", json: collect() });
    toast("저장했어요.");
    setTimeout(() => { location.href = "/"; }, 500);
  } catch (err) {
    toast(err.message, true);
    saveBtn.disabled = false;
    saveBtn.textContent = "저장";
  }
});

init().catch((err) => {
  toast(err.status === 404 ? "사진을 찾을 수 없어요." : err.message, true);
  if (err.status === 404) setTimeout(() => { location.href = "/"; }, 1200);
});
