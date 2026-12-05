// 現場報告書 — 画面の動き。部品もビルドも使わず、そのまま読める形にしてある。
// 決まり: 利用者が入れた文字は必ず textContent / value で入れる(HTML として解釈させない)。
"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const main = $("#main");
const S = { info: null, cases: [], filter: "all", q: "", c: null, tab: "edit", rejects: [], timers: new Map(), pending: 0 };
const STATE_LABEL = { all: "すべて", draft: "下書き", changed: "変更あり", approved: "承認済み" };

/* ---------- 小さな道具 ---------- */
function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "text") el.textContent = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k in el && k !== "list" && k !== "form") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid);
  return el;
}
function icon(name) {
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("class", "ic"); svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(NS, "use");
  use.setAttribute("href", `/static/icons.svg#${name}`);
  svg.append(use);
  return svg;
}
async function api(method, path, body) {
  // 独自ヘッダーは、この画面から出した要求である印。別のサイトのページからは付けられない。
  const opt = { method, headers: { "X-Photo-Report": "1" } };
  if (body instanceof FormData) opt.body = body;
  else if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
  let res;
  try { res = await fetch(path, opt); }
  catch { throw new Error("アプリに届きません。起動したままになっているか確かめてください。"); }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) { const e = new Error(data.error || "うまくいきませんでした。"); e.code = data.code; e.status = res.status; throw e; }
  return data;
}
function toast(msg, isError) {
  const t = h("div", { class: "toast" + (isError ? " err" : "") }, h("span", { text: msg }));
  $("#toasts").append(t);
  setTimeout(() => t.remove(), isError ? 7000 : 3200);
}
const fail = (e) => toast(e.message, true);
function fmtDate(s) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(s || "");
  return m ? `${m[1]}年${+m[2]}月${+m[3]}日` : "";
}
function fmtStamp(s) {
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(s || "");
  return m ? `${m[1]}/${m[2]}/${m[3]} ${m[4]}:${m[5]}` : "";
}
function confirmBox(title, message, ok) {
  const d = $("#dlg-confirm");
  $("#dlg-confirm-t").textContent = title; $("#dlg-confirm-m").textContent = message; $("#dlg-confirm-ok").textContent = ok;
  return new Promise((resolve) => {
    d.addEventListener("close", () => resolve(d.returnValue === "yes"), { once: true });
    d.returnValue = "no"; d.showModal();
  });
}
function setSaved(text) { const el = $(".saved"); if (el) el.textContent = text; }
function busy(delta) {
  S.pending += delta;
  setSaved(S.pending > 0 ? "保存中…" : "保存しました");
}

/* ---------- 道順 ---------- */
async function route() {
  // 打ってすぐ別の画面へ移っても、保存を終えてから切り替える(仕上がりの PDF が保存前の内容で出ないように)
  await flush();
  const m = /^#\/case\/(C-\d{4,})(\/preview)?$/.exec(location.hash);
  if (m) openCase(m[1], m[2] ? "preview" : "edit");
  else showList();
}
window.addEventListener("hashchange", route);

