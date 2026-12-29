// Disposable local app only: preserve cart across reload and recover a lost response.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
assert.equal(process.env.ATRIO_SYNTHETIC_ONLY,'1','Execute only against the disposable local test app');
(async()=>{
 const browser=await chromium.launch({...(process.env.CHROMIUM_PATH?{executablePath:process.env.CHROMIUM_PATH}:{}),args:['--no-sandbox'],headless:true});
 try{
  const page=await browser.newPage({viewport:{width:390,height:844},isMobile:true,hasTouch:true});
  const exceptions=[];
  page.on('pageerror',e=>exceptions.push(e.message));
  await page.goto('http://127.0.0.1:8765/mesa/1');
  await page.locator('button[data-go="catalog"]').first().click();
  if(process.env.ATRIO_IMAGE_FIXTURE==='1'){
    await page.locator('#menu img').first().waitFor({state:'visible'});
    await page.waitForFunction(()=>[...document.querySelectorAll('#menu img')].some(i=>i.naturalWidth>0&&i.src.endsWith('/thumb')));
  }
  await page.locator('#menu button[data-open]').first().click();
  if(process.env.ATRIO_IMAGE_FIXTURE==='1'){
    await page.waitForFunction(()=>document.querySelector('#productPhoto img')?.naturalWidth>0);
    assert.match(await page.locator('#productPhoto img').getAttribute('src'),/\/full$/);
    await page.locator('#productPhoto').click();
    await page.locator('#viewer').waitFor({state:'visible'});
    await page.locator('#photoNext').click();
    assert.match(await page.locator('#largePhoto').getAttribute('src'),/\/full$/);
    await page.locator('#closeViewer').click();
  }
  await page.locator('#add').click();
  await page.locator('#badge').waitFor({state:'visible'});
  assert.equal(await page.locator('#badge').innerText(),'1');
  await page.reload();
  await page.locator('#badge').waitFor({state:'visible'});
  assert.equal(await page.locator('#badge').innerText(),'1');
  await page.locator('button[data-go="basket"]').last().click();
  await page.locator('#customer').fill('Cliente fictício');
  let sent=false;
  await page.route('**/api/orders',async route=>{
    if(route.request().method()==='POST'){
      const result=await route.fetch();
      assert.equal(result.status(),201);
      sent=true;
      await route.abort('failed');
    }else await route.continue();
  });
  await page.locator('#send').click();
  await page.waitForFunction(()=>document.querySelector('#message').textContent.length>0);
  assert(sent);
  await page.unroute('**/api/orders');
  await page.reload();
  await page.locator('#tracking-status .tracked').waitFor({state:'visible'});
  assert.equal(await page.locator('#tracking-status .tracked').count(),1);
  assert.equal(await page.locator('#badge').isVisible(),false);
  assert.deepEqual(exceptions,[]);
  const panel=await browser.newPage();
  await panel.goto('http://127.0.0.1:8765/painel');
  await panel.locator('#password').fill('SyntheticOnly123');
  await panel.locator('#enter').click();
  await panel.locator('#dashboard').waitFor({state:'visible'});
  assert.equal(await panel.locator('#title').innerText(),'Visão geral');
  console.log('OK: mobile cart reload, lost-response recovery, single order, images and admin login');
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exit(1)});
