// Shows whether Crewboard is live, and keeps the badge, the Board, the Inbox, Task detail and the spec view up to date. A module, so its names are its own.
const RETRY = 5000;
const SILENCE = 10000;
const REFRESH = 60000;
const FIRST_RUN = ".first-run a"; // the only link in the Board and the Inbox without an id
const [chip, age, back, main, inbox, badge] = [
  "live", "age", "back", "main", "to-inbox", "inbox-count",
].map((id) => document.getElementById(id));
const area = document.querySelector("#board, #inbox, #task, #spec"); // what is replaced
const outdated = document.getElementById("outdated"); // only on Metrics
const banner = document.createElement("div");
banner.className = "lost";
banner.setAttribute("role", "alert");
const buttons = document.querySelectorAll(".repo-form button");
let stream = null;
let attempt = null; // the latest one, so that the answer to an earlier one is ignored
let failed = false; // the last stream broke, and none has opened since
let lost = false;
let heard = 0; // when the last event came
let reported = 0; // when the last completed check was reported
let retryAt = 0;
let refreshAt = Infinity;
let loading = false;
let countAt = Infinity; // as refreshAt, for the badge
let counting = false;
let kept = null; // the focus, scroll positions and open outputs and diff from before a swap
let file = null; // the id of the button of the chosen file in the diff
let signedOut = 0; // when "Sign out" was pressed here

function disconnect() {
  stream?.close();
  stream = attempt = null;
}

async function connect() {
  disconnect();
  retryAt = Date.now() + RETRY;
  const mine = (attempt = {});
  let answer = null;
  try {
    // Sign in opens only without a session, and otherwise leads to the Board. EventSource itself
    // cannot tell an ended session from a Crewboard that cannot be reached.
    answer = await fetch("/sign-in", { redirect: "manual", signal: AbortSignal.timeout(4000) });
  } catch {}
  if (mine !== attempt) return;
  if (answer?.ok) {
    // The tab that signs out is already on its way to "Signed out".
    if (Date.now() - signedOut > SILENCE) location.replace("/sign-in?ended");
  } else if (answer?.type === "opaqueredirect") {
    listen();
  } else {
    lose();
  }
}

function listen() {
  heard = Date.now();
  stream = new EventSource("/live");
  stream.onopen = () => {
    heard = Date.now();
    failed = false;
    // The first completed check sets this to now. If it is slow, the page does not wait for it.
    refreshAt = Math.min(refreshAt, heard + RETRY);
    countAt = Math.min(countAt, heard + RETRY);
    restore();
  };
  stream.onmessage = ({ data }) => {
    heard = Date.now();
    if (data === "waiting") return;
    reported = heard;
    showChip("ok", "Live");
    showAge();
    if (data === "changed") {
      refreshAt = countAt = 0;
      refresh();
      count();
    }
  };
  stream.onerror = () => {
    disconnect();
    if (failed) lose();
    else retryAt = 0;
    failed = true;
  };
}

function lose() {
  if (lost) return;
  lost = true;
  const title = document.createElement("strong");
  title.textContent = "Connection to Crewboard lost.";
  const text = document.createElement("span");
  const data = reported ? `This screen shows data from ${time()} and may be out of date. ` : "";
  text.textContent = `${data}Retrying every 5 seconds. Actions are off.`;
  const retry = document.createElement("button");
  retry.type = "button";
  retry.className = "btn";
  retry.textContent = "Retry now";
  retry.addEventListener("click", connect);
  banner.replaceChildren(title, text, retry);
  main.before(banner);
  if (outdated) outdated.hidden = false;
  back.textContent = "";
  buttons.forEach((button) => { button.disabled = true; });
  showChip("bad", "Connection lost");
  showAge();
}

function restore() {
  if (!lost) return;
  lost = false;
  if (banner.contains(document.activeElement)) main.focus({ preventScroll: true });
  banner.remove();
  if (outdated) outdated.hidden = true;
  back.textContent = "Connected to Crewboard again.";
  buttons.forEach((button) => { button.disabled = false; });
}

function time() {
  return new Date(reported).toTimeString().slice(0, 8);
}

function showChip(kind, text) {
  chip.className = `chip ${kind}`;
  chip.textContent = text;
  chip.hidden = false;
}

function showAge() {
  const ago = `${Math.max(0, Math.floor((Date.now() - reported) / 1000))}s ago`;
  const live = chip.classList.contains("ok");
  age.textContent = live ? `Updated ${ago}` : `Last data ${time()} · ${ago}`;
  age.hidden = !reported;
}

