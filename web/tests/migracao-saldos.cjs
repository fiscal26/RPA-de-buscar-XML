// Aceite opt-in: instalação/atualização/reaplicação em PostgreSQL nativo descartável.
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {iniciar}=require('./fixtures/painel-postgres.cjs');
(async()=>{const s=await iniciar();try{
 const schema=fs.readFileSync(path.join(__dirname,'../supabase/schema.sql'),'utf8');
 s.sql('create database pr76_atualizacao;');
 const sql=t=>s.sql(t,'pr76_atualizacao');
 sql(`create schema auth;create table auth.users(id uuid primary key);create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claims',true)::json->>'sub','')::uuid$$;grant usage on schema auth to authenticated;grant execute on function auth.uid() to authenticated;`);
 sql(schema);sql("select xml_api_registrar_saldo('2captcha',5,'USD',0,'');");sql(s.migracao);sql(s.migracao);
 const ler=()=>JSON.parse(sql(`select json_build_object('saldo',saldo::float8,'sem_idade',saldo_lido_em is null,'atual',saldo_lido_em=atualizado_em,'aviso',aviso) from xml_api_saldos where servico='2captcha';`));
 assert.deepEqual(ler(),{saldo:5,sem_idade:true,atual:null,aviso:''});
 sql("select xml_api_registrar_saldo('2captcha',null,'USD',0,'falha fictícia');");assert.equal(ler().saldo,5);assert.equal(ler().sem_idade,true);
 sql("select xml_api_registrar_saldo('2captcha',7,'USD',0,'');");assert.equal(ler().atual,true);const sucesso=sql("select saldo_lido_em from xml_api_saldos where servico='2captcha';");
 sql(schema);sql(s.migracao);sql(s.migracao);assert.equal(sql("select saldo_lido_em from xml_api_saldos where servico='2captcha';"),sucesso);assert.equal(ler().saldo,7);
 const privilegios=JSON.parse(sql("select json_build_object('anon',has_function_privilege('anon','xml_api_registrar_saldo(text,numeric,text,integer,text)','execute'),'usuario',has_function_privilege('authenticated','xml_api_registrar_saldo(text,numeric,text,integer,text)','execute'),'robo',has_function_privilege('service_role','xml_api_registrar_saldo(text,numeric,text,integer,text)','execute'));"));assert.deepEqual(privilegios,{anon:false,usuario:false,robo:true});
 const colunas=JSON.parse(s.sql("select json_build_object('tabela',has_table_privilege('authenticated','xml_acessos','select'),'login',has_column_privilege('authenticated','xml_acessos','login','select'),'segredo',has_column_privilege('authenticated','xml_acessos','senha_cifrada','select'));"));assert.deepEqual(colunas,{tabela:false,login:true,segredo:false});
 const cab={Authorization:'Bearer '+s.token('authenticated',s.ids.gestor)};
 const leitura=await fetch(s.url+'/rest/v1/xml_api_saldos?select=*',{headers:cab});assert.equal(leitura.status,200);assert.deepEqual(await leitura.json(),[]);
 const gravacao=await fetch(s.url+'/rest/v1/rpc/xml_api_registrar_saldo',{method:'POST',headers:{...cab,'content-type':'application/json'},body:JSON.stringify({p_servico:'2captcha',p_saldo:100,p_unidade:'USD',p_usos:0,p_aviso:''})});assert.equal(gravacao.status,403);
 const nomes=fs.readdirSync(path.join(__dirname,'../supabase/migrations')).filter(f=>f.endsWith('.sql'));const versoes=nomes.map(n=>n.split('_')[0]);assert.equal(new Set(versoes).size,versoes.length);assert.ok(!nomes.includes('20261207140000_saldo_ultima_leitura.sql'));assert.ok(nomes.includes('20261209230000_saldo_ultima_leitura.sql'));assert.ok(!versoes.includes('20261207140000'));
 console.log('✓ PostgreSQL nativo: instalação nova, atualização com saldo legado, falha/recuperação, esquema + migração reaplicados, grants/RLS e versão distinta da versão B01 reportada.');
 console.log('Limite: a migração SQL do B01 dd26d081 não está disponível; sua composição integral permanece pendente.');
}finally{await s.fechar();}})().catch(e=>{console.error(e.stderr?.toString()||e);process.exitCode=1;});
