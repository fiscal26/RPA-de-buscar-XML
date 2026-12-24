// PO-78-38: suspender cancela o que não terminou de coletar, e liberar não retoma nada. O já coletado é entregue na liberação.
const { test, before, after, beforeEach } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const ler = (n) => fs.readFileSync(require.resolve(`../supabase/migrations/${n}.sql`), "utf8");
const migracao = ler("20261224190000_suspensao_cancela_coletas");
const A = "00000000-0000-4000-8000-0000000000a1", B = "00000000-0000-4000-8000-0000000000b1", ADM = "00000000-0000-4000-8000-0000000000e1";
const AVISO = "Coleta cancelada porque o escritório foi suspenso. Para continuar, faça um novo pedido.";
let db;
const q = async (sql, p) => (await db.query(sql, p)).rows;
const um = async (sql, p) => Object.values((await q(sql, p))[0] ?? {})[0];
/** Como o portal faz: com o papel service_role, que não pode mudar tarefa reservada diretamente. */
const ativar = async (org, ativo) => {
  await db.exec("set role service_role");
  try { await db.query("update organizacoes set ativo=$2 where id=$1", [org, ativo]); } finally { await db.exec("reset role"); }
};
const mes = (n = 0) => { const d = new Date(); return new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() - n, 1)).toISOString().slice(0, 10); };
const pedir = (org, n = 0, quando = "now()", tipos = "array['nfe_saida','faturas']") => um(`select (xml_agendar_pedido($1, null, $2, $2, ${quando}, 'sefaz', 'x',
  (select jsonb_agg(jsonb_build_object('id', id, 'tipos', ${tipos})) from xml_empresas where org_id=$1), null, true))[1]`, [org, mes(n)]);
const reservar = async () => q("select id, org_id, tentativa_id from xml_atf_reservar_lote('r', '', 15)");
const tarefa = (id) => q("select * from xml_tarefas where id=$1", [id]).then((r) => r[0]);
const doPedido = (ag) => q("select status, mensagem from xml_tarefas where agendamento_id=$1", [ag]);
const motivo = (t) => um("select xml_tarefa_motivo_recusa($1,$2)", [t.id, t.tentativa_id]);
const campos = (outros = {}) => JSON.stringify({ status: "concluido", mensagem: "2 notas", detalhes: { nfe_saida: { situacao: "concluido" }, faturas: { situacao: "concluido" } }, ...outros });
const arqs = (...n) => JSON.stringify(n.map((x) => ({ servico: "faturas", caminho: `acervo/${x}`, md5: String(x).padStart(32, "0"), tamanho: 1 })));
const registrar = (t, c = campos(), a = arqs(1)) => um("select xml_entrega_registrar($1,$2,$3,$4)", [t.id, t.tentativa_id, c, a]);

before(async () => {
  db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(`create schema auth; create table auth.users(id uuid primary key); create role anon; create role authenticated; create role service_role bypassrls;
    create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('t.uid', true), '')::uuid$$;`);
  await db.exec(fs.readFileSync(require.resolve("../supabase/schema.sql"), "utf8"));
  await db.exec("grant select, update on organizacoes to service_role; grant select on xml_tarefas to service_role");
});
after(() => db.close());
beforeEach(async () => {
  await db.exec(`delete from organizacoes; delete from auth.users; select set_config('t.uid','',false);`);
  for (const [org, n] of [[A, 1], [B, 2]]) await db.exec(`insert into organizacoes(id,nome) values('${org}','Esc ${n}');
    insert into xml_acessos(org_id,login,senha_cifrada) values('${org}','login${n}','v1:x');
    insert into xml_empresas(org_id,ie,cnpj,nome,acesso_id,tipos) select '${org}','16012345${n}','1122233300018${n}','Emp ${n}',id,'{nfe_saida}' from xml_acessos where org_id='${org}';`);
});

test("o schema traz a migração, que pode rodar de novo com escritório suspenso", async () => {
  assert.ok(fs.readFileSync(require.resolve("../supabase/schema.sql"), "utf8").includes(migracao));
  const ag = await pedir(A); await ativar(A, false);
  await db.exec(migracao);
  assert.equal((await doPedido(ag))[0].status, "cancelado");
});

test("reaplicar a migração dos monitores, que retirou o gatilho antigo, não desliga a regra", async () => {
  await db.exec(ler("20261224140000_monitores_data_e_lacunas"));
  const ag = await pedir(A); await ativar(A, false);
  assert.equal((await doPedido(ag))[0].status, "cancelado");
});

