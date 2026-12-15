"""Inicialização local interativa: senha nunca gravada em texto puro."""
import os
import getpass
import socket
import webbrowser
import threading
from pathlib import Path

os.chdir(Path(__file__).resolve().parent)
password=os.environ.get('ADMIN_PASSWORD') or getpass.getpass('Senha administrativa (mínimo 8 caracteres): ')
if len(password)<8:
    raise SystemExit('Escolha uma senha com pelo menos 8 caracteres.')
os.environ['ADMIN_PASSWORD']=password
with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
    try:
        sock.connect(('192.0.2.1',80))
        ip=sock.getsockname()[0]
    except OSError:
        ip='127.0.0.1'
print('Painel: http://127.0.0.1:5000/painel')
print(f'Cardápio na rede: http://{ip}:5000/mesa/1')
print('Mantenha esta janela aberta. Ctrl+C para encerrar.')
from app import app
from waitress import serve
threading.Timer(2,lambda:webbrowser.open('http://127.0.0.1:5000/painel')).start()
serve(app,host='0.0.0.0',port=5000)
