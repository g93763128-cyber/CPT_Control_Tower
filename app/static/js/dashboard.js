
const $=id=>document.getElementById(id),fmt=n=>Number(n||0).toLocaleString('en-IN'),money=n=>{let v=Number(n||0);return v>=10000000?'₹'+(v/10000000).toLocaleString('en-IN',{minimumFractionDigits:2,maximumFractionDigits:2})+' Cr':'₹'+(v/100000).toLocaleString('en-IN',{minimumFractionDigits:2,maximumFractionDigits:2})+' L'};let page=0,limit=100;
function esc(s){return String(s??'—').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}async function get(u){let r=await fetch(u,{cache:'no-store'});if(!r.ok)throw Error(await r.text());return r.json()}
async function refreshDashboardNow(){
 const btn=$('userRefreshBtn'),note=$('dataNote');
 if(btn){btn.disabled=true;btn.textContent='Checking…'}
 try{
  const meta=await get('/api/meta');
  const latestDate=meta&&meta.latest&&meta.latest.report_date;
  if(!latestDate)throw Error('No imported Ariba report snapshot is available in SQL Server.');
  updatePrCoverage(latestDate);
  if(btn)btn.textContent='Refreshing…';
  await refresh();
  await compare(false);
  if(note){note.style.display='block';note.textContent=`Dashboard is showing the latest SQL snapshot dated ${dmy(latestDate)}.`;setTimeout(()=>{if(note.textContent.startsWith('Dashboard is showing'))note.style.display='none'},3500)}
  if(btn){btn.disabled=false;btn.textContent='↻ Refresh dashboard'}
 }catch(e){
  if(note){note.style.display='block';note.textContent='Could not check the latest shared data: '+(e&&e.message?e.message:String(e));}
  if(btn){btn.disabled=false;btn.textContent='↻ Refresh dashboard'}
 }
}async function postJson(u,data){let r=await fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});if(!r.ok)throw Error(await r.text());return r.json()}
const filterKeys=['business','plant','location','sourcing','step','tat','task_owner','storage_location'];let supplySettings={vertical:'supply',business:['JSW Steel Ltd.','JSW Green Steel Ltd.'],locations:['Dolvi','Salav','Anjar Gujrat'],plants:['1007','1020','1021','1029','1811','9041','9042'],creators:['Gourav Kulaste','Gunasree Addanki','Hiranmayi Toutam','Kunwar Adhiraj Singh','Mahesh V Todkar','Priyanka K Yengandalwar','Roydane Viegas','Sayali Temkar','Tejas Narsale','Vandhana Karri','Yuti Rajurkar','Vivek Sawant','Pooja Patil']};let filterTouched={};

function updateViewContext(){const v=$('prPrefix')?.value||'supply';const labels={supply:'SUPPLY',service:'SERVICE',capex:'CAPEX',all:'ALL PROCUREMENT VERTICALS',other:'OTHER / UNCLASSIFIED'};const el=$('viewContext');if(el)el.textContent=(Object.values(filterTouched).some(Boolean)?'CUSTOM VIEW · ':'DEFAULT VIEW · ')+(labels[v]||'SUPPLY');}
function selected(k){return [...document.querySelectorAll(`#${k}Options input:checked`)].map(x=>x.value)}
function filters(includeCreator=false){let p=new URLSearchParams();p.set('scope',$('scope').value||'focus');let vertical=$('prPrefix')?.value||'supply';p.set('pr_prefix',vertical);filterKeys.forEach(k=>{let v=selected(k);if(v.length)p.set(k,v.join('|'));else if(vertical==='supply'&&!filterTouched[k]){let d=k==='business'?supplySettings.business:k==='location'?supplySettings.locations:k==='plant'?supplySettings.plants:[];if(d?.length)p.set(k,d.join('|'))}});return p}
function updateMulti(k){let vals=selected(k),sum=$(k+'Summary');let fallback={business:'All businesses',plant:'All plants',location:'All locations',sourcing:'All groups',step:'All stages',tat:'All TAT statuses',task_owner:'All task owners',pr_creator:'All creators',storage_location:'All Departments',vertical:'All verticals'}[k];sum.textContent=vals.length?(vals.length===1?vals[0]:`${vals.length} selected`):fallback}
function populateMulti(k,items){let box=$(k+'Options');box.innerHTML=items.map(x=>{let v=typeof x==='string'?x:x.value,lab=typeof x==='string'?x:x.label,def=typeof x==='object'&&x.default;return `<label class="multi-option" data-default="${def?'true':'false'}"><input type="checkbox" value="${esc(v)}" ${def?'checked':''}><span>${esc(lab)}</span></label>`}).join('');updateMulti(k);let search=box.closest('.multi-menu').querySelector('.multi-search');search.oninput=e=>{let q=e.target.value.toLowerCase();box.querySelectorAll('.multi-option').forEach(el=>el.style.display=el.textContent.toLowerCase().includes(q)?'flex':'none')}}
async function loadDepartmentOptions(){
 const f=await get('/api/filters?scope=focus&pr_prefix=supply');
 const vals=f.storage_location||[];
 populateMulti('storage_location',vals);
}
function clearMulti(k){document.querySelectorAll(`#${k}Options input`).forEach(x=>x.checked=false);updateMulti(k)}
function normalizeLocationName(value){return String(value||'').toLowerCase().replace(/[^a-z0-9]/g,'')}
function quickLocationMatches(value,target){const v=normalizeLocationName(value);if(target==='Anjar')return v.includes('anjar');return v.includes(normalizeLocationName(target))}
function updateQuickLocationUI(){const bar=$('locationQuickScope');if(!bar)return;const vals=selected('location');bar.querySelectorAll('[data-quick-location]').forEach(btn=>{const target=btn.dataset.quickLocation;const active=vals.length>0&&vals.every(v=>quickLocationMatches(v,target));btn.classList.toggle('active',active);btn.setAttribute('aria-pressed',active?'true':'false')});const status=$('locationQuickStatus');if(status)status.textContent=vals.length?`Selected: ${vals.join(', ')}`:'All configured locations'}
async function applyQuickLocation(target){const options=[...$('locationOptions').querySelectorAll('input')];if(!options.length){$('locationQuickStatus').textContent='Location options are still loading.';return}options.forEach(input=>{input.checked=quickLocationMatches(input.value,target)});const chosen=options.filter(x=>x.checked);if(!chosen.length){$('locationQuickStatus').textContent=`No imported records found for ${target==='Anjar'?'Anjar Gujarat':target}.`;return}filterTouched.location=true;updateMulti('location');updateQuickLocationUI();updateViewContext();page=0;syncMovementDepartmentsFromDashboard();const apply=$('applyDashboardFilters');if(apply){apply.disabled=true;apply.textContent='Applying…'}$('locationQuickStatus').textContent=`Loading ongoing Supply PRs for ${target==='Anjar'?'Anjar Gujarat':target}…`;try{await Promise.all([refresh(),compare(false)]);$('filterSelectionHint').textContent=`Showing ongoing Supply PRs for ${target==='Anjar'?'Anjar Gujarat':target}.`; $('locationQuickStatus').textContent=`Showing ${target==='Anjar'?'Anjar Gujarat':target} · selection applied.`}finally{if(apply){apply.disabled=false;apply.textContent='Apply Filters'}}}
async function resetQuickLocation(){clearMulti('location');filterTouched.location=false;updateMulti('location');updateQuickLocationUI();updateViewContext();page=0;syncMovementDepartmentsFromDashboard();const apply=$('applyDashboardFilters');if(apply){apply.disabled=true;apply.textContent='Applying…'}$('locationQuickStatus').textContent='Restoring all configured locations…';try{await Promise.all([refresh(),compare(true)]);$('filterSelectionHint').textContent='Showing all configured locations.';$('locationQuickStatus').textContent='All configured locations · selection reset.'}finally{if(apply){apply.disabled=false;apply.textContent='Apply Filters'}}}

function applyDefaults(){
 $('prPrefix').value=supplySettings.vertical||'supply';
 for(const k of filterKeys){clearMulti(k);filterTouched[k]=false;}
 $('businessSummary').textContent=`Settings default · ${supplySettings.business.length} company`;
 $('locationSummary').textContent=`Settings default · ${supplySettings.locations.length} locations`;
 $('plantSummary').textContent=supplySettings.plants.length?`Settings default · ${supplySettings.plants.length} plants`:'All matching Supply plants (Settings)';
}

function plantLocationBars(el,items){
 if(!items?.length){el.innerHTML='<div class="empty">No matching location records</div>';return}
 const max=Math.max(...items.map(x=>Number(x.value)||0),1);
 el.innerHTML=items.map(site=>{
   const children=site.children||[];
   return `<div class="site-group">
     <div class="site-main-row">
       <div class="site-name">${esc(site.label)}</div>
       <div class="track"><div class="fill" style="width:${Math.max(1,(Number(site.value)||0)/max*100)}%"></div></div>
       <div class="barvalue">${fmt(site.value)}</div>
     </div>
     ${children.map(child=>`<div class="site-child-row"><span class="site-child-name">Plant ${esc(child.label)}</span><span class="site-child-count">${fmt(child.value)} PRs</span></div>`).join('')}
   </div>`;
 }).join('');
}

function bars(el,items){if(!items?.length){el.innerHTML='<div class="empty">No matching records</div>';return}let max=Math.max(...items.map(x=>x.value),1);el.innerHTML=items.map(x=>{let selected=(el.id==='storageBars'&&[...$('storage_locationOptions').querySelectorAll('input:checked')].some(i=>i.value===x.label))||(el.id==='creatorBars'&&selectedCreatorForReport&&selectedCreatorForReport===x.label);const displayLabel=(el.id==='verticalBars'&&x.label==='LB')?'COMMERCIAL':(x.label||'Unspecified');return `<div class="barrow ${el.id==='stageBars'?'stage-barrow':''} ${selected?'is-selected':''}" ${el.id==='storageBars'?`data-dashboard-action="storage" data-dashboard-value="${esc(x.label)}" title="Toggle ${esc(x.label)}"`:el.id==='creatorBars'?`data-dashboard-action="creator" data-dashboard-value="${esc(x.label)}" title="Filter by creator ${esc(x.label)}"`:''}><div class="barlabel" title="${esc(displayLabel)}">${esc(displayLabel)}</div>${el.id==='stageBars'?`<span class="stage-vertical-tag ${['CPT','GBS','LB'].includes(x.vertical)?'mapped':'unmapped'}">${esc(x.vertical==='LB'?'COMMERCIAL':(x.vertical||'Unmapped / Review'))}</span>`:''}<div class="track"><div class="fill" style="width:${Math.max(1,x.value/max*100)}%"></div></div><div class="barvalue">${fmt(x.value)}</div></div>`}).join('')}

function departmentBars(el,items){
 if(!items?.length){el.innerHTML='<div class="empty">No matching department records</div>';return}
 const max=Math.max(...items.map(x=>Number(x.value)||0),1);
 const chosen=new Set(selected('storage_location'));
 el.innerHTML=items.map((d,i)=>{
   const locs=d.storage_locations||[];
   const isSelected=locs.length>0&&locs.every(x=>chosen.has(x));
   const key='dept-group-'+i;
   const child=locs.map(loc=>`<label class="dept-child" data-sloc="${esc(loc)}"><input type="checkbox" class="dept-sloc-check" data-sloc-check="${esc(loc)}" ${chosen.has(loc)?'checked':''}><span class="dept-child-name">${esc(loc)}</span><span class="dept-child-count">Storage location</span></label>`).join('');
   return `<div class="dept-group">
     <div class="dept-parent ${isSelected?'is-selected':''}">
       <button type="button" class="dept-expand" data-dept-expand="${key}" aria-label="Show storage locations">▸</button>
       <button type="button" class="dept-parent-name" data-dept-filter="${i}" title="Select all storage locations in ${esc(d.label)}">${esc(d.label)}</button>
       <div class="track"><div class="fill" style="width:${Math.max(1,(Number(d.value)||0)/max*100)}%"></div></div>
       <div class="barvalue">${fmt(d.value)}</div>
       <span class="dept-location-count">${locs.length} SLoc${locs.length===1?'':'s'}</span>
     </div>
     <div class="dept-children" id="${key}" hidden>${child}</div>
   </div>`;
 }).join('');
 el.querySelectorAll('[data-dept-expand]').forEach(b=>b.addEventListener('click',e=>{
   e.stopPropagation();const target=$(b.dataset.deptExpand);const opening=target.hidden;target.hidden=!opening;b.textContent=opening?'▾':'▸';
 }));
 el.querySelectorAll('[data-dept-filter]').forEach(b=>b.addEventListener('click',()=>{
   const d=items[Number(b.dataset.deptFilter)];selectStorageGroup(d.storage_locations||[]);filterTouched.storage_location=true;updateMulti('storage_location');markFiltersPending();
 }));
 el.querySelectorAll('[data-sloc-check]').forEach(ch=>ch.addEventListener('change',()=>{
   const target=[...$('storage_locationOptions').querySelectorAll('input')].find(x=>x.value===ch.dataset.slocCheck);
   if(target)target.checked=ch.checked;
   filterTouched.storage_location=true;updateMulti('storage_location');updateDepartmentStorageSelectionCount();markFiltersPending();
 }));
 updateDepartmentStorageSelectionCount();
}
function updateDepartmentStorageSelectionCount(){
 const n=[...$('storage_locationOptions').querySelectorAll('input:checked')].length;
 const el=$('departmentStorageSelectionCount');if(el)el.textContent=`${n} storage location${n===1?'':'s'} selected`;
}
function selectStorageGroup(locations){
 const box=$('storage_locationOptions');const wanted=new Set(locations);
 const inputs=[...box.querySelectorAll('input')].filter(x=>wanted.has(x.value));
 const remove=inputs.length>0&&inputs.every(x=>x.checked);
 inputs.forEach(x=>{x.checked=!remove;});
 filterTouched.storage_location=true;updateMulti('storage_location');updateDepartmentStorageSelectionCount();markFiltersPending();
}
async function applyDepartmentStorageSelection(){
 filterTouched.storage_location=true;updateMulti('storage_location');syncMovementDepartmentsFromDashboard();
 page=0;$('search').value='';
 const btn=$('applyDepartmentStorageSelection');if(btn){btn.disabled=true;btn.textContent='Applying…';}
 const selectedLocations=selected('storage_location');
 const hint=$('filterSelectionHint');if(hint)hint.textContent=selectedLocations.length?`Applying ${selectedLocations.length} selected storage location(s) to all dashboard KPIs, charts and action lists…`:'Showing all departments across the selected Supply scope…';
 try{await refresh();compare(false);const label=selectedLocations.length?`${selectedLocations.length} storage location(s) selected`:'All departments';if(hint)hint.textContent=`${label} applied to dashboard, charts, Priority Action Center and PR lists.`;const scope=$('priorityScopeLabel');if(scope)scope.textContent=label;}catch(e){console.error('Department filter apply failed',e);if(hint)hint.textContent='Department filter could not be applied: '+e.message;}finally{if(btn){btn.disabled=false;btn.textContent='View selected PRs';}}
}
async function getMetaWhenReady(){
 return get('/api/meta');
}

