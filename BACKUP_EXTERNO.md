# Átrio — backup externo (Google Drive)

## Política
- Backup SQLite nativo a partir de conexão somente leitura (inclui dados em WAL).
- Cópia externa diária após 20h30 (America/Maceio), compactada e criptografada
  com AES-256-GCM, autenticada por hash SHA-256 e baixada/restaurada em arquivo
  temporário para validar a integridade do SQLite. Teste adicional de uma cópia
  histórica semanalmente em local isolado, sem substituir o banco ativo.
- Até 14 dias distintos de cópias diárias verificadas no Drive; apagar somente
  arquivos criados pela integração, com identificação válida e na pasta exclusiva.
- Retenção horária no disco cai de 24 para 2 **somente após** o sucesso real do
  backup externo. Se confirmação for ausente ou mais antiga que 36 horas,
  volta ao limite de até 24, sempre com reserva de espaço.
- Cópias de migração e manuais estão fora da retenção; nenhuma mudança em
  cardápio, pedidos, pagamentos, PagBank ou Intelligence.

## Homologação e ativação
1. Crie projeto Google Cloud exclusivo, habilite Google Drive API e crie cliente
   OAuth para Desktop. Use Personal mode, se oferecido. Solicite unicamente
   `https://www.googleapis.com/auth/drive.file`, não acesso integral ao Drive.
2. Em um computador autorizado, instale os requisitos de backup (e
   `google-auth-oauthlib>=1.2,<2`). Rode a preparação em uma pasta privada fora
   do repositório, com os arquivos de credenciais baixados pelo dono:
   `python configure_backup_drive.py authorize --client cliente.json --output oauth.json`.
   O fluxo de consentimento redireciona para o listener local, pede acesso offline;
   o arquivo oauth.json é secreto, jamais deve ser enviado pelo chat.
3. `python configure_backup_drive.py prepare --credentials oauth.json --expected-email SUA_CONTA --environment teste --config-out teste.json --key-out teste.key`.
   Cria pasta dedicada privada e separada de produção; confirme a capacidade.
4. Rode `python backup_offsite.py backup --config teste.json --db banco-ficticio.db --state estado-teste.json --day AAAA-MM-DD --environment teste`.
   Confirme o upload real, download, autenticação e restauração; os dados devem
   ser fictícios. Não copie o banco ativo nesta etapa.
5. Após homologação, prepare uma pasta distinta com `--environment producao`.
   Guarde a chave `producao.key` separada do Drive e do servidor (HD externo
   criptografado ou cofre pessoal); sem a chave não será possível recuperar.
   Faça cópia segura e confira que o dono tem recuperação independente antes de
   ativar. Não coloque a chave em Git, Drive, logs ou texto de chat.
6. Adicione o arquivo JSON de produção a **Secret Files do serviço existente**
   como `atrio-offsite.json`; a variável `ATRIO_OFFSITE_ENABLED=1` ativa o worker
   (sem credencial adequada ele falha fechado). Não modifique as demais variáveis,
   chaves de Intelligence ou PagBank; não crie serviço pago.
7. Um novo deploy do app lê os segredos. A rotina só reduz retenção ao gravar
   marcador de cópia externa já baixada e restaurada, e só opera em /data/atrio.db.
   Valide logs, próximo ciclo, espaço e pasta privada. Nunca simule venda real.

## Recuperação sem substituir operação
Baixe manualmente um arquivo .db.gz.aes do Drive, com a chave guardada fora do
servidor e os requisitos de backup instalados em outro computador:
`python backup_offsite.py restore --file backup.db.gz.aes --key-file producao.key --output restaurado.db`.
Saída exige caminho novo, autentica antes de descompactar, valida a integridade
do SQLite e não substitui arquivos. Valide o app com o banco em instalação
separada, sem integração PagBank ou sync Intelligence e sem iniciar produção.
