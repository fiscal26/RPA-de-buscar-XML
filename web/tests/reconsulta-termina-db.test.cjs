// Monitores de NF-e emitidas e NFC-e: "consultar de novo" termina, a nota do mês anterior é conferida mais uma vez e nada pago se repete.
const { test, before, after, beforeEach } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const ORG = "00000000-0000-4000-8000-000000000001", ID = "00000000-0000-4000-8000-0000000000a1", CNPJ = "11222333000181", DONO = "00000000-0000-4000-8000-0000000000d1";
const MIGRACAO = fs.readFileSync(require.resolve("../supabase/migrations/20261231150000_reconsulta_termina.sql"), "utf8");
const LIMITE = fs.readFileSync(require.resolve("../supabase/migrations/20261231190000_reconsulta_sem_resposta.sql"), "utf8");
const SCHEMA = fs.readFileSync(require.resolve("../supabase/schema.sql"), "utf8");
const MONITORES = [["NFC-e", "xml_nfce", "65"], ["NF-e emitidas", "xml_nfe_emit", "55"]];
let db;
const linhas = async (sql, p = []) => (await db.query(sql, p)).rows;
const mes = async (atras) => (await linhas("select to_char((now() at time zone 'America/Fortaleza') - make_interval(months => $1), 'YYMM') m", [atras]))[0].m;

before(async () => {
  db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(`create schema auth; create table auth.users(id uuid primary key); create role anon; create role authenticated; create role service_role bypassrls;
    create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('t.uid', true),'')::uuid$$;`);
  await db.exec(SCHEMA);
  await db.exec(MIGRACAO);
  await db.exec(LIMITE);
  await db.exec(`insert into auth.users values('${DONO}'); insert into organizacoes(id,nome) values('${ORG}','A');
    insert into perfis(id,papel) values('${DONO}','admin') on conflict (id) do update set papel='admin';
    insert into xml_nfse_certificados(org_id,cnpj,nome,pfx_cifrado,senha_cifrada) values ('${ORG}','${CNPJ}','M','v2:p','v1:s')`);
});
after(() => db.close());

test("o schema traz a migração", () => assert.ok(SCHEMA.includes(MIGRACAO) && SCHEMA.includes(LIMITE)));

test("o mês anterior é conferido a partir do dia 3, no horário de Fortaleza", async () => {
  const desde = async (agora) => (await linhas("select xml_conferir_desde($1) d", [agora]))[0].d?.toISOString() ?? null;
  assert.equal(await desde("2027-01-03T02:59:59Z"), null, "ainda é dia 2");
  assert.equal(await desde("2027-01-03T03:00:00Z"), "2027-01-03T03:00:00.000Z");
  assert.equal(await desde("2027-01-31T23:00:00Z"), "2027-01-03T03:00:00.000Z");
});