function renderFreshInstallState(cfg,m){updatePrCoverage(m&&m.latest&&m.latest.report_date);supplySettings=cfg;renderSupplySettings();startLiveClock();$('dataNote').textContent='No Ariba report snapshots are available in SQL Server yet. Contact the administrator.';$('dataNote').style.display='block';for(const id of ['pending','value','po','outtat','within','tatclassified','willcross','naUnmapped','naValue','kpiCpt','kpiGbs','kpiCommercial','activeTasks'])if($(id))$(id).textContent=(id==='value'||id==='naValue')?'₹0':'0';for(const id of ['plantBars','storageBars','verticalBars','stageBars','tatBars','creatorBars'])if($(id))$(id).innerHTML='<div class="empty">No reports imported yet</div>';for(const id of ['verticalPoRows','conversionRows','oldestRows','priorityRows','stagnantRows','records'])if($(id))$(id).innerHTML='<tr><td class="empty">No SQL report data is available yet. Contact the administrator.</td></tr>';if($('resultCount'))$('resultCount').textContent='0 unique PRs';if($('pageInfo'))$('pageInfo').textContent='No report data available';if($('conversionRate'))$('conversionRate').textContent='0.0%';if($('conversionPending'))$('conversionPending').textContent='0';for(const id of ['stagnantCount'])if($(id))$(id).textContent='No report history';for(const id of ['fromDate','toDate'])if($(id))$(id).innerHTML='<option value="">No report dates</option>';for(const k of filterKeys)if($(k+'_Options'))populateMulti(k,[]);updateViewContext();}
let dashboardDailyRefreshStarted=false;
function startDashboardAutoRefresh(){
 if(dashboardDailyRefreshStarted)return;
 dashboardDailyRefreshStarted=true;
 let lastSnapshotKey='';
 let refreshDoneForDate='';
 const readKey=async()=>{
  try{
   const m=await get('/api/meta');
   const x=m&&m.latest;
   return x?`${x.id||''}|${x.report_date||''}|${x.imported_at||''}`:'';
  }catch(e){return null;}
 };
 const dateKey=()=>{
  const d=new Date();
  return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;
 };
 const scheduleNext=()=>{
  const now=new Date();
  const target=new Date(now);
  target.setHours(10,0,0,0);
  if(refreshDoneForDate===dateKey() || now.getHours()>10 || (now.getHours()===10 && now.getMinutes()>30)){
   target.setDate(target.getDate()+1);
  }else if(now>=target && now.getHours()===10 && now.getMinutes()<=30){
   // If the user opens the dashboard during the daily import window,
   // check immediately rather than waiting until tomorrow.
   target.setTime(now.getTime()+1000);
  }
  setTimeout(runDailyCheck,Math.max(1000,target.getTime()-now.getTime()));
 };
 const runDailyCheck=async()=>{
  const today=dateKey();
  if(refreshDoneForDate===today){scheduleNext();return;}
  const now=new Date();
  // Daily Ariba upload window is approximately 09:30–10:00 IST.
  // Check after the upload window, then retry every two minutes until 10:30.
  const key=await readKey();
  if(key!==null && lastSnapshotKey!=='' && key!==lastSnapshotKey){
   refreshDoneForDate=today;
   $('dataNote').style.display='block';
   $('dataNote').textContent='Today’s Ariba report is available. Refreshing dashboard data…';
   // Publish the completed snapshot in place; preserve the last rendered KPIs while requests run.
   const note=$('dataNote');
   if(note){note.style.display='block';note.textContent='New Ariba report imported. Updating dashboard from the completed snapshot…';}
   Promise.all([refresh(),compare(false)]).then(()=>{if(note){note.textContent='Latest imported data is now displayed.';setTimeout(()=>{if(note.textContent==='Latest imported data is now displayed.')note.style.display='none'},3500)}}).catch(err=>{if(note)note.textContent='New report imported, but dashboard update failed. Previous displayed values are retained: '+err.message;});
   return;
  }
  if(key!==null)lastSnapshotKey=key;
  if(now.getHours()===10 && now.getMinutes()<30){
   setTimeout(runDailyCheck,120000);
  }else{
   refreshDoneForDate=today;
   scheduleNext();
  }
 };
 readKey().then(key=>{if(key!==null)lastSnapshotKey=key;});
 scheduleNext();
}

async function init(){
 startDashboardAutoRefresh();
 try{
  const m=await getMetaWhenReady();
  if(!m.latest){const cfg=await get('/api/dashboard-settings');renderFreshInstallState(cfg,m);return;}
  // Begin watching as soon as the first committed snapshot is known. The
  // dashboard's other selectors can take longer to load, so don't leave a
  // window where a newly imported report is missed during startup.
  watchSnapshotUpdates(m.latest.id,m.latest.imported_at,(m.snapshots||[]).length);
  const [f,cfg]=await Promise.all([
   get('/api/filters?scope=focus&pr_prefix=supply'),
   get('/api/dashboard-settings')
  ]);
  supplySettings=cfg;renderSupplySettings();startLiveClock();updatePrCoverage(m.latest.report_date);
  $('dataNote').textContent='Default working view: Supply. Use Dashboard Filters for your own temporary selections.';
  $('dataNote').style.display='none';
  for(const k of filterKeys)populateMulti(k,f[k]||[]);
  applyDefaults();updateViewContext();
  // Start the KPI/summary request immediately. Slow secondary selectors and
  // movement setup must not hold the last committed dashboard figures back.
  const primaryLoad=refresh();
  const secondaryLoad=(async()=>{
   await loadDepartmentOptions();updateQuickLocationUI();
   await loadMovementDepartments();
   const dates=(m.snapshots||[]).map(x=>x.report_date);
   for(const id of ['fromDate','toDate'])dates.forEach(d=>{const o=document.createElement('option');o.value=d;o.textContent=dmy(d);$(id).append(o)});
   if(dates.length){$('toDate').value=dates.at(-1);$('fromDate').value=dates[Math.max(0,dates.length-2)]}
  })();
  await Promise.all([primaryLoad,secondaryLoad]);
  await compare(true);
 }catch(e){
  const msg='Dashboard data could not load: '+(e&&e.message?e.message:String(e))+' · Check that the correct server is running, then refresh.';
  $('dataNote').textContent=msg;$('dataNote').style.display='block';$('dataNote').style.borderLeft='4px solid #b42318';
  for(const id of ['pending','value','po','activeTasks','outtat','within','kpiCpt','kpiGbs','kpiCommercial'])if($(id)&&$(id).textContent==='—')$(id).textContent='Unavailable';
  console.error('Dashboard initialization failed:',e);
 }
}

async function watchSnapshotUpdates(initialSnapshotId, initialImportedAt, initialSnapshotCount){
 // Poll committed SQL snapshot metadata and refresh when the importer publishes a new snapshot.
 const originalKey=`${initialSnapshotId??''}|${initialImportedAt??''}`;
 let lastObservedKey=originalKey || `${initialImportedAt||''}|${initialSnapshotCount||0}`;
 let reloadQueued=false,lastConfigRevision=null,pollDelayMs=5000;
 try{const initialConfig=await get('/api/config-status');lastConfigRevision=String(initialConfig.config_revision??'');}catch(e){}
 const poll=async()=>{
  if(reloadQueued)return;
  if(document.visibilityState==='hidden'){setTimeout(poll,10000);return;}
  try{
   const [st,cfgStatus]=await Promise.all([get('/api/snapshot-status'),get('/api/config-status')]);
   pollDelayMs=5000;
   const currentConfigRevision=String(cfgStatus.config_revision??'');
   const configChanged=Boolean(lastConfigRevision && currentConfigRevision && currentConfigRevision!==lastConfigRevision);
   if(configChanged){
    lastConfigRevision=currentConfigRevision;
    const note=$('dataNote');
    if(note){note.style.display='block';note.textContent='Super Admin published new settings. Applying them while keeping the last loaded dashboard data visible…';}
    try{
     const latestSettings=await get('/api/dashboard-settings');
     supplySettings=latestSettings;renderSupplySettings();applyDefaults();updateViewContext();
     // Refresh the visible data in place; do not force a full-page reload.
     refresh().then(()=>{if(note){note.textContent='Latest central settings applied successfully.';setTimeout(()=>{if(note.textContent==='Latest central settings applied successfully.')note.style.display='none'},3500)}}).catch(err=>{if(note)note.textContent='Settings were saved centrally, but dashboard refresh failed. Previous data remains visible: '+err.message});
    }catch(err){if(note)note.textContent='Could not retrieve the latest central settings. Previous dashboard data remains visible.';}
   }
   if(currentConfigRevision)lastConfigRevision=currentConfigRevision;
   const currentId=st.latest_snapshot_id==null?'':String(st.latest_snapshot_id);
   const currentImported=st.latest_imported_at||'';
   const currentCount=(st.snapshots||[]).length;
   const currentKey=`${currentId}|${currentImported}` || `${currentImported}|${currentCount}`;
   const changed=Boolean(currentKey && lastObservedKey && currentKey!==lastObservedKey);
   if(changed){
    reloadQueued=false;
    const note=$('dataNote');
    if(note){
     note.style.display='block';
     note.textContent=`A new shared Ariba report is ready (${dmy(st.latest_report_date||'')}). Updating this department dashboard…`;
    }
    updatePrCoverage(st.latest_report_date);
    // Do not reload the whole page: it clears the visible KPI values and causes a blank flash.
    Promise.all([refresh(),compare(false)]).then(()=>{if(note){note.textContent='Latest shared data is now displayed.';setTimeout(()=>{if(note.textContent==='Latest shared data is now displayed.')note.style.display='none'},3000)}}).catch(err=>{if(note)note.textContent='New data is available, but refresh failed. Previous dashboard values remain visible: '+err.message;});
    lastObservedKey=currentKey;
    return;
   }
   if(currentKey)lastObservedKey=currentKey;
  }catch(e){
   // Exponential backoff on transient errors (5s -> 10s -> 20s -> 40s -> max 60s).
   pollDelayMs=Math.min(pollDelayMs*2,60000);
  }finally{
   if(!reloadQueued)setTimeout(poll,pollDelayMs);
  }
 };
 setTimeout(poll,2500);
}
function syncMovementDepartmentsFromDashboard(){
 const chosen=selected('storage_location');
 const box=$('movementDepartmentOptions');
 if(!box)return;
 box.querySelectorAll('.movement-sloc-check').forEach(x=>x.checked=chosen.includes(x.value));
 box.querySelectorAll('.movement-dept-group').forEach(group=>{
   const children=[...group.querySelectorAll('.movement-sloc-check')],parent=group.querySelector('.movement-dept-check');
   const count=children.filter(x=>x.checked).length;
   parent.checked=children.length>0&&count===children.length;
   parent.indeterminate=count>0&&count<children.length;
 });
 updateMovementDepartmentSummary();
}
function selectStorage(v){let box=$('storage_locationOptions');let target=[...box.querySelectorAll('input')].find(x=>x.value===v);if(!target)return;target.checked=!target.checked;filterTouched.storage_location=true;updateMulti('storage_location');updateDepartmentStorageSelectionCount();syncMovementDepartmentsFromDashboard();page=0;$('search').value='';markFiltersPending();}

