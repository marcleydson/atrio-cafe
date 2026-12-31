const $=id=>document.getElementById(id);
const money=n=>(n/100).toLocaleString('pt-BR',{style:'currency',currency:'BRL'});
const safe=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const team=!!window.ATRIO_TEAM, table=window.ATRIO_TABLE;
const table_code=window.ATRIO_TABLE_CODE;
let products=[], cart=[];
async function api(path, method='GET', data){let r=await fetch(path,{method,headers:{'Content-Type':'application/json'},body:data===undefined?undefined:JSON.stringify(data)});let d=await r.json();if(!r.ok)throw Error(d.error||'Erro');return d}
let selectedCategory=null;
function showCategories(categories){
  const nav=$('table-categories');
  if(!nav||!table)return;
  if(!categories.includes(selectedCategory))selectedCategory=null;
  const options=nav.querySelector('.table-category-options');
  const filters=[null,...categories];
  options.replaceChildren(...filters.map((category,index)=>{
    const button=document.createElement('button');
    button.type='button';
    button.textContent=category??'Todas';
    button.onclick=()=>{
      const currentTop=nav.getBoundingClientRect().top;
      selectedCategory=category;
      applyCategory();
      if(currentTop<=0)$('table-menu').scrollIntoView({block:'start'});
    };
    button.value=String(index);
    return button;
  }));
  function applyCategory(){
    for(const button of options.children){
      button.setAttribute('aria-pressed',String(filters[Number(button.value)]===selectedCategory));
    }
    for(const section of $('menu').children){
      section.hidden=selectedCategory!==null&&categories[Number(section.dataset.categoryIndex)]!==selectedCategory;
    }
  }
  nav.hidden=categories.length<2;
  applyCategory();
}
async function load(){products=await api(team?'/api/team/products':'/api/products');const categories=[...new Set(products.map(p=>p.category))];$('menu').innerHTML=categories.map((cat,index)=>'<section class="card" data-category-index="'+index+'"><h2>'+safe(cat)+'</h2>'+products.filter(p=>p.category===cat).map(p=>`<article class="menuitem" data-product="${p.id}"><div class="item">${p.image?`<img class="food" src="${safe(p.image)}" alt="">`:''}<div class="details"><strong>${safe(p.name)} ${p.flavor?'— '+safe(p.flavor):''}</strong><small>${safe(p.description)}</small><small>${safe(p.volume)}</small><small>${p.ingredients?'Ingredientes: '+safe(p.ingredients):''}</small><small>${p.allergens?'Alérgenos: '+safe(p.allergens):''}</small><strong>${money(p.price)}</strong></div></div>${p.options.length?`<details><summary>Personalizar</summary>${p.options.map((o,i)=>`<label class="check"><input type="${o.group==='leite'?'radio':'checkbox'}" name="opt-${p.id}-${o.group}" data-option="${i}"> ${safe(o.name)} (+${money(o.price)})</label>`).join('')}<button data-reset="${p.id}">Limpar opções</button></details>`:''}<button data-add="${p.id}">+ Adicionar</button><span class="muted" data-count="${p.id}"></span></article>`).join('')+'</section>').join('');showCategories(categories);render()}
function render(){let sum=cart.reduce((a,i)=>a+i.qty*i.price,0),count=cart.reduce((a,i)=>a+i.qty,0);$('total').textContent=money(sum);$('count').textContent=count+' itens';$('sticky').textContent='Ver pedido · '+count+' itens · '+money(sum);$('cart').innerHTML=cart.length?cart.map((i,n)=>`<div class="cartrow"><div>${safe(i.name)}<br><small>${safe(i.options.join(', '))} · ${money(i.price)}</small></div><div class="qty"><button data-minus="${n}">−</button>${i.qty}<button data-plus="${n}">+</button></div></div>`).join(''):'Nenhum item.';document.querySelectorAll('[data-count]').forEach(e=>e.textContent=' '+cart.filter(i=>i.id==e.dataset.count).reduce((a,i)=>a+i.qty,0)+' no pedido')}
document.addEventListener('click',async e=>{let b=e.target.closest('button');if(!b)return;try{
if(b.dataset.add){let p=products.find(x=>x.id==b.dataset.add),chosen=[...b.closest('article').querySelectorAll('[data-option]:checked')].map(x=>p.options[x.dataset.option]),options=chosen.map(x=>x.name);let i=cart.find(x=>x.id===p.id&&JSON.stringify(x.options)===JSON.stringify(options));if(i)i.qty=Math.min(20,i.qty+1);else cart.push({id:p.id,name:p.name,qty:1,price:p.price+chosen.reduce((a,x)=>a+x.price,0),options});render()}
if(b.dataset.reset) b.closest('article').querySelectorAll('[data-option]').forEach(x=>x.checked=false);
if(b.dataset.plus!==undefined){let i=cart[+b.dataset.plus];i.qty=Math.min(20,i.qty+1);render()}
if(b.dataset.minus!==undefined){let i=cart[+b.dataset.minus];if(--i.qty===0)cart.splice(+b.dataset.minus,1);render()}
if(b.dataset.alert){
  const kind=b.dataset.alert;
  const quote=kind==='Tatuagem'||kind==='Piercing';
  const status=$(quote?'quotemsg':'alertmsg');
  status.textContent='';
  b.disabled=true;
  try{
    await api('/api/alerts','POST',{table,table_code,...destination(),name:$('customer').value,kind,message:quote?$('idea').value:''});
    status.textContent='Solicitação enviada ao balcão.';
    if(quote)$('idea').value='';
  }catch(err){status.textContent=err.message}
  finally{b.disabled=false}
}
}catch(err){alert(err.message)}});
$('sticky').onclick=()=>$('cart').scrollIntoView({behavior:'smooth'});
const orderStatuses = new Map();
const trackingStorage = 'atrio-tracking-' + table;
let tokens = [];
if(table===8){
  $('location').onchange=()=>{ $('bedLabel').hidden=$('location').value!=='Maca' };
}
function destination(){
  if(table!==8)return {};
  return {location:$('location').value,bed:$('bed').value,previous:tokens[tokens.length-1]};
}
const pendingTracking = new Set();

