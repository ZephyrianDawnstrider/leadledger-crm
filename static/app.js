"use strict";
const $ = (id) => document.getElementById(id);
let current = null;
let selected = null;
const packet = {
  delivery_id: "DEMO-0084",
  leads: [
    {company: "Harborlight Studio", contact: "Nora Chen", email: "  NORA@HARBORLIGHT.EXAMPLE  "},
    {company: "Blueglass Ceramics", contact: "Riley Shah", email: "riley@blueglass.example"},
  ],
};
const KIND = {seed: "Workspace initialized", delivery: "Inbound delivery", lead_added: "Lead created",
  owner: "Owner reassigned", stage: "Stage updated"};
function node(tag, cls, value) {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  if (value != null) el.textContent = value;
  return el;
}
async function request(path, payload) {
  const res = await fetch(path, payload === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload),
  });
  const value = await res.json();
  if (!res.ok) throw new Error(value.error || "Request failed.");
  return value;
}
function options(select, entries) {
  const value = select.value;
  select.replaceChildren(...entries.map(([key, name]) => {
    const option = node("option", "", name);
    option.value = key;
    return option;
  }));
  if (entries.some(([key]) => key === value)) select.value = value;
}
function openEditor(lead) {
  selected = lead;
  $("edit-title").textContent = lead.company;
  options($("edit-stage"), current.stages.map((stage) => [stage, stage]));
  options($("edit-owner"), current.owners.map((owner) => [owner, owner]));
  $("edit-stage").value = lead.stage;
  $("edit-owner").value = lead.owner;
  $("edit-status").textContent = "";
  $("editor").showModal();
}
function renderRows() {
  const chosen = $("stage-filter").value;
  const leads = current.leads.filter((lead) => !chosen || lead.stage === chosen);
  const rows = leads.map((lead) => {
    const row = node("tr");
    const account = node("td");
    account.append(node("strong", "", lead.company), node("small", "", lead.contact));
    const stage = node("td");
    stage.append(node("span", "stage " + lead.stage.toLowerCase(), lead.stage));
    const owner = node("td", "owner", lead.owner);
    const action = node("td");
    const button = node("button", "edit", "Edit");
    button.type = "button";
    button.setAttribute("aria-label", "Edit " + lead.company);
    button.addEventListener("click", () => openEditor(lead));
    action.append(button);
    row.append(account, stage, owner, action);
    return row;
  });
  if (!rows.length) {
    const emptyRow = node("tr");
    const cell = node("td", "empty", "No accounts at this stage.");
    cell.colSpan = 4;
    emptyRow.append(cell);
    rows.push(emptyRow);
  }
  $("lead-rows").replaceChildren(...rows);
}
async function refresh() {
  current = await request("/api/dashboard");
  const leads = current.leads;
  options($("stage-filter"), [["", "All stages"], ...current.stages.map((v) => [v, v])]);
  const summary = [["TOTAL LEADS", leads.length, "Normalized contact records"],
    ["IN PROGRESS", leads.filter((v) => ["Qualified", "Proposal"].includes(v.stage)).length, "Qualified or in proposal"],
    ["NEEDS AN OWNER", leads.filter((v) => v.owner === "Unassigned").length, "Ready for assignment"],
    ["WON", leads.filter((v) => v.stage === "Won").length, "Closed opportunities"]];
  $("stats").replaceChildren(...summary.map(([name, count, hint]) => {
    const el = node("article", "metric");
    el.append(node("p", "eyebrow", name), node("strong", "", count), node("small", "", hint));
    return el;
  }));
  renderRows();
  $("event-list").replaceChildren(...current.events.slice(0, 6).map((event) => {
    const item = node("li");
    item.append(node("strong", "", KIND[event.kind] || event.kind), node("p", "", event.detail));
    return item;
  }));
}
async function sendPacket() {
  $("send").disabled = true;
  $("replay").disabled = true;
  let ready = false;
  try {
    const outcome = await request("/api/webhook", packet);
    const receipt = $("receipt");
    receipt.className = "receipt ok";
    receipt.textContent = outcome.replayed
      ? outcome.delivery_id + " · Replay recognized. No changes applied."
      : outcome.delivery_id + " · " + outcome.created + " created · " + outcome.duplicates + " duplicate skipped";
    ready = true;
    await refresh();
  } catch (err) {
    $("receipt").className = "receipt error";
    $("receipt").textContent = err.message;
  } finally {
    $("send").disabled = false;
    $("replay").disabled = !ready;
  }
}

$("stage-filter").addEventListener("change", () => { if (current) renderRows(); });
$("send").addEventListener("click", sendPacket);
$("replay").addEventListener("click", sendPacket);
$("cancel").addEventListener("click", () => $("editor").close());
$("edit-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const save = event.submitter;
  save.disabled = true;
  try {
    await request("/api/leads/" + selected.id, {stage: $("edit-stage").value, owner: $("edit-owner").value});
    $("editor").close();
    await refresh();
  } catch (err) {
    const target = $("editor").open ? $("edit-status") : $("receipt");
    target.textContent = err.message;
  } finally {
    save.disabled = false;
  }
});
refresh().catch((err) => {
  $("receipt").className = "receipt error";
  $("receipt").textContent = "Could not load the workspace. " + err.message;
});