for (const [nome, t, modelo] of MONITORES) {
  const chave = (n, aamm) => `24${aamm}${CNPJ}${modelo}001${String(n).padStart(9, "0")}100000000`.padEnd(44, "0");
  const notas = (de, ate, aamm, campos = "'autorizada', now() - interval '20 days', now() - interval '20 days'") => db.exec(`insert into ${t}_notas(org_id,chave,cnpj,serie,numero,situacao,emissao,situacao_em)
    select '${ORG}', rpad('24${aamm}${CNPJ}${modelo}001' || lpad(n::text, 9, '0') || '100000000', 44, '0'), '${CNPJ}', '001', n, ${campos} from generate_series(${de}, ${ate}) n`);
  const pegar = async () => { await db.exec(`update ${t}_monitor set proxima_consulta = now() - interval '1 minute'`); return (await linhas(`select * from ${t}_pegar_monitor('r', 1)`))[0]; };
  const concluir = async (l, chaves, fim) => assert.notEqual((await linhas(`select ${t}_concluir($1,$2,'[]',$3,'ok','',0,$4) n`, [ID, l.tentativa_id,
    JSON.stringify(chaves.map((c) => ({ chave: c, situacao: "autorizada", situacao_consultada: true }))), fim]))[0].n, null);
  const pedir = async () => { await db.exec(`select set_config('t.uid','${DONO}',false)`); assert.equal((await linhas(`select ${t}_pedir_reconsulta($1) ok`, [ID]))[0].ok, true); };
  const conferirDesde = (valor) => db.exec(`create or replace function public.xml_conferir_desde(p_agora timestamptz) returns timestamptz language sql stable as $$ select ${valor} $$`);

  test(`${nome}`, async (s) => {
    s.beforeEach(async () => {
      await conferirDesde("null::timestamptz");
      await db.exec(`delete from ${t}_monitor; delete from ${t}_notas; insert into ${t}_monitor(id,org_id,cnpj,nome,uf,cuf) values ('${ID}','${ORG}','${CNPJ}','Loja','RN','24');
        insert into ${t}_series(monitor_id,serie,chave_referencia) values ('${ID}','001','${chave(1, "2601")}')`);
    });

    await s.test("consultar de novo passa por todas as notas uma vez e termina", async () => {
      await notas(1, 400, await mes(0));
      await pedir();
      const vistas = [];
      for (let rodada = 1; ; rodada++) {
        assert.ok(rodada <= 3, "não termina");
        const l = await pegar(), lote = l.situacao.slice(0, 150).map((x) => x.chave);
        vistas.push(...lote);
        await concluir(l, lote, l.situacao.length <= 150);
        if (l.situacao.length <= 150) break;
      }
      assert.deepEqual([vistas.length, new Set(vistas).size], [400, 400]);
      const l = await pegar();
      assert.deepEqual([l.reconsultar, l.situacao], [false, []]);
      await concluir(l, [], true);
      await pedir();
      assert.equal((await pegar()).situacao.length, 400, "um pedido novo confere todas de novo");
    });

    await s.test("nota sem resposta da SEFAZ mantém o pedido, só com ela, e a terceira consulta completa o encerra", async () => {
      const estado = async () => (await linhas(`select reconsultar, reconsulta_sem_resposta as vezes from ${t}_monitor`))[0];
      const terminar = async (l, espera, status = "ok") => assert.notEqual((await linhas(`select ${t}_concluir($1,$2,'[]','[]',$3,'',$4,false) n`, [ID, l.tentativa_id, status, espera]))[0].n, null);
      await notas(1, 5, await mes(0));
      await pedir();
      let l = await pegar();
      await concluir(l, l.situacao.filter((x) => x.numero !== 3).map((x) => x.chave), false);
      assert.deepEqual(await estado(), { reconsultar: true, vezes: 1 });
      for (const [espera, status] of [[15, "ok"], [61, "erro"]]) { // lista que continua e SEFAZ fora do ar não gastam as três vezes
        l = await pegar();
        assert.deepEqual(l.situacao.map((x) => x.numero), [3], "só a que ficou sem resposta volta");
        await terminar(l, espera, status);
        assert.deepEqual(await estado(), { reconsultar: true, vezes: 1 });
      }
      await terminar(await pegar(), 0);
      assert.deepEqual(await estado(), { reconsultar: true, vezes: 2 });
      await terminar(await pegar(), 0);
      assert.deepEqual(await estado(), { reconsultar: false, vezes: 0 });
      await pedir();
      l = await pegar();
      assert.equal(l.situacao.length, 5, "o pedido novo começa do zero");
      await concluir(l, l.situacao.map((x) => x.chave), true);
      assert.deepEqual(await estado(), { reconsultar: false, vezes: 0 });
    });

    await s.test("pedir outra vez com o pedido em andamento não recomeça", async () => {
      await notas(1, 10, await mes(0));
      await pedir();
      const l = await pegar();
      await concluir(l, l.situacao.slice(0, 6).map((x) => x.chave), false);
      await pedir();
      assert.equal((await pegar()).situacao.length, 4);
    });

    await s.test("entra no pedido a nota nunca conferida e, sem a data do pedido, todas", async () => {
      await notas(1, 1, await mes(0), "'autorizada', null, null");
      await notas(2, 2, await mes(0), "'autorizada', null, now()");
      await pedir();
      await db.exec(`update ${t}_monitor set reconsultar_em = now() - interval '1 hour'`);
      const l = await pegar();
      assert.deepEqual(l.situacao.map((x) => x.numero), [1]);
      await concluir(l, [], false);
      await db.exec(`update ${t}_monitor set reconsultar_em = null`);
      assert.equal((await pegar()).situacao.length, 2);
    });

    await s.test("aplicar a migração dá data ao pedido que já estava aberto", async () => {
      await db.exec(`update ${t}_monitor set reconsultar = true, reconsultar_em = null`);
      await db.exec(MIGRACAO);
      assert.ok((await linhas(`select reconsultar_em from ${t}_monitor`))[0].reconsultar_em);
    });

    await s.test("a lista cortada não deixa a recente de fora por causa do mês anterior", async () => {
      await notas(1, 600, await mes(1), "'autorizada', null, null");
      await notas(601, 601, await mes(0), "'autorizada', now() - interval '1 hour', now() - interval '7 hours'");
      await db.exec(`update ${t}_notas set encontrada_em = now() - interval '20 days'`);
      await conferirDesde("now() - interval '1 day'");
      const l = await pegar();
      assert.deepEqual([l.situacao.length, l.situacao[0].numero], [500, 601]);
    });

    await s.test("a autorizada do mês anterior é conferida uma vez, depois das recentes", async () => {
      const [atual, anterior, antigo] = [await mes(0), await mes(1), await mes(2)];
      await notas(1, 2, anterior, "'autorizada', null, now() - interval '20 days'");
      await notas(3, 3, anterior, "'autorizada', null, null"); // enviada pelo escritório depois do dia 3: nunca conferida
      await notas(4, 4, anterior, "'cancelada', null, now() - interval '20 days'");
      await notas(5, 5, antigo, "'autorizada', null, now() - interval '20 days'");
      await notas(6, 6, atual, "'autorizada', null, now() - interval '20 days'");
      await notas(7, 7, anterior, "'autorizada', null, now()");
      await notas(8, 8, atual, "'autorizada', now() - interval '1 hour', now() - interval '7 hours'");
      await notas(9, 9, atual, "'pendente', null, null");
      let l = await pegar();
      assert.deepEqual(l.situacao.map((x) => x.numero), [9, 8], "dias 1 e 2: só o de sempre");
      await concluir(l, [], true);
      await conferirDesde("now() - interval '1 day'");
      l = await pegar();
      assert.deepEqual(l.situacao.map((x) => x.numero), [9, 8, 3, 1, 2]);
      await concluir(l, l.situacao.map((x) => x.chave), true);
      assert.deepEqual((await pegar()).situacao, []);
    });
  });
}

