"use strict";

const grid = $("#grid");
const drop = $("#drop");
const input = $("#file-input");

function stateOf(p) {
  if (p.status === "draft") return "draft";
  return p.enabled ? "shown" : "hidden";
}

function tile(p) {
  const state = stateOf(p);
  const label = { draft: "편집 필요", shown: "표시 중", hidden: "숨김" }[state];
  const src = p.status === "ready"
    ? `/api/v1/photos/${p.id}/preview.png?v=${p.etag}`
    : `/api/v1/photos/${p.id}/thumb.jpg`;

  const el = document.createElement("article");
  el.className = "tile";
  el.dataset.state = state;
  el.innerHTML = `
    <a class="shot${state === "hidden" ? " off" : ""}" href="/photos/${p.id}/edit" aria-label="${label}: 편집하기">
      <img src="${src}" alt="" loading="lazy">
    </a>
    <div class="state"></div>
    <div class="meta"><b></b></div>
    <div class="acts"></div>`;
  $(".meta b", el).textContent = label;

  const acts = $(".acts", el);
  const edit = Object.assign(document.createElement("a"), { className: "btn small quiet", href: `/photos/${p.id}/edit`, textContent: "편집" });
  edit.style.textDecoration = "none";
  acts.append(edit);
  if (p.status === "ready") {
    const toggle = Object.assign(document.createElement("button"), {
      className: "btn small quiet", type: "button", textContent: p.enabled ? "숨기기" : "표시하기",
    });
    toggle.onclick = async () => {
      try { await api(`/api/v1/photos/${p.id}`, { method: "PATCH", json: { enabled: !p.enabled } }); load(); }
      catch (err) { toast(err.message, true); }
    };
    acts.append(toggle);
  }
  const del = Object.assign(document.createElement("button"), { className: "btn small quiet danger", type: "button", textContent: "삭제" });
  del.onclick = async () => {
    if (!(await confirmDialog("이 사진을 삭제할까요? 되돌릴 수 없어요.", "삭제"))) return;
    try { await api(`/api/v1/photos/${p.id}`, { method: "DELETE" }); toast("삭제했어요."); load(); }
    catch (err) { toast(err.message, true); }
  };
  acts.append(del);
  return el;
}

async function load() {
  const page = await api("/api/v1/photos?page_size=200");
  grid.querySelectorAll(".tile").forEach((t) => t.remove());
  page.items.forEach((p) => grid.append(tile(p)));

  const drafts = page.items.filter((p) => p.status === "draft").length;
  const shown = page.items.filter((p) => p.status === "ready" && p.enabled).length;
  $("#summary").textContent = page.total
    ? `표시 중 ${shown}장${drafts ? `, 편집이 필요한 사진 ${drafts}장` : ""}`
    : "";
  $("#empty").hidden = page.total > 0;
}

async function upload(files) {
  if (!files.length) return;
  const form = new FormData();
  files.forEach((f) => form.append("files", f));
  form.append("auto_render", $("#auto-render").checked ? "true" : "false");
  drop.disabled = true;
  drop.querySelector("strong").textContent = "올리는 중…";
  try {
    const created = await api("/api/v1/photos", { method: "POST", body: form });
    if (created.length === 1 && created[0].status === "draft") {
      location.href = `/photos/${created[0].id}/edit`;  // 한 장이면 바로 편집으로
      return;
    }
    toast(`${created.length}장을 올렸어요.`);
    await load();
  } catch (err) {
    toast(err.message, true);
  } finally {
    drop.disabled = false;
    drop.querySelector("strong").textContent = "사진 추가";
    input.value = "";
  }
}

drop.addEventListener("click", () => input.click());
input.addEventListener("change", () => upload([...input.files]));
["dragenter", "dragover"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", (e) => upload([...e.dataTransfer.files]));

load().catch((err) => toast(err.message, true));
