"use strict";

const SUBJECTS = [
  "fantasy", "science_fiction", "mystery", "romance", "historical_fiction", "thriller",
  "biography", "history", "philosophy", "psychology", "science", "business", "poetry", "classics",
];
const STATUS_LABELS = {
  want_to_read: "Want to read",
  reading: "Reading",
  read: "Read",
  dropped: "Dropped",
};

const $ = (sel) => document.querySelector(sel);
const state = {
  source: localStorage.getItem("source") || null,
  mode: { type: "trending", value: "daily" },
  page: 1,
  saved: new Map(),          // "source|source_id" -> library id
  libStatus: "",
  current: null,             // book shown in the dialog
};

// ---------------------------------------------------------------- helpers --

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: opts.body ? { "Content-Type": "application/json" } : {},
    ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (res.status === 204) return null;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : `Request failed (${res.status})`);
  return data;
}

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => t.classList.remove("show"), 2200);
}

const key = (b) => `${b.source}|${b.source_id}`;
const label = (s) => s.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
const safeImg = (url) => (url && url.startsWith("https://") ? url : "");
const when = (iso) => new Date(iso).toLocaleString();

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  Object.assign(node, props);
  for (const c of children) node.append(c);
  return node;
}

// ------------------------------------------------------------------ cards --

function card(book, { inLibrary = false } = {}) {
  const node = $("#card-tpl").content.firstElementChild.cloneNode(true);
  const img = node.querySelector("img");
  const src = safeImg(book.cover_url);
  if (src) img.src = src; else img.removeAttribute("src");
  node.querySelector(".title").textContent = book.title;
  node.querySelector(".authors").textContent =
    [book.authors.join(", "), book.year].filter(Boolean).join(" · ");
  node.querySelector(".blurb").textContent = book.description || "No introduction available.";

  const badge = node.querySelector(".badge");
  const btn = node.querySelector(".add");
  if (inLibrary) {
    badge.textContent = STATUS_LABELS[book.status] + (book.note_count ? ` · ${book.note_count} note${book.note_count > 1 ? "s" : ""}` : "");
    btn.remove();
  } else {
    const savedId = state.saved.get(key(book));
    if (savedId) markSaved(btn);
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      if (state.saved.get(key(book))) return openLibraryBook(state.saved.get(key(book)));
      btn.disabled = true;
      try {
        await addToLibrary(book);
        markSaved(btn);
      } catch (err) {
        toast(err.message);
      } finally {
        btn.disabled = false;
      }
    });
  }

  const open = () => (inLibrary ? openLibraryBook(book.id) : openRemoteBook(book));
  node.addEventListener("click", open);
  node.addEventListener("keydown", (e) => { if (e.key === "Enter") open(); });
  return node;
}

function markSaved(btn) {
  btn.textContent = "✓ In library";
  btn.classList.add("saved");
}

async function addToLibrary(book) {
  const { book: saved, created } = await api("/api/library", {
    method: "POST",
    body: {
      source: book.source, source_id: book.source_id, title: book.title, authors: book.authors,
      year: book.year, cover_url: book.cover_url, description: book.description,
      subjects: book.subjects, link: book.link,
    },
  });
  state.saved.set(key(saved), saved.id);
  updateLibCount();
  toast(created ? `Added “${saved.title}” to your library` : "Already in your library");
  return saved;
}

// --------------------------------------------------------------- discover --

async function loadResults() {
  const { type, value } = state.mode;
  const src = encodeURIComponent(state.source);
  let url, title;
  if (type === "search") {
    url = `/api/search?q=${encodeURIComponent(value)}&page=${state.page}&source=${src}`;
    title = `Results for “${value}”`;
  } else if (type === "subject") {
    url = `/api/subjects/${encodeURIComponent(value)}?page=${state.page}&source=${src}`;
    title = label(value);
  } else {
    url = `/api/trending?period=${value}&page=${state.page}&source=${src}`;
    title = state.source === "googlebooks" ? "Popular fiction" : "Trending today";
  }
  $("#results-title").textContent = title;
  $("#results-status").textContent = "Loading books…";
  $("#results").replaceChildren();
  $("#prev").hidden = $("#next").hidden = true;
  $("#page-label").textContent = "";

  try {
    const data = await api(url);
    $("#results").replaceChildren(...data.books.map((b) => card(b)));
    $("#results-status").textContent = data.books.length
      ? (data.total ? `${data.total.toLocaleString()} books found` : "")
      : "No books found. Try another search.";
    $("#prev").hidden = state.page <= 1;
    $("#next").hidden = !data.has_more;
    $("#page-label").textContent = data.books.length ? `Page ${state.page}` : "";
  } catch (err) {
    $("#results-status").textContent = `Couldn't load books: ${err.message}`;
  }
}

function setMode(type, value) {
  state.mode = { type, value };
  state.page = 1;
  document.querySelectorAll("#subject-chips .chip").forEach((c) =>
    c.classList.toggle("active", type === "subject" ? c.dataset.value === value : c.dataset.value === "__trending" && type === "trending"));
  loadResults();
}

