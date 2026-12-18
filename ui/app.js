const $ = (selector) => document.querySelector(selector);

// Build DOM nodes with text content only: event values are untrusted data.
function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((c) => c !== null && c !== undefined));
  return node;
}

async function api(path, body) {
  const options = body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  };
  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail ? JSON.stringify(data.detail) : `${response.status} ${response.statusText}`);
  return data;
}

function say(text, isError = false) {
  const message = $("#message");
  message.textContent = text;
  message.className = isError ? "error" : "";
}

const show = (value) => (value === null || value === undefined ? "—" : typeof value === "object" ? JSON.stringify(value) : String(value));
const short = (text, max = 60) => (text.length > max ? text.slice(0, max) + "…" : text);

function table(headers, rows) {
  if (!rows.length) return el("p", { className: "hint", textContent: "Nothing here yet." });
  return el("table", {},
    el("thead", {}, el("tr", {}, ...headers.map((h) => el("th", { textContent: h })))),
    el("tbody", {}, ...rows.map((cells) => el("tr", {}, ...cells.map((c) =>
      c instanceof Node ? el("td", {}, c) : el("td", { textContent: show(c), className: typeof c === "number" ? "num" : "" }))))));
}

function options(select, items) {
  const previous = select.value;
  select.replaceChildren(...items.map(([value, label]) => el("option", { value, textContent: label })));
  if (items.some(([value]) => value === previous)) select.value = previous;
}

async function refreshStats() {
  const s = await api("/ingest/stats");
  $("#stats").textContent = `${s.raw_events} events archived · ${s.parquet_files} Parquet files · ${s.pending_forward} awaiting SoT`;
}

const views = {
  async simulator() {
    const entities = await api("/sim/entities");
    options($("#entity"), entities.map((e) => [e.entityId, `${e.clientId} · ${e.section} · ${e.description}`]));
    if (!$("#new-section").options.length) options($("#new-section"), (await api("/sim/sections")).map((x) => [x, x]));
    const catalog = await api("/ingest/catalog");
    $("#paths").replaceChildren(...[...new Set(catalog.map((r) => r.attribute_path))].map((p) => el("option", { value: p })));
  },

  async events() {
    const events = await api("/ingest/events?limit=40");
    $("#event-list").replaceChildren(...events.map((e) => el("div", { className: "event" },
      el("strong", { textContent: `${e.eventType} ` }),
      `${e.section} ${e.entityId} · ${e.clientId} · occurred ${new Date(e.occurredAt).toLocaleString()}`,
      el("div", {}, ...e.attributes.map((a) => el("span", {
        className: `tag ${a.supported ? "yes" : "no"}`,
        title: a.supported ? "projected" : "archived only",
        textContent: `${a.path} = ${short(show(a.value))}`,
      }))),
      el("code", { textContent: e.key }),
    )));
    if (!events.length) $("#event-list").textContent = "No events yet. Seed some in the Simulator tab.";
  },

  async sot() {
    const [clients, supported] = await Promise.all([api("/sot/clients"), api("/sot/meta/supported-attributes")]);
    options($("#client"), clients.map((c) => [c.client_id, `${c.client_id} (${c.assets} assets, ${c.liabilities} liabilities)`]));
    const client = $("#client").value;
    for (const type of ["assets", "liabilities"]) {
      // Columns follow the API's supported fields, so new attributes show up by themselves.
      const fields = [...new Set(supported.filter((a) => a.entity_type === type).map((a) => a.field))];
      const rows = client ? await api(`/sot/clients/${encodeURIComponent(client)}/${type}`) : [];
      $(`#${type}`).replaceChildren(table(["id", "section", ...fields],
        rows.map((r) => [r.id, r.section, ...fields.map((f) => r.data[f])])));
    }
  },

  async catalog() {
    const rows = await api("/ingest/catalog");
    $("#catalog-list").replaceChildren(table(
      ["Section", "MGP attribute", "Events", "Entities with value", "Latest sample", "SoT field", "Backfill"],
      rows.map((r) => [
        r.section, r.attribute_path, r.events, r.entities, short(r.sample ?? "null", 40),
        el("span", { className: `tag ${r.supported ? "yes" : "no"}`, textContent: r.supported ? r.field : "not supported" }),
        r.supported ? el("div", { className: "row" },
          el("button", { textContent: "Dry run", onclick: () => backfill(r, true) }),
          el("button", { textContent: "Backfill", onclick: () => backfill(r, false) })) : null,
      ])));
  },
};

async function backfill(row, dryRun) {
  await run(async () => {
    const r = await api("/ingest/backfill", { section: row.section, attribute_paths: [row.attribute_path], dry_run: dryRun });
    return `${dryRun ? "Dry run" : "Backfill"} of ${row.attribute_path}: ${r.found} values found, ` +
      `${r.applied} ${dryRun ? "would be applied" : "applied"}, ${r.stale} already current, ` +
      `${r.deleted} on deleted entities, ${r.rejected} rejected.`;
  });
}

let current = "simulator";

async function refresh() {
  await views[current]();
  await refreshStats();
}

async function run(action) {
  say("Working…");
  try {
    const text = await action();
    say(text || "");
    await refresh();
  } catch (error) {
    say(error.message, true);
  }
}

function open(tab) {
  current = tab;
  document.querySelectorAll("section").forEach((s) => s.classList.toggle("active", s.id === tab));
  document.querySelectorAll("nav button").forEach((b) => b.setAttribute("aria-current", b.dataset.tab === tab));
  history.replaceState(null, "", `#${tab}`);
  run(async () => "");
}

document.querySelectorAll("nav button").forEach((b) => b.addEventListener("click", () => open(b.dataset.tab)));
$("#client").addEventListener("change", () => run(async () => ""));
$("#seed").onclick = () => run(async () => `Sent ${(await api("/sim/simulate/seed", { households: +$("#households").value })).sent} events.`);
$("#scenarios").onclick = () => run(async () => {
  const r = await api("/sim/simulate/scenarios", {});
  return `Loaded the demo data: ${r.sent} events archived, ${r.duplicates} redeliveries ignored as duplicates.`;
});
$("#burst").onclick = () => run(async () => `Sent ${(await api("/sim/simulate/burst", { count: +$("#burst-count").value })).sent} changes.`);
$("#duplicate").onclick = () => run(async () => `Redelivery result: ${(await api("/sim/simulate/duplicate", {})).result.status}.`);
$("#ooo").onclick = () => run(async () => {
  const { event } = await api("/sim/simulate/out-of-order", {});
  return `Sent a day-old value of 1.0 for ${event.entityId}. The newer value stays in the Source of Truth.`;
});
$("#update-form").addEventListener("submit", (submit) => {
  submit.preventDefault();
  run(async () => {
    const raw = $("#value").value;
    let value = raw;
    try { value = JSON.parse(raw); } catch { /* plain text */ }
    await api("/sim/simulate/entity-update", { entityId: $("#entity").value, attribute: $("#attribute").value.trim(), value });
    return "Update sent.";
  });
});

$("#create-form").addEventListener("submit", (submit) => {
  submit.preventDefault();
  run(async () => {
    const { event } = await api("/sim/simulate/entity-create", { household: +$("#new-household").value, section: $("#new-section").value });
    return `Create sent for ${event.entityId}.`;
  });
});
$("#delete").onclick = () => run(async () => {
  if (!$("#entity").value) throw new Error("Pick an entity first.");
  const { event } = await api("/sim/simulate/entity-delete", { entityId: $("#entity").value });
  return `Delete sent for ${event.entityId}.`;
});

open(views[location.hash.slice(1)] ? location.hash.slice(1) : "simulator");
