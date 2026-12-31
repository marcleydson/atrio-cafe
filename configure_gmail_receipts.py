"""Run once on the owner's Windows/notebook, never in Render.

Install google-auth-oauthlib in an isolated venv; use a separate Desktop OAuth
client with the Gmail API enabled and personal mode. No messages are sent.
"""
import argparse
import json
import os
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPE='https://www.googleapis.com/auth/gmail.send'


def authorize(client, output, sender):
    if output.exists():
        raise ValueError('O arquivo secreto já existe.')
    if not sender or '\n' in sender or '\r' in sender or '@' not in sender:
        raise ValueError('Informe a conta Gmail.')
    flow=InstalledAppFlow.from_client_secrets_file(str(client),[SCOPE],autogenerate_code_verifier=True)
    creds=flow.run_local_server(host='127.0.0.1',port=0,open_browser=True,
        authorization_prompt_message='Abra e autorize a conta Gmail na janela do navegador.',
        success_message='Autorização concluída. Pode fechar esta janela.',
        access_type='offline',prompt='consent select_account',login_hint=sender)
    if not creds.refresh_token or (creds.granted_scopes and set(creds.granted_scopes)!={SCOPE}):
        raise ValueError('Autorização restrita ou acesso offline não confirmados.')
    config={'schema':'atrio-gmail-v1','sender':sender,'scopes':[SCOPE],
            'client_id':creds.client_id,'client_secret':creds.client_secret,'refresh_token':creds.refresh_token}
    fd=os.open(output,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w',encoding='utf-8') as file:
        json.dump(config,file)
        file.write('\n')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--client',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--sender',required=True)
    args=parser.parse_args()
    try:
        authorize(args.client,args.output,args.sender)
    except Exception:
        print('Autorização não concluída. Nenhuma credencial exibida; nenhum e-mail enviado.')
        raise SystemExit(1)
    print('Arquivo secreto criado localmente. Não o compartilhe em mensagens; nenhum e-mail enviado.')