function buildDiscover() {
  const chips = $("#subject-chips");
  const trend = el("button", { className: "chip active", textContent: "🔥 Trending", type: "button" });
  trend.dataset.value = "__trending";
  trend.onclick = () => setMode("trending", "daily");
  chips.append(trend);
  for (const s of SUBJECTS) {
    const c = el("button", { className: "chip", textContent: label(s), type: "button" });
    c.dataset.value = s;
    c.onclick = () => setMode("subject", s);
    chips.append(c);
  }

  $("#search-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const q = $("#search-q").value.trim();
    if (q) setMode("search", q);
  });
  $("#source").addEventListener("change", (e) => {
    state.source = e.target.value;
    localStorage.setItem("source", state.source);
    state.page = 1;
    loadResults();
  });
  $("#prev").onclick = () => { state.page--; loadResults(); scrollTo(0, 0); };
  $("#next").onclick = () => { state.page++; loadResults(); scrollTo(0, 0); };
}

// ---------------------------------------------------------------- library --

async function loadLibrary() {
  const params = new URLSearchParams();
  if (state.libStatus) params.set("status", state.libStatus);
  const q = $("#lib-q").value.trim();
  if (q) params.set("q", q);
  $("#lib-status").textContent = "Loading…";
  try {
    const { books } = await api(`/api/library?${params}`);
    $("#library").replaceChildren(...books.map((b) => card(b, { inLibrary: true })));
    $("#lib-status").textContent = books.length ? "" :
      (q || state.libStatus ? "Nothing matches that filter." : "Your library is empty. Add books from Discover.");
  } catch (err) {
    $("#lib-status").textContent = err.message;
  }
}

async function refreshSaved() {
  const { books } = await api("/api/library");
  state.saved = new Map(books.map((b) => [key(b), b.id]));
  updateLibCount();
}

function updateLibCount() {
  $("#lib-count").textContent = state.saved.size || "";
}

function buildLibrary() {
  const chips = $("#status-chips");
  for (const [value, text] of [["", "All"], ...Object.entries(STATUS_LABELS)]) {
    const c = el("button", { className: "chip" + (value === "" ? " active" : ""), textContent: text, type: "button" });
    c.onclick = () => {
      state.libStatus = value;
      chips.querySelectorAll(".chip").forEach((x) => x.classList.toggle("active", x === c));
      loadLibrary();
    };
    chips.append(c);
  }
  let t;
  $("#lib-q").addEventListener("input", () => { clearTimeout(t); t = setTimeout(loadLibrary, 250); });
}

// ----------------------------------------------------------------- dialog --

function fillDialog(book) {
  state.current = book;
  const img = $("#d-cover");
  const cover = safeImg(book.cover_url);
  if (cover) img.src = cover; else img.removeAttribute("src");
  $("#d-title").textContent = book.title;
  $("#d-authors").textContent = book.authors.join(", ") || "Unknown author";
  const srcName = book.source === "googlebooks" ? "Google Books" : "Open Library";
  $("#d-meta").textContent = [book.year && `First published ${book.year}`, `From ${srcName}`].filter(Boolean).join(" · ");
  $("#d-desc").textContent = book.description || "No introduction available for this book.";
  $("#d-subjects").replaceChildren(...(book.subjects || []).slice(0, 8).map((s) => el("span", { textContent: s })));
  const link = $("#d-link");
  link.hidden = !(book.link && book.link.startsWith("https://"));
  if (!link.hidden) link.href = book.link;
  link.textContent = `View on ${srcName} ↗`;
}

function renderActions(book, inLibrary) {
  const box = $("#d-actions");
  box.replaceChildren();
  if (!inLibrary) {
    const add = el("button", { textContent: "+ Add to library", type: "button" });
    add.onclick = async () => {
      add.disabled = true;
      try {
        const saved = await addToLibrary(book);
        openLibraryBook(saved.id);
        if (!$("#view-discover").hidden) loadResults();
      } catch (err) { toast(err.message); add.disabled = false; }
    };
    box.append(add);
    return;
  }

  const select = el("select", { title: "Reading status" });
  for (const [v, t] of Object.entries(STATUS_LABELS)) select.append(el("option", { value: v, textContent: t, selected: v === book.status }));
  select.onchange = () => patchBook(book.id, { status: select.value });

  const stars = el("span", { className: "stars", title: "Your rating" });
  for (let i = 1; i <= 5; i++) {
    const s = el("button", { type: "button", textContent: i <= (book.rating || 0) ? "★" : "☆", title: `${i} star${i > 1 ? "s" : ""}` });
    s.onclick = async () => {
      const updated = await patchBook(book.id, { rating: book.rating === i ? 0 : i });
      if (updated) renderActions(updated, true);
    };
    stars.append(s);
  }

  const remove = el("button", { className: "ghost", textContent: "Remove", type: "button" });
  remove.onclick = async () => {
    if (!confirm(`Remove “${book.title}” and its notes from your library?`)) return;
    await api(`/api/library/${book.id}`, { method: "DELETE" });
    state.saved.delete(key(book));
    updateLibCount();
    $("#detail").close();
    toast("Removed from your library");
    refreshCurrentView();
  };
  box.append(select, stars, remove);
}

