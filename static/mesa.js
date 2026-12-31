'use strict';
const $=id=>document.getElementById(id);
const money=n=>(n/100).toLocaleString('pt-BR',{style:'currency',currency:'BRL'});
const safe=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const table=window.ATRIO_TABLE, table_code=window.ATRIO_TABLE_CODE;
const storage='atrio-tracking-'+table;
const cartStorage='atrio-cart-v1-'+table;
let restored=false, requestKey=null;
const normalize=s=>s.normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
let products=[],cart=[],orders=[],tokens=[],category='',page='home',current,quantity,busy=false;
const records=new Map(),pending=new Set();
async function api(path,data){
  if(window.demoApi)return window.demoApi(path,data);
  const r=await fetch(path,{cache:path==='/api/products'?'no-cache':'no-store',signal:AbortSignal.timeout(15000),
    ...(data?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)}:{})});
  if(!r.ok){
    const body=await r.json().catch(()=>({}));
    throw Object.assign(Error(body.error||'Não foi possível concluir.'),{status:r.status});
  }
  return r.json();
}
function navigate(id){
  page=id;
  document.querySelectorAll('[data-page]').forEach(el=>el.hidden=el.id!==id);
  document.querySelectorAll('footer nav button').forEach(b=>{
    if(b.dataset.go===id)b.setAttribute('aria-current','page');
    else b.removeAttribute('aria-current');
  });
  $('identity').hidden=!(table&&(id==='help'||(id==='basket'&&cart.length)));
  $('sendbox').hidden=!(table&&id==='basket'&&cart.length);
  $('service').hidden=id!=='help';
  document.querySelectorAll('[data-alert]').forEach(b=>b.disabled=!table);
  window.scrollTo(0,0);
}
const title=p=>[p.name,p.flavor].filter(Boolean).join(' · ');
const product=id=>products.find(p=>p.id===Number(id));
function artwork(p){
  if(p.image)return `<img src="${safe(p.image)}" alt="" loading="lazy">`;
  if(p.retail)return '<svg aria-hidden="true" viewBox="0 0 100 100" stroke="#edbf72" stroke-width="2" fill="none"><rect x="18" y="22" width="64" height="56" rx="3"/><circle cx="60" cy="39" r="6"/><path d="M18 67 39 46 64 72M56 64 70 51 82 63"/></svg>';
  const food=/pao|quiche|bolo|salgado|torta|torrada|misto|sanduiche|queijo/.test(normalize(p.name));
  const drawing=food
    ?'M29 62Q41 25 79 29Q114 29 126 62L115 66Q79 54 42 66ZM43 41Q55 42 59 55M66 32Q76 39 77 51M89 31Q101 39 101 53M32 73Q79 78 124 73'
    :'M44 39H109Q109 75 77 75Q44 75 44 39ZM109 43C135 34 131 62 102 61M33 77Q77 91 122 77M62 31C74 20 52 22 64 11M79 31C91 20 69 22 81 11M96 31C108 20 86 22 98 11';
  return `<svg aria-hidden="true" viewBox="0 0 160 104" style="object-fit:contain"><path d="${drawing}" stroke="#e8b978" stroke-width="1.35" stroke-linecap="round" fill="none"/></svg>`;
}
// Draw once per page visit, never again on status polling or name changes.
const visitRanks=new Map();
function rotate(list){
  for(const p of list)if(!visitRanks.has(p.id))visitRanks.set(p.id,Math.random());
  return [...list].sort((a,b)=>visitRanks.get(a.id)-visitRanks.get(b.id));
}
function showcase(list,recent){
  const cafe=list.filter(p=>!p.retail||p.featured||p.house);
  if(cafe.length)list=cafe;
  const preferred=list.filter(p=>!p.house);
  const pool=preferred.length?preferred:list;
  const hero=list.find(p=>p.featured)||pool.find(p=>p.id===recent?.product_id)||
    pool.find(p=>p.image&&/cafe|cappuccino/.test(normalize(p.name)))||pool.find(p=>p.image)||pool[0];
  const other=list.filter(p=>p!==hero);
  let pair=[...other.filter(p=>p.house===2),...rotate(other.filter(p=>p.house===1))].slice(0,2);
  if(!pair.length){
    other.sort((a,b)=>Number(!!b.image)-Number(!!a.image));
    pair=[other[0],other.find(p=>p.category!==other[0]?.category)||other[1]].filter(Boolean);
  }
  return {hero,pair};
}
function suggest(){
  const pick=cart.length&&rotate(products.filter(p=>p.pairing&&!cart.some(i=>i.id===p.id)))[0];
  $('pairing').hidden=!pick;
  $('pairing').innerHTML=pick?`<h2>Para acompanhar</h2><button class="line" data-open="${pick.id}">
    <span class="art">${artwork(pick)}</span><span>${safe(title(pick))}<br><b>${money(pick.price)}</b></span><i>+</i></button>`:'';
}
function home(){
  if(!products.length){$('houseTitle').hidden=true;$('feature').textContent='Nenhum produto disponível agora.';$('highlights').replaceChildren();return}
  const recent=orders.filter(o=>o.status!=='Cancelado').flatMap(o=>o.items||[]).find(i=>product(i.product_id));
  const {hero,pair}=showcase(products,recent);
  const last=recent?.product_id===hero.id?recent:null;
  $('houseTitle').hidden=!pair.length;
  $('highlights').style.gridTemplateColumns=pair.length===1?'1fr':'';
  const name=$('customer').value.trim().split(' ')[0].slice(0,18);
  $('feature').innerHTML=`<div class="hero">${artwork(hero)}
    <span>${name?'Olá, '+safe(name)+'!':'Seu momento, seu café.'}</span>
    <strong>${safe(title(hero))}</strong>
    <button class="gold" data-open="${hero.id}" ${last?'data-repeat="last"':''}>${last?'Pedir novamente':'Ver produto · '+money(hero.price)}</button></div>`;
  $('highlights').innerHTML=pair.map(p=>`<button class="tile" data-open="${p.id}"><span class="art">${artwork(p)}</span><strong>${safe(p.name)}</strong><small>${money(p.price)}</small></button>`).join('');
  $('feature').lastItem=last;
}
function filter(){
  const q=normalize($('search').value.trim());
  const results=products.filter(p=>(!category||category===p.category)&&normalize(title(p)+' '+p.category+' '+p.description).includes(q));
  $('menu').innerHTML=[...new Set(results.map(p=>p.category))].map(c=>`<h2>${safe(c)}</h2>`+
    results.filter(p=>p.category===c).map(p=>`<button class="line" data-open="${p.id}">
      <span class="art">${artwork(p)}</span><span>${safe(title(p))}<small>${safe(p.volume)}</small><b>${money(p.price)}</b></span><i>+</i></button>`).join('')).join('')||'<p>Nenhum item encontrado.</p>';
}
async function load(){
  products=await api('/api/products');
  await restoreBasket();
  const shop=products.find(p=>p.retail);
  $('studioShop').hidden=!shop;
  if(shop){
    $('studioShop').textContent=shop.category+' · Ver peças →';
    $('studioShop').dataset.group=shop.category;
  }
  const groups=['',...new Set(products.map(p=>p.category))];
  if(!groups.includes(category))category='';
  $('categories').innerHTML=groups.map(c=>`<button data-group="${safe(c)}" aria-pressed="${category===c}">${safe(c||'Todos')}</button>`).join('');
  filter();home();suggest();showOrders();$('error').hidden=true;
}
function selection(){
  const choices=[...$('detail').querySelectorAll('[data-option]:checked')].map(el=>current.options[+el.dataset.option]);
  return {id:current.id,qty:quantity,name:title(current),price:current.price+choices.reduce((s,x)=>s+x.price,0),options:choices.map(x=>x.name)};
}
function preview(){
  $('quantity').textContent=quantity;
  $('less').disabled=quantity===1;$('more').disabled=quantity===20;
  $('add').textContent='Adicionar · '+money(quantity*selection().price);
}
function openProduct(p,previous){
  if(!p)return;
  current=p;quantity=1;
  const chosen=previous?.customization||'';
  const matches=p.options.filter(o=>chosen.split(', ').includes(o.name));
  const same=matches.map(o=>o.name).join(', ')===chosen;
  $('expand').hidden=!p.image;
  const photo=p.image
    ?`<button type="button" id="productPhoto" aria-label="Ampliar foto de ${safe(title(p))}" aria-haspopup="dialog"><img src="${safe(p.image_full||p.image)}" alt="${safe(title(p))}"></button>`
    :`<div class="art">${artwork(p)}</div>`;
  $('detail').innerHTML=`${photo}<div id="strip" style="display:flex;gap:4px;justify-content:center;margin-top:6px"></div><h2 id="productName">${safe(title(p))}</h2>
    ${p.retail?'<small>Peça do estúdio · Retirada no balcão</small>':''}
    <p>${safe(p.description)}</p><small>${safe(p.volume)}</small>
    ${p.ingredients?'<p>Ingredientes · '+safe(p.ingredients)+'</p>':''}
    ${p.allergens?'<p>Alérgenos · '+safe(p.allergens)+'</p>':''}
    ${previous?'<p class="tag">Confira a quantidade e as opções antes de adicionar.</p>':''}
    ${!same?'<p>As opções mudaram. Escolha novamente.</p>':''}
    ${p.options.map((o,i)=>`<label><input type="${o.group==='leite'?'radio':'checkbox'}" name="choice-${safe(o.group)}" data-option="${i}" ${same&&matches.includes(o)?'checked':''}>${safe(o.name)} · +${money(o.price)}</label>`).join('')}
    ${p.options.length?'<button type="button" id="reset" class="link">Limpar opções</button>':''}`;
  if(p.image)initGallery(p);
  preview();$('product').showModal();$('product').scrollTop=0;
}
function persistBasket(){
  if(!restored)return;
  try{
    if(cart.length||requestKey)sessionStorage.setItem(cartStorage,JSON.stringify({at:Date.now(),items:cart,key:requestKey}));
    else sessionStorage.removeItem(cartStorage);
  }catch{}
}
async function restoreBasket(){
  if(restored)return;
  restored=true;
  try{
    const data=JSON.parse(sessionStorage.getItem(cartStorage)||'null');
    if(!data||!Array.isArray(data.items)||Date.now()-data.at>7200000){sessionStorage.removeItem(cartStorage);return;}
    let changed=false;
    cart=data.items.flatMap(i=>{
      const p=product(i.id);
      if(!p||!Number.isInteger(i.qty)||i.qty<1||i.qty>20||!Array.isArray(i.options)){changed=true;return []}
      const options=i.options.filter(n=>p.options.some(o=>o.name===n));
      if(options.length!==i.options.length){changed=true;return []}
      const price=p.price+p.options.filter(o=>options.includes(o.name)).reduce((s,o)=>s+o.price,0);
      if(price!==i.price)changed=true;
      return [{id:p.id,qty:i.qty,name:title(p),price,options}];
    });
    requestKey=typeof data.key==='string'&&/^[a-f0-9]{32}$/.test(data.key)?data.key:null;
    if(changed){
      // Don't automatically replace an uncertain order's retry key.
      $('cartNotice').textContent=requestKey?'Confira o pedido anterior no balcão antes de reenviar. Produtos ou preços mudaram.':'Seu carrinho foi atualizado. Confira preços e disponibilidade.';
    }
    if(requestKey&&table){
      try{
        const order=await api('/api/orders/recover',{table,table_code,request_key:requestKey});
        if(!tokens.includes(order.tracking))tokens.push(order.tracking);save();
        records.set(order.tracking,{id:order.order_id,status:'Novo'});
        cart=[];requestKey=null;
        $('cartNotice').textContent='O pedido anterior já foi recebido. Consulte Meus pedidos.';
        navigate('orders');track();
      }catch(e){
        if(e.status!==404)$('cartNotice').textContent='Confirme o pedido anterior no balcão antes de reenviar.';
      }
    }
    basket();
  }catch{try{sessionStorage.removeItem(cartStorage)}catch{}}
}
function basket(){
  persistBasket();
  suggest();
  const count=cart.reduce((n,i)=>n+i.qty,0);
  $('badge').hidden=!count;$('badge').textContent=count;
  $('checkout').hidden=!count;
  $('cart').innerHTML=cart.map((i,n)=>`<article class="cartrow"><strong>${safe(i.name)}</strong><small>${safe(i.options.join(', '))}</small>
    <div class="row"><div class="qty"><button data-minus="${n}" aria-label="Diminuir">−</button>${i.qty}<button data-plus="${n}" aria-label="Aumentar" ${i.qty>=20?'disabled':''}>+</button></div>
    <b>${money(i.price*i.qty)}</b></div></article>`).join('')||'<p>Seu carrinho está vazio.</p>';
  $('total').textContent=money(cart.reduce((v,i)=>v+i.qty*i.price,0));
  if(page==="basket"){$("sendbox").hidden=$("identity").hidden=!(table&&count)}
}
function showOrders(){
  orders=tokens.map(t=>records.get(t)).filter(Boolean).flatMap(o=>[o,...(o.additions||[]).map(a=>({...a,panel:true}))]).sort((a,b)=>b.id-a.id);
  $('tracking').hidden=!orders.length;$('empty').hidden=!!tokens.length;
  const ready=orders.length&&tokens.every(t=>records.get(t)?.items);
  const total=orders.reduce((v,o)=>v+(o.total||0),0);
  $('account').textContent=ready?'Meus pedidos · '+money(total):tokens.length?'Atualizando pedidos…':'Minha conta';
  const html=orders.map((o,n)=>`<article class="tracked"><strong>${n?'Pedido anterior':'Último pedido'} · #${o.id}</strong>
    <p>${o.panel?'Incluído pelo balcão · ':''}${o.status==='Novo'?(o.items?.every(i=>i.retail)?'Recebido no balcão':'Recebido · aguardando preparo'):safe(o.status)}</p>
    <ul>${(o.items||[]).map((i,j)=>`<li><span>${i.qty} × ${safe(i.product_name)}<small>${safe(i.customization)}</small>
      ${product(i.product_id)&&o.status!=='Cancelado'?`<button class="link" data-open="${i.product_id}" data-repeat="${o.id}-${j}">Pedir novamente</button>`:''}</span><span>${money(i.qty*i.unit_price-(i.line_discount||0))}</span></li>`).join('')}</ul>
    ${o.items?'<b>Subtotal · '+money(o.total)+'</b>':'Consultando itens…'}</article>`).join('');
  if($('tracking-status').innerHTML!==html){$('tracking-status').innerHTML=html;home()}
}
function save(){try{localStorage.setItem(storage,JSON.stringify(tokens))}catch{}}
const failed=new Set();
async function track(){
  if(document.hidden)return;
  await Promise.all(tokens.map(async token=>{
    if(pending.has(token))return;
    pending.add(token);
    try{
      let data;
      try{data=await api('/api/tracking/'+encodeURIComponent(token))}catch(e){if(e.status!==404)throw e}
      if(!data||data.paid){
        tokens=tokens.filter(t=>t!==token);records.delete(token);save();
      }else records.set(token,data);
      failed.delete(token);
    }catch{failed.add(token)}
    finally{pending.delete(token)}
  }));
  $('trackingNotice').textContent=failed.size?'Sem atualização. Confira com o balcão antes de repetir.':'';
  showOrders();
}
function destination(){
  const name=$('customer').value.trim();
  if(!name)throw Error('Informe seu nome.');
  if(table!==8)return {table,table_code,name};
  if(!$('location').value)throw Error('Escolha seu local no estúdio.');
  return {table,table_code,name,location:$('location').value,bed:$('bed').value,previous:tokens[tokens.length-1]};
}
$('send').onclick=async()=>{
  if(busy||!cart.length||!table)return;
  busy=true;$('send').disabled=true;$('message').textContent='';
  try{
    const data=destination();
    const items=cart.map(({id,qty,options})=>({id,qty,options}));
    if(!requestKey){requestKey=Array.from(crypto.getRandomValues(new Uint8Array(16)),x=>x.toString(16).padStart(2,'0')).join('');persistBasket()}
    const order=await api('/api/orders',{...data,items,note:$('note').value,request_key:requestKey});
    if(!tokens.includes(order.tracking))tokens.push(order.tracking);save();
    requestKey=null;
    $('cartNotice').textContent='';
    records.set(order.tracking,{id:order.order_id,status:'Novo'});
    cart=[];$('note').value='';basket();showOrders();navigate('orders');track();
    load().catch(loadError);
  }catch(e){if(e.status && e.status<500 && e.status!==409){requestKey=null;persistBasket()} $('message').textContent=e.status||!e.name||e.name==='Error'?e.message:'Falha de conexão. Confirme com o balcão antes de reenviar.'}
  finally{busy=false;$('send').disabled=false}
};
$('custom').onsubmit=e=>{
  e.preventDefault();
  if(busy)return;
  const selected=selection();
  const line=cart.find(i=>i.id===selected.id&&i.price===selected.price&&JSON.stringify(i.options)===JSON.stringify(selected.options));
  if(line&&line.qty+quantity>20){alert('Limite de 20 por item.');return}
  if(line)line.qty+=quantity;else cart.push(selected);
  $('product').close();basket();navigate('basket');
};
$('less').onclick=()=>{quantity--;preview()};
$('more').onclick=()=>{quantity++;preview()};
let photoIndex=0,photos=[];
function showPhoto(i){
  photoIndex=(i+photos.length)%photos.length;
  const img=$('productPhoto').querySelector('img');
  img.src=photos[photoIndex];
  img.alt=title(current)+' · Foto '+(photoIndex+1);
  if($('viewer').open){
    $('largePhoto').src=img.src;
    $('largePhoto').alt=img.alt;
  }
  $('photoCount').textContent=(photoIndex+1)+' / '+photos.length;
  $('strip').querySelectorAll('button').forEach((b,n)=>{
    b.style.borderColor=n===photoIndex?'#efbf71':'transparent';
    b.setAttribute('aria-pressed',String(n===photoIndex));
  });
}
function swipePhoto(el){
  let start;
  el.ontouchstart=e=>{start=e.touches.length===1?e.touches[0]:null};
  el.ontouchend=e=>{
    if(!start||photos.length<2||window.visualViewport?.scale>1.05)return;
    const end=e.changedTouches[0],dx=end.clientX-start.clientX;
    if(Math.abs(dx)>45&&Math.abs(dx)>Math.abs(end.clientY-start.clientY)*1.5){
      if(e.cancelable)e.preventDefault();
      showPhoto(photoIndex+(dx<0?1:-1));
    }
    start=null;
  };
}
function initGallery(p){
  photos=[p.image_full||p.image,...(p.gallery||[])];
  photoIndex=0;
  $('productPhoto').onclick=expandPhoto;
  $('photoNav').style.display=photos.length>1?'flex':'none';
  if(photos.length<2)return;
  swipePhoto($('productPhoto'));
  photos.forEach((src,i)=>{
    const btn=document.createElement('button');
    btn.type='button';
    btn.setAttribute('aria-label','Ver foto '+(i+1));
    btn.style.cssText='flex:1;min-width:0;max-width:62px;padding:2px;border:2px solid transparent;border-radius:10px;background:none';
    btn.innerHTML=`<img src="${safe(i===0?p.image:(p.gallery_thumbs?.[i-1]||src))}" loading="lazy" alt="" style="display:block;width:100%;height:44px;object-fit:cover;border-radius:6px">`;
    btn.onclick=()=>showPhoto(i);
    $('strip').append(btn);
  });
  showPhoto(0);
}
swipePhoto($('largePhoto'));
$('photoBack').onclick=()=>showPhoto(photoIndex-1);
$('photoNext').onclick=()=>showPhoto(photoIndex+1);
$('viewer').onkeydown=e=>{
  if(photos.length>1&&['ArrowLeft','ArrowRight'].includes(e.key))showPhoto(photoIndex+(e.key==='ArrowLeft'?-1:1));
};
function expandPhoto(){
  if(!current?.image||$('viewer').open)return;
  $('largePhoto').alt=title(current);
  $('largePhoto').src=photos[photoIndex];
  $('viewer').showModal();
}
$('expand').onclick=expandPhoto;
$('closeViewer').onclick=()=>$('viewer').close();
$('viewer').onclick=e=>{if(e.target===$('viewer'))$('viewer').close()};
$('viewer').onclose=()=>$('largePhoto').removeAttribute('src');
$('close').onclick=()=>$('product').close();
$('detail').onchange=preview;
$('search').oninput=()=>{filter();window.scrollTo(0,0)};
$('customer').onchange=home;
if(table===8)$('location').onchange=()=>$('bedLabel').hidden=$('location').value!=='Maca';
document.addEventListener('click',async e=>{
  const b=e.target.closest('button');
  if(!b||busy)return;
  const d=b.dataset;
  if(d.go)navigate(d.go);
  if(b.id==='reset'){$('detail').querySelectorAll('input').forEach(x=>x.checked=false);preview()}
  if(d.open){
    const [id,j]=(d.repeat||'').split('-');
    const last=id==='last'?$('feature').lastItem:orders.find(o=>o.id===Number(id))?.items[j];
    openProduct(product(d.open),last);
  }
  if(d.group!==undefined){
    if(b.id==='studioShop'){
      $('search').value='';
      navigate('catalog');
    }
    category=d.group;
    $('categories').querySelectorAll('button').forEach(el=>el.setAttribute('aria-pressed',String(el.dataset.group===category)));
    filter();window.scrollTo(0,0);
  }
  if(d.plus!==undefined)cart[+d.plus].qty++;
  if(d.minus!==undefined&&!--cart[+d.minus].qty)cart.splice(+d.minus,1);
  if(d.plus!==undefined||d.minus!==undefined)basket();
  if(d.alert){
    const quote=['Tatuagem','Piercing'].includes(d.alert);
    const out=$(quote?'quotemsg':'alertmsg');
    b.disabled=true;out.textContent='';
    try{
      await api('/api/alerts',{...destination(),kind:d.alert,message:quote?$('idea').value:''});
      out.textContent='Solicitação enviada ao balcão.';
      if(quote)$('idea').value='';
    }catch(error){out.textContent=error.message}
    finally{b.disabled=false}
  }
});
function loadError(){ $('error').hidden=false;$('error').innerHTML='Não foi possível atualizar o cardápio. <button onclick="load().catch(loadError)">Tentar novamente</button>' }
try{const saved=JSON.parse(localStorage.getItem(storage)||'[]');if(Array.isArray(saved))tokens=saved.filter(t=>typeof t==='string')}catch{}
basket();showOrders();navigate('home');load().catch(loadError);
if(table){track();setInterval(track,3000);document.addEventListener('visibilitychange',track);window.addEventListener('pageshow',track)}

