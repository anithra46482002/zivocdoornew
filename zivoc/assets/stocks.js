(function(){
 const dialog=document.getElementById('st-editor');
 if(!dialog)return;
 const form=dialog.querySelector('form'),title=document.getElementById('st-editor-title');
 const img=document.getElementById('st-preview-img'),empty=document.getElementById('st-preview-empty');
 let objectUrl=null,currentImage='';
 function preview(url){
  img.onerror=()=>{img.hidden=true;empty.textContent='Image unavailable';empty.hidden=false;};
  img.removeAttribute('src');
  img.hidden=!url;empty.hidden=!!url;
  if(!url)empty.textContent='No product image';
  if(url)img.src=url;
 }
 function open(button){
  form.reset();
  if(objectUrl){URL.revokeObjectURL(objectUrl);objectUrl=null;}
  const existing=!!button.dataset.id;
  form.elements.id.value=existing?button.dataset.id:'0';
  dialog.querySelectorAll('.st-create').forEach(label=>{
   label.hidden=existing;
   label.querySelectorAll('input').forEach(input=>{input.disabled=existing;});
  });
  title.textContent=existing?'Edit product':'New product';const codeRow=dialog.querySelector('.st-show');codeRow.hidden=!existing;document.getElementById('st-code-view').value=existing?(button.dataset.code||''):'';
  currentImage='';
  if(existing){
   const group=form.elements.item_group;
   if(button.dataset.group&&!Array.from(group.options).some(o=>o.value===button.dataset.group)){group.add(new Option(button.dataset.group,button.dataset.group));}
   form.elements.item_name.value=button.dataset.name||'';
   group.value=button.dataset.group||'';
   form.elements.standard_price.value=button.dataset.standard||'';
   form.elements.retail_price.value=button.dataset.retail||'';
   form.elements.category_id.value=button.dataset.category||'';
   currentImage=button.dataset.image||'';
  }
  preview(currentImage);
  dialog.showModal();
 }
 document.querySelectorAll('[data-st-edit]').forEach(button=>button.addEventListener('click',()=>open(button)));
 form.elements.image.addEventListener('change',()=>{
  if(objectUrl){URL.revokeObjectURL(objectUrl);objectUrl=null;}
  const file=form.elements.image.files[0];
  objectUrl=file?URL.createObjectURL(file):null;
  preview(objectUrl||currentImage);
 });
})();
document.querySelectorAll('[data-st-confirm]').forEach(button=>{
 const form=button.closest('form');
 if(form)form.addEventListener('submit',event=>{if(!confirm(button.dataset.stConfirm))event.preventDefault();});
});

document.querySelectorAll('[data-st-auto]').forEach(select=>select.addEventListener('change',()=>{if(select.form)select.form.submit();}));