// On its own, so that it also works where nothing is replaced, and while a page is slow or gone.
async function count() {
  if (counting) return;
  counting = true;
  countAt = Date.now() + REFRESH;
  try {
    // Without a session, the answer is a redirect, which is not followed and has no JSON.
    const options = { redirect: "manual", signal: AbortSignal.timeout(30000) };
    const found = await (await fetch("/inbox/count", options)).json();
    badge.textContent = found.count || "";
    badge.hidden = !found.count;
    inbox.setAttribute("aria-label", found.label);
  } catch {
    countAt = Math.min(countAt, Date.now() + RETRY);
  }
  counting = false;
}

async function refresh() {
  if (!area || loading) return;
  loading = true;
  refreshAt = Date.now() + REFRESH;
  kept = null;
  try {
    const options = { source: area, target: area, swap: "innerHTML", select: `#${area.id} > *` };
    await htmx.ajax("GET", location.pathname, options);
  } catch {}
  loading = false;
  if (!kept) {
    refreshAt = Math.min(refreshAt, Date.now() + RETRY);
    return;
  }
  // HTMX has put the focus back on an element with the same id, if there is one.
  if (kept.focus && document.activeElement === document.body) {
    const link = kept.focus.matches(FIRST_RUN) && area.querySelector(FIRST_RUN);
    // HTMX cannot focus what was still hidden.
    const same = kept.focus.id && document.getElementById(kept.focus.id);
    (link || same || main).focus({ preventScroll: true });
  }
  document.getElementById("columns")?.scrollTo(kept.sideways, 0);
  scrollTo(kept.x, kept.y);
}

function choose(button) {
  for (const one of area.querySelectorAll(".files button")) {
    one.setAttribute("aria-pressed", one === button);
    document.getElementById(one.getAttribute("aria-controls")).hidden = one !== button;
  }
}

function shownLines() {
  return area.querySelector(".file:not([hidden]) .lines");
}

area?.addEventListener("click", (event) => {
  const link = event.target.closest('a[href^="#file-"]');
  const button = link
    ? document.getElementById(link.hash.slice(1))
    : event.target.closest(".files button");
  if (!button) return;
  choose(button);
  if (!link) return;
  event.preventDefault(); // the address stays as it is
  document.getElementById("diff").scrollIntoView();
  button.focus();
});

area?.addEventListener("htmx:beforeSwap", (event) => {
  const { xhr } = event.detail;
  // Without a session, the request ends at Sign in.
  const here = new URL(xhr.responseURL).pathname === location.pathname;
  event.detail.shouldSwap = here && xhr.status === 200;
  // The next swap hides the note again.
  const stale = document.getElementById("stale"); // not on the Board or the Inbox
  if (stale && here && xhr.status === 404) stale.hidden = false;
  if (!event.detail.shouldSwap) return;
  // Kept also while a diff cannot be read.
  file = area.querySelector(".files [aria-pressed=true]")?.id ?? file;
  kept = {
    focus: area.contains(document.activeElement) && document.activeElement,
    sideways: document.getElementById("columns")?.scrollLeft ?? 0,
    across: shownLines()?.scrollLeft ?? 0,
    x: scrollX,
    y: scrollY,
    open: [...area.querySelectorAll("details[open]")].map((output) => output.id),
  };
});

// At once, so that the page is never drawn with these outputs closed or another file shown.
area?.addEventListener("htmx:afterSwap", () => {
  if (!kept?.open) return;
  for (const id of kept.open) document.getElementById(id)?.setAttribute("open", "");
  kept.open = null; // this event comes once for each new element
  const button = document.getElementById(file);
  if (button) {
    choose(button);
    shownLines()?.scrollTo(kept.across, 0);
  }
  scrollTo(kept.x, kept.y);
});

document.addEventListener("submit", (event) => {
  if (event.target.matches(".person")) signedOut = Date.now();
  else if (lost && event.target.method !== "get") event.preventDefault();
});

document.addEventListener("visibilitychange", () => {
  if (document.hidden) disconnect();
  else connect();
});

function tick() {
  if (document.hidden) return;
  const now = Date.now();
  if (stream && now - heard >= SILENCE) {
    disconnect();
    retryAt = 0;
    lose();
  }
  if (!stream && now >= retryAt) connect();
  if (stream?.readyState === EventSource.OPEN && now >= refreshAt) refresh();
  if (stream?.readyState === EventSource.OPEN && now >= countAt) count();
  if (!chip.hidden) showAge();
}

setInterval(tick, 1000);
tick();
