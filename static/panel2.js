const $=id=>document.getElementById(id),money=n=>(n/100).toLocaleString('pt-BR',{style:'currency',currency:'BRL'}),safe=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let catalogData;
let state, audio, lastRing=0, pendingKey='', pendingKind='', view='overview', connected=false;
let refreshTask;
const expanded=new Set();
const stages=['Novo','Em preparo','Pronto','Entregue'];
const nextAction={'Novo':'Iniciar preparo','Em preparo':'Marcar pronto','Pronto':'Marcar entregue'};
async function api(path,method='GET',data){let r=await fetch(path,{method,cache:'no-store',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:data===undefined?undefined:JSON.stringify(data)});let d;try{d=await r.json()}catch(e){throw Error('Erro do servidor (HTTP '+r.status+'). Confira a janela do Átrio.')}if(!r.ok)throw Object.assign(Error(d.error||'Erro (HTTP '+r.status+')'),{status:r.status});return d}

function beep(kind){
  if(audio?.state!=='running')return;
  const notes=kind==='Conta'?[880,660,880]:kind==='Atendente'?[740,740]:[550,820];
  notes.forEach((freq,index)=>{
    const oscillator=audio.createOscillator(), gain=audio.createGain();
    const start=audio.currentTime+index*.22;
    oscillator.connect(gain).connect(audio.destination);
    oscillator.frequency.value=freq;
    gain.gain.setValueAtTime(.16,start);
    gain.gain.exponentialRampToValueAtTime(.001,start+.18);
    oscillator.start(start);
    oscillator.stop(start+.18);
  });
}
$('sound').onclick=async()=>{
  try{
    audio ??= new (window.AudioContext||window.webkitAudioContext)();
    const enabled=audio.state==='running';
    if(enabled)await audio.suspend();
    else{
      await audio.resume();
      beep(pendingKind);
      lastRing=Date.now();
    }
    $('sound').textContent=enabled?'Ativar som':'Silenciar';
    $('sound').setAttribute('aria-pressed',String(!enabled));
    $('test-sound').hidden=enabled;
  }catch(e){$('connection').hidden=false;$('connection').textContent='Som indisponível neste navegador.'}
};
$('test-sound').onclick=()=>beep(pendingKind);

function setView(next,scroll=true){
  view=next;
  if(scroll)document.querySelector('[data-view="'+next+'"]').scrollIntoView({block:'nearest',inline:'nearest'});
  $('title').textContent=document.querySelector('[data-view="'+next+'"]').textContent;
  if(next==='overview'&&state)loadToday();
  if(next==='finance')report(false);
  document.querySelectorAll('[data-view]').forEach(button=>{
    const selected=button.dataset.view===next;
    button.setAttribute('aria-pressed',String(selected));
    $(button.dataset.view).hidden=!selected;
  });
  if(scroll)window.scrollTo(0,0);
}
document.querySelectorAll('[data-view]').forEach(button=>button.onclick=()=>setView(button.dataset.view));

