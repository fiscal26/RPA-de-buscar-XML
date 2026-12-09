// Somente testes: PostgreSQL/PostgREST nativos em containers descartáveis e dados fictícios.
const { execFileSync } = require("node:child_process");
const { randomUUID, createHmac } = require("node:crypto");
const fs = require("node:fs"),
  path = require("node:path"),
  http = require("node:http");
const ROOT = path.resolve(__dirname, "../..");
const SECRET = "pr76-segredo-ficticio-local-apenas-testes-2026";
const env = { ...process.env };
for (const k of [
  "DOCKER_HOST",
  "DOCKER_CONTEXT",
  "DOCKER_TLS",
  "DOCKER_TLS_VERIFY",
  "DOCKER_CERT_PATH",
])
  delete env[k];
const docker = (args, input) =>
  execFileSync("docker", ["--host=unix:///var/run/docker.sock", ...args], {
    env,
    input,
    encoding: "utf8",
    maxBuffer: 16 * 1024 * 1024,
    stdio: ["pipe", "pipe", "pipe"],
  }).trim();
const ids = {
  org: "00000000-0000-4000-8000-000000000001",
  outra: "00000000-0000-4000-8000-000000000002",
  admin: "00000000-0000-4000-8000-000000000010",
  gestor: "00000000-0000-4000-8000-000000000011",
  outro: "00000000-0000-4000-8000-000000000012",
};
function token(role, sub) {
  const b = (o) => Buffer.from(JSON.stringify(o)).toString("base64url");
  const texto =
    b({ alg: "HS256", typ: "JWT" }) +
    "." +
    b({ role, sub, exp: Math.floor(Date.now() / 1000) + 7200 });
  return (
    texto + "." + createHmac("sha256", SECRET).update(texto).digest("base64url")
  );
}
async function iniciar() {
  const prefixo = "xml-pr76-" + randomUUID().slice(0, 8),
    pg = prefixo + "-pg",
    rest = prefixo + "-rest";
  const sql = (texto, banco = "postgres") =>
    docker(
      [
        "exec",
        "-i",
        pg,
        "psql",
        "-d",
        banco,
        "-U",
        "postgres",
        "-v",
        "ON_ERROR_STOP=1",
        "-At",
      ],
      texto,
    );
  let gateway;
  const fechar = async () => {
    if (gateway) await new Promise((r) => gateway.close(r));
    for (const nome of [rest, pg])
      try {
        docker(["rm", "-fv", nome]);
      } catch {}
    try {
      docker(["network", "rm", prefixo]);
    } catch {}
  };
  try {
    docker(["network", "create", prefixo]);
    docker([
      "run",
      "-d",
      "--name",
      pg,
      "--network",
      prefixo,
      "-e",
      "POSTGRES_PASSWORD=senha-ficticia-local",
      "postgres:17",
    ]);
    for (let i = 0; i < 200; i++) {
      try {
        if (docker(["logs", pg]).includes("PostgreSQL init process complete")) {
          docker(["exec", pg, "pg_isready", "-U", "postgres"]);
          break;
        }
      } catch {}
      await new Promise((r) => setTimeout(r, 100));
    }
    sql(`create schema auth; create table auth.users(id uuid primary key);
 create role anon nologin; create role authenticated nologin; create role service_role nologin bypassrls;
 create role authenticator login noinherit password 'senha-ficticia-local'; grant anon,authenticated,service_role to authenticator;
 create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claims',true)::json->>'sub','')::uuid$$;
 grant usage on schema auth to authenticated;grant execute on function auth.uid() to authenticated;
 -- Base local equivalente às permissões de leitura prévias do Supabase; os REVOKEs do esquema prevalecem.
 grant usage on schema public to authenticated,service_role;
 alter default privileges in schema public grant select on tables to authenticated,service_role;`);
    sql(fs.readFileSync(path.join(ROOT, "supabase/schema.sql"), "utf8"));
    const migracao = fs.readFileSync(
      path.join(
        ROOT,
        "supabase/migrations/20261209230000_saldo_ultima_leitura.sql",
      ),
      "utf8",
    );
    // Procedimento suportado: esquema, migração e reaplicação da migração.
    sql(migracao);
    sql(migracao);
    sql(`insert into auth.users values('${ids.admin}'),('${ids.gestor}'),('${ids.outro}');
 insert into organizacoes(id,nome) values('${ids.org}','Escritório Fictício A'),('${ids.outra}','Escritório Fictício B');
 insert into perfis(id,org_id,nome,email,papel) values('${ids.admin}',null,'Admin Fictício','admin@example.test','admin'),('${ids.gestor}','${ids.org}','Gestora Fictícia','gestora@example.test','gestor'),('${ids.outro}','${ids.outra}','Outro Gestor','outro@example.test','gestor');`);
    docker([
      "run",
      "-d",
      "--name",
      rest,
      "--network",
      prefixo,
      "-p",
      "127.0.0.1::3000",
      "-e",
      `PGRST_DB_URI=postgres://authenticator:senha-ficticia-local@${pg}:5432/postgres`,
      "-e",
      "PGRST_DB_SCHEMAS=public",
      "-e",
      "PGRST_DB_ANON_ROLE=anon",
      "-e",
      `PGRST_JWT_SECRET=${SECRET}`,
      "-e",
      "PGRST_DB_MAX_ROWS=500",
      "postgrest/postgrest:v13.0.7",
    ]);
    const port = docker(["port", rest, "3000/tcp"]).split(":").at(-1);
    const url = `http://127.0.0.1:${port}`;
    for (let i = 0; i < 100; i++) {
      try {
        const r = await fetch(url);
        if (r.ok) break;
      } catch {}
      await new Promise((r) => setTimeout(r, 100));
    }
    const estado = {
      falhas: new Set(),
      incompleto: false,
      planos: [{ type: "free", creditsType: "sendLimit", credits: 20 }],
      pedidos: [],
    };
    gateway = http.createServer((req, res) => {
      const u = new URL(req.url, "http://localhost");
      if (u.pathname === "/brevo-account") {
        res.setHeader("content-type", "application/json");
        res.end(JSON.stringify({ plan: estado.planos }));
        return;
      }
      const caminho = u.pathname.replace(/^\/rest\/v1/, "");
      const tabela = caminho.slice(1),
        select = u.searchParams.get("select") || "";
      const fonte =
        tabela === "xml_tarefas"
          ? select.includes("!inner(id,")
            ? "historico"
            : select.includes("detalhes") && !select.includes("!inner")
              ? "recorte"
              : "xml_tarefas"
          : tabela;
      estado.pedidos.push({ fonte, query: u.search });
      if (estado.falhas.has(fonte)) {
        res.writeHead(503, { "content-type": "application/json" });
        res.end(JSON.stringify({ message: "Falha sintética" }));
        return;
      }
      const proxy = http.request(
        url + caminho + u.search,
        {
          method: req.method,
          headers: { ...req.headers, host: new URL(url).host },
        },
        (r) => {
          let texto = "";
          r.on("data", (c) => (texto += c));
          r.on("end", () => {
            if (
              estado.incompleto &&
              fonte === "historico" &&
              r.statusCode === 200 &&
              req.method === "GET"
            ) {
              const linhas = JSON.parse(texto);
              if (linhas[0]) delete linhas[0].xml_agendamentos;
              texto = JSON.stringify(linhas);
            }
            const h = { ...r.headers };
            delete h["content-length"];
            res.writeHead(r.statusCode, h);
            res.end(texto);
          });
        },
      );
      proxy.on("error", () => {
        res.writeHead(502);
        res.end();
      });
      req.pipe(proxy);
    });
    await new Promise((r) => gateway.listen(0, "127.0.0.1", r));
    return {
      url: `http://127.0.0.1:${gateway.address().port}`,
      postgrest: url,
      ids,
      sql,
      token,
      fechar,
      estado,
      versao: sql("select version();"),
      migracao,
      pg,
      rest,
    };
  } catch (e) {
    await fechar();
    throw e;
  }
}
module.exports = { iniciar, ids, token };