async function loadActionCenter(){
 // Priority rows load immediately; weekly movement is deliberately independent.
 const p=filters(),d=await get('/api/action-center?'+p.toString());
 const selectedCount=selected('storage_location').length;const scopeLabel=selectedCount?`${selectedCount} selected storage location(s)`:'All departments in current dashboard scope';const scopeEl=$('priorityScopeLabel');if(scopeEl)scopeEl.textContent=scopeLabel;
 $('priorityRows').innerHTML=d.high_value.length?d.high_value.map(x=>`<tr><td><span class="link" data-pr-number="${esc(x.pr_number)}">${esc(x.pr_number)}</span></td><td><strong class="creator-name">${esc(x.pr_creator_name||'Not available')}</strong></td><td><b>${money(x.pr_value)}</b></td><td>${esc(x.verticals)}</td><td>${esc(x.department||x.storage_location||'Unmapped')}</td><td>${esc(x.current_stage)}</td><td>${esc(x.task_owners)}</td></tr>`).join(''):'<tr><td colspan="7" class="empty">No pending PRs in the selected department / storage-location scope</td></tr>';
 $('stagnantCount').textContent='Calculating weekly movement…';
 $('stagnantRows').innerHTML='<tr><td colspan="7" class="empty">Weekly movement analysis is running separately. Existing dashboard data remains available.</td></tr>';
 get('/api/action-center/movement?'+p.toString()).then(m=>{
  $('stagnantCount').textContent=m.weekly_available?`${fmt(m.stagnant_count)} stagnant PRs`:'Weekly baseline unavailable';
  $('stagnantRows').innerHTML=m.stagnant?.length?m.stagnant.slice(0,15).map(x=>`<tr><td><span class="link" data-pr-number="${esc(x.pr_number)}">${esc(x.pr_number)}</span></td><td><strong class="creator-name">${esc(x.pr_creator_name||'Not available')}</strong></td><td>${money(x.pr_value)}</td><td>${esc(x.current_verticals||x.last_verticals)}</td><td>${esc(x.last_stage)}</td><td>${esc(x.current_stage)}</td><td>${esc(x.storage_location||x.current_storage_locations)}</td></tr>`).join(''):`<tr><td colspan="7" class="empty">${esc(m.message||'No stagnant PRs found for this comparison')}</td></tr>`;
 }).catch(e=>{$('stagnantCount').textContent='Movement analysis unavailable';$('stagnantRows').innerHTML='<tr><td colspan="7" class="empty">Movement analysis failed. Your existing dashboard data is unchanged; retry the comparison.</td></tr>';console.error(e)});
}

async function refresh(){let p=filters(),s=await get('/api/summary?'+p);for(let [id,key] of Object.entries({pending:'pending_prs',value:'pending_value',po:'po_created_all_history',outtat:'out_of_tat_tasks',within:'within_tat_tasks',naUnmapped:'na_unmapped_prs'}))$(id).textContent=id==='value'?money(s[key]):fmt(s[key]);$('naValue').textContent=money(s.na_unmapped_value||0);const vmap=Object.fromEntries((s.vertical_tasks||[]).map(x=>[String(x.label||'').toUpperCase(),x.value]));$('kpiCpt').textContent=fmt(vmap.CPT||0);$('kpiGbs').textContent=fmt(vmap.GBS||0);$('kpiCommercial').textContent=fmt(vmap.LB||0);$('verticalPoRows').innerHTML=(s.vertical_workload||[]).map(x=>`<div class="vertical-summary-tile"><span>${esc(x.vertical==='LB'?'COMMERCIAL':x.vertical)}</span><b>${fmt(x.pending_prs)}</b><small>pending PRs</small></div>`).join('');$('verticalPoRows').querySelectorAll('table,.tablewrap').forEach(x=>x.remove());plantLocationBars($('plantBars'),s.plant_prs);departmentBars($('storageBars'),s.department_prs||[]);bars($('verticalBars'),s.vertical_tasks);bars($('stageBars'),s.stage_tasks);bars($('tatBars'),s.tat_distribution);bars($('creatorBars'),s.creator_prs||[]);$('conversionRate').textContent=((s.po_created_prs/Math.max(1,s.po_created_prs+s.po_pending_prs))*100).toFixed(1)+'%';$('conversionPending').textContent=fmt(s.po_pending_prs);await Promise.all([loadActionCenter(),loadVerticalOwners()]);$('oldestRows').innerHTML=s.oldest_prs.map(x=>`<tr><td><span class="link" data-pr-number="${esc(x.pr_number)}">${esc(x.pr_number)}</span></td><td><strong class="creator-name">${esc(x.pr_creator_name||'Not available')}</strong></td><td>${fmt(x.tat_days)}</td><td>${esc(x.plant)}</td><td>${esc(x.sourcing)}</td><td>${esc(x.step_name)}</td><td>${esc(x.task_owner)}</td></tr>`).join('');await loadRecords()}
async function loadVerticalOwners(){
 // Remove the obsolete creator-workload panel from older cached page fragments.
 document.querySelectorAll('#ownership *').forEach(el=>{if(el.children.length===0 && /Supply PR Creator workload/i.test(el.textContent||'')){const panel=el.closest('.panel,section');if(panel && panel!==document.getElementById('ownership'))panel.remove();}});
 let p=filters();let d=await get('/api/vertical-owners?'+p.toString());let html='';
 for(const v of ['CPT','GBS','LB']){
  const rows=d.verticals[v]||[];
  const displayVertical=v==='LB'?'COMMERCIAL':v;
  const visible=[...rows.slice(0,20),...rows.filter(x=>v==='CPT'&&/priyanka/i.test(x.owner)&&!rows.slice(0,20).some(y=>y.owner===x.owner))];
  html+=`<section class="vertical-owner-card"><div class="vertical-owner-head"><b>${displayVertical}</b><span>${fmt((d.vertical_totals||{})[v]||0)} distinct PRs</span></div><div class="owner-subhead">Current task owners</div>${visible.length?visible.map(x=>`<button class="owner-line" type="button" data-vertical="${esc(v)}" data-owner="${esc(x.owner)}" data-filter-value="${esc(x.owner_filter_value||x.owner)}" aria-pressed="false"><span class="owner-identity"><b>${esc(x.owner)}</b><small>${'Avg TAT '+fmt(x.avg_tat)+' days · Max '+fmt(x.max_tat)+' days'}</small></span><strong>${fmt(x.prs)}</strong></button>`).join(''):'<div class="empty">No human task-owner records</div>'}</section>`;
 }
 $('verticalOwnerPanels').innerHTML=html;
 document.querySelectorAll('#verticalOwnerPanels .owner-line').forEach(button=>{
  button.addEventListener('click',()=>filterOwner(button.dataset.vertical,button.dataset.owner,button.dataset.filterValue));
 });
 if(selectedOwnerDrilldown){
  document.querySelectorAll('#verticalOwnerPanels .owner-line').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.owner===selectedOwnerDrilldown.owner&&b.dataset.vertical===selectedOwnerDrilldown.vertical)));
  loadOwnerDrilldown();
 }
 const mapped=['CPT','GBS','LB'].reduce((n,v)=>n+Number((d.vertical_totals||{})[v]||0),0);
 const gap=Math.max(0,Number(d.pending_prs||0)-mapped);
 $('ownerReconcileNote').textContent=gap?`${fmt(mapped)} PRs assigned to CPT / GBS / LB · ${fmt(gap)} PRs need workflow-stage mapping review · ${fmt(d.pending_prs)} total pending PRs.`:`CPT + GBS + LB = ${fmt(mapped)} distinct PRs · reconciled to the overall Pending PR total.`;

}
let selectedCreatorForReport='',creatorDrilldownRequest=0;
function clearCreatorSelection(){
 selectedCreatorForReport='';
 $('creatorReportSelection').textContent='Select a creator bar to view their PRs here and enable the creator-wise Excel report.';
 $('creatorReportExportBtn').disabled=true;
 if($('clearCreatorSelectionBtn'))$('clearCreatorSelectionBtn').hidden=true;
 if($('creatorDrilldownPanel'))$('creatorDrilldownPanel').hidden=true;
 document.querySelectorAll('#creatorBars .barrow').forEach(b=>b.classList.remove('is-selected'));
}
async function filterCreator(alias){selectedCreatorForReport=alias;
 if(selectedCreatorForReport&&selectedCreatorForReport===alias){
  $('creatorReportSelection').textContent=`Selected PR Creator: ${alias} · Includes pending and PO-generated PRs. Click "Export creator report Excel" to download.`;
 }
 $('creatorReportExportBtn').disabled=false;
 if($('clearCreatorSelectionBtn'))$('clearCreatorSelectionBtn').hidden=false;
 document.querySelectorAll('#creatorBars .barrow').forEach(b=>b.classList.toggle('is-selected',b.dataset.dashboardValue===alias));
 const panel=$('creatorDrilldownPanel'),rowsEl=$('creatorDrilldownRows'),statusEl=$('creatorDrilldownStatus');
 if(!panel||!rowsEl||!statusEl)return;
 const req=++creatorDrilldownRequest;
 panel.hidden=false;
 statusEl.textContent=`Loading PRs for ${alias}…`;
 rowsEl.innerHTML='<tr><td colspan="8" class="empty">Loading…</td></tr>';
 try{
  const p=filters(true);
  p.set('pr_creator',alias);
  p.set('q','');
  p.set('limit','50');
  p.set('offset','0');
  p.set('sort_by','tat_desc');
  const d=await get('/api/records?'+p.toString());
  if(req!==creatorDrilldownRequest)return;
  const rows=d.rows||[];
  statusEl.textContent=`Showing ${fmt(rows.length)} of ${fmt(d.total||0)} PRs for ${alias} (Pending + PO generated)`;
  rowsEl.innerHTML=rows.length?rows.map(r=>`<tr>
   <td><span class="link" data-pr-number="${esc(r.pr_number)}">${esc(r.pr_number)}</span></td>
   <td><b>${money(r.pr_value)}</b></td>
   <td>${esc(r.business||'')}<small class="cell-sub">Plant: ${esc(r.plant||'—')}</small></td>
   <td>${esc(r.current_stage||'—')}</td>
   <td>${esc(r.verticals||'—')}</td>
   <td>${esc(r.task_owners||'—')}</td>
   <td>${r.po_numbers?'—':fmt(r.tat_days)}</td>
   <td>${r.po_numbers?`<span class="tag ok">PO created</span><small class="cell-sub">${esc(r.po_numbers)}</small>`:'<span class="tag">Pending</span>'}</td>
  </tr>`).join(''):'<tr><td colspan="8" class="empty">No matching PRs found.</td></tr>';
 }catch(e){
  if(req===creatorDrilldownRequest)statusEl.textContent='Unable to load PRs for this creator. You can still export the Excel report.';
 }
}
let selectedOwnerDrilldown=null,ownerDrilldownPage=0,ownerDrilldownRequest=0;
async function filterOwner(vertical,owner,filterValue){
 selectedOwnerDrilldown={vertical,owner,filterValue:filterValue||owner};
 ownerDrilldownPage=0;
 document.querySelectorAll('#verticalOwnerPanels .owner-line').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.owner===owner&&b.dataset.vertical===vertical)));
 await loadOwnerDrilldown();
}
async function loadOwnerDrilldown(){
 const panel=$('ownerDrilldownPanel'); if(!panel||!selectedOwnerDrilldown)return;
 const selection={...selectedOwnerDrilldown}, request=++ownerDrilldownRequest;
 panel.hidden=false;
 const verticalLabel=selection.vertical==='LB'?'COMMERCIAL':selection.vertical;
 $('ownerDrilldownTitle').textContent=`${selection.owner} · ${verticalLabel}`;
 $('ownerDrilldownMeta').textContent=`PRs currently assigned to ${selection.owner} in ${verticalLabel}. This selection affects only your current dashboard view.`;
 $('ownerDrilldownStatus').textContent='Loading matching PRs…';
 $('ownerDrilldownRows').innerHTML='<tr><td colspan="7" class="empty">Loading…</td></tr>';
 $('ownerDrilldownPageInfo').textContent='';
 $('ownerDrilldownPrev').disabled=true;$('ownerDrilldownNext').disabled=true;
 try{
  const p=filters();
  p.set('vertical',selection.vertical);
  p.set('task_owner',selection.filterValue);
  p.set('limit','50');p.set('offset',String(ownerDrilldownPage*50));p.set('q','');p.set('pending_only','1');
  const d=await get('/api/records?'+p.toString());
  if(request!==ownerDrilldownRequest||!selectedOwnerDrilldown)return;
  const rows=d.rows||[],total=Number(d.total||0),start=total?ownerDrilldownPage*50+1:0,end=ownerDrilldownPage*50+rows.length;
  $('ownerDrilldownStatus').textContent=`${fmt(total)} matching PRs · Filtered by ${verticalLabel} and current task owner`;
  $('ownerDrilldownRows').innerHTML=rows.length?rows.map(r=>`<tr>
   <td><span class="link" data-pr-number="${esc(r.pr_number)}">${esc(r.pr_number)}</span></td>
   <td><b>${money(r.pr_value)}</b></td>
   <td>${esc(r.pr_creator_name||'Not available')}</td>
   <td>${esc(r.plant||'—')}<small class="cell-sub">${esc(r.location||'')}</small></td>
   <td>${esc(r.current_stage||'—')}</td>
   <td>${r.po_numbers?'—':fmt(r.tat_days)+' days'}</td>
   <td>${r.po_numbers?'<span class="tag ok">PO created</span>':'<span class="tag">Pending</span>'}</td>
  </tr>`).join(''):'<tr><td colspan="7" class="empty">No PRs match this owner in the current reporting snapshot.</td></tr>';
  $('ownerDrilldownPageInfo').textContent=total?`Showing ${fmt(start)}–${fmt(end)} of ${fmt(total)}`:'No matching PRs';
  $('ownerDrilldownPrev').disabled=ownerDrilldownPage===0;
  $('ownerDrilldownNext').disabled=(ownerDrilldownPage+1)*50>=total;
 }catch(err){
  if(request!==ownerDrilldownRequest)return;
  $('ownerDrilldownStatus').textContent='Unable to load this owner’s PR list. Please try again.';
  $('ownerDrilldownRows').innerHTML='<tr><td colspan="7" class="empty">Could not retrieve matching PRs.</td></tr>';
 }
}
function clearOwnerDrilldown(){
 ownerDrilldownRequest++;selectedOwnerDrilldown=null;ownerDrilldownPage=0;
 const panel=$('ownerDrilldownPanel');if(panel)panel.hidden=true;
 document.querySelectorAll('#verticalOwnerPanels .owner-line').forEach(b=>b.setAttribute('aria-pressed','false'));
}
async function loadRecords(){let query=$('search').value.trim();let d;if(query){let searchFilters=Object.fromEntries(filters(true).entries());if(selectedCreatorForReport&&!$('searchAllCreators')?.checked)searchFilters.pr_creator=selectedCreatorForReport;d=await postJson('/api/records/search',{q:query,sort_by:$('sortBy').value,filters:searchFilters});}else{let p=filters(true);if(selectedCreatorForReport&&!$('searchAllCreators')?.checked)p.set('pr_creator',selectedCreatorForReport);p.set('q','');p.set('limit',limit);p.set('offset',page*limit);p.set('sort_by',$('sortBy').value);d=await get('/api/records?'+p);}$('resultCount').textContent=fmt(d.total)+' unique PRs';$('pageInfo').textContent=query?`Showing all ${fmt(d.rows.length)} matched PRs from the latest Ariba report`:`Showing ${fmt(page*limit+1)}–${fmt(page*limit+d.rows.length)} of ${fmt(d.total)} PRs`;$('prevBtn').disabled=!!query||page===0;$('nextBtn').disabled=!!query||(page+1)*limit>=d.total;$('records').innerHTML=d.rows.length?d.rows.map(r=>`<tr><td><span class="link" data-pr-number="${esc(r.pr_number)}">${esc(r.pr_number)}</span></td><td><b>${money(r.pr_value)}</b></td><td><strong class="creator-name">${esc(r.pr_creator_name||'Not available')}</strong></td><td>${esc(r.business)}<small class="cell-sub">Plant: ${esc(r.plant)}</small></td><td>${esc(r.current_stage)}</td><td>${esc(r.verticals||'—')}</td><td>${esc(r.task_owners||'—')}</td><td>${r.po_numbers?'—':fmt(r.tat_days)}</td><td>${r.po_numbers?`<span class="tag ok">PO created</span><small class="cell-sub">${esc(r.po_numbers)}</small>`:'<span class="tag">Pending</span>'}</td></tr>`).join(''):'<tr><td colspan="9" class="empty">No matching PRs in the latest Ariba report</td></tr>'}