test("suspender cancela em coleta, na fila, pausado e marcado para depois; o outro escritório não muda", async () => {
  const daB = await pedir(B, 1);
  await pedir(A, 1);
  const lote = [...await reservar(), ...await reservar()];
  const t = lote.find((x) => x.org_id === A);
  const outros = [await pedir(A, 2), await pedir(A, 3), await pedir(A, 4, "now() + interval '2 days'")];
  await um("select xml_pedido_pausar($1,$2)", [outros[1], A]);
  const antesB = await doPedido(daB);
  await ativar(A, false);
  for (const ag of outros) assert.deepEqual(await doPedido(ag), [{ status: "cancelado", mensagem: AVISO }]);
  const parada = await tarefa(t.id);
  assert.deepEqual([parada.status, parada.mensagem, parada.reserva_ate], ["cancelado", AVISO, null]);
  assert.equal(parada.parada_tentativa, t.tentativa_id, "a tela mostra 'Cancelando' até o robô largar");
  assert.ok(parada.parada_ate > new Date());
  assert.deepEqual(await doPedido(daB), antesB);
  assert.equal(antesB[0].status, "processando");
  assert.equal(await um("select bool_and(repete_erros) from xml_agendamentos where id=$1", [daB]), true, "a repetição das 22h do outro continua");
});

test("liberar não retoma nada; o pedido novo segue normalmente", async () => {
  await pedir(A); const [t] = await reservar(); await pedir(A, 1);
  await ativar(A, false); await ativar(A, true);
  assert.deepEqual(await reservar(), []);
  assert.deepEqual([await motivo(t), await motivo({ ...t, tentativa_id: ADM })], ["suspensa", "tentativa"]);
  const novo = await pedir(A);
  assert.equal((await reservar()).length, 1);
  await ativar(A, true);  // repetir "liberar" não é uma nova liberação
  assert.equal((await doPedido(novo))[0].status, "processando");
});

test("pedido que escapou da suspensão é cancelado na liberação", async () => {
  await ativar(A, false);
  const ag = "00000000-0000-4000-8000-0000000000f1";  // criado ao mesmo tempo, por quem ainda via o escritório ativo
  await db.query("insert into xml_agendamentos(id,org_id,competencia) values($1,$2,$3)", [ag, A, mes()]);
  await db.query("insert into xml_tarefas(agendamento_id,org_id,empresa_id,ie,nome,tipos) select $1,org_id,id,ie,nome,'{nfe_saida}' from xml_empresas where org_id=$2", [ag, A]);
  await ativar(A, true);
  assert.deepEqual(await doPedido(ag), [{ status: "cancelado", mensagem: AVISO }]);
});

test("a repetição das 22h não sobrevive nem nasce de um pedido anterior à suspensão", async () => {
  const erro = `update xml_tarefas set status='erro', detalhes='{"nfe_saida":{"situacao":"erro"}}', concluido_em=now() where id=$1`;
  await pedir(A, 1); const [t] = await reservar(); await db.query(erro, [t.id]);
  assert.equal(await um("select count(*)::int from xml_agendamentos where reprocessamento_automatico"), 1);
  // outro pedido: uma empresa deu erro, a outra ainda ia coletar
  await db.exec(`insert into xml_empresas(org_id,ie,cnpj,nome,acesso_id,tipos) select '${A}','160123459','44555666000181','Emp 9',id,'{nfe_saida}' from xml_acessos where org_id='${A}'`);
  const dois = await pedir(A, 2, "now() + interval '1 hour'");
  await db.query("update xml_tarefas set status='erro', detalhes='{\"nfe_saida\":{\"situacao\":\"erro\"}}' where id=(select id from xml_tarefas where agendamento_id=$1 limit 1)", [dois]);
  // e um que ainda espera o Drive e vai terminar com erro num serviço
  await pedir(A, 3, "now()", "array['nfe_saida','faturas']"); const lote = await reservar(); const [e] = lote;
  for (const x of lote.slice(1)) await db.query("update xml_tarefas set status='concluido' where id=$1", [x.id]);
  await registrar(e, campos({ detalhes: { nfe_saida: { situacao: "erro" }, faturas: { situacao: "concluido" } } }));
  const antes = await um("select count(*)::int from xml_agendamentos");
  await ativar(A, false); await ativar(A, true);
  assert.equal(await um("select xml_entrega_confirmar($1,$2,'acervo/1',$3)", [e.id, e.tentativa_id, "1".padStart(32, "0")]), true);
  assert.equal(await um("select count(*)::int from xml_tarefas where status in ('pendente','processando')"), 0);
  assert.equal(await um("select count(*)::int from xml_agendamentos"), antes, "nenhuma repetição nova");
  assert.equal((await tarefa(e.id)).status, "concluido");
});

