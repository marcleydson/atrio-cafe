const assert=require('node:assert/strict');
const {chromium}=require('playwright');
assert.equal(process.env.ATRIO_SYNTHETIC_ONLY,'1');
(async()=>{
  const browser=await chromium.launch({...(process.env.CHROMIUM_PATH?{executablePath:process.env.CHROMIUM_PATH}:{}),args:['--no-sandbox'],headless:true});
  try{
    const page=await browser.newPage({viewport:{width:390,height:844}});
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    await page.goto('http://127.0.0.1:8769/painel');
    await page.locator('#password').fill('SyntheticEmail123');
    await page.locator('#enter').click();
    await page.locator('#dashboard').waitFor({state:'visible'});
    await page.locator('[data-view="settings"]').click();
    await page.locator('#receiptContacts').click();
    await page.locator('#receiptContactDialog').waitFor({state:'visible'});
    await page.locator('#receiptContactName').fill('Cliente de teste');
    await page.locator('#receiptContactEmail').fill('sintetico@example.invalid');
    await page.locator('#receiptContactPreference').selectOption('email');
    await page.locator('#receiptContactConsent').check();
    await page.locator('#receiptContactForm button').click();
    await page.waitForFunction(()=>document.querySelector('#receiptContactError').textContent==='Cadastro salvo.');
    await page.locator('#receiptContactDialog form[method="dialog"] button').click();
    await page.locator('[data-view="overview"]').click();
    await page.locator('#floor [data-new-table="1"]').click();
    await page.locator('#addition').waitFor({state:'visible'});
    await page.locator('#addContact').selectOption('1');
    assert.equal(await page.locator('#addName').inputValue(),'Cliente de teste');
    await page.locator('#addSearch').fill('Cappuccino');
    await page.locator('#addProduct').selectOption('4');
    await page.locator('#addStage').selectOption('served');
    await page.locator('#addConfirm').click();
    await page.locator('#addition').waitFor({state:'hidden'});
    await page.locator('#accounts [data-email-tab]').click();
    await page.locator('#receiptAccountDialog').waitFor({state:'visible'});
    assert.match(await page.locator('#receiptAccountBody').innerText(),/sintetico@example\.invalid/);
    if(process.env.ATRIO_SYNTHETIC_ENABLED==='1'){
      page.once('dialog',d=>d.accept());
      await page.locator('#receiptSend').click();
      await page.waitForFunction(()=>document.querySelector('#receiptAccountError').textContent.includes('Solicitação registrada'));
      assert.match(await page.locator('#receiptAccountBody').innerText(),/Na fila/);
    }else{
      assert.match(await page.locator('#receiptAccountBody').innerText(),/Gmail ainda não habilitado/);
      assert.equal(await page.locator('#receiptSend').count(),0);
    }
    await page.locator('#receiptAccountDialog form[method="dialog"] button').click();
    await page.locator('#accounts [data-add-tab]').click();
    assert.equal(await page.locator('#addContactField').isVisible(),false);
    await page.locator('#addParent').selectOption('new');
    await page.locator('#addName').fill('Outra pessoa');
    await page.locator('#addSearch').fill('Americano');
    await page.locator('#addProduct').selectOption('3');
    await page.locator('#addStage').selectOption('served');
    await page.locator('#addConfirm').click();
    await page.locator('#addition').waitFor({state:'hidden'});
    await page.locator('#accounts [data-email-customer="Outra pessoa"]').click();
    await page.locator('#receiptAccountDialog').waitFor({state:'visible'});
    assert.match(await page.locator('#receiptAccountBody').innerText(),/Confirme que todos os itens acima/);
    assert.doesNotMatch(await page.locator('#receiptAccountBody').innerText(),/Cappuccino/);
    assert.deepEqual(errors,[]);
    console.log('OK: cadastro, vínculo por ID, conta individual, '+(process.env.ATRIO_SYNTHETIC_ENABLED==='1'?'fila simulada':'Gmail desativado')+', outro cliente separado, mobile sem erros.');
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exit(1)});