function dmy(v){if(!v)return '—';const m=String(v).match(/^(\d{4})-(\d{2})-(\d{2})$/);return m?`${m[3]}-${m[2]}-${m[1]}`:String(v)}
function updatePrCoverage(reportDate){const monthNames=['January','February','March','April','May','June','July','August','September','October','November','December'];const m=String(reportDate||'').match(/^(\d{4})-(\d{2})-(\d{2})$/);const through=m&&Number(m[2])>=1&&Number(m[2])<=12?`${monthNames[Number(m[2])-1]} ${m[1]}`:'Awaiting first report';const monthEl=$('coverageThrough'),dateEl=$('coverageLatestDate');if(monthEl)monthEl.textContent=`Data through ${through}`;if(dateEl)dateEl.textContent=m?`${m[3]}-${m[2]}-${m[1]}`:'Awaiting report';}
function startLiveClock(){const el=$('updated');if(!el)return;const tick=()=>{el.textContent=new Intl.DateTimeFormat('en-IN',{timeZone:'Asia/Kolkata',weekday:'short',day:'2-digit',month:'short',year:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:true}).format(new Date())+' IST'};tick();setInterval(tick,1000)}

function movementDepartments(){return [...$('movementDepartmentOptions').querySelectorAll('.movement-sloc-check:checked')].map(x=>x.value)}
function updateMovementDepartmentSummary(){let a=movementDepartments();$('movementDepartmentSummary').textContent=a.length===0?'All Departments':a.length===1?a[0]:`${a.length} departments selected`}
async function loadMovementDepartments(){
 const data=await get('/api/department-options?scope=all&pr_prefix=supply');
 const groups=data.departments||[];
 const box=$('movementDepartmentOptions');
 box.innerHTML=groups.map((g,i)=>{
   const gid='movement-dept-'+i;
   const children=g.storage_locations.map(loc=>`<label class="multi-option movement-sloc-option" data-sloc="${esc(loc)}"><input type="checkbox" class="movement-sloc-check" value="${esc(loc)}"><span>${esc(loc)}</span></label>`).join('');
   return `<div class="movement-dept-group" data-dept-group="${esc(g.label.toLowerCase())}">
     <div class="movement-dept-parent">
       <button type="button" class="movement-dept-expand" data-expand="${gid}" aria-label="Expand ${esc(g.label)}">▸</button>
       <label class="movement-dept-parent-label"><input type="checkbox" class="movement-dept-check" data-dept-index="${i}"><strong>${esc(g.label)}</strong><span class="movement-dept-count">${g.storage_locations.length} SLoc${g.storage_locations.length===1?'':'s'}</span></label>
     </div>
     <div class="movement-dept-children" id="${gid}" hidden>${children}</div>
   </div>`;
 }).join('');
 function syncParentChecks(){
   box.querySelectorAll('.movement-dept-group').forEach(group=>{
     const children=[...group.querySelectorAll('.movement-sloc-check')];
     const parent=group.querySelector('.movement-dept-check');
     const count=children.filter(x=>x.checked).length;
     parent.checked=children.length>0&&count===children.length;
     parent.indeterminate=count>0&&count<children.length;
   });
 }
 function refreshMovementSelection(){syncParentChecks();updateMovementDepartmentSummary();}
 $('movementDepartmentSearch').oninput=e=>{
   const q=e.target.value.toLowerCase();
   box.querySelectorAll('.movement-dept-group').forEach(group=>{
     const matches=group.dataset.deptGroup.includes(q)||[...group.querySelectorAll('.movement-sloc-option')].some(x=>x.textContent.toLowerCase().includes(q));
     group.style.display=matches?'block':'none';
     group.querySelectorAll('.movement-sloc-option').forEach(x=>x.style.display=(!q||group.dataset.deptGroup.includes(q)||x.textContent.toLowerCase().includes(q))?'flex':'none');
   });
 };
 box.querySelectorAll('[data-expand]').forEach(btn=>btn.onclick=()=>{
   const target=$(btn.dataset.expand),opening=target.hidden;target.hidden=!opening;btn.textContent=opening?'▾':'▸';
 });
 box.querySelectorAll('.movement-dept-check').forEach(parent=>parent.onchange=()=>{
   const group=parent.closest('.movement-dept-group');
   group.querySelectorAll('.movement-sloc-check').forEach(x=>x.checked=parent.checked);
   refreshMovementSelection();compare(false);
 });
 box.querySelectorAll('.movement-sloc-check').forEach(child=>child.onchange=()=>{refreshMovementSelection();compare(false);});
 $('movementDepartmentAll').onclick=()=>{
   box.querySelectorAll('.movement-sloc-check').forEach(x=>x.checked=true);
   box.querySelectorAll('.movement-dept-children').forEach(x=>x.hidden=false);
   box.querySelectorAll('.movement-dept-expand').forEach(x=>x.textContent='▾');
   refreshMovementSelection();compare(false);
 };
 $('movementDepartmentClear').onclick=()=>{
   box.querySelectorAll('.movement-sloc-check,.movement-dept-check').forEach(x=>{x.checked=false;x.indeterminate=false;});
   refreshMovementSelection();compare(false);
 };
 refreshMovementSelection();
}