function updateRegion(id,html){
  const region=$(id);
  if(region.rendered===html)return;
  region.rendered=html;
  region.innerHTML=html;
  region.querySelectorAll('details[data-expand]').forEach(details=>{
    const key=details.dataset.expand;
    details.open=expanded.has(key);
    details.querySelector('summary').onclick=()=>{
      if(details.open)expanded.delete(key);
      else expanded.add(key);
    };
  });
}
function orderTime(s){
  return new Date(s).toLocaleTimeString('pt-BR',{hour:'2-digit',minute:'2-digit',timeZone:'America/Maceio'});
}
function priorDay(s){
  return !!s&&new Date(s).toLocaleDateString('sv-SE',{timeZone:'America/Maceio'})!==localDay();
}
function orderDate(s){
  return new Date(s).toLocaleDateString('pt-BR',{day:'2-digit',month:'2-digit',year:'numeric',timeZone:'America/Maceio'});
}
function tabDate(t){
  return priorDay(t.opened_at)?' · Aberta em '+orderDate(t.opened_at):'';
}
function action(o,status,label,item=null){
  return `<button data-order="${o.id}" data-status="${status}" data-revision="${o.revision}" ${label==='Enviar para preparo'?'data-acknowledge':''} ${item===null?'':`data-item="${item}"`}>${label}</button>`;
}
function placeLabel(number,location){
  return number>0 && number<=7?'Mesa '+number:'Estúdio'+(location?' · '+safe(location):'');
}
function dish(i){
  const name=`${i.qty} × ${safe(i.product_name)}`;
  if(i.retail)return `<strong>Estúdio · ${name}</strong>`;
  return i.product_id?`<button data-recipe="${i.id}">${name} · Ver ficha</button>`:name;
}
async function openRecipe(id){
  const order=state.tabs.flatMap(t=>t.orders).find(o=>o.items.some(i=>i.id===id));
  if(!order)throw Error('Pedido já encerrado.');
  const item=order.items.find(i=>i.id===id);
  const p=await api('/api/admin/recipe/'+item.product_id);
  const lines=(value,tag)=>`<${tag}>${(value||'Ainda não cadastrado').split('\n').filter(x=>x.trim()).map(x=>`<li>${safe(x)}</li>`).join('')}</${tag}>`;
  const meta=[p.vessel,p.volume,p.equipment,p.prep_minutes?p.prep_minutes+' min':''].filter(Boolean);
  $('recipeBody').innerHTML=`<h2 id="dishName">${safe(item.product_name)}</h2>
    <p>Pedido #${order.id} · ${item.qty} un. · Receita para 1 unidade</p>
    ${item.customization?`<p><b>Personalização</b> · ${safe(item.customization)}</p>`:''}
    ${order.note?`<p><b>Observação do pedido</b> · ${safe(order.note)}</p>`:''}
    ${p.image?`<img src="${safe(p.image)}" alt="" style="width:100%;max-height:180px;object-fit:contain">`:''}
    <p>${meta.map(safe).join(' · ')}</p>
    <h3>Ingredientes e medidas</h3>${lines(p.recipe||p.ingredients,'ul')}
    <h3>Modo de preparo</h3>${lines(p.steps,'ol')}
    ${!p.steps||!p.recipe?'<p>Complete a ficha em Cardápio e estoque.</p>':''}`;
  $('recipeDialog').showModal();
  $('recipeDialog').scrollTop=0;
}
function orderHeader(o){
  return `<strong>#${o.id} · ${placeLabel(o.table,o.studio_location)} · ${safe(o.customer)}${o.panel_parent?' · Balcão':''}</strong> <span class="pill">${safe(o.status)}</span>
    <small> · ${orderDate(o.created_at)} · ${orderTime(o.created_at)}</small>`;
}
function receiveOrder(o){
  return o.items.every(i=>i.retail)
    ?action(o,'Pronto','Marcar peças como separadas')
    :action(o,'Em preparo','Enviar para preparo');
}
function orderSummary(o){
  return `<div class="order ${o.status==='Novo'?'order-new':''}">${orderHeader(o)}
    <ul>${o.items.map(i=>`<li>${dish(i)} ${safe(i.customization)} · ${safe(i.retail&&i.status==='Pronto'?'Separado':i.status)}
      ${i.retail&&o.status==='Em preparo'&&['Novo','Em preparo'].includes(i.status)?action(o,'Pronto','Marcar como separado',i.id):''}</li>`).join('')}</ul>
    ${o.note?`<p>${safe(o.note)}</p>`:''}
    ${o.status==='Novo'?receiveOrder(o):''}
    ${o.status==='Pronto'?action(o,'Entregue','Entregar pedido'):''}
    ${['Novo','Em preparo','Pronto'].includes(o.status)?action(o,'Cancelado','Cancelar pedido'):''}
    ${o.cancel_reason?`<p>${safe(o.cancel_reason)}</p>`:''}
    </div>`;
}
function productionOrder(o){
  const latestStart=Math.max(...o.items.map(i=>i.prep_started?Date.parse(i.prep_started)+i.prep_minutes*60000:0));
  const longest=Math.max(...o.items.map(i=>i.status==='Novo'?i.prep_minutes:0));
  return `<article class="tab">${orderHeader(o)}${o.note?`<p>${safe(o.note)}</p>`:''}
    ${o.items.map(i=>{
      let clock='';
      if(i.status==='Em preparo'&&i.prep_started&&i.prep_minutes){
        clock=`<strong data-clock="${Date.parse(i.prep_started)+i.prep_minutes*60000}" data-clock-kind="prep"></strong>`;
      }else if(i.status==='Novo'&&i.prep_minutes){
        const delay=longest-i.prep_minutes;
        clock=latestStart?`<strong data-clock="${latestStart-i.prep_minutes*60000}" data-clock-kind="start"></strong>`
          :delay>0?`<small>Iniciar cerca de ${delay} min depois do item mais demorado.</small>`:'<small>Iniciar primeiro.</small>';
      }
      return `<div class="order"><strong>${dish(i)}</strong> · ${safe(i.status)}
      <p>${[i.customization,i.equipment,i.prep_minutes?`${i.prep_minutes} min`:''].filter(Boolean).map(safe).join(' · ')}</p>
      ${clock} ${nextAction[i.status]?action(o,stages[stages.indexOf(i.status)+1],nextAction[i.status],i.id):''}</div>`;
    }).join('')}</article>`;
}
function clocks(){
  document.querySelectorAll('[data-clock]').forEach(clock=>{
    const remaining=Math.ceil((Number(clock.dataset.clock)-Date.now())/1000);
    const seconds=Math.abs(remaining);
    const time=`${Math.floor(seconds/60)}:${String(seconds%60).padStart(2,'0')}`;
    clock.textContent=clock.dataset.clockKind==='start'
      ?remaining>0?`Iniciar em ${time}`:'Pode iniciar'
      :remaining>0?`Restam ${time}`:`Tempo previsto atingido · +${time}`;
  });
}
function teamControl(tab){
  const items=tab.orders.filter(o=>o.status!=='Cancelado').flatMap(o=>o.items);
  const prices=items.map(i=>{
    const captured=Number.isInteger(i.list_unit)&&i.list_unit>=0;
    const regular=captured?i.list_unit:i.unit_price;
    const team=captured&&Number.isInteger(i.team_unit)&&i.team_unit>0&&i.team_unit<=regular?i.team_unit:regular;
    return {regular,team,qty:i.qty};
  });
  const original=prices.reduce((v,i)=>v+i.qty*i.regular,0);
  const team=prices.reduce((v,i)=>v+i.qty*i.team,0);
  const current=tab.team_mode?`<p><b>Equipe</b> · Original ${money(original)} · Desconto ${money(original-team)}</p>`:'';
  if(tab.received||!items.length||items.some(i=>i.line_discount>0))return current;
  const note=prices.some(i=>i.regular===i.team)?'<small>Itens sem desconto mantêm o preço normal.</small>':'';
  return current+`<button data-team="${tab.id}">${tab.team_mode?'Desfazer preço de equipe':'Aplicar preço de equipe'} · ${money(tab.team_mode?original:team)}</button>`+note;
}
async function openAddition(tid=null,newTable=null){
  const tab=tid===null?null:state.tabs.find(t=>t.id===tid);
  if(!connected||(tid!==null&&!tab))throw Error('Atualize a comanda antes de lançar.');
  const {products,key}=await api('/api/admin/additions');
  const contacts=await api('/api/admin/receipt-contacts').then(result=>result.contacts).catch(()=>[]);
  const contact=$('addContact');
  contact.replaceChildren(new Option('Sem cadastro',''));
  for(const c of contacts)contact.add(new Option(c.name+' · '+c.kind+(c.email?' · '+c.email:''),c.id));
  const form=$('addForm'), modal=$('addition'), customer=$('addParent'), list=$('addProduct');
  const options=$('addOptions'), submit=$('addConfirm'), search=$('addSearch'), name=$('addName');
  const parents=tab?tab.orders.filter(o=>!o.panel_parent&&o.status!=='Cancelado').reverse():[];
  const distinct=[...new Map(parents.map(o=>[o.customer,o])).values()];
  form.reset();
  $('addTitle').textContent=tab?'Adicionar item':'Novo pedido';
  $('addError').textContent='';
  $('addPlace').textContent=tab?placeLabel(tab.table_no,tab.studio_location)+' · Comanda #'+tid+tabDate(tab)+(tab.team_mode?' · Preço de equipe':''):(newTable===8?'Estúdio · Nova comanda':'Mesa '+newTable+' · Nova comanda');
  $('addParentField').hidden=!tab;
  customer.replaceChildren(new Option('Escolha quem pediu',''));
  for(const o of distinct)customer.add(new Option(o.customer+' · #'+o.id,o.id));
  customer.add(new Option('+ Novo cliente','new'));
  if(!tab||distinct.length===0)customer.value='new';
  else if(distinct.length===1)customer.value=distinct[0].id;
  $('addStudioField').hidden=!!tab||newTable!==8;
  const studio=$('addStudioLocation'), bed=$('addBed');
  studio.onchange=()=>{$('addBedField').hidden=studio.value!=='Maca';if(studio.value!=='Maca')bed.value='';};
  studio.onchange();
  const unit=p=>tab?.team_mode&&p.team_price>0&&p.team_price<=p.price?p.team_price:p.price;
  const normalize=s=>s.normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
  const selected=()=>products.find(p=>p.id===Number(list.value));
  const extras=()=>Array.from(options.querySelectorAll('input:checked:not(#standardMilk)'),el=>selected().options[+el.value]);
  const total=()=>Number($('addQty').value)*(unit(selected())+extras().reduce((v,x)=>v+x.price,0));
  let saving=false,retryBody=null;
  function preview(){
    const manual=customer.value==='new';
    $('addContactField').hidden=!manual;
    $('addNameField').hidden=!manual;
    name.readOnly=!!contact.value&&manual;
    name.required=manual;
    submit.disabled=saving||!selected()||!customer.value||(manual&&!name.value.trim())||!$('addQty').validity.valid;
    submit.textContent=selected()?'Adicionar · '+money(total()):'Adicionar item';
  }
  function customize(){
    const p=selected();
    $('addStage').options[0].textContent=p?.retail?'Separar no balcão':'Enviar para preparo';
    options.innerHTML=(p?.options||[]).map((x,i)=>`<label class="check"><input type="${x.group==='leite'?'radio':'checkbox'}" name="extra-${safe(x.group)}" value="${i}"> ${safe(x.name)} (+${money(x.price)})</label>`).join('');
    if(p?.options.some(x=>x.group==='leite'))options.insertAdjacentHTML('afterbegin','<label class="check"><input type="radio" name="extra-leite" value="-1" id="standardMilk"> Leite padrão</label>');
    $('addQty').max=Math.min(20,p?.stock??20);
    preview();
  }
  function choices(){
    const query=normalize(search.value.trim());
    const prior=new Set((tab?.orders||[]).filter(o=>(o.panel_parent||o.id)===+customer.value&&o.status!=='Cancelado').flatMap(o=>o.items.map(i=>i.product_id)));
    const matches=products.filter(p=>normalize([p.name,p.flavor,p.category].join(' ')).includes(query));
    matches.sort((a,b)=>Number(prior.has(b.id))-Number(prior.has(a.id)));
    list.replaceChildren(new Option(matches.length?'Escolha o produto':'Nenhum produto encontrado',''));
    for(const p of matches)list.add(new Option((prior.has(p.id)?'Já pedido · ':'')+[p.name,p.flavor,money(unit(p))].filter(Boolean).join(' · '),p.id));
    if(matches.length===1&&query)list.value=matches[0].id;
    customize();
  }
  customer.onchange=search.oninput=choices;
  contact.onchange=()=>{name.value=contacts.find(c=>String(c.id)===contact.value)?.name||'';preview()};
  list.onchange=customize;
  name.oninput=options.onchange=$('addQty').oninput=preview;
  $('addCancel').onclick=()=>modal.close();
  modal.oncancel=e=>{if(saving)e.preventDefault()};
  form.onsubmit=async e=>{
    e.preventDefault();
    if(saving||submit.disabled)return;
    const manual=customer.value==='new';
    const data={key,team:!!tab?.team_mode,total:total(),
      item:{id:selected().id,qty:+$('addQty').value,options:extras().map(x=>x.name)},
      note:$('addNote').value,delivered:$('addStage').value==='served'};
    if(manual)Object.assign(data,{name:name.value.trim(),tab_id:tid,table:newTable,location:studio.value,bed:studio.value==='Maca'?bed.value:'',contact_id:contact.value?+contact.value:null});
    else data.parent=+customer.value;
    const path=manual?'/api/admin/orders/manual':'/api/admin/tabs/'+tid+'/add';
    if(retryBody&&retryBody!==JSON.stringify({path,data})){
      $('addError').textContent='O envio anterior não foi confirmado. Confira a comanda antes de alterar ou lançar de novo.';
      return;
    }
    saving=true;
    for(const el of form.elements)el.disabled=true;
    try{
      const result=await api(path,'POST',data);
      modal.close();
      await refresh();
      const opened=result.tab_id||tid;
      if(opened&&!state.tabs.some(t=>t.id===opened))await refresh();
      if(opened)showCashierTab(opened);
      if(result.duplicate)alert('O pedido #'+result.order_id+' já estava lançado. Confira a comanda.');
    }catch(err){
      // A transport failure is ambiguous. Keep this key and prevent changing the order.
      if(!err.status||err.status>=500)retryBody=JSON.stringify({path,data});
      $('addError').textContent=err.message;
    }finally{
      saving=false;
      for(const el of form.elements)el.disabled=false;
      preview();
    }
  };
  choices();
  modal.showModal();
  modal.scrollTop=0;
  if(customer.value==='new')name.focus();else search.focus();
}

