"""Spec 06, R30/R31: migração de ZIP antigo interrompida, manual e automática; duas fontes de mesmo
tamanho e conteúdo diferente; desconhecidos preservados. Oráculo próprio: multiconjunto de bytes antes e depois. Dados fictícios."""
import hashlib
import io
import json
import pathlib
import zipfile
from collections import Counter
from pathlib import Path

import pytest

import arquivos
from test_arquivos import ALVO_SAIDA, CTX, EMPRESA, OUTRA, DriveFalso  # noqa: F401
from armazenamento import ContextoArmazenamento, abrir_empresa
from util import IE_EMPRESA, nfe


class Queda(BaseException):
    pass


def zstored(*notas: bytes) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_STORED) as z:
        for i, n in enumerate(notas):
            zi = zipfile.ZipInfo(f"n{i}.xml", date_time=(2026, 11, 1, 0, 0, 0))
            z.writestr(zi, n)
    return b.getvalue()


def nota(n, valor):  # valores de mesma largura: mesmo tamanho, conteúdo diferente
    return nfe(EMPRESA, OUTRA, n, data="2026-11-15", ie_emit=IE_EMPRESA, valor=valor)


DESCONHECIDOS = {"leia-me.txt": b"anotacao do operador", "planilha.xlsx": b"PK\x03\x04xlsx", "NF-e Saida 2026-11.zip.bak": b"bak",
                 "outro nome.zip": None, ".~lock#": b"lock", "aviso do sistema.txt": b"aviso"}


def _foto(raiz: Path) -> dict[str, bytes]:
    return {p.relative_to(raiz).as_posix(): p.read_bytes() for p in raiz.rglob("*") if p.is_file()}


def _zips(foto: dict[str, bytes]) -> Counter:
    return Counter(hashlib.sha256(d).hexdigest() for c, d in foto.items() if c.endswith((".zip", ".xml", ".gz")))


def _cair_no_rename(monkeypatch, qual: int):
    original, n = pathlib.Path.rename, [0]

    def rename(self, alvo):
        n[0] += 1
        if n[0] == qual:
            raise Queda("processo morto")
        return original(self, alvo)
    monkeypatch.setattr(pathlib.Path, "rename", rename)
    return lambda: monkeypatch.setattr(pathlib.Path, "rename", original)


# ---------------------------------------------------------------- manual, sem Drive
@pytest.mark.parametrize("cai", [1, 2, 3])
def test_manual_interrompida_retoma_sem_perder_nem_repetir(tmp_path, monkeypatch, cai):
    import mover_zips_antigos as m
    raiz = tmp_path / "arq"
    mes = raiz / "Escritorio" / "Arquivos baixados" / "015-Padaria" / "112026"
    tipo = mes / "NF-e Saida - R$ 30,00"
    (tipo / "PDF").mkdir(parents=True)
    (tipo / "PDF" / "x.pdf").write_bytes(b"%PDF")
    z1, z2, z3, z4 = (zstored(nota(1, v)) for v in (10, 20, 30, 40))
    assert len({len(z) for z in (z1, z2, z3, z4)}) == 1 and len({z1, z2, z3, z4}) == 4  # mesmo tamanho, conteúdo diferente
    (mes / "NF-e Saida 2026-11.zip").write_bytes(z4)  # já há outro, de mesmo nome e tamanho, na competência
    (tipo / "NF-e Saida 2026-11.zip").write_bytes(z1)
    (tipo / "NF-e Saida 2026-11 (2).zip").write_bytes(z2)
    (tipo / "NF-e Saida 2026-11 (3).zip").write_bytes(z3)
    (tipo / "NF-e Saida 2026-11 (4).zip").write_bytes(z4)  # cópia idêntica ao que já está na competência
    for nome, dados in DESCONHECIDOS.items():
        if dados is not None:
            (tipo / nome).write_bytes(dados)
    antes = _foto(raiz)
    volta = _cair_no_rename(monkeypatch, cai)
    with pytest.raises(Queda):
        m.main([str(raiz), "--mover"])
    volta()
    assert m.main([str(raiz), "--mover"]) == 0
    assert m.main([str(raiz), "--mover"]) == 0  # repetir não muda nada
    depois = _foto(raiz)
    # oráculo: todo conteúdo distinto continua existindo uma vez; só a cópia idêntica sumiu
    assert set(_zips(depois)) == set(_zips(antes)) and all(v == 1 for v in _zips(depois).values()), _zips(depois)
    na_comp = {c.rsplit("/", 1)[-1]: d for c, d in depois.items() if c.count("/") == 4}
    assert sorted(hashlib.sha256(d).hexdigest() for d in na_comp.values()) == sorted(hashlib.sha256(z).hexdigest() for z in (z1, z2, z3, z4))
    assert na_comp["NF-e Saida 2026-11.zip"] == z4  # o que já estava não foi sobrescrito
    for nome, dados in DESCONHECIDOS.items():
        if dados is not None:
            assert depois[(tipo / nome).relative_to(raiz).as_posix()] == dados, nome
    assert depois[(tipo / "PDF" / "x.pdf").relative_to(raiz).as_posix()] == b"%PDF"


