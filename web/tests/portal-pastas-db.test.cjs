// Spec 03, passo 5: quem confirma o nome da pasta, o que o banco recusa, quem vê e quem escolhe a versão que vale. Dados fictícios.
const { test, before, after, beforeEach } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const uuid = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const [A, B, ANA, BIA, ADM, AG] = [1, 2, 11, 12, 13, 21].map(uuid);
const [PADARIA, MERCADO, LOJA] = ["160100003", "160100011", "160100020"], MES = "2026-11-01";
let db;
const linhas = async (sql, p = []) => (await db.query(sql, p)).rows;
const um = async (sql, p = []) => Object.values((await linhas(sql, p))[0] ?? {})[0];
const como = async (uid, sql, p = []) => {
  await db.exec(`set t.uid='${uid}'; set role authenticated`);
  try { return await linhas(sql, p); } finally { await db.exec("reset role; reset t.uid"); }
};
const nomear = async (uid, ie, codigo, apelido, visto = "", org = A) =>
  (await como(uid, "select xml_pasta_nomear($1,$2,$3,$4,$5) r", [org, ie, codigo, apelido, visto]))[0].r;
const pastas = async (uid) => Object.fromEntries((await como(uid, "select * from xml_pastas_portal()")).map((x) => [`${x.org_id === A ? "A" : "B"}${x.ie}`, x]));
const rota = (org, valor) => db.exec(`alter table organizacoes disable trigger xml_drive_rota_mudar;
  update organizacoes set drive_rotas=${valor ? `'{"sefaz_pb":"${valor}"}'` : "null"} where id='${org}'; alter table organizacoes enable trigger xml_drive_rota_mudar;`);
const comecar = (ie, mes = MES) => db.query("insert into xml_pasta_meses(pasta_id,competencia) select id,$2 from xml_pastas_entrega where org_id=$3 and ie=$1", [ie, mes, A]);
const ler = async (ie, mes) => {
  const reserva = await um("select xml_publicador_reservar($1)", [A]);
  try { return await um("select xml_pasta_ler($1,$2,$3,$4)", [A, reserva, ie, mes]); } finally { await db.query("select xml_publicador_soltar($1,$2)", [A, reserva]); }
};

before(async () => {
  db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(`create schema auth; create table auth.users(id uuid primary key); create role anon; create role authenticated;
    create role service_role bypassrls; create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('t.uid', true),'')::uuid$$;`);
  await db.exec(fs.readFileSync(require.resolve("../supabase/schema.sql"), "utf8"));
  await db.exec(fs.readFileSync(require.resolve("../supabase/migrations/20261228100000_portal_pastas.sql"), "utf8")); // reaplicável
  await db.exec(`insert into auth.users values('${ANA}'),('${BIA}'),('${ADM}'); insert into organizacoes(id,nome) values('${A}','Escritório A'),('${B}','Escritório B');
    insert into perfis(id,org_id,papel,nome,email) values('${ANA}','${A}','usuario','Ana','ana@ficticio.test'),('${BIA}','${B}','gestor','Bia','bia@ficticio.test'),('${ADM}',null,'admin','Adm','adm@ficticio.test')
      on conflict (id) do update set org_id=excluded.org_id, papel=excluded.papel, nome=excluded.nome;
    grant usage on schema auth, public to authenticated;`);
});
after(() => db.close());
beforeEach(async () => {
  await db.exec(`delete from xml_publicadores; delete from xml_pastas_entrega; delete from xml_agendamentos; delete from xml_empresas;
    update organizacoes set ativo=true; update perfis set ativo=true;
    insert into xml_empresas(org_id,ie,cnpj,codigo,nome) values('${A}','${PADARIA}','11222333000181','7','Padaria Central Ltda'),
      ('${A}','${MERCADO}','11222333000262','7','Mercado Sol'),('${A}','${LOJA}','11222333000343','','Loja'),('${B}','${PADARIA}','11222333000181','7','Padaria B');
    insert into xml_agendamentos(id,org_id,competencia) values('${AG}','${A}','${MES}');`);
  await rota(A, "nova"); await rota(B, "preparando");
});

