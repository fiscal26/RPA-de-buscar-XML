import Link from "next/link";
import { contexto } from "@/lib/sessao";
import { carregarConferencias, carregarPastas, carregarPendenciasMonitor } from "@/lib/pastas-dados";
import Conferencias from "./Conferencias";
import ListaPastas from "./ListaPastas";
import Pendencias from "./Pendencias";

export default async function PastasDrive() {
  const { supabase, admin } = await contexto();
  const [pastas, notas, pendencias] = await Promise.all([
    carregarPastas(supabase).catch(() => null),
    carregarConferencias(supabase).catch(() => null),
    carregarPendenciasMonitor(supabase).catch(() => null),
  ]);
  return <>
    <p className="voltar"><Link href="/painel/empresas">Empresas</Link></p>
    <div className="cabeca-pagina"><div>
      <h1>Pastas no Drive</h1>
      <p className="suave">O robô entrega as notas de cada empresa na pasta com o código e o apelido dela. Sem a pasta confirmada, os pedidos da empresa ficam parados.</p>
    </div></div>
    {pastas === null ? <p className="faixa erro" role="alert">Não foi possível carregar as pastas. Nada foi perdido. Atualize a página.</p>
      : pastas.length ? <ListaPastas pastas={pastas} admin={admin} />
      : <p className="listagem-vazia">A entrega em pastas por empresa ainda não está ativa. Quando a LotiVisse ativar, as empresas aparecem aqui.</p>}
    {pendencias === null ? <p className="faixa erro" role="alert">Não foi possível carregar as notas do Monitor Fiscal que não entraram na pasta. Atualize a página.</p>
      : <Pendencias pendencias={pendencias} admin={admin} />}
    {notas === null ? <p className="faixa erro" role="alert">Não foi possível carregar as notas em mais de uma versão. Atualize a página.</p>
      : <Conferencias {...notas} admin={admin} />}
  </>;
}