function cashierTab(tab){
  const path='/balcao/comandas/'+tab.id;
  const active=tab.orders.some(o=>!['Entregue','Cancelado'].includes(o.status));
  return `<details class="tab" data-expand="cash-${tab.id}">
    <summary>${placeLabel(tab.table_no,tab.studio_location)} · #${tab.id}${tabDate(tab)} · Saldo ${money(tab.balance)}</summary>
    <p>Total ${money(tab.total)} · Pago ${money(tab.received)}</p>
    <button data-add-tab="${tab.id}">+ Adicionar item</button> <button data-adjust-tab="${tab.id}">Corrigir comanda</button>
    ${teamControl(tab)}
    ${tab.unassigned?`<p>${money(tab.unassigned)} registrado sem identificação do cliente.</p>`:''}
    ${tab.people.map((person,index)=>`<section class="order">
      <h3>${safe(person.customer)}</h3>
      <button data-email-tab="${tab.id}" data-email-customer="${safe(person.customer)}">Cadastro / e-mail</button>
      <ul>${tab.orders.filter(o=>o.customer===person.customer&&o.status!=='Cancelado').flatMap(o=>o.items)
           .map(i=>`<li>${i.qty} × ${safe(i.product_name)} · ${money(i.qty*i.unit_price-(i.line_discount||0))}${i.line_discount?" · Abatimento "+money(i.line_discount):""}</li>`).join('')}</ul>
      <p>Consumo ${money(person.total)} · Pago ${money(person.received)} · Saldo ${money(person.total-person.received)}</p>
      <a href="${path}/consumacao?cliente=${safe(encodeURIComponent(person.customer))}" target="_blank" rel="noopener">Comprovante individual</a>
      ${person.received>0&&person.total===person.received?` · <a href="${path}/recibo?cliente=${safe(encodeURIComponent(person.customer))}" target="_blank" rel="noopener">Recibo individual</a>`:''}
      ${person.total>person.received&&!tab.unassigned?` <button data-pay="${tab.id}" data-person="${index}">Receber cliente</button>`:''}
    </section>`).join('')}
    <p><a href="${path}/consumacao" target="_blank" rel="noopener">Comprovante da mesa</a></p>
    <button data-pay="${tab.id}" ${!tab.balance&&active?'disabled':''}>${tab.balance?'Receber mesa':'Encerrar comanda'}</button>
    ${!tab.balance&&active?'<p>Há pedidos aguardando entrega.</p>':''}
  </details>`;
}
function tabs(){
  const orders=state.tabs.flatMap(t=>t.orders.map(o=>({...o,table:t.table_no,studio_location:t.studio_location})))
    .sort((a,b)=>Date.parse(a.created_at)-Date.parse(b.created_at)||a.id-b.id);
  const live=orders.filter(o=>!['Entregue','Cancelado'].includes(o.status));
  const newOrders=live.filter(o=>o.status==='Novo');
  const notices=[
    ...newOrders.map(o=>({id:'o'+o.id,at:o.created_at,kind:'Pedido',html:`Pedido #${o.id} · ${placeLabel(o.table,o.studio_location)} · ${safe(o.customer)} ${receiveOrder(o)}`})),
    ...state.alerts.map(a=>({id:'a'+a.id,at:a.created_at,kind:a.kind,html:`${safe(a.kind)} · ${placeLabel(a.table_no,a.studio_location)} · ${safe(a.customer)} ${safe(a.message)} <button data-resolve="${a.id}">Atendido</button>`}))
  ].sort((a,b)=>Date.parse(a.at)-Date.parse(b.at));
  const key=notices.map(n=>n.id).join(',');
  pendingKind=notices.find(n=>!pendingKey.split(',').includes(n.id))?.kind||notices[0]?.kind;
  if(key&&key!==pendingKey){beep(pendingKind);lastRing=Date.now()}
  pendingKey=key;
  $('central').hidden=!notices.length;
  $('pending').textContent=notices.length?`${notices.length} pendência(s)`:'Sem pendências';
  $('pending').classList.toggle('has-pending',notices.length>0);
  updateRegion('alerts',notices.map(n=>`<div class="notice tab order-new"><strong>${orderDate(n.at)} · ${orderTime(n.at)}</strong> · ${n.html}</div>`).join('')||'<p>Sem pedidos novos ou chamados.</p>');
  updateRegion('queue',live.map(orderSummary).join('')||'<p>Nenhum pedido em andamento.</p>');
  updateRegion('tabs',state.tabs.map(t=>`<details class="tab" data-expand="table-${t.id}">
    <summary>${placeLabel(t.table_no,t.studio_location)} · Comanda #${t.id}${tabDate(t)} · Saldo ${money(t.balance)}</summary>
    <button data-add-tab="${t.id}">+ Adicionar item</button>
    ${orders.filter(o=>o.table===t.table_no).map(orderSummary).join('')}</details>`).join('')||'<p>Nenhuma comanda aberta.</p>');
  const kitchen=live.map(o=>({...o,items:o.items.filter(i=>!i.retail)}))
    .filter(o=>o.items.some(i=>i.status!=='Entregue'));
  updateRegion('prep',kitchen.map(productionOrder).join('')||'<p>Nenhum pedido em produção.</p>');
  updateRegion('accounts',state.tabs.map(cashierTab).join('')||'<p>Nenhuma comanda aberta.</p>');
  clocks();
}
function refresh(full=false){
  const previous=refreshTask;
  if(previous&&!full)return previous;
  refreshTask=(async()=>{
    if(previous)await previous;
    try{
      state=await api('/api/admin/state'+(full?'':'?operacao=1'));
      connected=true;
      $('connection').hidden=true;
      tabs();
      liveOverview();
      const busy=state.sandbox?.[0];
      $('sandbox').hidden=!busy;
      if(busy)$('sandbox').textContent='PagBank em simulação · Mesa '+busy.table_no+' · '+(busy.state==='review'?'Aguardando conferência':'Pagamento em andamento')+'. O piloto pausa novos pedidos e alterações enquanto houver uma simulação pendente. Não repita o pagamento.';
      if(view==='overview'&&(full||Date.now()-lastRead>30000||signature!==JSON.stringify(state.tabs.map(t=>[t.id,t.total,t.received]))))loadToday();
      if(state.role==='admin'&&full){catalogData=state;catalog();filterProducts()}
      $('login').hidden=true;
      $('dashboard').hidden=false;
      $('loginmsg').textContent='';
      return true;
    }catch(e){
      connected=false;
      if(e.status===401||$('dashboard').hidden){
        if($('addition').open)$('addition').close();
        if($('payment').open)$('payment').close();
        $('login').hidden=false;
        $('dashboard').hidden=true;
        if(e.status!==401)$('loginmsg').textContent='Não foi possível abrir o painel: '+e.message;
      }else{
        $('connection').textContent='Conexão indisponível. Tentando reconectar…';
        $('connection').hidden=false;
      }
      return false;
    }
  })();
  const current=refreshTask;
  current.finally(()=>{if(refreshTask===current)refreshTask=null});
  return current;
}
setInterval(()=>{
  clocks();
  if(connected&&pendingKey&&Date.now()-lastRing>=15000){beep(pendingKind);lastRing=Date.now()}
},1000);
$('enter').onclick=async()=>{const b=$('enter');if(b.disabled)return;b.disabled=true;$('loginmsg').textContent='Entrando…';try{await api('/api/login','POST',{password:$('password').value});if(await refresh(true))$('password').value='';else if($('loginmsg').textContent==='Entrando…')$('loginmsg').textContent='Sessão não iniciada. Permita cookies e tente novamente.'}catch(e){$('loginmsg').textContent=e.message}finally{b.disabled=false}};
$('password').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();$('enter').click()}});
$('logout').onclick=async()=>{await api('/api/logout','POST',{});location.reload()};
function input(label,key,value='',type='text'){return `<label>${label}<input data-key="${key}" type="${type}" value="${safe(value)}"></label>`}
function catalog(){$('categories').innerHTML=catalogData.categories.map((c,n)=>`<p>${safe(c.name)} · Ordem ${c.position} <button data-category="${n}">Editar</button></p>`).join('');$('products').innerHTML=catalogData.products.map(p=>editor(p)).join('')}
function shopHint(box){
  const shop=box.querySelector('[data-key="category"]').value===catalogData.shop_category;
  box.querySelector('[data-shop-help]').hidden=!shop;
  const multi=shop||photosOf(box).length>1;
  box.querySelector('[data-photo]').multiple=multi;
  box.querySelector('[data-limit]').textContent=multi?'Até 6 fotos. A primeira é a capa.':'Uma foto de capa.';
  const stock=box.querySelector('[data-key="stock"]');
  if(shop&&box.dataset.product==='0'&&stock.value===''){
    stock.value='1';
    stock.dataset.suggested='1';
    stock.oninput=()=>delete stock.dataset.suggested;
  }else if(!shop&&stock.dataset.suggested){
    stock.value='';
    delete stock.dataset.suggested;
  }
}
document.addEventListener('change',e=>{
  if(e.target.matches('[data-key="category"]'))shopHint(e.target.closest('[data-product]'));
});
function editor(p={}){return `<details class="tab" data-product="${p.id||0}"><summary>${safe(p.name||'Novo produto')} · ${money(p.price||0)} · Estoque ${p.stock??'livre'}</summary><div class="fields">${input('Nome','name',p.name)}<label>Categoria<select data-key="category">${catalogData.categories.map(c=>`<option ${p.category===c.name?'selected':''}>${safe(c.name)}</option>`).join('')}</select></label><small data-shop-help ${p.category===catalogData.shop_category?'':'hidden'}>Peças do estúdio · Informe medidas, técnica ou acabamento na descrição. Use estoque 1 para peça única. Separação no balcão.</small>${['price','cost'].map((k,i)=>input(['Preço cliente (R$)','Custo (R$)'][i],k,((p[k]||0)/100).toFixed(2),'number')).join('')}${input('Preço equipe (R$) · vazio ou zero usa preço cliente','team_price',p.team_price==null?'':(p.team_price/100).toFixed(2),'number')}${input('Estoque (vazio = livre)','stock',p.stock??'','number')}${input('Tempo de preparo (min)','prep_minutes',p.prep_minutes??0,'number')}${input('Equipamento','equipment',p.equipment)}${input('Volume','volume',p.volume)}${input('Sabor do dia','flavor',p.flavor)}${input('Ingredientes','ingredients',p.ingredients)}${input('Alérgenos','allergens',p.allergens)}<label>Disponível<input data-key="available" type="checkbox" ${p.available!==0?'checked':''}></label></div><fieldset><legend>Vitrine do cardápio</legend>
<label class="check"><input type="checkbox" data-key="featured" ${p.featured?'checked':''}> Destaque principal</label>
<small>Substitui o destaque anterior. O produto aparece no topo enquanto estiver disponível.</small>
<label>Produto da casa<select data-key="house">
${['Fora da seleção','Participar do rodízio','Fixar em Da casa'].map((label,i)=>`<option value="${i}" ${i===(p.house||0)?'selected':''}>${label}</option>`).join('')}
</select></label>
<small>Até dois fixos. As vagas restantes alternam entre os produtos do rodízio. Sem seleção disponível, a escolha é automática.</small>
<label class="check"><input type="checkbox" data-key="pairing" ${p.pairing?'checked':''}> Sugerir como acompanhamento no carrinho</label>
</fieldset><fieldset><legend>Ficha de preparo · uso interno</legend>
${input('Copo ou xícara','vessel',p.vessel)}
<label>Ingredientes e medidas para uma unidade (um por linha)<textarea rows="4" data-key="recipe" maxlength="5000">${safe(p.recipe)}</textarea></label>
<label>Modo de preparo (uma etapa por linha)<textarea rows="5" data-key="steps" maxlength="5000">${safe(p.steps)}</textarea></label>
</fieldset><label>Descrição<textarea data-key="description">${safe(p.description)}</textarea></label>${photoEditor(p)}<label>Adicionais: um por linha, formato Nome | preço em R$ | leite ou extra<textarea data-key="options">${safe(JSON.parse(p.options||'[]').map(o=>o.name+' | '+(o.price/100).toFixed(2)+' | '+o.group).join('\n'))}</textarea></label><button data-save="${p.id||0}" class="primary">Salvar produto</button></details>`}
$('newproduct').onclick=()=>{$('products').insertAdjacentHTML('afterbegin',editor());$('products').firstElementChild.open=true};
function cents(s){if(s===null||String(s).trim()==='')throw Error('Informe um valor');let n=Number(String(s).replace(',','.'));if(!Number.isFinite(n)||n<0)throw Error('Valor inválido');return Math.round(n*100)}
function receive(balance,who){
  const modal=$('payment'),lines=$('lines');
  $('payer').textContent=who;
  $('due').textContent='Saldo · '+money(balance);
  lines.replaceChildren();
  return new Promise(resolve=>{
    let result=null;
    function read(){
      return [...lines.children].map(el=>({method:el.querySelector('select').value,amount:cents(el.querySelector('input').value)}));
    }
    function preview(){
      $('accept').disabled=true;
      $('another').disabled=true;
      try{
        const entries=read();
        if(entries.some(x=>!x.amount))throw Error();
        const remaining=balance-sum(entries,'amount');
        $('remainder').textContent=remaining<0?'Valor acima do saldo.':remaining?'Ficará em aberto · '+money(remaining):'Saldo após o recebimento · '+money(0);
        $('accept').disabled=remaining<0;
        $('another').disabled=remaining<=0||entries.length>=20;
        $('accept').textContent=remaining>0?'Registrar pagamento parcial':'Confirmar recebimento';
      }catch{$('remainder').textContent='Informe um valor positivo em cada linha.'}
    }
    function add(value){
      const row=document.createElement('div');
      row.className='payrow';
      row.innerHTML='<label>Forma<select><option>Pix</option><option>Dinheiro</option><option>Crédito</option><option>Débito</option></select></label><label>Valor em R$<input required inputmode="decimal" pattern="[0-9]+([.,][0-9]{1,2})?"></label>';
      row.querySelector('input').value=(value/100).toFixed(2).replace('.',',');
      if(lines.children.length){
        const remove=document.createElement('button');
        remove.type='button';remove.textContent='−';remove.setAttribute('aria-label','Excluir parcela');
        remove.onclick=()=>{row.remove();preview()};row.append(remove);
      }
      lines.append(row);preview();
    }
    lines.oninput=preview;
    $('another').onclick=()=>add(balance-sum(read(),'amount'));
    $('dismiss').onclick=()=>modal.close();
    $('sale').onsubmit=e=>{e.preventDefault();preview();if(!$('accept').disabled){result=read();modal.close()}};
    modal.onclose=()=>resolve(result);
    add(balance);modal.showModal();
  });
}
function thumbnails(images){
  return images.map((src,i)=>`<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:8px 0">
    <img src="${safe(src)}" loading="lazy" alt="Foto ${i+1}" width="72" height="72" style="object-fit:contain;border-radius:8px">
    ${i?'<button type="button" data-cover>Usar como capa</button>':'<strong>Capa</strong>'}
    <button type="button" data-drop aria-label="Remover foto ${i+1}">Remover</button></div>`).join('');
}
function photosOf(box){
  return [...box.querySelectorAll('[data-thumbs] img')].map(img=>img.getAttribute('src'));
}
function photoEditor(p){
  const multi=p.category===catalogData.shop_category||p.gallery?.length;
  return `<fieldset data-gallery><legend>Fotos</legend>
    <small data-limit>${multi?'Até 6 fotos. A primeira é a capa.':'Uma foto de capa.'}</small>
    <div data-thumbs>${thumbnails([p.image,...(p.gallery||[])].filter(Boolean))}</div>
    <label>Selecionar fotos<input type="file" accept="image/*" data-photo ${multi?'multiple':''}></label>
    <small data-progress role="status"></small></fieldset>`;
}
async function resizePhoto(file){
  const url=URL.createObjectURL(file),img=new Image();
  try{
    img.src=url;
    await img.decode();
    const canvas=document.createElement('canvas');
    for(const width of [1600,1200,900]){
      const scale=Math.min(1,width/Math.max(img.naturalWidth,img.naturalHeight));
      canvas.width=Math.max(1,Math.round(img.naturalWidth*scale));
      canvas.height=Math.max(1,Math.round(img.naturalHeight*scale));
      const ctx=canvas.getContext('2d');
      ctx.fillStyle='white';ctx.fillRect(0,0,canvas.width,canvas.height);
      ctx.drawImage(img,0,0,canvas.width,canvas.height);
      const data=canvas.toDataURL('image/jpeg',.86);
      if(data.startsWith('data:image/jpeg;')&&data.length<1000000)return data;
    }
    throw Error();
  }finally{URL.revokeObjectURL(url)}
}
document.addEventListener('change',async e=>{
  const input=e.target;
  if(!input.matches('[data-photo]'))return;
  const box=input.closest('details'),files=[...input.files],images=input.multiple?photosOf(box):[];
  input.value='';
  if(!files.length)return;
  if(images.length+files.length>6)return alert('O limite é de 6 fotos por peça.');
  const field=input.closest('fieldset'),save=box.querySelector('[data-save]'),status=field.querySelector('[data-progress]');
  field.disabled=save.disabled=true;
  try{
    for(const [i,file] of files.entries()){
      status.textContent='Preparando foto '+(i+1)+' de '+files.length+'…';
      images.push(await resizePhoto(file));
    }
    field.querySelector('[data-thumbs]').innerHTML=thumbnails(images);
  }catch{alert('Não foi possível abrir uma das fotos. Tente novamente em JPEG ou PNG.')}
  finally{status.textContent='';field.disabled=save.disabled=false}
});
document.addEventListener('click',e=>{
  const btn=e.target.closest('[data-cover],[data-drop]');
  if(!btn)return;
  const list=btn.closest('[data-thumbs]'),images=photosOf(list.parentElement);
  const [selected]=images.splice([...list.children].indexOf(btn.parentElement),1);
  if(btn.hasAttribute('data-cover'))images.unshift(selected);
  list.innerHTML=thumbnails(images);
});

