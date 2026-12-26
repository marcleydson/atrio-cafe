# Átrio Intelligence — protótipo isolado

Exportador independente de indicadores comerciais do Átrio Gestão, compatível com o
esquema observado em `app.py` e `atrio2.py` da main em 21/12/2026.
Não importa Flask, não registra rotas públicas, não altera schema, pedidos, caixa,
webhooks, estoque ou pagamento. A execução é opcional e desativada por padrão.

## Teste local (sem rede ou banco operacional)

```sh
cd intelligence
python -m unittest -v
python atrio_intelligence.py --db /caminho/copia-teste.sqlite --days 7
```

Sem `--publish`, valida o snapshot e não exporta nada. O teste unitário usa SQLite
temporário inteiramente fictício e uma sessão simulada da API Google Sheets.

## Destino privado

Criar uma planilha exclusiva contendo apenas seis abas, na ordem abaixo; não
reutilizar uma planilha com dados manuais. Linha 1 contém os cabeçalhos definidos
em HEADERS. Na aba Controle, A1:B3 deve conter exatamente:
```
campo       valor
schema      atrio-intelligence-v1
ambiente    teste
```
O ambiente de teste nunca será consumido como fonte financeira real. Para futura
produção, criar outra planilha privada, com marcador `producao`, e aprovar o acesso.
Manter compartilhamento restrito. Habilitar a Sheets API no projeto Google Cloud,
usar identidade de serviço dedicada, sem delegação de domínio, e compartilhar
somente a planilha aprovada com essa identidade como editora. Preferir credenciais
de curta duração/identidade federada quando disponíveis. Se for indispensável
uma chave, montar o arquivo de credenciais a partir do armazenamento de segredos
da hospedagem com acesso restrito, nunca no Git, banco, planilha ou chat.

A integração usa Application Default Credentials do Google. Dependência opcional:
```sh
pip install -r requirements-intelligence.txt
```

Configurar no ambiente isolado:
- DATABASE_PATH: apenas cópia SQLite de teste, fora da aplicação operacional.
- ATRIO_INTELLIGENCE_SHEET_ID: ID da planilha exclusiva do ambiente.
- GOOGLE_APPLICATION_CREDENTIALS: caminho do arquivo de credenciais seguro, se necessário.
- ATRIO_INTELLIGENCE_ENABLED=1: habilita envio (não definir antes de aprovar o ambiente).

```sh
python intelligence/atrio_intelligence.py --days 7 --environment teste --publish
```

Executar somente após a identidade e permissões do destino serem verificadas.
O destino deve ser preenchido por um único executor, sem concorrência. O script
valida marcador/ambiente/abas antes de gravar; não cria permissões. Envia uma
única requisição batchUpdate, substituindo dados do intervalo dedicado e removendo
linhas antigas; o carimbo de atualização é atualizado junto com os dados. Não
repete automaticamente escritas cujo resultado seja desconhecido. Erros de rede
não devem impedir o caixa; a rotina é executada fora de Flask.

## Agendamento preparado para Render (branch de desenvolvimento)

A imagem Docker preserva o comando de inicialização original e instala as
dependências de inteligência em um ambiente Python separado. O agendador é
iniciado por uma thread daemon opcional, sem bloquear a inicialização do caixa.
O exportador é chamado em subprocesso isolado de variáveis de ambiente comerciais,
com início 60 segundos após adquirir a trava e novas tentativas a cada 30 minutos
(contados do início da tentativa anterior). Não há garantia de horário de relógio;
reinicializações reiniciam a cadência. Somente uma instância por contêiner é
permitida por trava de arquivo Linux; não executar a rotina manual simultaneamente
nem habilitar em múltiplas réplicas. O disco SQLite precisa estar no mesmo serviço.

A rotina não acessa PagBank, não altera o banco e não registra rotas. O SQLite
usa modo somente leitura, espera de bloqueio de 250 ms e limite de processamento
SQL de aproximadamente 3 segundos; consultas prolongadas abortam. O processo
tem limite total de 120 segundos. Falhas não são repetidas imediatamente e não
imprimem detalhes sensíveis; conferir a data de atualização no Controle.
Uma falha de comunicação pode ocorrer após a escrita efetiva na API: conferir
o carimbo, não presumir que a escrita não ocorreu. Uma nova execução substitui
os intervalos, em vez de acrescentar duplicatas.

Variáveis exigidas para **futura ativação**, nunca inserir valores reais no Git:

