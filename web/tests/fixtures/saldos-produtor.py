"""Executa os produtores originais sem importar dependências gráficas do robô.
Provedor 2Captcha fictício; transporte HTTP local para o PostgREST nativo do teste.
"""
import ast
import json
import sys
import urllib.request
from pathlib import Path

source = Path(__file__).resolve().parents[3] / 'robo' / 'robo_xml.py'
tree = ast.parse(source.read_text())
portal = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'Portal')
portal.body = [n for n in portal.body if isinstance(n, ast.FunctionDef) and n.name in ('__init__', '_r', 'registrar_saldo')]
functions = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in ('registrar_saldos', 'registrar_uso_meudanfe')]

class Requests:
    RequestException = RuntimeError

    @staticmethod
    def request(method, url, headers, timeout, json=None):
        data = None if json is None else globals()['json'].dumps(json).encode()
        req = urllib.request.Request(url, data=data, method=method, headers={**headers, 'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return type('Resposta', (), {'status_code': r.status, 'text': r.read().decode()})()

ns = {'requests': Requests, 'ContratoPortalIndisponivel': RuntimeError}
exec(compile(ast.Module(body=[portal, *functions], type_ignores=[]), str(source), 'exec'), ns)
url, key, mode = sys.argv[1:]
class Provedor:
    def __init__(self, _): pass
    def saldo(self):
        if mode == 'falha': raise RuntimeError('falha fictícia de contato')
        return 7.0 if mode == 'recuperacao' else 5.0
p = ns['Portal'](url, key)
ns['registrar_saldos'](p, {'monitor_nfce': {'doiscaptcha_chave': 'chave-ficticia'}}, doiscaptcha=Provedor)
print('Produtor original executado:', mode)
