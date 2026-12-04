'use strict';
document.querySelectorAll('[data-search]').forEach(input => {
 input.addEventListener('input', () => {
  const term = input.value.toLowerCase();
  document.getElementById(input.dataset.search).querySelectorAll('[data-record]').forEach(record => { record.hidden = !record.textContent.toLowerCase().includes(term); });
 });
});
const locationButton = document.getElementById('get-location');
if (locationButton) {
 const form = document.getElementById('attendance-form');
 const status = document.getElementById('location-status');
 locationButton.addEventListener('click', () => {
  if (!navigator.geolocation) {status.textContent='Location is unavailable in this browser.';return;}
  locationButton.disabled=true;status.textContent='Finding your location…';
  navigator.geolocation.getCurrentPosition(position => {
   form.elements.latitude.value=position.coords.latitude;
   form.elements.longitude.value=position.coords.longitude;
   form.elements.accuracy.value=position.coords.accuracy;
   status.textContent=`Location captured · accuracy ±${Math.round(position.coords.accuracy)} m`;
   document.getElementById('punch-submit').disabled=false;locationButton.disabled=false;
  }, error => {status.textContent='Location access failed. Enable location permissions and try again. '+error.message;locationButton.disabled=false;}, {enableHighAccuracy:true,timeout:20000,maximumAge:0});
 });
 let previewURL;
 form.elements.selfie.addEventListener('change', event => {
  const file=event.target.files[0];const image=document.getElementById('selfie-preview');
  if(previewURL)URL.revokeObjectURL(previewURL);
  if(!file){image.hidden=true;return;}
  if(file.size>5*1024*1024){status.textContent='Choose a selfie below 5 MB.';event.target.value='';image.hidden=true;return;}
  previewURL=URL.createObjectURL(file);image.src=previewURL;image.hidden=false;
 });
}
// Poll in-app reminders while signed in; no background notification service is required.

const leadSelect=document.getElementById('order-lead');
if(leadSelect){
 const form=leadSelect.form;
 function fillLead(){const option=leadSelect.selectedOptions[0], existing=!!leadSelect.value;
 for(const [field,key] of [['customer','name'],['phone','phone'],['address','address']]){form.elements[field].value=existing?option.dataset[key]:'';form.elements[field].readOnly=existing;}
 const salesman=form.elements.salesman_id;if(salesman){salesman.value=existing?option.dataset.salesman:'';salesman.disabled=existing;}
 }
 leadSelect.addEventListener('change',fillLead);if(leadSelect.value)fillLead();
 function total(){let value=0;form.querySelectorAll('input[name^="items["]').forEach(input=>value+=(Number(input.value)||0)*(Number(input.dataset.price)||0));document.getElementById('order-total').textContent='Total: '+new Intl.NumberFormat('en-IN',{style:'currency',currency:'INR',maximumFractionDigits:0}).format(value);}
 form.addEventListener('input',total);total();
}

document.getElementById('print-salary')?.addEventListener('click',()=>window.print());

const attendanceCalendar=document.querySelector('.attendance-month');
if(attendanceCalendar){attendanceCalendar.addEventListener('click',event=>{
 const button=event.target.closest('[data-calendar-date]');if(!button)return;
 attendanceCalendar.querySelectorAll('[aria-pressed]').forEach(day=>day.setAttribute('aria-pressed',day===button?'true':'false'));
 const parts=[new Date(button.dataset.calendarDate+'T12:00:00').toLocaleDateString('en-IN',{weekday:'long',day:'numeric',month:'long',year:'numeric'}),button.dataset.calendarLabel];
 if(button.dataset.calendarPunch)parts.push('Checked in: '+button.dataset.calendarPunch);
 if(button.dataset.calendarPending==='1')parts.push('Leave request pending');
 document.getElementById('calendar-day-details').textContent=parts.join(' · ');
});}

// Missing or inaccessible ERP images keep the product selectable.
document.querySelectorAll('.product-image').forEach(image=>{
 const showFallback=()=>{image.hidden=true;const placeholder=image.parentElement.querySelector('.product-image-fallback');if(placeholder)placeholder.hidden=false;};
 image.addEventListener('error',showFallback);
 if(image.complete && image.naturalWidth===0)showFallback();
});

