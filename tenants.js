// Tenant folders: many PDFs (contract + amendments) -> one text file per tenant.
// Depends on helpers from index.html / workflows.js: $, run, api, token, busy, downloadBlob.
let tenantItems=[],tenantSequence=0;
function tenantPath(file,path){return (path||file.webkitRelativePath||file.name).replace(/\\/g,'/')}
function tenantRank(name){let n=name.toLowerCase();if(/nachtrag|ergänzung|ergaenzung|änderung|aenderung|zusatzvereinbarung|addendum/.test(n))return 1;if(/anlage|anhang|protokoll|übergabe|uebergabe/.test(n))return 2;if(/mietvertrag|(^|[^a-z])mv([^a-z]|$)/.test(n))return 0;return 3}
function tenantGroup(path){let parts=path.split('/'),file=parts[parts.length-1].replace(/\.pdf$/i,''),mode=$('tenantGrouping').value;if(mode==='file')return file.split(/_| - /)[0].trim()||file;if(parts.length<2)return 'Ohne Ordner';return mode==='top'&&parts.length>2?parts[1]:parts[parts.length-2]}
const naturally=(a,b)=>a.localeCompare(b,'de',{numeric:true,sensitivity:'base'});
function tenantRenumber(){let groups={};for(let item of tenantItems)(groups[item.group]??=[]).push(item);for(let items of Object.values(groups)){items.sort((a,b)=>tenantRank(a.file.name)-tenantRank(b.file.name)||naturally(a.file.name,b.file.name));items.forEach((item,i)=>item.order=i+1)}}
function tenantSorted(){return [...tenantItems].sort((a,b)=>naturally(a.group,b.group)||a.order-b.order)}
function renderTenants(){
 $('tenantRows').replaceChildren();
 for(let item of tenantSorted()){
  let row=document.createElement('tr'),group=document.createElement('input'),order=document.createElement('input');
  group.type='text';group.value=item.group;group.style.margin='0';group.onchange=()=>{item.group=group.value.trim().replace(/[\/\\]/g,'-')||'Ohne Gruppe';item.order=999;let same=tenantItems.filter(e=>e.group===item.group).sort((a,b)=>a.order-b.order);same.forEach((e,i)=>e.order=i+1);renderTenants()};
  order.type='number';order.min='1';order.value=String(item.order);order.style.width='60px';order.onchange=()=>{let target=Math.max(1,Number(order.value)||1),same=tenantItems.filter(e=>e.group===item.group&&e!==item).sort((a,b)=>a.order-b.order);same.splice(target-1,0,item);same.forEach((e,i)=>e.order=i+1);renderTenants()};
  let cells=[group,order,document.createTextNode(item.file.name),document.createTextNode(item.path.split('/').slice(0,-1).join('/')||'–'),document.createTextNode(item.status)];
  for(let content of cells){let cell=document.createElement('td');cell.append(content);row.append(cell)}
  $('tenantRows').append(row);
 }
 let groups=new Set(tenantItems.map(e=>e.group)).size;
 if(!busy)$('tenantProgress').textContent=tenantItems.length?`${tenantItems.length} PDFs · ${groups} Mieter / Gruppen. Gruppen und Reihenfolge prüfen, dann zusammenführen.`:'';
}
function addTenantFiles(entries){
 let added=0;
 for(let {file,path} of entries){if(!/\.pdf$/i.test(file.name))continue;if(file.size>150*1024*1024)throw Error(`${file.name}: maximal 150 MB pro PDF`);path=tenantPath(file,path);if(tenantItems.some(e=>e.path===path&&e.file.size===file.size))continue;tenantItems.push({id:++tenantSequence,file,path,group:tenantGroup(path),order:0,status:'Wartet'});added++}
 if(!added)throw Error('Keine neuen PDFs gefunden.');
 tenantRenumber();$('tenantPanel').open=true;renderTenants();
}
async function droppedEntries(items){
 let result=[];
 async function walk(entry,prefix){
  if(entry.isFile){let file=await new Promise((ok,no)=>entry.file(ok,no));result.push({file,path:prefix+file.name});return}
  if(entry.isDirectory){let reader=entry.createReader(),batch;do{batch=await new Promise((ok,no)=>reader.readEntries(ok,no));for(let child of batch)await walk(child,prefix+entry.name+'/')}while(batch.length)}
 }
 for(let entry of items.map(i=>i.webkitGetAsEntry&&i.webkitGetAsEntry()).filter(Boolean))await walk(entry,'');
 return result;
}
$('tenantPanel').addEventListener('drop',e=>{e.preventDefault();e.stopPropagation();document.body.classList.remove('drop-active');if(busy)return;let items=[...e.dataTransfer.items];run(async()=>{try{addTenantFiles(await droppedEntries(items))}catch(err){$('tenantProgress').textContent=err.message}})});
$('tenantFolder').onchange=()=>{try{addTenantFiles([...$('tenantFolder').files].map(file=>({file})))}catch(e){$('tenantProgress').textContent=e.message}$('tenantFolder').value=''};
$('tenantFiles').onchange=()=>{try{addTenantFiles([...$('tenantFiles').files].map(file=>({file})))}catch(e){$('tenantProgress').textContent=e.message}$('tenantFiles').value=''};
$('tenantGrouping').onchange=()=>{for(let item of tenantItems)item.group=tenantGroup(item.path);tenantRenumber();renderTenants()};
$('tenantClear').onclick=()=>{if(busy)return;tenantItems=[];renderTenants();$('tenantProgress').textContent='Liste geleert.'};
$('tenantRun').onclick=()=>run(async()=>{
 if(!tenantItems.length)throw Error('Zuerst einen Ordner oder PDFs hinzufügen.');
 let ordered=tenantSorted(),fmt=$('textFormat').value,groups=[],failed=0,ocr=0;
 for(let [i,item] of ordered.entries()){
  const began=Date.now(),update=()=>{$('tenantProgress').textContent=`${i+1}/${ordered.length} · ${item.group}: ${item.file.name} · ${Math.floor((Date.now()-began)/1000)} s`};
  update();let timer=setInterval(update,1000),doc={name:item.file.name};item.status='Läuft';renderTenants();
  try{
   let options={format:fmt,page_markers:$('textMarkers').checked,dpi:Number($('tenantDpi').value),name:item.file.name};
   let r=await fetch('/text/file',{method:'POST',headers:{'X-Token':token,'X-Options':encodeURIComponent(JSON.stringify(options))},body:item.file}),j=await r.json();
   if(!r.ok)throw Error(j.error||'Umwandlung fehlgeschlagen');
   Object.assign(doc,{text:j.text,pages:j.pages,ocr_pages:j.ocr_pages,empty_pages:j.empty_pages});if(j.ocr_pages.length)ocr++;
   item.status=j.ocr_pages.length?`Fertig · OCR S. ${j.ocr_pages.join(', ')}`:'Fertig';
  }catch(e){doc.error=e.message;item.status=`Fehler: ${e.message}`;failed++}finally{clearInterval(timer)}
  let group=groups.find(g=>g.name===item.group);if(!group)groups.push(group={name:item.group,documents:[]});group.documents.push(doc);renderTenants();
 }
 downloadBlob(await(await api('/text/zip',{groups,format:fmt})).blob(),'Mieter-Texte.zip');
 $('tenantProgress').textContent=`${groups.length} Mieterdateien erstellt aus ${ordered.length} PDFs${ocr?` · ${ocr} mit OCR (Zahlen und Namen prüfen)`:''}${failed?` · ${failed} Fehler: Diese fehlen in den Dateien und sind dort markiert.`:''}`;
});
