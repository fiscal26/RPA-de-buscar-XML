// Simulador HTTP de Auth/PostgREST/Brevo. Persistência PGlite; não é Supabase/PostgreSQL nativo.
const http = require("node:http");
const fs = require("node:fs");
const path = require("node:path");
const { randomUUID, createHash, createHmac } = require("node:crypto");
const { PGlite } = require("@electric-sql/pglite");
const ADMIN = "00000000-0000-4000-8000-000000000001";
const SERVICE = "service-ficticia";
async function iniciar() {
  const db = new PGlite();
  await db.exec(
    "create schema auth; create table auth.users(id uuid primary key, email text unique, password text, last_sign_in_at timestamptz);",
  );
  const schema = fs.readFileSync(
    path.join(__dirname, "../../supabase/schema.sql"),
    "utf8",
  );
  for (const tabela of ["organizacoes", "perfis"]) {
    const trecho = schema.match(
      new RegExp(
        `create table if not exists public\\.${tabela} \\([\\s\\S]*?\\n\\);`,
      ),
    );
    if (!trecho) throw Error(`DDL não localizado: ${tabela}`);
    await db.exec(trecho[0]);
  }
  await db.exec(
    "create table xml_tentativas(id uuid default gen_random_uuid(), tipo text, chave text, criado_em timestamptz default now());",
  );
  await db.query("insert into auth.users(id,email,password) values ($1,$2,$3)", [
    ADMIN,
    "admin@example.test",
    "Provisoria123!",
  ]);
  await db.query(
    "insert into perfis(id,nome,email,papel) values ($1,'Admin Fictício',$2,'admin')",
    [ADMIN, "admin@example.test"],
  );
  const controles = {
    envioFalha: false,
    linkFalha: false,
    perfilFalha: false,
    nativoFalha: false,
    leituraFalha: null, // nome da tabela cuja leitura pelo servidor (service role) falha
    tentativasEscritaFalha: false,
  };
  const mensagens = [],
    tokens = new Map(),
    codigos = new Map(),
    renovacoes = new Map();
  const erro = (res, status, msg) => {
    res.writeHead(status, { "content-type": "application/json" });
    res.end(JSON.stringify({ code: "simulado", msg, message: msg }));
  };
  const json = (res, valor, status = 200) => {
    res.writeHead(status, { "content-type": "application/json" });
    res.end(JSON.stringify(valor));
  };
  async function usuario(id) {
    return (await db.query("select * from auth.users where id=$1", [id]))
      .rows[0];
  }
  const publico = (u) => ({
    id: u.id,
    email: u.email,
    aud: "authenticated",
    role: "authenticated",
    email_confirmed_at: new Date().toISOString(),
    last_sign_in_at: u.last_sign_in_at
      ? new Date(u.last_sign_in_at).toISOString()
      : null,
    app_metadata: {},
    user_metadata: {},
    created_at: new Date().toISOString(),
  });
  function jwt(id) {
    const parte = (o) => Buffer.from(JSON.stringify(o)).toString("base64url");
    const texto = `${parte({ alg: "HS256", typ: "JWT" })}.${parte({ sub: id, aud: "authenticated", role: "authenticated", exp: Math.floor(Date.now() / 1000) + 3600 })}`;
    return `${texto}.${createHmac("sha256", "segredo-ficticio-local").update(texto).digest("base64url")}`;
  }
  function identidade(req) {
    const token = (req.headers.authorization || "").replace(/^Bearer /, "");
    if (token === SERVICE) return "service";
    try {
      return JSON.parse(Buffer.from(token.split(".")[1], "base64url")).sub;
    } catch {
      return null;
    }
  }
  function sessao(u) {
    const refresh = randomUUID();
    renovacoes.set(refresh, u.id);
    return {
      access_token: jwt(u.id),
      refresh_token: refresh,
      token_type: "bearer",
      expires_in: 3600,
      expires_at: Math.floor(Date.now() / 1000) + 3600,
      user: publico(u),
    };
  }
  function novoToken(email) {
    for (const [k, v] of tokens) if (v.email === email) tokens.delete(k);
    const token = randomUUID();
    tokens.set(token, { email });
    return token;
  }
  const requisicoes = [];
  const server = http.createServer(async (req, res) => {
    try {
      const url = new URL(req.url, "http://localhost");
      let bruto = "";
      for await (const chunk of req) bruto += chunk;
      const corpo = bruto ? JSON.parse(bruto) : {};
      requisicoes.push({ metodo: req.method, caminho: url.pathname });
      if (url.pathname === "/brevo") {
        if (controles.envioFalha)
          return erro(res, 502, "DIAGNOSTICO_PRIVADO_FICTICIO");
        mensagens.push({ tipo: "brevo", ...corpo });
        return json(res, { messageId: randomUUID() }, 201);
      }
      if (url.pathname.startsWith("/auth/v1/")) {
        const acao = url.pathname.slice("/auth/v1/".length);
        const id = identidade(req);
        if (
          acao === "admin/users" &&
          req.method === "POST" &&
          id === "service"
        ) {
          const uid = randomUUID();
          try {
            await db.query("insert into auth.users(id,email,password) values ($1,$2,$3)", [
              uid,
              corpo.email,
              corpo.password,
            ]);
          } catch {
            return erro(res, 422, "User already registered");
          }
          return json(res, { user: publico(await usuario(uid)) });
        }
        if (acao.startsWith("admin/users/") && id === "service") {
          const uid = acao.split("/").at(-1);
          if (req.method === "GET") {
            if (controles.leituraFalha === "auth-usuario")
              return erro(res, 503, "DIAGNOSTICO_PRIVADO_FICTICIO");
            const u = await usuario(uid);
            return u ? json(res, publico(u)) : erro(res, 404, "User not found");
          }
          if (req.method === "DELETE") {
            await db.query("delete from auth.users where id=$1", [uid]);
            return json(res, {});
          }
          await db.query("update auth.users set password=$1 where id=$2", [
            corpo.password,
            uid,
          ]);
          return json(res, { user: publico(await usuario(uid)) });
        }
        if (acao === "admin/generate_link" && id === "service") {
          if (controles.linkFalha)
            return erro(res, 503, "DIAGNOSTICO_PRIVADO_FICTICIO");
          const u = (
            await db.query("select * from auth.users where email=$1", [
              corpo.email,
            ])
          ).rows[0];
          if (!u) return erro(res, 404, "User not found");
          return json(res, {
            ...publico(u),
            hashed_token: novoToken(u.email),
            action_link: "https://unused.example.test",
            verification_type: "recovery",
          });
        }
        if (acao === "recover") {
          if (controles.nativoFalha)
            return erro(res, 503, "DIAGNOSTICO_PRIVADO_FICTICIO");
          const u = (
            await db.query("select * from auth.users where email=$1", [
              corpo.email,
            ])
          ).rows[0];
          if (u) {
            const code = randomUUID();
            codigos.set(code, {
              email: u.email,
              challenge: corpo.code_challenge,
            });
            const link = new URL(url.searchParams.get("redirect_to"));
            link.searchParams.set("code", code);
            mensagens.push({ tipo: "nativo", email: u.email, link: link.href });
          }
          return json(res, {});
        }
        if (acao === "verify") {
          const token = tokens.get(corpo.token_hash);
          tokens.delete(corpo.token_hash);
          if (!token || corpo.type !== "recovery")
            return erro(res, 403, "Token expirado");
          const u = (
            await db.query(
              "update auth.users set last_sign_in_at=now() where email=$1 returning *",
              [token.email],
            )
          ).rows[0];
          return json(res, sessao(u));
        }
        if (acao === "token") {
          let u;
          if (url.searchParams.get("grant_type") === "password")
            u = (
              await db.query(
                "select * from auth.users where email=$1 and password=$2",
                [corpo.email, corpo.password],
              )
            ).rows[0];
          else if (url.searchParams.get("grant_type") === "pkce") {
            const c = codigos.get(corpo.auth_code);
            if (
              c &&
              createHash("sha256")
                .update(corpo.code_verifier || "")
                .digest("base64url") === c.challenge
            ) {
              codigos.delete(corpo.auth_code);
              u = (
                await db.query("select * from auth.users where email=$1", [
                  c.email,
                ])
              ).rows[0];
            }
          } else if (url.searchParams.get("grant_type") === "refresh_token")
            u = await usuario(renovacoes.get(corpo.refresh_token));
          if (u)
            u = (
              await db.query(
                "update auth.users set last_sign_in_at=now() where id=$1 returning *",
                [u.id],
              )
            ).rows[0];
          return u
            ? json(res, sessao(u))
            : erro(res, 400, "Credenciais inválidas");
        }
        if (acao === "logout") return json(res, {});
        if (acao === "user" && id && id !== "service") {
          if (req.method === "PUT")
            await db.query("update auth.users set password=$1 where id=$2", [
              corpo.password,
              id,
            ]);
          const u = await usuario(id);
          return u ? json(res, publico(u)) : erro(res, 401, "Sem sessão");
        }
        return erro(res, 401, "Não autorizado");
      }
      if (url.pathname.startsWith("/rest/v1/")) {
        const tabela = url.pathname.slice("/rest/v1/".length),
          id = identidade(req);
        if (!id) return erro(res, 401, "Sem sessão");
        if (!["organizacoes", "perfis", "xml_tentativas"].includes(tabela))
          return json(res, []);
        const params = [],
          filtros = [];
        for (const [coluna, valor] of url.searchParams) {
          if (["select", "order", "limit", "columns"].includes(coluna))
            continue;
          if (!/^[a-z_]+$/.test(coluna)) throw Error("Coluna inválida");
          const ponto = valor.indexOf("."),
            op = valor.slice(0, ponto),
            operadores = { eq: "=", gte: ">=", lt: "<" };
          if (!operadores[op])
            throw Error(`Operador não suportado: ${coluna}:${op}`);
          params.push(valor.slice(ponto + 1));
          filtros.push(`${coluna}${operadores[op]}$${params.length}`);
        }
        if (
          id === "service" &&
          ["GET", "HEAD"].includes(req.method) &&
          controles.leituraFalha === tabela
        )
          return erro(res, 503, "DIAGNOSTICO_PRIVADO_FICTICIO");
        if (
          id === "service" &&
          req.method === "POST" &&
          tabela === "xml_tentativas" &&
          controles.tentativasEscritaFalha
        )
          return erro(res, 503, "DIAGNOSTICO_PRIVADO_FICTICIO");
        if (id !== "service") {
          const p = (await db.query("select * from perfis where id=$1", [id]))
            .rows[0];
          if (!p) return erro(res, 403, "Sem perfil");
          if (p.papel !== "admin") {
            params.push(p.org_id);
            filtros.push(
              `${tabela === "perfis" ? "org_id" : "id"}=$${params.length}`,
            );
          }
          if (req.method !== "GET" && req.method !== "HEAD")
            return erro(res, 403, "Escrita reservada ao servidor");
        }
        const where = filtros.length ? ` where ${filtros.join(" and ")}` : "";
        let rows;
        if (req.method === "POST") {
          if (tabela === "perfis" && controles.perfilFalha)
            return erro(res, 500, "Falha simulada do perfil");
          rows = [];
          for (const item of Array.isArray(corpo) ? corpo : [corpo]) {
            const keys = Object.keys(item);
            if (keys.some((k) => !/^[a-z_]+$/.test(k)))
              throw Error("Campo inválido");
            const r = await db.query(
              `insert into ${tabela} (${keys.join(",")}) values (${keys.map((_, i) => "$" + (i + 1)).join(",")}) returning *`,
              Object.values(item),
            );
            rows.push(...r.rows);
          }
        } else if (req.method === "PATCH") {
          const keys = Object.keys(corpo);
          const vals = [...params, ...Object.values(corpo)];
          rows = (
            await db.query(
              `update ${tabela} set ${keys.map((k, i) => `${k}=$${params.length + i + 1}`).join(",")}${where} returning *`,
              vals,
            )
          ).rows;
        } else if (req.method === "DELETE")
          rows = (
            await db.query(`delete from ${tabela}${where} returning *`, params)
          ).rows;
        else
          rows = (await db.query(`select * from ${tabela}${where}`, params))
            .rows;
        res.setHeader(
          "content-range",
          `0-${Math.max(0, rows.length - 1)}/${rows.length}`,
        );
        if (req.method === "HEAD") {
          res.writeHead(200);
          return res.end();
        }
        const cols = url.searchParams.get("select");
        if (cols && cols !== "*")
          rows = rows.map((row) =>
            Object.fromEntries(cols.split(",").map((k) => [k, row[k]])),
          );
        if (req.headers.accept?.includes("application/vnd.pgrst.object+json")) {
          if (rows.length !== 1)
            return erro(
              res,
              406,
              "JSON object requested, multiple (or no) rows returned",
            );
          return json(res, rows[0]);
        }
        return json(res, rows);
      }
      return erro(res, 404, "Rota não simulada");
    } catch (e) {
      console.error("Simulador:", e.message);
      erro(res, 500, "Falha do simulador");
    }
  });
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  return {
    db,
    controles,
    mensagens,
    requisicoes,
    tokens,
    url: `http://127.0.0.1:${server.address().port}`,
    ADMIN,
    SERVICE,
    async fechar() {
      server.closeAllConnections?.();
      await new Promise((r) => server.close(r));
      await db.close();
    },
  };
}
module.exports = { iniciar };