document.querySelector('[data-orders-csv]')?.addEventListener('click',()=>{
 const table=document.getElementById('orders-table');if(!table)return;
 const quote=text=>'"'+text.replace(/\s+/g,' ').trim().replace(/"/g,'""')+'"';
 const lines=[Array.from(table.tHead.rows[0].cells).filter((cell,index)=>index!==1).map(cell=>quote(cell.textContent)).join(',')];
 table.querySelectorAll('tr.ol-main').forEach(row=>lines.push(Array.from(row.cells).filter((cell,index)=>index!==1).map(cell=>quote(cell.textContent)).join(',')));
 const url=URL.createObjectURL(new Blob(['\ufeff'+lines.join('\r\n')],{type:'text/csv;charset=utf-8'}));
 const link=document.createElement('a');link.href=url;link.download='orders.csv';document.body.append(link);link.click();link.remove();URL.revokeObjectURL(url);
});

(function(){const toggle=document.getElementById('sidebar-toggle');if(!toggle)return;const root=document.documentElement;const sync=()=>toggle.setAttribute('aria-expanded',root.classList.contains('sb-collapsed')?'false':'true');sync();toggle.addEventListener('click',()=>{root.classList.toggle('sb-collapsed');if(!['stocks','survey_all'].includes(new URLSearchParams(location.search).get('page')))try{localStorage.setItem('zv-sidebar',root.classList.contains('sb-collapsed')?'1':'0')}catch(e){}sync();});})();
document.addEventListener('submit', event => {
  const button = event.submitter;
  const message = button && button.getAttribute('data-confirm');
  if (message && !window.confirm(message)) {
    event.preventDefault();
  }
});
(function(){
  const d=document.getElementById('survey-date'),t=document.getElementById('survey-time');
  if(!d||!t)return;
  const pad=n=>String(n).padStart(2,'0');
  const sync=()=>{
    const n=new Date(Date.now()+300000);
    const day=n.getFullYear()+'-'+pad(n.getMonth()+1)+'-'+pad(n.getDate());
    d.min=day;
    if(d.value===day){t.min=pad(n.getHours())+':'+pad(n.getMinutes());}else{t.removeAttribute('min');}
    d.setCustomValidity(d.value&&d.value<day?'Choose today or a future date.':'');
    t.setCustomValidity(d.value===day&&t.value&&t.value<t.min?'Choose a time at least 5 minutes from now.':'');
  };
  d.addEventListener('input',sync);t.addEventListener('input',sync);setInterval(sync,30000);sync();
})();
(function(){
  const root=document.documentElement;
  if(!document.querySelector('.sidebar'))return;
  const mobile=()=>window.matchMedia('(max-width:700px)').matches;
  const back=document.createElement('div');back.className='nav-backdrop';document.body.appendChild(back);
  const setOpen=v=>root.classList.toggle('nav-open',v);
  back.addEventListener('click',()=>setOpen(false));
  const menuBtn=document.getElementById('menu-btn');if(menuBtn)menuBtn.addEventListener('click',()=>setOpen(!root.classList.contains('nav-open')));
  document.querySelectorAll('.sidebar nav a').forEach(a=>a.addEventListener('click',()=>setOpen(false)));
  window.addEventListener('resize',()=>{if(!mobile())setOpen(false);});
  let sx=0,sy=0,ok=false;
  const blocked=el=>{for(;el&&el!==document.body;el=el.parentElement){if(/^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName)||el.isContentEditable)return true;if(el.scrollWidth>el.clientWidth+4&&/(auto|scroll)/.test(getComputedStyle(el).overflowX))return true;}return false;};
  document.addEventListener('touchstart',e=>{if(!mobile()||e.touches.length!==1){ok=false;return;}const t=e.touches[0];sx=t.clientX;sy=t.clientY;ok=!blocked(e.target)||root.classList.contains('nav-open');},{passive:true});
  document.addEventListener('touchend',e=>{if(!ok)return;ok=false;const t=e.changedTouches[0],dx=t.clientX-sx,dy=t.clientY-sy;if(Math.abs(dx)<70||Math.abs(dy)>Math.abs(dx)*0.6)return;if(dx>0&&!root.classList.contains('nav-open'))setOpen(true);else if(dx<0&&root.classList.contains('nav-open'))setOpen(false);},{passive:true});
})();
document.addEventListener('click',e=>{const b=e.target.closest&&e.target.closest('[data-coming-soon]');if(b){e.preventDefault();alert('Coming Soon');}});