/* ---------- 一覧 ---------- */
async function showList() {
  S.c = null;
  window.scrollTo(0, 0);
  document.title = "現場報告書";
  try { S.cases = await api("GET", "/api/cases?q=" + encodeURIComponent(S.q)); }
  catch (e) { main.replaceChildren(h("p", { class: "loading", text: e.message })); return; }
  renderList();
}
function find(q) {
  clearTimeout(S.qt);
  S.qt = setTimeout(async () => {
    S.q = q;
    try { S.cases = await api("GET", "/api/cases?q=" + encodeURIComponent(q)); } catch (e) { fail(e); return; }
    renderList(); $(".search input").focus();
  }, 220);
}
function renderList() {
  const counts = { all: S.cases.length, draft: 0, changed: 0, approved: 0 };
  for (const c of S.cases) counts[c.status.state]++;
  const shown = S.cases.filter((c) => S.filter === "all" || c.status.state === S.filter);
  const first = S.cases.length === 0 && !S.q;

  const search = h("input", { type: "search", value: S.q, placeholder: "現場名・客先名・担当者でさがす", "aria-label": "案件をさがす",
    // 日本語の変換中に欄ごと作り直すと変換が打ち切られるので、確定してからさがす
    oninput: (e) => { if (!e.isComposing) find(e.target.value); }, oncompositionend: (e) => find(e.target.value) });
  const seg = h("div", { class: "seg", role: "group", "aria-label": "状態でしぼる" }, Object.keys(STATE_LABEL).map((k) =>
    h("button", { type: "button", "aria-pressed": String(S.filter === k), onclick: () => { S.filter = k; renderList(); } }, STATE_LABEL[k], h("span", { class: "n", text: counts[k] }))));

  const list = h("div", { class: "cases" }, shown.map(caseRow));
  const body = first
    ? h("div", { class: "empty-state" },
        h("h2", { text: "最初の報告書を作りましょう" }),
        h("p", { text: "現場の写真を落として、区分と説明を付けるだけで、A4 の報告書になります。まずは見本で仕上がりを確かめることもできます。" }),
        h("div", { class: "row" },
          h("button", { class: "btn primary", type: "button", onclick: newCase }, icon("plus"), "新しい案件"),
          h("button", { class: "btn", type: "button", onclick: loadDemo }, "見本の案件を読み込む")))
    : shown.length ? list : h("div", { class: "empty-state" }, h("h2", { text: "当てはまる案件がありません" }), h("p", { text: "さがす言葉や、状態のしぼり込みを変えてみてください。" }));

  main.replaceChildren(h("div", { class: "page" },
    h("div", { class: "page-head" },
      h("div", null, h("h1", { text: "案件" }), h("p", { class: "sub", text: first ? "まだ案件がありません。" : `${S.cases.length}件。写真を入れて、確かめて、承認すると報告書になります。` })),
      !first && h("button", { class: "btn primary", type: "button", onclick: newCase }, icon("plus"), "新しい案件")),
    !first && h("div", { class: "tools" }, h("label", { class: "search" }, icon("search"), search), seg),
    body,
    h("div", { class: "foot" },
      h("span", null, "保存先: ", h("span", { class: "mono", text: S.info.data_dir })),
      !first && h("button", { class: "link", type: "button", onclick: loadDemo, text: "見本の案件を読み込む" }),
      h("span", { text: `版 ${S.info.version}` }))));
}
function caseRow(c) {
  const strip = c.thumbs.length
    ? h("div", { class: "strip" }, c.thumbs.map((f) => h("img", { src: `/api/cases/${c.id}/img/${f}?size=thumb`, alt: "", loading: "lazy" })))
    : h("div", { class: "strip empty" }, icon("image"));
  return h("a", { class: "case", href: `#/case/${c.id}` }, strip,
    h("div", null,
      h("h2", { text: c.site_name || "(現場名がまだありません)" }),
      h("div", { class: "meta" },
        h("span", { text: c.client_name || "客先 未入力" }), h("span", { text: fmtDate(c.work_date) || "作業日 未入力" }),
        c.worker && h("span", { text: `担当 ${c.worker}` }), h("span", { class: "mono", text: c.id }))),
    h("div", { class: "side" },
      h("span", { class: `chip ${c.status.state}`, text: c.status.label }),
      h("div", { class: "counts" },
        h("span", { text: `写真 ${c.photo_count}枚` }),
        c.status.state !== "approved" && c.issue_count > 0 && h("span", { class: "need", text: `あと${c.issue_count}件` }))));
}
async function newCase() {
  try { const c = await api("POST", "/api/cases", {}); location.hash = `#/case/${c.id}`; }
  catch (e) { fail(e); }
}
async function loadDemo() {
  try {
    const r = await api("POST", "/api/demo");
    toast(r.created ? `見本の案件を${r.created}件読み込みました。写真は AI で作った架空のものです。` : "見本の案件は、もう読み込まれています。");
    showList();
  } catch (e) { fail(e); }
}

