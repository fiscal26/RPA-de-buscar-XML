import Tabela from "@/components/ui/Tabela";
import { redirect } from "next/navigation";
import { contexto } from "@/lib/sessao";
import { dataHoraBR, formatarDocumento } from "@/lib/documentos";
import { alternarAcesso, alternarEscritorio } from "./actions";
import { ExcluirEscritorio, ExcluirPessoa, FormConvite, FormEscritorio, FormPessoa, FormSenha } from "./Formularios";

type Pessoa = { id: string; org_id: string | null; nome: string; email: string; papel: string; ativo: boolean; criado_em: string };
type Org = { id: string; nome: string; documento: string; ativo: boolean };

const PAPEL: Record<string, string> = { admin: "Administrador", gestor: "Gestor", usuario: "Colaborador" };

export default async function Equipe() {
  const { supabase, perfil, org, admin } = await contexto();
  if (!admin && perfil.papel !== "gestor") redirect("/painel");

  const [{ data: p }, { data: o }] = await Promise.all([
    supabase.from("perfis").select("id, org_id, nome, email, papel, ativo, criado_em").order("nome"),
    admin ? supabase.from("organizacoes").select("id, nome, documento, ativo").order("nome") : Promise.resolve({ data: [] }),
  ]);
  const pessoas = (p ?? []) as Pessoa[];
  const escritorios = (o ?? []) as Org[];
  const grupos = admin
    ? escritorios.map((e) => ({ org: e, pessoas: pessoas.filter((x) => x.org_id === e.id) }))
    : [{ org: org ? { ...org, documento: "" } : null, pessoas: pessoas.filter((x) => x.org_id === perfil.org_id) }];

  return (
    <>
      <div className="cabeca-pagina">
        <div>
          <h1>Equipe</h1>
          <p className="suave">
            {admin
              ? "Crie os escritórios clientes com o gestor de cada um. O gestor cadastra os próprios colaboradores."
              : "Cadastre quem do escritório usa o portal. Cada pessoa entra com o próprio e-mail."}
          </p>
        </div>
      </div>

      <div className={admin ? "duas-colunas" : ""}>
        {admin && (
          <section className="cartao">
            <h2 className="titulo-cartao">Novo escritório</h2>
            <FormEscritorio />
          </section>
        )}
        <section className="cartao">
          <h2 className="titulo-cartao">{admin ? "Nova pessoa num escritório" : "Novo colaborador"}</h2>
          <FormPessoa organizacoes={admin ? escritorios.filter((e) => e.ativo) : undefined} />
          <p className="suave">
            {admin
              ? "Com o envio configurado, tentamos enviar o link para criar a senha e mostramos o resultado. Se não chegar, defina uma senha provisória em Senha e passe-a por outro meio, ou peça que a pessoa use Esqueci minha senha na tela de entrada."
              : "Com o envio configurado, tentamos enviar o link para criar a senha e mostramos o resultado. Se o link vencer ou não chegar, use Reenviar convite na lista da equipe (só vale para quem ainda não entrou) ou defina uma senha provisória em Senha. Quem já criou a senha troca por Esqueci minha senha ou por Senha."}
          </p>
        </section>
      </div>

      {grupos.map(({ org: e, pessoas: lista }) => (
        <section key={e?.id ?? "sem"} className="cartao">
          <div className="cabeca-cartao">
            <div>
              <h2 className="titulo-cartao">{e?.nome ?? "Escritório"}</h2>
              {admin && e && (
                <p className="suave">
                  {e.documento ? `CNPJ ${formatarDocumento(e.documento)}. ` : ""}
                  {e.ativo ? "Acesso liberado." : "Acesso suspenso: ninguém deste escritório consegue entrar."}
                </p>
              )}
            </div>
            {admin && e && (
              <div className="acoes-linha">
                <form action={alternarEscritorio}>
                  <input type="hidden" name="id" value={e.id} />
                  <button type="submit" className="secundario pequeno">
                    {e.ativo ? "Suspender escritório" : "Liberar escritório"}
                  </button>
                </form>
                <ExcluirEscritorio id={e.id} nome={e.nome} />
              </div>
            )}
          </div>
          {!lista.length ? (
            <p className="suave">Ninguém cadastrado ainda.</p>
          ) : (
            <>
            <p className="suave">Ativo significa que o acesso está liberado. Para entrar, a pessoa precisa de uma senha definida por ela ou de uma senha provisória.</p>
            <Tabela rotulo="Integrantes da equipe">
              <table>
                <caption className="sr">Integrantes da equipe</caption>
                <thead><tr><th scope="col">Nome</th><th scope="col">E-mail</th><th scope="col">Papel</th><th scope="col">Situação</th><th scope="col">Desde</th><th scope="col"><span className="sr">Ações</span></th></tr></thead>
                <tbody>
                  {lista.map((x) => {
                    const podeMexer = x.id !== perfil.id && (admin || x.papel === "usuario");
                    return (
                      <tr key={x.id}>
                        <td className="cel-titulo">{x.nome || "—"}{x.id === perfil.id && <span className="suave"> (você)</span>}</td>
                        <td>{x.email}</td>
                        <td>{PAPEL[x.papel] ?? x.papel}</td>
                        <td><span className={`status ${x.ativo ? "st-ok" : "st-neutro"}`}>{x.ativo ? "Ativo" : "Desativado"}</span></td>
                        <td>{dataHoraBR(x.criado_em).slice(0, 10)}</td>
                        <td className="cel-acoes">
                          {podeMexer && (
                            <div className="acoes-linha">
                              <form action={alternarAcesso}>
                                <input type="hidden" name="id" value={x.id} />
                                <button type="submit" className={x.ativo ? "perigo pequeno" : "secundario pequeno"}>
                                  {x.ativo ? "Desativar" : "Reativar"}
                                </button>
                              </form>
                              <details className="trocar-senha">
                                <summary>Senha</summary>
                                <FormSenha id={x.id} />
                              </details>
                              {!admin && x.ativo && <FormConvite id={x.id} />}
                              <ExcluirPessoa id={x.id} nome={x.nome || x.email} />
                            </div>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </Tabela>
            </>
          )}
        </section>
      ))}
    </>
  );
}
