// Runs actual persistence/recovery functions from mesa.js in a minimal VM.
// Does not replace the real mobile browser test.
const fs=require('node:fs'), vm=require('node:vm'), assert=require('node:assert/strict');
const source=fs.readFileSync('static/mesa.js','utf8');
const logic=source.slice(source.indexOf('function persistBasket(){'),source.indexOf('function basket(){'));
assert(logic.includes('async function restoreBasket()'));
const key='a'.repeat(32),item={id:1,name:'Café',qty:2,price:600,options:[]};
async function scenario(saved,recovery){
 const values=new Map([['basket',JSON.stringify(saved)]]);
 const notice={textContent:''};
 const env={restored:false,cart:[],requestKey:null,cartStorage:'basket',table:1,table_code:'synthetic',
  tokens:[],records:new Map(),product:id=>id===1?{id:1,name:'Café',price:700,options:[]}:null,
  title:p=>p.name,$:()=>notice,sessionStorage:{getItem:k=>values.get(k),setItem:(k,v)=>values.set(k,v),removeItem:k=>values.delete(k)},
  api:async(path,data)=>{assert.equal(path,'/api/orders/recover');assert.equal(data.request_key,key);if(recovery)return {order_id:1,tracking:'synthetic-tracking'};throw Object.assign(new Error('not found'),{status:404})},
  save:()=>{},navigate:()=>{},track:()=>{},basket:()=>vm.runInContext('persistBasket()',ctx)};
 const ctx=vm.createContext(env);
 vm.runInContext(logic,ctx);
 await vm.runInContext('restoreBasket()',ctx);
 return {env,values,notice};
}
(async()=>{
 let a=await scenario({at:Date.now(),items:[item,{...item,id:2}],key:null},false);
 assert.equal(a.env.cart.length,1);assert.equal(a.env.cart[0].price,700);assert.match(a.notice.textContent,/atualizado/);
 assert.equal(JSON.parse(a.values.get('basket')).items[0].qty,2);
 a=await scenario({at:Date.now(),items:[item],key},true);
 assert.equal(a.env.cart.length,0);assert.equal(a.env.tokens[0],'synthetic-tracking');assert.equal(a.env.requestKey,null);assert.equal(a.values.has('basket'),false);
 a=await scenario({at:Date.now(),items:[item],key},false);
 assert.equal(a.env.requestKey,key);assert.equal(a.env.cart.length,1);assert.equal(JSON.parse(a.values.get('basket')).key,key);
 a=await scenario({at:Date.now()-7_200_001,items:[item],key:null},false);
 assert.equal(a.env.cart.length,0);assert.equal(a.values.has('basket'),false);
 console.log('OK: restore/reprice, unavailable item, expiry, lost-response recovery and pending key');
})().catch(e=>{console.error(e);process.exit(1)});