async function editCategory(c){let name=prompt('Nome da categoria',c?.name||'');if(name===null)return;let pos=prompt('Ordem de exibição',c?.position??0);if(pos===null)return;let del=c&&confirm('Excluir esta categoria? (Cancelar para apenas salvar)');await api('/api/admin/categories','POST',{old:c?.name,name,position:Number(pos),delete:!!del});await refresh(true)}
$('newcat').onclick=()=>editCategory().catch(e=>alert(e.message));
document.addEventListener('click',async e=>{let b=e.target.closest('button');if(!b)return;try{
if((b.dataset.resolve||b.dataset.order||b.dataset.pay)&&!connected)throw Error('Aguarde a reconexão do painel.');
if(b.dataset.addTab)await openAddition(+b.dataset.addTab);
if(b.dataset.recipe)await openRecipe(+b.dataset.recipe);
if(b.dataset.team){
  if(!connected)throw Error('Aguarde a reconexão do painel.');
  const tab=state.tabs.find(t=>t.id===+b.dataset.team);
  const items=tab.orders.filter(o=>o.status!=='Cancelado').flatMap(o=>o.items).map(i=>i.id).sort((a,b)=>a-b);
  if(!confirm(b.textContent+'? A mudança vale para toda a comanda e os próximos itens.'))return;
  await api('/api/admin/tabs/'+tab.id+'/team','POST',{enabled:!tab.team_mode,items});
  await refresh();
}
if(b.dataset.resolve){await api('/api/admin/alerts/'+b.dataset.resolve,'POST',{});await refresh()}
if(b.dataset.order){let reason=b.dataset.status==='Cancelado'?prompt('Justificativa do cancelamento'):'';if(reason===null)return;await api('/api/admin/orders/'+b.dataset.order,'PATCH',{status:b.dataset.status,reason,revision:Number(b.dataset.revision),item_id:b.dataset.item?Number(b.dataset.item):null,acknowledge:b.hasAttribute('data-acknowledge')});await refresh()}
if(b.dataset.pay){
  b.disabled=true;
  try{
    const tab=state.tabs.find(t=>t.id===Number(b.dataset.pay));
    const person=tab.people[b.dataset.person];
    const balance=person?person.total-person.received:tab.balance;
    if(!balance&&!confirm('Encerrar esta comanda?'))return;
    const entries=balance?await receive(balance,placeLabel(tab.table_no,tab.studio_location)+(person?' · '+person.customer:'')):[];
    if(entries===null)return;
    await api('/api/admin/tabs/'+tab.id+'/close','POST',{
      payments:entries, customer:person?.customer, expected_balance:balance, expected_received:tab.received,
      keep_open:tab.orders.some(o=>!['Entregue','Cancelado'].includes(o.status))
    });
    await refresh();
    if(!state.tabs.some(t=>t.id===tab.id))await closedTabs();
  }finally{b.disabled=false}
}
if(b.dataset.category!==undefined)await editCategory(catalogData.categories[+b.dataset.category]);
if(b.dataset.save!==undefined){let el=b.closest('details'),id=+b.dataset.save,d={};el.querySelectorAll('[data-key]').forEach(x=>d[x.dataset.key]=x.type==='checkbox'?x.checked:x.value);for(let k of ['price','cost'])d[k]=cents(d[k]);d.team_price=d.team_price.trim()?cents(d.team_price):d.price;d.house=Number(d.house);
const active=catalogData.products.find(x=>x.featured&&x.id!==id);
if(d.featured&&active&&!confirm('Substituir '+active.name+' por '+d.name+' no destaque principal?'))return;
d.prep_minutes=Number(d.prep_minutes);d.stock=d.stock===''?null:Number(d.stock);d.options=d.options.split('\n').filter(x=>x.trim()).map(x=>{let [name,price,group]=x.split('|').map(s=>s.trim());return{name,price:cents(price),group}});const original=catalogData.products.find(p=>p.id===id);
const pics=photosOf(el);
if(original?.gallery?.length||el.querySelector('[data-photo]').multiple||pics.length>1){
  d.photos=pics;
}else d.image=pics[0]||'';
await api('/api/admin/products'+(id?'/'+id:''),id?'PATCH':'POST',d);await refresh(true);alert('Produto salvo')}
}catch(err){if(err.status===409)await refresh();alert(err.message)}});
$('audit').onclick=async()=>{try{let a=await api('/api/admin/audit');$('auditout').innerHTML=a.map(x=>`<p>${safe(x.created_at)} · ${safe(x.actor)} · ${safe(x.action)} · ${safe(x.details)}</p>`).join('')}catch(e){alert(e.message)}};
$('day').value=localDay();
$('report').onclick=()=>report(false);$('monthly').onclick=()=>report(true);
$('cash').onclick=async()=>{try{let s=prompt('Dinheiro efetivamente contado (R$)');if(s===null)return;await api('/api/admin/cash','POST',{day:$('day').value,counted:cents(s),note:prompt('Observações')||''});await report(false)}catch(e){alert(e.message)}};


