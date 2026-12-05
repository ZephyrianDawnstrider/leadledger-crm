"use strict";
const $=id=>document.getElementById(id);
const labels={sales:"Sales",sales_manager:"Sales manager",business_head:"Business head",admin:"System admin",hr:"HR operations",accounts:"Accounts"};
const sections={
  sales:["My pipeline","Work your own leads, move deals through stages and keep follow-ups on track.","My leads","/api/dashboard"],
  sales_manager:["Team pipeline","Review deals in your team, reassign leads and see what moved.","Team leads","/api/dashboard"],
  business_head:["Business overview","Compare team performance without access to operational edits.","Team performance",null],
  admin:["Workspace administration","Manage roles, teams and administrative events, separate from the sales and billing queues.","Users and teams","/api/admin"],
  hr:["People operations","Review staff assignments and manage workspace access. No payroll or employee files.","Staff lifecycle","/api/hr"],
  accounts:["Accounts receivable","Turn closed-won handoffs into invoices and track what has been collected.","Billing handoffs","/api/accounts"]
};
const demos=[["avery","Sales · North"],["jordan","Sales · South"],["morgan","Manager · North"],["priya","Manager · South"],["director","Business head"],["admin","System admin"],["hr","HR"],["accounts","Accounts"]];
let user=null, data={}, report={}, generation=0, view="list";
const usd=new Intl.NumberFormat("en-US",{style:"currency",currency:"USD"});
const metricNames={open_cents:"Outstanding balance",paid_cents:"Collected payments",issued:"Open invoices",paid:"Paid invoices",booked_cents:"Booked sales",forecast_cents:"Weighted open forecast",target_cents:"Demo target",amount_cents:"Deal value",weighted_open_cents:"Weighted open forecast",conversion_pct:"Current won share",booked_vs_target_pct:"Booked vs. target",stale_leads:"Stale leads"};
function el(tag,value,cls){const n=document.createElement(tag);if(value!=null)n.textContent=String(value);if(cls)n.className=cls;return n;}
function button(label,fn,cls){const b=el("button",label,cls);b.type="button";b.onclick=fn;return b;}
function entries(x){return Object.entries(x||{});}
function label(x){return labels[x]||metricNames[x]||String(x).replace(/_cents$/,"").replaceAll("_"," ").replace(/^\w/,c=>c.toUpperCase());}
function fmt(value,key){if(value==null||value==="")return "—";if(typeof value==="boolean")return value?"Yes":"No";if(Array.isArray(value))return value.map(v=>fmt(v)).join(", ");if(typeof value==="object")return value.name||value.label||"—";if(key?.endsWith("_cents"))return usd.format(value/100);if(key?.endsWith("_pct"))return Number(value).toFixed(1)+"%";return String(value);}
async function api(path,body){const r=await fetch(path,{cache:"no-store",...(body===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)})});const payload=await r.json().catch(()=>({}));if(!r.ok)throw Object.assign(new Error(payload.error||"Request failed ("+r.status+")."),{status:r.status});return payload;}
function notice(text=""){$("notice").textContent=text;}
function clearWorkspace(){
  generation++;user=null;data={};report={};$("signin").hidden=false;$("workspace").hidden=true;
  for(const key of ["nav","logout"])$(key).hidden=true;
  for(const key of ["stats","record-list","report-body","editor-body"])$(key).replaceChildren();
  if($("editor").open)$("editor").close();
  view="list";$("breadcrumb").textContent="Workspace";$("filter").value="";$("password").value="";
}
function table(columns,rows,action,empty="No records in this scope."){
  if(!rows.length)return el("p",empty,"empty");
  const wrap=el("div",null,"table-wrap"), t=el("table"),h=el("thead"),hr=el("tr"),body=el("tbody");
  for(const c of columns){const th=el("th",c.label||label(c.key));th.scope="col";hr.append(th);}
  if(action){const th=el("th","Action");th.scope="col";hr.append(th);}
  h.append(hr);
  for(const r of rows){const tr=el("tr");for(const c of columns)tr.append(el("td",fmt(c.read?c.read(r):r[c.key],c.key)));
    if(action){const td=el("td"),b=action(r);if(b)td.append(b);tr.append(td);}body.append(tr);}
  t.append(h,body);wrap.append(t);return wrap;
}
const cols=(...keys)=>keys.map(key=>({key}));
const teamName=r=>r.team?.name||r.team||r.team_name||(data.teams||[]).find(t=>String(t.id)===String(r.team_id))?.name;
function filter(rows,fields){const query=$("filter").value.trim().toLowerCase();return !query?rows:rows.filter(r=>fields.some(f=>fmt(typeof f==="function"?f(r):r[f]).toLowerCase().includes(query)));}
function openDialog(title,children){$("editor-title").textContent=title;$("editor-status").textContent="";$("editor-body").replaceChildren(...children);if(!$("editor").open)$("editor").showModal();}
function field(title,name,value,choices,type="text"){
  const l=el("label",title), input=el(choices?"select":"input");input.name=name;input.setAttribute("aria-label",title);
  if(choices)for(const [key,display] of choices){const o=el("option",display);o.value=key;input.append(o);}
  else {input.type=type;input.required=true;if(type==="number"){input.min=name==="deal_amount"?"0":"0.01";input.max="999999.99";input.step="0.01";}}
  input.value=value??"";l.append(input);return l;
}
function form(fields,title,submit){const f=el("form");const save=el("button",title,"primary");save.type="submit";f.append(...fields,save);
  f.onsubmit=async e=>{e.preventDefault();save.disabled=true;$("editor-status").textContent="";
    try{await submit(Object.fromEntries(new FormData(f)));}catch(error){$("editor-status").textContent=error.message;}finally{save.disabled=false;}};
  return f;
}
async function write(path,body,message){await api(path,body);if($("editor").open)$("editor").close();await refresh();notice(message);}
async function leadDetails(id){
  const gen=generation;
  try{const {lead,tasks=[],events=[],owners:detailOwners}=await api("/api/leads/"+id);if(gen!==generation)return;
    const allowed=detailOwners||data.owners||[];
    const fields=[field("Stage","stage",lead.stage,(data.stages||[]).map(x=>[x,x]))];
    if(user.role==="sales_manager"){
      const owners=allowed.map(v=>typeof v==="string"?[v,v]:[v.name,v.name]);
      if(!owners.some(([name])=>name===lead.owner))owners.unshift([lead.owner,lead.owner]);
      fields.push(field("Owner","owner",lead.owner,owners));
    }
    if(lead.amount_cents!=null)fields.push(field("Deal value (USD)","deal_amount",(lead.amount_cents/100).toFixed(2),null,"number"));
    const leadForm=form(fields,"Save deal",v=>write("/api/leads/"+id,{stage:v.stage,owner:v.owner||lead.owner,...(v.deal_amount!=null?{amount_cents:Math.round(Number(v.deal_amount)*100)}:{})},"Deal updated."));
    const list=el("ul");for(const t of tasks){const li=el("li",t.title+(t.completed_at?" · Done":" "));if(!t.completed_at)li.append(button("Complete",async()=>{try{await api("/api/leads/"+id+"/tasks/"+t.id+"/complete",{});await leadDetails(id);}catch(e){$("editor-status").textContent=e.message;}}));list.append(li);}
    const history=el("ul");for(const e of events.slice(0,8))history.append(el("li",e.detail||label(e.kind)));
    openDialog(lead.company,[el("p",[lead.contact,lead.email].filter(Boolean).join(" · "),"hint"),leadForm,el("p",lead.stale?"Needs attention: no recorded activity in "+lead.days_since_activity+" days.":"","hint"),el("h3","Follow-ups"),tasks.length?list:el("p","No follow-ups yet.","hint"),
      form([field("Follow-up title","title","")],"Add follow-up",async v=>{await api("/api/leads/"+id+"/tasks",{title:v.title});await leadDetails(id);}),
      el("h3","Deal history"),history]);
  }catch(e){notice(e.message);}
}
const roleOptions=()=>(data.roles||[]).map(x=>typeof x==="string"?[x,label(x)]:[x.id||x.key||x.role,x.label||label(x.id||x.key||x.role)]);
const teamOptions=()=>[["","No team"],...(data.teams||[]).map(t=>[t.id,t.name])];
function addUser(){
  openDialog("New workspace account",[el("p","Use a fictional identity and a new password of at least 12 characters.","hint"),
    form([field("Username","username",""),field("Display name","name",""),field("Password","password","",null,"password"),
      field("Role","role","sales",roleOptions()),field("Team","team_id","",teamOptions())],"Create account",v=>write("/api/admin/users",{...v,team_id:v.team_id?Number(v.team_id):null},"Workspace account created."))]);
}
function editUser(r){const roles=roleOptions(), teams=teamOptions();
  openDialog("Permissions: "+r.name,[form([field("Role","role",r.role,roles),field("Team","team_id",r.team_id,teams)],"Save permissions",v=>write("/api/admin/users/"+r.id,{role:v.role,team_id:v.team_id?Number(v.team_id):null},"User permissions updated."))]);}