def test_manual_controle_sem_queda(tmp_path):
    import mover_zips_antigos as m
    raiz = tmp_path / "arq"
    tipo = raiz / "E" / "Arquivos baixados" / "015-Padaria" / "112026" / "NF-e Saida - R$ 10,00"
    tipo.mkdir(parents=True)
    (tipo / "NF-e Saida 2026-11.zip").write_bytes(zstored(nota(1, 10)))
    (tipo / "leia-me.txt").write_bytes(b"x")
    assert m.main([str(raiz), "--mover"]) == 0
    assert (tipo.parent / "NF-e Saida 2026-11.zip").is_file() and (tipo / "leia-me.txt").read_bytes() == b"x"


# ---------------------------------------------------------------- manual, com Drive, queda em cada ponto
def _cena_drive(tmp_path, monkeypatch, n=3):
    import mover_zips_antigos as m
    raiz, nuvem = tmp_path / "local", tmp_path / "nuvem"
    drive = DriveFalso(nuvem)
    monkeypatch.setattr(m, "_rclone", drive)
    org = "00000000-0000-4000-8000-000000000001"
    monkeypatch.setattr(m.suspensos_banco, "ativo_agora", lambda id_, config: id_ == org)
    rel = Path(m.PASTA_CONTEXTOS) / "portal" / f"org_{org}" / "sefaz_pb" / "015-Padaria" / "112026"
    dados = [zstored(nota(1, v)) for v in (10, 20, 30)][:n]
    antigos = [rel / "NF-e Saida - R$ 10,00" / ("NF-e Saida 2026-11.zip" if i == 0 else f"NF-e Saida 2026-11 ({i + 1}).zip")
               for i in range(n)]
    for base in (raiz, nuvem):
        for a, d in zip(antigos, dados):
            (base / a).parent.mkdir(parents=True, exist_ok=True)
            (base / a).write_bytes(d)
    (raiz / rel / "NF-e Saida - R$ 10,00" / "leia-me.txt").write_bytes(b"op")
    return m, raiz, nuvem, drive, rel, dados


def _onde_cai(m, drive, monkeypatch, ponto, qual):
    if ponto == "anotar":
        original, n = m.Pendencias.anotar, [0]

        def anotar(self, *a):
            original(self, *a)
            n[0] += 1
            if n[0] == qual:
                raise Queda
        monkeypatch.setattr(m.Pendencias, "anotar", anotar)
        return lambda: monkeypatch.setattr(m.Pendencias, "anotar", original)
    if ponto == "rename":
        return _cair_no_rename(monkeypatch, qual)
    original, n = drive.__class__.__call__, [0]

    def chamada(self, *args):
        if args[0] == ponto:
            n[0] += 1
            if n[0] == qual:
                if ponto == "moveto":  # depois do efeito: o Drive moveu, a resposta não chegou
                    original(self, *args)
                raise Queda
        return original(self, *args)
    monkeypatch.setattr(drive.__class__, "__call__", chamada)
    return lambda: monkeypatch.setattr(drive.__class__, "__call__", original)


@pytest.mark.parametrize("ponto,qual", [("anotar", 1), ("anotar", 2), ("rename", 2), ("moveto", 1), ("moveto", 2),
                                         ("lsjson", 1), ("lsjson", 3), ("lsjson", 6)])