// Keep the active field clear of both the keyboard and the fixed account bar.
function installFieldVisibility(){
  const viewport=window.visualViewport;
  const body=document.body;
  let frame,timer;
  function adjust(){
    const field=document.activeElement;
    if(!field?.matches('main input,main textarea'))return;
    const height=viewport?.height||window.innerHeight;
    const top=viewport?.offsetTop||0;
    const covered=Math.max(0,document.documentElement.clientHeight-height);
    body.style.setProperty('--keyboard-space',covered+'px');
    const rect=field.getBoundingClientRect();
    const middle=rect.top+rect.height/2;
    const margin=Math.min(28,Math.max(0,(height-rect.height)/3));
    if(rect.top<top+margin||rect.bottom>top+height-margin){
      window.scrollBy(0,Math.round(middle-top-height/2));
    }
  }
  function schedule(){
    cancelAnimationFrame(frame);
    clearTimeout(timer);
    if(!body.classList.contains('editing'))return;
    // Let native keyboard panning settle before correcting any overlap.
    timer=setTimeout(()=>{frame=requestAnimationFrame(adjust)},180);
  }
  document.addEventListener('focusin',e=>{
    if(!e.target.matches('main input,main textarea'))return;
    body.classList.add('editing');
    schedule();
  });
  document.addEventListener('focusout',e=>{
    if(!e.target.matches('main input,main textarea'))return;
    requestAnimationFrame(()=>{
      if(document.activeElement?.matches('main input,main textarea'))return;
      body.classList.remove('editing');
      body.style.removeProperty('--keyboard-space');
      schedule();
    });
  });
  document.addEventListener('keydown',e=>{
    if(e.key==='Enter'&&!e.isComposing&&e.target.matches('main input')){
      e.preventDefault();
      e.target.blur();
    }
  });
  viewport?.addEventListener('resize',schedule);
  window.addEventListener('resize',schedule);
}
installFieldVisibility();
