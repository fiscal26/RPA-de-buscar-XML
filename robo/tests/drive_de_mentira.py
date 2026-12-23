"""Um Drive em memória com as regras que importam: identificador reservado, arquivos de mesmo nome na mesma pasta, lixeira,
exclusão definitiva e conflito quando o identificador já foi usado. E o mesmo Drive atrás de HTTP, para o adaptador real."""
from __future__ import annotations

import hashlib
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

PASTA = "application/vnd.google-apps.folder"


class DriveDeMentira:
    def __init__(self):
        self.f: dict[str, dict] = {}
        self.usados: set[str] = set()
        self.n = 0

    # ------------------------------------------------------------------ o que o robô usa
    def novos_ids(self, quantos):
        self.n += quantos
        return [f"id{self.n - i}" for i in range(quantos)]

    def ver(self, id_):
        f = self.f.get(id_)
        return f and {"id": id_, "nome": f["nome"], "md5": "" if f["pasta"] else hashlib.md5(f["dados"]).hexdigest(),
                      "lixeira": self._na_lixeira(id_), "pais": [f["pai"]]}

    def _na_lixeira(self, id_):
        """Como no Drive: apagar a pasta põe na lixeira tudo o que está dentro dela."""
        while id_ in self.f:
            if self.f[id_]["lixeira"]:
                return True
            id_ = self.f[id_]["pai"]
        return False

    def listar(self, pasta, nome="", so_pastas=False):
        return [self.ver(i) for i, f in self.f.items() if f["pai"] == pasta and not self._na_lixeira(i)
                and nome in ("", f["nome"]) and (f["pasta"] or not so_pastas)]

    def baixar(self, id_):
        return self.f[id_]["dados"] if id_ in self.f else None

    def criar(self, id_, nome, pasta, dados, e_pasta=False):
        if id_ in self.usados:
            return False
        self.usados.add(id_)
        self.f[id_] = {"nome": nome, "pai": pasta, "dados": dados, "pasta": e_pasta, "lixeira": False}
        return True

    def criar_pasta(self, id_, nome, pai):
        return self.criar(id_, nome, pai, b"", True)

    def atualizar(self, id_, dados):
        self.f[id_]["dados"] = dados

    def lixeira(self, id_):
        self.f[id_]["lixeira"] = True

    # ------------------------------------------------------------------ o que o teste e o escritório usam
    def caminho(self, id_) -> str:
        """Vazio se o arquivo ou uma pasta acima dele não está à vista."""
        partes = []
        while id_ != "root":
            f = self.f.get(id_)
            if f is None or f["lixeira"]:
                return ""
            partes.append(f["nome"])
            id_ = f["pai"]
        return "/".join(reversed(partes))

    def arvore(self) -> dict[str, list[bytes]]:
        saida: dict[str, list[bytes]] = {}
        for i, f in self.f.items():
            if not f["pasta"] and (caminho := self.caminho(i)):
                saida.setdefault(caminho, []).append(f["dados"])
        return saida

    def achar(self, trecho) -> str:
        [id_] = [i for i in self.f if trecho in self.caminho(i).split("/")[-1:]]
        return id_

    def pastas(self, caminho) -> str:
        pai = "root"
        for nome in caminho.split("/"):
            iguais = [f["id"] for f in self.listar(pai, nome, True)]
            if not iguais:
                iguais = self.novos_ids(1)
                self.criar_pasta(iguais[0], nome, pai)
            pai = iguais[0]
        return pai


class DrivePorHttp:
    """API v3 mínima. `falhas`: códigos devolvidos aos próximos pedidos. `pagina`: tamanho da página da busca."""

    def __init__(self, drive: DriveDeMentira):
        self.drive, self.falhas, self.pagina, self.token, self.pedidos = drive, [], 2, "ficticio", []
        self.envios: dict[str, dict] = {}
        servidor = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _tratar(self):
                tamanho = int(self.headers.get("Content-Length") or 0)
                corpo = self.rfile.read(tamanho)
                if len(corpo) < tamanho:  # envio cortado: como no Drive, nada muda
                    self.close_connection = True
                    return
                url = urlsplit(self.path)
                servidor.pedidos.append((self.command, url.path))
                if servidor.falhas and (codigo := servidor.falhas.pop(0)):
                    return self._responder(codigo, {})
                if url.path.startswith("/envio/"):
                    return self._responder(*servidor._concluir(url.path, corpo))
                if self.headers.get("Authorization") != f"Bearer {servidor.token}":
                    return self._responder(401, {})
                self._responder(*servidor._api(self.command, url.path, {k: v[0] for k, v in parse_qs(url.query).items()}, corpo))

            do_GET = do_POST = do_PATCH = do_PUT = _tratar

            def _responder(self, codigo, corpo, cabecalhos=None):
                dados = corpo if isinstance(corpo, bytes) else json.dumps(corpo).encode()
                self.send_response(codigo)
                for k, v in (cabecalhos or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(dados)))
                self.end_headers()
                self.wfile.write(dados)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    @staticmethod
    def _json(v):
        return {"id": v["id"], "name": v["nome"], "md5Checksum": v["md5"], "trashed": v["lixeira"], "parents": v["pais"]}

    def _api(self, metodo, caminho, q, corpo):
        d = self.drive
        if caminho == "/drive/v3/files/generateIds":
            return 200, {"ids": d.novos_ids(int(q["count"]))}
        if caminho.startswith("/upload/"):
            envio = {**json.loads(corpo), "alvo": caminho.removeprefix("/upload/drive/v3/files").strip("/")}
            if envio.get("id") in d.usados:
                return 409, {}
            chave = f"/envio/{len(self.envios)}"
            self.envios[chave] = envio
            return 200, {}, {"Location": f"{self.url}{chave}"}
        if caminho == "/drive/v3/files" and metodo == "POST":
            c = json.loads(corpo)
            assert c["mimeType"] == PASTA
            return (200, {}) if d.criar_pasta(c["id"], c["name"], c["parents"][0]) else (409, {})
        if caminho == "/drive/v3/files":
            pai = re.match(r"'(.+?)' in parents and trashed=false", q["q"])[1]
            nome = re.search(r"name='((?:[^'\\]|\\.)*)'", q["q"])
            achados = d.listar(pai, re.sub(r"\\(.)", r"\1", nome[1]) if nome else "", "mimeType=" in q["q"])
            inicio = int(q.get("pageToken", 0))
            fim = inicio + self.pagina
            return 200, {"files": list(map(self._json, achados[inicio:fim])), **({"nextPageToken": str(fim)} if fim < len(achados) else {})}
        id_ = caminho.rsplit("/", 1)[-1]
        if id_ not in d.f:
            return 404, {}
        if metodo == "PATCH":
            assert json.loads(corpo) == {"trashed": True}
            d.lixeira(id_)
        return 200, d.baixar(id_) if q.get("alt") == "media" else self._json(d.ver(id_))

    def _concluir(self, chave, corpo):
        e = self.envios.pop(chave)
        if e["alvo"]:
            self.drive.atualizar(e["alvo"], corpo)
            return 200, {}
        return (200, {}) if self.drive.criar(e["id"], e["name"], e["parents"][0], corpo) else (409, {})
