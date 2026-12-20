(()=>{
 if(!table)return;
 const box=document.createElement('section');
 box.innerHTML='<h3>PagBank · Simulação</h3><p>Átrio Café · Império Arts</p><p role="status"></p><button class="primary">Conferir conta da mesa</button><a target="_blank" rel="noopener noreferrer" hidden>Abrir PagBank de teste · Pix ou crédito</a>';
 $('tracking').append(box);
 const button=box.querySelector('button'), msg=box.querySelector('[role]'), link=box.querySelector('a');
 let quote;
 function tokenNow(){return tokens.slice().reverse().find(t=>{const o=orderStatuses.get(t);return o&&!o.paid&&o.status!=='Cancelado'})}
 function sync(){
   const token=tokenNow();
   if(box.dataset.token!==(token||'')){
     quote=null;link.hidden=true;link.removeAttribute('href');button.hidden=false;
     button.textContent='Conferir conta da mesa';msg.textContent='';
     box.dataset.token=token||'';
   }
   box.hidden=!token;
 }
 sync();setInterval(sync,1000);
 button.onclick=async()=>{
   const token=tokenNow();if(!token)return;
   button.disabled=true;
   try{
     const result=await api('/pb/mesa','POST',quote?{token,amount:quote.amount}:{token});
     if(token!==tokenNow())return;
     if(result.link){
       link.href=result.link;link.hidden=false;button.hidden=true;
       msg.textContent='Aguardando confirmação. Após o teste, volte a esta aba e confira se a comanda foi encerrada.';
     }else{
       quote=result;
       msg.textContent='Mesa '+result.table+' · Total '+money(result.total)+' · Já recebido '+money(result.received)+' · Saldo '+money(result.amount)+'. Inclui o consumo de todas as pessoas.';
       button.textContent='Pagar a mesa inteira · '+money(result.amount);
     }
   }catch(e){quote=null;msg.textContent=e.message;button.textContent='Conferir novamente'}
   finally{button.disabled=false}
 };
})();
