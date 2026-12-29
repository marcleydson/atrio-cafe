# Revisão de desempenho e segurança (homologação)

Base: main f89990d; separada do backup externo PR #14. **Não publicar antes de validação de restauração externa e testes completos.**

- Capas e galerias públicas são URLs imutáveis (miniatura WebP e visualização maior). Originais continuam no SQLite; exportação offline continua com imagens incorporadas. Cache de conversões temporário limitado a 12 entradas, sem novo recurso pago. O catálogo passa a revalidar com ETag; a atualização após pedido não retransfere fotos.
- HSTS inicial de 24 horas só on-line; DENY, nosniff, referrer-policy; CSP aplicada para frame, objeto e base. Política CSP mais restritiva para scripts em modo report-only, até eliminar/testar os scripts inline. Não alegar CSP estrita já aplicada.
- Proteção de pedidos: carrinho em sessionStorage por mesa, até duas horas, sem nome/observações; revisão de disponibilidade e preço na restauração. Idempotência com chave aleatória e hash, verificação de duplicata antes de alterar estoque, recuperação de resposta perdida com chave + QR. Limite adicional de eventos por mesa; QR impresso permanece fixo, portanto não comprova presença física.
- Aviso geral de 18+ para bebidas alcoólicas. Verificação de idade segue no atendimento.
- `review_catalog.py` revisa grafias literais em **modo somente leitura por padrão**. Executar `python review_catalog.py /data/atrio.db` apenas depois de autorização/acesso; confirmar diff. `--apply` altera exclusivamente produto atual, com auditoria, só após backup e revisão. Não corrige histórico de venda.
- Não adicionar alérgenos ou opções de sabor sem confirmação real do cadastro/fornecedores. Não criar nem cancelar pedidos em produção.

## Testes e publicação

- `python test_catalog_review.py` usa banco temporário e imagens fictícias.
- `python check_atendimento.py`, `python test_team_mixed.py`, `python test_backups.py`: regressões sintéticas.
- Teste mobile: preparar Chromium/Playwright e servidor **isolado** com `ATRIO_TEST=1`, senha de teste, banco novo em diretório temporário, porta 8765. Rodar `ATRIO_SYNTHETIC_ONLY=1 node test_cart_browser.cjs`. O download do navegador falhou HTTP 403 nesta sessão; ainda requer execução real.
- Testes antigos `test_atrio.py` já falham no logo e rota de equipe descontinuada; não relacionados a este patch.
- Após backup externo comprovado, incorporar main atual (incluindo PR #14 se aprovada), resolver Dockerfile com ambas as cópias, executar todos os testes em homologação, checar telas e imagens com dados fictícios. Publicar após fechamento; conferir tamanho do JSON, carga de miniaturas, cache, estoque, painel, relatórios e sincronização Intelligence. Não usar dados reais para simular vendas.
