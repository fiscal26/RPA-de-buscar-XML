-- Saldos das APIs pagas, para o painel do administrador. O robô grava: o saldo do 2Captcha (lido a cada 30 minutos
-- pela rota getbalance) e, a cada rodada das NF-e emitidas, quantos XML baixou do Meu Danfe e o aviso de créditos
-- ou de API Key. O Meu Danfe não tem consulta de saldo: o painel mostra o uso do mês e o último aviso.
-- O Brevo é lido pelo próprio portal (BREVO_API_KEY) e não passa por aqui. Reaplicável, sem apagar dados.
begin;

create table if not exists public.xml_api_saldos (
  servico        text primary key check (servico in ('2captcha', 'meudanfe')),
  saldo          numeric(14, 4),
  unidade        text not null default '' check (unidade in ('', 'USD', 'BRL')),
  uso_mes        integer not null default 0 check (uso_mes >= 0),
  mes            text not null default to_char(now() at time zone 'America/Sao_Paulo', 'YYYY-MM'),
  aviso          text not null default '',
  aviso_em       timestamptz,
  atualizado_em  timestamptz not null default now()
);

alter table public.xml_api_saldos enable row level security;
drop policy if exists xml_api_saldos_ler on public.xml_api_saldos;
create policy xml_api_saldos_ler on public.xml_api_saldos for select to authenticated using ((select public.sou_admin()));
revoke all on public.xml_api_saldos from anon, authenticated;
grant select on public.xml_api_saldos to authenticated;

-- p_saldo nulo mantém o saldo anterior; p_aviso nulo mantém o aviso, '' limpa; p_usos soma no mês (zera na virada)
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
  insert into public.xml_api_saldos as s (servico, saldo, unidade, uso_mes, mes, aviso, aviso_em, atualizado_em)
  values (p_servico, p_saldo, coalesce(p_unidade, ''), coalesce(p_usos, 0), v_mes, coalesce(p_aviso, ''),
          case when coalesce(p_aviso, '') <> '' then now() end, now())
  on conflict (servico) do update set
    saldo = coalesce(excluded.saldo, s.saldo),
    unidade = coalesce(nullif(p_unidade, ''), s.unidade),
    uso_mes = case when s.mes = v_mes then s.uso_mes + coalesce(p_usos, 0) else coalesce(p_usos, 0) end,
    mes = v_mes,
    aviso = coalesce(p_aviso, s.aviso),
    aviso_em = case when p_aviso is null then s.aviso_em when p_aviso = '' then null
                    when p_aviso = s.aviso then s.aviso_em else now() end,
    atualizado_em = now();
end $$;

revoke all on function public.xml_api_registrar_saldo(text, numeric, text, integer, text) from public, anon, authenticated;
grant execute on function public.xml_api_registrar_saldo(text, numeric, text, integer, text) to service_role;

notify pgrst, 'reload schema';
commit;
