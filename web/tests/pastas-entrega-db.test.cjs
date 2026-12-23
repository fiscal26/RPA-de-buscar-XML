// Spec 03, passo 2: o banco guarda a decisão da pasta antes do Drive e recusa a que repetiria ou perderia uma nota.
const { test, before, after, beforeEach } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const A = "00000000-0000-4000-8000-0000000000a1", B = "00000000-0000-4000-8000-0000000000b2";
const ANA = "00000000-0000-4000-8000-0000000000aa", BIA = "00000000-0000-4000-8000-0000000000bb";
const PASTA = "00000000-0000-4000-8000-0000000000f1", PASTA_B = "00000000-0000-4000-8000-0000000000f2";
const TAREFA = "00000000-0000-4000-8000-0000000000c1", TENTATIVA = "00000000-0000-4000-8000-0000000000d1";
const MES = "2026-11-01", hex = (n, c) => String(c).repeat(n);
let db, reserva, serie = 0;

const um = async (sql, p = []) => Object.values((await db.query(sql, p)).rows[0] ?? {})[0];
const rota = (org, valor) => db.exec(`alter table organizacoes disable trigger xml_drive_rota_mudar;
  update organizacoes set drive_rotas='{"sefaz_pb":"${valor}"}' where id='${org}'; alter table organizacoes enable trigger xml_drive_rota_mudar;`);
const arquivo = (nome, notas, extra = {}) => ({ nome, servico: "nfce", origem: hex(64, "a"), caminho: `acervo/${nome}`, solto: false,
  md5: hex(32, ++serie % 10), tamanho: 10, drive_id: `drv-${serie}`, itens: notas.map((n) => ({ id: `nota:${n}`, conteudo: `c${n}` })), ...extra });
const ler = () => um("select xml_pasta_ler($1,$2,'160100003',$3)", [A, reserva, MES]);
const decidir = async (arquivos, o = {}) => um("select xml_pasta_decidir($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)", [o.org ?? A, o.reserva ?? reserva, TAREFA,
  o.tentativa ?? TENTATIVA, o.pasta ?? PASTA, MES, o.versao ?? (await ler())?.versao ?? 0, JSON.stringify(arquivos),
  JSON.stringify(o.conferencias ?? {}), JSON.stringify(o.ausentes ?? {})]);
const chamar = (f, id, ...resto) => um(`select xml_publicacao_${f}($1,$2,$3${resto.map((_, i) => `,$${i + 4}`).join("")})`, [A, reserva, id, ...resto]);
const porNome = async () => Object.fromEntries((await ler()).arquivos.map((a) => [a.nome, a]));
const publicar = async () => { for (const a of (await ler()).arquivos.filter((x) => x.estado === "criar")) assert.equal(await chamar("confirmar", a.id, a.md5), true); };

before(async () => {
  db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(`create schema auth; create table auth.users(id uuid primary key); create role anon; create role authenticated;
    create role service_role bypassrls; create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('t.uid', true),'')::uuid$$;`);
  await db.exec(fs.readFileSync(require.resolve("../supabase/schema.sql"), "utf8"));
  await db.exec(`insert into auth.users values('${ANA}'),('${BIA}'); insert into organizacoes(id,nome) values('${A}','A'),('${B}','B');
    insert into perfis(id,org_id,papel) values('${ANA}','${A}','usuario'),('${BIA}','${B}','usuario')
      on conflict (id) do update set org_id=excluded.org_id, papel=excluded.papel;
    grant usage on schema auth, public to authenticated;`);
});
after(() => db.close());
beforeEach(async () => {
  await db.exec(`delete from xml_publicadores; delete from xml_pastas_entrega; delete from xml_agendamentos; update organizacoes set ativo=true;
    insert into xml_pastas_entrega(id,org_id,ie,codigo,apelido) values('${PASTA}','${A}','160100003','7','Padaria'),('${PASTA_B}','${B}','160100003','7','Padaria');
    insert into xml_agendamentos(id,org_id,competencia) values('${PASTA}','${A}','${MES}');`);
  await db.query(`insert into xml_tarefas(id,agendamento_id,org_id,ie,nome,status,tentativa_id,tipos) values($1,$2,$3,'160100003','Padaria','entregando',$4,'{nfce}')`, [TAREFA, PASTA, A, TENTATIVA]);
  await rota(A, "nova"); await rota(B, "nova");
  reserva = await um("select xml_publicador_reservar($1)", [A]);
  assert.ok(reserva);
});

