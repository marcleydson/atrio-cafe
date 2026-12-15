const $=id=>document.getElementById(id),money=n=>(n/100).toLocaleString('pt-BR',{style:'currency',currency:'BRL'}),safe=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let state,seen=null,audio;
async function api(path,method='GET',data){let r=await fetch(path,{method,cache:'no-store',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:data===undefined?undefined:JSON.stringify(data)});let d;try{d=await r.json()}catch(e){throw Error('Erro do servidor (HTTP '+r.status+'). Confira a janela do Átrio.')}if(!r.ok)throw Error(d.error||'Erro (HTTP '+r.status+')');return d}
function beep(freq=660){if(!audio)return;let o=audio.createOscillator(),g=audio.createGain();o.connect(g);g.connect(audio.destination);o.frequency.value=freq;g.gain.value=.1;o.start();o.stop(audio.currentTime+.35)}
$('sound').onclick=()=>{audio=new (window.AudioContext||window.webkitAudioContext)();audio.resume();beep()};
function tabs(){let ids=[...state.tabs.flatMap(t=>t.orders.map(o=>'o'+o.id)),...state.alerts.map(a=>'a'+a.id)];if(seen&&ids.some(x=>!seen.has(x)))beep(state.alerts.some(a=>!seen.has('a'+a.id))?920:660);seen=new Set(ids);
$('alerts').innerHTML=state.alerts.map(a=>`<div class="notice tab"><strong>${safe(a.kind)} · Mesa ${a.table_no} · ${safe(a.customer)}</strong><p>${safe(a.message)}</p><button data-resolve="${a.id}">Atendido</button></div>`).join('');
$('tabs').innerHTML=state.tabs.map(t=>`<article class="tab"><h3>Mesa ${t.table_no} · Comanda #${t.id}</h3><p>Total ${money(t.total)} · Pago ${money(t.received)} · Saldo ${money(t.balance)}</p>${t.orders.map(o=>`<div class="order"><strong>#${o.id} · ${safe(o.customer)} · ${safe(o.status)}</strong><p>${o.items.map(i=>`${i.qty} × ${safe(i.product_name)} · ${safe(i.customization)} · ${money(i.unit_price)}`).join('<br>')}</p><p>${safe(o.note)} ${safe(o.cancel_reason)}</p>${o.status==='Cancelado'?'':`<div class="fields">${['Em preparo','Pronto','Entregue','Cancelado'].map(s=>`<button data-order="${o.id}" data-status="${s}">${s}</button>`).join('')}</div>`}</div>`).join('')}<a href="/balcao/comandas/${t.id}/consumacao" target="_blank" rel="noopener">Comprovante de consumação</a> <button data-pay="${t.id}" data-balance="${t.balance}">Receber / fechar comanda</button></article>`).join('')||'<p>Nenhuma comanda aberta.</p>'}
async function refresh(full=false){try{state=await api('/api/admin/state');$('management').hidden=state.role!=='admin';tabs();if(state.role==='admin'&&(full||!$('products').children.length))catalog();$('login').hidden=true;$('dashboard').hidden=false;$('loginmsg').textContent='';return true}catch(e){$('login').hidden=false;$('dashboard').hidden=true;if(e.message!=='Acesso não autorizado')$('loginmsg').textContent='Não foi possível abrir o painel: '+e.message;return false}}
$('enter').onclick=async()=>{const b=$('enter');if(b.disabled)return;b.disabled=true;$('loginmsg').textContent='Entrando…';try{await api('/api/login','POST',{password:$('password').value});if(await refresh(true))$('password').value='';else if($('loginmsg').textContent==='Entrando…')$('loginmsg').textContent='Sessão não iniciada. Permita cookies e tente novamente.'}catch(e){$('loginmsg').textContent=e.message}finally{b.disabled=false}};
$('password').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();$('enter').click()}});
$('logout').onclick=async()=>{await api('/api/logout','POST',{});location.reload()};
function input(label,key,value='',type='text'){return `<label>${label}<input data-key="${key}" type="${type}" value="${safe(value)}"></label>`}
function catalog(){$('categories').innerHTML=state.categories.map((c,n)=>`<p>${safe(c.name)} · Ordem ${c.position} <button data-category="${n}">Editar</button></p>`).join('');$('products').innerHTML=state.products.map(p=>editor(p)).join('')}
function editor(p={}){return `<details class="tab" data-product="${p.id||0}"><summary>${safe(p.name||'Novo produto')} · ${money(p.price||0)} · Estoque ${p.stock??'livre'}</summary><div class="fields">${input('Nome','name',p.name)}<label>Categoria<select data-key="category">${state.categories.map(c=>`<option ${p.category===c.name?'selected':''}>${safe(c.name)}</option>`).join('')}</select></label>${['price','team_price','cost'].map((k,i)=>input(['Preço cliente (R$)','Preço equipe (R$)','Custo (R$)'][i],k,((p[k]||0)/100).toFixed(2),'number')).join('')}${input('Estoque (vazio = livre)','stock',p.stock??'','number')}${input('Comissão (%)','commission',(p.commission||0)/100,'number')}${input('Volume','volume',p.volume)}${input('Sabor do dia','flavor',p.flavor)}${input('Ingredientes','ingredients',p.ingredients)}${input('Alérgenos','allergens',p.allergens)}<label>Disponível<input data-key="available" type="checkbox" ${p.available!==0?'checked':''}></label></div><label>Descrição<textarea data-key="description">${safe(p.description)}</textarea></label><label>Foto (até 1 MB)<input type="file" accept="image/jpeg,image/png,image/webp" data-photo></label>${p.image?`<img class="food" src="${safe(p.image)}" alt=""><label class="check"><input type="checkbox" data-remove> Remover foto</label>`:''}<label>Adicionais: um por linha, formato Nome | preço em R$ | leite ou extra<textarea data-key="options">${safe(JSON.parse(p.options||'[]').map(o=>o.name+' | '+(o.price/100).toFixed(2)+' | '+o.group).join('\n'))}</textarea></label><button data-save="${p.id||0}" class="primary">Salvar produto</button></details>`}
$('newproduct').onclick=()=>{$('products').insertAdjacentHTML('afterbegin',editor());$('products').firstElementChild.open=true};
function cents(s){if(s===null||String(s).trim()==='')throw Error('Informe um valor');let n=Number(String(s).replace(',','.'));if(!Number.isFinite(n)||n<0)throw Error('Valor inválido');return Math.round(n*100)}
function payments(balance){let out=[],remaining=balance;do{let method=prompt('Forma (Pix, Dinheiro, Crédito, Débito)','Pix');if(method===null)return null;if(!['Pix','Dinheiro','Crédito','Débito'].includes(method))throw Error('Forma inválida');let value=prompt('Valor recebido em R$',remaining==null?'':(remaining/100).toFixed(2));if(value===null)return null;let amount=cents(value);if(!amount)throw Error('Valor deve ser positivo');out.push({method,amount});if(remaining!=null)remaining-=amount;if(remaining===0)break}while(confirm('Adicionar outra forma ou valor?'));return out}
async function photo(f){if(f.size>1000000)throw Error('Use foto de até 1 MB');return new Promise((ok,no)=>{let r=new FileReader();r.onload=()=>ok(r.result);r.onerror=no;r.readAsDataURL(f)})}
async function editCategory(c){let name=prompt('Nome da categoria',c?.name||'');if(name===null)return;let pos=prompt('Ordem de exibição',c?.position??0);if(pos===null)return;let del=c&&confirm('Excluir esta categoria? (Cancelar para apenas salvar)');await api('/api/admin/categories','POST',{old:c?.name,name,position:Number(pos),delete:!!del});await refresh(true)}
$('newcat').onclick=()=>editCategory().catch(e=>alert(e.message));
document.addEventListener('click',async e=>{let b=e.target.closest('button');if(!b)return;try{
if(b.dataset.resolve){await api('/api/admin/alerts/'+b.dataset.resolve,'POST',{});await refresh()}
if(b.dataset.order){let reason=b.dataset.status==='Cancelado'?prompt('Justificativa do cancelamento'):'';if(reason===null)return;await api('/api/admin/orders/'+b.dataset.order,'PATCH',{status:b.dataset.status,reason});await refresh()}
if(b.dataset.pay){
  b.disabled=true;
  try{
    const balance=Number(b.dataset.balance);
    if(!confirm('Confirma registrar valor efetivamente recebido?'))return;
    const entries=balance?payments(balance):[];
    if(entries===null)return;
    const result=await api('/api/admin/tabs/'+b.dataset.pay+'/close','POST',{payments:entries});
    await refresh();
    if(result.balance===0)await closedTabs();
  }finally{b.disabled=false}
}
if(b.dataset.category!==undefined)await editCategory(state.categories[+b.dataset.category]);
if(b.dataset.save!==undefined){let el=b.closest('details'),id=+b.dataset.save,d={};el.querySelectorAll('[data-key]').forEach(x=>d[x.dataset.key]=x.type==='checkbox'?x.checked:x.value);for(let k of ['price','cost','team_price','commission'])d[k]=cents(d[k]);d.stock=d.stock===''?null:Number(d.stock);d.options=d.options.split('\n').filter(x=>x.trim()).map(x=>{let [name,price,group]=x.split('|').map(s=>s.trim());return{name,price:cents(price),group}});let f=el.querySelector('[data-photo]').files[0];d.image=f?await photo(f):el.querySelector('[data-remove]')?.checked?'':state.products.find(p=>p.id===id)?.image||'';await api('/api/admin/products'+(id?'/'+id:''),id?'PATCH':'POST',d);await refresh(true);alert('Produto salvo')}
if(b.dataset.pin){let pin=prompt('Novo PIN individual (4–8 dígitos)');if(pin===null)return;await api('/api/admin/members/'+b.dataset.pin,'POST',{pin});alert('PIN salvo')}
if(b.dataset.memberpay){let ps=payments(null);if(ps===null)return;await api('/api/admin/members/'+b.dataset.memberpay,'POST',{payments:ps});await members()}
}catch(err){alert(err.message)}});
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
      <a href="${path}/consumacao" target="_blank" rel="noopener">Comprovante de consumação</a></p>`;
  }).join('')||'<p>Nenhuma comanda encerrada.</p>';
}
$('closedtabs').onclick=async()=>{
  try{await closedTabs()}catch(e){alert(e.message)}
};
