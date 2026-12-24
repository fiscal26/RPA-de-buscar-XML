// SPEC 05 (motor fiscal e monitores) - regressões do diagnóstico do papel B, banco (PGlite) + robô (Python) juntos.
// R43 (05-C), R45 (05-E), R46 (05-F), R47 (05-G) e R49 (05-H, tela). Dados fictícios, sem rede.
// O robô roda pelo Python de SPEC05_PYTHON (padrão: python3) dentro de ../robo; sem ele, os testes conjuntos são pulados.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");
const Module = require("node:module");
const ts = require("typescript");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const original = Module._resolveFilename;
Module._resolveFilename = function (name, ...args) {
  return original.call(this, name.startsWith("@/") ? path.resolve(__dirname, "..", name.slice(2)) : name, ...args);
};
require.extensions[".ts"] = (m, file) => m._compile(ts.transpileModule(fs.readFileSync(file, "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText, file);
const { SITUACAO_MONITOR } = require("../lib/monitor.ts");

const schema = fs.readFileSync(path.join(__dirname, "../supabase/schema.sql"), "utf8");
const ROBO = path.join(__dirname, "../../robo");
const PY = process.env.SPEC05_PYTHON || "python3";
const org = "00000000-0000-4000-8000-000000000001";
const MATRIZ = "11222333000181";
const FILIAL = "11222333000262";
const auth = `create schema auth; create table auth.users(id uuid primary key);
  create role anon; create role authenticated; create role service_role bypassrls;
  create function auth.uid() returns uuid language sql stable as $$select null::uuid$$;`;

function dv(c43) { let s = 0, p = 2; for (let i = 42; i >= 0; i--) { s += Number(c43[i]) * p; p = p === 9 ? 2 : p + 1; } const r = s % 11; return r < 2 ? "0" : String(11 - r); }
const chave = (numero, modelo = "65", aamm = "2611", cnpj = MATRIZ, serie = "001") => {
  const b = `24${aamm}${cnpj}${modelo}${serie}${String(numero).padStart(9, "0")}1${String(10000000 + (numero * 7919) % 89999999).slice(-8)}`;
  return b + dv(b);
};

async function banco() {
  const db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(auth);
  await db.exec(schema);
  await db.exec(`insert into organizacoes(id,nome) values('${org}','Escritório A');`);
  return db;
}

function python(codigo, entrada) {
  const r = spawnSync(PY, ["-c", codigo], { cwd: ROBO, input: JSON.stringify(entrada), encoding: "utf8", maxBuffer: 64 << 20 });
  if (r.error || r.status !== 0) throw new Error(`python falhou: ${r.error || ""}\n${r.stderr}`);
  return JSON.parse(r.stdout.trim().split("\n").pop());
}
const temPython = (() => { try { return spawnSync(PY, ["-c", "import nfce, nfe_emitidas, robo_xml"], { cwd: ROBO }).status === 0; } catch { return false; } })();
const conjunto = temPython ? test : test.skip;

const TABELAS = {
  nfce: { monitor: "xml_nfce_monitor", series: "xml_nfce_series", notas: "xml_nfce_notas", pegar: "xml_nfce_pegar_monitor",
          concluir: "xml_nfce_concluir", modelo: "65" },
  emit: { monitor: "xml_nfe_emit_monitor", series: "xml_nfe_emit_series", notas: "xml_nfe_emit_notas", pegar: "xml_nfe_emit_pegar_monitor",
          concluir: "xml_nfe_emit_concluir", modelo: "55" },
};

async function monitor(db, t, { cnpj = MATRIZ, reconsultar = false } = {}) {
  const T = TABELAS[t];
  await db.exec(cert(MATRIZ, "now() + interval '300 days'"));  // A1 vigente da matriz (mesma raiz)
  const id = (await db.query(`insert into ${T.monitor}(org_id,cnpj,nome,uf,cuf,reconsultar,proxima_consulta)
    values ($1,$2,'Loja','RN','24',$3, now() - interval '1 minute') returning id`, [org, cnpj, reconsultar])).rows[0].id;
  await db.query(`insert into ${T.series}(monitor_id,serie,chave_referencia) values ($1,'001',$2)`, [id, chave(1, T.modelo, "2611", cnpj)]);
  return id;
}
const reservar = async (db, t) => (await db.query(`select * from ${TABELAS[t].pegar}('robo-b', 1)`)).rows[0];
const liberar = (db, tabela) => db.exec(`update ${tabela} set status='fila', iniciado_em=null, robo=null, tentativa_id=null,
  proxima_consulta = now() - interval '1 minute'`);

// ============================================================ R43 / 05-C
const PY_R43 = String.raw`
import json, sys
import nfce, nfe_emitidas as ne, nfce_xml_importacao  # noqa
import nfe_svrs_portal as ps
d = json.load(sys.stdin)
emp, tipo, rodada = d["empresa"], d["tipo"], d["rodada"]
emp["series"] = []  # só a fila de documentos interessa aqui (descoberta fora do ensaio)
emp["situacao"] = []
tentadas = []
cliente = nfce.ClienteSvrs(None, intervalo=0, limite=150, dormir=lambda s: None)
if tipo == "nfce":
    def baixar(nota, *a, **k):
        tentadas.append(nota.chave)
        return "PDF da SEFAZ não baixado (falha persistente)"
    nfce.baixar_documentos = baixar
    r = nfce.monitorar(cliente, emp, "/nao/usado", {"rodizio": rodada}, captcha=object())
else:
    def portal(ch):
        tentadas.append(ch)
        return ps.Resultado(problema="falha persistente")
    r = ne.monitorar(ne.ClienteSvrsNfe(None, intervalo=0, limite=150, dormir=lambda s: None), emp, "/nao/usado",
                     {"rodizio": rodada, "pdf": False}, portal=portal)
print(json.dumps({"portal": r.para_portal(), "tentadas": tentadas}))
`;

for (const t of ["nfce", "emit"]) {
  conjunto(`R43 ${t}: 201 documentos pendentes, os 200 primeiros falham sempre -> o 201º é tentado em até 3 reservas`, async () => {
    const db = await banco();
    const T = TABELAS[t];
    const id = await monitor(db, t);
    // 201 autorizadas sem documento; a ordem da fila é emissão desc: a nº 201 (a mais antiga) é a 201ª
    await db.exec(`insert into ${T.notas}(org_id,chave,cnpj,serie,numero,emissao,situacao,situacao_em)
      select '${org}', x.chave, '${MATRIZ}', '001', x.n, now() - interval '10 days' - make_interval(mins => x.n), 'autorizada', now()
        from (values ${Array.from({ length: 201 }, (_, i) => `(${i + 1}, '${chave(i + 1, T.modelo)}')`).join(",")}) x(n, chave)`);
    const alvo = chave(201, T.modelo);
    const naReserva = [], tentadas = [];
    for (let rodada = 0; rodada < 3; rodada++) {
      const r = await reservar(db, t);
      assert.ok(r, `rodada ${rodada}: monitor não reservado`);
      naReserva.push(r.documentos.length);
      if (r.documentos.some(d => d.chave === alvo)) naReserva.push("alvo");
      const saida = python(PY_R43, { tipo: t, rodada, empresa: { ...r, org_id: org } });
      tentadas.push(...saida.tentadas);
      const p = saida.portal;
      const ok = (await db.query(`select ${T.concluir}($1,$2,$3,$4,$5,$6,$7,$8) as n`,
        [id, r.tentativa_id, JSON.stringify(p.series), JSON.stringify(p.notas), p.status, p.mensagem, p.espera_minutos, false])).rows[0].n;
      assert.notEqual(ok, null, "conclusão recusada");
      await liberar(db, T.monitor);
    }
    assert.ok(tentadas.length <= 3 * 30, "orçamento de documentos por rodada excedido");
    assert.ok(tentadas.includes(alvo),
      `201º documento nunca tentado em 3 reservas: itens entregues por reserva ${JSON.stringify(naReserva)} (limite SQL 200), ` +
      `${new Set(tentadas).size} chaves distintas tentadas`);
  });
}

// ============================================================ R45 / 05-E
const RESERVA = { nfce: "xml_nfce_pegar_monitor", emit: "xml_nfe_emit_pegar_monitor", recebidas: "xml_nfe_pegar_monitor" };
const MONITOR = { nfce: "xml_nfce_monitor", emit: "xml_nfe_emit_monitor", recebidas: "xml_nfe_monitor" };
const cert = (cnpj, validade, atualizado = "now()") => `insert into xml_nfse_certificados(org_id,cnpj,nome,pfx_cifrado,senha_cifrada,validade,atualizado_em)
  values ('${org}','${cnpj}','A1 ${cnpj}','v2:${cnpj}','v1:senha',${validade},${atualizado})
  on conflict (org_id,cnpj) do update set validade=excluded.validade, pfx_cifrado=excluded.pfx_cifrado, atualizado_em=excluded.atualizado_em`;

for (const t of ["nfce", "emit", "recebidas"]) {
  test(`R45 ${t}: filial sem certificado usa o da matriz; filial com A1 VENCIDO não pode vencer a matriz válida`, async () => {
    const db = await banco();
    if (t === "recebidas") await db.query(`insert into xml_nfe_monitor(org_id,cnpj,nome,proxima_consulta) values ($1,$2,'Filial', now() - interval '1 minute')`, [org, FILIAL]);
    else await monitor(db, t, { cnpj: FILIAL });
    const pegar = async () => (await db.query(`select * from ${RESERVA[t]}('robo-b', 1)`)).rows[0];
    const falhas = [];
    await db.exec(cert(MATRIZ, "now() + interval '300 days'", "now() - interval '10 days'"));

    // 1. filial sem A1: a matriz vigente atende (controle)
    let r = await pegar();
    assert.equal(r?.certificado_cnpj, MATRIZ, "controle: sem A1 da filial, usa a matriz");
    await liberar(db, MONITOR[t]);

    // 2. entra o A1 da filial, vencido há 1 dia
    await db.exec(cert(FILIAL, "now() - interval '1 day'"));
    r = await pegar();
    if (r?.certificado_cnpj !== MATRIZ) falhas.push(`com filial vencida a reserva entregou ${r?.certificado_cnpj} (esperado matriz vigente ${MATRIZ})`);
    await liberar(db, MONITOR[t]);

    // 3. o robô recusa o vencido e marca 'certificado'; a matriz é renovada -> gatilho reativa -> a reserva seguinte
    await db.exec(`update ${MONITOR[t]} set status='certificado'`);
    await db.exec(cert(MATRIZ, "now() + interval '301 days'"));
    const st = (await db.query(`select status from ${MONITOR[t]}`)).rows[0].status;
    assert.equal(st, "fila", "controle: o gatilho de reativação devolve o monitor à fila");
    await db.exec(`update ${MONITOR[t]} set proxima_consulta = now() - interval '1 minute'`);
    r = await pegar();
    if (r?.certificado_cnpj !== MATRIZ) falhas.push(`depois da reativação a reserva entregou ${r?.certificado_cnpj} (laço: o robô recusa de novo)`);
    await liberar(db, MONITOR[t]);

    // 4. só há o A1 vencido da filial: pendência verdadeira (status 'certificado'), não reserva com A1 inválido
    await db.exec(`delete from xml_nfse_certificados where cnpj='${MATRIZ}'`);
    r = await pegar();
    const fim = (await db.query(`select status from ${MONITOR[t]}`)).rows[0].status;
    if (r || fim !== "certificado") falhas.push(`só com A1 vencido: reservou=${!!r} (${r?.certificado_cnpj}), status=${fim} (esperado: sem reserva, 'certificado')`);
    assert.deepEqual(falhas, []);
  });
}

// ============================================================ R46 / 05-F
const PY_R46 = String.raw`
import json, re, sys
import nfce, nfe_emitidas as ne
d = json.load(sys.stdin)
emp, tipo, receb = d["empresa"], d["tipo"], d["autorizacao"]
emp["series"] = []
class Svrs:
    def post(self, url, data, headers, timeout):
        ch = re.search(r"<chNFe>(\d{44})</chNFe>", data.decode()).group(1)
        class R: status_code = 200
        R.content = (f"<retConsSitNFe><cStat>100</cStat><xMotivo>Autorizado o uso</xMotivo><chNFe>{ch}</chNFe><protNFe><infProt>"
                     f"<chNFe>{ch}</chNFe><dhRecbto>{receb}</dhRecbto><nProt>224260000000001</nProt><cStat>100</cStat>"
                     "</infProt></protNFe></retConsSitNFe>").encode()
        return R
if tipo == "nfce":
    r = nfce.monitorar(nfce.ClienteSvrs(Svrs(), intervalo=0, dormir=lambda s: None), emp, "/nao/usado", {})
else:
    r = ne.monitorar(ne.ClienteSvrsNfe(Svrs(), intervalo=0, dormir=lambda s: None), emp, "/nao/usado", {}, portal=None)
print(json.dumps(r.para_portal()))
`;

for (const t of ["nfce", "emit"]) {
  conjunto(`R46 ${t}: emissão 23h45 do último dia do mês, autorização 00h30 do dia 1; reconsulta só de situação não troca emissão/competência`, async () => {
    const db = await banco();
    const T = TABELAS[t];
    const id = await monitor(db, t, { reconsultar: true });
    const [d] = (await db.query(`select
        (date_trunc('month', now() at time zone 'America/Fortaleza') - interval '15 minutes') at time zone 'America/Fortaleza' as emissao,
        (date_trunc('month', now() at time zone 'America/Fortaleza') + interval '30 minutes') at time zone 'America/Fortaleza' as autorizacao,
        to_char(date_trunc('month', now() at time zone 'America/Fortaleza') - interval '1 day', 'YYMM') as aamm,
        to_char(date_trunc('month', now() at time zone 'America/Fortaleza') - interval '1 day', 'YYYY-MM') as competencia,
        to_char(date_trunc('month', now() at time zone 'America/Fortaleza') + interval '30 minutes', 'YYYY-MM-DD"T"HH24:MI:SS"-03:00"') as receb`)).rows;
    const ch = chave(7, T.modelo, d.aamm);
    const doc = t === "nfce" ? "xml_importacao, pdf_sefaz" : "xml, arquivos";
    await db.query(`insert into ${T.notas}(org_id,chave,cnpj,serie,numero,emissao,autorizacao,situacao,situacao_em,${doc})
      values ($1,$2,$3,'001',7,$4,$5,'autorizada', now() - interval '7 hours', '<nfeProc>original</nfeProc>', true)`,
      [org, ch, MATRIZ, d.emissao, d.autorizacao]);
    const r = await reservar(db, t);
    assert.ok(r.situacao.some(s => s.chave === ch), "pré-condição: a nota entrou na reconsulta manual");
    const p = python(PY_R46, { tipo: t, autorizacao: d.receb, empresa: { ...r, org_id: org } });
    const enviada = p.notas.find(n => n.chave === ch);
    assert.equal(enviada.situacao, "autorizada");
    const n = (await db.query(`select ${T.concluir}($1,$2,$3,$4,$5,$6,$7,$8) as n`,
      [id, r.tentativa_id, JSON.stringify(p.series), JSON.stringify(p.notas), p.status, p.mensagem, p.espera_minutos, p.reconsultado])).rows[0].n;
    assert.notEqual(n, null);
    const col = t === "nfce" ? "xml_importacao" : "xml";
    const [g] = (await db.query(`select emissao = $2::timestamptz as mesma, emissao,
        to_char(emissao at time zone 'America/Fortaleza', 'YYYY-MM') as competencia, ${col} as doc from ${T.notas} where chave = $1`,
      [ch, d.emissao])).rows;
    assert.equal(g.doc, "<nfeProc>original</nfeProc>", "XML original preservado");
    assert.ok(g.mesma && g.competencia === d.competencia,
      `emissão trocada sem XML novo: gravada ${g.emissao.toISOString()} (competência ${g.competencia}, esperado ${d.competencia}); ` +
      `o robô enviou emissao=${enviada.emissao}`);
  });
}

// ============================================================ R47 / 05-G
for (const t of ["nfce", "emit"]) {
  test(`R47 ${t}: janela automática = 48 h desde a AUTORIZAÇÃO (não a emissão); manual = competência atual + 2 anteriores`, async () => {
    const db = await banco();
    const T = TABELAS[t];
    await monitor(db, t);
    await db.exec("begin"); // fixa now() na fronteira exata das 48 h
    // [número, emissão, autorização, deve entrar na reconsulta automática]
    const casos = [
      [1, "47 hours 59 minutes", "47 hours 59 minutes", true],
      [2, "48 hours 1 minute", "48 hours 1 minute", false],
      [3, "72 hours", "24 hours", true],                       // contingência/transmissão tardia: emissão antiga, autorização recente
      [4, "49 hours", "47 hours 59 minutes", true],
      [5, "24 hours", null, true],                             // autorização desconhecida: cai na emissão (interpretação B)
      [6, "72 hours", null, false],
      [7, "72 hours", "48 hours", true],
    ];
    for (const [n, em, au] of casos) {
      await db.query(`insert into ${T.notas}(org_id,chave,cnpj,serie,numero,emissao,autorizacao,situacao,situacao_em,encontrada_em)
        values ($1,$2,$3,'001',$4, now() - $5::interval, now() - $6::interval, 'autorizada', now() - interval '7 hours', now() - interval '7 hours')`,
        [org, chave(n, T.modelo), MATRIZ, n, em, au]);
    }
    const r = await reservar(db, t);
    const na = new Set(r.situacao.map(s => Number(s.numero)));
    const erradas = casos.filter(([n, , , dentro]) => na.has(n) !== dentro)
      .map(([n, em, au, dentro]) => `nº ${n} (emissão -${em}, autorização ${au ? "-" + au : "desconhecida"}): ${dentro ? "ficou FORA" : "entrou"}`);
    await db.exec("rollback");
    assert.deepEqual(erradas, []);
  });

  test(`R47 ${t} (controle): botão manual = competência atual + 2 anteriores, independente da janela de 48 h`, async () => {
    const db = await banco();
    const T = TABELAS[t];
    await monitor(db, t, { reconsultar: true });
    const meses = [[1, 0, true], [2, 1, true], [3, 2, true], [4, 3, false]];
    for (const [n, m] of meses) {
      await db.query(`insert into ${T.notas}(org_id,chave,cnpj,serie,numero,emissao,autorizacao,situacao,situacao_em)
        values ($1,$2,$3,'001',$4, ((date_trunc('month', now() at time zone 'America/Fortaleza') - make_interval(months => $5)) + interval '2 hours') at time zone 'America/Fortaleza',
                null, 'autorizada', now() - interval '1 hour')`, [org, chave(n, T.modelo), MATRIZ, n, m]);
    }
    const na = new Set((await reservar(db, t)).situacao.map(s => Number(s.numero)));
    assert.deepEqual(meses.filter(([n, , dentro]) => na.has(n) !== dentro).map(([n, m]) => `competência atual-${m}`), []);
  });
}

// ============================================================ R49 / 05-H (robô -> banco -> tela)
const PY_R49 = String.raw`
import json, sys, tempfile
sys.path.insert(0, "tests")
from cryptography.hazmat.primitives.asymmetric import rsa
import cripto, robo_xml
from nfe_exemplo import chave, proc_nfe
from test_nfse import _pfx
from test_spec05_repro import AmbienteNsu
privada = rsa.generate_private_key(public_exponent=65537, key_size=2048)
publica = cripto.publica_de(privada)
m = json.load(sys.stdin)
m.update(pfx_cifrado=cripto.cifrar_arquivo(_pfx("PADARIA:" + m["cnpj"]), publica), senha_cifrada=cripto.cifrar("1234", publica),
         pendentes=[{"chave": chave(5), "manifestada": False}])
amb = AmbienteNsu({1: ("procNFe_v4.00.xsd", proc_nfe(1))}, max_nsu=1, ciencia_ilegivel=True)
cfg = {"pastas": {"destino": tempfile.mkdtemp(), "por_escritorio": True}, "monitor_nfe": {"uf_autor": "25"}}
print(json.dumps(robo_xml.executar_monitor(cfg, m, privada, sessao_falsa=amb)))
`;

conjunto("R49: ciência falha (Erro 9) com resumos esperando XML -> a tela do Monitor não pode mostrar 'Em dia'", async () => {
  const db = await banco();
  await db.exec(cert(MATRIZ, "now() + interval '300 days'"));
  await db.query(`insert into xml_nfe_monitor(org_id,cnpj,nome,proxima_consulta) values ($1,$2,'Padaria', now() - interval '1 minute')`, [org, MATRIZ]);
  const r = (await db.query("select * from xml_nfe_pegar_monitor('robo-b', 1)")).rows[0];
  const res = python(PY_R49, { org_id: r.org_id, id: r.id, cnpj: r.cnpj, nome: r.nome, codigo: "15", ciencia: true, ultimo_nsu: 0, org_nome: "Escritório A" });
  assert.match(res.mensagem, /ciência/, "pré-condição: a falha da ciência está na mensagem");
  await db.query("select xml_nfe_concluir($1,$2,$3,$4,$5,$6,$7,$8)",
    [r.id, res.ultimo_nsu, res.max_nsu || 0, JSON.stringify(res.notas), res.status, res.mensagem, res.espera_minutos || 0, r.tentativa_id]);
  const { status, mensagem } = (await db.query("select status, mensagem from xml_nfe_monitor")).rows[0];
  const tela = (SITUACAO_MONITOR[status] ?? SITUACAO_MONITOR.fila).nome;
  assert.notEqual(tela, "Em dia", `degradação invisível: status '${status}' -> '${tela}' com a mensagem '${mensagem}'`);
});