test("a tela mostra só o escritório da pessoa, só com a rota do Drive, e nada a quem está suspenso", async () => {
  assert.deepEqual(Object.keys(await pastas(ANA)).sort(), [PADARIA, MERCADO, LOJA].map((ie) => `A${ie}`));
  assert.deepEqual(Object.keys(await pastas(BIA)), [`B${PADARIA}`]);
  assert.equal(Object.keys(await pastas(ADM)).length, 4);
  await rota(B, null);
  assert.deepEqual(await pastas(BIA), {});
  assert.equal(await nomear(BIA, PADARIA, "7", "Padaria", "", B), "sem_empresa");
  await db.exec(`update organizacoes set ativo=false where id='${A}'`);
  assert.deepEqual(await pastas(ANA), {});
  assert.equal(await nomear(ANA, PADARIA, "7", "Padaria"), "sem_empresa");
});

test("o escritório confirma o nome, fica registrado quem foi, e a empresa bloqueada diz por quê", async () => {
  await db.query(`insert into xml_tarefas(agendamento_id,org_id,ie,nome,status,tipos) values($1,$2,$3,'Mercado','entregando','{nfce}'),($1,$2,$4,'Padaria','entregando','{nfe_saida}')`, [AG, A, MERCADO, PADARIA]);
  assert.equal(await nomear(ANA, PADARIA, " 7 ", "Padaria"), "ok");
  const { [`A${PADARIA}`]: p, [`A${MERCADO}`]: m, [`A${LOJA}`]: l } = await pastas(ANA);
  assert.deepEqual([p.nome_pasta, p.confirmada_nome, p.entregue, p.pode_mudar, p.codigo_de, p.esperando], ["7-Padaria", "Ana", false, true, null, 0]);
  assert.deepEqual([m.nome_pasta, m.codigo_de, m.esperando], [null, "7-Padaria", 1]);
  assert.deepEqual([l.codigo_de, l.esperando], [null, 0]);
  assert.equal(await nomear(ANA, MERCADO, "7", "Mercado"), "codigo_repetido");
  assert.equal(await nomear(ANA, MERCADO, "0007", "Mercado"), "ok", "0007 e 7 são códigos diferentes");
  assert.equal(await nomear(ANA, LOJA, "8", ""), "invalido");
  assert.equal(await nomear(ANA, LOJA, "8", "a/b"), "invalido");
  assert.equal(await nomear(ANA, LOJA, null, "x"), "invalido");
  assert.equal(await nomear(ANA, PADARIA, "9", "Outra"), "mudou", "a tela estava velha");
  assert.equal(await nomear(ANA, PADARIA, "7", "Padaria", "", B), "sem_empresa", "outro escritório");
  assert.equal(await nomear(ANA, "160199999", "9", "X"), "sem_empresa", "empresa fora do cadastro");
});

test("fora do cadastro: sem entrega nem pedido não segura o código; com um dos dois, continua na tela", async () => {
  await nomear(ANA, PADARIA, "7", "Padaria");
  await db.exec(`delete from xml_empresas where org_id='${A}' and ie='${PADARIA}'`);
  assert.equal((await pastas(ANA))[`A${MERCADO}`].codigo_de, null, "a tela não aponta um bloqueio que não existe");
  // a NFS-e da mesma empresa vai por outra rota: não usa esta pasta
  await db.query("insert into xml_nfse_empresas(id,org_id,cnpj,nome) values($1,$2,'11222333000181','Padaria')", [uuid(70), A]);
  await db.query(`insert into xml_tarefas(agendamento_id,org_id,ie,nome,status,tipos,nfse_empresa_id) values($1,$2,$3,'Padaria','entregando','{nfse_emitidas}',$4)`, [AG, A, PADARIA, uuid(70)]);
  assert.equal((await pastas(ANA))[`A${MERCADO}`].codigo_de, null);
  await db.exec("delete from xml_tarefas; delete from xml_nfse_empresas");
  await db.query(`insert into xml_tarefas(agendamento_id,org_id,ie,nome,status,tipos) values($1,$2,$3,'Padaria','entregando','{nfce}')`, [AG, A, PADARIA]);
  assert.equal((await pastas(ANA))[`A${MERCADO}`].codigo_de, "7-Padaria");
  assert.equal(await nomear(ANA, MERCADO, "7", "Mercado"), "codigo_repetido", "o pedido da outra ainda vai usar a pasta");
  await db.exec("delete from xml_pastas_entrega");
  const orfa = (await pastas(ANA))[`A${PADARIA}`];
  assert.deepEqual([orfa.no_cadastro, orfa.empresa, orfa.esperando], [false, "Padaria", 1], "sem ela na tela, ninguém a desbloquearia");
  assert.equal(await nomear(ANA, PADARIA, "7", "Padaria"), "ok");
  await db.exec("delete from xml_tarefas");
  assert.equal(await nomear(ANA, MERCADO, "7", "Mercado"), "ok");
});

