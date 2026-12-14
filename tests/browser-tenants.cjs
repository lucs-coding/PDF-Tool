// Run against a separate test server: node tests/browser-tenants.cjs URL
// Use a UTF-8 locale (LANG=C.UTF-8) so Chromium can read non-ASCII paths.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const os = require('node:os');
const {execFileSync} = require('node:child_process');
(async()=>{
 const temp=fs.mkdtempSync(path.join(os.tmpdir(),'pdf-tool-tenants-')),root=path.join(temp,'Haus A');
 const make=(file,text)=>{fs.mkdirSync(path.dirname(file),{recursive:true});execFileSync(path.join(__dirname,'../.venv/bin/python'),['-c',"import pymupdf as f,sys; d=f.open(); d.new_page().insert_text((60,100),sys.argv[2],fontsize=12); d.save(sys.argv[1]); d.close()",file,text])};
 make(path.join(root,'Mueller','Nachtrag 10.pdf'),'Nachtrag zehn Miete 900 EUR');
 make(path.join(root,'Mueller','Nachtrag 2.pdf'),'Nachtrag zwei Miete 870 EUR');
 make(path.join(root,'Mueller','Mietvertrag.pdf'),'Mietvertrag Miete 850 EUR');
 make(path.join(root,'Schmidt','MV Schmidt.pdf'),'Mietvertrag Schmidt');
 fs.writeFileSync(path.join(root,'Schmidt','kaputt.pdf'),'%PDF-1.4 kaputt');
 const browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH||'/usr/bin/chromium',headless:true,args:['--no-sandbox']});
 try{
  const page=await browser.newPage({acceptDownloads:true});const errors=[];page.on('pageerror',e=>errors.push(e.message));
  // The UI groups controls into views/tabs; open the one holding the target like a user would.
  for(const m of ['click','fill','selectOption','check','uncheck']){const orig=page[m].bind(page);page[m]=async(sel,...args)=>{await page.evaluate(s=>{let el=document.querySelector(s);if(el&&typeof revealControl==='function')revealControl(el)},sel).catch(()=>{});return orig(sel,...args)}}
  await page.goto(process.argv[2]||'http://127.0.0.1:8766');
  await page.click('#tenantPanel summary');
  await page.setInputFiles('#tenantFolder',temp);
  await page.waitForFunction(()=>document.querySelectorAll('#tenantRows tr').length===5);
  const rows=await page.$$eval('#tenantRows tr',rs=>rs.map(r=>[r.querySelector('input').value,r.querySelectorAll('input')[1].value,r.cells[2].textContent].join('|')));
  assert.deepEqual(rows,['Mueller|1|Mietvertrag.pdf','Mueller|2|Nachtrag 2.pdf','Mueller|3|Nachtrag 10.pdf','Schmidt|1|MV Schmidt.pdf','Schmidt|2|kaputt.pdf']);
  // Moving a file to another tenant by renaming its group.
  await page.locator('#tenantRows tr').nth(3).locator('input').first().fill('Mueller');
  await page.locator('#tenantRows tr').nth(3).locator('input').first().dispatchEvent('change');
  await page.waitForFunction(()=>[...document.querySelectorAll('#tenantRows tr')].filter(r=>r.querySelector('input').value==='Mueller').length===4);
  const [download]=await Promise.all([page.waitForEvent('download'),page.click('#tenantRun')]);
  const zip=path.join(temp,'out.zip');await download.saveAs(zip);
  await page.waitForFunction(()=>document.querySelector('#tenantProgress').textContent.includes('Mieterdateien'));
  assert.match(await page.textContent('#tenantProgress'),/2 Mieterdateien erstellt aus 5 PDFs · 1 Fehler/);
  const text=execFileSync(path.join(__dirname,'../.venv/bin/python'),['-c',"import zipfile,sys; print(zipfile.ZipFile(sys.argv[1]).read('Mueller.md').decode())",zip]).toString();
  assert(text.indexOf('Miete 850')<text.indexOf('Miete 870')&&text.indexOf('Miete 870')<text.indexOf('Miete 900'));
  assert.match(text,/^# Mieter: Mueller\nQuelle: Mietvertrag.pdf, Nachtrag 2.pdf, Nachtrag 10.pdf, MV Schmidt.pdf · Seiten: 4/);
  assert.match(text,/## MV Schmidt\n\n--- NT3 Seite 1 ---\n\nMietvertrag Schmidt/);
  assert.match(text,/--- NT1 Seite 1 ---\n\nNachtrag zwei/);
  assert.deepEqual(errors,[]);
  console.log('Tenant browser checks passed: folder upload, grouping, natural order, regrouping, error marking, ZIP per tenant.');
 }finally{await browser.close();fs.rmSync(temp,{recursive:true,force:true})}
})().catch(e=>{console.error(e);process.exit(1)});
