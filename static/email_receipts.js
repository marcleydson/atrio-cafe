/* Private panel dialogs for opt-in contacts and individual email receipts. */
(()=>{
  const contactDialog=$('receiptContactDialog'), accountDialog=$('receiptAccountDialog');
  let contacts=[], account=null, target=null;
  const statuses={pending:'Na fila',sending:'Enviando',sent:'Aceito pelo Gmail',failed:'Não enviado',uncertain:'Envio incerto — confira antes de reenviar',cancelled:'Cancelado (dados alterados)'};
  async function list(){
    const data=await api('/api/admin/receipt-contacts');
    contacts=data.contacts;
    $('receiptAvailability').textContent=data.enabled?'Gmail habilitado.':'Gmail ainda não habilitado; é possível cadastrar contatos.';
    return data;
  }
  let diagnostic=null;
  const diagLabels={
    not_started:'A credencial está instalada. O teste usa somente um e-mail fictício para o próprio Gmail configurado.',
    sending:'Teste iniciado. Atualize a situação; não repita o envio.',
    accepted:'Teste aceito pelo Gmail. Confira a caixa de entrada e os enviados.',
    failed:'Teste recusado ou não iniciado. Não houve nova tentativa automática.',
    uncertain:'Resultado incerto. Confira o próprio Gmail antes de qualquer nova ação.'
  };
  async function refreshDiagnostic(){
    const btn=$('gmailDiagnostic'), refresh=$('gmailDiagnosticRefresh'), out=$('gmailDiagnosticStatus');
    try{
      diagnostic=await api('/api/admin/email-diagnostic');
      btn.hidden=!(diagnostic.available&&diagnostic.status==='not_started'&&diagnostic.nonce);
      refresh.hidden=!diagnostic.available&&diagnostic.status==='not_started';
      out.textContent=diagnostic.available||diagnostic.status!=='not_started'?diagLabels[diagnostic.status]||diagLabels.uncertain:'';
    }catch(err){
      btn.hidden=true;refresh.hidden=false;out.textContent='Situação do teste indisponível. Atualize antes de agir.';
    }
  }
  $('gmailDiagnosticRefresh').onclick=refreshDiagnostic;
  $('gmailDiagnostic').onclick=async()=>{
    const btn=$('gmailDiagnostic');
    if(btn.disabled||btn.hidden||!diagnostic?.nonce)return;
    if(!confirm('Enviar um único e-mail fictício para o próprio Gmail configurado? Nenhuma venda ou comanda será usada.'))return;
    btn.disabled=true;btn.hidden=true;
    $('gmailDiagnosticStatus').textContent=diagLabels.sending;
    try{
      await api('/api/admin/email-diagnostic','POST',{confirmed:true,nonce:diagnostic.nonce});
    }catch(err){
      $('gmailDiagnosticStatus').textContent='Não foi possível confirmar. Confira a situação do teste; não repita o envio.';
    }finally{
      await refreshDiagnostic();
      btn.disabled=false;
    }
  };
  function editContact(id){
    const c=contacts.find(row=>String(row.id)===id);
    $('receiptContactName').value=c?.name||'';
    $('receiptContactKind').value=c?.kind||'Equipe';
    $('receiptContactEmail').value=c?.email||'';
    $('receiptContactPhone').value=c?.whatsapp||'';
    $('receiptContactPreference').value=c?.preference||'none';
    $('receiptContactConsent').checked=!!c?.consent;
    $('receiptContactError').textContent='';
  }
  async function openContacts(){
    await list();
    const select=$('receiptContactSelect');
    select.replaceChildren(new Option('Novo cadastro',''));
    for(const c of contacts)select.add(new Option(c.name+' · '+c.kind+(c.email?' · '+c.email:''),c.id));
    editContact('');
    select.onchange=()=>editContact(select.value);
    contactDialog.showModal();
    await refreshDiagnostic();
  }
  $('receiptContacts').onclick=()=>openContacts().catch(e=>alert(e.message));
  $('receiptContactEmail').oninput=()=>{$('receiptContactConsent').checked=false};
  $('receiptContactForm').onsubmit=async e=>{
    e.preventDefault();
    const form=e.currentTarget, btn=form.querySelector('button'), c=contacts.find(row=>String(row.id)===$('receiptContactSelect').value);
    if(btn.disabled)return;
    btn.disabled=true;
    try{
      const result=await api('/api/admin/receipt-contacts','POST',{
        id:c?.id,revision:c?.revision,name:$('receiptContactName').value,kind:$('receiptContactKind').value,
        email:$('receiptContactEmail').value.trim(),whatsapp:$('receiptContactPhone').value.trim(),
        preference:$('receiptContactPreference').value,consent:$('receiptContactConsent').checked});
      await list();
      const select=$('receiptContactSelect');
      select.replaceChildren(new Option('Novo cadastro',''));
      for(const row of contacts)select.add(new Option(row.name+' · '+row.kind+(row.email?' · '+row.email:''),row.id));
      select.value=result.id;editContact(select.value);
      $('receiptContactError').textContent='Cadastro salvo.';
    }catch(err){$('receiptContactError').textContent=err.message}
    finally{btn.disabled=false}
  };
  async function accountAction(extra={}){
    return api('/api/admin/tabs/'+target.tid+'/receipt-contact','POST',{customer:target.name,...extra});
  }
  async function loadAccount(){
    account=await accountAction();
    const c=account.contact,d=account.data;
    const body=$('receiptAccountBody');
    body.innerHTML=`<p><strong>Comanda #${d.tab_id} · ${safe(d.customer)}</strong></p>
      <ul>${d.items.map(i=>`<li>${i.qty} × ${safe(i.product_name)} · ${money(i.qty*i.unit_price-i.line_discount)}</li>`).join('')}</ul>
      <p>Consumo ${money(d.total)} · Pago ${money(d.paid)} · Saldo ${money(d.balance)}</p>
      ${c?`<p>Vinculado: <strong>${safe(c.name)}</strong> · ${safe(c.email||'sem e-mail')} · ${c.consent&&c.preference==='email'?'Recebimento autorizado':'Sem autorização'}</p>
      <button id="receiptUnlink">Desvincular</button>`:
      '<p>Confirme que todos os itens acima são da mesma pessoa, antes de vincular o cadastro.</p><label>Cadastro<select id="receiptLinkSelect"></select></label><label class="check"><input type="checkbox" id="receiptLinkConfirm"> Verifiquei a identidade e toda a consumação individual.</label><button id="receiptLink">Vincular cadastro</button>'}
      <p>${account.enabled?'':'Gmail ainda não habilitado. O caixa permanece independente.'}</p>
      ${c&&c.consent&&c.preference==='email'&&account.enabled?`<button class="primary" id="receiptSend">Enviar ${d.balance===0&&d.paid>0?'recibo':'comprovante'} por e-mail</button>`:''}
      <h3>Histórico de envio</h3>
      ${account.history.length?account.history.map(h=>`<p>${h.kind==='receipt'?'Recibo':'Consumo'} · ${safe(statuses[h.status]||h.status)} · ${safe(new Date(h.updated_at).toLocaleString('pt-BR'))}${h.current?'':' · versão anterior'}</p>`).join(''):'<p>Nenhum envio.</p>'}
      <button id="receiptRefresh">Atualizar situação</button>`;
    $('receiptAccountError').textContent='';
    const run=(button,fn)=>{
      if(button)button.onclick=async()=>{if(button.disabled)return;button.disabled=true;
        try{await fn()}catch(e){$('receiptAccountError').textContent=e.message}finally{button.disabled=false}};
    };
    if(!c){
      const select=$('receiptLinkSelect');
      select.replaceChildren(new Option('Escolha o cadastro',''));
      for(const row of contacts)select.add(new Option(row.name+' · '+row.kind+(row.email?' · '+row.email:''),row.id));
      run($('receiptLink'),async()=>{
        if(!select.value||!$('receiptLinkConfirm').checked)throw Error('Confira o cadastro e confirme os itens.');
        await accountAction({action:'link',contact_id:+select.value,fingerprint:d.fingerprint,confirmed:true});
        await loadAccount();
      });
    }else run($('receiptUnlink'),async()=>{
      if(!confirm('Desvincular este cadastro da comanda?'))return;
      await accountAction({action:'unlink',fingerprint:d.fingerprint,confirmed:true});
      await loadAccount();
    });
    run($('receiptSend'),async()=>{
      const latest=account.history.find(h=>h.current&&h.kind===(d.balance===0&&d.paid>0?'receipt':'summary'));
      const resend=['sent','uncertain'].includes(latest?.status);
      let prompt='Enviar a consumação individual para '+c.email+'?';
      if(resend)prompt='Já houve envio ou uma tentativa incerta. Confirme que deseja enviar outra cópia para '+c.email+'.';
      if(!confirm(prompt))return;
      await accountAction({action:'send',contact_id:c.id,revision:c.revision,fingerprint:d.fingerprint,key:account.key,confirm_resend:resend});
      await loadAccount();$('receiptAccountError').textContent='Solicitação registrada. Confira a situação do envio.';
    });
    run($('receiptRefresh'),loadAccount);
  }
  document.addEventListener('click',async e=>{
    const b=e.target.closest('[data-email-tab]');if(!b)return;
    try{
      target={tid:+b.dataset.emailTab,name:b.dataset.emailCustomer};
      await list();await loadAccount();accountDialog.showModal();
    }catch(err){alert(err.message)}
  });
})();