test("a migração roda de novo sem perder nada", async () => {
  await decidir([arquivo("1.zip", [1])]);
  const antes = await ler();
  await db.exec(fs.readFileSync(require.resolve("../supabase/migrations/20261224170000_pastas_entrega.sql"), "utf8"));
  assert.deepEqual(await ler(), antes);
});

test("código e apelido: zero à esquerda distingue, repetido e proibido no Windows são recusados", async () => {
  const nova = (codigo, apelido, ie = "160100011") => db.query("insert into xml_pastas_entrega(org_id,ie,codigo,apelido) values($1,$2,$3,$4)", [A, ie, codigo, apelido]);
  for (const [c, a] of [["7", "Outra"], ["", "X"], ["9", ""], ["9", "a/b"], ["9", "a:b"], ["9 ", "X"], ["9", "X."], ["9", " X"], ["9", "a\tb"], ["9", "Pa\u0301"], ["9", "x".repeat(61)]]) {
    await assert.rejects(nova(c, a), undefined, JSON.stringify([c, a]));
  }
  await assert.rejects(nova("9", "X", "160100003"), undefined, "a empresa já tem pasta");
  await nova("0007", "Padaria");
  assert.equal(await um("select nome from xml_pastas_entrega where codigo='0007'"), "0007-Padaria");
  await nova("8-x", "y", "160100020");
  await assert.rejects(nova("8", "X-Y", "160100038"), /nome_idx/, "8-x-y e 8-X-Y seriam a mesma pasta no Windows");
  await assert.rejects(nova("8-X", "z", "160100038"), /codigo_idx/);
});

test("troca do ZIP: a versão nova usa o mesmo arquivo do Drive e a antiga só sai com a nova confirmada", async () => {
  assert.equal(await decidir([arquivo("n.zip", [1, 2])]), true);
  await publicar();
  const v1 = (await porNome())["n.zip"];
  assert.equal(await decidir([arquivo("n.zip", [1, 2, 3], { substitui: v1.id })]), true);
  const [antiga, nova] = (await ler()).arquivos;
  assert.deepEqual([antiga.estado, nova.estado, nova.drive_id, nova.drive_id !== "" && nova.substitui], ["retirar", "criar", v1.drive_id, v1.id]);
  assert.equal(await chamar("autorizar", antiga.id), false, "não pode ir para a lixeira: é o mesmo arquivo");
  assert.equal(await chamar("confirmar", nova.id, v1.md5), false, "o Drive ainda tem a versão antiga");
  assert.equal(await chamar("confirmar", nova.id, nova.md5), true);
  assert.equal(await chamar("confirmar", nova.id, nova.md5), true, "resposta perdida");
  assert.deepEqual((await ler()).arquivos.map((a) => [a.estado, a.itens.length]), [["publicada", 3]]);
});

test("um ZIP no lugar de vários: os antigos só saem depois que o novo está no Drive", async () => {
  await decidir([arquivo("1.xml", [1]), arquivo("2.xml", [2])]);
  await publicar();
  await decidir([arquivo("n.zip", [1, 2])]);
  const p = await porNome();
  assert.equal(await chamar("autorizar", p["1.xml"].id), false);
  assert.equal(await chamar("retirada", p["1.xml"].id, ""), false);
  assert.deepEqual((await db.query("select ie from xml_pastas_pendentes()")).rows, [{ ie: "160100003" }]);
  await publicar();
  assert.equal(await chamar("autorizar", p["1.xml"].id), true);
  assert.equal(await chamar("retirada", p["1.xml"].id, ""), true);
  assert.equal(await chamar("retirada", p["1.xml"].id, ""), true, "resposta perdida");
  assert.equal(await chamar("retirada", p["2.xml"].id, "alterada_pelo_escritorio"), true);
  assert.deepEqual((await ler()).arquivos.map((a) => a.nome), ["n.zip"]);
  assert.equal(await um("select count(*)::int from xml_pastas_pendentes()"), 0);
});