test("NFC-e: sem XML de referência, o PDF é lido uma vez; com ele, volta para montar o XML", async () => {
  const c = `24${await mes(0)}${CNPJ}65001000000001100000000`.padEnd(44, "0");
  await db.exec(`delete from xml_nfce_monitor; delete from xml_nfce_notas; insert into xml_nfce_monitor(id,org_id,cnpj,nome,uf,cuf) values ('${ID}','${ORG}','${CNPJ}','Loja','RN','24');
    insert into xml_nfce_series(monitor_id,serie,chave_referencia) values ('${ID}','001','${c}');
    insert into xml_nfce_notas(org_id,chave,cnpj,serie,numero,situacao,situacao_em) values('${ORG}','${c}','${CNPJ}','001',1,'autorizada',now())`);
  const documentos = async () => { await db.exec("update xml_nfce_monitor set status='fila', tentativa_id=null, iniciado_em=null, proxima_consulta=now() - interval '1 minute'");
    return (await linhas("select documentos from xml_nfce_pegar_monitor('r',1)"))[0].documentos.length; };
  assert.equal(await documentos(), 1);
  await db.exec("update xml_nfce_notas set pdf_sefaz=true");
  assert.equal(await documentos(), 0);
  // 30 lidas não ocupam a vez da única que falta
  await db.exec(`insert into xml_nfce_notas(org_id,chave,cnpj,serie,numero,situacao,situacao_em,emissao,pdf_sefaz) select '${ORG}', left('${c}',25) || lpad(n::text,9,'0') || right('${c}',10),
    '${CNPJ}','001',n,'autorizada',now(),now() - make_interval(mins => 100 - n), n < 40 from generate_series(10,40) n`);
  assert.equal(await documentos(), 1);
  await db.exec("delete from xml_nfce_notas where numero > 1");
  await db.exec("update xml_nfce_monitor set xml_referencia='<x/>'");
  assert.equal(await documentos(), 1);
});