$('send').onclick = async () => {
  const button = $('send');
  const message = $('message');
  button.disabled = true;
  message.textContent = '';
  try {
    const items = cart.map(({id,qty,options}) => ({id,qty,options}));
    const order = await api(team ? '/api/team/consume' : '/api/orders', 'POST',
      team ? {items} : {table,table_code,...destination(),name:$('customer').value,note:$('note').value,items});
    cart = [];
    render();
    if (team) {
      message.textContent = 'Consumo registrado.';
      await statement();
    } else {
      message.textContent = 'Pedido #' + order.order_id + ' recebido!';
      tokens.push(order.tracking);
      orderStatuses.set(order.tracking, {id:order.order_id,status:'Novo'});
      showTracking();
      const tracking = $('tracking');
      tracking.focus({preventScroll:true});
      tracking.scrollIntoView({block:'start'});
      try { localStorage.setItem(trackingStorage, JSON.stringify(tokens)); } catch {}
      track();
    }
    await load();
  } catch (error) {
    if (!message.textContent) message.textContent = error.message;
  } finally {
    button.disabled = false;
  }
};

function showTracking() {
  const tracking = $('tracking');
  const orders = tokens.slice().reverse().map(token => orderStatuses.get(token)).filter(Boolean)
    .flatMap(o=>[o,...(o.additions||[]).map(child=>({...child,panel:true}))]).sort((a,b)=>b.id-a.id);
  tracking.hidden = !orders.length;
  const statusList = $('tracking-status');
  const content = orders.map((order,index) => {
    const status = order.status === 'Novo' ? 'Recebido · aguardando preparo' : order.status;
    const title=index===0?'Último pedido':'Pedido anterior';
    const items=(order.items||[]).map(i=>`<li><span>${i.qty} × ${safe(i.product_name)}
      ${i.customization?`<small>${safe(i.customization)}</small>`:''}</span>
      <span>${money(i.qty*i.unit_price-(i.line_discount||0))}</span></li>`).join('');
    return `<article class="tracked"><strong>${title} · #${safe(order.id)}</strong>
      <p>${order.panel?'Incluído pelo balcão · ':''}${safe(status)}</p><ul>${items}</ul>
      ${order.items?`<b>Subtotal · ${money(order.total)}</b>`:'Consultando itens…'}</article>`;
  }).join('') + (orders.length>1 && orders.every(o=>o.items)
      ? `<p><strong>Total dos meus pedidos · ${money(orders.reduce((v,o)=>v+o.total,0))}</strong></p>` : '');
  if (statusList.innerHTML !== content) statusList.innerHTML = content;
}

async function refreshOrderStatus(token) {
  if (pendingTracking.has(token)) return;
  pendingTracking.add(token);
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 5000);
  try {
    const response = await fetch('/api/tracking/' + encodeURIComponent(token), {
      cache:'no-store', signal:controller.signal
    });
    if (!response.ok && response.status!==404) return;
    const data=await response.json();
    if(response.status===404 || data.paid){
      tokens=tokens.filter(t=>t!==token);
      orderStatuses.delete(token);
      try { localStorage.setItem(trackingStorage,JSON.stringify(tokens)); } catch {}
    }else{
      orderStatuses.set(token,data);
    }
    showTracking();
  } catch {
    // Keep the last visible status until the next successful check.
  } finally {
    clearTimeout(timeout);
    pendingTracking.delete(token);
  }
}

function track() {
  if (document.visibilityState !== 'visible') return;
  for (const token of tokens) refreshOrderStatus(token);
}

async function statement(){let s=await api('/api/team/statement');$('statement').innerHTML=`<h2>Meu extrato</h2><p>Acerto: sexta-feira, ${safe(s.next_friday)}</p><p>Consumo: ${money(s.total)} · Pago: ${money(s.received)}</p><h3>Saldo: ${money(s.balance)}</h3>`+s.entries.map(i=>`<p>${safe(i.created_at.slice(0,10))} · ${i.qty} × ${safe(i.name)} — ${money(i.qty*i.unit_price)}</p>`).join('')+s.payments.map(p=>`<p>Pagamento · ${safe(p.method)} · ${money(p.amount)}</p>`).join('')}
if(team){api('/api/members').then(ms=>$('member').innerHTML=ms.map(m=>`<option value="${m.id}">${safe(m.name)}</option>`).join(''));
$('teamEnter').onclick=async()=>{try{await api('/api/team/login','POST',{id:+$('member').value,pin:$('pin').value});$('pin').value='';await load();await statement();$('teamlogin').hidden=true;$('teamcontent').hidden=false}catch(e){$('loginmsg').textContent=e.message}};
$('exit').onclick=async()=>{await api('/api/logout','POST',{});location.reload()};
}else{$('tablelabel').textContent=table===8?'Átrio no Estúdio':table?'Mesa '+table:'Cardápio demonstrativo — escaneie o QR da mesa para pedir.';try{const saved=JSON.parse(localStorage.getItem(trackingStorage)||'[]');if(Array.isArray(saved))tokens=saved.filter(token=>typeof token==='string')}catch{};load().catch(e=>$('menu').textContent=e.message);track();setInterval(track,3000);document.addEventListener('visibilitychange',track);window.addEventListener('pageshow',track);window.addEventListener('focus',track)}