test("depois da primeira entrega só a LotiVisse muda; a pasta continua a mesma e o nome antigo espera a troca no Drive", async () => {
  await nomear(ANA, PADARIA, "7", "Padaria");
  await comecar(PADARIA);
  await db.exec(`delete from xml_pastas_drive; insert into xml_pastas_drive(org_id,caminho,drive_id) values
    ('${A}','Empresas/7-Padaria','d0'),('${A}','Empresas/7-Padaria/112026','d1'),('${A}','Empresas/7-Padaria Nova','d2')`);
  assert.equal(await nomear(ANA, PADARIA, "8", "Pão", "7-Padaria"), "so_lotivisse");
  assert.equal((await pastas(ANA))[`A${PADARIA}`].pode_mudar, false);
  const reserva = await um("select xml_publicador_reservar($1)", [A]);
  assert.equal(await nomear(ADM, PADARIA, "8", "Pão", "7-Padaria"), "ocupado");
  assert.equal(await nomear(ANA, LOJA, "9", "Loja"), "ok", "a primeira confirmação não espera o robô");
  await db.query("select xml_publicador_soltar($1,$2)", [A, reserva]);
  assert.equal(await nomear(ADM, PADARIA, "8", "Pão", "7-Padaria"), "ok");
  assert.deepEqual((await linhas("select caminho, drive_id from xml_pastas_drive order by 2")).map((x) => `${x.caminho}=${x.drive_id}`),
    ["Empresas/8-Pão=d0", "Empresas/8-Pão/112026=d1", "Empresas/7-Padaria Nova=d2"]);
  const lida = await ler(PADARIA, MES);
  assert.deepEqual([lida.nome, lida.pastas], ["8-Pão", { "Empresas/8-Pão": "d0", "Empresas/8-Pão/112026": "d1" }]);
  assert.equal((await pastas(ADM))[`A${PADARIA}`].renomear_de, "7-Padaria");
  assert.equal(await nomear(ANA, MERCADO, "7", "Mercado"), "aguarda_renomear", "no Drive haveria duas pastas com o código 7");
  await nomear(ADM, PADARIA, "8", "Pães", "8-Pão");
  assert.equal((await pastas(ADM))[`A${PADARIA}`].renomear_de, "7-Padaria", "é o nome que o Drive ainda tem");
  await nomear(ADM, PADARIA, "7", "Padaria", "8-Pães");
  assert.equal((await pastas(ADM))[`A${PADARIA}`].renomear_de, "", "voltou ao nome do Drive");
  await nomear(ADM, PADARIA, "8", "Pão", "7-Padaria");
  const renomeada = (uid, visto) => como(uid, "select xml_pasta_renomeada($1,$2,$3) r", [A, PADARIA, visto]).then((x) => x[0].r);
  await assert.rejects(renomeada(ANA, "7-Padaria"), /LotiVisse/);
  assert.equal(await renomeada(ADM, "outro"), false);
  assert.equal(await renomeada(ADM, "7-Padaria"), true);
  assert.equal(await nomear(ANA, MERCADO, "7", "Mercado"), "ok");
});

test("inscrição estadual nova: só a LotiVisse passa a pasta da antiga, e só se ela saiu do cadastro", async () => {
  await nomear(ANA, PADARIA, "7", "Padaria");
  await comecar(PADARIA);
  assert.equal(await nomear(ADM, MERCADO, "7", "Padaria"), "codigo_repetido", "a outra ainda está no cadastro");
  await db.exec(`delete from xml_empresas where org_id='${A}' and ie='${PADARIA}'`);
  assert.equal(await nomear(ANA, MERCADO, "7", "Padaria"), "codigo_repetido");
  assert.equal((await pastas(ADM))[`A${MERCADO}`].codigo_de_removida, true);
  // o pedido da inscrição antiga ainda vai entregar nessa pasta
  await db.query(`insert into xml_tarefas(agendamento_id,org_id,ie,nome,status,tipos) values($1,$2,$3,'Padaria','pendente','{nfce}')`, [AG, A, PADARIA]);
  assert.equal(await nomear(ADM, MERCADO, "7", "Padaria"), "codigo_repetido");
  await db.exec("delete from xml_tarefas");
  assert.equal(await nomear(ADM, MERCADO, "7", "Padaria"), "codigo_de_removida");
  const id = await um("select id from xml_pastas_entrega");
  const assumir = await como(ADM, "select xml_pasta_nomear($1,$2,'7','Padaria','',true) r", [A, MERCADO]);
  assert.equal(assumir[0].r, "ok");
  assert.deepEqual(await linhas("select id, ie, renomear_de from xml_pastas_entrega"), [{ id, ie: MERCADO, renomear_de: "" }]);
  const tela = await pastas(ADM);
  assert.equal(tela[`A${PADARIA}`], undefined);
  assert.equal(tela[`A${MERCADO}`].entregue, true);
});

