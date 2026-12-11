-- Troca ou renovação do certificado A1 reativa os monitores parados por "certificado".
-- O robô marca o monitor como "certificado" quando o A1 está vencido, ilegível ou recusado, e a fila não o escolhe
-- mais. Antes, enviar o certificado novo não mudava nada: o monitor ficava parado até alguém clicar em "Consultar
-- agora". Agora, ao gravar um A1 válido, os monitores da mesma organização e da mesma raiz de CNPJ (a matriz atende
-- as filiais, como na escolha do certificado pela fila) voltam para a fila. Reaplicável, sem apagar dados.
begin;

create or replace function public.xml_monitores_reativar_certificado()
returns trigger language plpgsql security definer set search_path = public as $$
begin
  -- certificado já vencido não reativa nada: o robô o recusaria de novo
  if new.validade is not null and new.validade <= now() then
    return new;
  end if;
  update public.xml_nfce_monitor m
     set status = 'fila', mensagem = '', proxima_consulta = now()
   where m.org_id = new.org_id and m.ativo and m.status = 'certificado'
     and left(m.cnpj, 8) = left(new.cnpj, 8);
  update public.xml_nfe_emit_monitor m
     set status = 'fila', mensagem = '', proxima_consulta = now()
   where m.org_id = new.org_id and m.ativo and m.status = 'certificado'
     and left(m.cnpj, 8) = left(new.cnpj, 8);
  -- Monitor Fiscal das recebidas: a distribuição do Ambiente Nacional pede 1 hora entre consultas
  update public.xml_nfe_monitor m
     set status = 'fila', mensagem = '',
         proxima_consulta = greatest(now(), coalesce(m.ultima_consulta, now()) + interval '1 hour')
   where m.org_id = new.org_id and m.ativo and m.status = 'certificado'
     and left(m.cnpj, 8) = left(new.cnpj, 8);
  return new;
end $$;

revoke all on function public.xml_monitores_reativar_certificado() from public, anon, authenticated;

drop trigger if exists xml_monitores_reativar_certificado on public.xml_nfse_certificados;
create trigger xml_monitores_reativar_certificado
  after insert or update of pfx_cifrado, senha_cifrada, validade on public.xml_nfse_certificados
  for each row execute function public.xml_monitores_reativar_certificado();

notify pgrst, 'reload schema';
commit;
