# LotiVisse V1.1 · Ponto de retomada

**30/12/2026 · Em migração · Ainda sem aceite para cliente real**

| Referência | Estado observado |
|---|---|
| Integração | [PR #78](https://github.com/fiscal26/RPA-de-buscar-XML/pull/78) · `release/v1.0.0-stabilization` → `homologacao` |
| Base desta revisão | Sem mudança de terceiros até 30/12. Suíte completa em `f6de6bf` sem falhas; [pareceres](docs/engineering/V1.0.0-ESTABILIZACAO-PARECERES.md), "Busca de nota". Confira a ponta antes de continuar. |
| Trabalho anterior | `38af47a` do [#80](https://github.com/fiscal26/RPA-de-buscar-XML/pull/80) já entrou no #78 em `2ce8643`. Decisões posteriores mudaram parte dele. |
| Objetivo | Resolver os impeditivos para os primeiros clientes reais. [Critérios](docs/engineering/RELEASE-CRITERIA.md) |
| Em curso | **Spec 04** (entrega, avisos e retenção) · Claude. Programada; revisão C e validação B com as condições atendidas; suíte completa em `852f1b0` sem falhas (dados fictícios, PostgreSQL real, Drive simulado). Limites da entrega antecipada aceitos (PO-78-48; [desenho](docs/engineering/V1.0.0-SPEC04-DESENHO.md), seção 5). Falta a PO decidir a limpeza de 60 dias com os números reais; por enquanto só há a lista. **Busca de nota** que não consta no acervo (PO-78-47): programada, B e C aprovados com as condições atendidas; migração nova `20261231180000`. CT-e e MEI já saem na pasta nova pela rota do ATF (conferido em 30/12). **Próximo:** fechamento da Spec 05 (roteiro de ativação). |

## Comece aqui

1. Leia [arquitetura](docs/architecture/ARCHITECTURE-V1.1.md), [M02](docs/architecture/MIGRATION-PLAN.md#m02-fluxo-mínimo), [decisões da PO](docs/engineering/PO-DECISIONS.md) e [regras da equipe](docs/engineering/ENGINEERING-GUIDELINES.md).
2. A rota nova já é aceita pelo banco (`preparando → nova ↔ pausada`), sem desligar gatilho, e nenhum escritório está nela. Com rota, só o publicador da pasta escreve: a entrega por arquivo e a cópia periódica ficam fora daquela origem.
3. Telas do portal (nome da pasta, bloqueios, conferência de versões): programadas em 28/12, ver pareceres, "Spec 03, passo 5". Ensaio completo do escritório de teste (só ATF, dados fictícios): concluído, ver "Spec 03, passo 6". NFS-e (PO-78-34): concluída em 29/12. Monitores (PO-78-42): entrega na pasta, telas e abertura da rota programadas em 30/12 (7c-e), com nenhum escritório ligado; ver pareceres, "etapa 7c-e". Próximos: busca de nota por número (PO-78-47), CT-e e MEI na conferência da pasta. Antes do piloto: inventário da pasta atual, ensaio com Drive real em conta de teste e a ordem de implantação (banco, robô, `drive.sh`, portal).
4. **Q-V11-01** foi respondida em 24/12: ao liberar, exigir novo pedido ([PO-78-38](docs/engineering/PO-DECISIONS.md)). Desenho no complemento de 24/12 da [Spec 02](docs/engineering/V1.0.0-SPEC02-DESENHO.md); a implementação está em curso.

## Evidência que muda o trabalho

- **T05 / 02-F**. Em 24/12 no laboratório, um pedido cancelado continuou marcado como cancelado e a cópia periódica enviou XML e PDF de CT-e. Com o escritório suspenso, nenhum dos dois saiu. [Prova e critério de substituição](docs/engineering/TEST-STRATEGY.md).
- **R11/N4 e N7**. A seleção de ZIPs ainda está isolada. O XML de CT-e precisa seguir mesmo com falha no PDF. Não gastar outra rodada em filtros pontuais do mecanismo antigo.
- **Monitores**. R41–R47 têm evidência local. Rever R49 de ponta a ponta e conferir em homologação a resposta 526 da SVRS. [Pendências e responsáveis](docs/architecture/MIGRATION-PLAN.md).
- **Limites**. Sem homologação V08 e sem autorização para produção. A incorporação deste plano não habilita rotas nem altera o código do produto.

Ao entregar um marco, atualize aqui a data, a base examinada, o PR de evidência, a etapa, quem assumiu, os impeditivos e a próxima ação. A [matriz anterior](docs/engineering/V1.0.0-ESTABILIZACAO-PLANO.md) guarda os IDs históricos. A sequência de trabalho atual está no [plano V1.1](docs/architecture/MIGRATION-PLAN.md).