test("o que já estava indo para o Drive espera a suspensão e termina na liberação", async () => {
  await pedir(A); const [t] = await reservar(); assert.equal(await registrar(t), true);
  await ativar(A, false);
  assert.equal((await tarefa(t.id)).status, "entregando");
  assert.equal(await um("select xml_entrega_autorizar($1,$2)", [t.id, t.tentativa_id]), false);
  await ativar(A, true);
  assert.equal(await um("select xml_entrega_autorizar($1,$2)", [t.id, t.tentativa_id]), true);
});

test("coleta terminada que o banco ainda não sabia: espera suspensa e é entregue na liberação", async () => {
  await pedir(A); const [t] = await reservar();
  await ativar(A, false);
  assert.deepEqual([await registrar(t), await motivo(t)], [false, "escritorio_inativo"], "o robô segura o pedido");
  await ativar(A, true);
  assert.deepEqual([await motivo(t), await registrar(t)], ["suspensa", true]);
  assert.deepEqual([(await tarefa(t.id)).status, await motivo(t)], ["entregando", null]);
  await um("select xml_entrega_confirmar($1,$2,'acervo/1',$3)", [t.id, t.tentativa_id, "1".padStart(32, "0")]);
  const fim = await tarefa(t.id);
  assert.deepEqual([fim.status, fim.mensagem, fim.parada_tentativa], ["concluido", "2 notas", null]);
  assert.equal(await motivo(t), "entregue");
});

test("coleta interrompida: o serviço que terminou é entregue e o pedido continua cancelado, com o motivo", async () => {
  await pedir(A); const [t] = await reservar();
  await ativar(A, false); await ativar(A, true);
  const parte = campos({ status: "cancelado", mensagem: "", detalhes: { nfe_saida: { situacao: "cancelado" }, faturas: { situacao: "concluido", mensagem: "1 arquivo(s)" } } });
  assert.equal(await registrar(t, parte), true);
  assert.equal((await tarefa(t.id)).detalhes.faturas.situacao, "aguardando_drive");
  await um("select xml_entrega_confirmar($1,$2,'acervo/1',$3)", [t.id, t.tentativa_id, "1".padStart(32, "0")]);
  const fim = await tarefa(t.id);
  assert.deepEqual([fim.status, fim.mensagem, fim.detalhes.faturas.situacao, fim.detalhes.nfe_saida.situacao], ["cancelado", AVISO, "concluido", "cancelado"]);
  assert.equal(await registrar(t, parte), true, "resposta perdida: não registra de novo");
  assert.equal(await motivo(t), "entregue");
  assert.deepEqual(await tarefa(t.id), fim);
});

test("só a suspensão aceita o resultado pela metade", async () => {
  await pedir(A); const [t] = await reservar();
  await assert.rejects(registrar(t, campos({ status: "cancelado" })), /Campos inválidos/);
});

test("pessoa que cancela depois da suspensão encerra de vez: nada é entregue", async () => {
  const ag = await pedir(A); const [t] = await reservar();
  await ativar(A, false); await ativar(A, true);
  await um("select xml_pedido_cancelar($1,$2)", [ag, A]);
  assert.deepEqual([await motivo(t), await registrar(t)], ["cancelada", false]);
  assert.equal((await tarefa(t.id)).mensagem, "Cancelado pelo usuário.", "a página não promete entregar o que tinha sido coletado");
});

test("pedido cancelado pela pessoa antes da suspensão não vira entrega", async () => {
  const ag = await pedir(A); const [t] = await reservar();
  await um("select xml_pedido_cancelar($1,$2)", [ag, A]);
  await ativar(A, false); await ativar(A, true);
  assert.deepEqual([await motivo(t), await registrar(t)], ["cancelada", false]);
});