test("o pedido só na fila não está parado; caixa diferente é o mesmo código; reserva vencida não segura o nome", async () => {
  await db.query(`insert into xml_tarefas(agendamento_id,org_id,ie,nome,status,tipos) values($1,$2,$3,'Loja','pendente','{nfce}')`, [AG, A, LOJA]);
  assert.equal((await pastas(ANA))[`A${LOJA}`].esperando, 0);
  assert.equal(await nomear(ANA, PADARIA, "A1", "Padaria"), "ok");
  assert.equal(await nomear(ANA, MERCADO, "a1", "Mercado"), "codigo_repetido");
  await um("select xml_publicador_reservar($1)", [A]);
  assert.equal(await nomear(ANA, PADARIA, "7", "Padaria", "A1-Padaria"), "ocupado");
  assert.equal(await nomear(ANA, PADARIA, "A1", "Padaria", "A1-Padaria"), "ok", "salvar o mesmo nome não muda nada nem espera o robô");
  await db.exec("update xml_publicadores set ate = now() - interval '1 second'");
  assert.equal(await nomear(ANA, PADARIA, "7", "Padaria", "A1-Padaria"), "ok", "o robô que caiu não segura para sempre");
});

test("a empresa que saiu do cadastro e tem notas na pasta continua na tela", async () => {
  await nomear(ANA, PADARIA, "7", "Padaria");
  await comecar(PADARIA);
  await db.exec(`delete from xml_empresas where org_id='${A}' and ie='${PADARIA}'`);
  const p = (await pastas(ANA))[`A${PADARIA}`];
  assert.deepEqual([p.no_cadastro, p.empresa, p.nome_pasta, p.entregue], [false, "Padaria", "7-Padaria", true]);
});

test("a escolha de uma empresa não vale para a outra que tem a mesma nota", async () => {
  await nomear(ANA, PADARIA, "7", "Padaria");
  await nomear(ANA, MERCADO, "8", "Mercado");
  for (const ie of [PADARIA, MERCADO]) await comecar(ie);
  await db.query(`insert into xml_pasta_conferencias(pasta_id,competencia,item,versoes) select id,$1,'nota:1','[{"versao":"a"},{"versao":"b"}]' from xml_pastas_entrega`, [MES]);
  const pasta = await um("select id from xml_pastas_entrega where ie=$1", [PADARIA]);
  assert.equal((await como(ADM, "select xml_pasta_escolher_versao($1,$2,'nota:1','b','{a,b}','') r", [pasta, MES]))[0].r, true);
  const decididas = (ie) => um("select xml_conferencias_decididas($1,$2,$3)", [A, ie, MES]);
  assert.deepEqual([(await decididas(PADARIA))["nota:1"].vale, await decididas(MERCADO)], ["b", {}]);
});

test("a escolha só troca outra que a pessoa viu na tela", async () => {
  await nomear(ANA, PADARIA, "7", "Padaria");
  await comecar(PADARIA);
  const pasta = await um("select id from xml_pastas_entrega");
  await db.query(`insert into xml_pasta_conferencias(pasta_id,competencia,item,versoes) values($1,$2,'nota:1','[{"versao":"a"},{"versao":"b"}]')`, [pasta, MES]);
  const escolher = async (versao, visto) => (await como(ADM, "select xml_pasta_escolher_versao($1,$2,'nota:1',$3,'{a,b}',$4) r", [pasta, MES, versao, visto]))[0].r;
  assert.equal(await escolher("a", "b"), false, "a escolha que a tela mostrava não existe mais");
  assert.equal(await escolher("a", ""), true);
  assert.equal(await escolher("b", ""), false, "outra pessoa escolheu antes");
  assert.equal(await um("select vale from xml_pasta_conferencias"), "a");
  assert.equal(await escolher("b", "a"), true, "quem viu a escolha pode mudar");
});

