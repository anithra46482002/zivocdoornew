(function(){
 const tabs=document.querySelectorAll('[data-wl-tab]');
 tabs.forEach(tab=>tab.addEventListener('click',()=>{
  tabs.forEach(t=>{const on=t===tab;t.classList.toggle('on',on);t.setAttribute('aria-selected',on?'true':'false');});
  document.querySelectorAll('[data-wl-panel]').forEach(p=>{p.hidden=p.dataset.wlPanel!==tab.dataset.wlTab;});
 }));
 const root=document.querySelector('[data-wl-chart]');
 if(!root)return;
 const plot=root.querySelector('[data-wl-plot]'),totalEl=root.querySelector('[data-wl-total]'),deltaEl=root.querySelector('[data-wl-delta]'),select=root.querySelector('[data-wl-range]');
 let data={rows:[],today:''};
 try{data=JSON.parse(document.getElementById('wl-data').textContent)||data;}catch(e){}
 const MON=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'],DAY=['Sun','Mon','Tue','Wed','Thu','Fri','Sat'];
 const pad=n=>String(n).padStart(2,'0');
 const iso=d=>d.getUTCFullYear()+'-'+pad(d.getUTCMonth()+1)+'-'+pad(d.getUTCDate());
 const parse=s=>{const p=s.split('-');return new Date(Date.UTC(+p[0],+p[1]-1,+p[2]));};
 const addDays=(s,n)=>{const d=parse(s);d.setUTCDate(d.getUTCDate()+n);return iso(d);};
 const monthStart=(y,m)=>iso(new Date(Date.UTC(y,m,1)));
 const today=/^\d{4}-\d{2}-\d{2}$/.test(data.today||'')?data.today:iso(new Date());
 const rows=(data.rows||[]).filter(r=>r&&r.d);
 const money=n=>'\u20b9'+Number(n||0).toLocaleString('en-IN',{maximumFractionDigits:2});
 const short=v=>v>=100000&&v%100000===0?(v/100000)+'L':v>=1000?(Math.round(v/100)/10)+'K':String(v);
 const sum=(a,b)=>rows.reduce((s,r)=>r.d>=a&&r.d<b?s+r.a:s,0);
 function build(r){
  const t=parse(today),y=t.getUTCFullYear(),m=t.getUTCMonth(),b=[];
  if(r==='7d'){
   const s=addDays(today,-6);
   for(let i=0;i<7;i++){const a=addDays(s,i);b.push({label:DAY[parse(a).getUTCDay()],start:a,end:addDays(a,1)});}
   return{b,prev:{start:addDays(s,-7),end:s}};
  }
  if(r==='30d'){
   const s=addDays(today,-29);
   for(let i=0;i<6;i++){const a=addDays(s,i*5),d=parse(a);b.push({label:d.getUTCDate()+' '+MON[d.getUTCMonth()],start:a,end:addDays(a,5)});}
   return{b,prev:{start:addDays(s,-30),end:s}};
  }
  if(r==='month'){
   const first=monthStart(y,m),next=monthStart(y,m+1),cuts=[0,7,14,21,28,40];
   for(let i=0;i<5;i++){
    const a=addDays(first,cuts[i]);
    if(a>=next||a>today)break;
    const e=addDays(first,cuts[i+1]);
    b.push({label:'W'+(i+1),start:a,end:e<next?e:next});
   }
   return{b,prev:{start:monthStart(y,m-1),end:first}};
  }
  if(r==='3m'||r==='6m'){
   const n=r==='3m'?3:6;
   for(let i=n-1;i>=0;i--){const mm=m-i;b.push({label:MON[((mm%12)+12)%12],start:monthStart(y,mm),end:monthStart(y,mm+1)});}
   return{b,prev:{start:monthStart(y,m-2*n+1),end:monthStart(y,m-n+1)}};
  }
  if(r==='year'){
   for(let i=0;i<=m;i++)b.push({label:MON[i],start:monthStart(y,i),end:monthStart(y,i+1)});
   return{b,prev:{start:monthStart(y-1,0),end:monthStart(y-1,m+1)}};
  }
  const first=rows.length?rows.reduce((a,r)=>r.d<a?r.d:a,rows[0].d):today,fy=+first.slice(0,4);
  if(y>fy){for(let i=fy;i<=y;i++)b.push({label:String(i),start:monthStart(i,0),end:monthStart(i+1,0)});}
  else{for(let i=+first.slice(5,7)-1;i<=m;i++)b.push({label:MON[i],start:monthStart(y,i),end:monthStart(y,i+1)});}
  return{b,prev:null};
 }
 function nice(max){
  if(max<=0)return{step:250,ticks:4};
  const v=max/4,e=Math.pow(10,Math.floor(Math.log10(v))),f=v/e,nf=f<=1?1:f<=2?2:f<=5?5:10,step=nf*e;
  return{step,ticks:Math.max(1,Math.ceil(max/step))};
 }
 function render(){
  const cfg=build(select.value),vals=cfg.b.map(x=>({label:x.label,v:sum(x.start,x.end)}));
  const total=vals.reduce((s,x)=>s+x.v,0),max=Math.max(0,...vals.map(x=>x.v)),sc=nice(max),top=sc.step*sc.ticks;
  totalEl.textContent=money(total);
  const prev=cfg.prev?sum(cfg.prev.start,cfg.prev.end):0;
  if(cfg.prev&&prev>0){
   const pct=(total-prev)/prev*100,up=pct>=0;
   deltaEl.hidden=false;
   deltaEl.className='wl-delta '+(up?'up':'down');
   deltaEl.textContent=(up?'\u25B2 +':'\u25BC ')+pct.toFixed(1)+'%';
  }else deltaEl.hidden=true;
  let ys='',ls='';
  for(let i=sc.ticks;i>=0;i--){ys+='<span>'+short(sc.step*i)+'</span>';ls+='<i></i>';}
  let cols='';
  const peak=max>0?vals.findIndex(x=>x.v===max):-1;
  vals.forEach((x,i)=>{
   const h=top>0?x.v/top*100:0;
   cols+='<button type="button" class="wl-col'+(i===peak?' on':'')+'" aria-label="'+x.label+': '+money(x.v)+'"><span class="wl-tip" style="bottom:calc('+h+'% + 8px)">'+money(x.v)+'</span><b style="height:'+Math.max(h,x.v>0?2:0)+'%"></b></button>';
  });
  let labels='';
  vals.forEach(x=>{labels+='<span>'+x.label+'</span>';});
  plot.innerHTML='<div class="wl-y">'+ys+'</div><div class="wl-zone"><div class="wl-lines">'+ls+'</div><div class="wl-bars">'+cols+'</div><div class="wl-x">'+labels+'</div></div>';
  plot.querySelectorAll('.wl-col').forEach(c=>c.addEventListener('click',()=>{plot.querySelectorAll('.wl-col').forEach(o=>o.classList.toggle('on',o===c));}));
 }
 select.addEventListener('change',render);
 render();
})();
