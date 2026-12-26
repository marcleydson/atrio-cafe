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
não devem impedir o caixa; a rotina é executada fora de Flask. Recomenda-se
executar a cada 30 minutos com trava de instância única, caso o plano do Render
e o acesso local ao disco persistente permitam (a validar). Não executar cron em
outro serviço sem acesso autorizado ao banco; não publicar o banco na internet.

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
remover ATRIO_INTELLIGENCE_ENABLED e cancelar a execução agendada; nenhuma
migração precisa ser revertida. A sincronização nunca chama PagBank.
