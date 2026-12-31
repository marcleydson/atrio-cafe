# Comprovantes individuais por Gmail

Recurso desativado por padrão. O caixa, impressão, preços e recebimentos continuam funcionando sem Gmail.

## Cadastro e privacidade

- Administração → **Cadastrar e gerenciar contatos**. Informe nome completo, Equipe/Cliente, e-mail, WhatsApp opcional (apenas armazenado; não envia) e preferência. Marque a autorização somente após a pessoa consentir.
- Em **+ Novo pedido**, escolha um cadastro existente quando apropriado; o lançamento usa o ID estável e não modifica o preço. Em uma comanda já aberta, **Cadastro / e-mail** permite revisar todos os itens de uma única pessoa e vinculá-los explicitamente.
- Não há vinculação automática por nomes, cadastro público, consulta pública de contatos, nem disparos para o passado. Se um nome já possui consumo, primeiro revise todos os itens em **Cadastro / e-mail** e vincule-o explicitamente; novas pessoas com nomes coincidentes são recusadas, inclusive diferenças de maiúsculas ou variantes Unicode equivalentes. Um novo QR sob nome já vinculado requer o token de rastreamento anterior daquela pessoa ou lançamento no balcão. A conta legada continua agrupada por nome dentro de uma mesa: não vincule nomes compartilhados por pessoas distintas; confirme os itens. Para homônimos, use identificações de comanda diferentes.
- Quando um recebimento novo quita um consumo individual (ou a mesa é recebida), o recibo é enfileirado somente para um cadastro vinculado e autorizado. O texto inclui produtos e quantidades, valores reais, abatimentos, consumo, pago e saldo, sem incluir dados dos outros clientes.
- **Cadastro / e-mail** também abre o envio manual de consumação ainda em aberto ou de recibo já quitado. Correções tornam versões anteriores identificáveis no histórico; uma cópia corrigida pode ser solicitada pelo operador depois da revisão.

## Autorização Gmail — uma única vez

1. Crie um projeto OAuth pessoal dedicado, **diferente do projeto de backup**. Ative a Gmail API e crie cliente OAuth para computador. Não habilite faturamento; confirme que a conta proprietária é a mesma conta Gmail que enviará os recibos. O modo pessoal evita expiração de sete dias dos tokens em aplicativos no modo de teste.
2. Baixe o JSON do cliente OAuth e coloque-o em pasta privada. Num computador do proprietário, use o Python já instalado para o backup, mas crie um ambiente virtual novo:
   ```bat
   py -m venv "%LOCALAPPDATA%\AtrioEmail\venv"
   "%LOCALAPPDATA%\AtrioEmail\venv\Scripts\python.exe" -m pip install google-auth-oauthlib
   "%LOCALAPPDATA%\AtrioEmail\venv\Scripts\python.exe" configure_gmail_receipts.py --client "CAMINHO_DO_JSON_BAIXADO" --output "%LOCALAPPDATA%\AtrioEmail\atrio-gmail.json" --sender YOUR_EMAIL@example.com
   ```
   No navegador, confirme a conta indicada e autorize somente **enviar e-mails em seu nome** (`gmail.send`). A ferramenta não lê a caixa, não envia mensagens e não imprime segredos. Não envie o JSON pelo chat, nem o armazene no Git ou Drive compartilhado.
3. Em Render, serviço correto, adicione **Secret File** chamado `atrio-gmail.json`, com conteúdo do arquivo gerado. O processo lê exclusivamente `/etc/secrets/atrio-gmail.json`. A configuração não toca no OAuth do Drive. Deixe `ATRIO_GMAIL_ENABLED=0` até autorização separada de ativação e teste.
4. Com a credencial instalada e os envios automáticos desabilitados, Administração → Cadastrar e gerenciar contatos → **Enviar teste para meu Gmail**. Confirme uma única mensagem fixa para o próprio Gmail configurado, sem utilizar comandas ou vendas. O resultado fica registrado; aceite pelo Gmail não comprova leitura, então confira a caixa de entrada. O teste nunca é repetido automaticamente. Depois de validar, habilite em produção com `ATRIO_GMAIL_ENABLED=1`, confirme versão publicada e teste único aprovado. Não importe contatos reais para homologação.
5. O envio usa a Gmail API por HTTPS, sem SMTP. O acesso é revogável na conta Google. O Gmail continua sujeito a limites e ao funcionamento dessa conta.

## Fila e falhas

O SQLite recebe a fila na mesma operação do pagamento; falha de preparação não impede o recebimento. Um worker no mesmo processo envia fora da transação, somente se a configuração foi habilitada. Não requer serviços adicionais. Antes do envio o worker reconfirma o vínculo, consentimento, versão e valores. Mudança/correção cancela uma tentativa pendente desatualizada. Um envio já iniciado externamente pode não ser reversível; a alteração é respeitada nas tentativas seguintes. Uma correção posterior a envio já aceito exige revisão/novo envio manual; não representa um estorno bancário nem uma nova venda.

A API Gmail não oferece idempotência de envio. Por isso, fechamento duplicado não cria novo trabalho, botão repetido reutiliza a chave da solicitação, recebimento HTTP incerto/time-out/interrupção após o início do envio não é reenviado automaticamente. O painel mostra envio aceito, pendente, recusado ou incerto; operador pode verificar a pasta Enviados e confirmar conscientemente uma nova tentativa. Aceito pelo Gmail não significa entrega ou leitura pelo destinatário. Nenhum token, endereço ou conteúdo de recibo é logado pelo worker. A fila armazena metadados e identificadores, não cópias dos corpos de mensagens.

Ao restaurar uma cópia antiga da base, desabilite o envio antes de iniciar o serviço e revise a fila após restaurar. Isso evita reenviar jobs que estavam pendentes na cópia, mas que foram enviados depois.

Documentação: https://developers.google.com/workspace/gmail/api/guides/sending e https://developers.google.com/workspace/gmail/api/auth/scopes.