(()=>{
document.addEventListener('click',e=>{
 const btn=e.target.closest('[data-dp-cal]');if(!btn)return;
 const input=btn.parentNode.querySelector('.dp-cal-input');if(!input)return;
 if(input.showPicker){try{input.showPicker();return;}catch(err){}}
 input.style.pointerEvents='auto';input.style.opacity='1';input.focus();
});
document.addEventListener('change',e=>{
 const input=e.target.closest('.dp-cal-input');if(!input||!input.value)return;
 location.href=input.dataset.dpBase.split('__D__').join(input.value);
});
})();

(()=>{
const root=document.querySelector('[data-apv]');
if(!root)return;
const btn=root.querySelector('[data-apv-btn]'),pop=root.querySelector('[data-apv-pop]'),list=root.querySelector('[data-apv-list]'),badge=root.querySelector('[data-apv-count]'),total=root.querySelector('[data-apv-total]');
const dlg=root.querySelector('[data-apv-dialog]'),msg=root.querySelector('[data-apv-msg]'),err=root.querySelector('[data-apv-error]'),ok=root.querySelector('[data-apv-confirm]');
const refreshPages=['sales_invoices','sales_invoice','order_receipts','orders','order','quotations','quotation_create'];
let items=[],pending=null,pendingDecision='approve',busy=false;
const esc=s=>String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function closePop(){pop.hidden=true;btn.setAttribute('aria-expanded','false');}
function render(){
 const n=items.length;
 badge.textContent=n>99?'99+':String(n);badge.hidden=n<1;
 total.textContent=n?n+' pending':'';
 list.innerHTML=n?items.map((it,i)=>'<div class="apv-item"><div class="apv-body"><span class="apv-kind">'+esc(it.title)+'</span><strong>'+esc(it.subject)+'</strong><span class="muted">'+esc(it.meta)+'</span><span class="muted">'+(it.by?'By '+esc(it.by)+' · ':'')+esc(it.at)+'</span></div><div class="apv-actions">'+(it.type==='receipt_pdf'?'<button type="button" class="qt-btn-primary apv-ok" data-apv-i="'+i+'" data-apv-decision="approve">Yes / Approve</button><button type="button" class="qt-btn-ghost apv-reject" data-apv-i="'+i+'" data-apv-decision="reject">No / Reject</button>':'<button type="button" class="qt-btn-primary apv-ok" data-apv-i="'+i+'" data-apv-decision="approve">Approve</button>')+'<a class="apv-view" href="'+esc(it.url)+'">View</a></div></div>').join(''):'<p class="apv-empty muted">No pending approvals.</p>';
}
async function load(){
 try{
  const r=await fetch('/approvals',{headers:{Accept:'application/json'},credentials:'same-origin'});
  if(!r.ok)return;
  items=(await r.json()).items||[];render();
 }catch(e){}
}
btn.addEventListener('click',e=>{e.stopPropagation();if(pop.hidden){pop.hidden=false;btn.setAttribute('aria-expanded','true');load();}else closePop();});
document.addEventListener('click',e=>{if(!root.contains(e.target)&&!pop.hidden)closePop();});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!dlg.open&&!pop.hidden)closePop();});
list.addEventListener('click',e=>{
 const b=e.target.closest('[data-apv-i][data-apv-decision]');if(!b)return;
 pending=items[+b.dataset.apvI];if(!pending)return;
 pendingDecision=b.dataset.apvDecision||'approve';
 msg.textContent=pending.type==='receipt_pdf'?(pendingDecision==='approve'?'Approve this generated receipt PDF?':'Reject this generated receipt PDF?'):pending.confirm;
 err.hidden=true;ok.disabled=false;ok.textContent=pendingDecision==='reject'?'Reject':'Approve';
 dlg.showModal();
});
dlg.querySelectorAll('[data-apv-cancel]').forEach(b=>b.addEventListener('click',()=>{if(!busy)dlg.close();}));
dlg.addEventListener('cancel',e=>{if(busy)e.preventDefault();});
ok.addEventListener('click',async()=>{
 if(!pending||busy)return;
 busy=true;ok.disabled=true;ok.textContent=pendingDecision==='reject'?'Rejecting...':'Approving...';err.hidden=true;
 try{
  const r=await fetch('/approvals-act',{method:'POST',body:new URLSearchParams({csrf:root.dataset.csrf,type:pending.type,id:pending.id,decision:pendingDecision}),headers:{Accept:'application/json'},credentials:'same-origin'});
  const d=await r.json().catch(()=>({}));
  if(r.ok&&d.ok){
   items=d.items||[];render();dlg.close();
   if(pending.type==='receipt_pdf'&&pendingDecision==='approve'){const orderId=pending.order_id;pending=null;location.href='?page=order_receipts'+(orderId?'&order='+encodeURIComponent(orderId):'');return;}
   pending=null;
   if(refreshPages.includes(new URLSearchParams(location.search).get('page')||'home'))location.reload();
  }else{err.textContent=d.error||'Could not save approval decision.';err.hidden=false;ok.disabled=false;ok.textContent=pendingDecision==='reject'?'Reject':'Approve';load();}
 }catch(e){err.textContent='Network error. Try again.';err.hidden=false;ok.disabled=false;ok.textContent=pendingDecision==='reject'?'Reject':'Approve';}
 busy=false;
});
load();
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&!busy)load();});
setInterval(()=>{if(!document.hidden&&!busy)load();},10000);
})();