test("só a LotiVisse escolhe, entre as versões que viu e que ainda existem", async () => {
  await nomear(ANA, PADARIA, "7", "Padaria");
  await comecar(PADARIA);
  const pasta = await um("select id from xml_pastas_entrega");
  const v = (versao, conteudo) => ({ id: "nota:1", versao, conteudo, qualidade: 3, situacao: "100", recebido_em: "", origem: "o", caminho: `x/y/${versao}.zip`, servico: "nfce" });
  await db.query("insert into xml_pasta_conferencias(pasta_id,competencia,item,versoes) values($1,$2,'nota:1',$3)", [pasta, MES, JSON.stringify([v("a", "ca"), v("b", "cb")])]);
  await db.query(`insert into xml_publicacoes(pasta_id,competencia,nome,servico,origem,caminho,solto,md5,tamanho,itens,drive_id,estado)
    values($1,$2,'a.zip','nfce',repeat('a',64),'x/y/a.zip',false,repeat('b',32),1,$3,'d','publicada')`, [pasta, MES, JSON.stringify([{ id: "nota:1", conteudo: "ca", qualidade: 3, situacao: "100", recebido_em: "" }])]);
  const [c] = await como(ANA, "select * from xml_conferencias_portal()");
  assert.deepEqual([c.empresa, c.na_pasta, c.pode_escolher, c.versoes.map((x) => x.arquivo)], ["Padaria Central Ltda", "a", false, ["a.zip", "b.zip"]]);
  assert.equal(JSON.stringify(c).includes("x/y/"), false, "o caminho do servidor não sai");
  assert.deepEqual(await como(BIA, "select * from xml_conferencias_portal()"), []);
  const escolher = async (uid, versao, vistas) => (await como(uid, "select xml_pasta_escolher_versao($1,$2,'nota:1',$3,$4) r", [pasta, MES, versao, vistas]))[0].r;
  await assert.rejects(escolher(ANA, "b", ["a", "b"]), /LotiVisse/);
  assert.equal(await escolher(ADM, "c", ["a", "b", "c"]), false);
  assert.equal(await escolher(ADM, "b", ["b"]), false, "chegou uma versão que a pessoa não viu");
  assert.equal(await escolher(ADM, "b", null), false);
  assert.equal(await escolher(ADM, "b", ["a", "b"]), true);
  const [d] = await como(ADM, "select * from xml_conferencias_portal()");
  assert.deepEqual([d.vale, d.aplicada, d.escolhida_nome, !!d.escolhida_em, d.pode_escolher], ["b", false, "Adm", true, true]);
  const reserva = await um("select xml_publicador_reservar($1)", [A]);
  const perdida = (versao) => um("select xml_pasta_versao_perdida($1,$2,$3,$4,'nota:1',$5)", [A, reserva, pasta, MES, versao]);
  assert.equal(await perdida("a"), false, "não é a escolhida");
  const outra = "select xml_pasta_versao_perdida($1,$2,$3,$4,'nota:1','b')";
  assert.equal(await um(outra, [A, uuid(999), pasta, MES]), false, "reserva de outro robô");
  await rota(B, "nova");
  const reservaB = await um("select xml_publicador_reservar($1)", [B]);
  assert.ok(reservaB);
  assert.equal(await um(outra, [B, reservaB, pasta, MES]), false, "pasta de outro escritório");
  await db.query("select xml_publicador_soltar($1,$2)", [B, reservaB]);
  assert.equal(await perdida("b"), true);
  const voltou = (org, quem, v) => um("select xml_pasta_versao_voltou($1,$2,$3,$4,'nota:1',$5)", [org, quem, pasta, MES, JSON.stringify(v)]);
  const nova = { ...v("b", "cb"), caminho: "x/y/g.zip", origem: "g" };
  assert.equal(await voltou(A, uuid(999), nova), false, "reserva de outro robô");
  assert.equal(await voltou(A, reserva, v("a", "ca")), false, "essa não estava perdida");
  await db.exec("begin");
  assert.equal(await voltou(A, reserva, nova), true);
  const versaoB = await um("select versoes->1 from xml_pasta_conferencias");
  assert.deepEqual([versaoB.caminho, versaoB.origem, "indisponivel" in versaoB], ["x/y/g.zip", "g", false]);
  await db.exec("rollback");
  await db.query("select xml_publicador_soltar($1,$2)", [A, reserva]);
  assert.equal(await escolher(ADM, "b", ["a", "b"]), false, "o original não existe mais");
  const reaberta = (await como(ANA, "select * from xml_conferencias_portal()"))[0];
  assert.deepEqual([reaberta.vale, reaberta.escolhida_nome, reaberta.versoes.map((x) => !!x.indisponivel)], [null, null, [false, true]]);
  const decididas = () => um("select xml_conferencias_decididas($1,$2,$3)", [A, PADARIA, MES]);
  assert.deepEqual(await decididas(), {});
  assert.equal(await escolher(ADM, "a", ["a", "b"]), true);
  assert.equal((await decididas())["nota:1"].vale, "a");
  assert.deepEqual(await um("select xml_conferencias_decididas($1,$2,$3)", [B, PADARIA, MES]), {}, "a mesma inscrição em outro escritório");
});

