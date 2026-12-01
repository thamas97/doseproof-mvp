const $ = id => document.getElementById(id);
let busy = false;
const text = (tag, value, cls) => { const e = document.createElement(tag); e.textContent = value == null ? '' : String(value); if (cls) e.className = cls; return e; };
async function get(path) { const r = await fetch(path, {cache:'no-store',signal:AbortSignal.timeout(4000)}); const data = await r.json(); if (!r.ok) throw new Error(data.error || 'Evidence API unavailable'); return data; }
function link(id, label) { const b = text('button', label, 'link'); b.addEventListener('click', async () => {
  try { const r = await get('/api/receipts/'+encodeURIComponent(id)); const bytes = Uint8Array.from(atob(r.original_body_base64), c=>c.charCodeAt(0));
    $('receipt').textContent = JSON.stringify({...r, original_body_utf8_preview: new TextDecoder('utf-8',{fatal:false}).decode(bytes)},null,2);
  } catch(e) { $('receipt').textContent = e.message; }
}); return b; }
function keepSelect(select, items, placeholder, selected) {
  select.replaceChildren();
  select.append(new Option(placeholder, ''));
  for (const item of items) select.append(item);
  if ([...select.options].some(option => option.value === selected)) select.value = selected;
}
async function refresh() {
 if (busy) return; busy = true;
 try {
  const runs = await get('/api/runs?limit=30'), oldRun = $('run').value, oldChange = $('change').value;
  keepSelect($('run'), runs.items.map(r => new Option(r.run_id, r.run_id)), runs.items.length ? 'Latest captured run' : 'Waiting for captured events', oldRun);
  const query = $('run').value ? 'run_id='+encodeURIComponent($('run').value)+'&' : '';
  const changes = await get('/api/changes?'+query+'limit=50');
  keepSelect($('change'), changes.items.map(item => new Option(item.change_id+' ('+item.event_count+')', item.change_id)), 'All saved events', oldChange);
  const changeQuery = $('change').value ? 'change_id='+encodeURIComponent($('change').value)+'&' : '';
  const [health,sources,events,findings,errors] = await Promise.all([
    get('/api/health'),
    get('/api/sources?'+query+'limit=50'),
    get('/api/events?'+query+changeQuery+'limit=40'),
    get('/api/findings?'+query+changeQuery+'limit=40'),
    get('/api/errors?limit=10'),
  ]);
  $('demo-note').hidden = !health.public_demo;
  $('demo-note').textContent = health.public_demo ? 'Public classroom demo. Saved evidence on a free host is wiped when the service sleeps or redeploys. The operator desk lists the shared demo sign-ins. This page still cannot send a treatment command.' : '';
  $('connection').textContent = `${health.counts.normalized_events} saved events · ${health.counts.validation_errors} issues · ${health.counts.verdicts} checks · updated ${new Date().toLocaleTimeString()}`;
  $('sources').replaceChildren();
  for (const s of sources.items) {
   const card=text('article','', 'card'), event=s.sample, p=event?.payload;
   card.append(text('h2',s.source_id),text('span',s.state.toUpperCase(),'badge '+s.state));
   const value = !event ? 'No sample' : s.source_id==='plant-model' ? `${p.actual_delivery_mg_s.toFixed(2)} mg/s · pump ${p.pump_running ? 'running' : 'stopped'}` : `${p.value.toFixed(3)} mg/L`;
   card.append(text('div',value,'value'),text('p',s.age_seconds===null?'No saved evidence':`Original sample age: ${s.age_seconds.toFixed(1)} seconds`,'muted'));
   if(event) {card.append(text('p',`Step ${event.sim_step} · ${p.quality || (p.pump_running ? 'pump running' : 'pump stopped')}`,'muted'),link(s.receipt_id,'Inspect original receipt'));}
   $('sources').append(card);
  }
  const concerns=sources.items.filter(s=>s.state!=='fresh');
  const ranked=[...findings.items].sort((a,b)=>rank(a)-rank(b));
  const attention=ranked.filter(f=>f.status!=='PASS'||f.urgency==='attention');
  const parts=[];
  if(concerns.length) parts.push('Monitoring attention: '+concerns.map(s=>s.source_id+' is '+s.state).join('; ')+'. Retained values are not fresh measurements.');
  if(attention.length) parts.push('Checks needing a look: '+attention.map(f=>`${f.rule_id} is ${f.status}`).join('; ')+'.');
  $('alerts').textContent=parts.length?parts.join(' '):'Shown sources have recent saved observations. A PASS is one named check, not an approval or a safety verdict.';
  $('findings').replaceChildren();
  if(!ranked.length) $('findings').append(text('p','No saved finding yet. Waiting for a complete same-step observation set.'));
  for(const finding of ranked){
    const box=text('article','','finding');
    box.append(text('span',finding.status,'badge '+finding.status));
    box.append(text('p',finding.reason,'finding-reason'));
    const meta=[finding.rule_id, `confidence: ${finding.confidence}`, `urgency: ${finding.urgency}`];
    if(finding.sim_step!==undefined&&finding.sim_step!==null) meta.unshift('Step '+finding.sim_step);
    if(finding.change_id) meta.unshift('Change '+finding.change_id);
    if(finding.deadline_steps) meta.push('deadline '+finding.deadline_steps+' steps');
    box.append(text('p',meta.join(' · '),'muted'));
    if(finding.scope) box.append(text('p',finding.scope,'muted'));
    const links=text('div','','evidence-links');
    for(const record of finding.supporting_records||[]) if(record.receipt_id) links.append(link(record.receipt_id,(record.source_id||'evidence')+' evidence'));
    box.append(links);
    $('findings').append(box);
  }
  $('trail-note').textContent=$('change').value
    ? 'This table is one change. Sensor rows are omitted because their change id stays null.'
    : 'Sensor observations keep a null change id. Choosing a change shows that action\'s own records. Proximity in time does not assign a sensor to a command.';
  $('events').replaceChildren();
  const rows=[...events.items].reverse();
  for(const row of rows){const e=row.event,tr=document.createElement('tr'),source=document.createElement('td');source.append(text('strong',e.source_id),text('small',e.event_type));tr.append(source);
    for(const value of [e.sim_step, e.change_id||'—', e.source_timestamp_utc, row.received_at_utc]) tr.append(text('td',value));
    const proof=document.createElement('td');proof.append(link(row.receipt_id,'Original'));tr.append(proof);$('events').append(tr);}
  $('errors').replaceChildren(); if(!errors.items.length)$('errors').append(text('p','No recorded validation or identity issues.','muted'));
  for(const error of errors.items) {const div=text('div',error.code+': '+error.message+' ','issue');div.append(link(error.receipt_id,'Retained original'));$('errors').append(div);}
 } catch(e) { $('connection').textContent='Evidence unavailable';$('alerts').textContent='Evidence API unavailable. Existing values may be old; displayed ages are no longer updating. '+e.message;
   for(const badge of $('sources').querySelectorAll('.badge')) { badge.textContent='CONNECTION UNAVAILABLE';badge.className='badge unavailable'; }
 }
 finally {busy=false;}
}
function rank(finding){return {FAIL:0,UNVERIFIED:1,PENDING:2,PASS:3}[finding.status]??9;}
$('run').addEventListener('change',()=>{$('change').value='';refresh();});
$('change').addEventListener('change',refresh);
refresh(); setInterval(refresh,2000);