let movementCompareRequestId=0;
async function compare(weekly=false){
 const requestId=++movementCompareRequestId;
 try{
  // Keep the last successful comparison visible while a new request is running.
  const summary=$('movementSummary'), table=$('movementTable');
  const status=summary.querySelector('.movement-loading-status');
  if(status)status.textContent='Updating comparison… previous results remain visible.';
  else summary.insertAdjacentHTML('beforeend','<div class="movement-loading-status smallnote">Updating comparison… previous results remain visible.</div>');
  let mp=filters();
  if(!weekly){mp.set('from_date',$('fromDate').value);mp.set('to_date',$('toDate').value)}
  let prRaw=$('comparePRs').value.trim(), d;
  if(prRaw){
   let prList=[...new Set(prRaw.split(/[\s,;|]+/).map(x=>x.trim()).filter(Boolean))];
   d=await postJson('/api/movement/compare',{from_date:$('fromDate').value,to_date:$('toDate').value,pr_numbers:prList,storage_locations:movementDepartments()});
  }else{
   mp.set('storage_location',movementDepartments().join('|'));d=await get('/api/movement?'+mp.toString());
  }
  // A slow response from an earlier filter/date selection must never overwrite
  // the result for the user's latest selection.
  if(requestId!==movementCompareRequestId)return;
  if(!d.available){
   summary.innerHTML=`<div class="empty">${esc(d.message||'Comparison is not available for the selected reports.')}</div>`;
   table.innerHTML='';return;
  }
  const entries=Object.entries(d.counts||{}).sort((a,b)=>b[1]-a[1]);
  const diagnostics=d.diagnostics||{};
  const noResults=d.items.length===0;
  let emptyReason='No PRs matched the selected comparison scope.';
  if(noResults){
   if(!diagnostics.from_pending_task_rows_before_department_filter&&!diagnostics.to_pending_task_rows_before_department_filter&&!diagnostics.from_po_pr_count&&!diagnostics.to_po_pr_count){
    emptyReason='No eligible pending-task or PO records were found in either selected report snapshot. Check that both report imports completed successfully.';
   }else if(!diagnostics.from_pending_task_rows_in_selected_cohort&&!diagnostics.to_pending_task_rows_in_selected_cohort&&!diagnostics.from_po_pr_count&&!diagnostics.to_po_pr_count){
    emptyReason='Records exist in the selected reports, but none match the current company, plant, location or department filters. Clear comparison filters and try again.';
   }else{
    emptyReason='No PR-level movement rows were produced for this comparison. Check the selected report dates and filters, then retry.';
   }
  }
  summary.innerHTML=`<div class="movement-result-head"><div><b>${dmy(d.from_date)} <span>→</span> ${dmy(d.to_date)}</b><div class="smallnote">Comparison results · ${weekly?'Default weekly period':'Selected report dates'}</div></div><span class="tag ${noResults?'na':'ok'}">${prRaw?`${fmt(d.input_count)} entered · ${fmt(d.matched_count)} found · ${fmt(d.not_found_count)} not found`:`${fmt(d.items.length)} PRs assessed`}</span></div>${noResults?`<div class="empty movement-empty-reason">${esc(emptyReason)}</div>`:''}<div class="movement-kpis">${entries.map(([k,v])=>`<div class="movement-kpi-card"><b>${fmt(v)}</b><span>${esc(k)}</span></div>`).join('')}</div>`;
  let shown=prRaw?d.items:d.items.filter(x=>x.movement!=='No movement').slice(0,500);
  table.innerHTML=shown.length?`<div class="tablewrap"><table><thead><tr><th>PR number</th><th>PR Creator Name</th><th>Movement</th><th>Previous vertical</th><th>Current vertical</th><th>Previous stage</th><th>Current stage</th><th>PO Number</th><th>Previous task owner</th><th>Current task owner</th></tr></thead><tbody>${shown.map(x=>`<tr><td><span class="link" data-pr-number="${esc(x.pr_number)}">${esc(x.pr_number)}</span></td><td>${esc(x.pr_creator_name||'Not available')}</td><td>${esc(x.movement)}</td><td><b>${esc(x.last_verticals||'—')}</b></td><td><b>${esc(x.current_verticals||'—')}</b></td><td>${esc(x.last_stage||'—')}</td><td>${esc(x.current_stage||'—')}</td><td>${esc(x.po_numbers||'—')}</td><td>${esc(x.previous_task_owners||'—')}</td><td>${esc(x.current_task_owners||'—')}</td></tr>`).join('')}</tbody></table></div><div class="statusline"><span>${prRaw?`All ${fmt(d.input_count)} unique entered PR numbers are listed. “Not found” means absent from both selected report snapshots.`:'Showing up to 500 changed / review PRs; movement classification is PR-level.'}</span><span>Multiple sourcing groups are flagged for review, not counted as a transfer.</span></div>`:`<div class="empty">No movement rows to display for this selection.</div>`;
 }catch(e){
  if(requestId!==movementCompareRequestId)return;
  const summary=$('movementSummary');
  summary.insertAdjacentHTML('beforeend',`<div class="empty movement-error">Comparison could not be completed: ${esc(e&&e.message?e.message:String(e))}. Previous successful results, if any, have been retained. Please retry.</div>`);
  console.error('Movement comparison failed',e);
 }
}
let tatGuideData=[];async function openTatGuide(){ $('tatGuideModal').classList.add('open');$('tatGuideTitle').textContent='TAT Status · Task-wise breakdown';$('tatGuideSummary').textContent='Loading task-wise SLA counts for the current dashboard filters…';$('tatGuideRows').innerHTML='<tr><td colspan="5" class="empty">Loading…</td></tr>';try{const d=await get('/api/summary?'+filters().toString());tatGuideData=d.tat_sla_breakdown||[];renderTatGuide()}catch(e){$('tatGuideSummary').textContent='Unable to load TAT guide. Please refresh and try again.';$('tatGuideRows').innerHTML='<tr><td colspan="5" class="empty">TAT guide unavailable.</td></tr>';console.error(e)}}function renderTatGuide(){const out=tatGuideData.reduce((a,x)=>a+(x.out||0),0),within=tatGuideData.reduce((a,x)=>a+(x.within||0),0),unconfigured=tatGuideData.reduce((a,x)=>a+(x.unconfigured||0),0);$('tatGuideTitle').textContent='TAT Status · Task-wise breakdown';$('tatGuideSummary').innerHTML=`<b>${fmt(out+within)} classified PRs</b>: ${fmt(out)} Out of TAT and ${fmt(within)} Within TAT. ${fmt(unconfigured)} PRs are in stages without a configured SLA and are excluded from the classified totals.`;const rows=tatGuideData.filter(x=>x.allowed_days!==null&&(x.out>0||x.within>0));$('tatGuideRows').innerHTML=rows.length?rows.map(x=>`<tr><td><b>${esc(x.stage)}</b> <span class="smallnote">(${esc(x.code)})</span></td><td>${fmt(x.allowed_days)} days</td><td>${fmt(x.total)}</td><td><span class="tag ${x.out?'':'ok'}">${fmt(x.out)}</span></td><td><span class="tag ok">${fmt(x.within)}</span></td></tr>`).join(''):'<tr><td colspan="5" class="empty">No configured-SLA PRs under the current filters.</td></tr>';const unknown=tatGuideData.filter(x=>x.allowed_days===null);if(unknown.length)$('tatGuideRows').innerHTML+=unknown.map(x=>`<tr><td><b>${esc(x.stage)}</b> <span class="smallnote">(${esc(x.code)})</span></td><td><span class="tag na">Not configured</span></td><td>${fmt(x.total)}</td><td>—</td><td>—</td></tr>`).join('')}async function openUnmappedPrs(){const modal=$('unmappedPrModal');modal.classList.add('open');$('unmappedPrRows').innerHTML='<tr><td colspan="9" class="empty">Loading…</td></tr>';$('unmappedPrMeta').textContent='Loading current pending PRs…';try{const d=await get('/api/unmapped-prs?'+filters().toString());$('unmappedPrMeta').textContent=`Report date: ${dmy(d.report_date)} · ${fmt(d.total)} distinct pending PRs`;$('unmappedPrRows').innerHTML=d.items.length?d.items.map(x=>`<tr><td><span class="link" data-pr-number="${esc(x.pr_number)}">${esc(x.pr_number)}</span></td><td>${esc(x.pr_creator_name||'Not available')}</td><td>${esc(x.step_name||'Not specified')}</td><td>${esc(x.task_owner||'Unassigned')}</td><td>${esc(x.storage_location||'Not mapped')}</td><td>${esc(x.plant||'')}</td><td>${esc(x.task_start_date||'')}</td><td>${fmt(x.tat_days)}</td><td>${money(x.pr_value)}</td></tr>`).join(''):'<tr><td colspan="9" class="empty">No 1.A or unconfigured-SLA pending PRs under the current filters.</td></tr>'}catch(e){$('unmappedPrMeta').textContent='Unable to load unmapped PRs.';$('unmappedPrRows').innerHTML='<tr><td colspan="9" class="empty">Unable to load PR details. Please retry.</td></tr>';console.error(e)}}function closeUnmappedPrs(){$('unmappedPrModal').classList.remove('open')}
const unmappedExportButton=$('unmappedPrExportBtn');if(unmappedExportButton)unmappedExportButton.onclick=()=>{const u=JSON.parse(sessionStorage.getItem('jswUserSession')||'{}');if(!['SUPER_ADMIN','ALL_DEPARTMENT'].includes(u.role))return;window.location='/api/unmapped-prs.xlsx?'+filters().toString()};function closeTatGuide(){$('tatGuideModal').classList.remove('open')}
async function showPR(pr){$('modalTitle').textContent='PR '+pr;$('modalBody').innerHTML='<div class="loading-inline">Loading PR details…</div>';$('modal').classList.add('open');try{let d=await get('/api/pr/'+encodeURIComponent(pr));$('modalTitle').textContent='PR '+pr;let h=`<div class="pr-meta-cards"><div class="pr-creator-card"><span>PR CREATOR NAME</span><strong>${esc(d.pr_creator_name||'Not available in source report')}</strong></div><div class="pr-creator-card"><span>CURRENT TASK OWNER</span><strong>${esc(d.task_owner_summary||'No active task owner')}</strong></div></div>`;const description=d.procurement_metadata?.description||'Not available in source report';h+=`<section class="pr-description-card"><span>MATERIAL DESCRIPTION</span><strong>${esc(description)}</strong></section>`;if(d.pending_tasks.length){h+='<h3>Current pending task rows</h3><div class="tablewrap"><table><tr><th>PR Creator Name</th><th>Stage</th><th>Sourcing</th><th>Department</th><th>Task owner</th><th>Start date</th><th>TAT status</th><th>TAT days</th><th>State</th></tr>'+d.pending_tasks.map(x=>`<tr><td><strong class="creator-name">${esc(d.pr_creator_name||x.pr_creator_name||'Not available')}</strong></td><td>${esc(x.step_name)}</td><td>${esc(x.sourcing)}</td><td>${esc(x.storage_location)}</td><td>${esc(x.task_owner)}</td><td>${esc(x.task_start_date)}</td><td>${esc(x.tat_status)}</td><td>${fmt(x.tat_days)}</td><td>${esc(x.state)}</td></tr>`).join('')+'</table></div>'}if(d.po_records.length){h+='<h3 style="margin-top:18px">PO records in latest report</h3><div class="tablewrap"><table><tr><th>PR Creator Name</th><th>PO number</th><th>PO date</th><th>PO creator</th><th>State</th><th>PR value</th></tr>'+d.po_records.map(x=>`<tr><td><strong class="creator-name">${esc(d.pr_creator_name||x.pr_creator_name||'Not available')}</strong></td><td>${esc(x.po_number)}</td><td>${esc(x.po_date)}</td><td>${esc(x.po_creator)}</td><td>${esc(x.state)}</td><td>${money(x.pr_value)}</td></tr>`).join('')+'</table></div>'}h+='<h3 style="margin-top:18px">Snapshot history (last 15 days)</h3>'+d.history.map(x=>`<div style="padding:10px 0;border-bottom:1px solid #e5ebf1"><b>${dmy(x.report_date)}</b><div class="smallnote">${x.tasks.length} pending task row(s) · ${x.pos.length} PO row(s)</div>${x.tasks.map(t=>`<div class="smallnote">${esc(t.step_name)} · ${esc(t.sourcing)} · ${esc(t.task_owner)} · ${esc(t.tat_status)} (${fmt(t.tat_days)} days)</div>`).join('')}${x.pos.map(p=>`<div class="smallnote">PO ${esc(p.po_number)} · ${esc(p.po_date)} · ${esc(p.po_creator)}</div>`).join('')}</div>`).join('');$('modalBody').innerHTML=h}catch(e){$('modalBody').innerHTML='<div class="empty">Unable to load PR details. Please retry.</div>';console.error('PR detail load failed',e)}}function closeModal(){$('modal').classList.remove('open')}
function markFiltersPending(){const b=$('applyDashboardFilters');if(b){b.classList.add('pending');b.textContent='Apply Filters • Changes pending';}}
$('prPrefix').addEventListener('change',async()=>{filterTouched.procurement_vertical=true;for(const k of ['business','location','plant']){clearMulti(k);filterTouched[k]=false;}if($('prPrefix').value==='supply'){let f=await get('/api/filters?scope=focus&pr_prefix=supply');for(const k of ['business','location','plant'])populateMulti(k,(f[k]||[]).map(x=>({...x,default:false})));}updateViewContext();markFiltersPending()});
$('scope').addEventListener('change',async()=>{for(const k of ['business','location','plant']){clearMulti(k);filterTouched[k]=false;}markFiltersPending()});
filterKeys.filter(k=>k!=='vertical').forEach(k=>$(k+'Options').addEventListener('change',async()=>{updateMulti(k);markFiltersPending()}));
document.querySelectorAll('[data-select-all]').forEach(b=>b.onclick=async()=>{let k=b.dataset.selectAll;if(k==='vertical')return;document.querySelectorAll(`#${k}Options input`).forEach(x=>{if(x.closest('label').style.display!=='none')x.checked=true});updateMulti(k);markFiltersPending()});
document.querySelectorAll('[data-clear]').forEach(b=>b.onclick=async()=>{let k=b.dataset.clear;if(k==='vertical')return;clearMulti(k);markFiltersPending()});
document.querySelectorAll('.multi-options').forEach(box=>box.addEventListener('change',e=>{let k=box.id.replace('Options','');filterTouched[k]=true;updateMulti(k)}));document.querySelectorAll('[data-clear]').forEach(b=>b.addEventListener('click',()=>{filterTouched[b.dataset.clear]=true}));document.querySelectorAll('[data-select-all]').forEach(b=>b.addEventListener('click',()=>{filterTouched[b.dataset.selectAll]=true}));
$('applyDashboardFilters').onclick=async()=>{page=0;updateViewContext();syncMovementDepartmentsFromDashboard();let b=$('applyDashboardFilters');b.disabled=true;b.textContent='Applying…';try{await Promise.all([refresh(),compare(false)]);b.classList.remove('pending');$('filterSelectionHint').textContent='Filters applied to dashboard, charts, tables and exports.'}catch(e){console.error('Filter apply failed',e)}finally{b.disabled=false;b.textContent='Apply Filters'}};
$('resetDashboardFilters').onclick=async()=>{$('scope').value='focus';$('prPrefix').value='supply';for(const k of filterKeys){filterTouched[k]=false;clearMulti(k)}filterTouched.procurement_vertical=false;updateViewContext();for(const k of filterKeys)updateMulti(k);$('filterSelectionHint').textContent='Default Supply filters restored.';const b=$('applyDashboardFilters');b.disabled=true;b.textContent='Applying…';try{await Promise.all([refresh(),compare(true)]);b.classList.remove('pending')}catch(e){console.error('Filter reset failed',e)}finally{b.disabled=false;b.textContent='Apply Filters'}};
// Quick location buttons only narrow the current user's view; they never alter shared defaults.
document.querySelectorAll('[data-quick-location]').forEach(btn=>btn.addEventListener('click',()=>applyQuickLocation(btn.dataset.quickLocation).catch(e=>{console.error(e);$('locationQuickStatus').textContent='Could not apply location selection.'})));
if($('resetQuickLocation'))$('resetQuickLocation').addEventListener('click',resetQuickLocation);