test("reserva que venceu antes da suspensão: a coleta que tinha terminado ainda é entregue", async () => {
  await pedir(A); const [t] = await reservar(); await pedir(B);
  await db.exec("update xml_tarefas set reserva_ate = now() - interval '1 minute'");
  await um("select xml_pausar_agendamento(id, true) from xml_agendamentos where org_id=$1", [A]);
  await db.exec("update xml_tarefas set tentar_novamente_em = now() + interval '1 hour'");
  await reservar();  // devolve a vencida à fila
  assert.deepEqual([(await tarefa(t.id)).status, (await tarefa(t.id)).tentativa_id], ["pendente", null]);
  await ativar(A, false);
  assert.deepEqual([await motivo(t), await registrar(t)], ["escritorio_inativo", false], "suspenso, nem ela entra");
  await ativar(A, true);
  assert.deepEqual([await motivo(t), await registrar(t)], ["suspensa", true]);
  assert.equal((await tarefa(t.id)).status, "entregando");
  assert.equal(await motivo({ ...t, tentativa_id: ADM }), "tentativa", "outra tentativa não entra depois");
});

test("registro atrasado: só o pedido mais novo do mesmo mês fica na frente dele", async () => {
  await db.exec(`alter table organizacoes disable trigger xml_drive_rota_mudar; update organizacoes set drive_rotas='{"sefaz_pb":"nova"}' where id='${A}';
    alter table organizacoes enable trigger xml_drive_rota_mudar; insert into xml_pastas_entrega(org_id,ie,codigo,apelido) values('${A}','160123451','7','Emp')`);
  const md5 = (n) => String(n).padStart(32, "0");
  const doc = (n, nome = "anual") => JSON.stringify([{ servico: "faturas", caminho: `acervo/${nome}`, md5: md5(n), tamanho: 1 }]);
  const estado = (n) => um("select estado from xml_entregas where caminho='acervo/anual' and md5=$1", [md5(n)]);
  const reserva = await um("select xml_publicador_reservar($1)", [A]);
  const refeitos = (t) => um("select xml_pasta_ler($1,$2,'160123451',$3,$4)->'ja_refeitos'", [A, reserva, mes(), t.id]);
  const coletar = async (n) => { await pedir(A, n); return (await reservar())[0]; };
  const velho = await coletar(1); await registrar(velho, campos(), doc(1));  // a planilha anual do MEI é a mesma em todos os meses
  const suspenso = await coletar(0);
  await ativar(A, false); await ativar(A, true);
  await registrar(await coletar(2), campos(), doc(9, "outro"));
  assert.deepEqual(await refeitos(suspenso), [], "pedido de outro mês não conta");
  await registrar(suspenso, campos(), doc(2));
  assert.deepEqual([await estado(1), await estado(2)], ["cancelada", "pendente"], "o conteúdo do mais velho é trocado normalmente");
  await db.exec("update xml_entregas set estado='confirmada', confirmada_em=now(); update xml_agendamentos set criado_em = criado_em - interval '2 hours'");
  await db.query("update xml_tarefas set status='concluido' where id=$1", [suspenso.id]);
  assert.deepEqual(await refeitos(suspenso), [], "o próprio pedido não conta");
  const novo = await coletar(0);
  assert.deepEqual(await refeitos(suspenso), [], "coleta ainda sem resultado não conta");
  await registrar(novo, campos(), doc(4));
  assert.deepEqual([await refeitos(suspenso), await refeitos(novo), await refeitos(velho)], [["faturas", "nfe_saida"], [], []]);
  await um("select xml_pedido_cancelar(agendamento_id, org_id) from xml_tarefas where id=$1", [novo.id]);
  assert.deepEqual(await refeitos(suspenso), [], "o que uma pessoa cancelou não conta");
});

test("arquivo refeito por pedido que uma pessoa cancelou não some do registro atrasado", async () => {
  const doc = (n) => JSON.stringify([{ servico: "faturas", caminho: "acervo/anual", md5: String(n).padStart(32, "0"), tamanho: 1 }]);
  await pedir(A); const [suspenso] = await reservar();
  await ativar(A, false); await ativar(A, true);
  const ag = await pedir(A); const [novo] = await reservar(); await registrar(novo, campos(), doc(2));
  await um("select xml_pedido_cancelar($1,$2)", [ag, A]);
  await registrar(suspenso, campos(), doc(1));
  assert.equal((await tarefa(suspenso.id)).status, "entregando", "não pode terminar como concluído sem ter o que entregar");
});

