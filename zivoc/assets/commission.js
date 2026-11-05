'use strict';
(function(){
 const form=document.querySelector('.cm-form-el');
 if(!form)return;
 const fixed=form.querySelector('[data-cm-fixed]');
 const range=form.querySelector('[data-cm-range]');
 const rows=form.querySelector('[data-cm-rows]');
 const tpl=document.getElementById('cm-row-tpl');
 const sync=()=>{
  const kind=(form.querySelector('input[name="type"]:checked')||{}).value||'fixed';
  fixed.hidden=kind!=='fixed';
  range.hidden=kind!=='range';
  form.querySelectorAll('.cm-type').forEach(label=>label.classList.toggle('on',label.querySelector('input').checked));
 };
 const reindex=()=>{
  Array.from(rows.querySelectorAll('.cm-row')).forEach((row,index)=>{
   row.querySelectorAll('input').forEach(input=>{input.name=input.name.replace(/ranges\[[^\]]*\]/,'ranges['+index+']');});
  });
 };
 form.querySelectorAll('input[name="type"]').forEach(radio=>radio.addEventListener('change',sync));
 form.addEventListener('click',event=>{
  if(event.target.closest('[data-cm-add]')){
   const node=tpl.content.firstElementChild.cloneNode(true);
   const last=rows.querySelector('.cm-row:last-child');
   if(last){
    const end=last.querySelectorAll('input')[1].value;
    if(end!=='')node.querySelector('input').value=String(Number(end)+1);
   }
   rows.append(node);reindex();
  }
  const remove=event.target.closest('[data-cm-remove]');
  if(remove){
   if(rows.querySelectorAll('.cm-row').length>1)remove.closest('.cm-row').remove();
   reindex();
  }
 });
 sync();
})();
(function(){
 document.querySelectorAll('.cm-table').forEach(table=>{
  const heads=Array.from(table.querySelectorAll('thead th')).map(th=>th.textContent.trim());
  if(!heads.length)return;
  table.querySelectorAll('tbody tr').forEach(row=>{
   const cells=Array.from(row.children);
   if(cells.length!==heads.length)return;
   cells.forEach((cell,index)=>cell.setAttribute('data-label',heads[index]));
  });
  table.classList.add('cm-stack');
 });
})();