async function closedTabs(){
  const records=await api('/api/admin/comandas/encerradas');
  $('closedout').innerHTML=records.map(tab=>{
    const path='/balcao/comandas/'+tab.id;
    const time=new Date(tab.closed_at).toLocaleString('pt-BR');
    return `<p>Comanda #${tab.id} · ${placeLabel(tab.table_no,tab.studio_location)} · ${safe(tab.customer||'')} · ${safe(time)}<br>
      <a href="${path}/recibo" target="_blank" rel="noopener">Recibo</a> ·
      <a href="${path}/consumacao" target="_blank" rel="noopener">Comprovante de consumação</a> · <button data-adjust-tab="${tab.id}">Corrigir comanda</button>
      ${tab.customers.map(person=>`<br><a href="${path}/recibo?cliente=${safe(encodeURIComponent(person.customer))}" target="_blank" rel="noopener">Recibo de ${safe(person.customer)}</a> <button data-email-tab="${tab.id}" data-email-customer="${safe(person.customer)}">Cadastro / e-mail</button>`).join('')}</p>`;
  }).join('')||'<p>Nenhuma comanda encerrada.</p>';
}
$('closedtabs').onclick=async()=>{
  try{await closedTabs()}catch(e){alert(e.message)}
};

const zone='America/Maceio';
function localDay(){return new Date().toLocaleDateString('sv-SE',{timeZone:'America/Maceio'})}
const sum=(list,key='total')=>list.reduce((total,row)=>total+row[key],0);
let signature='',lastRead=0,loading=false,queryId=0;
function liveOverview(){
  const tabs=state.tabs, orders=tabs.flatMap(t=>t.orders).filter(o=>!['Entregue','Cancelado'].includes(o.status));
  $('date').textContent=new Date().toLocaleDateString('pt-BR',{weekday:'long',day:'numeric',month:'long',timeZone:zone});
  $('balance').textContent=money(sum(tabs,'balance'));
  const occupied=tabs.filter(t=>t.table_no>0).length;
  $('occupied').textContent=occupied+' / 7';
  $('free').textContent=(7-occupied)+' livres';
  $('active').textContent=orders.length;
  $('ready').textContent='Para entregar · '+orders.filter(o=>o.status==='Pronto').length;
  updateRegion('floor',floorMarkup());
  if($('quickLocation').open)updateRegion('quickPlaces',floorMarkup());
}
function floorMarkup(){
  const tables=Array.from({length:7},(_,i)=>{
    const n=i+1,t=state.tabs.find(t=>t.table_no===n),label='Mesa '+String(n).padStart(2,'0');
    return t?`<button type="button" data-table="${t.id}">${label}<small>${money(t.balance)}${priorDay(t.opened_at)?' · dia anterior':''}</small></button>`:
      `<button type="button" class="place-free" data-new-table="${n}">${label}<small>Livre · Novo pedido</small></button>`;
  });
  const studio=state.tabs.filter(t=>t.table_no<0&&t.studio_location);
  return tables.join('')+`<button type="button" class="place-free" data-new-table="8">Estúdio<small>+ Novo pedido</small></button>`+
    studio.map(t=>`<button type="button" data-table="${t.id}">Estúdio · ${safe(t.studio_location)}<small>#${t.id} · ${t.people.map(p=>safe(p.customer)).join(', ')} · ${money(t.balance)}${priorDay(t.opened_at)?' · dia anterior':''}</small></button>`).join('');
}
function showCashierTab(tid){
  setView('cashier');
  const row=document.querySelector('[data-expand="cash-'+tid+'"]');
  if(row){expanded.add(row.dataset.expand);row.open=true;row.scrollIntoView({block:'center'})}
}
document.addEventListener('click',async e=>{
  const b=e.target.closest('[data-go],[data-table],[data-new-table],[data-quick-order]');
  if(!b)return;
  try{
    if(b.dataset.go){setView(b.dataset.go);return;}
    if(!connected||!state)throw Error('Aguarde a reconexão do painel.');
    if(b.hasAttribute('data-quick-order')){
      updateRegion('quickPlaces',floorMarkup());
      $('quickLocation').showModal();
      return;
    }
    const quick=$('quickLocation').open;
    if(quick)$('quickLocation').close();
    if(b.dataset.table){
      showCashierTab(+b.dataset.table);
      if(quick)await openAddition(+b.dataset.table);
    }else await openAddition(null,+b.dataset.newTable);
  }catch(err){alert(err.message)}
});
function breakdown(list){
  const colors=['#985538','#297265','#c49346','#53453d'], total=sum(list);
  if(!total)return '<p>Nenhum recebimento registrado.</p>';
  let angle=0;
  const stops=list.map((p,i)=>{
    const a=angle;angle+=360*p.total/total;
    return colors[i%4]+' '+a+'deg '+angle+'deg';
  });
  return '<div class="ring" aria-hidden="true" style="background:conic-gradient('+stops.join(',')+')"></div>'+
    list.map((p,i)=>'<div class="method"><i style="background:'+colors[i%4]+'"></i>'+safe(p.method)+'<b>'+money(p.total)+'</b></div>').join('');
}
async function loadToday(){
  if(loading)return;
  loading=true;
  signature=JSON.stringify(state.tabs.map(t=>[t.id,t.total,t.received]));
  try{
    const r=await api('/api/admin/report?day='+localDay());
    $('income').textContent=money(sum(r.payments));
    $('mix').innerHTML=breakdown(r.payments);
    const best=r.items.sort((a,b)=>b.qty-a.qty||b.total-a.total).slice(0,5);
    $('rank').innerHTML=best.map(p=>'<div class="split"><span>'+safe(p.product_name)+'</span><b>'+p.qty+'</b></div><meter min="0" max="'+best[0].qty+'" value="'+p.qty+'" aria-label="'+safe(p.product_name)+'"></meter>').join('')||'<p>Nenhum item pedido hoje.</p>';
  }catch(e){
    $('income').textContent='—';
    $('mix').textContent=$('rank').textContent='Dados indisponíveis. Tentando novamente…';
  }finally{lastRead=Date.now();loading=false}
}
async function report(month){
  const id=++queryId,day=$('day').value;
  const out=$('reportout');
  if(!day){out.textContent='Selecione uma data.';return}
  const period=month?day.slice(0,7):day;
  out.textContent='Consultando…';
  try{
    const r=await api('/api/admin/report?day='+period);
    if(id!==queryId)return;
    const total=sum(r.items),cost=sum(r.items,'cost');
    out.innerHTML='<h2>Resumo de '+period.split('-').reverse().join('/')+'</h2>'+
      '<div class="pair"><div><h3>Recebido · '+money(sum(r.payments))+'</h3>'+breakdown(r.payments)+'</div>'+
      '<div><h3>Pedidos do período</h3><p>Valor original · '+money(sum(r.items,'original'))+'</p><p>Desconto de equipe · '+money(sum(r.items,'original')-total-sum(r.items,'abatimento'))+'</p><p>Abatimentos justificados · '+money(sum(r.items,'abatimento'))+'</p><p>Valor dos itens · '+money(total)+'</p><p>Custo cadastrado · '+money(cost)+'</p><p><b>Margem bruta estimada · '+money(total-cost)+'</b></p><p class="muted">Inclui comandas abertas. A estimativa depende dos custos cadastrados e não desconta despesas operacionais.</p></div></div>'+
      '<h3>Produtos pedidos</h3><div class="scroll"><table><thead><tr><th>Produto</th><th>Qtd.</th><th>Valor</th><th>Custo</th><th>Margem</th></tr></thead><tbody>'+
      r.items.sort((a,b)=>b.total-a.total).map(p=>'<tr><td>'+safe(p.product_name)+'</td><td>'+p.qty+'</td><td>'+money(p.total)+'</td><td>'+money(p.cost)+'</td><td>'+money(p.total-p.cost)+'</td></tr>').join('')+
      '</tbody></table></div>'+(!r.items.length?'Sem pedidos no período.':'')+'<h3>Fechamentos</h3>'+
      (r.cash.map(x=>'<p>'+safe(x.day)+' · Esperado '+money(x.expected)+' · Contado '+money(x.counted)+' · Diferença '+money(x.counted-x.expected)+(x.expected_current!==x.expected?' · Esperado após correções '+money(x.expected_current)+' · Diferença atual '+money(x.counted-x.expected_current):'')+' '+safe(x.note)+'</p>').join('')||'Nenhum fechamento registrado.');
  }catch(e){if(id===queryId)out.textContent=e.message}
}
$('day').onchange=()=>{queryId++;$('reportout').replaceChildren()};
function filterProducts(){
  const q=$('search').value.trim().toLowerCase();
  const filter=$('stockfilter').value;
  let count=0;
  for(const el of $('products').children){
    const p=catalogData.products.find(p=>p.id===Number(el.dataset.product));
    if(!p)continue;
    const tests={out:p.stock===0,limited:p.stock!=null,free:p.stock==null,off:!p.available};
    el.hidden=!(p.name+' '+p.category).toLowerCase().includes(q)||!!filter&&!tests[filter];
    if(!el.hidden)count++;
  }
  $('matching').textContent=count+' de '+catalogData.products.length+' produtos';
}
$('stockfilter').onchange=filterProducts;
$('search').oninput=filterProducts;
setView('overview',false);
refresh(true);
setInterval(()=>{if(!$('dashboard').hidden)refresh()},3000);
