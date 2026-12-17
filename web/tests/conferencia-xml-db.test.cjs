const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { PGlite } = require('@electric-sql/pglite');
const { pgcrypto } = require('@electric-sql/pglite/contrib/pgcrypto');

const schema = fs.readFileSync(path.join(__dirname, '../supabase/schema.sql'), 'utf8');
const id = (n) => '00000000-0000-4000-8000-' + String(n).padStart(12, '0');

test('o RPC ATF conserva a conferência e o filtro do sino respeita o escritório sob RLS', async () => {
  const db = new PGlite({ extensions: { pgcrypto } });
  try {
    await db.exec(`create role anon; create role authenticated; create role service_role bypassrls;
      create schema auth; create table auth.users(id uuid primary key);
      create function auth.uid() returns uuid language sql stable as
        $$ select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;`);
    await db.exec(schema);
    await db.exec(`grant usage on schema auth to authenticated;
      grant select on public.xml_tarefas to authenticated;
      insert into auth.users values ('${id(1)}'), ('${id(2)}');
      insert into public.organizacoes (id,nome) values ('${id(11)}','Escritório A'), ('${id(12)}','Escritório B');
      insert into public.perfis (id,org_id,nome,email,papel) values
        ('${id(1)}','${id(11)}','Gestor A','a@example.test','gestor'),
        ('${id(2)}','${id(12)}','Gestor B','b@example.test','gestor');
      insert into public.xml_agendamentos (id,org_id,competencia,executar_em,origem) values
        ('${id(21)}','${id(11)}','2026-09-01',now(),'sefaz'),
        ('${id(22)}','${id(12)}','2026-09-01',now(),'sefaz'),
        ('${id(23)}','${id(11)}','2026-10-01',now(),'sefaz');
      insert into public.xml_tarefas (id,org_id,agendamento_id,ie,tipos,status,tentativa_id,reserva_ate) values
        ('${id(31)}','${id(11)}','${id(21)}','160123453',array['nfe_saida'],'processando','${id(41)}',now()+interval '1 minute'),
        ('${id(32)}','${id(12)}','${id(22)}','160123453',array['nfe_saida'],'processando','${id(42)}',now()+interval '1 minute'),
        ('${id(33)}','${id(11)}','${id(23)}','160123453',array['nfe_saida'],'concluido',null,null);`);
    const detalhes = { nfe_saida: { situacao: 'erro', sem_notas: false, valor: 89.21 },
      conferencia_xml: { competencia: '2026-09', servicos: { nfe_saida: {
        quantidade: 1, assinatura: 'a'.repeat(64), aviso_gravado: true, copias_destacadas: true,
      } } } };
    await db.exec('set role service_role');
    for (const [tarefa, tentativa] of [[31, 41], [32, 42]]) {
      const { rows } = await db.query('select public.xml_atualizar_tarefa_reservada($1,$2,$3) as gravou',
        [id(tarefa), id(tentativa), JSON.stringify({ status: 'erro', qtd_xml: 1, detalhes })]);
      assert.equal(rows[0].gravou, true);
    }
    await db.exec('reset role; set role authenticated');
    for (const [usuario, org, agendamento] of [[1, 11, 21], [2, 12, 22]]) {
      await db.query("select set_config('request.jwt.claim.sub',$1,false)", [id(usuario)]);
      const { rows } = await db.query(`select org_id, agendamento_id, detalhes, status from public.xml_tarefas
        where detalhes->'conferencia_xml' is not null and status <> 'cancelado'`);
      assert.deepEqual(rows, [{ org_id: id(org), agendamento_id: id(agendamento), detalhes, status: 'erro' }]);
    }
  } finally {
    await db.close();
  }
});