$('sortBy').addEventListener('change',()=>{page=0;loadRecords()});$('searchBtn').onclick=()=>{page=0;loadRecords()};$('search').addEventListener('keydown',e=>{if(e.key==='Enter')$('searchBtn').click()});$('resetBtn').onclick=async()=>{selectedCreatorForReport='';if($('creatorReportSelection'))$('creatorReportSelection').textContent='No PR Creator selected';$('search').value='';$('scope').value='focus';$('prPrefix').value='supply';applyDefaults();filterTouched.storage_location=false;clearMulti('storage_location');await loadDepartmentOptions();syncMovementDepartmentsFromDashboard();page=0;updateViewContext();await Promise.all([refresh(),compare(false)]);$('pageInfo').textContent='Showing the current default PR list';};$('weeklyExportBtn').onclick=()=>{let p=filters();p.set('from_date',$('fromDate').value);p.set('to_date',$('toDate').value);let prs=$('comparePRs').value.trim();if(prs)p.set('pr_numbers',prs);p.set('storage_location',movementDepartments().join('|'));location.href='/api/weekly-followup.xlsx?'+p.toString()};$('compareBtn').onclick=()=>compare(false);$('compareSelectedBtn').onclick=()=>compare(false);$('clearCompareBtn').onclick=()=>{$('comparePRs').value='';$('movementDepartmentOptions').querySelectorAll('input').forEach(o=>o.checked=false);updateMovementDepartmentSummary();compare(false)};
$('prevBtn').onclick=()=>{page=Math.max(0,page-1);loadRecords()};$('nextBtn').onclick=()=>{page++;loadRecords()};
$('clearOwnerDrilldown').onclick=clearOwnerDrilldown;
$('ownerDrilldownExport').onclick=()=>{if(!selectedOwnerDrilldown)return;const p=filters(true);p.set('vertical',selectedOwnerDrilldown.vertical);p.set('task_owner',selectedOwnerDrilldown.filterValue);p.set('q','');p.set('sort_by','tat_desc');window.location='/api/vertical-owner-export.xlsx?'+p.toString()};
$('exportAllVerticalsBtn').onclick=()=>{const p=filters(true);p.delete('vertical');p.delete('task_owner');p.set('q','');p.set('sort_by','tat_desc');window.location='/api/vertical-workload-export.xlsx?'+p.toString()};
for(const [btnId,vert] of [['exportCptVerticalBtn','CPT'],['exportGbsVerticalBtn','GBS'],['exportCommercialVerticalBtn','LB']]){
 const el=$(btnId);
 if(el)el.onclick=()=>{const p=filters(true);p.set('vertical',vert);p.delete('task_owner');p.set('q','');p.set('sort_by','tat_desc');window.location='/api/vertical-owner-export.xlsx?'+p.toString()};
}
$('ownerDrilldownPrev').onclick=()=>{if(ownerDrilldownPage>0){ownerDrilldownPage--;loadOwnerDrilldown()}};
$('ownerDrilldownNext').onclick=()=>{ownerDrilldownPage++;loadOwnerDrilldown()};
$('creatorReportExportBtn').onclick=()=>{if(!selectedCreatorForReport)return;let p=new URLSearchParams();p.set('creator',selectedCreatorForReport);p.set('scope',$('scope').value);p.set('pr_prefix',$('prPrefix').value);window.location='/api/creator-report.xlsx?'+p.toString()};
if($('clearCreatorSelectionBtn'))$('clearCreatorSelectionBtn').onclick=clearCreatorSelection;
$('exportExcelBtn').onclick=()=>{let p=filters(true);if(selectedCreatorForReport&&!$('searchAllCreators')?.checked)p.set('pr_creator',selectedCreatorForReport);p.set('q',$('search').value.trim());p.set('sort_by',$('sortBy').value);window.location='/api/export.xlsx?'+p.toString()};$('clearStorageBtn').onclick=async()=>{clearMulti('storage_location');filterTouched.storage_location=true;updateMulti('storage_location');updateDepartmentStorageSelectionCount();syncMovementDepartmentsFromDashboard();page=0;const b=$('applyDashboardFilters');if(b){b.disabled=true;b.textContent='Applying…'}try{await Promise.all([refresh(),compare(false)]);const h=$('filterSelectionHint');if(h)h.textContent='Department filter cleared; all departments in the current scope are displayed.'}finally{if(b){b.disabled=false;b.textContent='Apply Filters'}}};$('clearDepartmentStorageSelection').onclick=()=>{clearMulti('storage_location');filterTouched.storage_location=true;updateMulti('storage_location');updateDepartmentStorageSelectionCount();markFiltersPending();};$('applyDepartmentStorageSelection').onclick=applyDepartmentStorageSelection;$('settingsResetBtn').onclick=async()=>{supplySettings={vertical:'supply',business:['JSW Steel Ltd.','JSW Green Steel Ltd.'],locations:['Dolvi','Salav','Anjar Gujrat'],plants:['1007','1020','1021','1029','1811','9041','9042'],creators:['Gourav Kulaste','Gunasree Addanki','Hiranmayi Toutam','Kunwar Adhiraj Singh','Mahesh V Todkar','Priyanka K Yengandalwar','Roydane Viegas','Sayali Temkar','Tejas Narsale','Vandhana Karri','Yuti Rajurkar','Vivek Sawant','Pooja Patil']};await persistSupplySettings();renderSupplySettings();$('scope').value='focus';applyDefaults();updateViewContext();page=0;refresh()};
async function persistSupplySettings(){let r=await fetch('/api/dashboard-settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(supplySettings)});if(!r.ok)throw Error(await r.text());supplySettings=await r.json();return supplySettings}
function renderSupplySettings(){if(!$('settingBusinesses'))return;$('settingBusinesses').value=(supplySettings.business||[]).join(', ');$('settingLocations').value=(supplySettings.locations||[]).join(', ');$('supplyPlantSettingsList').innerHTML=(supplySettings.plants||[]).map((n,i)=>`<div class="settings-creator-chip"><span>${esc(n)}</span><button type="button" data-remove-plant="${i}" aria-label="Remove plant ${esc(n)}">×</button></div>`).join('');$('supplyCreatorSettingsList').innerHTML=(supplySettings.creators||[]).map((n,i)=>`<div class="settings-creator-chip"><span>${esc(n)}</span><button type="button" data-remove-creator="${i}" aria-label="Remove ${esc(n)}">×</button></div>`).join('');$('settingsSaveStatus').textContent=`${supplySettings.creators.length} configured default creators`;}
$('addSupplyCreator').onclick=()=>{let v=$('newSupplyCreator').value.trim();if(!v)return;if(!supplySettings.creators.some(x=>x.toLowerCase()===v.toLowerCase()))supplySettings.creators.push(v);$('newSupplyCreator').value='';renderSupplySettings()};$('addSupplyPlant').onclick=()=>{let v=$('newSupplyPlant').value.trim();if(!v)return;if(!supplySettings.plants.some(x=>x.toLowerCase()===v.toLowerCase()))supplySettings.plants.push(v);$('newSupplyPlant').value='';renderSupplySettings()};$('newSupplyPlant').addEventListener('keydown',e=>{if(e.key==='Enter')$('addSupplyPlant').click()});$('supplyPlantSettingsList').addEventListener('click',e=>{let b=e.target.closest('[data-remove-plant]');if(b){supplySettings.plants.splice(Number(b.dataset.removePlant),1);renderSupplySettings()}});$('newSupplyCreator').addEventListener('keydown',e=>{if(e.key==='Enter')$('addSupplyCreator').click()});$('supplyCreatorSettingsList').addEventListener('click',e=>{let b=e.target.closest('[data-remove-creator]');if(b){supplySettings.creators.splice(Number(b.dataset.removeCreator),1);renderSupplySettings()}});$('saveSupplyDefaults').onclick=async()=>{supplySettings.business=$('settingBusinesses').value.split(',').map(x=>x.trim()).filter(Boolean);supplySettings.locations=$('settingLocations').value.split(',').map(x=>x.trim()).filter(Boolean);supplySettings.plants=[...supplySettings.plants];try{await persistSupplySettings();renderSupplySettings();$('settingsSaveStatus').textContent='Saved successfully';applyDefaults();updateViewContext();page=0;refresh()}catch(e){alert('Unable to save defaults: '+e.message)}};
window.loadEmergencyCases=async function(){
 const rowsEl=$('emergencyRows'),metaEl=$('emergencyMeta');
 if(!rowsEl)return;
 rowsEl.innerHTML='<tr><td colspan="10" class="empty">Loading emergency cases…</td></tr>';
 const p=new URLSearchParams();
 const q=($('emergencySearch')?.value||'').trim();
 const dept=$('emergencyDepartment')?.value||'';
 const st=$('emergencyStatus')?.value||'';
 if(q)p.set('q',q);
 if(dept)p.set('department',dept);
 if(st)p.set('status',st);
 try{
  const d=await get('/api/emergency-cases?'+p.toString());
  if($('emergencyTotal'))$('emergencyTotal').textContent=fmt(d.total||0);
  if($('emergencyCompleted'))$('emergencyCompleted').textContent=fmt(d.completed||0);
  if($('emergencyPending'))$('emergencyPending').textContent=fmt(d.pending||0);
  if($('emergencyValue'))$('emergencyValue').textContent=money(d.total_value||0);
  if($('emergencyTotalValue'))$('emergencyTotalValue').textContent=money(d.total_value||0);
  if($('emergencyCompletedValue'))$('emergencyCompletedValue').textContent=money(d.completed_value||0);
  if($('emergencyPendingValue'))$('emergencyPendingValue').textContent=money(d.pending_value||0);
  const deptSel=$('emergencyDepartment');
  const u=JSON.parse(sessionStorage.getItem('jswUserSession')||'{}');
  if(deptSel){
   if(u.role==='USER_DEPARTMENT'){deptSel.hidden=true;deptSel.value='';}
   else{
    deptSel.hidden=false;
    if(deptSel.options.length<=1&&(d.departments||[]).length){
     deptSel.innerHTML='<option value="">All Departments</option>'+d.departments.map(x=>`<option value="${esc(x)}">${esc(x)}</option>`).join('');
     if(dept)deptSel.value=dept;
    }
   }
  }
  const stSel=$('emergencyStatus');
  if(stSel&&stSel.options.length<=1&&(d.statuses||[]).length){
   stSel.innerHTML='<option value="">All Statuses</option>'+d.statuses.map(x=>`<option value="${esc(x)}">${esc(x)}</option>`).join('');
   if(st)stSel.value=st;
  }
  if(metaEl)metaEl.textContent=`Showing ${fmt((d.rows||[]).length)} of ${fmt(d.total||0)} emergency records`+(u.role==='USER_DEPARTMENT'&&u.department?` · Department scope: ${u.department}`:'');
  rowsEl.innerHTML=(d.rows||[]).length?d.rows.map(r=>{
   const done=String(r.current_status||'').trim().toLowerCase()==='completed';
   return `<tr>
    <td>${esc(r.s_no??'—')}</td>
    <td class="emg-prr">${esc(r.prr||'—')}</td>
    <td class="emg-pr"><b>${esc(r.pr||'—')}</b></td>
    <td><b>${esc(r.pr_creator_name||'—')}</b><small class="cell-sub">${esc(r.prr_date||'—')}</small></td>
    <td class="emg-date">${esc(r.pr_release_date||'—')}</td>
    <td>${esc(r.requisitioner_name||'—')}</td>
    <td><span class="emg-dept-pill">${esc(r.department||'Unmapped')}</span><small class="cell-sub">${esc(r.storage_location||'—')} · Plant ${esc(r.plant||'—')}</small></td>
    <td class="pr-description-cell"><b>${esc(r.material_code||'—')}</b><small class="cell-sub">${esc(r.material_description||'—')}</small></td>
    <td class="emg-num">${r.pr_qty!=null?fmt(r.pr_qty):'—'}</td>
    <td class="emg-val"><b>${money(r.pr_value||0)}</b></td>
    <td>${r.po_number?`<b class="emg-po">${esc(r.po_number)}</b><small class="cell-sub">${esc(r.po_status||'')} ${r.po_date?'· '+esc(r.po_date):''}</small>`:`<span class="smallnote">${esc(r.po_status||'Pending')}</span>`}</td>
    <td>${r.vendor_name?`<b>${esc(r.vendor_name)}</b><small class="cell-sub">${esc(r.vendor||'')}</small>`:'—'}</td>
    <td><span class="tag ${done?'ok':''}">${esc(r.current_status||'—')}</span></td>
   </tr>`;
  }).join(''):'<tr><td colspan="13" class="empty">No emergency cases found in your authorized scope.</td></tr>';
 }catch(e){
  if(metaEl)metaEl.textContent='Unable to load emergency cases.';
  rowsEl.innerHTML='<tr><td colspan="13" class="empty">Unable to load emergency cases.</td></tr>';
 }
};
if($('applyEmergencyBtn'))$('applyEmergencyBtn').onclick=()=>window.loadEmergencyCases();
if($('clearEmergencyBtn'))$('clearEmergencyBtn').onclick=()=>{if($('emergencySearch'))$('emergencySearch').value='';if($('emergencyDepartment'))$('emergencyDepartment').value='';if($('emergencyStatus'))$('emergencyStatus').value='';window.loadEmergencyCases();};
if($('emergencyDepartment'))$('emergencyDepartment').onchange=()=>window.loadEmergencyCases();
if($('emergencyStatus'))$('emergencyStatus').onchange=()=>window.loadEmergencyCases();
if($('refreshEmergencyBtn'))$('refreshEmergencyBtn').onclick=()=>window.loadEmergencyCases();
if($('emergencySearch'))$('emergencySearch').addEventListener('keydown',e=>{if(e.key==='Enter')window.loadEmergencyCases();});
if($('exportEmergencyBtn'))$('exportEmergencyBtn').onclick=()=>{
 const p=new URLSearchParams();
 const q=($('emergencySearch')?.value||'').trim();
 const dept=$('emergencyDepartment')?.value||'';
 const st=$('emergencyStatus')?.value||'';
 if(q)p.set('q',q);
 if(dept)p.set('department',dept);
 if(st)p.set('status',st);
 window.location='/api/emergency-cases.xlsx?'+p.toString();
};
init();


/* ===== Existing dashboard scripts, preserved in original order ===== */

// Plant 1007-only department manager. Other plants are deliberately excluded.
let plant1007Map={items:[],departments:[]},plant1007Selected=new Set();
async function loadPlant1007Mapping(){
 const d=await get('/api/plant/1007/department-mapping');plant1007Map=d;
 const q=($('plant1007LocationSearch')?.value||'').trim().toLowerCase();
 const groups={};for(const x of d.items||[]){const dept=x.department||'Plant 1007 — Unassigned';if(!q||x.storage_location.toLowerCase().includes(q)||dept.toLowerCase().includes(q))(groups[dept]??=[]).push(x)}
 $('plant1007MappingGroups').innerHTML=Object.entries(groups).sort((a,b)=>a[0].localeCompare(b[0])).map(([dept,items])=>`<div class="department-map-card"><div class="department-map-head"><span>${esc(dept)}</span><span>${items.length} location(s)</span></div>${items.sort((a,b)=>a.storage_location.localeCompare(b.storage_location)).map(x=>`<div class="department-map-row"><label style="display:flex;align-items:center;gap:10px;flex:1"><input type="checkbox" data-plant1007-select="${esc(x.storage_location)}" ${plant1007Selected.has(x.storage_location)?'checked':''} style="width:auto"> <span>${esc(x.storage_location)}</span></label><span class="smallnote">${fmt(x.distinct_prs)} PRs</span>${x.department?`<button type="button" class="department-map-remove" data-plant1007-remove="${esc(x.storage_location)}">Remove</button>`:''}</div>`).join('')}</div>`).join('')||'<div class="department-map-empty">No Plant 1007 storage locations match this search.</div>';
 $('plant1007MappingStatus').textContent=`Plant 1007 · ${d.items.length} storage locations · ${d.departments.length} departments`;$('plant1007SelectionCount').textContent=`${plant1007Selected.size} storage location(s) selected. Other plants are not affected.`;
}
async function savePlant1007Assignments(assignments){$('plant1007MappingStatus').textContent='Saving…';await postJson('/api/plant/1007/department-mapping',{assignments,departments:plant1007Map.departments||[]});plant1007Selected.clear();await loadPlant1007Mapping();await loadDepartmentOptions();await refresh();}
$('plant1007MappingGroups')?.addEventListener('change',e=>{const cb=e.target.closest('[data-plant1007-select]');if(!cb)return;const v=cb.dataset.plant1007Select;if(cb.checked)plant1007Selected.add(v);else plant1007Selected.delete(v);$('plant1007SelectionCount').textContent=`${plant1007Selected.size} storage location(s) selected. Other plants are not affected.`});
$('plant1007LocationSearch')?.addEventListener('input',loadPlant1007Mapping);
$('plant1007CreateDepartment')?.addEventListener('click',async()=>{const v=$('plant1007NewDepartment').value.trim();if(!v){alert('Enter a department name first.');return}if(plant1007Map.departments.some(x=>x.toLowerCase()===v.toLowerCase())){alert('This department already exists.');return}try{await postJson('/api/plant/1007/department-mapping',{assignments:Object.fromEntries(plant1007Map.items.filter(x=>x.department).map(x=>[x.storage_location,x.department])),departments:[...plant1007Map.departments,v]});await loadPlant1007Mapping();$('plant1007MappingStatus').textContent=`Department “${v}” created for Plant 1007`;}catch(e){alert('Unable to create department: '+e.message)}});
$('plant1007AssignSelected')?.addEventListener('click',async()=>{const dept=$('plant1007NewDepartment').value.trim();if(!dept){alert('Enter or create a department name first.');return}if(!plant1007Selected.size){alert('Select one or more Plant 1007 storage locations.');return}const assignments={};for(const x of plant1007Map.items){if(plant1007Selected.has(x.storage_location))assignments[x.storage_location]=dept;else if(x.department)assignments[x.storage_location]=x.department}try{await savePlant1007Assignments(assignments);$('plant1007NewDepartment').value=''}catch(e){alert('Unable to save Plant 1007 mapping: '+e.message)}});
$('plant1007ClearSelected')?.addEventListener('click',()=>{plant1007Selected.clear();loadPlant1007Mapping()});
$('plant1007MappingGroups')?.addEventListener('click',async e=>{const b=e.target.closest('[data-plant1007-remove]');if(!b)return;const loc=b.dataset.plant1007Remove;if(!confirm(`Remove ${loc} from its department and return it to Plant 1007 — Unassigned?`))return;const assignments={};for(const x of plant1007Map.items){if(x.storage_location!==loc&&x.department)assignments[x.storage_location]=x.department}try{await savePlant1007Assignments(assignments)}catch(err){alert('Unable to remove mapping: '+err.message)}});
// Workspace navigation: operational filter panel is retired from the UI.
// Scope is governed by role defaults and the shared quick-location control.
(function(){
 const main=document.querySelector('main');
 const kpis=main.querySelector('.kpis');
 const filters=main.querySelector('.filters');
 const quickScope=main.querySelector('#locationQuickScope');
 const pageHeading=main.querySelector(':scope > .toolbar');
 const note=main.querySelector('#dataNote');
 const quick=main.querySelector('.quick-actions');
 if(quick) quick.remove();
 const direct=[...main.querySelectorAll(':scope > .grid2')].filter(x=>!x.id);
 const storage=main.querySelector('#storageWorkspace'), emergency=main.querySelector('#emergency');
 const movement=main.querySelector('#movement'), ownership=main.querySelector('#ownership'), tracker=main.querySelector('#tracker'), settings=main.querySelector('#settings'), about=main.querySelector('#about');
 const makeView=id=>{let v=document.createElement('section');v.className='view';v.id='view-'+id;main.appendChild(v);return v};
 const views={overview:makeView('overview'),storage:makeView('storage'),emergency:makeView('emergency'),movement:makeView('movement'),tracker:makeView('tracker'),ownership:makeView('ownership'),settings:makeView('settings'),about:makeView('about')};
 views.overview.classList.add('active');
 // Quick Location View belongs only inside the Dashboard's Pending PRs by plant
 // chart. It is shown to Super Admin and All Department roles only.
 const plantChart=main.querySelector('#plantBars')?.closest('.panel');
 if(quickScope && plantChart){
   quickScope.classList.add('workspace-quick-location','plant-chart-quick-location');
   plantChart.insertBefore(quickScope,plantChart.querySelector('#plantBars'));
 }
 const coverageBanner=main.querySelector('#coverageBanner');
 if(coverageBanner) views.overview.appendChild(coverageBanner);
 [pageHeading,note,kpis,...direct].forEach(x=>x&&views.overview.appendChild(x));
 if(storage)views.storage.appendChild(storage);
 if(emergency)views.emergency.appendChild(emergency);
 views.movement.appendChild(movement);views.tracker.appendChild(tracker);views.ownership.appendChild(ownership);
 // Keep legacy filter inputs hidden for backward-compatible query state, but remove the visible Apply Filters panel.
 const legacyFilters=document.getElementById('legacySettingsCompatibility');
 if(filters&&legacyFilters)legacyFilters.appendChild(filters);
 views.settings.appendChild(settings);views.about.appendChild(about);
 window.currentWorkspaceTab='overview';
 window.jswCanQuickLocation=false;
 window.updateQuickLocationVisibility=function(){if(quickScope)quickScope.hidden=!(window.jswCanQuickLocation && window.currentWorkspaceTab==='overview');};
 window.updateQuickLocationVisibility();
 window.activateTab=function(tab){if(!views[tab])return;window.currentWorkspaceTab=tab;if(tab==='settings'&&$('plant1007MappingGroups'))loadPlant1007Mapping().catch(e=>$('plant1007MappingStatus').textContent='Unable to load: '+e.message);if(tab==='emergency'&&typeof window.loadEmergencyCases==='function')window.loadEmergencyCases();Object.entries(views).forEach(([k,v])=>{v.classList.toggle('active',k===tab)});window.updateQuickLocationVisibility();document.querySelectorAll('.sidebar-menu a').forEach(a=>a.classList.toggle('active',a.dataset.tab===tab));document.querySelectorAll('#mainNav a').forEach(a=>a.classList.toggle('active',a.dataset.tab===tab));window.scrollTo({top:0,behavior:'auto'});};
 document.querySelectorAll('.sidebar-menu a').forEach(a=>a.addEventListener('click',e=>{e.preventDefault();window.activateTab(a.dataset.tab)}));
 document.querySelectorAll('#mainNav a').forEach(a=>a.addEventListener('click',e=>{e.preventDefault();window.activateTab(a.dataset.tab)}));
})();


/* ===== Existing dashboard scripts, preserved in original order ===== */

(async function(){
 try{
   const response=await fetch('/api/auth/me',{credentials:'same-origin',cache:'no-store'});
   if(!response.ok)throw new Error('session expired');
   const payload=await response.json(),u=payload.user;
   sessionStorage.setItem('jswUserSession',JSON.stringify(u));
   const admin=u.role==='SUPER_ADMIN';
   const viewer=u.role==='ALL_DEPARTMENT';
   const ownerExport=document.getElementById('ownerDrilldownExport');
   if(ownerExport) ownerExport.hidden=false; // All three canonical roles may export their visible, authorized vertical/owner drilldown. Backend records() enforces USER_DEPARTMENT scope.
   const unmappedExport=document.getElementById('unmappedPrExportBtn');
   if(unmappedExport) unmappedExport.hidden=!(admin||viewer);
   const creatorSearchControl=document.getElementById('searchAllCreatorsControl');
   const creatorSearchCheckbox=document.getElementById('searchAllCreators');
   if(creatorSearchControl){creatorSearchControl.style.display=admin?'inline-flex':'none';}
   if(creatorSearchCheckbox&&!admin){creatorSearchCheckbox.checked=false;creatorSearchCheckbox.disabled=true;}
   window.jswCanQuickLocation=admin||viewer;if(window.updateQuickLocationVisibility)window.updateQuickLocationVisibility();
   const identity=document.getElementById('userRoleBadge');
   if(identity){identity.style.display='inline-flex';identity.textContent=admin?'SUPER ADMIN':viewer?'ALL DEPARTMENT':'USER DEPARTMENT';identity.removeAttribute('data-demo');identity.classList.remove('demo','is-demo');}
   const logout=document.getElementById('userLogout');
   if(logout){logout.style.display='inline-block';logout.onclick=async()=>{
     await fetch('/api/auth/logout',{method:'POST',credentials:'same-origin'});
     sessionStorage.removeItem('jswUserSession');location.replace('/login-preview');
   };}
   if(!admin){
     document.querySelectorAll('.sidebar-menu a[data-tab="settings"]').forEach(a=>a.remove());
     const note=document.createElement('div');
     note.style.cssText='margin:10px 18px;padding:10px 12px;border-radius:8px;background:#eaf4ff;border:1px solid #c8def4;color:#164f80;font-size:12px;font-weight:700';
     note.textContent=viewer?'ALL DEPARTMENT · ALL CONFIGURED PLANTS · READ ONLY':'DEPARTMENT ACCESS · '+(u.plant||'Assigned plant')+' · '+(u.department||'Assigned department');
     const main=document.querySelector('main#overview');if(main)main.insertBefore(note,main.children[0]);
     // Direct tab activation is also denied for the hidden admin-only views.
     const activate=window.activateTab;
     window.activateTab=function(tab){if(['settings'].includes(tab))return;return activate(tab);};
   }
 }catch(e){
   sessionStorage.removeItem('jswUserSession');
   if(location.pathname!='/login-preview')location.replace('/login-preview');
 }
})();


/* ===== Existing dashboard scripts, preserved in original order ===== */

// Arrange primary filter hierarchy in the requested decision order.
(function(){const box=document.querySelector('#view-settings .filters');if(!box)return;const byLabel=t=>[...box.children].find(el=>el.querySelector(':scope > label')?.textContent.trim().toUpperCase().startsWith(t));const ordered=['COMPANY SCOPE','PROCUREMENT VERTICAL','COMPANY','LOCATION','PLANT','PR CREATOR'];ordered.map(byLabel).filter(Boolean).forEach(el=>box.appendChild(el));})();


// Supply Administration Centre: replaces legacy editable plant/department settings.
(function(){
 const tabs=[...document.querySelectorAll('[data-admin-tab]')];
 if(!tabs.length)return;
 async function api(u,opts={}){const r=await fetch(u,{cache:'no-store',...opts});if(!r.ok)throw Error(await r.text());return r.json()}
 function tab(name){tabs.forEach(b=>b.classList.toggle('active',b.dataset.adminTab===name));document.querySelectorAll('.admin-pane').forEach(p=>p.classList.toggle('active',p.id==='adminPane'+name[0].toUpperCase()+name.slice(1)));if(name==='creators')loadCreators();if(name==='users')loadUsers();if(name==='audit')loadAudit()}
 tabs.forEach(b=>b.addEventListener('click',()=>tab(b.dataset.adminTab)));
 async function loadCreators(){
  const body=$('adminCreatorRows');if(!body)return;body.innerHTML='<tr><td colspan="4">Loading…</td></tr>';
  try{const d=await api('/api/admin/supply/creators');const items=d.items||[];body.innerHTML=items.map(x=>`<tr><td>${esc(x.creator_name)}</td><td>${esc(x.source==='ARIBA_DISCOVERY'?'Ariba discovery':'Manual')}</td><td><span class="admin-status ${x.status.toLowerCase()}">${esc(x.status)}</span></td><td class="admin-actions">${x.status==='ACTIVE'?`<button class="btn secondary mini" data-creator-action="INACTIVE" data-name="${esc(x.creator_name)}">Remove</button>`:''}${x.status==='INACTIVE'?`<button class="btn secondary mini" data-creator-action="ACTIVE" data-name="${esc(x.creator_name)}">Reactivate</button>`:''}<button class="btn secondary mini" data-creator-rename="${esc(x.creator_name)}">Rename</button></td></tr>`).join('')||'<tr><td colspan="4">No matching named creators found in mapped Supply records. Check the imported PR prefix and storage-location mapping.</td></tr>';
  }catch(e){body.innerHTML=`<tr><td colspan="4">Unable to load creators: ${esc(e.message)}</td></tr>`}
 }
 $('refreshCreatorDiscovery')?.addEventListener('click',async()=>{const b=$('refreshCreatorDiscovery');if(b){b.disabled=true;b.textContent='Refreshing…'}try{await api('/api/admin/supply/creators/refresh',{method:'POST'});await loadCreators()}catch(err){alert('Unable to refresh creator discovery: '+err.message)}finally{if(b){b.disabled=false;b.textContent='Refresh discovery'}}});
$('adminAddCreator')?.addEventListener('click',async()=>{const input=$('adminNewCreatorName');const name=(input?.value||'').trim();if(!name){alert('Enter a PR Creator name.');return}try{await api('/api/admin/supply/creators',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name})});input.value='';await loadCreators()}catch(err){alert('Unable to add creator: '+err.message)}});
 $('adminCreatorRows')?.addEventListener('click',async e=>{const b=e.target.closest('[data-creator-action],[data-creator-rename]');if(!b)return;try{if(b.dataset.creatorRename){const next=prompt('Enter corrected PR Creator name:',b.dataset.creatorRename);if(next&&next.trim())await api('/api/admin/supply/creators/'+encodeURIComponent(b.dataset.creatorRename),{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:next.trim(),status:'ACTIVE'})})}else{const action=b.dataset.creatorAction;const name=b.dataset.name;if(action==='INACTIVE'&&!confirm(`Exclude Supply PRs where ${name} is either the original PR Creator or current workflow Task Owner, across all stages and for every user? Source history will remain stored.`))return;await api('/api/admin/supply/creators/'+encodeURIComponent(name),{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({status:action})})}await loadCreators()}catch(err){alert('Unable to update creator: '+err.message)}});
 let cachedAdminUsers=[];
 function selectedAdminRole(){return document.querySelector('input[name="adminUserRole"]:checked')?.value||'USER_DEPARTMENT'}
 function selectedAdminPlants(){return []}
 function updateAdminPlantCount(){const n=selectedAdminPlants().length;const el=$('adminPlantSelectionCount');if(el)el.textContent=`${n} plant${n===1?'':'s'} selected`}
 function updateAdminRoleFields(){const role=selectedAdminRole();const dept=$('adminDepartmentField');if(dept)dept.hidden=role!=='USER_DEPARTMENT';}
 function resetAdminUserForm(){ $('adminEmployeeEmail').value='';$('adminEmployeeName').value='';$('adminUserDepartment').value='';document.querySelector('input[name="adminUserRole"][value="USER_DEPARTMENT"]').checked=true;$('adminSaveUser').textContent='Save employee access';updateAdminRoleFields();}
 function renderAdminUsers(){
   const body=$('adminUserRows');if(!body)return;
   const q=($('adminUserSearch')?.value||'').trim().toLowerCase();
   const rf=$('adminUserRoleFilter')?.value||'';
   const sf=$('adminUserStatusFilter')?.value||'';
   const filtered=cachedAdminUsers.filter(x=>{
     if(rf && x.role!==rf)return false;
     if(sf==='active' && !x.active)return false;
     if(sf==='inactive' && x.active)return false;
     if(q){
       const hay=`${x.email||''} ${x.display_name||''} ${x.department||''} ${x.role||''}`.toLowerCase();
       if(!hay.includes(q))return false;
     }
     return true;
   });
   const cnt=$('adminUserCount');if(cnt)cnt.textContent=`Showing ${filtered.length} of ${cachedAdminUsers.length} employees`;
   body.innerHTML=filtered.map(x=>`<tr><td>${esc(x.email||'—')}</td><td>${esc(x.display_name||'—')}</td><td>${esc(({SUPER_ADMIN:'SUPER ADMIN',ALL_DEPARTMENT:'ALL DEPARTMENT',USER_DEPARTMENT:'USER DEPARTMENT'})[x.role]||x.role||'')}</td><td>${esc((x.role==='ALL_DEPARTMENT'||x.role==='SUPER_ADMIN')?'All departments':(x.department||'—'))}</td><td><span class="tag ${x.active?'ok':''}">${x.active?'Active':'Inactive'}</span></td><td class="admin-actions">${x.role==='SUPER_ADMIN'?'<span class="smallnote">Primary administrator</span>':`<button class="btn secondary mini" data-user-edit="${esc(x.email)}">Edit</button>${x.active?` <button class="btn secondary mini" data-user-deactivate="${esc(x.email)}">Deactivate</button>`:` <button class="btn secondary mini" data-user-activate="${esc(x.email)}">Reactivate</button>`} <button class="btn danger mini" data-user-delete="${esc(x.email)}">Remove</button>`}</td></tr>`).join('')||'<tr><td colspan="6">No matching employee assignments found.</td></tr>';
 }
 async function loadUsers(){const body=$('adminUserRows');if(!body)return;body.innerHTML='<tr><td colspan="6">Loading employee assignments…</td></tr>';try{const master=await api('/api/admin/department-master');const deptSelect=$('adminUserDepartment');if(deptSelect){const current=deptSelect.value;deptSelect.innerHTML='<option value="">Select approved department</option>'+master.departments.map(d=>`<option value="${esc(d)}">${esc(d)}</option>`).join('');if(current)deptSelect.value=current;}cachedAdminUsers=await api('/api/admin/users');renderAdminUsers();}catch(e){body.innerHTML=`<tr><td colspan="6">Unable to load employees: ${esc(e.message)}</td></tr>`}}
 const debounce=(fn,ms=200)=>{let t;return(...args)=>{clearTimeout(t);t=setTimeout(()=>fn(...args),ms);};};
 $('adminUserSearch')?.addEventListener('input',debounce(renderAdminUsers,180));
 $('adminUserRoleFilter')?.addEventListener('change',renderAdminUsers);
 $('adminUserStatusFilter')?.addEventListener('change',renderAdminUsers);
 $('adminUserClearFilter')?.addEventListener('click',()=>{if($('adminUserSearch'))$('adminUserSearch').value='';if($('adminUserRoleFilter'))$('adminUserRoleFilter').value='';if($('adminUserStatusFilter'))$('adminUserStatusFilter').value='';renderAdminUsers();});
 document.querySelectorAll('input[name="adminUserRole"]').forEach(x=>x.addEventListener('change',updateAdminRoleFields));
 $('adminUserPlants')?.addEventListener('change',updateAdminPlantCount);
 $('adminPlantSearch')?.addEventListener('input',()=>{const q=$('adminPlantSearch').value.trim().toLowerCase();document.querySelectorAll('#adminUserPlants [data-plant-item]').forEach(x=>{x.hidden=!x.textContent.toLowerCase().includes(q)})});
 $('adminSelectAllPlants')?.addEventListener('click',()=>{document.querySelectorAll('#adminUserPlants [data-plant-item]:not([hidden]) input').forEach(x=>x.checked=true);updateAdminPlantCount()});
 $('adminClearPlants')?.addEventListener('click',()=>{document.querySelectorAll('#adminUserPlants input[type=checkbox]').forEach(x=>x.checked=false);updateAdminPlantCount()});
 $('adminResetUserForm')?.addEventListener('click',resetAdminUserForm);
 $('adminSaveUser')?.addEventListener('click',async()=>{const payload={email:$('adminEmployeeEmail').value.trim(),display_name:$('adminEmployeeName').value.trim(),role:selectedAdminRole(),department:$('adminUserDepartment').value.trim(),plant_codes:selectedAdminPlants()};const save=$('adminSaveUser');save.disabled=true;save.textContent='Saving…';try{await postJson('/api/admin/users',payload);resetAdminUserForm();await loadUsers()}catch(e){alert('Unable to save employee access: '+e.message)}finally{save.disabled=false;save.textContent='Save employee access'}});
 $('adminUserRows')?.addEventListener('click',async e=>{const edit=e.target.closest('[data-user-edit]');const deactivate=e.target.closest('[data-user-deactivate]');const activate=e.target.closest('[data-user-activate]');const del=e.target.closest('[data-user-delete]');if(edit){const u=cachedAdminUsers.find(x=>x.email===edit.dataset.userEdit);if(!u||u.role==='SUPER_ADMIN')return;$('adminEmployeeEmail').value=u.email||'';$('adminEmployeeName').value=u.display_name||'';$('adminUserDepartment').value=u.department||'';const role=document.querySelector(`input[name="adminUserRole"][value="${u.role}"]`);if(role)role.checked=true;$('adminSaveUser').textContent='Update employee access';updateAdminRoleFields();$('adminUserForm').scrollIntoView({behavior:'smooth',block:'center'});return}if(deactivate){const target=cachedAdminUsers.find(x=>x.email===deactivate.dataset.userDeactivate);if(target?.role==='SUPER_ADMIN'){alert('The primary Super Admin cannot be deactivated from Employee Access Management.');return;}if(!confirm('Deactivate dashboard access for '+deactivate.dataset.userDeactivate+'?'))return;try{await api('/api/admin/users/'+encodeURIComponent(deactivate.dataset.userDeactivate)+'/deactivate',{method:'POST'});await loadUsers()}catch(err){alert('Unable to deactivate employee: '+err.message)}return}if(activate){try{await api('/api/admin/users/'+encodeURIComponent(activate.dataset.userActivate)+'/activate',{method:'POST'});await loadUsers()}catch(err){alert('Unable to reactivate employee: '+err.message)}return}if(del){const target=cachedAdminUsers.find(x=>x.email===del.dataset.userDelete);if(target?.role==='SUPER_ADMIN'){alert('The primary Super Admin cannot be removed.');return;}if(!confirm('Permanently remove '+del.dataset.userDelete+' from Employee Access Management?'))return;try{await api('/api/admin/users/'+encodeURIComponent(del.dataset.userDelete)+'/delete',{method:'POST'});await loadUsers()}catch(err){alert('Unable to remove employee: '+err.message)}}});
 updateAdminRoleFields();updateAdminPlantCount();
 async function loadAudit(){const body=$('adminAuditRows');if(!body)return;try{const rows=await api('/api/admin/audit');body.innerHTML=rows.map(x=>`<tr><td>${esc(x.changed_at)}</td><td>${esc(x.actor_employee_id||'—')}</td><td>${esc(x.action)}</td><td>${esc(x.new_value||'')}</td></tr>`).join('')||'<tr><td colspan="4">No configuration changes recorded.</td></tr>'}catch(e){body.innerHTML=`<tr><td colspan="4">Unable to load history: ${esc(e.message)}</td></tr>`}}
 $('refreshAdminAudit')?.addEventListener('click',loadAudit);
 const settingsNav=document.querySelector('[data-section="settings"],[href="#settings"]');
 if(settingsNav)settingsNav.addEventListener('click',()=>tab('creators'));
 // Load data only when an administrator opens a tab.
})();