test("decisão que repete ou perde nota é recusada inteira", async () => {
  await decidir([arquivo("1.zip", [1, 2])]);
  await publicar();
  const antes = await ler(), { id } = antes.arquivos[0];
  await assert.rejects(decidir([{ id }, arquivo("2.zip", [2, 3])]), /repetiria/);
  await assert.rejects(decidir([arquivo("2.zip", [2, 3])]), /já entregue/);
  await assert.rejects(decidir([]), /já entregue/);
  await assert.rejects(decidir([{ id }, arquivo("1.ZIP", [3])]), /xml_publicacoes_nome_idx/);
  await assert.rejects(decidir([{ id }, arquivo("3.zip", [3], { itens: [{ conteudo: "sem id" }] })]), /repetiria/);
  await assert.rejects(decidir([{ id: TAREFA }]), /não está na pasta/);
  await assert.rejects(decidir([{ id }, arquivo("3.zip", [3], { substitui: id })]), /não está na pasta/);
  assert.deepEqual(await ler(), antes);
});

test("decisão velha, mudança em curso, tarefa cancelada e reserva de outro não gravam nada", async () => {
  assert.equal(await decidir([arquivo("1.zip", [1])], { versao: 3 }), false);
  assert.equal(await decidir([arquivo("1.zip", [1])], { tentativa: PASTA }), false);
  assert.equal(await decidir([arquivo("1.zip", [1])], { reserva: PASTA }), false);
  assert.equal(await decidir([arquivo("1.zip", [1])], { pasta: PASTA_B }), false, "pasta de outro escritório");
  await db.exec("update xml_tarefas set status='cancelado'");
  assert.equal(await decidir([arquivo("1.zip", [1])]), false);
  await db.exec("update xml_tarefas set status='entregando'");
  assert.equal(await um("select count(*)::int from xml_publicacoes"), 0);
  assert.equal(await decidir([arquivo("1.zip", [1])]), true);
  const { id } = (await ler()).arquivos[0];
  await assert.rejects(decidir([{ id }, arquivo("2.zip", [2])]).then((r) => { if (r === false) throw new Error("recusada"); }), /recusada/);
  await db.exec("update xml_tarefas set status='cancelado'"); // o que começou termina e fica registrado
  await publicar();
  assert.equal((await ler()).arquivos[0].estado, "publicada");
});

test("suspenso ou com a rota fechada, ninguém publica; na volta, continua de onde parou", async () => {
  await decidir([arquivo("1.zip", [1])]);
  const a = (await ler()).arquivos[0];
  for (const [fechar, abrir] of [[() => db.exec("update organizacoes set ativo=false"), () => db.exec("update organizacoes set ativo=true")],
    [() => rota(A, "pausada"), () => rota(A, "nova")]]) {
    await fechar();
    assert.equal(await chamar("autorizar", a.id), false);
    assert.equal(await chamar("confirmar", a.id, a.md5), false);
    assert.equal(await um("select xml_publicador_reservar($1)", [A]), null);
    assert.equal(await ler(), null);
    assert.equal(await um("select count(*)::int from xml_pastas_pendentes()"), 0);
    await abrir();
  }
  assert.equal(await chamar("autorizar", a.id), true);
  assert.equal(await chamar("confirmar", a.id, a.md5), true);
});

