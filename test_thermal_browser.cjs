// Disposable localhost only. Test print layout in Chromium, never a real printer.
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
assert.equal(process.env.ATRIO_SYNTHETIC_ONLY,'1');
(async()=>{
 const browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH||undefined,args:['--no-sandbox'],headless:true});
 try{
  const page=await browser.newPage({viewport:{width:390,height:844}});
  const err=[];
  page.on('pageerror',e=>err.push(e.message));
  await page.goto('http://127.0.0.1:8765/painel');
  await page.locator('#password').fill('SyntheticReceipt123');
  await page.locator('#enter').click();
  await page.locator('#dashboard').waitFor({state:'visible'});
  await page.goto('http://127.0.0.1:8765/balcao/comandas/1/consumacao');
  await page.locator('.receipt-logo').waitFor({state:'visible'});
  await page.waitForFunction(()=>document.querySelector('.receipt-logo').naturalWidth>0);
  assert.match(await page.locator('article.document').innerText(),/R\$ 26,00/);
  await page.emulateMedia({media:'print'});
  assert.equal(await page.locator('article.document').isVisible(),false);
  assert.equal(await page.locator('.thermal-document').isVisible(),true);
  await page.waitForFunction(()=>[...document.querySelectorAll('.thermal-document img')].every(i=>i.naturalWidth===576));
  assert.equal(await page.locator('.controls').isVisible(),false);
  await page.pdf({path:'/tmp/atrio-thermal-test.pdf',width:'80mm',height:'180mm',printBackground:true,displayHeaderFooter:false});
  await page.evaluate(()=>document.body.dataset.printMode='text');
  assert.equal(await page.locator('article.document').isVisible(),true);
  assert.equal(await page.locator('.thermal-document').isVisible(),false);
  await page.pdf({path:'/tmp/atrio-thermal-text-test.pdf',width:'80mm',height:'180mm',printBackground:true,displayHeaderFooter:false});
  await page.evaluate(()=>document.body.dataset.printMode='plain');
  assert.equal(await page.locator('article.document').isVisible(),false);
  assert.equal(await page.locator('.thermal-document').isVisible(),false);
  assert.equal(await page.locator('.plain-document').isVisible(),true);
  assert.match(await page.locator('.plain-document').innerText(),/Pao de queijo com cafe/);
  assert.deepEqual(err,[]);
  console.log('OK: actual browser print-media, monochrome logo, 576-dot raster, text fallback, admin login');
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exit(1)});
