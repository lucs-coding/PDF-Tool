// Run against a separate test server: node tests/browser-agent-md.cjs URL
// Text für Agenten (.md): single file with title / code and batch merged into one .md.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const os = require('node:os');
const {execFileSync} = require('node:child_process');
(async()=>{
 const temp=fs.mkdtempSync(path.join(os.tmpdir(),'pdf-tool-md-')),python=path.join(__dirname,'../.venv/bin/python');
 const make=(file,label,pages)=>execFileSync(python,['-c',"import pymupdf as f,sys; d=f.open(); [d.new_page().insert_text((60,100),f'{sys.argv[2]} Seite {n+1}: SECRET Klausel 14.3',fontsize=12) for n in range(int(sys.argv[3]))]; d.save(sys.argv[1]); d.close()",file,label,String(pages)]);
 make(path.join(temp,'Mietvertrag.pdf'),'Vertrag',3);make(path.join(temp,'Nachtrag 1.pdf'),'Nachtrag',1);
 const unzip=(zip,name)=>execFileSync(python,['-c',"import zipfile,sys; print(zipfile.ZipFile(sys.argv[1]).read(sys.argv[2]).decode(),end='')",zip,name]).toString();
 const browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH||'/usr/bin/chromium',headless:true,args:['--no-sandbox']});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:1000},acceptDownloads:true});
  for(const m of ['click','fill','selectOption','check','uncheck']){const orig=page[m].bind(page);page[m]=async(sel,...args)=>{await page.evaluate(s=>{let el=document.querySelector(s);if(el&&typeof revealControl==='function')revealControl(el)},sel).catch(()=>{});return orig(sel,...args)}}
  const errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.goto(process.argv[2]||'http://127.0.0.1:8766');
  // Single file: redact, approve, export with title and code.
  await page.setInputFiles('#file',path.join(temp,'Mietvertrag.pdf'));
  await page.waitForFunction(()=>count===3&&!busy);
  await page.fill('#term','SECRET');await page.waitForFunction(()=>document.querySelectorAll('#results button').length===3);
  await page.click('#search');
  await page.evaluate(()=>setSaveKind('text'));
  await page.fill('#textTitle','Mieter Müller · Mietvertrag');await page.fill('#textCode','MV');
  await page.click('#textExport');
  await page.waitForFunction(()=>/freigeben/.test(document.querySelector('#status').textContent));
  for(let n=0;n<3;n++){await page.evaluate(async n=>{page=n;await show()},n);await page.click('#approvePage')}
  let download=page.waitForEvent('download');await page.click('#textExport');download=await download;
  assert.equal(download.suggestedFilename(),'Mietvertrag.md');
  const md=fs.readFileSync(await download.path(),'utf8');
  assert.match(md,/^# Mieter Müller · Mietvertrag\nQuelle: Mietvertrag\.pdf · Seiten: 3 · Export: \d\d\.\d\d\.\d{4} · OCR-Seiten: 0\n/);
  assert.match(md,/--- MV Seite 3 ---\n\nVertrag Seite 3: \[geschwärzt\] Klausel 14\.3/);
  assert(!md.includes('SECRET'));
  await page.waitForFunction(()=>/Zeichen · 1 Datei/.test(document.querySelector('#textState').textContent));
  // Same state as JSON: pages with marks and paragraphs.
  await page.selectOption('#textFormat','json');
  assert.equal(await page.textContent('#textExport'),'Text für Agenten speichern (.json)');
  download=page.waitForEvent('download');await page.click('#textExport');download=await download;
  assert.equal(download.suggestedFilename(),'Mietvertrag.json');
  const data=JSON.parse(fs.readFileSync(await download.path(),'utf8'));
  assert.equal(data.titel,'Mieter Müller · Mietvertrag');
  assert.deepEqual(data.dokumente[0].seiten.map(p=>p.marke),['MV Seite 1','MV Seite 2','MV Seite 3']);
  assert.deepEqual(data.dokumente[0].seiten[2].absaetze,['Vertrag Seite 3: [geschwärzt] Klausel 14.3']);
  await page.selectOption('#textFormat','md');
  // Batch: two files merged into one .md with codes MV / NT1.
  await page.setInputFiles('#batchFiles',[path.join(temp,'Mietvertrag.pdf'),path.join(temp,'Nachtrag 1.pdf')]);
  await page.waitForFunction(()=>batchQueue.length===2);
  assert.deepEqual(await page.$$eval('#batchRows input[type=text]',inputs=>inputs.map(i=>i.value)),['MV','NT1']);
  await page.check('#batchMdMerge');await page.check('#batchJson');await page.fill('#batchMdTitle','Mieter Müller');
  await page.click('#batchRun');await page.waitForFunction(()=>!busy&&batchQueue.every(e=>e.status==='Fertig'));
  assert.match(await page.locator('#batchRows tr').first().textContent(),/Zeichen · 1 Teil/);
  download=page.waitForEvent('download');await page.click('#batchZip');download=await download;
  const zip=path.join(temp,'batch.zip');await download.saveAs(zip);
  const merged=unzip(zip,'Text für Agenten/Mieter Müller.md');
  assert.match(merged,/^# Mieter Müller\nQuelle: Mietvertrag\.pdf, Nachtrag 1\.pdf · Seiten: 4/);
  assert.match(merged,/## Mietvertrag\n\n--- MV Seite 1 ---[\s\S]*## Nachtrag 1\n\n--- NT1 Seite 1 ---\n\nNachtrag Seite 1/);
  assert.deepEqual(JSON.parse(unzip(zip,'Text für Agenten/Mieter Müller.json')).dokumente.map(d=>d.kuerzel),['MV','NT1']);
  assert.equal(JSON.parse(unzip(zip,'Text für Agenten/Nachtrag 1.json')).dokumente[0].seiten[0].marke,'NT1 Seite 1');
  assert.match(unzip(zip,'Ergebnisbericht.csv'),/md_zeichen;md_teile/);
  assert.deepEqual(errors,[]);
  console.log('Agent text browser checks passed: review guard, title/code, redaction, page markers, batch codes, merged .md, JSON single/batch, report columns.');
 }finally{await browser.close();fs.rmSync(temp,{recursive:true,force:true})}
})().catch(e=>{console.error(e);process.exit(1)});
