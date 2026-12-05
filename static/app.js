"use strict";
const $ = (id) => document.getElementById(id);
let current = null;
let editing = null;
let detail = null;
let activeView = "list";
const packet = {
  delivery_id: "DEMO-0084",
  leads: [
    {company: "Harborlight Studio", contact: "Nora Chen", email: "  NORA@HARBORLIGHT.EXAMPLE  "},
    {company: "Blueglass Ceramics", contact: "Riley Shah", email: "riley@blueglass.example"},
  ],
};
const KIND = {seed: "Workspace initialized", delivery: "Inbound delivery", lead_added: "Lead created",
  owner: "Owner reassigned", stage: "Stage updated", task_created: "Follow-up added", task_completed: "Follow-up completed"};
function node(tag, cls, value) {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  if (value != null) el.textContent = value;
  return el;
}
function action(cls, label, accessible, fn) {
  const result = node("button", cls, label);
  result.type = "button";
  if (accessible) result.setAttribute("aria-label", accessible);
  result.addEventListener("click", fn);
  return result;
}
function stageBadge(stage) {
  return node("span", "stage " + stage.toLowerCase(), stage);
}
function eventNode(event) {
  const item = node("li");
  item.append(node("strong", "", KIND[event.kind] || event.kind));
  const timestamp = node("time", "", new Date(event.at.replace(" ", "T") + (event.at.endsWith("Z") ? "" : "Z")).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"}));
  timestamp.dateTime = event.at;
  item.append(timestamp, node("p", "", event.detail));
  return item;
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
  editing = lead;
  $("edit-title").textContent = lead.company;
  options($("edit-stage"), current.stages.map((stage) => [stage, stage]));
  options($("edit-owner"), current.owners.map((owner) => [owner, owner]));
  $("edit-stage").value = lead.stage;
  $("edit-owner").value = lead.owner;
  $("edit-status").textContent = "";
  $("editor").showModal();
}
function renderQueue() {
  const chosen = $("stage-filter").value;
  const query = $("lead-search").value.trim().toLowerCase();
  const leads = current.leads.filter((lead) => (!chosen || lead.stage === chosen)
    && [lead.company, lead.contact, lead.owner, lead.email].some((value) => value.toLowerCase().includes(query)))
    .sort((a, b) => b.id - a.id);
  $("lead-count").textContent = `${leads.length} of ${current.leads.length} leads`;
  $("table-view").hidden = activeView !== "list";
  $("stage-board").hidden = activeView !== "board";
  if (activeView === "board") {
    $("stage-board").replaceChildren(...current.stages.map((s) => {
      const column = node("section", "board-column");
      column.setAttribute("aria-label", s);
      const cards = leads.filter((l) => l.stage === s);
      const head = node("header");
      head.append(stageBadge(s), node("span", "board-count", cards.length));
      column.append(head);
      for (const lead of cards) {
        const button = action("board-card", null, "Open " + lead.company, () => openDetail(lead.id));
        button.append(node("strong", "", lead.company), node("small", "", lead.contact + " · " + lead.owner));
        column.append(button);
      }
      if (!cards.length) column.append(node("p", "board-empty", "No matching leads"));
      return column;
    }));
    return;
  }
  const rows = leads.map((lead) => {
    const row = node("tr");
    const account = node("td", "account");
    const avatar = node("span", "account-icon tint-" + (lead.id % 4), lead.company.slice(0, 2).toUpperCase());
    avatar.setAttribute("aria-hidden", "true");
    const desc = node("span");
    desc.append(action("open-lead", lead.company, "Open " + lead.company, () => openDetail(lead.id)), node("small", "", lead.contact));
    account.append(avatar, desc);
    const stage = node("td");
    stage.append(stageBadge(lead.stage));
    const owner = node("td", "owner", lead.owner);
    const td = node("td");
    td.append(action("edit", "Edit", "Edit " + lead.company, () => openEditor(lead)));
    row.append(account, stage, owner, td);
    return row;
  });
  if (!rows.length) {
    const empty = node("tr");
    const cell = node("td", "empty", "No leads match the current search and filter.");
    cell.colSpan = 4;
    empty.append(cell);
    rows.push(empty);
  }
  $("lead-rows").replaceChildren(...rows);
}
async function refresh() {
  current = await request("/api/dashboard");
  const leads = current.leads;
  options($("stage-filter"), [["", "All stages"], ...current.stages.map((v) => [v, v])]);
  const summary = [["TOTAL LEADS", leads.length, "Normalized contacts"],
    ["IN PROGRESS", leads.filter((v) => ["Qualified", "Proposal"].includes(v.stage)).length, "Qualified or in proposal"],
    ["NEEDS AN OWNER", leads.filter((v) => v.owner === "Unassigned").length, "Ready for assignment"],
    ["WON", leads.filter((v) => v.stage === "Won").length, "Closed opportunities"]];
  $("stats").replaceChildren(...summary.map(([name, count, hint]) => {
    const el = node("article", "metric");
    el.append(node("p", "eyebrow", name), node("strong", "", count), node("small", "", hint));
    return el;
  }));
  renderQueue();
  $("event-list").replaceChildren(...current.events.slice(0, 5).map(eventNode));
}
async function refreshDetail(key) {
  const data = await request("/api/leads/" + key);
  if (key !== detail) return;
  const {lead, tasks, events} = data;
  $("detail-company").textContent = lead.company;
  $("detail-contact").textContent = lead.contact + " · " + lead.email;
  $("detail-owner").textContent = lead.owner;
  $("detail-stage").replaceChildren(stageBadge(lead.stage));
  $("detail-edit").setAttribute("aria-label", "Edit " + lead.company);
  $("detail-edit").onclick = () => openEditor(lead);
  const pending = tasks.filter((v) => !v.completed_at).length;
  $("task-count").textContent = pending + " open · " + (tasks.length - pending) + " complete";
  $("lead-tasks").replaceChildren(...(tasks.length ? tasks.map((task) => {
    const item = node("li", "task " + (task.completed_at ? "completed" : "pending"));
    item.append(node("span", "task-name", task.title));
    if (task.completed_at) item.append(node("span", "task-done", "✓ Completed"));
    else item.append(action("task-complete", "Complete", "Complete " + task.title, async (event) => {
      event.currentTarget.disabled = true;
      const button = event.currentTarget;
      $("detail-status").textContent = "";
      try {
        await request(`/api/leads/${key}/tasks/${task.id}/complete`, {});
        await Promise.all([refreshDetail(key), refresh()]);
      } catch (err) {
        $("detail-status").textContent = err.message;
        button.disabled = false;
      }
    }));
    return item;
  }) : [node("li", "detail-empty", "No follow-ups yet.")]));
  $("lead-events").replaceChildren(...(events.length ? events.map(eventNode) : [node("li", "detail-empty", "No history for this lead yet.")]));
}
async function openDetail(key) {
  detail = key;
  $("detail-status").textContent = "";
  $("task-title").value = "";
  try {
    await refreshDetail(key);
    if (key === detail && !$("detail").open) $("detail").showModal();
  } catch (err) {
    $("receipt").textContent = "Could not open the lead. " + err.message;
  }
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
function changeView(view) {
  activeView = view;
  for (const key of ["list", "board"]) $(key + "-view").setAttribute("aria-pressed", String(view === key));
  if (current) renderQueue();
}
$("list-view").addEventListener("click", () => changeView("list"));
$("board-view").addEventListener("click", () => changeView("board"));
$("stage-filter").addEventListener("change", () => { if (current) renderQueue(); });
$("lead-search").addEventListener("input", () => { if (current) renderQueue(); });
$("send").addEventListener("click", sendPacket);
$("replay").addEventListener("click", sendPacket);
$("cancel").addEventListener("click", () => $("editor").close());
$("detail-close").addEventListener("click", () => $("detail").close());
$("detail").addEventListener("close", () => { detail = null; });
$("edit-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const save = event.submitter;
  const key = editing.id;
  save.disabled = true;
  try {
    await request("/api/leads/" + key, {stage: $("edit-stage").value, owner: $("edit-owner").value});
    $("editor").close();
    await Promise.all([refresh(), detail === key ? refreshDetail(key) : null]);
  } catch (err) {
    const target = $("editor").open ? $("edit-status") : ($("detail").open ? $("detail-status") : $("receipt"));
    target.textContent = err.message;
  } finally {
    save.disabled = false;
  }
});
$("task-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const save = event.submitter;
  const key = detail;
  save.disabled = true;
  $("detail-status").textContent = "";
  try {
    await request(`/api/leads/${key}/tasks`, {title: $("task-title").value});
    $("task-title").value = "";
    await Promise.all([refreshDetail(key), refresh()]);
  } catch (err) {
    $("detail-status").textContent = err.message;
  } finally {
    save.disabled = false;
  }
});
refresh().catch((err) => {
  $("receipt").className = "receipt error";
  $("receipt").textContent = "Could not load the workspace. " + err.message;
});
