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
const decidir = async (arquivos, o = {}) => um("select xml_pasta_decidir($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)", [o.org ?? A, o.reserva ?? reserva, o.tarefa === undefined ? TAREFA : o.tarefa,
  o.tentativa ?? TENTATIVA, o.pasta ?? PASTA, MES, o.versao ?? (await ler())?.versao ?? 0, JSON.stringify(arquivos),
  JSON.stringify(o.conferencias ?? {}), JSON.stringify(o.ausentes ?? {}), JSON.stringify(o.semOriginal ?? [])]);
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
  for (const m of ["20261224170000_pastas_entrega", "20261228100000_portal_pastas", "20261231140000_monitores_pasta"]) await db.exec(fs.readFileSync(require.resolve(`../supabase/migrations/${m}.sql`), "utf8"));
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
  assert.equal(await chamar("retirada", p["2.xml"].id, "movida"), true);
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
  await assert.rejects(chamar("separar", nova.id, v1.drive_id, "alterada"), /outro arquivo/);
  assert.equal(await chamar("separar", nova.id, "drv-proprio", "alterada"), true);
  assert.equal(await chamar("separar", nova.id, "drv-proprio", "alterada"), true, "resposta perdida");
  assert.equal(await um("select motivo from xml_publicacoes where id=$1", [v1.id]), "alterada");
  const [unica, ...resto] = (await ler()).arquivos;
  assert.deepEqual([unica.drive_id, unica.estado, resto.length], ["drv-proprio", "criar", 0]);
});

test("arquivo recém-criado que o escritório alterou ou apagou antes da confirmação não prende a pasta", async () => {
  await decidir([arquivo("n.zip", [1])]);
  const { id } = (await ler()).arquivos[0];
  assert.equal(await chamar("separar", id, "drv-de-novo", "apagada"), true);
  await publicar();
  const [a, ...resto] = (await ler()).arquivos;
  assert.deepEqual([a.drive_id, a.estado, resto.length], ["drv-de-novo", "publicada", 0]);
  assert.equal(await chamar("separar", id, "drv-tarde", "alterada"), false, "já confirmada");
});

test("aviso resolvido sai da pasta; dois serviços têm o mesmo nome em subpastas; nota nunca sai", async () => {
  const aviso = (servico) => arquivo("Aviso do Sistema.txt", [], { subpasta: `Avisos/${servico}`, itens: [{ id: `aviso:${servico}`, conteudo: "x" }] });
  assert.equal(await decidir([arquivo("1.zip", [1]), aviso("NFC-e"), aviso("CT-e")]), true);
  await publicar();
  const [nota, nfce] = (await ler()).arquivos;
  assert.equal(await decidir([{ id: nota.id }, { id: nfce.id }]), true);
  for (const item of ["evento:1:110111:1", "xml:abc"]) {
    await db.query("update xml_publicacoes set estado='retirada', itens='[]' where estado='retirar'");
    assert.equal(await decidir([{ id: nota.id }, arquivo("e.xml", [], { itens: [{ id: item, conteudo: "x" }] })]), true);
    await publicar();
    await db.query("update xml_publicacoes set estado='retirada', itens='[]' where estado='retirar'");
    await assert.rejects(decidir([{ id: nota.id }]), /já entregue/, item);
    await db.query("update xml_publicacoes set estado='retirada', itens='[]' where nome='e.xml'");
  }
  for (const subpasta of ["/x", "x/", "a//b", "..", "a/../b", "a\\b", " a"]) await assert.rejects(decidir([{ id: nota.id }, arquivo("9.xml", [9], { subpasta })]), /subpasta/, subpasta);
});

test("troca que perderia nota no meio do caminho é recusada", async () => {
  await decidir([arquivo("n.zip", [1, 2])]);
  await publicar();
  const v1 = (await ler()).arquivos[0];
  await assert.rejects(decidir([arquivo("n.zip", [1], { substitui: v1.id }), arquivo("2.xml", [2])]), /não traz todas/);
  await assert.rejects(decidir([arquivo("m.zip", [1, 2], { drive_id: v1.drive_id })]), /outro arquivo/);
  await assert.rejects(decidir([{ id: v1.id }, arquivo("3.xml", [3], { drive_id: "x" }), arquivo("4.xml", [4], { drive_id: "x" })]), /drive_vivo_idx/);
  assert.deepEqual((await ler()).arquivos, [v1]);
});

test("loja com 12 mil notas no mês: trocar o ZIP não estoura o tempo do banco", async () => {
  const notas = Array.from({ length: 12000 }, (_, i) => i);
  await decidir([arquivo("n.zip", notas)]);
  await publicar();
  const v1 = (await ler()).arquivos[0], inicio = Date.now();
  assert.equal(await decidir([arquivo("n.zip", [...notas, 12000], { substitui: v1.id })]), true);
  assert.ok(Date.now() - inicio < 5000, `${Date.now() - inicio} ms`);
});

