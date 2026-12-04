(function(){
 const tabs=document.querySelectorAll('[data-wl-tab]');
 // Permanently remove the upcoming-count badge from the tab, including stale cached markup.
 document.querySelectorAll('.wl-tabs [data-wl-upcoming-tab-count], .wl-tabs .wl-count').forEach(el=>el.remove());
 tabs.forEach(tab=>tab.addEventListener('click',()=>{
  tabs.forEach(t=>{const on=t===tab;t.classList.toggle('on',on);t.setAttribute('aria-selected',on?'true':'false');});
  document.querySelectorAll('[data-wl-panel]').forEach(p=>{p.hidden=p.dataset.wlPanel!==tab.dataset.wlTab;});
 }));
 document.querySelectorAll('[data-wl-edit-open]').forEach(button=>button.addEventListener('click',()=>{const dialog=document.getElementById(button.dataset.wlEditOpen);if(dialog)dialog.showModal();}));
 document.querySelectorAll('[data-wl-edit-close]').forEach(button=>button.addEventListener('click',()=>button.closest('dialog')?.close()));
 document.querySelectorAll('.wl-release-form').forEach(form=>form.addEventListener('submit',()=>{const button=form.querySelector('button[type="submit"]');if(button){button.disabled=true;button.textContent='Releasing…';}}));
 const root=document.querySelector('[data-wl-chart]');
 if(!root)return;
 const plot=root.querySelector('[data-wl-plot]'),totalEl=root.querySelector('[data-wl-total]'),deltaEl=root.querySelector('[data-wl-delta]'),select=root.querySelector('[data-wl-range]'),headingEl=document.querySelector('[data-wl-heading]');
 const balanceEl=document.querySelector('[data-wl-balance-value]'),pendingEl=document.querySelector('[data-wl-pending-value]'),pendingCountEl=document.querySelector('[data-wl-pending-count]');
 const dialog=document.querySelector('[data-wl-filter-dialog]'),openBtn=document.querySelector('[data-wl-filter-open]'),closeBtn=document.querySelector('[data-wl-filter-close]'),resetBtn=document.querySelector('[data-wl-filter-reset]'),applyBtn=document.querySelector('[data-wl-filter-apply]'),searchEl=document.querySelector('[data-wl-customer-search]');
 let data={rows:[],pending:[],wallets:[],today:''};
 try{data=JSON.parse(document.getElementById('wl-data').textContent)||data;}catch(e){}
 const MON=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'],DAY=['Sun','Mon','Tue','Wed','Thu','Fri','Sat'];
 const pad=n=>String(n).padStart(2,'0');
 const iso=d=>d.getUTCFullYear()+'-'+pad(d.getUTCMonth()+1)+'-'+pad(d.getUTCDate());
 const parse=s=>{const p=String(s||'').slice(0,10).split('-');return new Date(Date.UTC(+p[0],+p[1]-1,+p[2]));};
 const addDays=(s,n)=>{const d=parse(s);d.setUTCDate(d.getUTCDate()+n);return iso(d);};
 const monthStart=(y,m)=>iso(new Date(Date.UTC(y,m,1)));
 const today=/^\d{4}-\d{2}-\d{2}$/.test(data.today||'')?data.today:iso(new Date());
 const money=n=>'\u20b9'+Number(n||0).toLocaleString('en-IN',{maximumFractionDigits:2});
 const short=v=>v>=100000&&v%100000===0?(v/100000)+'L':v>=1000?(Math.round(v/100)/10)+'K':String(v);
 const selected=new Set();
 const userKey=value=>String(value??'').trim();
 const matchesUser=r=>!selected.size||selected.has(userKey(r.user_id));
 const inRange=(r,start,end)=>r.d&&r.d>=start&&r.d<end;
 let rows=[];
 function build(r){
  const t=parse(today),y=t.getUTCFullYear(),m=t.getUTCMonth(),b=[];
  if(r==='7d'){
   const s=addDays(today,-6);
   for(let i=0;i<7;i++){const a=addDays(s,i);b.push({label:DAY[parse(a).getUTCDay()],start:a,end:addDays(a,1)});}
   return{b,prev:{start:addDays(s,-7),end:s},start:s,end:addDays(today,1)};
  }
  if(r==='30d'){
   const s=addDays(today,-29);
   for(let i=0;i<6;i++){const a=addDays(s,i*5),d=parse(a);b.push({label:d.getUTCDate()+' '+MON[d.getUTCMonth()],start:a,end:addDays(a,5)});}
   return{b,prev:{start:addDays(s,-30),end:s},start:s,end:addDays(today,1)};
  }
  if(r==='month'){
   const first=monthStart(y,m),next=monthStart(y,m+1),cuts=[0,7,14,21,28,40];
   for(let i=0;i<5;i++){
    const a=addDays(first,cuts[i]);
    if(a>=next||a>today)break;
    const e=addDays(first,cuts[i+1]);
    b.push({label:'W'+(i+1),start:a,end:e<next?e:next});
   }
   return{b,prev:{start:monthStart(y,m-1),end:first},start:first,end:addDays(today,1)};
  }
  if(r==='3m'||r==='6m'){
   const n=r==='3m'?3:6;
   for(let i=n-1;i>=0;i--){const mm=m-i;b.push({label:MON[((mm%12)+12)%12],start:monthStart(y,mm),end:monthStart(y,mm+1)});}
   return{b,prev:{start:monthStart(y,m-2*n+1),end:monthStart(y,m-n+1)},start:monthStart(y,m-n+1),end:monthStart(y,m+1)};
  }
  if(r==='year'){
   for(let i=0;i<=m;i++)b.push({label:MON[i],start:monthStart(y,i),end:monthStart(y,i+1)});
   return{b,prev:{start:monthStart(y-1,0),end:monthStart(y-1,m+1)},start:monthStart(y,0),end:monthStart(y,m+1)};
  }
  const first=rows.length?rows.reduce((a,x)=>x.d<a?x.d:a,rows[0].d):today,fy=+first.slice(0,4);
  if(y>fy){for(let i=fy;i<=y;i++)b.push({label:String(i),start:monthStart(i,0),end:monthStart(i+1,0)});}
  else{for(let i=+first.slice(5,7)-1;i<=m;i++)b.push({label:MON[i],start:monthStart(y,i),end:monthStart(y,i+1)});}
  return{b,prev:null,start:first,end:addDays(today,1)};
 }
 function nice(max){
  if(max<=0)return{step:250,ticks:4};
  const v=max/4,e=Math.pow(10,Math.floor(Math.log10(v))),f=v/e,nf=f<=1?1:f<=2?2:f<=5?5:10,step=nf*e;
  return{step,ticks:Math.max(1,Math.ceil(max/step))};
 }
 function addEmpty(panel,selector,message){
  let empty=panel.querySelector(selector);
  if(!empty){empty=document.createElement('div');empty.className='wl-filter-no-results';empty.dataset.wlDynamicEmpty='';empty.textContent=message;panel.append(empty);}
  return empty;
 }
 function render(){
  rows=(data.rows||[]).filter(r=>r&&r.d).filter(matchesUser);
  const cfg=build(select.value),visibleRows=rows.filter(r=>inRange(r,cfg.start,cfg.end));
  const vals=cfg.b.map(x=>({label:x.label,v:visibleRows.reduce((s,r)=>r.d>=x.start&&r.d<x.end?s+Number(r.a||0):s,0)}));
  const total=vals.reduce((s,x)=>s+x.v,0),max=Math.max(0,...vals.map(x=>x.v)),sc=nice(max),top=sc.step*sc.ticks;
  totalEl.textContent=money(total);
  const prev=cfg.prev?rows.reduce((s,r)=>inRange(r,cfg.prev.start,cfg.prev.end)?s+Number(r.a||0):s,0):0;
  if(cfg.prev&&prev>0){const pct=(total-prev)/prev*100,up=pct>=0;deltaEl.hidden=false;deltaEl.className='wl-delta '+(up?'up':'down');deltaEl.textContent=(up?'\u25B2 +':'\u25BC ')+pct.toFixed(1)+'%';}else deltaEl.hidden=true;
  const selectedUser=selected.size?(data.wallets||[]).find(w=>selected.has(userKey(w.id))):null;
  if(headingEl)headingEl.textContent=selectedUser?String(selectedUser.name||'').trim():'Wallet';
  const walletBalance=(data.wallets||[]).filter(w=>!selected.size||selected.has(userKey(w.id))).reduce((s,w)=>s+Number(w.wallet||0),0);
  if(balanceEl)balanceEl.textContent=money(walletBalance);
  const pending=(data.pending||[]).filter(matchesUser).filter(r=>inRange(r,cfg.start,cfg.end));
  if(pendingEl)pendingEl.textContent=money(pending.reduce((s,r)=>s+Number(r.a||0),0));
  if(pendingCountEl)pendingCountEl.textContent=String(pending.length);
  let ys='',ls='';
  for(let i=sc.ticks;i>=0;i--){ys+='<span>'+short(sc.step*i)+'</span>';ls+='<i></i>';}
  let cols='';const peak=max>0?vals.findIndex(x=>x.v===max):-1;
  vals.forEach((x,i)=>{const h=top>0?x.v/top*100:0;cols+='<button type="button" class="wl-col'+(i===peak?' on':'')+'" aria-label="'+x.label+': '+money(x.v)+'"><span class="wl-tip" style="bottom:calc('+h+'% + 8px)">'+money(x.v)+'</span><b style="height:'+Math.max(h,x.v>0?2:0)+'%"></b></button>';});
  let labels='';vals.forEach(x=>{labels+='<span>'+x.label+'</span>';});
  plot.innerHTML='<div class="wl-y">'+ys+'</div><div class="wl-zone"><div class="wl-lines">'+ls+'</div><div class="wl-bars">'+cols+'</div><div class="wl-x">'+labels+'</div></div>';
  plot.querySelectorAll('.wl-col').forEach(c=>c.addEventListener('click',()=>{plot.querySelectorAll('.wl-col').forEach(o=>o.classList.toggle('on',o===c));}));
  document.querySelectorAll('[data-wl-row]').forEach(row=>{const r={user_id:row.dataset.wlUserId,d:row.dataset.wlDate};row.hidden=!matchesUser(r)||!inRange(r,cfg.start,cfg.end);});
  document.querySelectorAll('[data-wl-panel]').forEach(panel=>{
   const list=Array.from(panel.querySelectorAll('[data-wl-row]')),visible=list.some(el=>!el.hidden),existing=panel.querySelector('[data-wl-dynamic-empty]');
   if(!visible&&!panel.querySelector('.empty')){if(!existing)addEmpty(panel,'[data-wl-dynamic-empty]',panel.dataset.wlPanel==='upcoming'?'No upcoming commissions for these filters.':'No commission earnings for these filters.');}
   else if(existing)existing.remove();
  });
 }
 function filterSearch(){const q=(searchEl.value||'').trim().toLocaleLowerCase(),options=Array.from(document.querySelectorAll('[data-wl-customer-option]'));let shown=0;options.forEach(row=>{const name=row.querySelector('.wl-customer-name')?.textContent||'';row.hidden=!name.trim().toLocaleLowerCase().includes(q);if(!row.hidden)shown++;});let noMatch=document.querySelector('[data-wl-search-empty]');if(q&&options.length&&shown===0){if(!noMatch){noMatch=document.createElement('div');noMatch.className='wl-filter-empty';noMatch.dataset.wlSearchEmpty='';noMatch.textContent='No customers match your search';document.querySelector('[data-wl-customer-list]').append(noMatch);}}else if(noMatch)noMatch.remove();}
 if(openBtn&&dialog){openBtn.addEventListener('click',()=>{dialog.showModal();if(searchEl){searchEl.value='';filterSearch();}});}
 if(closeBtn&&dialog)closeBtn.addEventListener('click',()=>dialog.close());
if(dialog){dialog.addEventListener('click',e=>{if(e.target===dialog)dialog.close();});dialog.addEventListener('close',()=>{document.querySelectorAll('[data-wl-customer-check]').forEach(c=>{c.checked=selected.has(userKey(c.value));});if(searchEl){searchEl.value='';filterSearch();}});}
 if(searchEl)searchEl.addEventListener('input',filterSearch);
 document.querySelectorAll('[data-wl-customer-check]').forEach(check=>check.addEventListener('change',()=>{if(check.checked)document.querySelectorAll('[data-wl-customer-check]').forEach(other=>{if(other!==check)other.checked=false;});}));
 if(resetBtn)resetBtn.addEventListener('click',()=>{selected.clear();document.querySelectorAll('[data-wl-customer-check]').forEach(c=>{c.checked=false;});render();});
 if(applyBtn&&dialog)applyBtn.addEventListener('click',()=>{selected.clear();document.querySelectorAll('[data-wl-customer-check]:checked').forEach(c=>selected.add(userKey(c.value)));dialog.close();render();});
 if(select)select.addEventListener('change',render);
 render();
})();
