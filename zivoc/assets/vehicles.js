(function(){
 const dialog=document.getElementById('vh-dialog');
 if(!dialog)return;
 const form=dialog.querySelector('form'),title=dialog.querySelector('[data-vh-title]'),note=dialog.querySelector('[data-vh-imgnote]');
 const open=()=>{if(dialog.showModal)dialog.showModal();};
 document.querySelectorAll('[data-vh-add]').forEach(button=>button.addEventListener('click',()=>{
  form.reset();
  form.elements.vehicle_id.value='';
  title.textContent='Add vehicle';
  note.hidden=true;
  open();
 }));
 document.querySelectorAll('[data-vh-edit]').forEach(button=>button.addEventListener('click',()=>{
  const d=button.dataset;
  form.reset();
  form.elements.vehicle_id.value=d.id;
  form.elements.name.value=d.name;
  form.elements.brand.value=d.brand;
  form.elements.vehicle_number.value=d.number;
  form.elements.mfg_year.value=d.year;
  form.elements.fitness_expiry.value=d.fitness;
  form.elements.insurance_date.value=d.insDate;
  form.elements.insurance_expiry.value=d.insExp;
  title.textContent='Edit vehicle';
  note.hidden=false;
  open();
 }));
})();
