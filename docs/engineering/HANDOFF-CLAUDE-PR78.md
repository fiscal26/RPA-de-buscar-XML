# Continuidade do PR #78 para Claude e equipe • 23/12/2026

> **Para retomar a V1.1, leia [STATE.md](../../STATE.md).** A sequência M01–M09 e as regras de revisão da V1.1 substituem o roteiro de trabalho deste registro histórico. Os IDs, as provas e as pendências continuam disponíveis.

**Próxima etapa da V1.1 — Frente 03, pastas e ZIPs.** Antes de mudar a rota de entrega, fechar o conflito entre o robô e a cópia periódica (02-F) no piloto. O PR #78 continua sendo a estabilização V1.0.0. Sem autorização para merge ou produção.

> **Decisões da PO de 23 e 24/12** — suspender cancela as coletas e a liberação exige novo pedido (PO-78-38, de 24/12), e o PDF refeito é avisado só no
> portal, sem e-mail (PO-78-36). Por isso as migrações `20261224110000` e `20261224130000` e a variável `EMAIL_SUPORTE` saíram. Onde o texto
> abaixo diz o contrário, valem as decisões.

## O que aproveitar

Base conferida em `95fa773` de `release/v1.0.0-stabilization`. Veja os relatos [01](https://github.com/fiscal26/RPA-de-buscar-XML/pull/78#issuecomment-7994770959) e [02](https://github.com/fiscal26/RPA-de-buscar-XML/pull/78#issuecomment-7994771330), [decisões da PO](PO-DECISIONS.md) e [desenho da Spec 02](V1.0.0-SPEC02-DESENHO.md). O último commit tornou obrigatórios os testes de 30 minutos, resposta tardia e isolamento entre escritórios, inclusive NFS-e. As funcionalidades vieram antes.

Reutilize o registro por arquivo de `1d5583d`, a recuperação de `5380139`, a liberação da caixa ATF de `0047a0a` e a fila de `ac30819`. Preserve a correção do complemento MEI. Descarte do pacote anterior os esquemas paralelos de fila e entrega e suas migrações com números coincidentes. A versão de referência usa `entregando`, `xml_entregas` e `xml_entrega_tarefas`.

## O que cada parte decide

| Parte | Responsabilidade |
| --- | --- |
| Portal | Nomear o escritório, explicar consequências e oferecer desistência. Exibir o erro no próprio escritório se o banco não confirmar. Pedido igual concluído com sucesso há menos de 30 min exige confirmação. |
| Banco | Autorizar por escritório e tentativa. Cancelar coletas na mesma transação da suspensão. Manter o registro de entrega e recusar a resposta antiga. |
| Coleta | Consultar o fisco, salvar o arquivo e registrar o resultado. Respeitar a parada e liberar a caixa do login. Falha no Drive não pede nova coleta. |
| Entrega | Verificar o conteúdo de cada arquivo, conferir autorização e registrar a confirmação do destino. Manter o Drive e as pastas que o escritório usa no Domínio. |
| Cópia periódica | Atender origens ainda sem registro completo. Aguardar se a consulta de suspensão falhar. A migração deve deixar um único responsável por cada pasta. |

### Orientações recebidas do responsável pelo projeto

Estas instruções vêm da conversa de trabalho. As decisões formais da PO continuam identificadas no registro próprio.

- **Suspender escritório.** Cancelar coletas pendentes e em andamento, inclusive repetição já agendada. O envio iniciado pode terminar. Ao liberar, entregar o que já foi coletado. Exigir pedido novo para o restante. A mudança de estado também verifica pedidos pendentes ao liberar, inclusive os de escritórios já suspensos quando a migração entrou. O monitoramento contínuo é preservado. Conferir escritórios já suspensos antes de migrar.
- **Pausar ou cancelar um pedido individual.** Preservar as ações e os avisos próprios do PR. Cancelar o pedido também cancela sua entrega pendente. Não reutilizar essa ação para suspender o escritório. Respeitar PO-78-27 a 31.
- **PDF danificado refeito.** PO-78-36 definiu aviso só no portal. A orientação anterior de e-mail obrigatório foi substituída.
- **Testes.** O H2 (link simbólico na pasta da empresa) tinha sido retirado no `38af47a`. Voltou como falha esperada, porque a PO deixou essa decisão para antes de fechar o PR (PO-78-14). As validações de armazenamento continuam ativas. DANFE agrupado do ATF segue fora da V1 (PO-78-23).

## Prova da Frente 03 e próximo trabalho

Com dados fictícios, um escritório ativo, uma empresa e uma competência da SEFAZ/PB, cancelei um pedido já registrado antes da cópia. O publicador respeitou o cancelamento. Após simular arquivo com cinco minutos e executar os comandos da unidade de `servidor/drive.sh` com rclone local, o mesmo XML apareceu no destino. O banco ainda dizia `cancelada`. O teste isolado do publicador não cobre a segunda via.

1. Usar o diagnóstico de leitura abaixo no laboratório. Conferir em especial ZIPs, PDFs derivados e arquivos trocados. A ferramenta compara arquivos locais com o registro, sem enviar, apagar, chamar o fisco ou alterar rotas.
2. No piloto, separar apenas a pasta `sefaz_pb` desse escritório. Para cada arquivo sem registro, definir quem o entrega. Preservar o caminho exigido pelo Domínio. Não excluir o escritório inteiro do timer, pois isso afeta NFS-e e monitores.
3. Conferir a exclusão da pasta pelo timer normal, retomada, reconciliação e ferramenta de ZIPs do desenho 02. Só trocar a rota quando a exclusão estiver confirmada e os arquivos sem registro estiverem explicados. Repetir a prova com o timer real do laboratório. O cancelado deve ficar fora, o autorizado chegar uma vez e outra origem continuar sendo atendida.
4. Frente 04 cobre reenvio sem recaptura, conflitos de substituição, recibo e retenção. A janela de 35 dias do timer continua existindo. Na 05, revisar as correções integradas de lacunas, certificados e rodízio das reservas. Não considerar as frentes encerradas por este commit.

### Rota da pasta `sefaz_pb` (só no laboratório ou no escritório de teste)

A pasta fica fora dos cinco caminhos que escrevem no Drive em volta da entrega por tarefa. A prova está em `robo/tests/test_spec03_rota_drive.py`, com PostgreSQL e rclone locais e as linhas de `servidor/drive.sh`. Não há tela: a rota muda por SQL, feito pela LotiVisse.

**Desde `20261224180000`, o banco aceita `preparando → nova`.** A troca de rota exige inventário das saídas, exclusão dos caminhos antigos e ensaio autorizado com Drive real. A atualização abaixo não ativa o piloto.

O que já pode ser feito é o ensaio da parada:

1. `update organizacoes set drive_rotas = '{"sefaz_pb": "preparando"}' where id = '<escritório>';` A partir daqui ninguém escreve nessa pasta: a entrega por tarefa espera, com aviso na tela, e a cópia periódica a deixa de lado no ciclo seguinte do timer. As outras origens continuam.
2. Esperar um ciclo do timer que **começou** depois do passo 1 e conferir a pasta em `_diagnostico/drive-exclusoes.txt`.
3. Rodar o diagnóstico abaixo com `--drive`. Sobra em `sem_registro` o que ainda não chegou ao Drive e não tem quem o entregue.
4. Gravar `null` para voltar ao normal. A cópia periódica só alcança os últimos 35 dias: não ensaiar com escritório suspenso, nem reativar durante o ensaio. Também não usar `mover_zips_antigos.py --mover` sem `--drive`: ele não pergunta a rota.

Com o banco fora do ar, nada é copiado. Robô anterior a esta versão não conhece a rota: atualizar robô e `drive.sh` antes do passo 1 e não voltar de versão com a rota gravada. Não reaplicar sozinha uma migração anterior que recrie `xml_entrega_autorizar`: ela desfaz a pausa.

**Se os bytes separados se perderem** (disco da VPS perdido no meio de uma troca), a pasta fica com a mudança começada. O publicador os separa de novo a partir do acervo. Sem o acervo, pedir a coleta da competência outra vez. Se a SEFAZ devolver um ZIP com outros bytes, não apagar linhas de `xml_publicacoes`: conferir no Drive o que já entrou e acertar o registro com a engenharia. Nada foi retirado do Drive nesse estado.

No banco descartável, exporte o resultado abaixo em JSON para a entrada padrão. Substitua o UUID pelo do piloto. Restrinja a saída ao laboratório, pois os caminhos identificam empresas.

```sql
select coalesce(json_agg(r), '[]'::json)
from (select org_id, caminho, md5, tamanho, estado from public.xml_entregas
      where org_id = '00000000-0000-4000-8000-0000000000a1') r;
```

```bash
python robo/observar_entregas.py "$RAIZ_DE_TESTE" 00000000-0000-4000-8000-0000000000a1 --drive "$DRIVE_DE_TESTE" < entregas.json
```

## Evidência e implantação

- PostgreSQL 17.6 temporário, ensaio das três migrações sobre o schema de `95fa773`. Seis casos de entrega com rclone local e ponte HTTP para as funções do banco. O laboratório usou psycopg no lugar do executável psql e um cluster sem privilégios. A massa ATF agora usa a origem `sefaz_pb` e IE válida. Ao suspender entre dois arquivos, um já havia chegado. As outras duas coletas foram canceladas. Ao liberar, só faltava enviar o segundo arquivo.
- Na consulta indisponível entre dois escritórios reativados, a base copiou 40 arquivos do segundo escritório, já suspenso. Depois da correção foram zero. O primeiro recebeu os 40. A ferramenta manual de ZIPs agora exige escritório identificado e ativo, e preserva o original se faltar confirmação do conteúdo no Drive.
- Seleção de 52 casos Python e 71 verificações Node, incluindo os três testes de `95fa773`, repetição das 22h, motor e suporte com envio simulado. TypeScript e build do portal passaram. Chromium com 390 e 1440 px cobriu desistência, confirmação única, erro no cartão e recarga.
- Para reproduzir, priorize `test_spec02_entrega_e2e_pg.py`, `test_spec01_po_78_30.py` (O13), `test_timer_sem_consulta.py`, `regressao-mutacao-db.test.cjs` e `sefaz-reprocessar-db.test.cjs`. Verifique se o PostgreSQL local está disponível antes de contabilizar os testes. Teste pulado não é evidência.
- Limite conhecido dos monitores por numeração (NFC-e e NF-e emitidas): se o emissor salta mais de 5 números para a frente, as notas depois do salto só são achadas quando o escritório informa uma nota delas como referência. A tela não tem como avisar, porque o robô ainda não sabe do salto. Pela PO-78-37, um trecho de mais de 100 números sem nota é consultado uma vez: se uma loja emitir mais de 100 notas seguidas em contingência e elas chegarem à SEFAZ depois dessa consulta, só são achadas quando o escritório informa a última. Uma recusa da SEFAZ que não fala do número (por exemplo 526) também gasta essa consulta única: conferir na homologação quais códigos a SVRS devolve. Uma nota isolada com mês anterior ao teto da PO-78-19 no meio da numeração encerra a busca do intervalo, sem aviso. O que a SVRS responde a chaves antigas e a números com 999 só a homologação mostra.
- V08 pendente. Não houve acesso a ATF, Supabase, VPS, Drive, e-mail ou Domínio reais de clientes. O preview do portal sozinho não valida a entrega fiscal.

### Implantação em homologação

Só executar com autorização. Para atualizar uma instalação anterior, separar o banco em duas etapas. Manter o piloto desligado e evitar mudanças de suspensão ou liberação durante a atualização. Até a última migração, liberar ainda pode reiniciar uma coleta. Se uma etapa falhar, interromper a implantação antes de liberar a operação.

1. **Banco até [20261224180000](../../web/supabase/migrations/20261224180000_entrega_pela_pasta.sql).** Conferir a base e aplicar em ordem as migrações do PR até a entrega pela pasta. Se o ambiente recebeu versões anteriores de `20261218100000`, `20261223100000`, `20261224100000` ou `20261224170000`, reaplicar a sequência desde `20261218100000`, incluindo as intermediárias. Conferir `xml_tarefas.suspensa_em`. A existência da coluna sozinha não confirma a atualização das funções.
2. **Robô.** Atualizar todas as instâncias para o mesmo candidato, verificar a versão em execução e reaplicar `servidor/drive.sh`. Conferir que a cópia periódica respeita as exclusões. O robô antigo não reconhece o motivo `suspensa`.
3. **Banco com [20261224190000](../../web/supabase/migrations/20261224190000_suspensao_cancela_coletas.sql).** Aplicar a regra PO-78-38 só depois de confirmar o robô novo. Se a migração recusar a base, conferir a etapa 1. Não desativar a proteção.
4. **Portal.** Atualizar depois do banco. Conferir a configuração de `EMAIL_REMETENTE`, `BREVO_API_KEY` e `CRON_SECRET`. Em escritório de teste, suspender e liberar com um pedido pendente e um serviço já coletado. Confirmar que o incompleto continua cancelado, sem repetição às 22h, o serviço pronto segue para entrega e um novo pedido pode ser reservado.

**Ensaio local de 24/12/2026.** PostgreSQL 17.7 com dados fictícios. A última migração sozinha recusou a base de `5953399`. Com as 13 migrações de `61ade39` em ordem, a fila preservou o pedido durante a atualização. Após suspender e liberar, ele continuou cancelado e um novo pedido pôde ser reservado. O mesmo ocorreu com o schema novo. A prova local não valida a implantação na VPS ou no Supabase do projeto.

## Como trabalhar em conjunto

Leia o HEAD remoto, compare com este ponto e preserve trabalho simultâneo. Um desenvolvedor e até dois revisores quando necessário. Faça uma revisão consolidada dos impeditivos com impacto demonstrável. Para cada etapa, registre o que mudou, a prova, o que impede uso e a próxima ação. Evite rodadas de ajustes sem impacto no uso. Reescreva apenas testes cujo contrato mudou e mantenha os que protegem dados e isolamento.

Engenharia resolve implementação e validação. Leve à PO somente decisões de produto em aberto, com consequência e opção recomendada. Prefira aviso e escolha quando o usuário puder decidir com segurança. Não permita sobrescrita, perda de arquivos ou envio sem autorização. Sem merge, tag ou uso de dados reais por iniciativa própria.