async function patchBook(id, body) {
  try {
    const updated = await api(`/api/library/${id}`, { method: "PATCH", body });
    state.current = updated;
    toast("Saved");
    return updated;
  } catch (err) { toast(err.message); }
}

function renderNotes(book) {
  $("#d-notes-wrap").hidden = false;
  const list = $("#d-notes");
  list.replaceChildren(...book.notes.map((n) => noteItem(n)));
}

function noteItem(note) {
  const body = el("p", { className: "note-body", textContent: note.body });
  const meta = el("div", { className: "note-meta small muted" });
  const stamp = el("span", { textContent: when(note.created_at) + (note.updated_at !== note.created_at ? " (edited)" : "") });
  const edit = el("button", { type: "button", textContent: "Edit" });
  const del = el("button", { type: "button", textContent: "Delete" });
  const li = el("li", {}, body, meta);
  meta.append(stamp, el("span", {}, edit, del));

  edit.onclick = () => {
    const ta = el("textarea", { rows: 3, value: note.body });
    const save = el("button", { type: "button", textContent: "Save", className: "small-btn" });
    const cancel = el("button", { type: "button", textContent: "Cancel", className: "small-btn ghost" });
    li.replaceChildren(ta, el("div", { className: "actions" }, save, cancel));
    ta.focus();
    cancel.onclick = () => li.replaceWith(noteItem(note));
    save.onclick = async () => {
      if (!ta.value.trim()) return;
      try {
        const updated = await api(`/api/notes/${note.id}`, { method: "PUT", body: { body: ta.value } });
        li.replaceWith(noteItem(updated));
      } catch (err) { toast(err.message); }
    };
  };
  del.onclick = async () => {
    if (!confirm("Delete this note?")) return;
    await api(`/api/notes/${note.id}`, { method: "DELETE" });
    li.remove();
  };
  return li;
}

async function openRemoteBook(book) {
  const savedId = state.saved.get(key(book));
  if (savedId) return openLibraryBook(savedId);
  fillDialog(book);
  renderActions(book, false);
  $("#d-notes-wrap").hidden = true;
  $("#detail").showModal();
  // Fetch the full record for a longer introduction when the list had none.
  try {
    const full = await api(`/api/book?source=${encodeURIComponent(book.source)}&id=${encodeURIComponent(book.source_id)}`);
    if (state.current && key(state.current) === key(book)) {
      const merged = { ...book, ...full, authors: full.authors.length ? full.authors : book.authors,
        description: full.description || book.description, cover_url: full.cover_url || book.cover_url };
      fillDialog(merged);
      renderActions(merged, false);
    }
  } catch { /* keep what we have */ }
}

async function openLibraryBook(id) {
  try {
    const book = await api(`/api/library/${id}`);
    fillDialog(book);
    renderActions(book, true);
    renderNotes(book);
    if (!$("#detail").open) $("#detail").showModal();
  } catch (err) { toast(err.message); }
}

function buildDialog() {
  const dlg = $("#detail");
  $("#detail-close").onclick = () => dlg.close();
  dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });
  dlg.addEventListener("close", () => {
    state.current = null;
    if (!$("#view-library").hidden) loadLibrary();
  });
  $("#note-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const ta = $("#note-body");
    const text = ta.value.trim();
    if (!text || !state.current?.id) return;
    try {
      const note = await api(`/api/library/${state.current.id}/notes`, { method: "POST", body: { body: text } });
      ta.value = "";
      $("#d-notes").prepend(noteItem(note));
    } catch (err) { toast(err.message); }
  });
}

// ----------------------------------------------------------------- router --

function refreshCurrentView() {
  if (!$("#view-library").hidden) loadLibrary();
  else loadResults();
}

function route() {
  const tab = location.hash.startsWith("#/library") ? "library" : "discover";
  $("#view-discover").hidden = tab !== "discover";
  $("#view-library").hidden = tab !== "library";
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("active", a.dataset.tab === tab));
  if (tab === "library") loadLibrary();
}

async function init() {
  buildDiscover();
  buildLibrary();
  buildDialog();
  try {
    const cfg = await api("/api/config");
    if (!cfg.sources.includes(state.source)) state.source = cfg.default_source;
    $("#source").replaceChildren(...cfg.sources.map((s) =>
      el("option", { value: s, textContent: s === "googlebooks" ? "Google Books" : "Open Library", selected: s === state.source })));
  } catch {
    state.source = state.source || "openlibrary";
  }
  await refreshSaved().catch(() => {});
  window.addEventListener("hashchange", route);
  route();
  loadResults();
}

init();
