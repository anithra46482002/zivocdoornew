(function(){
 const dialog=document.getElementById('rc-generate-dialog');
 if(!dialog)return;
 const form=dialog.querySelector('form'),order=dialog.querySelector('[data-rc-order]');
 document.querySelectorAll('[data-rc-open]').forEach(button=>button.addEventListener('click',()=>{
  const d=button.dataset;
  form.elements.receipt_id.value=d.id;
  form.elements.payment_method.value=d.method||form.elements.payment_method.options[0].value;
  form.elements.amount.value=d.amount;
  form.elements.received_for.value=d.purpose;
  order.textContent=d.order;
  if(dialog.showModal)dialog.showModal();
 }));
 dialog.querySelectorAll('[data-qt-close]').forEach(item=>item.addEventListener('click',()=>dialog.close()));
 dialog.addEventListener('click',event=>{if(event.target===dialog)dialog.close();});
})();
