const $=id=>document.getElementById(id),money=n=>(n/100).toLocaleString('pt-BR',{style:'currency',currency:'BRL'}),safe=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let catalogData;
let state, audio, lastRing=0, pendingKey='', pendingKind='', view='service', connected=false;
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
function action(o,status,label,item=null){
  return `<button data-order="${o.id}" data-status="${status}" data-revision="${o.revision}" ${label==='Enviar para preparo'?'data-acknowledge':''} ${item===null?'':`data-item="${item}"`}>${label}</button>`;
}
function orderHeader(o){
  return `<strong>#${o.id} · Mesa ${o.table} · ${safe(o.customer)}</strong> <span class="pill">${safe(o.status)}</span>
    <small> · ${orderTime(o.created_at)}</small>`;
}
function orderSummary(o){
  return `<div class="order ${o.status==='Novo'?'order-new':''}">${orderHeader(o)}
    <ul>${o.items.map(i=>`<li>${i.qty} × ${safe(i.product_name)} ${safe(i.customization)} · ${safe(i.status)}</li>`).join('')}</ul>
    ${o.note?`<p>${safe(o.note)}</p>`:''}
    ${o.status==='Novo'?action(o,'Em preparo','Enviar para preparo'):''}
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
      return `<div class="order"><strong>${i.qty} × ${safe(i.product_name)}</strong> · ${safe(i.status)}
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
function cashierTab(tab){
  const path='/balcao/comandas/'+tab.id;
  const active=tab.orders.some(o=>!['Entregue','Cancelado'].includes(o.status));
  return `<details class="tab" data-expand="cash-${tab.id}">
    <summary>Mesa ${tab.table_no} · #${tab.id} · Saldo ${money(tab.balance)}</summary>
    <p>Total ${money(tab.total)} · Pago ${money(tab.received)}</p>
    ${tab.unassigned?`<p>${money(tab.unassigned)} registrado sem identificação do cliente.</p>`:''}
    ${tab.people.map((person,index)=>`<section class="order">
      <h3>${safe(person.customer)}</h3>
      <ul>${tab.orders.filter(o=>o.customer===person.customer&&o.status!=='Cancelado').flatMap(o=>o.items)
           .map(i=>`<li>${i.qty} × ${safe(i.product_name)} · ${money(i.qty*i.unit_price)}</li>`).join('')}</ul>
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
  const orders=state.tabs.flatMap(t=>t.orders.map(o=>({...o,table:t.table_no})))
    .sort((a,b)=>Date.parse(a.created_at)-Date.parse(b.created_at)||a.id-b.id);
  const live=orders.filter(o=>!['Entregue','Cancelado'].includes(o.status));
  const newOrders=live.filter(o=>o.status==='Novo');
  const notices=[
    ...newOrders.map(o=>({id:'o'+o.id,at:o.created_at,kind:'Pedido',html:`Pedido #${o.id} · Mesa ${o.table} · ${safe(o.customer)} ${action(o,'Em preparo','Enviar para preparo')}`})),
    ...state.alerts.map(a=>({id:'a'+a.id,at:a.created_at,kind:a.kind,html:`${safe(a.kind)} · Mesa ${a.table_no} · ${safe(a.customer)} ${safe(a.message)} <button data-resolve="${a.id}">Atendido</button>`}))
  ].sort((a,b)=>Date.parse(a.at)-Date.parse(b.at));
  const key=notices.map(n=>n.id).join(',');
  pendingKind=notices.find(n=>!pendingKey.split(',').includes(n.id))?.kind||notices[0]?.kind;
  if(key&&key!==pendingKey){beep(pendingKind);lastRing=Date.now()}
  pendingKey=key;
  $('pending').textContent=notices.length?`${notices.length} pendência(s)`:'Sem pendências';
  $('pending').classList.toggle('has-pending',notices.length>0);
  updateRegion('alerts',notices.map(n=>`<div class="notice tab order-new"><strong>${orderTime(n.at)}</strong> · ${n.html}</div>`).join('')||'<p>Sem pedidos novos ou chamados.</p>');
  updateRegion('queue',live.map(orderSummary).join('')||'<p>Nenhum pedido em andamento.</p>');
  updateRegion('tabs',state.tabs.map(t=>`<details class="tab" data-expand="table-${t.id}">
    <summary>Mesa ${t.table_no} · Comanda #${t.id} · Saldo ${money(t.balance)}</summary>
    ${orders.filter(o=>o.table===t.table_no).map(orderSummary).join('')}</details>`).join('')||'<p>Nenhuma comanda aberta.</p>');
  updateRegion('prep',live.map(productionOrder).join('')||'<p>Nenhum pedido em produção.</p>');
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
      document.querySelector('[data-view="management"]').hidden=state.role!=='admin';
      setView(view==='management'&&state.role!=='admin'?'service':view,false);
      tabs();
      if(state.role==='admin'&&full){catalogData=state;catalog()}
      $('login').hidden=true;
      $('dashboard').hidden=false;
      $('loginmsg').textContent='';
      return true;
    }catch(e){
      connected=false;
      if(e.status===401||$('dashboard').hidden){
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
function editor(p={}){return `<details class="tab" data-product="${p.id||0}"><summary>${safe(p.name||'Novo produto')} · ${money(p.price||0)} · Estoque ${p.stock??'livre'}</summary><div class="fields">${input('Nome','name',p.name)}<label>Categoria<select data-key="category">${catalogData.categories.map(c=>`<option ${p.category===c.name?'selected':''}>${safe(c.name)}</option>`).join('')}</select></label>${['price','team_price','cost'].map((k,i)=>input(['Preço cliente (R$)','Preço equipe (R$)','Custo (R$)'][i],k,((p[k]||0)/100).toFixed(2),'number')).join('')}${input('Estoque (vazio = livre)','stock',p.stock??'','number')}${input('Comissão (%)','commission',(p.commission||0)/100,'number')}${input('Tempo de preparo (min)','prep_minutes',p.prep_minutes??0,'number')}${input('Equipamento','equipment',p.equipment)}${input('Volume','volume',p.volume)}${input('Sabor do dia','flavor',p.flavor)}${input('Ingredientes','ingredients',p.ingredients)}${input('Alérgenos','allergens',p.allergens)}<label>Disponível<input data-key="available" type="checkbox" ${p.available!==0?'checked':''}></label></div><label>Descrição<textarea data-key="description">${safe(p.description)}</textarea></label><label>Foto (até 1 MB)<input type="file" accept="image/jpeg,image/png,image/webp" data-photo></label>${p.image?`<img class="food" src="${safe(p.image)}" alt=""><label class="check"><input type="checkbox" data-remove> Remover foto</label>`:''}<label>Adicionais: um por linha, formato Nome | preço em R$ | leite ou extra<textarea data-key="options">${safe(JSON.parse(p.options||'[]').map(o=>o.name+' | '+(o.price/100).toFixed(2)+' | '+o.group).join('\n'))}</textarea></label><button data-save="${p.id||0}" class="primary">Salvar produto</button></details>`}
$('newproduct').onclick=()=>{$('products').insertAdjacentHTML('afterbegin',editor());$('products').firstElementChild.open=true};
function cents(s){if(s===null||String(s).trim()==='')throw Error('Informe um valor');let n=Number(String(s).replace(',','.'));if(!Number.isFinite(n)||n<0)throw Error('Valor inválido');return Math.round(n*100)}
function payments(balance){let out=[],remaining=balance;do{let method=prompt('Forma (Pix, Dinheiro, Crédito, Débito)','Pix');if(method===null)return null;if(!['Pix','Dinheiro','Crédito','Débito'].includes(method))throw Error('Forma inválida');let value=prompt('Valor recebido em R$',remaining==null?'':(remaining/100).toFixed(2));if(value===null)return null;let amount=cents(value);if(!amount)throw Error('Valor deve ser positivo');out.push({method,amount});if(remaining!=null)remaining-=amount;if(remaining===0)break}while(confirm('Adicionar outra forma ou valor?'));return out}
async function photo(f){if(f.size>1000000)throw Error('Use foto de até 1 MB');return new Promise((ok,no)=>{let r=new FileReader();r.onload=()=>ok(r.result);r.onerror=no;r.readAsDataURL(f)})}
async function editCategory(c){let name=prompt('Nome da categoria',c?.name||'');if(name===null)return;let pos=prompt('Ordem de exibição',c?.position??0);if(pos===null)return;let del=c&&confirm('Excluir esta categoria? (Cancelar para apenas salvar)');await api('/api/admin/categories','POST',{old:c?.name,name,position:Number(pos),delete:!!del});await refresh(true)}
$('newcat').onclick=()=>editCategory().catch(e=>alert(e.message));
document.addEventListener('click',async e=>{let b=e.target.closest('button');if(!b)return;try{
if((b.dataset.resolve||b.dataset.order||b.dataset.pay)&&!connected)throw Error('Aguarde a reconexão do painel.');
if(b.dataset.resolve){await api('/api/admin/alerts/'+b.dataset.resolve,'POST',{});await refresh()}
if(b.dataset.order){let reason=b.dataset.status==='Cancelado'?prompt('Justificativa do cancelamento'):'';if(reason===null)return;await api('/api/admin/orders/'+b.dataset.order,'PATCH',{status:b.dataset.status,reason,revision:Number(b.dataset.revision),item_id:b.dataset.item?Number(b.dataset.item):null,acknowledge:b.hasAttribute('data-acknowledge')});await refresh()}
if(b.dataset.pay){
  b.disabled=true;
  try{
    const tab=state.tabs.find(t=>t.id===Number(b.dataset.pay));
    const person=tab.people[b.dataset.person];
    const balance=person?person.total-person.received:tab.balance;
    const message=balance?`Registrar pagamento de ${person?.customer||'Mesa '+tab.table_no}?`:'Encerrar esta comanda?';
    if(!confirm(message))return;
    const entries=balance?payments(balance):[];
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
if(b.dataset.save!==undefined){let el=b.closest('details'),id=+b.dataset.save,d={};el.querySelectorAll('[data-key]').forEach(x=>d[x.dataset.key]=x.type==='checkbox'?x.checked:x.value);for(let k of ['price','cost','team_price','commission'])d[k]=cents(d[k]);d.prep_minutes=Number(d.prep_minutes);d.stock=d.stock===''?null:Number(d.stock);d.options=d.options.split('\n').filter(x=>x.trim()).map(x=>{let [name,price,group]=x.split('|').map(s=>s.trim());return{name,price:cents(price),group}});let f=el.querySelector('[data-photo]').files[0];d.image=f?await photo(f):el.querySelector('[data-remove]')?.checked?'':catalogData.products.find(p=>p.id===id)?.image||'';await api('/api/admin/products'+(id?'/'+id:''),id?'PATCH':'POST',d);await refresh(true);alert('Produto salvo')}
if(b.dataset.pin){let pin=prompt('Novo PIN individual (4–8 dígitos)');if(pin===null)return;await api('/api/admin/members/'+b.dataset.pin,'POST',{pin});alert('PIN salvo')}
if(b.dataset.memberpay){let ps=payments(null);if(ps===null)return;await api('/api/admin/members/'+b.dataset.memberpay,'POST',{payments:ps});await members()}
}catch(err){if(err.status===409)await refresh();alert(err.message)}});
async function members(){let ms=await api('/api/admin/members');$('membersout').innerHTML=ms.map(m=>`<details class="tab"><summary>${safe(m.name)} · Saldo ${money(m.balance)}</summary><p>Consumo ${money(m.total)} · Recebido ${money(m.received)} · Acerto ${safe(m.next_friday)}</p><button data-pin="${m.id}">Definir PIN</button><button data-memberpay="${m.id}">Registrar pagamento</button>${m.entries.map(i=>`<p>${safe(i.created_at)} · ${i.qty} × ${safe(i.name)} · ${money(i.qty*i.unit_price)}</p>`).join('')}${m.payments.map(i=>`<p>${safe(i.created_at)} · ${safe(i.method)} · ${money(i.amount)}</p>`).join('')}</details>`).join('')}
$('members').onclick=()=>members().catch(e=>alert(e.message));
$('staff').onclick=async()=>{let password=prompt('Senha do atendente (mínimo 8 caracteres)');if(password===null)return;try{await api('/api/admin/staff','POST',{password});alert('Senha definida')}catch(e){alert(e.message)}};
$('audit').onclick=async()=>{try{let a=await api('/api/admin/audit');$('auditout').innerHTML=a.map(x=>`<p>${safe(x.created_at)} · ${safe(x.actor)} · ${safe(x.action)} · ${safe(x.details)}</p>`).join('')}catch(e){alert(e.message)}};
$('day').value=new Date().toLocaleDateString('sv-SE');
async function report(month){try{let p=$('day').value,r=await api('/api/admin/report?day='+encodeURIComponent(month?p.slice(0,7):p));$('reportout').innerHTML='<h3>Recebimentos efetivos: '+money(r.payments.reduce((a,b)=>a+b.total,0))+'</h3>'+r.payments.map(x=>`<p>${safe(x.method)}: ${money(x.total)}</p>`).join('')+'<h3>Pedidos registrados (inclui comandas abertas)</h3>'+r.items.map(x=>`<p>${x.qty} × ${safe(x.product_name)} · Receita ${money(x.total)} · Custo ${money(x.cost)} · Comissão ${money(x.commission)} · Margem ${money(x.total-x.cost-x.commission)}</p>`).join('')+'<h3>Consumo da equipe (não representa recebimento)</h3>'+r.team.map(x=>`<p>${x.qty} × ${safe(x.name)} · ${money(x.total)} · Custo ${money(x.cost)}</p>`).join('')+'<h3>Fechamentos</h3>'+r.cash.map(x=>`<p>${safe(x.day)} · Esperado ${money(x.expected)} · Contado ${money(x.counted)} · Diferença ${money(x.counted-x.expected)} · ${safe(x.note)}</p>`).join('')}catch(e){alert(e.message)}}
$('report').onclick=()=>report(false);$('monthly').onclick=()=>report(true);
$('cash').onclick=async()=>{try{let s=prompt('Dinheiro efetivamente contado (R$)');if(s===null)return;await api('/api/admin/cash','POST',{day:$('day').value,counted:cents(s),note:prompt('Observações')||''});await report(false)}catch(e){alert(e.message)}};
refresh(true);setInterval(()=>{if(!$('dashboard').hidden)refresh()},3000);


async function closedTabs(){
  const records=await api('/api/admin/comandas/encerradas');
  $('closedout').innerHTML=records.map(tab=>{
    const path='/balcao/comandas/'+tab.id;
    const time=new Date(tab.closed_at).toLocaleString('pt-BR');
    return `<p>Comanda #${tab.id} · Mesa ${tab.table_no} · ${safe(tab.customer||'')} · ${safe(time)}<br>
      <a href="${path}/recibo" target="_blank" rel="noopener">Recibo</a> ·
      <a href="${path}/consumacao" target="_blank" rel="noopener">Comprovante de consumação</a>
      ${tab.customers.map(person=>`<br><a href="${path}/recibo?cliente=${safe(encodeURIComponent(person.customer))}" target="_blank" rel="noopener">Recibo de ${safe(person.customer)}</a>`).join('')}</p>`;
  }).join('')||'<p>Nenhuma comanda encerrada.</p>';
}
$('closedtabs').onclick=async()=>{
  try{await closedTabs()}catch(e){alert(e.message)}
};