(function(){
 const menus=document.querySelectorAll('[data-ld-menu]');
 if(!menus.length)return;
 const closeAll=except=>menus.forEach(menu=>{if(menu===except)return;const pop=menu.querySelector('[data-ld-pop]'),btn=menu.querySelector('[data-ld-btn]');pop.hidden=true;btn.setAttribute('aria-expanded','false');});
 menus.forEach(menu=>{
  const pop=menu.querySelector('[data-ld-pop]'),btn=menu.querySelector('[data-ld-btn]');
  btn.addEventListener('click',event=>{event.stopPropagation();closeAll(menu);pop.hidden=!pop.hidden;btn.setAttribute('aria-expanded',String(!pop.hidden));});
 });
 document.addEventListener('click',event=>{if(!event.target.closest('[data-ld-menu]'))closeAll(null);});
 document.addEventListener('keydown',event=>{if(event.key==='Escape')closeAll(null);});
})();
document.addEventListener('click',e=>{document.querySelectorAll('details.dp-range[open]').forEach(d=>{if(!d.contains(e.target))d.removeAttribute('open');});});
document.addEventListener('change',event=>{
 const input=event.target.closest('[data-auto-submit]');
 if(input&&input.files&&input.files.length&&input.form){input.form.requestSubmit?input.form.requestSubmit():input.form.submit();}
});
(function(){
 const field=document.querySelector('[data-lead-phone]'),dialog=document.getElementById('lead-dup-dialog');
 if(!field||!dialog)return;
 let timer=0,last='',blocked=false;
 const digits=v=>v.replace(/\D/g,'');
 async function check(){
  const raw=field.value.trim(),d=digits(raw);
  if(d.length<10){blocked=false;return;}
  if(raw===last&&!blocked)return;
  last=raw;
  try{
   const r=await fetch('/lead-phone-check?phone='+encodeURIComponent(raw)+'&exclude='+encodeURIComponent(field.dataset.exclude||''),{headers:{Accept:'application/json'}});
   if(!r.ok)return;
   const data=await r.json();
   blocked=!!data.exists;
   if(data.exists&&!dialog.open){dialog.querySelector('[data-lead-dup-name]').textContent=data.name;dialog.showModal();}
  }catch(error){}
 }
 field.addEventListener('input',()=>{clearTimeout(timer);blocked=false;timer=setTimeout(check,350);});
 field.addEventListener('blur',check);
 dialog.querySelector('[data-lead-dup-close]').addEventListener('click',()=>{dialog.close();field.value='';last='';blocked=false;field.focus();});
 dialog.addEventListener('cancel',()=>{field.value='';last='';blocked=false;});
 field.form.addEventListener('submit',event=>{if(blocked){event.preventDefault();dialog.showModal();}});
})();
(function(){
 const menus=document.querySelectorAll('[data-fu-menu]');
 const closeAll=except=>menus.forEach(m=>{if(m===except)return;m.querySelector('[data-fu-pop]').hidden=true;m.querySelector('[data-fu-btn]').setAttribute('aria-expanded','false');});
 menus.forEach(m=>{
  const pop=m.querySelector('[data-fu-pop]'),btn=m.querySelector('[data-fu-btn]');
  btn.addEventListener('click',e=>{e.stopPropagation();closeAll(m);pop.hidden=!pop.hidden;btn.setAttribute('aria-expanded',String(!pop.hidden));});
 });
 document.addEventListener('click',e=>{if(!e.target.closest('[data-fu-menu]'))closeAll(null);});
 document.addEventListener('keydown',e=>{if(e.key==='Escape')closeAll(null);});
 document.querySelectorAll('.fu-dialog').forEach(d=>d.addEventListener('click',e=>{if(e.target===d)d.close();}));
 document.querySelectorAll('[data-fu-open]').forEach(b=>b.addEventListener('click',()=>{const d=document.getElementById(b.dataset.fuOpen);if(d&&d.showModal)d.showModal();}));
 const add=document.getElementById('fu-add-dialog');
 if(add&&add.showModal&&location.hash==='#new')add.showModal();
 const rs=document.getElementById('fu-resched-dialog');
 document.querySelectorAll('[data-fu-resched]').forEach(b=>b.addEventListener('click',()=>{
  if(!rs)return;closeAll(null);
  rs.querySelector('[data-fu-resched-id]').value=b.dataset.fuResched;
  rs.querySelector('[data-fu-resched-name]').textContent=b.dataset.fuTitle;
  rs.querySelector('[data-fu-resched-due]').value=b.dataset.fuDue;
  rs.showModal();
 }));
 const filter=document.querySelector('[data-fu-filter]');
 if(filter)filter.addEventListener('change',()=>{
  document.querySelectorAll('[data-fu-status]').forEach(r=>{r.hidden=!!filter.value&&r.dataset.fuStatus!==filter.value;});
 });
})();
(function(){
 document.querySelectorAll('[data-ld-open]').forEach(b=>b.addEventListener('click',()=>{
  const d=document.getElementById(b.dataset.ldOpen);
  if(!d||!d.showModal)return;
  d.showModal();
  const f=d.querySelector('[data-ld-focus]');if(f){f.focus();f.select();}
 }));
 document.querySelectorAll('.ld-dialog').forEach(d=>{
  d.addEventListener('click',e=>{if(e.target===d)d.close();});
  d.querySelectorAll('[data-ld-close]').forEach(x=>x.addEventListener('click',()=>d.close()));
 });
})();
(function(){
 const root=document.querySelector('[data-lc]');
 document.querySelectorAll('[data-autosubmit-select]').forEach(s=>s.addEventListener('change',()=>s.form.submit()));
 if(!root)return;
 const input=root.querySelector('[data-lc-outcome-input]');
 const btns=root.querySelectorAll('[data-lc-outcome]');
 btns.forEach(b=>b.addEventListener('click',()=>{
  const on=!b.classList.contains('on');
  btns.forEach(x=>x.classList.remove('on'));
  if(on)b.classList.add('on');
  input.value=on?b.dataset.lcOutcome:'';
 }));
 const sIn=root.querySelector('[data-lc-status-input]');
 const sBtns=root.querySelectorAll('[data-lc-status]');
 const dlg=document.getElementById('lc-confirm');
 if(sIn&&dlg)sBtns.forEach(b=>b.addEventListener('click',()=>{
  const prev=root.querySelector('[data-lc-status].on');
  const reset=()=>{sBtns.forEach(x=>x.classList.remove('on'));if(prev)prev.classList.add('on');sIn.value='';};
  sBtns.forEach(x=>x.classList.remove('on'));
  b.classList.add('on');
  sIn.value=b.dataset.lcStatus;
  dlg.querySelector('[data-lc-confirm-text]').textContent='Do you want to save status "'+b.dataset.lcStatus+'"?';
  dlg.showModal();
  dlg.querySelector('[data-lc-yes]').onclick=()=>{dlg.close();sIn.form.submit();};
  dlg.querySelector('[data-lc-no]').onclick=()=>{dlg.close();reset();};
  dlg.oncancel=reset;
 }));
 const date=root.querySelector('[data-lc-date]');
 const chips=root.querySelectorAll('[data-lc-days]');
 chips.forEach(c=>c.addEventListener('click',()=>{
  const d=new Date();d.setDate(d.getDate()+parseInt(c.dataset.lcDays,10));
  const p=n=>String(n).padStart(2,'0');
  date.value=d.getFullYear()+'-'+p(d.getMonth()+1)+'-'+p(d.getDate());
  chips.forEach(x=>x.classList.remove('on'));c.classList.add('on');
 }));
 root.querySelectorAll('[data-lc-email-toggle]').forEach(b=>b.addEventListener('click',()=>{
  const f=root.querySelector('.lc-email-form');f.classList.toggle('open');
  const i=f.querySelector('input');if(f.classList.contains('open'))i.focus();
 }));
 root.querySelectorAll('[data-lc-touch]').forEach(a=>a.addEventListener('click',()=>{
  const body=new URLSearchParams({csrf:root.dataset.csrf,id:root.dataset.lead,kind:a.dataset.lcTouch});
  try{fetch('/lead-touch',{method:'POST',body:body,keepalive:true,credentials:'same-origin'});}catch(e){}
 }));
})();
(function(){
 const MON=['January','February','March','April','May','June','July','August','September','October','November','December'];
 const pad=n=>String(n).padStart(2,'0');
 const iso=d=>d.getFullYear()+'-'+pad(d.getMonth()+1)+'-'+pad(d.getDate());
 const parse=s=>{const m=/^(\d{4})-(\d{2})-(\d{2})$/.exec(s||'');return m?new Date(+m[1],+m[2]-1,+m[3]):null;};
 const label=s=>{const d=parse(s);return d?pad(d.getDate())+' '+MON[d.getMonth()].slice(0,3)+' '+d.getFullYear():'';};
 function init(root){
  if(root.dataset.rpReady)return;root.dataset.rpReady='1';
  const from=root.querySelector('[data-rp-from]'),to=root.querySelector('[data-rp-to]');
  const sum=root.querySelector('[data-rp-sum]'),cal=root.querySelector('[data-rp-cal]');
  const form=root.closest('form'),drop=root.hasAttribute('data-rp-drop'),need=root.hasAttribute('data-rp-need');
  const btn=form&&form.querySelector('[data-rp-apply]');
  let start=from.value,end=to.value;
  let view=parse(start)||parse(end)||new Date();view=new Date(view.getFullYear(),view.getMonth(),1);
  let hover='';
  function sync(){
   from.value=start;to.value=end;
   sum.textContent=start?(label(start)+' \u2192 '+(end?label(end):'select end date')):'Select date range';
   if(btn)btn.disabled=need&&!(start&&end);
  }
  function draw(){
   const y=view.getFullYear(),m=view.getMonth(),first=new Date(y,m,1).getDay(),days=new Date(y,m+1,0).getDate();
   const today=iso(new Date());
   const hi=end||(start&&hover&&hover>=start?hover:'');
   let h='<div class="rp-head"><button type="button" data-rp-nav="-12" aria-label="Previous year">\u00ab</button><button type="button" data-rp-nav="-1" aria-label="Previous month">\u2039</button><strong>'+MON[m]+' '+y+'</strong><button type="button" data-rp-nav="1" aria-label="Next month">\u203a</button><button type="button" data-rp-nav="12" aria-label="Next year">\u00bb</button></div><div class="rp-grid">';
   ['Su','Mo','Tu','We','Th','Fr','Sa'].forEach(d=>{h+='<span class="rp-dow">'+d+'</span>';});
   for(let i=0;i<first;i++)h+='<span></span>';
   for(let d=1;d<=days;d++){
    const k=y+'-'+pad(m+1)+'-'+pad(d);let c='rp-day';
    if(k===today)c+=' rp-today';
    if(start&&k===start)c+=' rp-start';
    if(hi&&k===hi)c+=' rp-end';
    if(start&&hi&&k>start&&k<hi)c+=' rp-mid';
    if(start&&hi&&start===hi&&k===start)c+=' rp-end';
    h+='<button type="button" class="'+c+'" data-rp-day="'+k+'">'+d+'</button>';
   }
   cal.innerHTML=h+'</div><div class="rp-foot"><button type="button" data-rp-clear>Clear</button></div>';
  }
  cal.addEventListener('click',e=>{e.stopPropagation();
   const nav=e.target.closest('[data-rp-nav]');
   if(nav){view=new Date(view.getFullYear(),view.getMonth()+(+nav.dataset.rpNav),1);draw();return;}
   if(e.target.closest('[data-rp-clear]')){start='';end='';hover='';sync();draw();return;}
   const day=e.target.closest('[data-rp-day]');if(!day)return;
   const k=day.dataset.rpDay;
   if(!start||(start&&end)){start=k;end='';}
   else if(k<start){end=start;start=k;}
   else{end=k;}
   hover='';sync();draw();
   if(drop&&start&&end){root.classList.remove('rp-open');}
  });
  cal.addEventListener('mouseover',e=>{
   const day=e.target.closest('[data-rp-day]');
   if(!day||!start||end)return;
   if(hover===day.dataset.rpDay)return;
   hover=day.dataset.rpDay;draw();
  });
  if(drop){
   sum.addEventListener('click',()=>{root.classList.toggle('rp-open');});
   document.addEventListener('click',e=>{if(!root.contains(e.target))root.classList.remove('rp-open');});
  }
  if(form)form.addEventListener('submit',e=>{if(need&&!(start&&end)){e.preventDefault();}else if(start&&!end){e.preventDefault();}});
  sync();draw();
 }
 const run=()=>document.querySelectorAll('[data-rp]').forEach(init);
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',run);else run();
})();
(function(){
 document.querySelectorAll('[data-pf]').forEach(root=>{
  const toggle=root.querySelector('[data-pf-toggle]');
  const form=root.querySelector('[data-pf-form]');
  const input=root.querySelector('[data-pf-input]');
  const empty=root.querySelector('[data-pf-empty]');
  const items=Array.from(root.querySelectorAll('.pf-list li'));
  let hl=-1;
  const visible=()=>items.filter(li=>!li.hidden);
  const paint=()=>{
   const v=visible();
   items.forEach(li=>li.firstElementChild.classList.remove('hl'));
   if(hl>=0&&v[hl]){v[hl].firstElementChild.classList.add('hl');v[hl].scrollIntoView({block:'nearest'});}
  };
  const filter=()=>{
   const q=input.value.trim().toLowerCase();
   items.forEach(li=>{li.hidden=q!==''&&li.textContent.toLowerCase().indexOf(q)===-1;});
   empty.hidden=visible().length>0;
   hl=-1;paint();
  };
  const open=()=>{
   form.hidden=false;toggle.setAttribute('aria-expanded','true');
   filter();input.focus();input.select();
  };
  const close=()=>{form.hidden=true;toggle.setAttribute('aria-expanded','false');};
  toggle.addEventListener('click',()=>{form.hidden?open():close();});
  input.addEventListener('input',filter);
  input.addEventListener('keydown',e=>{
   const v=visible();
   if(e.key==='ArrowDown'){e.preventDefault();hl=Math.min(hl+1,v.length-1);paint();}
   else if(e.key==='ArrowUp'){e.preventDefault();hl=Math.max(hl-1,0);paint();}
   else if(e.key==='Enter'&&hl>=0&&v[hl]){e.preventDefault();input.value=v[hl].firstElementChild.dataset.pfV;form.submit();}
   else if(e.key==='Escape'){close();toggle.focus();}
  });
  items.forEach(li=>li.firstElementChild.addEventListener('click',e=>{
   input.value=e.currentTarget.dataset.pfV;form.submit();
  }));
  document.addEventListener('click',e=>{if(!root.contains(e.target))close();});
 });
})();
(function(){
 const KEY='navGroupsOpen';
 const read=()=>{try{return JSON.parse(localStorage.getItem(KEY)||'{}')||{};}catch(e){return {};}};
 const write=v=>{try{localStorage.setItem(KEY,JSON.stringify(v));}catch(e){}};
 const label=g=>{const t=g.querySelector('[data-nav-group-btn]');return t?(t.getAttribute('title')||t.textContent.trim()):'';};
 const set=(g,open)=>{const b=g.querySelector('[data-nav-group-btn]');g.classList.toggle('open',open);if(b)b.setAttribute('aria-expanded',open?'true':'false');};
 const saved=read();
 document.querySelectorAll('[data-nav-group]').forEach(g=>{
  const name=label(g),b=g.querySelector('[data-nav-group-btn]');
  if(saved[name]===true)set(g,true);
  else if(saved[name]===false&&!(b&&b.classList.contains('active')))set(g,false);
  if(b)b.addEventListener('click',()=>{const o=g.classList.toggle('open');b.setAttribute('aria-expanded',o?'true':'false');const all=read();all[name]=o;write(all);});
 });
})();

