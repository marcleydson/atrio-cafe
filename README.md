# Átrio Café — versão 2.0

**Atenção: as instruções atualizadas estão em INSTALACAO.txt.** O conteúdo
histórico abaixo documenta a arquitetura original e não deve ser usado
como guia de instalação da versão 2.0.

Sistema de cardápio e pedidos com 7 mesas, nome do cliente, comandas acumulativas, painel de preparo, fechamento no balcão e edição de produtos/preços.

## Rodar no computador

1. Instale Python 3.10+.
2. No terminal, dentro desta pasta: `pip install -r requirements.txt`
3. Defina uma senha forte para o painel:
   - macOS/Linux: `export ADMIN_PASSWORD='SUA_SENHA_FORTE'`
   - Windows PowerShell: `$env:ADMIN_PASSWORD='SUA_SENHA_FORTE'`
4. Inicie: `python app.py`
5. Abra `http://127.0.0.1:5000/painel` (e use a senha) e `http://127.0.0.1:5000/mesa/1` para testar pedidos.

## Publicar e gerar QR Codes

Para funcionar nos celulares dos clientes, é necessário hospedar o aplicativo Python com HTTPS, endereço público e **armazenamento persistente** para o arquivo SQLite (`DATABASE_PATH`). A Vercel, na configuração padrão de funções serverless, **não é adequada para manter esse arquivo SQLite local**. Use um serviço de hospedagem Python com disco persistente ou adapte o banco para PostgreSQL gerenciado.

Depois da publicação, cada mesa terá um endereço exclusivo:

- `https://SEU-DOMINIO/mesa/1`
- `https://SEU-DOMINIO/mesa/2`
- ...
- `https://SEU-DOMINIO/mesa/7`

O painel fica em `https://SEU-DOMINIO/painel`. Só gere e imprima os QR Codes definitivos **após** confirmar o domínio final. Para publicação, configure `ADMIN_PASSWORD` e `SECRET_KEY` como variáveis de ambiente e `HTTPS_ONLY=1` se HTTPS estiver ativo. Use `waitress-serve --listen=0.0.0.0:8080 app:app` para servir em produção, ajustando a porta exigida pelo provedor.

## Avisos importantes

- Preços são **provisórios**, definidos apenas para testes.
- O pagamento é presencial. Fechar comanda registra o pagamento e libera a mesa.
- O histórico de preços de pedidos já realizados é preservado mesmo que o cardápio seja alterado.
- Pedidos da mesma mesa são acumulados até o fechamento. O cliente informa o nome em cada pedido.
- Não há integração com Pix, impressora, estoque ou nota fiscal.
- O QR Code identifica a mesa, mas pode ser compartilhado ou acessado de fora do estabelecimento. Antes do uso público, recomenda-se adicionar validação de presença na mesa, limites robustos de requisições e proteção antiabuso.
- Esta é uma **versão inicial para testes**, não um produto auditado para produção. Faça testes de segurança, backup automático, política de retenção de nomes de clientes e configuração de HTTPS antes do uso real.
- Faça backup regular do banco e proteja o acesso ao servidor. A lista de pedidos no painel atualiza a cada 5 segundos.