test("tentativa vencida e substituída não toma a tarefa depois da liberação", async () => {
  await pedir(A); const [vencida] = await reservar();
  await db.exec("update xml_tarefas set reserva_ate = now() - interval '1 minute'");
  const [atual] = await reservar();
  assert.equal(atual.id, vencida.id);
  await ativar(A, false); await ativar(A, true);
  assert.equal(await registrar(vencida), false);
  assert.equal(await registrar(atual), true);
});

test("lote de três empresas: a pronta segue, a interrompida entrega o que terminou, a terceira para, e o mês aceita pedido novo", async () => {
  for (const n of [3, 4]) await db.exec(`insert into xml_empresas(org_id,ie,cnpj,nome,acesso_id,tipos) select '${A}','16012345${n}','1122233300018${n}','Emp ${n}',id,'{nfe_saida}' from xml_acessos where org_id='${A}'`);
  await pedir(A); const [pronta, meio, parada] = await reservar();
  const confirmar = (t, n) => um("select xml_entrega_confirmar($1,$2,$3,$4)", [t.id, t.tentativa_id, `acervo/${n}`, String(n).padStart(32, "0")]);
  await registrar(pronta, campos(), arqs(1));
  await ativar(A, false);
  assert.deepEqual([(await tarefa(pronta.id)).status, (await tarefa(meio.id)).status, (await tarefa(parada.id)).status], ["entregando", "cancelado", "cancelado"]);
  await ativar(A, true);
  await registrar(meio, campos({ status: "cancelado", detalhes: { nfe_saida: { situacao: "cancelado" }, faturas: { situacao: "concluido" } } }), arqs(2));
  await confirmar(pronta, 1);
  assert.deepEqual(await reservar(), [], "nada voltou à fila");
  await ativar(A, false); await ativar(A, true);  // suspenso de novo, com uma entrega aberta
  assert.equal((await tarefa(meio.id)).status, "entregando");
  await confirmar(meio, 2);
  assert.deepEqual([(await tarefa(pronta.id)).status, (await tarefa(meio.id)).status, (await tarefa(meio.id)).mensagem], ["concluido", "cancelado", AVISO]);
  await pedir(A); assert.equal((await reservar()).length, 3);
});

test("sem as migrações anteriores atualizadas, esta recusa entrar em vez de quebrar toda suspensão", async () => {
  await db.exec("alter table xml_tarefas rename column suspensa_em to antes");
  try { await assert.rejects(db.exec(migracao), /desde a 20261218100000/); } finally { await db.exec("rollback; alter table xml_tarefas rename column antes to suspensa_em"); }
});

test("nenhuma chamada antiga do robô mexe na tarefa cancelada pela suspensão", async () => {
  await pedir(A); const [t] = await reservar();
  await ativar(A, false); await ativar(A, true);
  const antes = await tarefa(t.id);
  for (const sql of ["xml_atualizar_tarefa_reservada($1,$2,'{\"status\":\"concluido\"}')", "xml_devolver_tarefa_reservada($1,$2)", "xml_tarefa_adiar($1,$2,'x')", "xml_entrega_autorizar($1,$2)", "xml_entrega_anotar($1,$2,'x')"])
    assert.equal(await um(`select ${sql}`, [t.id, t.tentativa_id]), false, sql);
  assert.deepEqual(await tarefa(t.id), antes);
});

test("administrador não cria repetição com o escritório suspenso", async () => {
  await db.exec(`insert into auth.users values('${ADM}'); insert into perfis(id,org_id,nome,email,papel,ativo) values('${ADM}','${B}','Adm','adm@ficticio.test','admin',true)
    on conflict (id) do update set papel='admin', ativo=true; select set_config('t.uid','${ADM}',false);`);
  const ag = await pedir(A); const [t] = await reservar();
  await db.query("update xml_tarefas set status='erro', detalhes='{\"nfe_saida\":{\"situacao\":\"erro\"}}' where id=$1", [t.id]);
  await ativar(A, false);
  await assert.rejects(um("select xml_reprocessar_erros_sefaz($1)", [ag]), /suspenso/);
  await ativar(A, true);
  assert.ok(await um("select xml_reprocessar_erros_sefaz($1)", [ag]), "liberado, a pessoa pode pedir de novo");
});

test("só o banco chama a função do gatilho", async () => {
  for (const papel of ["anon", "authenticated", "service_role"])
    assert.equal(await um("select has_function_privilege($1, 'public.xml_suspensao_cancelar()', 'execute')", [papel]), false, papel);
});
