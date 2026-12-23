const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { PGlite } = require('@electric-sql/pglite');
const { pgcrypto } = require('@electric-sql/pglite/contrib/pgcrypto');

test('reprocessamento SEFAZ: limite, horário, serviços, permissões e repetição', async(t)=>{
  const db = new PGlite({extensions:{pgcrypto}});
  const org='00000000-0000-4000-8000-000000000001', outro='00000000-0000-4000-8000-000000000002', user='00000000-0000-4000-8000-000000000011';
  const q=async(s,p=[]) => (await db.query(s,p)).rows;
  try {
    await db.exec(`create schema auth; create table auth.users(id uuid primary key);
      create role anon; create role authenticated; create role service_role bypassrls;
      create function auth.uid() returns uuid language sql stable as $$ select nullif(current_setting('test.uid',true),'')::uuid $$;
      grant usage on schema auth to authenticated; grant execute on function auth.uid() to authenticated;`);
    await db.exec(fs.readFileSync(path.join(__dirname,'../supabase/schema.sql'),'utf8'));
    // Testa a versão atual do schema (antes recarregava a 20261115002947 por cima e testava código já substituído).
    const migracaoAtual=path.join(__dirname,'../supabase/migrations/20261224100000_fila_pausa_repeticao.sql');
    await db.exec(`insert into auth.users values ('${user}');
      insert into organizacoes(id,nome) values ('${org}','A'),('${outro}','B');
      insert into perfis(id,org_id,nome,email,papel) values ('${user}','${org}','Gestor','a@example.test','gestor');
      select set_config('test.uid','${user}',false);
      insert into xml_acessos(org_id,login,senha_cifrada) values ('${org}','login-a','v1:x'),('${outro}','login-b','v1:x');
      insert into xml_empresas(org_id,ie,nome,tipos,acesso_id) select '${org}',lpad(i::text,9,'0'),'Empresa '||i,array['nfe_saida','nfce'],
        (select id from xml_acessos where org_id='${org}') from generate_series(1,16) i;
      insert into xml_empresas(org_id,ie,nome,tipos,acesso_id) values ('${outro}','000000001','Empresa B',array['nfe_saida','nfce'],
        (select id from xml_acessos where org_id='${outro}'));`);
    const agendar=async(n,origem='sefaz',escritorio=org)=>{
      const [a]=await q(`insert into xml_agendamentos(org_id,criado_por,competencia,total,origem) values($1,$2,'2026-09-01',$3,$4) returning id`,[escritorio,user,n,origem]);
      await q(`insert into xml_tarefas(org_id,agendamento_id,empresa_id,ie,nome,tipos) select $2,$1,id,ie,nome,array['nfe_saida','nfce'] from xml_empresas where org_id=$2 order by ie limit $3`,[a.id,escritorio,n]);return a.id;
    };
    const filhos=id=>q('select * from xml_agendamentos where reprocessamento_de=$1',[id]);
    const falhar=async id=>q(`update xml_tarefas set status='erro',detalhes='{"nfe_saida":{"situacao":"concluido","arquivos":1},"nfce":{"situacao":"erro"}}' where agendamento_id=$1`,[id]);
    await t.test('22h em Brasília, inclusive virada de data e limite exato',async()=>{
      for(const [agora,esperado] of [['2026-11-15T00:30:00Z','2026-11-15T01:00:00Z'],['2026-11-15T01:00:00Z','2026-11-16T01:00:00Z'],['2026-11-15T03:00:00Z','2026-11-16T01:00:00Z']]) {
        const [r]=await q('select xml_proxima_22h($1)::text as hora',[agora]);
        assert.equal(Date.parse(r.hora),Date.parse(esperado));
      }
    });
    await t.test('CT-e parcial e serviços sem movimento preservam o que já terminou',async()=>{
      const [r]=await q(`select xml_tipos_com_erro('concluido',array['cte','nfce','nfe_saida'],$1::jsonb) as tipos`,
        [JSON.stringify({cte_rem:{situacao:'erro'},cte_dest:{situacao:'concluido'},nfce:{sem_notas:true},nfe_saida:{arquivos:3}})]);
      assert.deepEqual(r.tipos,['cte_rem']);
    });
    const pequeno=await agendar(14);
    await q("update xml_tarefas set status='erro' where agendamento_id=$1",[pequeno]);
    // D5 revogou o mínimo de 15: qualquer quantidade de erros cria a repetição automática, uma vez
    await t.test('14 empresas com erros criam um automático às 22h',async()=>{
      const f=await filhos(pequeno);assert.equal(f.length,1);assert.equal(f[0].reprocessamento_automatico,true);assert.equal(f[0].total,14);
      assert.equal((await q('select executar_em=xml_proxima_22h(now()) as ok from xml_agendamentos where id=$1',[f[0].id]))[0].ok,true);
    });
    await falhar(pequeno);
    await t.test('corrigir o detalhe de uma tarefa terminada não cria outro automático',async()=>assert.equal((await filhos(pequeno)).length,1));
    await t.test('gestor cria uma tentativa imediata apenas dos serviços com erro',async()=>{
      await db.exec('set role authenticated');
      const [r]=await q('select xml_reprocessar_erros_sefaz($1) as id',[pequeno]);
      const [repetido]=await q('select xml_reprocessar_erros_sefaz($1) as id',[pequeno]);assert.equal(r.id,repetido.id);
      await db.exec('reset role');
      const tarefas=await q('select tipos,status from xml_tarefas where agendamento_id=$1',[r.id]);
      assert.equal(tarefas.length,14); assert.deepEqual(tarefas[0].tipos,['nfce']);assert.equal(tarefas[0].status,'pendente');
      // D5: a automática que não começou passa a valer agora (é a mesma); nenhuma segunda repetição
      const f=await filhos(pequeno);assert.equal(f.length,1);assert.equal(f[0].id,r.id);
      assert.equal((await q('select executar_em<=now() as ok from xml_agendamentos where id=$1',[r.id]))[0].ok,true);
    });
    await t.test('sem automática (pedido antigo), o gestor cria a repetição manual',async()=>{
      const antigo=await agendar(3);
      // outra competência: nesta, as mesmas empresas já estão na repetição de cima, e a mesma empresa não fica ativa em dois
      await q("update xml_agendamentos set repete_erros=false, competencia='2026-08-01' where id=$1",[antigo]);
      await falhar(antigo);
      assert.equal((await filhos(antigo)).length,0);
      await db.exec('set role authenticated');
      let r;
      try {[r]=await q('select xml_reprocessar_erros_sefaz($1) as id',[antigo]);} finally {await db.exec('reset role');}
      const [f]=await filhos(antigo);assert.equal(f.id,r.id);assert.equal(f.reprocessamento_automatico,false);
      assert.equal((await q('select executar_em<=now() as ok from xml_agendamentos where id=$1',[r.id]))[0].ok,true);
      assert.deepEqual((await q('select tipos from xml_tarefas where agendamento_id=$1',[r.id])).map(x=>x.tipos),[['nfce'],['nfce'],['nfce']]);
    });
    const grande=await agendar(16);
    await q(`update xml_tarefas set status='erro' where id in (select id from xml_tarefas where agendamento_id=$1 limit 15)`,[grande]);
    await t.test('espera o restante terminar mesmo já tendo 15 erros',async()=>assert.equal((await filhos(grande)).length,0));
    await q(`update xml_tarefas set status='sem_notas' where agendamento_id=$1 and status='pendente'`,[grande]);
    await t.test('15 empresas criam automático às 22h sem repetir a empresa sem movimento',async()=>{
      const [a]=await filhos(grande);assert.equal(a.total,15);assert.equal(a.reprocessamento_automatico,true);
      assert.equal((await q('select executar_em=xml_proxima_22h(now()) as ok from xml_agendamentos where id=$1',[a.id]))[0].ok,true);
      assert.equal((await q('select count(*)::int as n from xml_tarefas where agendamento_id=$1',[a.id]))[0].n,15);
    });
    await t.test('novas atualizações e cliques manuais não duplicam o automático',async()=>{
      await q("update xml_tarefas set detalhes=detalhes where agendamento_id=$1",[grande]);
      const [r]=await q('select xml_reprocessar_erros_sefaz($1) as id',[grande]);assert.equal(r.id,(await filhos(grande))[0].id);
      assert.equal((await filhos(grande)).length,1);
    });
    await t.test('falhas na tentativa automática não criam ciclo noturno',async()=>{
      const [a]=await filhos(grande);await falhar(a.id);assert.equal((await filhos(a.id)).length,0);
    });
    await t.test('não agenda NFS-e automaticamente',async()=>{
      const a=await agendar(15,'nfse');await falhar(a);assert.equal((await filhos(a)).length,0);
    });
    await t.test('reaplicar migração preserva tentativas e histórico',async()=>{
      const antes=await filhos(grande);
      await db.exec(fs.readFileSync(migracaoAtual,'utf8'));
      assert.equal((await filhos(grande))[0].id,antes[0].id);
    });
    await t.test('suspender cancela também a repetição já marcada para as 22h', async () => {
      const original = await agendar(1, 'sefaz', outro);
      await falhar(original);
      const [auto] = await filhos(original);
      assert.equal(auto.reprocessamento_automatico, true);
      const estados = () => q('select status from xml_tarefas where agendamento_id=$1', [auto.id]);
      assert.deepEqual(await estados(), [{ status: 'pendente' }]);
      await q('update organizacoes set ativo=false where id=$1', [outro]);
      await q('update organizacoes set ativo=true where id=$1', [outro]);
      await q('update xml_agendamentos set executar_em=now() where id=$1', [auto.id]);
      assert.deepEqual(await estados(), [{ status: 'cancelado' }]);
      assert.equal((await filhos(original)).length, 1);
    });
    await t.test('outro escritório, perfil inativo e sessão ausente são recusados',async()=>{
      await db.exec('set role authenticated');
      await assert.rejects(q('select xml_criar_reprocessamento_sefaz($1,true)',[grande]),/permission denied/);
      await db.exec('reset role');
      const alheio=await agendar(1,'sefaz',outro);await falhar(alheio);
      await assert.rejects(q('select xml_reprocessar_erros_sefaz($1)',[alheio]),/Sem permissão/);
      await q("update perfis set papel='usuario' where id=$1",[user]);
      assert.equal((await q('select xml_reprocessar_erros_sefaz($1) as id',[pequeno]))[0].id,(await filhos(pequeno))[0].id);
      await q("update perfis set ativo=false where id=$1",[user]);
      await assert.rejects(q('select xml_reprocessar_erros_sefaz($1)',[pequeno]),/Sem permissão/);
      await db.exec("select set_config('test.uid','',false)");
      await assert.rejects(q('select xml_reprocessar_erros_sefaz($1)',[pequeno]),/Sem permissão/);
    });
  } finally {await db.close();}
});