test("pastas do Drive: o primeiro identificador vale; só troca quem sabe qual era", async () => {
  const gravar = (caminho, novo, antigo = null, res = reserva) => um("select xml_pasta_drive($1,$2,$3,$4,$5)", [A, res, caminho, novo, antigo]);
  assert.equal(await gravar("Empresas", "d1"), "d1");
  assert.equal(await gravar("Empresas", "d2"), "d1", "queda antes de saber da primeira: não cria outra");
  assert.equal(await gravar("Empresas", "d3", "d1"), "d3", "a antiga foi apagada pelo escritório");
  assert.equal(await gravar("Empresas/7-Padaria/112026", "d4"), "d4");
  await gravar("Empresas/7-Padaria 2/112026", "d5");
  await gravar(".", "d0");
  assert.deepEqual((await ler()).pastas, { ".": "d0", Empresas: "d3", "Empresas/7-Padaria/112026": "d4" });
  assert.equal(await gravar("Empresas", "d6", "d3", PASTA), null, "sem a reserva");
});

test("retirada não guarda mais a lista de notas; apagar o escritório leva tudo", async () => {
  await decidir([arquivo("n.zip", [1])]);
  await publicar();
  await decidir([arquivo("n.zip", [1, 2], { substitui: (await ler()).arquivos[0].id })]);
  await publicar();
  assert.deepEqual((await db.query("select estado, itens from xml_publicacoes order by ordem")).rows.map((x) => [x.estado, x.itens.length]), [["retirada", 0], ["publicada", 2]]);
  await db.exec(`begin; delete from organizacoes where id='${A}'`);
  assert.equal(await um("select count(*)::int from xml_publicacoes"), 0);
  await db.exec("rollback");
});

test("divergência espera a LotiVisse; versão ainda não vista reabre a conferência", async () => {
  const [v1, v2, v3] = ["x", "y", "z"].map((versao) => ({ versao }));
  const escolher = async (conteudo, papel = "admin") => {
    await db.exec(`update perfis set papel='${papel}' where id='${BIA}'; set t.uid='${BIA}'; set role authenticated`);
    try { return await um("select xml_pasta_escolher_versao($1,$2,'nota:1',$3,'{x,y,z}')", [PASTA, MES, conteudo]); }
    finally { await db.exec(`reset role; reset t.uid; update perfis set papel='usuario' where id='${BIA}'`); }
  };
  await decidir([arquivo("1.zip", [1])], { conferencias: { "nota:1": [v1, v2] }, ausentes: { nfce: 2 } });
  await publicar();
  assert.deepEqual((await ler()).conferencias, { "nota:1": { vale: null, aplicada: false, versoes: [v1, v2] } });
  const { arquivos: [{ id }], versao } = await ler();
  assert.equal(await decidir([{ id }], { tarefa: null }), false, "sem pedido e sem escolha, não há o que recalcular");
  await assert.rejects(escolher("y", "gestor"), /LotiVisse/);
  assert.equal(await escolher("w"), false, "versão que não está em conferência");
  assert.equal(await escolher("y"), true);
  assert.equal((await ler()).conferencias["nota:1"].vale, "y");
  assert.deepEqual((await db.query("select ie from xml_pastas_pendentes()")).rows, [{ ie: "160100003" }], "a escolha pede o recálculo");
  assert.equal(await decidir([{ id }], { versao }), false, "calculada antes da escolha");
  assert.equal(await decidir([{ id }], { ausentes: { nfce: 3 } }), true);
  assert.equal(await um("select count(*)::int from xml_pastas_pendentes()"), 1, "um pedido que não tratou da nota não dá a escolha por aplicada");
  assert.deepEqual((await ler()).ausentes, { nfce: 3 }, "o recálculo precisa devolver a contagem");
  assert.equal(await decidir([{ id }], { tarefa: null }), true, "o recálculo não depende de pedido");
  assert.equal(await um("select count(*)::int from xml_pastas_pendentes()"), 0);
  assert.equal(await decidir([{ id }], { tarefa: null }), false, "já aplicada");
  await decidir([{ id }], { conferencias: { "nota:1": [v1, v2] } });
  assert.equal((await ler()).conferencias["nota:1"].vale, "y");
  await decidir([{ id }], { conferencias: { "nota:1": [v1, v2, v3] } });
  assert.equal((await ler()).conferencias["nota:1"].vale, null);
});