test("a pasta que já existia antes da migração não ganha data de confirmação inventada", async () => {
  await nomear(ANA, PADARIA, "7", "Padaria");
  await db.exec("alter table xml_pastas_entrega drop column confirmada_em");
  await db.exec(fs.readFileSync(require.resolve("../supabase/migrations/20261228100000_portal_pastas.sql"), "utf8"));
  assert.equal(await nomear(ANA, MERCADO, "8", "Mercado"), "ok");
  const tela = await pastas(ANA);
  assert.deepEqual([tela[`A${PADARIA}`].confirmada_em, tela[`A${MERCADO}`].confirmada_em instanceof Date], [null, true]);
});

test("quem é da LotiVisse e não tem nome no perfil não mostra o e-mail ao escritório", async () => {
  await db.exec(`update perfis set nome='' where id in ('${ADM}','${ANA}')`);
  try {
    assert.equal(await nomear(ADM, PADARIA, "7", "Padaria"), "ok");
    assert.equal(await nomear(ANA, LOJA, "8", "Loja"), "ok");
    const tela = await pastas(ANA);
    assert.deepEqual([tela[`A${PADARIA}`].confirmada_nome, tela[`A${LOJA}`].confirmada_nome], ["LotiVisse", "ana@ficticio.test"]);
    await comecar(PADARIA);
    const pasta = await um("select id from xml_pastas_entrega where ie=$1", [PADARIA]);
    await db.query("insert into xml_pasta_conferencias(pasta_id,competencia,item,versoes) values($1,$2,'nota:1','[{\"versao\":\"a\"},{\"versao\":\"b\"}]')", [pasta, MES]);
    assert.equal((await como(ADM, "select xml_pasta_escolher_versao($1,$2,'nota:1','a','{a,b}') r", [pasta, MES]))[0].r, true);
    assert.equal((await como(ANA, "select escolhida_nome from xml_conferencias_portal()"))[0].escolhida_nome, "LotiVisse");
  } finally { await db.exec(`update perfis set nome='Adm' where id='${ADM}'; update perfis set nome='Ana' where id='${ANA}'`); }
});

test("o escritório lê se tem a entrega nova sem passar pelas funções da tela", async () => {
  await db.exec("grant select on organizacoes to authenticated"); // no Supabase, é o padrão; quem filtra é a política
  const sql = "select id from organizacoes where drive_rotas->>'sefaz_pb' is not null";
  assert.deepEqual(await como(ANA, sql), [{ id: A }]);
  await rota(A, null);
  assert.deepEqual(await como(ANA, sql), []);
});

test("sem login ninguém consulta, e o portal não chama o que é do robô", async () => {
  for (const [papel, chamadas] of [["anon", ["xml_pastas_portal()", "xml_conferencias_portal()", "xml_pasta_nomear(null,null,null,null,null)", "xml_pasta_renomeada(null,null,null)"]],
    ["authenticated", ["xml_pasta_versao_perdida(null,null,null,null,null,null)", "xml_pasta_versao_voltou(null,null,null,null,null,null)", "xml_conferencias_decididas(null,null,null)", "xml_pasta_pedidos(null,null)"]],
    ["service_role", ["xml_pasta_nomear(null,null,null,null,null)"]]]) {
    await db.exec(`set role ${papel}`);
    try { for (const f of chamadas) await assert.rejects(db.query(`select ${f}`), /permission denied/, `${papel} ${f}`); } finally { await db.exec("reset role"); }
  }
});
