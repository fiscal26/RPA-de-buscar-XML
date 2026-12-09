// Next/SDK reais, PostgreSQL/PostgREST nativos descartáveis; sessão e provedores fictícios.
const assert = require("node:assert/strict"),
  fs = require("node:fs"),
  path = require("node:path"),
  os = require("node:os"),
  net = require("node:net");
const { spawn, execFile, execFileSync } = require("node:child_process");
const { chromium } = require("@playwright/test");
const { iniciar } = require("./fixtures/painel-postgres.cjs");
const root = path.resolve(__dirname, ".."),
  pasta = fs.mkdtempSync(path.join(os.tmpdir(), "xml-painel-")),
  app = path.join(pasta, "web");
let sim, browser, server;
const resultados = [];
const esperar = (ms) => new Promise((r) => setTimeout(r, ms));
const teste = async (nome, fn) => {
  await fn();
  resultados.push(nome);
  console.log("✓ " + nome);
};
const id = (n) => "10000000-0000-4000-8000-" + String(n).padStart(12, "0");
const valor = (v) => "'" + String(v).replaceAll("'", "''") + "'";
function inserir(tabela, rows) {
  if (!rows.length) return;
  const keys = Object.keys(rows[0]);
  sim.sql(
    `insert into ${tabela} (${keys.join(",")}) values ${rows
      .map(
        (r) =>
          "(" +
          keys
            .map((k) => {
              const v = r[k];
              if (v === null) return "null";
              if (Array.isArray(v))
                return "array[" + v.map(valor).join(",") + "]::text[]";
              if (typeof v === "object")
                return valor(JSON.stringify(v)) + "::jsonb";
              return valor(v);
            })
            .join(",") +
          ")",
      )
      .join(",")};`,
  );
}
(async () => {
  sim = await iniciar();
  console.log(sim.versao);
  const { org, outra } = sim.ids,
    cnpj = "11222333000181";
  const ags = Array.from({ length: 61 }, (_, i) => ({
    id: id(i + 1),
    org_id: org,
    nome_arquivo: "Agenda Fictícia " + i,
    competencia: [1, 2, 60].includes(i) ? "2026-10-01" : "2026-11-01",
    origem: [3, 59].includes(i) ? "nfse" : "sefaz",
    total: 1,
    criado_em: new Date(Date.UTC(2026, 11, 9) - i * 86400000).toISOString(),
  }));
  ags[59].competencia = "2026-10-01";
  inserir("xml_agendamentos", ags);
  inserir("xml_agendamentos", [
    {
      ...ags[60],
      id: id(90),
      org_id: outra,
      nome_arquivo: "Agenda de outro escritório",
    },
  ]);
  inserir("xml_empresas", [
    {
      id: id(500),
      org_id: org,
      ie: "161234567",
      cnpj,
      nome: "MEI e Empresa Alfa",
      tipos: ["mei"],
    },
    {
      id: id(501),
      org_id: outra,
      ie: "161234567",
      cnpj,
      nome: "Empresa Restrita B",
      tipos: ["nfe_saida"],
    },
  ]);
  const t = (n, ag, status, tipos, detalhes, nome = "Empresa Alfa") => ({
    id: id(1000 + n),
    org_id: org,
    empresa_id: id(500),
    agendamento_id: ags[ag].id,
    ie: ag === 3 || ag === 59 ? cnpj : "161234567",
    nome,
    status,
    tipos,
    detalhes,
    concluido_em:
      status === "processando"
        ? null
        : new Date(Date.parse(ags[ag].criado_em) + 3600000).toISOString(),
  });
  const rows = [
    t(0, 0, "concluido", ["nfe_saida"], {
      nfe_saida: { situacao: "concluido" },
    }),
    t(1, 1, "concluido", ["nfe_saida"], {
      nfe_saida: { situacao: "concluido" },
    }),
    t(2, 2, "processando", ["nfe_entrada"], {}),
    t(3, 3, "concluido", ["nfse_emitidas"], {
      nfse_emitidas: { situacao: "concluido" },
    }),
    t(4, 4, "concluido", ["nfe_saida"], {
      nfe_saida: { situacao: "estado_futuro" },
    }),
    t(59, 59, "fora_do_ar", ["nfse_emitidas"], {}, "Pendência NFS-e antiga"),
    t(
      60,
      60,
      "erro",
      ["nfe_saida", "nfe_entrada"],
      { nfe_saida: { situacao: "erro" }, nfe_entrada: { situacao: "erro" } },
      "Pendência SEFAZ antiga",
    ),
  ];
  inserir("xml_tarefas", rows);
  inserir("xml_tarefas", [
    {
      ...rows.at(-1),
      id: id(1900),
      org_id: outra,
      empresa_id: id(501),
      agendamento_id: id(90),
      nome: "Pendência Restrita B",
    },
  ]);
  const ano = new Date().getFullYear();
  inserir("xml_mei_cadastros", [
    {
      org_id: org,
      cnpj,
      nome: "MEI e Empresa Alfa",
      ativo: true,
      inicio_atividade: "2020-01-01",
      inicio_mei: "2020-01-01",
    },
  ]);
  inserir("xml_mei_meses", [
    {
      org_id: org,
      ie: "161234567",
      nome: "MEI e Empresa Alfa",
      competencia: `${ano}-01-01`,
      saidas: 100,
      entradas: 0,
      cartao: 150,
      simei: true,
      inicio_atividade: "2020-01-01",
      sem_movimento: false,
      consultado_em: new Date().toISOString(),
    },
    {
      org_id: org,
      ie: "161234567",
      nome: "MEI e Empresa Alfa",
      competencia: `${ano}-02-01`,
      saidas: 200,
      entradas: 0,
      cartao: 100,
      simei: true,
      inicio_atividade: "2020-01-01",
      sem_movimento: false,
      consultado_em: new Date().toISOString(),
    },
  ]);
  fs.cpSync(root, app, {
    recursive: true,
    filter: (f) =>
      !path
        .relative(root, f)
        .split(path.sep)
        .some(
          (p) =>
            ["node_modules", ".next", ".git", ".vercel"].includes(p) ||
            p.startsWith(".env"),
        ),
  });
  fs.symlinkSync(
    path.join(root, "node_modules"),
    path.join(app, "node_modules"),
    "dir",
  );
  if (process.env.PAINEL_REF) {
    for (const f of [
      "app/painel/page.tsx",
      "app/painel/SaldosApi.tsx",
      "app/painel/agendamentos/page.tsx",
      "lib/painel.ts",
      "lib/saldos-api.ts",
    ])
      fs.writeFileSync(
        path.join(app, f),
        execFileSync("git", ["show", `${process.env.PAINEL_REF}:web/${f}`], {
          cwd: root,
        }),
      );
  }
  fs.writeFileSync(
    path.join(app, "lib/sessao.ts"),
    `import {headers} from 'next/headers';import {createClient} from '@supabase/supabase-js';export async function contexto(){const h=await headers();const gestor=h.get('x-painel-papel')==='gestor';const supabase=createClient(process.env.NEXT_PUBLIC_SUPABASE_URL!,gestor?process.env.TEST_GESTOR_JWT!:process.env.TEST_ADMIN_JWT!,{auth:{persistSession:false,autoRefreshToken:false}});const id=gestor?'${sim.ids.gestor}':'${sim.ids.admin}';const {data:perfil}=await supabase.from('perfis').select('*').eq('id',id).single();const {data:org}=await supabase.from('organizacoes').select('*').eq('id','${org}').single();return {supabase,perfil,org,admin:!gestor,user:{id}};}export type Perfil={id:string;org_id:string|null;nome:string;email:string;papel:'admin'|'gestor'|'usuario';ativo:boolean};export type Organizacao={id:string;nome:string;ativo:boolean};`,
  );
  fs.writeFileSync(
    path.join(app, "middleware.ts"),
    `import {NextResponse} from 'next/server';export function middleware(){return NextResponse.next();}`,
  );
  fs.writeFileSync(
    path.join(pasta, "rede.cjs"),
    `const original=globalThis.fetch;globalThis.fetch=(input,opcoes)=>{const u=new URL(typeof input==='string'?input:input.url||input.href);if(u.href==='https://api.brevo.com/v3/account')return original(process.env.TEST_API+'/brevo-account',opcoes);if(!['127.0.0.1','localhost','[::1]'].includes(u.hostname))throw Error('Rede externa recusada no teste');return original(input,opcoes);};`,
  );
  const livre = net.createServer();
  await new Promise((r) => livre.listen(0, "127.0.0.1", r));
  const port = livre.address().port;
  await new Promise((r) => livre.close(r));
  const url = `http://127.0.0.1:${port}`;
  const log = fs.openSync(path.join(pasta, "next.log"), "w");
  server = spawn(
    process.execPath,
    [
      path.join(root, "node_modules/next/dist/bin/next"),
      "dev",
      "--hostname",
      "127.0.0.1",
      "--port",
      String(port),
    ],
    {
      cwd: app,
      detached: true,
      stdio: ["ignore", log, log],
      env: {
        PATH: process.env.PATH,
        NODE_ENV: "development",
        NEXT_TELEMETRY_DISABLED: "1",
        NEXT_PUBLIC_SUPABASE_URL: sim.url,
        NEXT_PUBLIC_SUPABASE_ANON_KEY: sim.token("anon"),
        SUPABASE_SERVICE_ROLE_KEY: sim.token("service_role"),
        NEXT_PUBLIC_SITE_URL: "https://portal.example.test",
        TEST_ADMIN_JWT: sim.token("authenticated", sim.ids.admin),
        TEST_GESTOR_JWT: sim.token("authenticated", sim.ids.gestor),
        TEST_API: sim.url,
        BREVO_API_KEY: "ficticia",
        NODE_OPTIONS: "--require=" + path.join(pasta, "rede.cjs"),
      },
    },
  );
  fs.closeSync(log);
  for (let i = 0; i < 120; i++) {
    if (server.exitCode !== null) throw Error("Next encerrou");
    try {
      if ((await fetch(url + "/painel")).ok) break;
    } catch {}
    await esperar(500);
  }
  browser = await chromium.launch({
    executablePath:
      process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH || "/usr/bin/chromium",
    args: ["--no-sandbox"],
  });
  const context = await browser.newContext({
    viewport: { width: 1440, height: 1000 },
  });
  context.setDefaultTimeout(20000);
  await context.route("**/*", (r) =>
    new URL(r.request().url()).origin === url ? r.continue() : r.abort(),
  );
  const page = await context.newPage();
  const pendencias = () =>
    page.getByRole("region", { name: "Pendências", exact: true });
  await teste(
    "Histórico além de 50 agendamentos: competência/origem/serviço distinguem resolução e destino",
    async () => {
      await page.goto(url + "/painel");
      if (await pendencias().locator("details summary").count())
        await pendencias().locator("details summary").click();
      await pendencias()
        .getByText("Pendência SEFAZ antiga", { exact: true })
        .waitFor();
      assert.ok(
        await pendencias()
          .getByText("Pendência NFS-e antiga", { exact: true })
          .isVisible(),
      );
      const texto = await pendencias().innerText();
      assert.match(texto, /NF-e Entrada/);
      assert.doesNotMatch(await pendencias().locator("li").filter({hasText:"Pendência SEFAZ antiga"}).innerText(), /NF-e Saída/);
      assert.match(texto, /10\/2026/);
      assert.doesNotMatch(texto, /Nenhuma empresa exige/);
      assert.equal(
        await pendencias()
          .getByRole("link", { name: /^Ver execução da pendência/ })
          .count(),
        3,
      );
      assert.equal(
        await pendencias()
          .getByRole("link", { name: /Agendar de novo para Pendência NFS-e/ })
          .getAttribute("href"),
        "/painel/agendar?origem=nfse",
      );
      await pendencias()
        .getByRole("link", { name: /^Ver execução da pendência/ })
        .first()
        .click();
      await page.getByRole("heading", { name: /Competência/ }).waitFor();
    },
  );
  await teste(
    "População declarada: sucesso histórico, execução aberta e estado desconhecido não se contradizem",
    async () => {
      await page.goto(url + "/painel");
      const secao = page.getByRole("region", {
        name: "Indicadores de processamento",
      });
      const texto = await secao.innerText();
      assert.match(texto, /Empresas com resultado/);
      for(const [rotulo,esperado] of [["Empresas com resultado","1"],["Empresas sem falhas","0"],["Agendamentos","50"],["Serviços realizados","3"]]) {
        const indicador=secao.locator("dl > div").filter({has:page.getByText(rotulo,{exact:true})});
        assert.equal(await indicador.locator("dd > strong").innerText(),esperado,rotulo);
      }
      assert.match(texto, /100%/);
      assert.match(texto, /3 de 3 finalizadas sem erro/);
      assert.match(texto, /1 desconhecidos/);
      assert.match(texto, /1 em andamento/);
    },
  );
  await teste(
    "RLS nativa: gestor vê seu escritório e não a pendência de outro com o mesmo CNPJ",
    async () => {
      const c = await browser.newContext({
        extraHTTPHeaders: { "x-painel-papel": "gestor" },
      });
      const p = await c.newPage();
      await p.goto(url + "/painel");
      const bloco = p.getByRole("region", { name: "Pendências", exact: true });
      assert.ok(
        await bloco
          .getByText("Pendência SEFAZ antiga", { exact: true })
          .isVisible(),
      );
      assert.equal(
        await bloco.getByText("Pendência Restrita B", { exact: true }).count(),
        0,
      );
      assert.equal(
        await p.getByRole("region", { name: "Saldos das APIs pagas" }).count(),
        0,
      );
      await c.close();
    },
  );
  await teste("Paginação dá acesso efetivo às execuções antigas", async () => {
    await page.goto(url + "/painel/agendamentos");
    let achou = false;
    for (let i = 0; i < 4; i++) {
      if (
        await page
          .locator('a[href="/painel/agendamentos/' + id(61) + '"]')
          .count()
      ) {
        achou = true;
        break;
      }
      const proxima = page.getByRole("link", {
        name: "Agendamentos anteriores",
        exact: true,
      });
      if (!(await proxima.count())) break;
      await page.goto(new URL(await proxima.getAttribute("href"),url).href);
    }
    assert.ok(achou);
  });
  await teste(
    "Falha e dados incompletos não viram ausência de pendência ou zero",
    async () => {
      for (const falha of [
        "historico",
        "recorte",
        "xml_nfse_certificados",
        "xml_mei_meses",
        "xml_nfe_notas",
        "xml_nfe_monitor",
      ]) {
        sim.estado.falhas.add(falha);
        await page.goto(url + "/painel");
        const body = await page.locator("body").innerText();
        assert.match(body, /indisponív|indisponibil/);
        if (falha === "historico")
          assert.doesNotMatch(
            await pendencias().innerText(),
            /Nenhuma intervenção/,
          );
        sim.estado.falhas.delete(falha);
      }
      sim.estado.incompleto = true;
      await page.goto(url + "/painel");
      assert.match(await pendencias().innerText(), /indisponíveis/);
      sim.estado.incompleto = false;
    },
  );
  await teste(
    "Ranking MEI segue apuração existente e detalhe anual/mensal (maior entre notas e cartão)",
    async () => {
      await page.goto(url + "/painel");
      const ranking = page.getByRole("region", {
        name: `Maiores faturamentos MEI em ${ano}`,
      });
      assert.match(await ranking.innerText(), /350,00/);
      await ranking
        .getByRole("link", { name: "MEI e Empresa Alfa", exact: true })
        .click();
      await page
        .getByRole("heading", { name: "MEI e Empresa Alfa", exact: true })
        .waitFor();
      await page.locator("summary").filter({hasText:"Ver a tabela do ano"}).click();
      const body = await page.getByRole("region",{name:"Faturamento e compras por mês",exact:true}).innerText();
      assert.match(body, /150,00/);
      assert.match(body, /200,00/);
      assert.match(body, /350,00/);
    },
  );
  await teste(
    "Créditos Brevo por modalidade/período e custo Meu Danfe explicitamente estimado",
    async () => {
      sim.estado.planos = [
        { type: "free", creditsType: "sendLimit", credits: 0 },
        { type: "payAsYouGo", creditsType: "sendLimit", credits: 120 },
        { type: "sms", creditsType: "sendLimit", credits: 999 },
      ];
      sim.sql("select xml_api_registrar_saldo('meudanfe',null,'BRL',40,'');");
      await page.goto(url + "/painel");
      const saldos = page.getByRole("region", {
        name: "Saldos das APIs pagas",
      });
      assert.match(await saldos.innerText(), /Gratuito: 0/);
      assert.match(await saldos.innerText(), /Pré-pago: 120/);
      assert.doesNotMatch(await saldos.innerText(), /999/);
      assert.match(await saldos.innerText(), /Estimativa:.*1,20/);
      assert.match(await saldos.innerText(), /não é cobrança confirmada/);
    },
  );
  await teste(
    "2Captcha: produtor Python original → RPC HTTP → tabela → cartão, falha e recuperação",
    async () => {
      const produzir = (modo) => new Promise((resolve,reject)=>execFile('python3',
        [path.join(__dirname,'fixtures/saldos-produtor.py'),sim.url,sim.token('service_role'),modo],
        {encoding:'utf8'},(erro,stdout,stderr)=>erro?reject(new Error(stderr||erro.message)):resolve(stdout)));
      await produzir("sucesso");
      await page.goto(url + "/painel");
      let cartao = page
        .getByRole("region", { name: "Saldos das APIs pagas" })
        .locator("li")
        .filter({ hasText: "2Captcha" });
      assert.match(await cartao.innerText(), /5,00/);
      assert.match(await cartao.innerText(), /Última leitura válida/);
      sim.sql(
        "update xml_api_saldos set saldo_lido_em=now()-interval '10 minutes' where servico='2captcha';",
      );
      const antes = sim.sql(
        "select saldo_lido_em from xml_api_saldos where servico='2captcha';",
      );
      await produzir("falha");
      assert.equal(
        sim.sql(
          "select saldo_lido_em from xml_api_saldos where servico='2captcha';",
        ),
        antes,
      );
      await page.goto(url + "/painel");
      assert.match(await cartao.innerText(), /5,00/);
      assert.match(await cartao.innerText(), /Tentativa/);
      await produzir("recuperacao");
      await page.goto(url + "/painel");
      assert.match(await cartao.innerText(), /7,00/);
      assert.match(await cartao.innerText(), /Saldo suficiente/);
      sim.sql(
        "update xml_api_saldos set saldo_lido_em=null where servico='2captcha';",
      );
      await page.goto(url + "/painel");
      assert.match(await cartao.innerText(), /Horário.*indisponível/);
      assert.doesNotMatch(await cartao.innerText(), /Saldo suficiente/);
    },
  );
  await teste(
    "Limite exato paginado e excesso preservam estado honesto e acesso ao histórico",
    async () => {
      const base = Number(sim.sql("select count(*) from xml_tarefas;"));
      sim.sql(
        `insert into xml_tarefas(id,org_id,agendamento_id,ie,nome,tipos,status,detalhes) select ('20000000-0000-4000-8000-'||lpad(g::text,12,'0'))::uuid,'${org}','${ags[60].id}',lpad(g::text,9,'0'),'Empresa de volume',array['nfe_saida'],'cancelado','{}' from generate_series(1,${5000 - base}) g;`,
      );
      await page.goto(url + "/painel");
      assert.doesNotMatch(await pendencias().innerText(), /excedeu/);
      if(await pendencias().locator("details summary").count())await pendencias().locator("details summary").click();
      assert.match(await pendencias().innerText(), /Pendência SEFAZ antiga/);
      sim.sql(
        `insert into xml_tarefas(id,org_id,agendamento_id,ie,nome,tipos,status) values('${id(99999)}','${org}','${ags[60].id}','999999999','Excesso',array['nfe_saida'],'cancelado');`,
      );
      await page.goto(url + "/painel");
      assert.match(await pendencias().innerText(), /excedeu/);
      assert.doesNotMatch(
        await pendencias().innerText(),
        /Nenhuma intervenção/,
      );
      assert.ok(
        await pendencias()
          .getByRole("link", { name: /páginas anteriores/ })
          .isVisible(),
      );
    },
  );
  await page.setViewportSize({ width: 390, height: 844 });
  assert.ok(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  );
  await page.screenshot({
    path: path.join(pasta, "painel-celular.png"),
    fullPage: true,
  });
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.screenshot({
    path: path.join(pasta, "painel-desktop.png"),
    fullPage: true,
  });
  fs.writeFileSync(
    path.join(pasta, "resultado.json"),
    JSON.stringify(
      {
        resultados,
        postgres: sim.versao,
        postgrest: "13.0.7",
        sessao: "fixture com JWT fictício; RLS nativa",
        origem: "working-tree",
        url,
      },
      null,
      2,
    ),
  );
  console.log(`${resultados.length} jornadas aprovadas. Evidências: ${pasta}`);
})()
  .catch((e) => {
    console.error(e);
    console.error("Diagnóstico:", pasta);
    process.exitCode = 1;
  })
  .finally(async () => {
    if (browser) await browser.close();
    if (server) {
      const fim = new Promise((r) => server.once("exit", r));
      try {
        process.kill(-server.pid, "SIGTERM");
      } catch {}
      await fim;
    }
    if (sim) await sim.fechar();
  });