def test_manual_drive_interrompida_converge(tmp_path, monkeypatch, ponto, qual):
    m, raiz, nuvem, drive, rel, dados = _cena_drive(tmp_path, monkeypatch)
    args = [str(raiz), "--mover", "--drive", "gdrive:RPA"]
    volta = _onde_cai(m, drive, monkeypatch, ponto, qual)
    with pytest.raises(Queda):
        m.main(args)
    volta()
    codigos = [m.main(args) for _ in range(3)]
    assert codigos[-1] == 0, codigos
    loc, nuv = _foto(raiz / rel), _foto(nuvem / rel)
    zl = {c: d for c, d in loc.items() if c.endswith(".zip")}
    zn = {c: d for c, d in nuv.items() if c.endswith(".zip")}
    assert zl == zn, (sorted(zl), sorted(zn))  # Drive igual ao servidor
    assert all("/" not in c for c in zl), sorted(zl)  # todos na competência
    assert sorted(zl.values()) == sorted(dados)  # nenhum perdido nem repetido
    assert loc["NF-e Saida - R$ 10,00/leia-me.txt"] == b"op"
    assert not (raiz.parent / m.PENDENCIAS).exists()
    assert not [p for p in nuvem.rglob("*") if p.suffix == ".json"]


def test_manual_drive_controle(tmp_path, monkeypatch):
    m, raiz, nuvem, drive, rel, dados = _cena_drive(tmp_path, monkeypatch)
    assert m.main([str(raiz), "--mover", "--drive", "gdrive:RPA"]) == 0
    assert sorted(d for c, d in _foto(nuvem / rel).items() if "/" not in c) == sorted(dados)


# ---------------------------------------------------------------- automática (salvar_originais), queda no meio
@pytest.mark.parametrize("cai", [1, 2])
def test_automatica_interrompida_e_fontes_de_mesmo_tamanho(tmp_path, monkeypatch, cai):
    with abrir_empresa(tmp_path, CTX) as empresa:
        mes = empresa / "112026"
        tipo = mes / "NF-e Saida - R$ 30,00"
        tipo.mkdir(parents=True)
        z1, z2, z3 = zstored(nota(1, 10)), zstored(nota(2, 20)), zstored(nota(3, 30))
        zx = zstored(nota(9, 90))  # já na competência, mesmo nome do legado
        assert len({len(z) for z in (z1, z2, z3, zx)}) == 1
        (mes / "NF-e Saida 2026-11.zip").write_bytes(zx)
        (tipo / "NF-e Saida 2026-11.zip").write_bytes(z1)
        (tipo / "NF-e Saida 2026-11 (2).zip").write_bytes(z2)
        estranho = zstored(nfe(OUTRA, EMPRESA, 7, data="2026-11-15"))  # nota de outra empresa: não é do alvo
        (tipo / "NF-e Saida 2026-11 (3).zip").write_bytes(estranho)
        for nome, d in DESCONHECIDOS.items():
            if d is not None:
                (tipo / nome).write_bytes(d)
        volta = _cair_no_rename(monkeypatch, cai)
        with pytest.raises(Queda):
            arquivos.salvar_originais([("novo.zip", z3)], empresa, ALVO_SAIDA, "nfe_saida", "2026-11")
        volta()
        r = arquivos.salvar_originais([("novo.zip", z3)], empresa, ALVO_SAIDA, "nfe_saida", "2026-11")
        r2 = arquivos.salvar_originais([("novo.zip", z3)], empresa, ALVO_SAIDA, "nfe_saida", "2026-11")
        comp = {p.name: p.read_bytes() for p in mes.iterdir() if p.is_file()}
        assert sorted(comp.values()) == sorted([z1, z2, z3, zx]), sorted(comp)
        assert comp["NF-e Saida 2026-11.zip"] == zx
        assert (r["notas"], r["valor"]) == (4, 150.0) and (r2["notas"], r2["valor"]) == (4, 150.0), (r, r2)
        pasta_tipo = Path(r["pasta"])
        for nome, d in DESCONHECIDOS.items():
            if d is not None:
                achados = [p for p in mes.rglob(nome)]
                assert [p.read_bytes() for p in achados] == [d], (nome, achados)
        assert (pasta_tipo / "NF-e Saida 2026-11 (3).zip").read_bytes() == estranho  # de outra empresa: fica
        assert pasta_tipo.parent == mes


def test_automatica_controle(tmp_path):
    with abrir_empresa(tmp_path, CTX) as empresa:
        tipo = empresa / "112026" / "NF-e Saida - R$ 10,00"
        tipo.mkdir(parents=True)
        z1 = zstored(nota(1, 10))
        (tipo / "NF-e Saida 2026-11.zip").write_bytes(z1)
        r = arquivos.salvar_originais([("novo.zip", zstored(nota(2, 20)))], empresa, ALVO_SAIDA, "nfe_saida", "2026-11")
        assert (r["notas"], r["valor"]) == (2, 30.0)
        assert (empresa / "112026" / "NF-e Saida 2026-11.zip").read_bytes() == z1