- `ATRIO_INTELLIGENCE_ENABLED=1` — ausente ou diferente de 1 = desligado.
- `ATRIO_INTELLIGENCE_ENVIRONMENT` — explicitamente `teste` ou `producao`.
- `DATABASE_PATH` — variável já usada pelo serviço; não alterar.
- `ATRIO_INTELLIGENCE_DB_PATH` — origem explícita. Em teste, outra cópia física
  SQLite, distinta do banco de atendimento (inclusive por hardlink ou symlink).
  Em produção, deve corresponder ao banco operacional configurado.
- `ATRIO_INTELLIGENCE_SHEET_ID` — destino exclusivo compatível com o ambiente.
- `GOOGLE_APPLICATION_CREDENTIALS` — arquivo protegido de identidade dedicada,
  tipo external_account (federada) ou service_account; ADC pessoal é rejeitado.
  Não dar acesso à identidade de teste à planilha real nem à de produção à teste.
  Validar formato e permissões na hospedagem antes de habilitar.

O código não cria credenciais, serviços, planilhas nem permissões no Render.
Para parar a execução futura, remover a flag e reiniciar o serviço conforme
procedimento aprovado; o subprocesso já iniciado pode terminar em até 120 s.
As automações devem rejeitar dados antigos ou inválidos, mesmo que o último
snapshot ainda indique OK. Antes de qualquer ativação, testar em ambiente novo,
com banco fictício, planilha privada TESTE e identidade separada; nunca apontar
a branch para o serviço de testes PagBank nem para o serviço em produção.

## Semântica dos indicadores

- Todos os valores em centavos inteiros de BRL. Dividir por 100 ao exibir.
- Diario: vendas pelo horário de criação do pedido, excluindo cancelados; inclui
  comandas abertas. Recebimentos pela data de cada lançamento em payments, inclusive
  parciais. Ticket é valor das comandas pagas *encerradas* / quantidade delas,
  atribuído à data de encerramento. Não confundir recebimentos com liquidação
  bancária nem somar vendas a recebimentos.
- Produtos: quantidade e custo histórico registrado por produto/dia, sem pedidos
  cancelados. Custo zero/nulo considerado não cadastrado; não calcular margem
  integral do período se houver unidades sem custo. Custo de adicionais, taxas,
  descontos, estornos, despesas e lucro líquido não verificados.
- Horarios: pedidos e vendas pelo horário do pedido, não pelo pagamento.
- Estoque: saldo atual (não histórico); nulo = não controlado.
- Pagamentos: agregado por método conhecido, demais como Outro / revisar.
- Dias sem registros são zeros de registros do banco; não provam que a operação
  estava aberta nem que vendas fora do sistema foram registradas.
- Não exporta identificadores de pedidos/clientes, nomes de clientes, notas,
  tokens, dados bancários ou credenciais. Nomes de produtos são texto literal.
- Janela móvel de até 90 dias, hora local America/Maceio (UTC-3 nas datas atuais).
  Não é arquivo histórico permanente. Não inclui dados da Império Arts.

## Automações (somente após aprovação e teste ponta a ponta)

Não criar novos agendamentos no ChatGPT. Configurar as automações atuais com
o ID privado da planilha de PRODUÇÃO — nunca a demonstração. Antes de ler dados,
validar Controle: schema, ambiente=producao, status=OK, data/hora de atualização
e cobertura do período. Se a atualização tiver mais de 90 minutos, sinalizar
desatualizado; não tratar dados de teste/ausentes como reais e não inventar zeros.
Ler intervalos limitados por metadados, em blocos se necessário.

- Briefing 08h: dia anterior em Diario; saldo atual de Estoque.
- Fechamento 21h30: dia atual em Diario e Pagamentos; indicar se parcial.
- Marketing/boletim segunda: Produtos e Horarios últimos 7 dias vs 7 anteriores.
- Domingo: somar vendas e recebimentos separadamente, ticket ponderado pelo
  total de comandas fechadas, margem somente com custos completos.
- Quarta: verificar Controle, origem, falhas e versões.

## Portão de aprovação

Antes de qualquer merge/deploy: verificar schema real e estado da integração
PagBank, copiar banco de forma segura, conferir totais do relatório do painel,
validar pagamento parcial/cancelamento, testar credenciais e a API real em
planilha de TESTE, validar igualdade de dados antes/depois e testar rollback.
Configurar execução no Render somente depois de aprovada. Para desativar,
remover ATRIO_INTELLIGENCE_ENABLED e reiniciar o serviço de forma controlada; nenhuma
migração precisa ser revertida. A sincronização nunca chama PagBank.