test("um publicador por escritório; a reserva vencida passa a outro e a antiga não vale mais", async () => {
  assert.equal(await um("select xml_publicador_reservar($1)", [A]), null);
  assert.ok(await um("select xml_publicador_reservar($1)", [B]), "outro escritório não espera");
  const velha = reserva;
  await db.exec("update xml_publicadores set ate = now() - interval '1 second'");
  assert.equal(await ler(), null, "vencida não se renova sozinha");
  reserva = await um("select xml_publicador_reservar($1)", [A]);
  assert.ok(reserva && reserva !== velha);
  await db.query("select xml_publicador_soltar($1,$2)", [A, velha]);
  assert.ok(await ler(), "a antiga não solta a nova");
  await db.query("select xml_publicador_soltar($1,$2)", [A, reserva]);
  assert.ok(await um("select xml_publicador_reservar($1)", [A]));
});

test("arquivo que o escritório mudou não é sobrescrito: a versão nova entra em arquivo próprio", async () => {
  await decidir([arquivo("n.zip", [1])]);
  await publicar();
  const v1 = (await ler()).arquivos[0];
  await decidir([arquivo("n.zip", [1, 2], { substitui: v1.id })]);
  const nova = (await ler()).arquivos.find((a) => a.estado === "criar");
  assert.equal(await chamar("separar", nova.id, "drv-proprio"), true);
  assert.equal(await chamar("separar", nova.id, "drv-outro"), false);
  assert.equal(await um("select motivo from xml_publicacoes where id=$1", [v1.id]), "alterada_pelo_escritorio");
  const [unica, ...resto] = (await ler()).arquivos;
  assert.deepEqual([unica.drive_id, unica.estado, resto.length], ["drv-proprio", "criar", 0]);
});

test("divergência espera a LotiVisse; versão ainda não vista reabre a conferência", async () => {
  const [v1, v2, v3] = ["x", "y", "z"].map((conteudo) => ({ conteudo }));
  await decidir([arquivo("1.zip", [1])], { conferencias: { "nota:1": [v1, v2] }, ausentes: { nfce: 2 } });
  await publicar();
  assert.deepEqual((await ler()).vale, {});
  await db.exec("update xml_pasta_conferencias set vale='y'");
  const { id } = (await ler()).arquivos[0];
  await decidir([{ id }], { conferencias: { "nota:1": [v1, v2] } });
  assert.deepEqual((await ler()).vale, { "nota:1": "y" });
  await decidir([{ id }], { conferencias: { "nota:1": [v1, v3] } });
  assert.deepEqual((await ler()).vale, {});
});

test("cada escritório vê só as próprias pastas, ninguém escreve e as funções são só do robô", async () => {
  await decidir([arquivo("1.zip", [1])], { conferencias: { "nota:1": [1, 2] } });
  const tabelas = ["xml_pastas_entrega", "xml_pasta_meses", "xml_publicacoes", "xml_pasta_conferencias"];
  for (const [uid, esperado] of [[ANA, [1, 1, 1, 1]], [BIA, [1, 0, 0, 0]], ["", [0, 0, 0, 0]]]) {
    await db.exec(`set t.uid='${uid}'; set role authenticated`);
    try {
      const visto = [];
      for (const t of tabelas) visto.push(await um(`select count(*)::int from ${t}`));
      assert.deepEqual(visto, esperado, uid);
      for (const t of [...tabelas, "xml_publicadores"]) await assert.rejects(db.query(`delete from ${t}`), /permission denied/);
      await assert.rejects(db.query("select * from xml_publicadores"), /permission denied/);
      await assert.rejects(db.query("select xml_publicador_reservar($1)", [A]), /permission denied/);
      await assert.rejects(db.query("select * from xml_pastas_pendentes()"), /permission denied/);
    } finally { await db.exec("reset role; reset t.uid"); }
  }
  await db.exec("set role service_role");
  try {
    assert.ok(await ler());
    await assert.rejects(db.query("select xml_publicador_travar($1,$2)", [A, reserva]), /permission denied/);
    await assert.rejects(db.query("update xml_publicacoes set estado='publicada'"), /permission denied/);
  } finally { await db.exec("reset role"); }
});