/* ---------- 案件 ---------- */
async function openCase(id, tab) {
  S.tab = tab;
  if (!S.c || S.c.id !== id) {
    S.rejects = [];
    try { S.c = await api("GET", `/api/cases/${id}`); }
    catch (e) { fail(e); location.hash = "#/"; return; }
  }
  renderCase();
  window.scrollTo(0, 0);  // 表示を切り替えたら上から見せる(前の画面の位置を引きずらない)
  main.focus({ preventScroll: true });
}
function renderCase() {
  const c = S.c;
  document.title = `${c.site_name || "新しい案件"} — 現場報告書`;
  const head = h("div", { class: "case-head" }, h("div", { class: "in" },
    h("a", { class: "crumb", href: "#/" }, icon("back"), "案件の一覧"),
    h("div", { class: "title-row" },
      h("h1", { id: "case-title" }), h("span", { class: "id mono", text: c.id }), h("span", { id: "case-chip" }),
      h("span", { class: "spacer" }), h("span", { class: "saved", "aria-live": "polite" })),
    h("nav", { class: "tabs", "aria-label": "表示の切り替え" },
      h("a", { href: `#/case/${c.id}`, "aria-current": S.tab === "edit" ? "page" : null, text: "内容を入れる" }),
      h("a", { href: `#/case/${c.id}/preview`, "aria-current": S.tab === "preview" ? "page" : null, text: "仕上がりを見る" }))));
  main.replaceChildren(head, S.tab === "edit" ? editView() : previewView());
  refreshHead();
  if (S.tab === "edit") { renderPhotos(); refreshAside(); }
}
function refreshHead() {
  const c = S.c, t = $("#case-title");
  if (!t) return;
  document.title = `${c.site_name || "新しい案件"} — 現場報告書`;
  t.textContent = c.site_name || "現場名がまだありません"; t.className = c.site_name ? "" : "blank";
  $("#case-chip").replaceChildren(h("span", { class: `chip ${c.status.state}`, text: c.status.label }));
}

function field(key, label, opt = {}) {
  const max = opt.max || S.info.limits.text_max;
  // 保存先は、この欄を作ったときの案件に固定する。保存を待つあいだに別の案件を開いても、そちらへ書かないように。
  const id = S.c.id;
  const input = opt.multiline
    ? h("textarea", { id: `f-${key}`, "aria-label": label, maxLength: max, rows: 4, value: S.c[key], placeholder: opt.placeholder })
    : h("input", { id: `f-${key}`, type: opt.type || "text", maxLength: opt.type ? null : max, value: S.c[key], placeholder: opt.placeholder, autocomplete: "off" });
  const cnt = opt.multiline && h("span", { class: "cnt", text: `${S.c[key].length} / ${max}` });
  input.addEventListener("input", () => {
    if (cnt) cnt.textContent = `${input.value.length} / ${max}`;
    saveLater(`case:${key}`, async () => { applyCase(await api("PATCH", `/api/cases/${id}`, { [key]: input.value })); });
  });
  return h("label", { class: "field" + (opt.wide ? " wide" : ""), "data-field": key }, h("span", { class: "lab" }, label, cnt), input);
}
function editView() {
  const lim = S.info.limits;
  const file = h("input", { type: "file", accept: "image/jpeg,image/png,image/webp", multiple: true, hidden: true, onchange: (e) => { upload([...e.target.files]); e.target.value = ""; } });
  const drop = h("div", { class: "drop", id: "drop" },
    h("strong", { text: "ここに写真を落とす" }),
    h("small", { text: `JPEG・PNG・WebP。1枚 ${lim.max_file_mb}MB まで、1案件 ${lim.max_photos}枚まで。向きはそろえ、位置情報は外して保存します。` }),
    h("button", { class: "btn small", type: "button", onclick: () => file.click() }, icon("plus"), "写真を選ぶ"), file);
  for (const ev of ["dragenter", "dragover"]) drop.addEventListener(ev, (e) => { if ([...e.dataTransfer.types].includes("Files")) { e.preventDefault(); drop.classList.add("over"); } });
  for (const ev of ["dragleave", "drop"]) drop.addEventListener(ev, () => drop.classList.remove("over"));
  drop.addEventListener("drop", (e) => { if (e.dataTransfer.files.length) { e.preventDefault(); upload([...e.dataTransfer.files]); } });

  // 右の柱を先に置く。キーボードでは「承認までの確認」に先に着き、そこから直す場所へ飛べる(写真が多いと、後ろにあると遠い)。
  return h("div", { class: "work" },
    h("aside", { class: "aside", id: "aside", "aria-label": "承認までの確認と版" }),
    h("div", { class: "work-main" },
      h("section", { class: "panel" }, h("h2", { text: "案件の情報" }),
        h("div", { class: "form" },
          field("site_name", "現場名", { wide: true, placeholder: "例: ○○ビル 空調設備 定期点検" }),
          field("client_name", "客先名", { placeholder: "例: ○○管理 御中" }),
          field("work_date", "作業日", { type: "date" }),
          field("worker", "担当者"),
          h("div"),
          field("summary", "作業の概要", { wide: true, multiline: true, max: lim.summary_max, placeholder: "何を、どこまで行ったか。次に必要なことがあれば、それも。" }))),
      h("section", { class: "panel", "data-field": "photos" },
        h("h2", null, "写真", h("span", { class: "count", id: "photo-count" }), h("span", { class: "grow" })),
        drop, h("div", { id: "rejects" }), h("div", { class: "photos", id: "photos" }))));
}

