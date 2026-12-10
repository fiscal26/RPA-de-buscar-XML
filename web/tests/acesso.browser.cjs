// Jornadas reais do Next + SDK Supabase, com Auth/PostgREST/Brevo HTTP simulados e PGlite.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const net = require("node:net");
const https = require("node:https");
const { spawn, execFileSync } = require("node:child_process");
const { chromium } = require("@playwright/test");
const { iniciar } = require("./fixtures/acesso-servidor.cjs");
const root = path.resolve(__dirname, "..");
const pasta = fs.mkdtempSync(path.join(os.tmpdir(), "xml-acesso-"));
const app = path.join(pasta, "web");
const resultados = [];
let sim, navegador, servidor, port, url;
const esperar = (ms) => new Promise((r) => setTimeout(r, ms));
async function livre() {
  const s = net.createServer();
  await new Promise((r) => s.listen(0, "127.0.0.1", r));
  const p = s.address().port;
  await new Promise((r) => s.close(r));
  return p;
}
async function teste(nome, fn) {
  await fn();
  resultados.push(nome);
  console.log(`✓ ${nome}`);
}
const comPrazo = (promessa, ms, nome) =>
  Promise.race([
    promessa,
    new Promise((_, falhar) =>
      setTimeout(() => falhar(Error(`${nome}: prazo de ${ms} ms excedido`)), ms).unref(),
    ),
  ]);
