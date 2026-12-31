// Disposable localhost only; exercise the real panel UI.
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
assert.equal(process.env.ATRIO_SYNTHETIC_ONLY,'1');
(async()=>{
  const browser=await chromium.launch({...(process.env.CHROMIUM_PATH?{executablePath:process.env.CHROMIUM_PATH}:{}),args:['--no-sandbox'],headless:true});
  try{
    const page=await browser.newPage({viewport:{width:390,height:844}});
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    await page.goto('http://127.0.0.1:8767/painel');
    await page.locator('#password').fill('SyntheticManual123');
    await page.locator('#enter').click();
    await page.locator('#dashboard').waitFor({state:'visible'});
    await page.locator('#floor [data-new-table="1"]').click();
    await page.locator('#addition').waitFor({state:'visible'});
    await page.locator('#addName').fill('Cliente fictício');
    await page.locator('#addSearch').fill('Cappuccino');
    await page.locator('#addProduct').selectOption('4');
    await page.locator('#addStage').selectOption('served');
    await page.locator('#addConfirm').click();
    await page.locator('#addition').waitFor({state:'hidden'});
    await page.waitForFunction(()=>document.querySelector('#accounts').textContent.includes('Cliente fictício'));
    assert.match(await page.locator('#accounts').innerText(),/R\$\s*12,00/);
    await page.locator('[data-view="overview"]').click();
    await page.locator('#floor [data-table]').first().click();
    assert.equal(await page.locator('#title').innerText(),'Caixa');
    assert.equal(await page.locator('#accounts details').first().evaluate(e=>e.open),true);
    await page.locator('#accounts [data-add-tab]').click();
    await page.locator('#addSearch').fill('Espresso');
    await page.locator('#addProduct').selectOption('1');
    await page.locator('#addConfirm').click();
    await page.locator('#addition').waitFor({state:'hidden'});
    await page.waitForFunction(()=>document.querySelector('#accounts').textContent.includes('Espresso'));
    assert.match(await page.locator('#accounts').innerText(),/R\$\s*18,00/);
    // New named customer in the same comanda.
    await page.locator('#accounts [data-add-tab]').click();
    await page.locator('#addParent').selectOption('new');
    await page.locator('#addName').fill('Outra pessoa');
    await page.locator('#addSearch').fill('Americano');
    await page.locator('#addProduct').selectOption('3');
    await page.locator('#addConfirm').click();
    await page.locator('#addition').waitFor({state:'hidden'});
    await page.waitForFunction(()=>document.querySelector('#accounts').textContent.includes('Outra pessoa'));
    // Quick global button opens studio without a QR scan.
    await page.locator('[data-quick-order]').click();
    await page.locator('#quickPlaces [data-new-table="8"]').click();
    await page.locator('#addition').waitFor({state:'visible'});
    await page.locator('#addName').fill('Estúdio fictício');
    await page.locator('#addStudioLocation').selectOption('Maca');
    await page.locator('#addBed').fill('2');
    await page.locator('#addSearch').fill('Cappuccino');
    await page.locator('#addProduct').selectOption('4');
    await page.locator('#addStage').selectOption('served');
    await page.locator('#addConfirm').click();
    await page.locator('#addition').waitFor({state:'hidden'});
    await page.waitForFunction(()=>document.querySelector('#accounts').textContent.includes('Estúdio fictício'));
    await page.locator('[data-view="overview"]').click();
    assert.match(await page.locator('#floor').innerText(),/Maca 2/);
    assert.match(await page.locator('#floor').innerText(),/Estúdio fictício/);
    // Render an older open tab without hiding it or changing the financial records.
    await page.route('**/api/admin/state*',async route=>{
      const response=await route.fetch(), data=await response.json();
      const tab=data.tabs?.find(t=>t.table_no===1);
      if(tab)tab.opened_at='2025-01-01T12:00:00-03:00';
      await route.fulfill({response,json:data});
    });
    await page.waitForFunction(()=>document.querySelector('#floor').textContent.includes('dia anterior'));
    await page.locator('#floor [data-table]').first().click();
    assert.match(await page.locator('#accounts').innerText(),/Aberta em 01\/01\/2025/);
    assert.deepEqual(errors,[]);
    console.log('OK: panel mobile viewport, vacant table, active table, added item, new customer, manual studio tab, no browser errors');
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exit(1)});
