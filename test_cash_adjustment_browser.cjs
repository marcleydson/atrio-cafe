// Synthetic disposable server only; see test_cash_adjustments.py for API tests.
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
assert.equal(process.env.ATRIO_SYNTHETIC_ONLY,'1');
(async()=>{
 const browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH||undefined,args:['--no-sandbox'],headless:true});
 try{
  const page=await browser.newPage({viewport:{width:390,height:844}});
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  page.on('dialog',dialog=>dialog.accept());
  await page.goto('http://127.0.0.1:8767/painel');
  await page.locator('#password').fill('SyntheticBrowser123');
  await page.locator('#enter').click();
  await page.locator('#dashboard').waitFor({state:'visible'});
  // Seed solely through the localhost APIs. No production endpoint is used.
  const seeded=await page.evaluate(async()=>{
   const state=await api('/api/admin/state');
   const ps=state.products.slice(0,2);
   for(const [i,p] of ps.entries()){
     await api('/api/admin/products/'+p.id,'PATCH',{...p,name:'Item de teste '+i,price:i?1700:1600,stock:10,options:[]});
   }
   await api('/api/orders','POST',{table:1,name:'Teste de interface',items:[{id:ps[0].id,qty:2},{id:ps[1].id,qty:1}]});
   const tab=(await api('/api/admin/state')).tabs[0];
   await api('/api/admin/tabs/'+tab.id+'/close','POST',{payments:[{method:'Pix',amount:3200}],customer:'Teste de interface'});
   await api('/api/admin/tabs/'+tab.id+'/close','POST',{payments:[{method:'Dinheiro',amount:1700}]});
   return tab.id;
  });
  await page.locator('[data-view="cashier"]').click();
  await page.locator('#closedtabs').click();
  await page.locator('#closedout [data-adjust-tab="'+seeded+'"]').click();
  const modal=page.locator('dialog[aria-labelledby="adjust-heading"]');
  await modal.waitFor({state:'visible'});
  const item=modal.locator('[data-adjust-item]').first();
  await item.locator('[name="qty"]').fill('1');
  await item.locator('[name="discount"]').fill('1,00');
  await item.locator('[name="stock"]').selectOption('return');
  await modal.locator('[data-void]').last().check();
  await modal.locator('[name="confirm_void"]').check();
  await modal.locator('[name="reason"]').fill('Dados sintéticos, não houve recebimento de 17 reais.');
  assert.match(await modal.locator('[data-adjust-summary]').innerText(),/R\$\s*32,00/);
  await modal.locator('[type="submit"]').click();
  await modal.waitFor({state:'hidden'});
  const d=await page.evaluate(tid=>api('/api/admin/tabs/'+tid+'/adjust'),seeded);
  assert.equal(d.total,3200);assert.equal(d.received,3200);assert.ok(d.payments[1].voided_at);
  assert.deepEqual(errors,[]);
  console.log('OK: browser cashier closed-history correction, quantity, rebate, explicit stock and erroneous receipt void');
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exit(1)});
