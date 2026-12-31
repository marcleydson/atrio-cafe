/* Deliberate, atomic corrections of recorded consumption and erroneous manual receipts. */
(() => {
  let busy=false;
  const dialog=document.createElement('dialog');
  dialog.setAttribute('aria-labelledby','adjust-heading');
  dialog.style.cssText='width:min(95vw,680px);max-height:90vh;overflow:auto';
  document.body.append(dialog);
  const showError=message=>{const el=dialog.querySelector('[role="alert"]');if(el)el.textContent=message};
  async function openCorrection(tid){
    if(busy||dialog.open)return;
    if(!connected)throw Error('Aguarde a reconexão do painel.');
    busy=true;
    let data;
    try{data=await api('/api/admin/tabs/'+tid+'/adjust')}finally{busy=false}
    const closed=!!data.tab.closed_at;
    dialog.innerHTML='<form><div class="split"><h2 id="adjust-heading">Corrigir comanda #'+tid+'</h2><button type="button" data-dismiss-adjust aria-label="Fechar">✕</button></div>'+
      '<p>'+placeLabel(data.tab.table_no,data.tab.studio_location)+' · '+(closed?'Encerrada':'Aberta')+'</p>'+
      '<p class="muted">Reduza apenas quantidades lançadas por engano. O abatimento é o valor total de desconto daquela linha. Nenhum dinheiro será recebido nem devolvido por aqui.</p>'+
      '<h3>Itens</h3>'+
      (data.items.map(i=>'<fieldset data-adjust-item="'+i.id+'"><legend>'+safe(i.customer)+' · Pedido #'+i.order_id+'</legend><b>'+i.qty+' × '+safe(i.product_name)+'</b> · '+money(i.unit_price)+' / un. · '+safe(i.status)+
        '<div class="fields"><label>Quantidade correta<input name="qty" type="number" min="0" max="'+i.qty+'" step="1" value="'+i.qty+'" required></label>'+
        '<label>Abatimento total (R$)<input name="discount" type="text" inputmode="decimal" value="'+(i.line_discount/100).toFixed(2).replace('.',',')+'" required></label></div>'+
        (i.stock_used?'<label data-stock-label hidden>Unidades removidas do lançamento<select name="stock"><option value="">Escolher</option><option value="keep">Não repor ao estoque (já usado ou descartado)</option>'+(i.current_stock!=null?'<option value="return">Repor ao estoque (não utilizado)</option>':'')+'</select></label>':'')+
        '<p data-adjust-line></p></fieldset>').join('')||'<p>Nenhum item válido.</p>')+
      '<h3>Recebimentos lançados</h3><p class="muted">Selecione a anulação somente se esse dinheiro nunca foi recebido. Confira cliente, data, forma e valor. Não é um estorno de pagamento real.</p>'+
      (data.payments.map(p=>'<label style="display:block"><input type="checkbox" data-void="'+p.id+'" '+(p.voided_at||!p.customer||p.amount<=0?'disabled':'')+'> #'+p.id+' · '+safe(p.customer||'Sem cliente')+' · '+safe(p.method)+' · '+money(p.amount)+' · '+safe(new Date(p.created_at).toLocaleString('pt-BR'))+(p.voided_at?' · Anulado: '+safe(p.void_reason):'')+'</label>').join('')||'<p>Nenhum recebimento lançado.</p>')+
      '<label data-void-confirm hidden><input type="checkbox" name="confirm_void"> Confirmo que os valores selecionados nunca foram recebidos e não são reembolsos.</label>'+
      '<label>Justificativa<textarea name="reason" placeholder="Ex. item duplicado no pedido e recebimento lançado sem pagamento" minlength="3" maxlength="300" required></textarea></label>'+
      '<p data-adjust-summary role="status"></p><p role="alert" style="color:#a12727"></p>'+
      '<button class="primary" type="submit">Conferir e salvar correção</button></form>';
    const form=dialog.querySelector('form'), submit=form.querySelector('[type="submit"]');
    const voidConfirm=form.querySelector('[data-void-confirm]');
    function proposed(){
      let total=0,received=data.received;
      const edits=[],voids=[],totals=new Map(),receipts=new Map();
      let stockMissing=false;
      for(const i of data.items){
        const row=form.querySelector('[data-adjust-item="'+i.id+'"]');
        const qty=Number(row.querySelector('[name="qty"]').value);
        const raw=row.querySelector('[name="discount"]').value.trim().replace(',','.');
        const discount=/^\d+(\.\d{1,2})?$/.test(raw)?Math.round(Number(raw)*100):NaN;
        if(!Number.isInteger(qty)||qty<0||qty>i.qty||!Number.isInteger(discount)||discount<0||discount>qty*i.unit_price)
          throw Error('Confira a quantidade e o abatimento de '+i.product_name+'.');
        const line=qty*i.unit_price-discount;
        row.querySelector('[data-adjust-line]').textContent='Valor corrigido: '+money(line);
        total+=line;
        totals.set(i.customer,(totals.get(i.customer)||0)+line);
        const stock=row.querySelector('[name="stock"]');
        let disposition=null;
        if(stock){
          const label=stock.closest('label');
          label.hidden=qty===i.qty;
          stock.required=qty<i.qty;
          if(qty<i.qty){
            disposition=stock.value||null;
            if(!disposition)stockMissing=true;
          }
        }
        if(qty!==i.qty||discount!==i.line_discount)edits.push({id:i.id,qty,discount,stock:disposition});
      }
      for(const p of data.payments){
        if(p.voided_at)continue;
        const selected=form.querySelector('[data-void="'+p.id+'"]').checked;
        if(selected){voids.push(p.id);received-=p.amount;}
        else receipts.set(p.customer,(receipts.get(p.customer)||0)+p.amount);
      }
      voidConfirm.hidden=!voids.length;
      const yes=form.elements.confirm_void;
      yes.required=!!voids.length;
      if(!voids.length)yes.checked=false;
      const balance=total-received;
      form.querySelector('[data-adjust-summary]').textContent='Antes: '+money(data.total)+' / pago '+money(data.received)+' • Depois: '+money(total)+' / pago '+money(received)+' / saldo '+money(balance);
      if(closed&&balance!==0)throw Error('A comanda encerrada deve terminar com saldo zero.');
      if(balance<0||[...receipts].some(([name,value])=>!name||value>(totals.get(name)||0)))throw Error('Confira os valores de cada cliente; não pode ficar recebimento acima do consumo.');
      if(stockMissing)throw Error('Informe se as unidades removidas voltam ao estoque.');
      return {items:edits,voids,fingerprint:data.fingerprint,reason:form.elements.reason.value.trim(),confirm_unreceived:yes.checked,total,received};
    }
    function preview(){
      try{proposed();showError('');submit.disabled=false}
      catch(e){showError(e.message);submit.disabled=true}
    }
    form.addEventListener('input',preview);
    form.querySelector('[data-dismiss-adjust]').onclick=()=>{if(!busy)dialog.close()};
    dialog.oncancel=e=>{if(busy)e.preventDefault()};
    form.onsubmit=async e=>{
      e.preventDefault();
      try{
        const {total,received,...payload}=proposed();
        if(!payload.items.length&&!payload.voids.length)throw Error('Nenhuma alteração selecionada.');
        if(!confirm('Salvar esta correção com consumo de '+money(total)+' e recebimentos reais de '+money(received)+'? O motivo e as alterações ficarão no histórico.'))return;
        busy=true;submit.disabled=true;
        await api('/api/admin/tabs/'+tid+'/adjust','POST',payload);
        dialog.close();
        await refresh();
        await closedTabs();
        if(view==='finance')await report(false);
      }catch(err){showError(err.message);if(err.status===409)showError(err.message+' Feche e abra novamente para conferir.')}
      finally{busy=false;if(dialog.open)submit.disabled=false}
    };
    dialog.showModal();dialog.scrollTop=0;preview();
  }
  document.addEventListener('click',e=>{
    const b=e.target.closest('button[data-adjust-tab]');
    if(b)openCorrection(Number(b.dataset.adjustTab)).catch(err=>alert(err.message));
  });
})();