async function parar() {
  const atual = servidor;
  servidor = null;
  if (!atual || atual.exitCode !== null || atual.signalCode !== null) return;
  const saiu = new Promise((r) => atual.once("exit", r));
  const grupo = (sinal) => {
    try {
      process.kill(-atual.pid, sinal); // grupo de processos: só POSIX (Linux, macOS)
    } catch {}
  };
  grupo("SIGTERM");
  try {
    await comPrazo(saiu, 10000, "Encerramento do Next");
  } catch (e) {
    console.error(`${e.message}; forçando com SIGKILL.`);
  }
  grupo("SIGKILL"); // varre o que sobrou do grupo
  await comPrazo(saiu, 5000, "Encerramento forçado do Next");
}
function cauda(modo) {
  try {
    return fs.readFileSync(path.join(pasta, `next-${modo}.log`), "utf8").trim().split("\n").slice(-15).join("\n");
  } catch {
    return "(sem log)";
  }
}
async function limpar() {
  for (const [nome, fn] of [
    ["navegador", () => navegador?.close()],
    ["portal", parar],
    ["simulador", () => sim?.fechar()],
  ])
    try {
      await comPrazo(Promise.resolve(fn()), 15000, nome);
    } catch (e) {
      console.error(`Limpeza (${nome}): ${e.message}`);
      process.exitCode = 1;
    }
  // Remove a cópia descartável do portal e a chave de teste; logs, capturas e resultado.json ficam como evidência.
  try {
    fs.rmSync(path.join(app, "node_modules"), { force: true }); // só o link, nunca o conteúdo
    fs.rmSync(app, { recursive: true, force: true });
    fs.rmSync(path.join(pasta, "key.pem"), { force: true });
  } catch (e) {
    console.error(`Limpeza (arquivos): ${e.message}`);
  }
}
async function iniciarPortal(modo) {
  await parar();
  const ambiente = {
    PATH: process.env.PATH,
    NODE_ENV: "development",
    NEXT_TELEMETRY_DISABLED: "1",
    NEXT_PUBLIC_SUPABASE_URL: sim.url,
    NEXT_PUBLIC_SUPABASE_ANON_KEY: "anon-ficticia",
    SUPABASE_SERVICE_ROLE_KEY: sim.SERVICE,
    NEXT_PUBLIC_SITE_URL: modo === "sem-origem" ? "" : url,
    ACESSO_SIMULADOR: sim.url,
    NODE_OPTIONS: `--require=${path.join(pasta, "rede.cjs")}`,
    NODE_EXTRA_CA_CERTS: path.join(pasta, "cert.pem"),
    ...(modo === "nativo"
      ? {}
      : {
          BREVO_API_KEY: modo === "chave-vazia" ? '""' : "chave-ficticia",
          EMAIL_REMETENTE:
            modo === "remetente-invalido" ? "sem-arroba" : "equipe@example.test",
        }),
  };
  const log = fs.openSync(path.join(pasta, `next-${modo}.log`), "w");
  // Falhas de infraestrutura controladas, para provar que o laboratório sempre termina com diagnóstico.
  const falha = {
    "next-encerra": ["-e", "console.error('Next simulado encerrou na partida'); process.exit(3)"],
    "next-mudo": ["-e", "process.on('SIGTERM', () => {}); setInterval(() => {}, 1000)"],
  }[process.env.ACESSO_FALHA_INFRA];
  servidor = spawn(
    process.execPath,
    falha || [
      path.join(root, "node_modules/next/dist/bin/next"),
      "dev",
      "--hostname",
      "127.0.0.1",
      "--port",
      String(port),
      "--experimental-https",
      "--experimental-https-key",
      path.join(pasta, "key.pem"),
      "--experimental-https-cert",
      path.join(pasta, "cert.pem"),
    ],
    { cwd: app, env: ambiente, stdio: ["ignore", log, log], detached: true },
  );
  fs.closeSync(log);
  for (let i = 0; i < 90; i++) {
    if (servidor.exitCode !== null || servidor.signalCode !== null)
      throw Error(`Next encerrou (código ${servidor.exitCode ?? servidor.signalCode}) antes de ficar pronto. Evidências: ${pasta}\n${cauda(modo)}`);
    // Exceção de certificado restrita à sondagem do servidor local de teste.
    const ok = await new Promise((r) => {
      const req = https.get(
        url + "/login",
        { rejectUnauthorized: false, timeout: 2000 },
        (res) => {
          res.resume();
          r(res.statusCode === 200);
        },
      );
      req.on("timeout", () => req.destroy());
      req.on("error", () => r(false));
    });
    if (ok) return;
    await esperar(500);
  }
  throw Error(`Next não ficou pronto em 45 s. Evidências: ${pasta}\n${cauda(modo)}`);
}
async function contexto() {
  const c = await navegador.newContext({
    ignoreHTTPSErrors: true,
    viewport: { width: 1440, height: 1000 },
  });
  c.on("page", (p) =>
    p.on("response", (r) => {
      if (
        ["/auth/confirmar", "/redefinir-senha"].includes(
          new URL(r.url()).pathname,
        )
      )
        fs.appendFileSync(
          path.join(pasta, "navegacao.jsonl"),
          JSON.stringify({
            url: r.url(),
            status: r.status(),
            location: r.headers().location,
            cookies: r.headers()["set-cookie"]?.split("=")[0],
          }) + "\n",
        );
    }),
  );
  c.setDefaultTimeout(20000);
  c.setDefaultNavigationTimeout(30000);
  await c.route("**/*", (route) => {
    const alvo = new URL(route.request().url());
    return alvo.origin === url
      ? route.continue()
      : route.abort("blockedbyclient");
  });
  return c;
}
async function login(c, email, senha) {
  const p = await c.newPage();
  await p.goto(url + "/login");
  await p.getByLabel("E-mail", { exact: true }).fill(email);
  await p.locator("input[name=senha]").fill(senha);
  await p.getByRole("button", { name: "Entrar", exact: true }).click();
  await p.waitForURL(url + "/painel");
  await p.getByRole("heading", { name: "Acesso confirmado" }).waitFor();
  return p;
}
function escritorio(p) {
  return p
    .locator("form")
    .filter({
      has: p.getByRole("button", {
        name: "Criar escritório e gestor",
        exact: true,
      }),
    });
}
async function cadastrarEscritorio(p, email, senha = "") {
  const f = escritorio(p);
  await f.getByLabel("Escritório", { exact: true }).fill("Escritório Fictício");
  await f.getByLabel("Nome do gestor").fill("Gestora Fictícia");
  await f.getByLabel("E-mail do gestor").fill(email);
  await f.locator("input[name=senha]").fill(senha);
  await f
    .getByRole("button", { name: "Criar escritório e gestor", exact: true })
    .click();
  await f.locator(".faixa").waitFor();
  return f;
}
async function cadastrarPessoa(p, email, senha = "") {
  const f = p
    .locator("form")
    .filter({
      has: p.getByRole("button", {
        name: "Criar acesso do colaborador",
        exact: true,
      }),
    });
  await f.getByLabel("Nome", { exact: true }).fill("Colaborador Fictício");
  await f.getByLabel("E-mail", { exact: true }).fill(email);
  await f.locator("input[name=senha]").fill(senha);
  await f
    .getByRole("button", { name: "Criar acesso do colaborador", exact: true })
    .click();
  await f.locator(".faixa").waitFor();
  return f;
}
async function contagens() {
  return (
    await sim.db.query(
      "select (select count(*)::int from organizacoes) orgs,(select count(*)::int from auth.users) usuarios,(select count(*)::int from perfis) perfis",
    )
  ).rows[0];
}
// Pessoas fictícias de apoio gravadas direto no banco simulado: o que se testa é o convite, não o cadastro.
async function pessoaDireta(email, org, papel, ativo = true) {
  const { id } = (
    await sim.db.query(
      "insert into auth.users(id,email,password) values (gen_random_uuid(),$1,'Fixa123!') returning id",
      [email],
    )
  ).rows[0];
  await sim.db.query(
    "insert into perfis(id,org_id,nome,email,papel,ativo) values ($1,$2,'Pessoa Fictícia',$3,$4,$5)",
    [id, org, email, papel, ativo],
  );
  return id;
}
function linkMensagem(m) {
  const link =
    m.tipo === "nativo"
      ? m.link
      : m.textContent.match(
          /Criar (?:minha senha|senha nova): (https:\/\/\S+)/,
        )?.[1];
  assert.ok(link, "Mensagem contém link");
  assert.equal(new URL(link).origin, url);
  assert.equal(new URL(link).pathname, "/auth/confirmar");
  return link;
}
async function ativar(c, link, senha) {
  const p = await c.newPage();
  await p.goto(link);
  try {
    await p.getByRole("heading", { name: "Crie uma senha nova" }).waitFor();
  } catch (e) {
    console.error(
      "Falha na confirmação:",
      p.url(),
      await p.locator("body").innerText(),
      (await c.cookies()).map((x) => ({ name: x.name, domain: x.domain })),
    );
    throw e;
  }
  await p.locator("input[name=nova]").fill(senha);
  await p.locator("input[name=repetida]").fill(senha);
  await p.getByRole("button", { name: "Salvar senha nova" }).click();
  await p.waitForURL(url + "/login?senha=nova");
  await p.getByText("Senha nova salva. Entre com ela.").waitFor();
  return p;
}
async function recuperar(c, email) {
  const p = await c.newPage();
  await p.goto(url + "/esqueci-senha");
  await p.getByLabel("E-mail", { exact: true }).fill(email);
  await p.getByRole("button", { name: "Enviar o link", exact: true }).click();
  await p.locator(".faixa.ok").waitFor();
  return p;
}
const PRAZO_TOTAL_MS = Number(process.env.ACESSO_PRAZO_MS) || 15 * 60_000;
const relogio = setTimeout(async () => {
  console.error(`Prazo total de ${PRAZO_TOTAL_MS} ms excedido. Evidências: ${pasta}`);
  if (sim) console.error("Últimas rotas:", sim.requisicoes.slice(-18));
  await limpar();
  process.exit(1);
}, PRAZO_TOTAL_MS);
for (const sinal of ["SIGINT", "SIGTERM"])
  process.once(sinal, async () => {
    await limpar();
    process.exit(130);
  });
