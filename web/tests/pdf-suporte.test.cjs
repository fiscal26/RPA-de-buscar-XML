// R65. Uma ocorrência do CT-e, um e-mail pendente até o provedor aceitar.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require("typescript");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

test("PDF de CT-e corrigido aparece uma vez, sobrevive à falha de envio e só vai ao suporte", async () => {
  const banco = new PGlite({ extensions: { pgcrypto } });
  try {
    await banco.exec(`create schema auth; create table auth.users(id uuid primary key);
      create role anon; create role authenticated; create role service_role bypassrls;
      create function auth.uid() returns uuid language sql stable as $$select null::uuid$$;`);
    await banco.exec(fs.readFileSync(require.resolve("../supabase/schema.sql"), "utf8"));
    await banco.exec(`with o as (insert into organizacoes(nome) values('Teste') returning id),
      a as (insert into xml_agendamentos(org_id,competencia) select id,'2026-11-01' from o returning id,org_id)
      insert into xml_tarefas(org_id,agendamento_id,ie,tipos,detalhes)
      select org_id,id,'160123453',array['cte'],
        '{"cte_dest":{"pdf":{"refeitos":["chave-privada.pdf"]}},"cte_rem":{"pdf":{"pendentes":1}}}'::jsonb from a;
      update xml_tarefas set detalhes=detalhes;`);
    const estado = async () => (await banco.query("select servico,enviado_em from xml_avisos_pdf_suporte")).rows;
    assert.deepEqual(await estado(), [{servico:"cte_dest",enviado_em:null}]);
    const db = {
      async rpc(nome, {p_lote}) {
        assert.equal(nome, "xml_reservar_avisos_pdf");
        return {data:(await banco.query("select * from xml_reservar_avisos_pdf($1)",[p_lote])).rows};
      },
      from(tabela) { assert.equal(tabela,"xml_avisos_pdf_suporte"); return this; },
      update(campos) { this.campos=campos; return this; },
      eq(coluna,id) { assert.equal(coluna,"lote"); this.lote=id; return this; },
      async is() {
        const r=await banco.query("update xml_avisos_pdf_suporte set enviado_em=$1,reservado_ate=null where lote=$2 and enviado_em is null returning tarefa",[this.campos.enviado_em,this.lote]);
        return {count:r.rows.length};
      },
    };
    const emails=[];
    const contexto = {exports:{}, process:{env:{EMAIL_SUPORTE:"suporte@example.invalid"}}, require(nome) {
      if (nome==="server-only") return {};
      if (nome==="node:crypto") return require(nome);
      if (nome==="@/lib/supabase/admin") return {clienteAdmin:()=>db};
      if (nome==="@/lib/xml") return {nomeTipo:()=>"CT-e Destinatário"};
      if (nome==="@/lib/email") return {enviarEmail:async e=>{emails.push(e);return emails.length===1?"indisponível":null;}};
      throw Error(nome);
    }};
    const fonte=fs.readFileSync(require.resolve("../lib/alertas-pdf.ts"),"utf8");
    vm.runInNewContext(ts.transpileModule(fonte,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText,contexto);
    const enviar=contexto.exports.avisarSuportePdf;
    assert.ok((await enviar()).erro);
    assert.equal((await estado())[0].enviado_em,null);
    await banco.exec("update xml_avisos_pdf_suporte set reservado_ate=now()-interval '1 minute'");
    assert.equal((await enviar()).enviados,1);
    assert.ok((await estado())[0].enviado_em);
    assert.equal((await enviar()).enviados,0);
    assert.equal(emails.length,2);
    assert.ok(emails.every(e=>e.para.email==="suporte@example.invalid" && !JSON.stringify(e).includes("chave-privada")));
  } finally { await banco.close(); }
});
