const $ = (id) => document.getElementById(id);
const UNSURE = 0.45; // recognition probability below which a word is offered for checking

let options;
let lecture = null; // the one open in the editor
let filter = "all";
let playing = null;
const rows = new Map(); // caption number -> its elements

async function api(path, method = "GET", body) {
  const response = await fetch(`/api/${path}`, {
    method, headers: body === undefined ? {} : { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    const detail = (await response.json().catch(() => ({}))).detail;
    throw new Error(typeof detail === "string" ? detail : detail?.[0]?.msg.replace("Value error, ", "") ?? "Something went wrong. Please try again.");
  }
  return response.json();
}

function element(tag, properties = {}, ...children) {
  const node = Object.assign(document.createElement(tag), properties);
  node.append(...children);
  return node;
}

const languageName = (code) => options.languages[code]?.name ?? options.sources[code] ?? code;
const isRtl = (code) => code === "ar" || Boolean(options.languages[code]?.rtl);
const clock = (seconds) => {
  const [h, m, s] = [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, Math.floor(seconds) % 60];
  return `${h ? `${h}:${String(m).padStart(2, "0")}` : m}:${String(s).padStart(2, "0")}`;
};
const parseClock = (text) => (text.trim() ? text.trim().split(":").reduce((total, part) => total * 60 + Number(part), 0) : null);

function describe(item) {
  const [step, code] = item.step.split(":");
  const doing = step === "translating" ? `Translating into ${languageName(code)}` : step === "making the video" ? `Making the ${languageName(code)} video` : step;
  return {
    uploading: "Adding the file", waiting: "Waiting for its turn", stopped: "Stopped", failed: item.error,
    working: `${doing.charAt(0).toUpperCase()}${doing.slice(1) || "Starting"}${item.progress ? ` · ${Math.round(item.progress * 100)}%` : ""}`,
    ready: `${item.captions} captions, ${item.reviewed} checked · ${item.languages.map(languageName).join(", ") || "transcript only"}${item.heard_by ? ` · Transcribed by ${item.heard_by}` : ""}`,
  }[item.status];
}

// ---------- Home ----------

function renderList(items) {
  if (!items.length) {
    $("lectures").replaceChildren(element("li", { className: "muted", textContent: "Lectures you add appear here." }));
    return;
  }
  $("lectures").replaceChildren(...items.map((item) => {
    const title = item.title || "New lecture";
    const act = (label, run) => element("button", { type: "button", className: "quiet", textContent: label, ariaLabel: `${label}: ${title}`, onclick: () => run().then(refresh, (error) => alert(error.message)) });
    const actions = element("div", { className: "actions" });
    if (["working", "waiting"].includes(item.status)) actions.append(act("Stop", () => api(`lectures/${item.id}/stop`, "POST")));
    if (["stopped", "failed"].includes(item.status)) actions.append(act("Continue", () => api(`lectures/${item.id}/continue`, "POST")));
    actions.append(act("Delete", async () => {
      if (confirm(`Delete “${title}” with its video, transcript and translations? This cannot be undone.`)) await api(`lectures/${item.id}`, "DELETE");
    }));
    const name = item.captions ? element("a", { href: `#${item.id}`, dir: "auto", textContent: title }) : element("strong", { dir: "auto", textContent: title });
    const row = element("li", {}, name, element("span", { className: `state ${item.status}`, textContent: describe(item) }), actions);
    if (item.status === "working") row.append(element("progress", { max: 1, value: item.progress, ariaLabel: "Progress" }));
    return row;
  }));
}

function chooseFile(file) {
  $("drop-text").textContent = file ? file.name : "";
  if (!file) $("drop-text").append(element("strong", { textContent: "Choose a video or audio file" }), " or drop it here");
}

$("file").onchange = () => chooseFile($("file").files[0]);
for (const type of ["dragover", "dragleave", "drop"]) {
  $("drop").addEventListener(type, (event) => {
    event.preventDefault();
    $("drop").classList.toggle("over", type === "dragover");
    if (type === "drop" && event.dataTransfer.files.length) {
      $("file").files = event.dataTransfer.files;
      chooseFile($("file").files[0]);
    }
  });
}

$("new").onsubmit = async (event) => {
  event.preventDefault();
  const file = $("file").files[0];
  const languages = [...document.querySelectorAll("#languages input:checked")].map((box) => box.value);
  $("new-error").textContent = "";
  if (!file && !$("url").value) {
    $("new-error").textContent = "Choose a file or paste a link first.";
    return;
  }
  localStorage.setItem("languages", JSON.stringify(languages));
  localStorage.setItem("engine", $("engine").value);
  try {
    const added = await api("lectures", "POST", {
      title: $("title").value, lecturer: $("lecturer").value, url: file ? "" : $("url").value.trim(), source: $("source").value, languages,
      terms: $("terms").disabled ? "" : $("terms").value, speakers: $("speakers").checked, engine: $("engine").value, start: parseClock($("start").value), end: parseClock($("end").value),
    });
    for (const id of ["file", "url", "title", "lecturer", "start", "end"]) $(id).value = "";
    chooseFile(null);
    refresh();
    if (file) {
      const response = await fetch(`/api/lectures/${added.id}/file?name=${encodeURIComponent(file.name)}`, { method: "PUT", body: file });
      if (!response.ok) throw new Error("The file could not be added.");
    }
  } catch (error) {
    $("new-error").textContent = error.message;
  }
  refresh();
};

// ---------- Editor ----------

const quotation = (segment) => (segment.ref && segment.ref.state !== "rejected" ? segment.ref : null);
const unsureWords = (segment) => (segment.text === segment.heard ? segment.words.filter((word) => word.p < UNSURE) : []);
const needsLook = (segment) => !segment.reviewed && Boolean(
  segment.ref?.state === "suggested" || unsureWords(segment).length || segment.translations[$("language").value]?.check);

async function change(segment, request) {
  try {
    Object.assign(segment, await request);
    draw(segment);
    renderCounts();
    renderSubtitles();
  } catch (error) {
    alert(error.message);
  }
}
let saved = Promise.resolve(); // one after the other, so that an earlier answer never overwrites a later one
function patch(segment, body) {
  const path = `lectures/${lecture.id}/segments/${segment.id}`;
  saved = saved.then(() => change(segment, api(path, "PATCH", body)));
}

function play(at, until) {
  $("video").currentTime = at;
  $("video").play();
  playing = until ?? null;
}

function createRow(segment) {
  const node = $("segment").content.cloneNode(true).firstElementChild;
  const row = { node, source: node.querySelector(".source"), target: node.querySelector(".target"), notes: node.querySelector(".notes"), done: node.querySelector(".done input") };
  const current = () => lecture.segments[segment.id];
  node.querySelector(".time").onclick = () => play(current().start);
  row.source.onchange = () => patch(current(), { text: row.source.value });
  row.target.onchange = () => patch(current(), { translations: { [$("language").value]: row.target.value } });
  row.done.onchange = () => patch(current(), { reviewed: row.done.checked });
  node.onkeydown = (event) => {
    if (event.key !== "Enter" || !event.ctrlKey) return;
    event.preventDefault();
    const field = event.target.classList.contains("target") ? ".target" : ".source";
    let next = node.nextElementSibling;
    while (next?.hidden) next = next.nextElementSibling;
    event.target.blur(); // saves the text
    patch(current(), { reviewed: true });
    if (next) {
      next.querySelector(field).focus();
      play(lecture.segments[Number(next.dataset.id)].start, lecture.segments[Number(next.dataset.id)].end);
    }
  };
  node.dataset.id = segment.id;
  rows.set(segment.id, row);
  return node;
}

function setText(field, text, language) {
  if (document.activeElement === field) return; // never replace what someone is typing
  field.lang = language;
  field.dir = isRtl(language) ? "rtl" : "ltr";
  if (field.value !== text) field.value = text;
}

function draw(segment) {
  const { node, source, target, notes, done } = rows.get(segment.id);
  const language = $("language").value;
  const translation = segment.translations[language];
  const reference = quotation(segment);
  node.querySelector(".time").textContent = clock(segment.start);
  node.querySelector(".who").textContent = segment.speaker !== lecture.segments[segment.id - 1]?.speaker ? segment.speaker ?? "" : "";
  setText(source, segment.text, lecture.source);
  target.hidden = !language;
  target.placeholder = lecture.status === "working" || lecture.status === "waiting" ? "Not translated yet" : "No translation";
  setText(target, translation?.text ?? "", language || "en");
  done.checked = segment.reviewed;
  node.classList.toggle("checked", segment.reviewed);
  node.classList.toggle("quran", reference?.kind === "quran" && reference.state === "applied");
  node.hidden = filter === "check" && !needsLook(segment) && !node.contains(document.activeElement);

  const button = (label, title, run) => element("button", { type: "button", textContent: label, title, onclick: (event) => { event.target.disabled = true; run(); } });
  const decide = (action) => () => change(segment, api(`lectures/${lecture.id}/segments/${segment.id}/quotation/${action}`, "POST"));
  const items = [];
  if (reference) {
    const name = `${reference.kind === "quran" ? "Quran " : ""}${reference.reference}`;
    if (reference.state === "applied") {
      items.push(element("span", { className: `tag ${reference.kind}`, textContent: name }), button("Not a quotation", "Go back to the words that were heard", decide("reject")));
    } else {
      items.push(element("span", { className: `tag ${reference.kind}`, textContent: `${name}?`, title: reference.arabic }),
        button("Yes", `Use this source: ${reference.arabic}`, decide("accept")), button("No", "This is ordinary speech", decide("reject")));
    }
  }
  const unsure = segment.reviewed ? [] : unsureWords(segment);
  if (unsure.length) {
    items.push(element("span", { textContent: "Listen again:" }), ...unsure.slice(0, 8).map((word) =>
      element("button", { type: "button", className: "word", lang: lecture.source, textContent: word.w, title: "Play this word", onclick: () => play(Math.max(0, word.s - 0.8), word.e + 0.6) })));
  }
  if (translation?.check) items.push(element("span", { className: "flag", textContent: translation.check }));
  if (translation && translation.by !== "you") items.push(element("span", { textContent: translation.by }));
  if (["Hy-MT2", "DeepL", "you"].includes(translation?.by)) { // not on reviewed Quran and hadith translations
    items.push(button("Translate again", "Translate this caption again", () => change(segment, api(`lectures/${lecture.id}/segments/${segment.id}/translate`, "POST"))));
  }
  notes.replaceChildren(...items);
}

function renderCounts() {
  $("count-all").textContent = lecture.segments.length;
  $("count-check").textContent = lecture.segments.filter(needsLook).length;
  $("lecture-state").textContent = describe({ ...lecture, reviewed: lecture.segments.filter((segment) => segment.reviewed).length });
}

// The player shows the very subtitles that will be downloaded.
let shownText = null;
function renderSubtitles() {
  const language = $("language").value || lecture.source;
  const text = JSON.stringify([lecture.id, language, lecture.segments.map((segment) => [segment.text, segment.translations[language]?.text, quotation(segment)])]);
  if (text === shownText) return;
  shownText = text;
  $("subtitles").srclang = language;
  $("subtitles").src = `/api/lectures/${lecture.id}/export/vtt?language=${language}&at=${Date.now()}`;
  $("subtitles").track.mode = "showing";
}

function renderDownloads() {
  const language = $("language").value || lecture.source;
  const link = (kind, label) => element("a", { href: `/api/lectures/${lecture.id}/export/${kind}?language=${language}`, download: "", textContent: label });
  const busy = lecture.video_languages.includes(language);
  const items = [element("span", { className: "muted", textContent: `Download in ${languageName(language)}:` }), link("srt", "Subtitles (SRT)"), link("vtt", "Subtitles (VTT)"), link("html", "Transcript")];
  if (lecture.videos.includes(language) && !busy) items.push(link("mp4", "Subtitled video"));
  if (!lecture.audio) {
    items.push(element("button", {
      type: "button", disabled: busy, textContent: busy ? "Making the video…" : lecture.videos.includes(language) ? "Make the video again" : "Make subtitled video",
      onclick: () => api(`lectures/${lecture.id}/videos`, "POST", { language }).then(refresh, (error) => alert(error.message)),
    }));
  }
  $("downloads").replaceChildren(...items);
}

function renderEditor(fresh) {
  document.title = `${lecture.title} · Bayān Studio`;
  $("lecture-title").textContent = lecture.title;
  $("lecture-title").dir = "auto";
  const chosen = lecture.languages.includes($("language").value) && !fresh ? $("language").value : lecture.languages[0] ?? "";
  $("language").replaceChildren(...(lecture.languages.length ? lecture.languages : [""]).map((code) => element("option", { value: code, textContent: code ? languageName(code) : "None yet" })));
  $("language").value = chosen;
  $("add-language").replaceChildren(element("option", { value: "", textContent: "another language…" }),
    ...Object.entries(options.languages).filter(([code]) => !lecture.languages.includes(code) && code !== lecture.source).map(([code, item]) => element("option", { value: code, textContent: item.name })));
  if (fresh || rows.size !== lecture.segments.length) {
    rows.clear();
    $("segments").replaceChildren(...lecture.segments.map(createRow));
  }
  redraw();
}

function redraw() {
  lecture.segments.forEach(draw);
  renderCounts();
  renderSubtitles();
  renderDownloads();
}

$("language").onchange = redraw;
$("add-language").onchange = () => {
  if ($("add-language").value) api(`lectures/${lecture.id}/languages`, "POST", { language: $("add-language").value }).then(refresh, (error) => alert(error.message));
};
for (const button of document.querySelectorAll("[data-filter]")) {
  button.onclick = () => {
    filter = button.dataset.filter;
    document.querySelectorAll("[data-filter]").forEach((other) => other.setAttribute("aria-pressed", other === button));
    lecture.segments.forEach(draw);
  };
}

let shown = null;
$("video").ontimeupdate = () => {
  const now = $("video").currentTime;
  if (playing !== null && now >= playing) {
    $("video").pause();
    playing = null;
  }
  const segment = lecture?.segments.find((item) => now >= item.start && now < item.end) ?? null;
  if (segment?.id === shown) return;
  rows.get(shown)?.node.classList.remove("now");
  shown = segment?.id ?? null;
  const row = rows.get(shown)?.node;
  row?.classList.add("now");
  if (row && !$("segments").contains(document.activeElement) && !$("video").paused) row.scrollIntoView({ block: "center", behavior: "smooth" });
};

// ---------- Settings, pages and updates ----------

const services = ["speechmatics", "deepl"];

// What the chosen way of listening can do.
function renderEngine() {
  const online = $("engine").querySelector("[value=speechmatics]");
  online.disabled = !options.speechmatics;
  online.textContent = `Speechmatics (online${options.speechmatics ? "" : ", add a key in Settings"})`;
  if (online.disabled) $("engine").value = "local";
  const local = $("engine").value === "local";
  $("terms").disabled = local && options.without_terms.includes($("source").value);
  $("terms").placeholder = $("terms").disabled ? "Only with Speechmatics" : "ابن القيم، صحيح البخاري";
  $("speakers").disabled = local && !options.speakers;
  if ($("speakers").disabled) $("speakers").checked = false;
  $("speakers-text").textContent = `Tell speakers apart (questions and answers, panels)${$("speakers").disabled ? ". Needs Speechmatics or an extra install, see the README." : ""}`;
}
$("engine").onchange = $("source").onchange = renderEngine;

function renderKeys() {
  for (const name of services) {
    $(name).value = "";
    $(`${name}-state`).replaceChildren(options[name] ? "A key is saved. " : "No key saved.",
      ...(options[name] ? [element("button", { type: "button", className: "quiet", textContent: "Remove it", onclick: () => saveKeys({ [`${name}_key`]: "" }) })] : []));
  }
  renderEngine();
}
async function saveKeys(keys) {
  $("settings-error").textContent = "";
  try {
    options = await api("settings", "PUT", keys);
    renderKeys();
    return true;
  } catch (error) {
    $("settings-error").textContent = error.message;
    return false;
  }
}
$("open-settings").onclick = () => {
  $("settings-error").textContent = "";
  renderKeys();
  $("settings").showModal();
};
$("cancel-settings").onclick = () => $("settings").close();
$("settings").querySelector("form").onsubmit = async (event) => {
  event.preventDefault();
  const typed = services.filter((name) => $(name).value.trim());
  if (await saveKeys(Object.fromEntries(typed.map((name) => [`${name}_key`, $(name).value])))) $("settings").close();
};

let timer;
async function refresh() {
  clearTimeout(timer);
  const id = location.hash.slice(1);
  let busy = true;
  try {
    if (id) {
      const latest = await api(`lectures/${id}`);
      if (location.hash.slice(1) !== id) return;
      const fresh = lecture?.id !== id;
      lecture = latest;
      if (fresh) $("video").src = `/api/lectures/${id}/media`;
      renderEditor(fresh);
      busy = ["working", "waiting"].includes(lecture.status);
    } else {
      renderList(await api("lectures"));
    }
  } catch (error) {
    if (id) location.hash = "";
  }
  if (busy) timer = setTimeout(refresh, 2000);
}

function route() {
  const id = location.hash.slice(1);
  $("home").hidden = Boolean(id);
  $("editor").hidden = !id;
  if (!id) {
    $("video").pause();
    $("video").removeAttribute("src");
    lecture = null;
    document.title = "Bayān Studio";
  }
  refresh();
}

options = await api("options");
const remembered = JSON.parse(localStorage.getItem("languages") ?? '["en"]');
$("languages").append(...Object.entries(options.languages).map(([code, item]) => element("label", {},
  element("input", { type: "checkbox", value: code, checked: remembered.includes(code) }), element("span", { textContent: item.name }))));
$("source").append(...Object.entries(options.sources).map(([value, textContent]) => element("option", { value, textContent })));
$("engine").value = localStorage.getItem("engine") ?? "local";
renderEngine();
window.onhashchange = route;
route();