(async () => {
  fs.cpSync(root, app, {
    recursive: true,
    filter: (file) =>
      !path
        .relative(root, file)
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
  if (process.env.ACESSO_REF) {
    for (const file of [
      "app/painel/equipe/actions.ts",
      "app/painel/equipe/Formularios.tsx",
      "app/painel/equipe/page.tsx",
      "app/esqueci-senha/actions.ts",
      "lib/email.ts",
    ])
      fs.writeFileSync(
        path.join(app, file),
        execFileSync("git", ["show", `${process.env.ACESSO_REF}:web/${file}`], {
          cwd: root,
        }),
      );
  }
  // O destino após login só confirma contexto real. O painel fiscal não faz parte deste aceite.
  fs.writeFileSync(
    path.join(app, "app/painel/page.tsx"),
    'import { contexto } from "@/lib/sessao"; export default async function Pagina(){const {perfil}=await contexto();return <><h1>Acesso confirmado</h1><p>{perfil.email}</p></>;}',
  );
  fs.writeFileSync(
    path.join(pasta, "rede.cjs"),
    `const original=globalThis.fetch;globalThis.fetch=(input,options)=>{const u=new URL(typeof input==='string'?input:input.url||input.href);if(u.href==='https://api.brevo.com/v3/smtp/email')return original(process.env.ACESSO_SIMULADOR+'/brevo',options);if(!['127.0.0.1','localhost','[::1]'].includes(u.hostname))throw Error('Rede externa recusada no teste');return original(input,options);};`,
  );
  execFileSync(
    "openssl",
    [
      "req",
      "-x509",
      "-newkey",
      "rsa:2048",
      "-nodes",
      "-keyout",
      path.join(pasta, "key.pem"),
      "-out",
      path.join(pasta, "cert.pem"),
      "-days",
      "1",
      "-subj",
      "/CN=localhost",
      "-addext",
      "subjectAltName=DNS:localhost,IP:127.0.0.1",
    ],
    { stdio: "ignore" },
  );
  port = await livre();
  url = `https://localhost:${port}`;
  sim = await iniciar();
  navegador = await chromium.launch({
    executablePath:
      process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH ||
      (fs.existsSync("/usr/bin/chromium") ? "/usr/bin/chromium" : undefined),
    args: ["--no-sandbox"],
  });
  await iniciarPortal("sem-origem");
  let adminCtx = await contexto(),
    admin = await login(adminCtx, "admin@example.test", "Provisoria123!");
  await admin.goto(url + "/painel/equipe");
  await teste(
    "Sem origem: escritório/gestor não persistem sem senha; aviso indica correção ou senha provisória",
    async () => {
      const antes = await contagens();
      const f = await cadastrarEscritorio(admin, "bloqueado@example.test");
      assert.deepEqual(await contagens(), antes);
      assert.match(await f.innerText(), /origem HTTPS/);
      assert.match(await f.innerText(), /senha provisória/);
      assert.equal(sim.mensagens.length, 0);
    },
  );
  await teste(
    "Sem origem: senha provisória permite entrada e comunica convite não enviado",
    async () => {
      await admin.reload();
      const f = await cadastrarEscritorio(
        admin,
        "gestora@example.test",
        "Provisoria123!",
      );
      assert.match(await f.innerText(), /já pode entrar/);
      assert.match(await f.innerText(), /Convite não enviado/);
      assert.equal(sim.mensagens.length, 0);
      const c = await contexto();
      const p = await login(c, "gestora@example.test", "Provisoria123!");
      await p.goto(url + "/painel/equipe");
      const antes = await contagens();
      const pessoa = await cadastrarPessoa(
        p,
        "bloqueado-colaborador@example.test",
      );
      assert.deepEqual(await contagens(), antes);
      assert.match(await pessoa.innerText(), /origem HTTPS/);
      await c.close();
      await admin.screenshot({
        path: path.join(pasta, "sem-origem.png"),
        fullPage: true,
      });
    },
  );
  await adminCtx.close();
  for (const [modo, motivo] of [
    ["chave-vazia", /não está configurado/],
    ["remetente-invalido", /remetente está inválido/],
  ]) {
    await iniciarPortal(modo);
    const ctx = await contexto();
    const adm = await login(ctx, "admin@example.test", "Provisoria123!");
    await adm.goto(url + "/painel/equipe");
    await teste(
      `Configuração inválida (${modo}): sem senha provisória nada é gravado e nenhum e-mail sai`,
      async () => {
        const antes = await contagens();
        const f = await cadastrarEscritorio(adm, `${modo}@example.test`);
        assert.match(await f.innerText(), motivo);
        assert.match(await f.innerText(), /senha provisória/);
        assert.deepEqual(await contagens(), antes);
        const c = await contexto();
        const g = await login(c, "gestora@example.test", "Provisoria123!");
        await g.goto(url + "/painel/equipe");
        const pessoa = await cadastrarPessoa(g, `${modo}-colaborador@example.test`);
        assert.match(await pessoa.innerText(), motivo);
        assert.deepEqual(await contagens(), antes);
        assert.equal(sim.mensagens.length, 0);
        await c.close();
      },
    );
    await ctx.close();
  }
  await iniciarPortal("brevo");
  adminCtx = await contexto();
  admin = await login(adminCtx, "admin@example.test", "Provisoria123!");
  await admin.goto(url + "/painel/equipe");
  const gestoraCtx = await contexto();
  const gestora = await login(
    gestoraCtx,
    "gestora@example.test",
    "Provisoria123!",
  );
  await gestora.goto(url + "/painel/equipe");
  await teste(
    "Cadastro prévio: gestor reenvia o convite vencido sem duplicar registros; quem já entrou não recebe novo convite",
    async () => {
      const org = (await sim.db.query("select org_id from perfis where email='gestora@example.test'")).rows[0].org_id;
      await pessoaDireta("anterior@example.test", org, "usuario");
      await gestora.reload();
      const antes = await contagens();
      const linha = gestora.locator("tr", { hasText: "anterior@example.test" });
      await linha
        .getByRole("button", { name: "Reenviar convite", exact: true })
        .click();
      await linha.locator(".faixa.ok").waitFor();
      assert.match(await linha.innerText(), /Convite enviado/);
      assert.deepEqual(await contagens(), antes);
      const link = linkMensagem(sim.mensagens.at(-1));
      const c = await contexto();
      await ativar(c, link, "Anterior123!");
      await c.close();
      const entrada = await contexto();
      await login(entrada, "anterior@example.test", "Anterior123!");
      await entrada.close();
      const repetida = await contexto();
      const p = await repetida.newPage();
      await p.goto(link);
      await p.waitForURL(url + "/login?erro=link");
      await repetida.close();
      // Depois de entrar, a pessoa não tem convite a reenviar.
      await gestora.reload();
      const n = sim.mensagens.length;
      const depois = gestora.locator("tr", { hasText: "anterior@example.test" });
      await depois
        .getByRole("button", { name: "Reenviar convite", exact: true })
        .click();
      await depois.locator(".faixa.erro").waitFor();
      assert.match(await depois.innerText(), /já entrou no portal/);
      assert.equal(sim.mensagens.length, n);
    },
  );
  await teste(
    "Origem válida: novo escritório/gestor completa convite, definição de senha e entrada",
    async () => {
      await admin.reload();
      const antes = await contagens();
      const f = await cadastrarEscritorio(
        admin,
        "segunda-gestora@example.test",
      );
      assert.match(await f.innerText(), /Convite enviado/);
      assert.deepEqual(await contagens(), {
        orgs: antes.orgs + 1,
        usuarios: antes.usuarios + 1,
        perfis: antes.perfis + 1,
      });
      const c = await contexto();
      await ativar(c, linkMensagem(sim.mensagens.at(-1)), "SegundaSenha123!");
      await c.close();
      const entrada = await contexto();
      await login(entrada, "segunda-gestora@example.test", "SegundaSenha123!");
      await entrada.close();
    },
  );
  await gestora.goto(url + "/painel/equipe");
  await teste(
    "Colaborador: persistência no escritório do gestor, convite, senha nova e entrada",
    async () => {
      const f = await cadastrarPessoa(gestora, "colaborador@example.test");
      assert.match(await f.innerText(), /Convite enviado/);
      const vinculos = (
        await sim.db.query(
          "select org_id from perfis where email in ('gestora@example.test','colaborador@example.test')",
        )
      ).rows;
      assert.equal(vinculos[0].org_id, vinculos[1].org_id);
      const c = await contexto();
      await ativar(c, linkMensagem(sim.mensagens.at(-1)), "Colaborador123!");
      await c.close();
      const entrada = await contexto();
      const p = await login(
        entrada,
        "colaborador@example.test",
        "Colaborador123!",
      );
      await p.goto(url + "/painel/equipe");
      await p.waitForURL(url + "/painel");
      await entrada.close();
    },
  );
  await teste(
    "Falha de envio: cadastro persiste, aviso sem diagnóstico privado e reenvio recupera sem duplicar",
    async () => {
      sim.controles.envioFalha = true;
      await gestora.reload();
      const mensagens = sim.mensagens.length;
      const f = await cadastrarPessoa(gestora, "pendente@example.test");
      assert.match(await f.innerText(), /não foi confirmado/);
      assert.match(await f.innerText(), /Reenviar convite/);
      assert.doesNotMatch(
        await f.innerText(),
        /DIAGNOSTICO_PRIVADO|Convite enviado/,
      );
      assert.equal(sim.mensagens.length, mensagens);
      await gestora.screenshot({
        path: path.join(pasta, "convite-pendente.png"),
        fullPage: true,
      });
      await gestora.setViewportSize({ width: 390, height: 844 });
      assert.ok(await gestora.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      await gestora.screenshot({ path: path.join(pasta, "convite-pendente-celular.png"), fullPage: true });
      await gestora.setViewportSize({ width: 1440, height: 1000 });
      const antes = await contagens();
      sim.controles.envioFalha = false;
      await gestora.reload();
      const linha = gestora.locator("tr", { hasText: "pendente@example.test" });
      await linha
        .getByRole("button", { name: "Reenviar convite", exact: true })
        .click();
      await linha.locator(".faixa.ok").waitFor();
      assert.deepEqual(await contagens(), antes);
      const c = await contexto();
      await ativar(c, linkMensagem(sim.mensagens.at(-1)), "Pendente123!");
      await c.close();
      const entrada = await contexto();
      await login(entrada, "pendente@example.test", "Pendente123!");
      await entrada.close();
    },
  );
  await teste(
    "Falha do gerador: senha provisória permanece utilizável e gestor pode defini-la para cadastro pendente",
    async () => {
      sim.controles.linkFalha = true;
      await gestora.reload();
      const f = await cadastrarPessoa(
        gestora,
        "provisoria@example.test",
        "Provisoria123!",
      );
      assert.match(await f.innerText(), /já pode entrar/);
      assert.match(await f.innerText(), /não foi confirmado/);
      assert.doesNotMatch(await f.innerText(), /DIAGNOSTICO_PRIVADO/);
      const c = await contexto();
      await login(c, "provisoria@example.test", "Provisoria123!");
      await c.close();
      await gestora.reload();
      await cadastrarPessoa(gestora, "sem-senha@example.test");
      await gestora.reload();
      const linha = gestora.locator("tr", {
        hasText: "sem-senha@example.test",
      });
      await linha.locator("summary").filter({ hasText: "Senha" }).click();
      await linha.locator("input[name=senha]").fill("ResgateSeguro123!");
      await linha
        .getByRole("button", { name: "Definir senha", exact: true })
        .click();
      await linha.locator(".faixa.ok").waitFor();
      const resgate = await contexto();
      await login(resgate, "sem-senha@example.test", "ResgateSeguro123!");
      await resgate.close();
      sim.controles.linkFalha = false;
    },
  );
  await teste(
    "Reenvio respeita escopo: gestor não reenvia convite de outro escritório",
    async () => {
      await gestora.reload();
      const alvo = (
        await sim.db.query(
          "select id from perfis where email='segunda-gestora@example.test'",
        )
      ).rows[0].id;
      const linha = gestora.locator("tr", {
        hasText: "colaborador@example.test",
      });
      const f = linha
        .locator("form")
        .filter({
          has: gestora.getByRole("button", {
            name: "Reenviar convite",
            exact: true,
          }),
        });
      await f
        .locator("input[name=id]")
        .evaluate((el, id) => (el.value = id), alvo);
      const n = sim.mensagens.length;
      await f
        .getByRole("button", { name: "Reenviar convite", exact: true })
        .click();
      await f.getByRole("alert").waitFor();
      assert.match(await f.innerText(), /não pode reenviar/);
      assert.equal(sim.mensagens.length, n);
    },
  );
  await teste(
    "Falha de perfil compensa usuário e escritório, sem convite",
    async () => {
      sim.controles.perfilFalha = true;
      await admin.reload();
      const antes = await contagens(),
        n = sim.mensagens.length;
      const f = await cadastrarEscritorio(admin, "perfil-falha@example.test");
      assert.match(await f.innerText(), /Não consegui salvar o perfil/);
      assert.deepEqual(await contagens(), antes);
      assert.equal(sim.mensagens.length, n);
      sim.controles.perfilFalha = false;
    },
  );
  await teste(
    "Reenvio de convite: só gestor, só colaborador do próprio escritório que ainda não entrou; falhas de consulta e de limite",
    async () => {
      await sim.db.query("delete from xml_tentativas");
      const um = async (sql, p = []) => (await sim.db.query(sql, p)).rows[0];
      const orgA = (await um("select org_id from perfis where email='gestora@example.test'")).org_id;
      const orgB = (await um("select org_id from perfis where email='segunda-gestora@example.test'")).org_id;
      const id = (email) => um("select id from perfis where email=$1", [email]).then((r) => r.id);
      const alvo = {
        colaboradorA: await id("colaborador@example.test"), // já entrou no portal
        gestoraA: await id("gestora@example.test"),
        usuarioA2: await pessoaDireta("usuario-a2@example.test", orgA, "usuario"), // nunca entrou
        gestorA2: await pessoaDireta("gestor-a2@example.test", orgA, "gestor"),
        usuarioB: await pessoaDireta("usuario-b@example.test", orgB, "usuario"),
        inativoA: await pessoaDireta("inativo-a@example.test", orgA, "usuario", false),
        admin2: await pessoaDireta("admin2@example.test", null, "admin"),
        inexistente: "11111111-1111-4111-8111-111111111111",
      };
      const email = async (i) => (await um("select email from perfis where id=$1", [i]))?.email;
      // Modelo da chamada real da ação, capturado do clique do gestor (primeiro caso, abaixo).
      await gestora.reload();
      const linha = gestora.locator("tr", { hasText: "usuario-a2@example.test" });
      const [captura] = await Promise.all([
        gestora.waitForRequest((r) => r.method() === "POST" && !!r.headers()["next-action"]),
        linha.getByRole("button", { name: "Reenviar convite", exact: true }).click(),
      ]);
      await linha.locator(".faixa.ok").waitFor();
      assert.match(await linha.innerText(), /Convite enviado/);
      assert.equal(sim.mensagens.at(-1).to[0].email, "usuario-a2@example.test");
      const modelo = captura.postDataBuffer().toString();
      assert.ok(modelo.includes(alvo.usuarioA2), "A chamada capturada carrega o id da pessoa");
      const cabecalhos = Object.fromEntries(
        Object.entries(captura.headers()).filter(([k]) => !["cookie", "content-length", "host"].includes(k)),
      );
      // Só o gestor tem o botão: administrador e colaborador não o veem.
      assert.equal(await admin.getByRole("button", { name: "Reenviar convite", exact: true }).count(), 0);
      const colabCtx = await contexto();
      await login(colabCtx, "colaborador@example.test", "Colaborador123!");
      const anonimoCtx = await contexto();
      const atores = { admin: adminCtx, gestoraA: gestoraCtx, colaboradorA: colabCtx, anonimo: anonimoCtx };
      async function reenviar(ator, alvoId) {
        const n = sim.mensagens.length;
        const r = await atores[ator].request.post(url + "/painel/equipe", {
          headers: cabecalhos,
          data: Buffer.from(modelo.replaceAll(alvo.usuarioA2, alvoId)),
          maxRedirects: 0,
        });
        return { texto: await r.text(), enviados: sim.mensagens.length - n };
      }
      const contagemAntes = await contagens();
      const senhasAntes = (await sim.db.query("select email,password from auth.users order by email")).rows;
      const NEGADO = /Você não pode reenviar o convite dessa pessoa/;
      const proibidos = (texto) => assert.doesNotMatch(texto, /DIAGNOSTICO_PRIVADO/);
      // [ator, alvo, esperado, e-mails]: cada linha muda uma condição em relação ao caso permitido
      // (gestora A → usuário A2: gestor, mesmo escritório, papel usuário, nunca entrou, acesso ativo).
      const casos = [
        ["gestoraA", "colaboradorA", /já entrou no portal/, 0], // só o estado do alvo muda
        ["gestoraA", "usuarioB", NEGADO, 0], // só o escritório do alvo muda
        ["gestoraA", "gestorA2", NEGADO, 0], // só o papel do alvo muda
        ["gestoraA", "admin2", NEGADO, 0],
        ["gestoraA", "gestoraA", NEGADO, 0], // ninguém reenvia para si mesmo
        ["gestoraA", "inativoA", /Reative o acesso/, 0], // só o acesso do alvo muda
        ["gestoraA", "inexistente", NEGADO, 0], // ausência recebe a mesma resposta de "não pode"
        ["admin", "usuarioA2", NEGADO, 0], // só o papel de quem pede muda
        ["colaboradorA", "usuarioA2", NEGADO, 0], // idem
      ];
      for (const [ator, quem, esperado, enviados] of casos) {
        const r = await reenviar(ator, alvo[quem]);
        assert.match(r.texto, esperado, `${ator} → ${quem}`);
        assert.equal(r.enviados, enviados, `${ator} → ${quem}: e-mails`);
        proibidos(r.texto);
      }
      assert.equal((await reenviar("anonimo", alvo.usuarioA2)).enviados, 0, "Sem sessão nada sai");
      // Escritório suspenso: a sessão do gestor é encerrada antes de qualquer reenvio.
      await sim.db.query("update organizacoes set ativo=false where id=$1", [orgA]);
      assert.equal((await reenviar("gestoraA", alvo.usuarioA2)).enviados, 0, "Escritório suspenso");
      await sim.db.query("update organizacoes set ativo=true where id=$1", [orgA]);
      // Falhas de consulta não viram "não pode" nem "já entrou", e nada é enviado.
      const SEM_CONSULTA = /Não consegui consultar o cadastro agora e nada foi enviado/;
      const SEM_CONTROLE = /Não consegui conferir o limite de envios agora e nada foi enviado/;
      for (const [falha, ator, esperado, naoDeve] of [
        ["perfis", "gestoraA", SEM_CONSULTA, /não pode|já entrou/],
        ["perfis", "colaboradorA", NEGADO, /Não consegui/], // papel sem permissão é recusado antes de consultar
        ["auth-usuario", "gestoraA", SEM_CONSULTA, /não pode|já entrou/],
        ["xml_tentativas", "gestoraA", SEM_CONTROLE, /não pode|já entrou|Aguarde/],
        ["escrita-tentativas", "gestoraA", SEM_CONTROLE, /não pode|já entrou|Aguarde/],
      ]) {
        sim.controles.leituraFalha = ["perfis", "auth-usuario", "xml_tentativas"].includes(falha) ? falha : null;
        sim.controles.tentativasEscritaFalha = falha === "escrita-tentativas";
        const r = await reenviar(ator, alvo.usuarioA2);
        assert.match(r.texto, esperado, `falha ${falha} / ${ator}`);
        assert.doesNotMatch(r.texto, naoDeve, `falha ${falha} / ${ator}`);
        assert.equal(r.enviados, 0, `falha ${falha} / ${ator}: e-mails`);
        proibidos(r.texto);
      }
      sim.controles.leituraFalha = null;
      sim.controles.tentativasEscritaFalha = false;
      // Retomada depois da recuperação do serviço e limite existente preservado no novo caminho.
      const retomada = await reenviar("gestoraA", alvo.usuarioA2);
      assert.match(retomada.texto, /Convite enviado/);
      assert.equal(retomada.enviados, 1);
      assert.equal(sim.mensagens.at(-1).to[0].email, await email(alvo.usuarioA2));
      const excedido = await reenviar("gestoraA", alvo.usuarioA2);
      assert.match(excedido.texto, /Aguarde 15 minutos/);
      assert.equal(excedido.enviados, 0);
      // Reenvio não cria registros nem muda senha.
      assert.deepEqual(await contagens(), contagemAntes);
      assert.deepEqual(
        (await sim.db.query("select email,password from auth.users order by email")).rows,
        senhasAntes,
      );
      await sim.db.query("delete from xml_tentativas"); // os próximos cenários contam o limite do zero
      await colabCtx.close();
      await anonimoCtx.close();
    },
  );
  await teste(
    "Recuperação Brevo: pedido → link HTTPS → senha nova → entrada, com resposta uniforme e limite existente",
    async () => {
      const c = await contexto();
      await recuperar(c, "colaborador@example.test");
      const mensagem = sim.mensagens.at(-1);
      await ativar(c, linkMensagem(mensagem), "Recuperada123!");
      await c.close();
      const entrada = await contexto();
      await login(entrada, "colaborador@example.test", "Recuperada123!");
      await entrada.close();
      const anonimo = await contexto();
      const n = sim.mensagens.length;
      const p = await recuperar(anonimo, "inexistente@example.test");
      assert.match(
        await p.locator(".faixa.ok").innerText(),
        /Se .* tiver acesso/,
      );
      assert.equal(sim.mensagens.length, n);
      sim.controles.envioFalha = true;
      const erro = await recuperar(anonimo, "pendente@example.test");
      assert.match(
        await erro.locator(".faixa.ok").innerText(),
        /Se .* tiver acesso/,
      );
      assert.doesNotMatch(
        await erro.locator("body").innerText(),
        /DIAGNOSTICO_PRIVADO/,
      );
      sim.controles.envioFalha = false;
      await recuperar(anonimo, "colaborador@example.test");
      const limite = sim.mensagens.length;
      await recuperar(anonimo, "colaborador@example.test");
      assert.equal(sim.mensagens.length, limite);
      await anonimo.close();
    },
  );
  await gestoraCtx.close();
  await adminCtx.close();
  await iniciarPortal("nativo");
  await teste(
    "Recuperação nativa: pedido PKCE no mesmo navegador → confirmação → senha nova → entrada",
    async () => {
      const c = await contexto();
      const p = await recuperar(c, "provisoria@example.test");
      assert.match(await p.locator(".faixa.ok").innerText(), /mesmo navegador/);
      const m = sim.mensagens.at(-1);
      assert.equal(m.tipo, "nativo");
      const outro = await contexto();
      const outraPagina = await outro.newPage();
      await outraPagina.goto(linkMensagem(m));
      await outraPagina.waitForURL(url + "/login?erro=link");
      await outro.close();
      await ativar(c, linkMensagem(m), "NativaNova123!");
      await c.close();
      const entrada = await contexto();
      await login(entrada, "provisoria@example.test", "NativaNova123!");
      await entrada.close();
      const falha = await contexto();
      sim.controles.nativoFalha = true;
      const pf = await recuperar(falha, "sem-senha@example.test");
      assert.match(
        await pf.locator(".faixa.ok").innerText(),
        /Se .* tiver acesso/,
      );
      assert.doesNotMatch(
        await pf.locator("body").innerText(),
        /DIAGNOSTICO_PRIVADO/,
      );
      sim.controles.nativoFalha = false;
      await falha.close();
    },
  );
  await teste(
    "Sem Brevo: cadastro exige senha provisória e mantém entrada legítima",
    async () => {
      const c = await contexto();
      const p = await login(c, "admin@example.test", "Provisoria123!");
      await p.goto(url + "/painel/equipe");
      const antes = await contagens();
      const f = await cadastrarEscritorio(p, "nativa-gestora@example.test");
      assert.match(await f.innerText(), /Defina uma senha provisória/);
      assert.deepEqual(await contagens(), antes);
      await p.reload();
      const criado = await cadastrarEscritorio(
        p,
        "nativa-gestora@example.test",
        "Provisoria123!",
      );
      assert.match(await criado.innerText(), /já pode entrar/);
      await c.close();
      const entrada = await contexto();
      await login(entrada, "nativa-gestora@example.test", "Provisoria123!");
      await entrada.close();
    },
  );
  fs.writeFileSync(
    path.join(pasta, "resultado.json"),
    JSON.stringify(
      {
        resultados,
        ambiente:
          "Next real, SDK Supabase real, Auth/PostgREST/Brevo HTTP simulados, PGlite com DDL original de organizações/perfis",
        url,
        ref: process.env.ACESSO_REF || "working-tree",
      },
      null,
      2,
    ),
  );
  console.log(`${resultados.length} jornadas aprovadas. Evidências: ${pasta}`);
})()
  .catch((e) => {
    console.error(e);
    console.error(`Evidências de falha: ${pasta}`);
    if (sim) console.error("Últimas rotas:", sim.requisicoes.slice(-18));
    process.exitCode = 1;
  })
  .finally(async () => {
    clearTimeout(relogio);
    await limpar();
  });