/* 保存: 打つたびに送らず、手が止まってから送る。項目ごとに最後の1回だけ。 */
function saveLater(key, fn) {
  clearTimeout(S.timers.get(key));
  setSaved("入力中…");
  S.timers.set(key, setTimeout(async () => {
    S.timers.delete(key); busy(+1);
    try { await fn(); } catch (e) { fail(e); } finally { busy(-1); }
  }, 500));
}
async function act(fn, { rebuild = true } = {}) {
  busy(+1);
  try { applyCase(await fn(), rebuild); } catch (e) { fail(e); if (e.status === 409) reload(); } finally { busy(-1); }
}
async function reload() { try { applyCase(await api("GET", `/api/cases/${S.c.id}`), true); } catch { /* 一覧へ戻る操作に任せる */ } }
/* サーバーから返った最新の内容を反映する。入力中の欄は作り直さない(打っている文字が飛ばないように)。 */
function applyCase(c, rebuildPhotos = false) {
  if (!c || !S.c || c.id !== S.c.id) return;
  S.c = c;
  refreshHead();
  if (S.tab !== "edit") return;
  if (rebuildPhotos) renderPhotos();
  refreshAside();
}

/* ---------- 写真 ---------- */
/* 手元の内容を先に書き換える。保存の返事を待つあいだに別の操作(並べ替えなど)で画面を作り直しても、古い値に戻らないように。 */
function setLocal(pid, patch) {
  S.c = { ...S.c, photos: S.c.photos.map((x) => (x.id === pid ? { ...x, ...patch } : x)) };
}
async function upload(files) {
  if (!files.length || !S.c) return;
  const drop = $("#drop"), id = S.c.id;
  const prog = h("div", { class: "bar" }, h("i")), label = h("strong");
  const keep = [...drop.children];
  drop.classList.add("busy"); drop.replaceChildren(label, prog);
  let done = 0; const rejects = [];
  // 数枚ずつ送る。1回の要求を小さくして、進み具合を見せる。
  for (let i = 0; i < files.length; i += 3) {
    label.textContent = `写真を追加しています… ${done} / ${files.length}`;
    const fd = new FormData();
    for (const f of files.slice(i, i + 3)) fd.append("files", f, f.name);
    try {
      const r = await api("POST", `/api/cases/${id}/photos`, fd);
      for (const x of r.results) if (!x.ok) rejects.push({ name: x.name, error: x.error });
      // 追加の途中で別の案件を開いていたら、画面の内容を前の案件で上書きしない
      if (S.c && S.c.id === id) S.c = r.case;
    } catch (e) {
      for (const f of files.slice(i, i + 3)) rejects.push({ name: f.name, error: e.message });
    }
    done = Math.min(files.length, i + 3);
    prog.firstChild.style.width = `${(done / files.length) * 100}%`;
  }
  drop.classList.remove("busy"); drop.replaceChildren(...keep);
  S.rejects = rejects;
  const ok = files.length - rejects.length;
  if (ok) toast(`写真を${ok}枚追加しました。`);
  applyCase(S.c, true);
}
function renderRejects() {
  const box = $("#rejects");
  if (!box) return;
  box.replaceChildren(S.rejects.length ? h("div", { class: "rejects", role: "alert" },
    h("h3", null, `追加できなかった写真が${S.rejects.length}枚あります`,
      h("button", { class: "icon-btn", type: "button", "aria-label": "この知らせを閉じる", onclick: () => { S.rejects = []; renderRejects(); } }, icon("close"))),
    h("ul", null, S.rejects.map((r) => h("li", null, h("b", { text: r.name || "(名前なし)" }), " — ", r.error)))) : "");
}
function renderPhotos() {
  const c = S.c, box = $("#photos");
  if (!box) return;
  $("#photo-count").textContent = c.photos.length ? `${c.photos.length}枚・${c.pages}ページ` : "";
  renderRejects();
  box.replaceChildren(...c.photos.map((p, i) => photoCard(p, i, c.photos.length)));
}
function photoCard(p, i, n) {
  const c = S.c, max = S.info.limits.caption_max;
  const cnt = h("span", { class: "cnt", text: `${p.caption.length} / ${max}` });
  const cap = h("textarea", { class: "cap", maxLength: max, value: p.caption, placeholder: "この写真の説明(何が写っていて、どうしたか)", "aria-label": `${i + 1}枚目の説明` });
  cap.addEventListener("input", () => {
    cnt.textContent = `${cap.value.length} / ${max}`;
    setLocal(p.id, { caption: cap.value });
    saveLater(`cap:${p.id}`, async () => { applyCase(await api("PATCH", `/api/cases/${c.id}/photos/${p.id}`, { caption: cap.value })); });
  });
  const cats = h("div", { class: "cats", role: "group", "aria-label": `${i + 1}枚目の区分` }, S.info.categories.map((cat) =>
    h("button", { type: "button", "data-cat": cat, "aria-pressed": String(p.category === cat), text: cat,
      onclick: (e) => {
        for (const b of e.currentTarget.parentNode.children) b.setAttribute("aria-pressed", String(b === e.currentTarget));
        setLocal(p.id, { category: cat });
        act(() => api("PATCH", `/api/cases/${c.id}/photos/${p.id}`, { category: cat }), { rebuild: false });
      } })));
  const move = (d) => { const ids = S.c.photos.map((x) => x.id); ids.splice(i + d, 0, ids.splice(i, 1)[0]); reorder(ids, p.id, d < 0 ? "前へ" : "後ろへ"); };
  const shot = h("div", { class: "shot", draggable: true, title: "つかんで並べ替え" },
    h("img", { src: `/api/cases/${c.id}/img/${p.file_id}?size=thumb`, alt: p.caption || `${i + 1}枚目の写真`, draggable: false, loading: "lazy" }),
    h("span", { class: "no", text: i + 1 }), h("span", { class: "grip" }, icon("grip")));
  const card = h("article", { class: "photo", "data-id": p.id, "data-file": p.file_id }, shot,
    h("div", { class: "pbody" }, cats, cap,
      h("div", { class: "pfoot" },
        h("button", { class: "icon-btn", type: "button", "aria-label": `${i + 1}枚目を前へ`, title: "前へ", disabled: i === 0, "data-move": "前へ", onclick: () => move(-1) }, icon("left")),
        h("button", { class: "icon-btn", type: "button", "aria-label": `${i + 1}枚目を後ろへ`, title: "後ろへ", disabled: i === n - 1, "data-move": "後ろへ", onclick: () => move(+1) }, icon("right")),
        h("button", { class: "icon-btn", type: "button", "aria-label": `${i + 1}枚目を右へ90度回す`, title: "右へ90度回す", onclick: () => act(() => api("POST", `/api/cases/${c.id}/photos/${p.id}/rotate`)) }, icon("rotate")),
        h("button", { class: "icon-btn del", type: "button", "aria-label": `${i + 1}枚目を外す`, title: "外す",
          onclick: async () => { if (await confirmBox("この写真を外しますか", "報告書から外します。承認済みの版には残ります。", "外す")) act(() => api("DELETE", `/api/cases/${c.id}/photos/${p.id}`)); } }, icon("trash")),
        cnt)));

  // つかんで並べ替え。落とす位置は、相手の札の左半分か右半分かで決める。
  shot.addEventListener("dragstart", (e) => { S.drag = p.id; e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", p.id); requestAnimationFrame(() => card.classList.add("dragging")); });
  shot.addEventListener("dragend", () => { S.drag = null; for (const el of document.querySelectorAll(".photo")) el.classList.remove("dragging", "before", "after"); });
  card.addEventListener("dragover", (e) => {
    if (!S.drag || S.drag === p.id) return;
    e.preventDefault();
    const r = card.getBoundingClientRect(), before = e.clientX < r.left + r.width / 2;
    card.classList.toggle("before", before); card.classList.toggle("after", !before);
  });
  card.addEventListener("dragleave", () => card.classList.remove("before", "after"));
  card.addEventListener("drop", (e) => {
    if (!S.drag || S.drag === p.id) return;
    e.preventDefault();
    const before = card.classList.contains("before");
    const ids = S.c.photos.map((x) => x.id).filter((x) => x !== S.drag);
    ids.splice(ids.indexOf(p.id) + (before ? 0 : 1), 0, S.drag);
    reorder(ids);
  });
  return card;
}
async function reorder(ids, focusId, focusMove) {
  // 先に画面を動かし、あとから保存の結果で確かめる
  const by = new Map(S.c.photos.map((p) => [p.id, p]));
  S.c = { ...S.c, photos: ids.map((id) => by.get(id)) };
  renderPhotos();
  if (focusId) {
    const card = $(`.photo[data-id="${focusId}"]`);
    const btn = card && ($(`[data-move="${focusMove}"]:not([disabled])`, card) || $("[data-move]:not([disabled])", card));
    if (btn) btn.focus();
  }
  await act(() => api("PUT", `/api/cases/${S.c.id}/order`, { ids }), { rebuild: false });
}

/* ---------- 右の柱: 承認までの確認・版 ---------- */
function refreshAside() {
  const c = S.c, box = $("#aside");
  if (!box) return;
  // 不備の印を付け直す
  for (const el of document.querySelectorAll(".missing")) el.classList.remove("missing");
  for (const it of c.issues) {
    const el = it.field.startsWith("photo:") ? $(`.photo[data-file="${it.field.slice(6)}"]`) : $(`.field[data-field="${it.field}"]`);
    if (el) el.classList.add("missing");
  }
  const st = c.status.state, ok = c.issues.length === 0;
  const jump = (it) => {
    if (it.field === "settings") return openSettings();
    const el = it.field.startsWith("photo:") ? $(`.photo[data-file="${it.field.slice(6)}"]`) : $(`[data-field="${it.field}"]`);
    if (!el) return;
    el.scrollIntoView({ block: "center", behavior: "smooth" });
    el.classList.remove("flash"); void el.offsetWidth; el.classList.add("flash");
    const input = $("input, textarea", el); if (input) input.focus({ preventScroll: true });
  };
  const check = h("section", { class: "panel" },
    h("h2", null, "承認までの確認", !ok && h("span", { class: "count", text: `あと${c.issues.length}件` })),
    ok ? h("div", { class: "ready" }, icon("check"), h("span", { text: st === "approved" ? "この内容は承認済みです。" : "必要なことはそろっています。仕上がりを見て、承認してください。" }))
       : h("ul", { class: "todo" }, c.issues.map((it) => h("li", null, h("button", { type: "button", text: it.message, onclick: () => jump(it) })))),
    h("button", { class: "btn primary block", type: "button", disabled: !ok || st === "approved", onclick: openApprove }, icon("check"),
      st === "approved" ? "承認済み" : st === "changed" ? `第${c.status.version_no + 1}版として承認する` : "承認する"),
    h("p", { class: "why", text: st === "approved" ? "内容を直すと、次の版の下書きになります。この版は残ります。" : ok ? "承認すると、PDF と写真台帳が版として固定されます。" : "上の項目を押すと、直す場所へ移ります。" }),
    h("a", { class: "btn block", href: `#/case/${c.id}/preview` }, icon("file"), "仕上がりを見る"));
  check.lastChild.style.marginTop = "10px";

  const layout = h("section", { class: "panel" },
    h("div", { class: "layout-row" }, h("div", null, h("strong", { text: "1ページの写真" }), h("br"), h("small", { text: c.photos.length ? `いまは${c.pages}ページ` : "写真を入れると決まります" })),
      h("div", { class: "seg", role: "group", "aria-label": "1ページの写真の数" }, S.info.per_page_choices.map((n) =>
        h("button", { type: "button", "aria-pressed": String(c.per_page === n), text: `${n}枚`, onclick: () => act(() => api("PATCH", `/api/cases/${c.id}`, { per_page: n }), { rebuild: false }) })))));

  const versions = h("section", { class: "panel" }, h("h2", { text: "承認した版" }),
    c.versions.length ? h("ul", { class: "ver" }, c.versions.map((v) => h("li", null,
      h("div", { class: "vt" }, `第${v.version_no}版`, h("small", { text: fmtStamp(v.approved_at) })),
      h("div", { class: "vm", text: `承認 ${v.approver}・写真 ${v.photo_count}枚` }),
      h("div", { class: "va" },
        h("a", { class: "btn small", href: `/api/cases/${c.id}/versions/${v.version_no}/report.pdf`, download: "" }, icon("download"), "PDF"),
        h("a", { class: "btn small", href: `/api/cases/${c.id}/versions/${v.version_no}/ledger.csv`, download: "" }, icon("table"), "写真台帳"),
        h("a", { class: "btn small ghost", href: `/api/cases/${c.id}/versions/${v.version_no}/report.pdf?inline=1`, target: "_blank", rel: "noopener", "aria-label": `第${v.version_no}版を別の画面で開く` }, icon("external"))))))
      : h("p", { class: "none", text: "まだありません。承認すると、ここから PDF と写真台帳を取り出せます。" }));

  box.replaceChildren(check, layout, versions);
  if (c.versions.length === 0) box.append(h("div", { class: "del-case" }, h("button", { type: "button", text: "この案件を削除する", onclick: async () => {
      if (!(await confirmBox("この案件を削除しますか", "入れた写真と内容が消えます。元に戻せません。", "削除する"))) return;
      try { await api("DELETE", `/api/cases/${c.id}`); toast("案件を削除しました。"); location.hash = "#/"; } catch (e) { fail(e); }
    } })));
}

/* ---------- 仕上がり ---------- */
function previewView() {
  const c = S.c, approved = c.status.state === "approved", no = c.status.version_no;
  const src = approved ? `/api/cases/${c.id}/versions/${no}/report.pdf?inline=1` : `/api/cases/${c.id}/draft.pdf?t=${Date.now()}`;
  return h("div", { class: "preview" },
    h("div", { class: "pv-bar" },
      h("span", { class: "what", text: approved ? `第${no}版(承認済み)` : "下書き" }),
      h("span", { class: "note", text: approved ? "固定された版です。何度取り出しても同じファイルです。" : `${c.pages}ページ。「下書き」の印は、承認すると消えます。` }),
      h("span", { class: "grow" }),
      h("a", { class: "btn small", href: src, target: "_blank", rel: "noopener" }, icon("external"), "別の画面で開く"),
      approved && h("a", { class: "btn small", href: `/api/cases/${c.id}/versions/${no}/report.pdf`, download: "" }, icon("download"), "PDF"),
      approved && h("a", { class: "btn small", href: `/api/cases/${c.id}/versions/${no}/ledger.csv`, download: "" }, icon("table"), "写真台帳"),
      !approved && h("button", { class: "btn primary small", type: "button", disabled: c.issues.length > 0, title: c.issues.length ? `あと${c.issues.length}件、直すところがあります` : null, onclick: openApprove }, icon("check"), "承認する")),
    // 表示の指定(#以降)は、ブラウザ内蔵の PDF 表示への頼みごと。脇のページ一覧は閉じておく。
    h("iframe", { class: "pv-frame", src: src + "#navpanes=0", title: "報告書の仕上がり" }));
}

/* ---------- 承認・設定 ---------- */
function openApprove() {
  const c = S.c, d = $("#dlg-approve");
  $("#approve-facts").replaceChildren(
    h("dt", { text: "現場" }), h("dd", { text: c.site_name }), h("dt", { text: "客先" }), h("dd", { text: c.client_name }),
    h("dt", { text: "内容" }), h("dd", { text: `写真 ${c.photos.length}枚・${c.pages}ページ` }), h("dt", { text: "版" }), h("dd", { text: `第${c.status.version_no + 1}版になります` }));
  d.querySelector("[name=approver]").value = localStorage.getItem("approver") || "";
  d.showModal();
}
$("#form-approve").addEventListener("submit", async (e) => {
  e.preventDefault();
  const name = e.target.approver.value.trim();
  if (!name) return;
  try {
    // 手が止まるのを待っている保存が残っていれば、先に済ませる(打ったばかりの文字を版に入れるため)
    await flush();
    const r = await api("POST", `/api/cases/${S.c.id}/approve`, { approver: name });
    localStorage.setItem("approver", name);
    $("#dlg-approve").close();
    S.c = r.case;
    toast(`第${r.version_no}版として承認しました。`);
    if (S.tab === "preview") renderCase(); else location.hash = `#/case/${S.c.id}/preview`;
  } catch (err) { $("#dlg-approve").close(); fail(err); reload(); }
});
function flush() { return new Promise((resolve) => { const tick = () => (S.timers.size || S.pending > 0 ? setTimeout(tick, 120) : resolve()); tick(); }); }

async function openSettings() {
  const d = $("#dlg-settings");
  try { const s = await api("GET", "/api/settings"); d.querySelector("[name=company]").value = s.company; d.querySelector("[name=contact]").value = s.contact; d.showModal(); }
  catch (e) { fail(e); }
}
$("#open-settings").addEventListener("click", openSettings);
$("#form-settings").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("PUT", "/api/settings", { company: e.target.company.value, contact: e.target.contact.value });
    $("#dlg-settings").close(); toast("発行者の設定を保存しました。");
    if (S.c) reload();
  } catch (err) { fail(err); }
});
for (const b of document.querySelectorAll("[data-close]")) b.addEventListener("click", () => b.closest("dialog").close());
// 写真を画面の外れに落としても、ブラウザがその写真を開いてしまわないようにする
for (const ev of ["dragover", "drop"]) window.addEventListener(ev, (e) => { if ([...(e.dataTransfer?.types || [])].includes("Files") && !e.target.closest?.("#drop")) e.preventDefault(); });
window.addEventListener("beforeunload", (e) => { if (S.timers.size || S.pending > 0) e.preventDefault(); });

(async function start() {
  main.replaceChildren(h("p", { class: "loading", text: "読み込んでいます…" }));
  try { S.info = await api("GET", "/api/info"); route(); }
  catch (e) { main.replaceChildren(h("p", { class: "loading", text: e.message })); }
})();
