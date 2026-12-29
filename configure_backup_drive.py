"""One-time setup on an authorized desktop. Do not run this in Render.

Create a Desktop OAuth client in a dedicated Google Cloud project with Drive
API enabled (Personal mode if offered); grant only drive.file. Credential and
recovery-key files are local and secret, never committed to Git.
"""
import argparse
import base64
import json
import os
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from backup_offsite import SCOPE, TAG, DriveStore


def write_private(path,obj):
    fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    with os.fdopen(fd,'w',encoding='utf-8') as file:
        file.write(json.dumps(obj) if isinstance(obj,dict) else obj)
        file.write('\n')


def authenticate(client,output):
    flow=InstalledAppFlow.from_client_secrets_file(str(client),[SCOPE],autogenerate_code_verifier=True)
    creds=flow.run_local_server(host='127.0.0.1',port=0,open_browser=False,
                                authorization_prompt_message='Abra no navegador deste computador: {url}',
                                success_message='Acesso autorizado. Pode fechar esta página.',
                                access_type='offline',prompt='consent')
    if not creds.refresh_token or (creds.granted_scopes and set(creds.granted_scopes)!={SCOPE}):
        raise ValueError('Permissão restrita ou acesso offline não confirmados')
    record={'type':'authorized_user','client_id':creds.client_id,'client_secret':creds.client_secret,
            'refresh_token':creds.refresh_token,'token_uri':'https://oauth2.googleapis.com/token','scopes':[SCOPE]}
    write_private(output,record)


def prepare(credentials_path,expected_email,environment,config_out,key_out):
    if config_out.exists() or key_out.exists():
        raise ValueError('Não sobrescrever credenciais ou chave de recuperação')
    credentials=json.loads(credentials_path.read_text())
    if credentials.get('type')!='authorized_user' or credentials.get('scopes')!=[SCOPE]:
        raise ValueError('Credencial exclusiva drive.file obrigatória')
    api=build('drive','v3',credentials=Credentials.from_authorized_user_info(credentials,scopes=[SCOPE]),cache_discovery=False)
    about=api.about().get(fields='user(emailAddress),storageQuota(limit,usage)').execute(num_retries=1)
    if about.get('user',{}).get('emailAddress','').casefold()!=expected_email.casefold():
        raise ValueError('Conta Google incorreta')
    storage=about.get('storageQuota',{})
    if 'limit' in storage:
        free=int(storage['limit'])-int(storage.get('usage','0'))
        print('Espaço livre informado pelo Drive:',max(0,free)//(1024*1024),'MiB')
        if free<32*1024*1024:
            raise ValueError('Espaço insuficiente para o teste de envio')
    query=f"trashed=false and mimeType='application/vnd.google-apps.folder' and appProperties has {{key='atrioBackup' and value='{TAG}'}} and appProperties has {{key='environment' and value='{environment}'}}"
    found=api.files().list(q=query,fields='nextPageToken,files(id)',pageSize=100).execute(num_retries=1)
    folders=found.get('files',[])
    if found.get('nextPageToken') or len(folders)>1:
        raise ValueError('Mais de uma pasta de backup encontrada; não escolher automaticamente')
    if folders:
        folder=folders[0]['id']
    else:
        name='Átrio Backup - '+('Teste' if environment=='teste' else 'Produção')
        result=api.files().create(body={'name':name,'mimeType':'application/vnd.google-apps.folder',
                   'appProperties':{'atrioBackup':TAG,'environment':environment}},fields='id').execute(num_retries=1)
        folder=result['id']
    DriveStore(credentials,folder,environment)
    key=base64.b64encode(os.urandom(32)).decode()
    write_private(key_out,key)
    write_private(config_out,{'environment':environment,'credentials':credentials,'folder_id':folder,'recovery_key':key})
    print('Pasta privada verificada:',folder)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    sub=p.add_subparsers(dest='cmd',required=True)
    auth=sub.add_parser('authorize')
    auth.add_argument('--client',type=Path,required=True)
    auth.add_argument('--output',type=Path,required=True)
    prep=sub.add_parser('prepare')
    prep.add_argument('--credentials',type=Path,required=True)
    prep.add_argument('--expected-email',required=True)
    prep.add_argument('--environment',choices=['teste','producao'],required=True)
    prep.add_argument('--config-out',type=Path,required=True)
    prep.add_argument('--key-out',type=Path,required=True)
    args=p.parse_args()
    try:
        if args.cmd=='authorize':authenticate(args.client,args.output)
        else:prepare(args.credentials,args.expected_email,args.environment,args.config_out,args.key_out)
    except Exception:
        print('Configuração não concluída; nenhum segredo exibido.')
        raise SystemExit(1)
