const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const Module = require("node:module");
const ts = require("typescript");

const carregar = Module._load;
let linksGerados = 0;
const pedidosSupabase = [];
Module._load = function (nome, ...args) {
  if (nome === "server-only") return {};
  if (nome === "next/headers") return { headers: () => { throw new Error("Leitura da origem do pedido não prevista."); } };
  if (nome === "@/lib/freio") return { dentroDoLimite: async () => true, registrarTentativa: async () => {} };
  if (nome === "@/lib/supabase/server") {
    return { criarCliente: async () => ({ auth: { resetPasswordForEmail: async (email, opcoes) => {
      pedidosSupabase.push({ email, ...opcoes });
    } } }) };
  }
  if (nome === "@/lib/supabase/admin") {
    return { clienteAdmin: () => ({ auth: { admin: { generateLink: async () => {
      linksGerados++;
      return { data: { properties: { hashed_token: "token sintético" } }, error: null };
    } } } }) };
  }
  return carregar.call(this, nome.startsWith("@/") ? path.resolve(__dirname, "..", nome.slice(2) + ".ts") : nome, ...args);
};

require.extensions[".ts"] = (modulo, arquivo) => modulo._compile(ts.transpileModule(fs.readFileSync(arquivo, "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText, arquivo);

const { origemHttps } = require("../lib/site.ts");
const { enderecoSite, linkCriarSenha, enviarEmail, emailConfigurado, problemaEnvio } = require("../lib/email.ts");
const { pedirLink } = require("../app/esqueci-senha/actions.ts");

test("origem do portal é HTTPS e contém somente esquema, host e porta", () => {
  assert.equal(origemHttps("https://portal.example.test/"), "https://portal.example.test");
  assert.equal(origemHttps(undefined), null);
  assert.equal(origemHttps("http://portal.example.test"), null);
  assert.equal(origemHttps("https://portal.example.test/painel"), null);
  assert.equal(origemHttps("https://portal.example.test/?tema=escuro"), null);
});

test("recuperação exige origem configurada antes de solicitar token", async (t) => {
  t.mock.property(process, "env", { ...process.env, NEXT_PUBLIC_SITE_URL: "" });
  linksGerados = 0;
  assert.equal(await linkCriarSenha("equipe@example.test"), null);
  assert.equal(linksGerados, 0);
  assert.equal(await enderecoSite(), "https://xml.lotivisse.com.br");
  process.env.NEXT_PUBLIC_SITE_URL = "https://portal.example.test/";
  const link = new URL(await linkCriarSenha("equipe@example.test"));
  assert.equal(linksGerados, 1);
  assert.equal(link.origin, "https://portal.example.test");
  assert.equal(link.pathname, "/auth/confirmar");
  assert.equal(link.searchParams.get("token_hash"), "token sintético");
});

test("falha do provedor usa código de status sem expor corpo de erro", async (t) => {
  t.mock.property(process, "env", { ...process.env, BREVO_API_KEY: "ficticia", EMAIL_REMETENTE: "equipe@example.test" });
  t.mock.method(globalThis, "fetch", async () => ({ status: 502, ok: false, text: async () => "detalhe externo" }));
  const erro = await enviarEmail({ para: { email: "pessoa@example.test" }, assunto: "Teste", titulo: "Teste", paragrafos: [] });
  assert.match(erro, /502/);
  assert.doesNotMatch(erro, /detalhe externo/);
});

test("a checagem prévia e o envio concordam sobre a mesma configuração limpa", async (t) => {
  const base = { ...process.env, BREVO_API_KEY: "xkeysib-ficticia", EMAIL_REMETENTE: "LotiVisse <equipe@example.test>" };
  const casos = [
    [{}, null],
    [{ BREVO_API_KEY: '"xkeysib-ficticia"', EMAIL_REMETENTE: ' "equipe@example.test" ' }, null],
    [{ BREVO_API_KEY: "" }, /não está configurado/],
    [{ BREVO_API_KEY: '""' }, /não está configurado/],
    [{ BREVO_API_KEY: "   " }, /não está configurado/],
    [{ EMAIL_REMETENTE: "'  '" }, /não está configurado/],
    [{ BREVO_API_KEY: "xkeysib ficticia" }, /BREVO_API_KEY está inválida/],
    [{ EMAIL_REMETENTE: "sem-arroba" }, /remetente está inválido/],
  ];
  let envios = 0;
  t.mock.method(globalThis, "fetch", async () => { envios++; return { status: 201, ok: true }; });
  t.mock.property(process, "env", { ...base });
  for (const [mudanca, esperado] of casos) {
    Object.keys(process.env).forEach((k) => { if (k.startsWith("BREVO_") || k.startsWith("EMAIL_")) delete process.env[k]; });
    Object.assign(process.env, base, mudanca);
    const problema = problemaEnvio();
    esperado ? assert.match(problema, esperado) : assert.equal(problema, null);
    assert.equal(emailConfigurado(), !problema || !/não está configurado/.test(problema));
    const antes = envios;
    const retorno = await enviarEmail({ para: { email: "pessoa@example.test" }, assunto: "Teste", titulo: "Teste", paragrafos: [] });
    assert.equal(retorno, problema);
    assert.equal(envios, antes + (problema ? 0 : 1));
  }
});

test("envio nativo do Supabase usa a mesma origem configurada", async (t) => {
  t.mock.property(process, "env", { ...process.env, BREVO_API_KEY: "", NEXT_PUBLIC_SITE_URL: "" });
  const dados = new FormData();
  dados.set("email", "pessoa@example.test");
  assert.match((await pedirLink(undefined, dados)).erro, /indisponível/);
  assert.equal(pedidosSupabase.length, 0);
  process.env.NEXT_PUBLIC_SITE_URL = "https://portal.example.test";
  assert.match((await pedirLink(undefined, dados)).ok, /mesmo navegador/);
  assert.deepEqual(pedidosSupabase, [{ email: "pessoa@example.test",
    redirectTo: "https://portal.example.test/auth/confirmar?proximo=/redefinir-senha" }]);
});