function lifecycle(r){
  const enable=!r.active;
  openDialog((enable?"Restore access: ":"Offboard: ")+r.name,[el("p",enable?"This restores workspace sign-in.":"This revokes workspace access immediately. Existing leads stay in the team queue for the manager to reassign.","hint"),
    form([],enable?"Restore access":"Confirm offboarding",()=>write("/api/hr/users/"+r.id,{active:enable},enable?"Staff access restored.":"Staff access revoked."))]);
}
function billing(r){
  if(r.invoice?.status==="paid")return null;
  if(!r.invoice)return button("Create invoice",()=>openDialog(r.company,[form([field("Invoice amount (USD)","amount","",null,"number")],"Create invoice",v=>write("/api/accounts/invoices",{lead_id:r.lead_id,amount_cents:Math.round(Number(v.amount)*100)},"Invoice created."))]));
  return button("Record payment",()=>openDialog(r.company,[el("p","Mark "+fmt(r.invoice.amount_cents,"amount_cents")+" as collected in this demo. No payment is processed.","hint"),form([],"Confirm payment",()=>write("/api/accounts/invoices/"+r.invoice.id,{status:"paid"},"Payment recorded."))]));
}
function renderRecords(){if(!user)return;const p=$("record-list"),r=user.role;p.replaceChildren();
  if(r==="sales"||r==="sales_manager"){
    const rows=filter(data.leads||[],["company","contact","stage","owner",x=>x.stale?"Stale":""]);
    const controls=el("div",null,"queue-controls");
    for(const v of ["list","board"]){const b=button(label(v),()=>{view=v;renderRecords();p.querySelector('[aria-pressed="true"]').focus();});b.setAttribute("aria-pressed",v===view);controls.append(b);}
    if(data.can_ingest){controls.append(button("Replayable demo feed",async e=>{
      const b=e.currentTarget;b.disabled=true;
      const team=user.team_id;
      try{const receipt=await api("/api/webhook",{delivery_id:"WORKSPACE-DEMO-01",leads:[{company:"Harborlight Studio",contact:"Nora Chen",email:"nora@harborlight.example"},{company:"Blueglass Ceramics",contact:"Riley Shah",email:"blueglass-"+team+"@example.test"}]});
        await refresh();notice(receipt.replayed?"Replay detected. No leads changed.":receipt.created+" created, "+receipt.duplicates+" duplicates skipped.");}
      catch(err){notice(err.message);}finally{b.disabled=false;}
    }));}
    p.append(controls);
    if(view==="list"){p.append(table([...cols("company","stage","owner"),...(rows.some(x=>x.amount_cents!=null)?cols("amount_cents"):[]),{key:"attention",read:x=>x.stale?"Stale":""}],rows,r=>{const b=button("Open",()=>leadDetails(r.id),"open-record");b.setAttribute("aria-label","Open "+r.company);return b;}));return;}
    const board=el("div",null,"board");
    for(const stage of data.stages||[]){const lane=el("section",null,"lane"), stageRows=rows.filter(l=>l.stage===stage);lane.append(el("h3",stage+" · "+stageRows.length));
      for(const row of stageRows){const card=button(null,()=>leadDetails(row.id));card.setAttribute("aria-label","Open "+row.company);card.append(el("strong",row.company),el("small",[row.owner,row.stale?"Stale":null].filter(Boolean).join(" · ")));lane.append(card);}
      if(!stageRows.length)lane.append(el("p","No matching leads","hint"));board.append(lane);}
    p.append(board);return;
  }
  if(r==="accounts"){
    p.append(table([...cols("company","team","owner"),{key:"status",read:x=>x.invoice?label(x.invoice.status):"Awaiting invoice"},{key:"amount_cents",label:"Invoice (USD)",read:x=>x.invoice?.amount_cents}],
      filter(data.handoffs||[],["company","team","owner",x=>x.invoice?.status]),billing));return;
  }
  if(r==="business_head"){
    const hay=(report.columns||[]).map(c=>c.key), fields=["team","leads","weighted_open_cents","booked_cents","target_cents","booked_vs_target_pct"];
    const selected=hay.includes("target_cents")?fields:hay;
    p.append(table(selected.map(key=>({key,label:({weighted_open_cents:"Weighted forecast",booked_cents:"Booked",target_cents:"Target",booked_vs_target_pct:"Attainment"})[key]||label(key)})),filter(report.rows||[],["team"])));
    p.append(el("p","Full stage counts and current won share are in the CSV.","hint"));return;
  }
  const staff=filter(data.users||[],["name","username","role",teamName]);
  p.append(table([...cols("name","username"),{key:"role",read:x=>label(x.role)},{key:"team",read:teamName},{key:"active",read:x=>x.active?"Active":"Inactive"}],staff,
    x=>r==="admin"?button("Permissions",()=>editUser(x)):button(x.active?"Offboard":"Restore",()=>lifecycle(x))));
  if(r==="admin"){
    const create=button("Add team",()=>openDialog("New team",[form([field("Team name","name","")],"Create team",v=>write("/api/admin/teams",v,"Team created."))]));
    p.prepend(button("Add user",addUser)); p.append(el("h3","Teams"),table(cols("name"),data.teams||[]),create,el("h3","Administrative audit"));
    const audit=data.audit||[];const keys=Object.keys(audit[0]||{}).filter(x=>!/^(id|actor_id)$/.test(x));
    p.append(table(cols(...keys),audit.slice(0,12),null,"No administrative events yet."));
  }
}
function renderReport(){
  const body=$("report-body"), totals=entries(report.totals).filter(([,v])=>typeof v==="number"||typeof v==="string");
  const leads=data.leads||[], stages=data.stages||[];body.replaceChildren();
  if(stages.length){
    const chart=el("div",null,"bars");for(const stage of stages){const n=leads.filter(l=>l.stage===stage).length, b=el("div",null,"bar"), h=el("div"), track=el("progress");h.append(el("span",stage),el("strong",n));track.value=n;track.max=Math.max(1,leads.length);track.setAttribute("aria-label",stage);b.append(h,track);chart.append(b);}body.append(chart);}
  const dl=el("dl",null,"metrics");for(const [key,value] of totals){if(stages.includes(label(key)))continue;dl.append(el("dt",label(key)),el("dd",fmt(value,key)));}body.append(dl);
  if(!totals.length&&!stages.length)body.append(el("p","No report totals yet.","hint"));
  if(!stages.length && user.role!=="business_head" && (report.rows||[]).length){
    const group=el("div",null,"report-groups");
    for(const row of report.rows){const block=el("details"), keys=(report.columns||[]);block.append(el("summary",fmt(row[keys[0]?.key]??"Breakdown")));
      const list=el("dl",null,"metrics");for(const c of keys.slice(1))list.append(el("dt",c.label.replace("USD cents","USD")),el("dd",fmt(row[c.key],c.key)));
      block.append(list);group.append(block);}
    body.append(group);
  }
  if((data.team_members||[]).length){
    body.append(el("h3","Team workload"));
    body.append(table([{key:"name",label:"Rep"},{key:"assigned_leads",label:"Leads"},{key:"stale_leads",label:"Stale"},{key:"open_followups",label:"Follow-ups"}],data.team_members));
  }
  if(report.totals?.weighted_open_cents!=null)body.append(el("p","Forecast weights: New 10%, Qualified 35%, Proposal 70%. Won is booked, not cash collected.","hint"));
  if(report.scope)body.prepend(el("p",report.scope.replace(" · USD amounts in cents",""),"hint"));
  $("stats").replaceChildren(...(user.role==="accounts"?totals:user.role==="business_head"&&report.totals?.target_cents!=null?["target_cents","booked_cents","booked_vs_target_pct","weighted_open_cents","conversion_pct"].map(k=>[k,report.totals[k]]):totals.slice(0,5)).map(([key,value])=>{const x=el("article",null,"stat");x.append(el("strong",fmt(value,key)),el("span",label(key)));return x;}));
}
async function refresh(){
  const active=user, gen=++generation;
  const [title,subtitle,heading,route]=sections[active.role];
  const [next,metrics]=await Promise.all([route?api(route):Promise.resolve({}),api("/api/report")]);
  if(gen!==generation)return;
  data=next;report=metrics;
  $("scope").textContent=(labels[active.role]||active.role).toUpperCase()+(active.team?" · "+fmt(active.team):"");
  $("breadcrumb").textContent=active.name+" / "+labels[active.role];
  $("title").textContent=title;$("subtitle").textContent=subtitle;$("records-heading").textContent=heading;
  $("records-nav").textContent=heading;$("export").href="/api/report.csv";$("export").hidden=false;
  renderRecords();renderReport();
  $("signin").hidden=true;$("workspace").hidden=false;$("logout").hidden=false;$("nav").hidden=false;
}
$("profiles").append(...demos.map(([u,text])=>button(text,()=>{$("username").value=u;$("password").value="demo-only-2026";$("login-form").querySelector("button").focus();})));
$("login-form").onsubmit=async e=>{e.preventDefault();const b=e.submitter;b.disabled=true;notice();try{
  const signed=await api("/api/login",{username:$("username").value,password:$("password").value});user=signed.user|| (await api("/api/session")).user;
  $("password").value="";await refresh();}catch(error){notice(error.message);}finally{b.disabled=false;}};
$("logout").onclick=async()=>{try{await api("/api/logout",{});clearWorkspace();notice("Signed out.");}catch(e){notice(e.message);}};
$("filter").oninput=renderRecords;
$("close").onclick=()=>$("editor").close();
$("nav").onclick=e=>{if(e.target.matches("a"))for(const a of $("nav").querySelectorAll("a"))a.setAttribute("aria-current",String(a===e.target));};
(async()=>{try{user=(await api("/api/session")).user;await refresh();}catch(e){clearWorkspace();if(e.status!==401)notice(e.message);}})();
