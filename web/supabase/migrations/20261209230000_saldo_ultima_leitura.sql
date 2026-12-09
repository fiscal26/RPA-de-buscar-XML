-- 2Captcha: distinguir a última tentativa da última leitura válida, sem alterar o contrato do robô.
-- O horário verdadeiro de saldos legados é desconhecido até a próxima leitura bem-sucedida.
begin;

alter table public.xml_api_saldos add column if not exists saldo_lido_em timestamptz;

create or replace function public.xml_api_registrar_saldo(p_servico text, p_saldo numeric, p_unidade text,
                                                          p_usos integer, p_aviso text)
returns void language plpgsql security definer set search_path = public as $$
declare
  v_mes text := to_char(now() at time zone 'America/Sao_Paulo', 'YYYY-MM');
begin
  if p_servico not in ('2captcha', 'meudanfe') then
    raise exception 'serviço desconhecido: %', p_servico;
  end if;
  if coalesce(p_usos, 0) < 0 then
    raise exception 'uso negativo: %', p_usos;
  end if;
  insert into public.xml_api_saldos as s (servico, saldo, unidade, uso_mes, mes, aviso, aviso_em, atualizado_em, saldo_lido_em)
  values (p_servico, p_saldo, coalesce(p_unidade, ''), coalesce(p_usos, 0), v_mes, coalesce(p_aviso, ''),
          case when coalesce(p_aviso, '') <> '' then now() end, now(),
          case when p_servico = '2captcha' and p_saldo is not null then now() end)
  on conflict (servico) do update set
    saldo = coalesce(excluded.saldo, s.saldo),
    unidade = coalesce(nullif(p_unidade, ''), s.unidade),
    uso_mes = case when s.mes = v_mes then s.uso_mes + coalesce(p_usos, 0) else coalesce(p_usos, 0) end,
    mes = v_mes,
    aviso = coalesce(p_aviso, s.aviso),
    aviso_em = case when p_aviso is null then s.aviso_em when p_aviso = '' then null
                    when p_aviso = s.aviso then s.aviso_em else now() end,
    atualizado_em = excluded.atualizado_em,
    saldo_lido_em = coalesce(excluded.saldo_lido_em, s.saldo_lido_em);
end $$;

revoke all on function public.xml_api_registrar_saldo(text, numeric, text, integer, text) from public, anon, authenticated;
grant execute on function public.xml_api_registrar_saldo(text, numeric, text, integer, text) to service_role;

notify pgrst, 'reload schema';
commit;