test("arquivo apagado e sem original: só as notas dele podem sair, e a escolha perdida volta a esperar", async () => {
  await decidir([arquivo("1.zip", [1, 2]), arquivo("2.zip", [3])], { conferencias: { "nota:1": [{ versao: "x" }, { versao: "y" }] } });
  await publicar();
  await db.exec("update xml_pasta_conferencias set vale='x', aplicada=true");
  const { "1.zip": perdido, "2.zip": outro } = await porNome();
  await assert.rejects(decidir([{ id: outro.id }]), /já entregue/);
  await assert.rejects(decidir([], { semOriginal: [perdido.id] }), /já entregue/, "a nota 3 não está perdida");
  await assert.rejects(decidir([{ id: outro.id }], { semOriginal: {} }), /inválida/);
  assert.equal(await decidir([{ id: outro.id }], { semOriginal: [perdido.id], conferencias: { "nota:1": [{ versao: "x" }, { versao: "y" }] } }), true);
  assert.equal((await porNome())["1.zip"].estado, "retirar");
  assert.deepEqual((await ler()).conferencias["nota:1"].vale, null);
});

test("só o robô lê e grava, pelas funções", async () => {
  await decidir([arquivo("1.zip", [1])], { conferencias: { "nota:1": [1, 2] } });
  const tabelas = ["xml_pastas_entrega", "xml_pasta_meses", "xml_publicacoes", "xml_pasta_conferencias", "xml_pastas_drive", "xml_publicadores"];
  for (const papel of ["authenticated", "anon", "service_role"]) {
    await db.exec(`set t.uid='${ANA}'; set role ${papel}`);
    try {
      for (const t of tabelas) for (const sql of [`select * from ${t}`, `delete from ${t}`]) await assert.rejects(db.query(sql), /permission denied/, `${papel}: ${sql}`);
      await assert.rejects(db.query("select xml_publicador_travar($1,$2)", [A, reserva]), /permission denied/);
      if (papel === "service_role") { assert.ok(await ler()); continue; }
      await assert.rejects(db.query("select xml_publicador_reservar($1)", [A]), /permission denied/);
      await assert.rejects(db.query("select * from xml_pastas_pendentes()"), /permission denied/);
      await assert.rejects(ler(), /permission denied/);
    } finally { await db.exec("reset role; reset t.uid"); }
  }
});

test("aviso: o texto e o que há para avisar ficam com a decisão; a pasta do ano só aceita 31/12", async () => {
  const avisos = { nfce: { ilegiveis: ["x.zip"] } };
  assert.equal(await um("select xml_pasta_decidir($1,$2,$3,$4,$5,$6,0,$7,p_avisos => $8)", [A, reserva, TAREFA, TENTATIVA, PASTA, MES,
    JSON.stringify([arquivo("Aviso do Sistema.txt", [], { texto: "leia", itens: [{ id: "doc:aviso", conteudo: "x" }] })]), JSON.stringify(avisos)]), true);
  const d = await ler();
  assert.deepEqual([d.avisos, d.arquivos[0].texto], [avisos, "leia"]);
  await publicar();
  assert.equal(await decidir([]), true, "aviso resolvido pode sair");
  assert.deepEqual((await ler()).avisos, {});
  const mes = (c) => db.query("insert into xml_pasta_meses(pasta_id,competencia) values($1,$2)", [PASTA, c]);
  await mes("2026-12-31");
  for (const c of ["2026-11-30", "2026-10-31", "2026-12-30"]) await assert.rejects(mes(c), /check/, c);
});

test("a leitura diz o que só veio em pedido cancelado ou excluído desta empresa e competência", async () => {
  const por = (caminho, estado, motivo, o = {}) => db.query(`insert into xml_entregas(org_id,ie,competencia,servico,caminho,md5,estado,motivo) values($1,$2,$3,'nfce',$4,$5,$6,$7)`,
    [o.org ?? A, o.ie ?? "160100003", o.mes ?? MES, caminho, hex(32, 1), estado, motivo]);
  await db.exec("delete from xml_entregas");
  await por("a", "cancelada", "pedido_cancelado"); await por("b", "cancelada", "substituida"); await por("c", "pendente", "");
  await por("d", "cancelada", "pedido_cancelado", { mes: "2026-10-01" }); await por("e", "cancelada", "pedido_cancelado", { ie: "160100011" });
  await por("f", "cancelada", "pedido_cancelado", { org: B });
  await por("g", "cancelada", "sem_tarefa"); await por("h", "cancelada", "pedido_cancelado"); await por("i", "cancelada", "sem_tarefa");
  await db.exec("update xml_entregas set ja_entregue = true where caminho in ('h', 'i')");
  assert.deepEqual((await ler()).cancelados.sort(), ["a", "g"].map((c) => `${c}|${hex(32, 1)}`), "o que já esteve no Drive continua do escritório");
});
