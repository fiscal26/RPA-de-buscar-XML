import Tabela from "@/components/ui/Tabela";
import BotaoConfirmar from "@/components/ui/BotaoConfirmar";
import BotaoEnviar from "@/components/ui/BotaoEnviar";
import { CONFIRMAR_SUSPENSAO, FALHA_ALTERAR_ESCRITORIO, situacaoEscritorio } from "@/lib/suspensao";
import { redirect } from "next/navigation";
import { contexto } from "@/lib/sessao";
import { dataHoraBR, formatarDocumento } from "@/lib/documentos";
import { alternarAcesso, alternarEscritorio } from "./actions";
import { ExcluirEscritorio, ExcluirPessoa, FormEscritorio, FormPessoa, FormSenha } from "./Formularios";

type Pessoa = { id: string; org_id: string | null; nome: string; email: string; papel: string; ativo: boolean; criado_em: string };
type Org = { id: string; nome: string; documento: string; ativo: boolean; suspensao_efetiva_em?: string | null };

const PAPEL: Record<string, string> = { admin: "Administrador", gestor: "Gestor", usuario: "Colaborador" };

export default async function Equipe({ searchParams }: { searchParams: Promise<{ falha?: string }> }) {
  const { falha } = await searchParams;
  const { supabase, perfil, org, admin } = await contexto();
  if (!admin && perfil.papel !== "gestor") redirect("/painel");

  // "*" em escritórios: suspensao_efetiva_em (PO-78-28) pode ainda não existir no banco, e pedi-la pelo nome
  // derrubaria a consulta inteira.
  const [{ data: p, error: erroPessoas }, { data: o, error: erroEscritorios }] = await Promise.all([
    supabase.from("perfis").select("id, org_id, nome, email, papel, ativo, criado_em").order("nome"),
    admin ? supabase.from("organizacoes").select("*").order("nome") : Promise.resolve({ data: [], error: null }),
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

      {falha === "situacao" && <p className="faixa erro" role="alert">{FALHA_ALTERAR_ESCRITORIO}</p>}
      {(erroPessoas || erroEscritorios) && (
        <p className="faixa erro" role="alert">Não consegui carregar a equipe completa. O que falta na tela não foi apagado. Recarregue a página.</p>
      )}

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
          <p className="suave">A pessoa recebe por e-mail o link para criar a própria senha. A senha provisória é opcional: se preenchida, passe-a para a pessoa por outro meio.</p>
        </section>
      </div>

      {grupos.map(({ org: e, pessoas: lista }) => {
        const situacao = e && situacaoEscritorio(e);
        return (
        <section key={e?.id ?? "sem"} className="cartao">
          <div className="cabeca-cartao">
            <div>
              <h2 className="titulo-cartao">{e?.nome ?? "Escritório"}</h2>
              {admin && e && (
                <>
                  {e.documento && <p className="suave">CNPJ {formatarDocumento(e.documento)}</p>}
                  <div className="situacao-escritorio" role="status">
                    <span className={`status ${situacao?.classe}`}>{situacao?.rotulo}</span>
                    {situacao?.texto && <p className="suave">{situacao.texto}</p>}
                  </div>
                </>
              )}
            </div>
            {admin && e && (
              <div className="acoes-linha acoes-escritorio">
                <form action={alternarEscritorio}>
                  <input type="hidden" name="id" value={e.id} />
                  <input type="hidden" name="acao" value={e.ativo ? "suspender" : "liberar"} />
                  {e.ativo ? (
                    <BotaoConfirmar className="secundario pequeno" titulo={`Deseja realmente suspender o escritório ${e.nome}?`}
                      rotulo={`Suspender escritório ${e.nome}`} texto={CONFIRMAR_SUSPENSAO}
                      confirmar="Suspender escritório" desistir="Manter ativo" andamento="Suspendendo...">
                      Suspender escritório
                    </BotaoConfirmar>
                  ) : (
                    <BotaoEnviar className="secundario pequeno" rotulo={`Liberar escritório ${e.nome}`} andamento="Liberando...">
                      Liberar escritório
                    </BotaoEnviar>
                  )}
                </form>
                <ExcluirEscritorio id={e.id} nome={e.nome} />
              </div>
            )}
          </div>
          {!lista.length ? (
            <p className="suave">Ninguém cadastrado ainda.</p>
          ) : (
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
          )}
        </section>
        );
      })}
    </>
  );
}