/* Secure session supervision: 30s heartbeat, 5m offline expiry, 30m inactivity.
   Server-side session checks remain authoritative; this only provides prompt UX. */
(function(){
 const HEARTBEAT_MS=30000, NETWORK_LIMIT_MS=5*60*1000;
 let networkLostAt=null, redirecting=false, activityQueued=false;
 const goLogin=async(message)=>{
   if(redirecting)return; redirecting=true;
   try{await fetch('/api/auth/logout',{method:'POST',credentials:'same-origin',cache:'no-store',keepalive:true});}catch(_e){}
   try{sessionStorage.removeItem('jswUserSession');}catch(_e){}
   if(message)sessionStorage.setItem('jswSessionMessage',message);
   location.replace('/login-preview');
 };
 const markNetworkFailure=()=>{if(networkLostAt===null)networkLostAt=Date.now();};
 const heartbeat=async()=>{
   if(document.visibilityState==='hidden' && !navigator.onLine)return;
   try{
     const r=await fetch('/api/auth/heartbeat',{method:'POST',credentials:'same-origin',cache:'no-store'});
     if(r.status===401){await goLogin('Your session expired. Please sign in again.');return;}
     if(!r.ok)throw new Error('heartbeat failed');
     networkLostAt=null;
   }catch(_e){
     markNetworkFailure();
     if(Date.now()-networkLostAt>=NETWORK_LIMIT_MS)await goLogin('Network connection was unavailable for 5 minutes. Please sign in again.');
   }
 };
 const sendActivity=()=>{
   if(activityQueued || redirecting || !navigator.onLine)return;
   activityQueued=true;
   fetch('/api/auth/activity',{method:'POST',credentials:'same-origin',cache:'no-store',keepalive:true})
     .then(r=>{if(r.status===401)return goLogin('Your session expired after 30 minutes of inactivity. Please sign in again.');if(!r.ok)throw new Error('activity failed');networkLostAt=null;})
     .catch(markNetworkFailure).finally(()=>{activityQueued=false;});
 };
 ['pointerdown','keydown','touchstart','click'].forEach(evt=>document.addEventListener(evt,sendActivity,{passive:true}));
 window.addEventListener('online',heartbeat);
 window.addEventListener('offline',markNetworkFailure);
 heartbeat();setInterval(heartbeat,HEARTBEAT_MS);
 setInterval(()=>{if(networkLostAt!==null && Date.now()-networkLostAt>=NETWORK_LIMIT_MS)goLogin('Network connection was unavailable for 5 minutes. Please sign in again.');},1000);
})();


// Delegated actions keep report-derived values out of executable HTML attributes.
document.addEventListener('click', event => {
 const pr = event.target.closest('[data-pr-number]');
 if (pr) { showPR(pr.dataset.prNumber); return; }
 const action = event.target.closest('[data-dashboard-action]');
 if (!action) return;
 if (action.dataset.dashboardAction === 'storage') selectStorage(action.dataset.dashboardValue);
 if (action.dataset.dashboardAction === 'creator') filterCreator(action.dataset.dashboardValue);
});
document.addEventListener('click', event => {
 const control = event.target.closest('[data-dashboard-click]');
 if (!control) return;
 const actions = {
  refresh: refreshDashboardNow, tat: openTatGuide, unmapped: openUnmappedPrs,
  'close-pr': closeModal,
  'close-unmapped': closeUnmappedPrs, 'close-tat': closeTatGuide
 };
 actions[control.dataset.dashboardClick]?.();
});
document.addEventListener('keydown', event => {
 if ((event.key === 'Enter' || event.key === ' ') &&
     event.target.matches('[data-dashboard-click="tat"], [data-dashboard-click="unmapped"]')) {
  event.preventDefault();
  event.target.click();
 }
});