// Team Management role filters: client-side only; preserves existing employee actions and data.
(function(){
 const tabs=document.querySelectorAll("[data-team-filter]");
 const records=document.querySelectorAll(".tm-team-record[data-team-role]");
 if(!tabs.length||!records.length)return;
 const normalize=role=>{const value=String(role||"").toLowerCase().trim();return value==="freelancers"?"freelancer":value;};
 tabs.forEach(tab=>tab.addEventListener("click",()=>{
  const selected=tab.dataset.teamFilter;
  tabs.forEach(item=>{const active=item===tab;item.classList.toggle("is-active",active);item.setAttribute("aria-selected",active?"true":"false");});
  records.forEach(record=>{const role=normalize(record.dataset.teamRole);record.hidden=selected!=="all"&&role!==normalize(selected);});
 }));
})();


// Tasks searchable multi-select controls with removable chips.
(function(){
 [['task-assignees','Select Sales Executive'],['task-customers','Select Related Customers']].forEach(([selectId,placeholder])=>{
  const select=document.getElementById(selectId);
  if(!select||select.dataset.enhanced==='1')return;
  select.dataset.enhanced='1';
  const wrap=document.createElement('div');wrap.className='task-multi';
  const trigger=document.createElement('div');trigger.className='task-multi-control';trigger.setAttribute('role','combobox');trigger.setAttribute('aria-expanded','false');
  const chips=document.createElement('div');chips.className='task-multi-chips';
  const input=document.createElement('input');input.type='text';input.className='task-multi-search';input.placeholder=placeholder;input.autocomplete='off';input.setAttribute('aria-label',placeholder);
  const arrow=document.createElement('span');arrow.className='task-multi-arrow';arrow.textContent='⌄';
  trigger.append(chips,input,arrow);
  const menu=document.createElement('div');menu.className='task-multi-menu';menu.hidden=true;menu.setAttribute('role','listbox');menu.setAttribute('aria-multiselectable','true');
  select.parentNode.insertBefore(wrap,select);wrap.append(trigger,menu,select);select.hidden=true;
  const options=Array.from(select.options);
  function filter(){
   const query=input.value.trim().toLowerCase();menu.replaceChildren();let shown=0;
   options.forEach(option=>{
    if(!option.textContent.toLowerCase().includes(query))return;shown++;
    const item=document.createElement('button');item.type='button';item.className='task-multi-option'+(option.selected?' selected':'');item.setAttribute('role','option');item.setAttribute('aria-selected',option.selected?'true':'false');
    const label=document.createElement('span');label.textContent=option.textContent;const check=document.createElement('span');check.className='task-multi-check';check.textContent=option.selected?'✓':'';
    item.append(label,check);item.addEventListener('click',()=>{option.selected=!option.selected;render();input.focus();});menu.append(item);
   });
   if(!shown){const empty=document.createElement('div');empty.className='task-multi-empty';empty.textContent='No matching options';menu.append(empty);}
  }
  function render(){
   chips.replaceChildren();
   options.filter(o=>o.selected).forEach(option=>{
    const chip=document.createElement('span');chip.className='task-multi-chip';const label=document.createElement('span');label.textContent=option.textContent;
    const remove=document.createElement('button');remove.type='button';remove.textContent='×';remove.setAttribute('aria-label','Remove '+option.textContent);
    remove.addEventListener('click',e=>{e.stopPropagation();option.selected=false;render();select.dispatchEvent(new Event('change',{bubbles:true}));});
    chip.append(label,remove);chips.append(chip);
   });
   if(!chips.children.length){const hint=document.createElement('span');hint.className='task-multi-placeholder';hint.textContent=placeholder;chips.append(hint);}
   filter();
  }
  function open(){menu.hidden=false;trigger.classList.add('is-open');trigger.setAttribute('aria-expanded','true');filter();}
  function close(){menu.hidden=true;trigger.classList.remove('is-open');trigger.setAttribute('aria-expanded','false');}
  input.addEventListener('focus',open);input.addEventListener('input',()=>{open();filter();});
  trigger.addEventListener('click',e=>{if(e.target.closest('button'))return;open();input.focus();});
  input.addEventListener('keydown',e=>{if(e.key==='Escape'){close();input.blur();}else if(e.key==='Enter'){e.preventDefault();const first=menu.querySelector('.task-multi-option');if(first)first.click();}});
  document.addEventListener('click',e=>{if(!wrap.contains(e.target))close();});
  select.addEventListener('change',render);render();
 });
})();

// Tasks management controls: native confirmation dialogs and deep-linked edit panel.
document.querySelectorAll('[data-task-dialog-open]').forEach(button=>{
 const dialog=document.getElementById(button.dataset.taskDialogOpen);
 if(!dialog)return;
 button.addEventListener('click',()=>{if(typeof dialog.showModal==='function')dialog.showModal();else if(window.confirm('Are you sure you want to permanently delete this task? All associated assignments and customer links will also be deleted. This action cannot be undone.'))dialog.querySelector('form')?.requestSubmit();});
});
document.querySelectorAll('[data-task-dialog-close]').forEach(button=>button.addEventListener('click',()=>button.closest('dialog')?.close()));
document.querySelectorAll('[data-task-edit-cancel]').forEach(button=>button.addEventListener('click',()=>{const panel=button.closest('details');if(panel)panel.open=false;}));
if(location.hash==='#task-edit'){
 const panel=document.getElementById('task-edit');
 if(panel){panel.open=true;panel.scrollIntoView({block:'start',behavior:'smooth'});}
}
