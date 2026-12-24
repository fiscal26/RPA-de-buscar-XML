# LotiVisse V1.1 · Ponto de retomada

**24/12/2026 · Em migração · Ainda sem aceite para cliente real**

| Referência | Estado observado |
|---|---|
| Integração | [PR #78](https://github.com/fiscal26/RPA-de-buscar-XML/pull/78) · `release/v1.0.0-stabilization` → `homologacao` |
| Base desta revisão | [7b332f4](https://github.com/fiscal26/RPA-de-buscar-XML/commit/7b332f4ef0234f913a40fae96771cf345c76fea4) · último código examinado em `9f18dee`. Confira a ponta antes de continuar. |
| Trabalho anterior | `38af47a` do [#80](https://github.com/fiscal26/RPA-de-buscar-XML/pull/80) já entrou no #78 em `2ce8643`. Decisões posteriores mudaram parte dele. |
| Objetivo | Resolver os impeditivos para os primeiros clientes reais. [Critérios](docs/engineering/RELEASE-CRITERIA.md) |
| Próximo recorte | **M02** · Claude implementa o fluxo mínimo da origem `sefaz_pb`. Codex revisa o contrato e a prova independente. Atribuições propostas até o responsável registrar o início. |

## Comece aqui

1. Leia [arquitetura](docs/architecture/ARCHITECTURE-V1.1.md), [M02](docs/architecture/MIGRATION-PLAN.md#m02-fluxo-mínimo), [decisões da PO](docs/engineering/PO-DECISIONS.md) e [regras da equipe](docs/engineering/ENGINEERING-GUIDELINES.md).
2. Retome o passo 2 da [Spec 03](docs/engineering/V1.0.0-SPEC03-DESENHO.md#7-ordem-de-implementação). Modele a pasta, os itens e a intenção de publicação usando os registros existentes. Em seguida integre a seleção e o publicador. Comece com uma empresa e uma competência fictícias, em destino isolado.
3. Antes de habilitar a rota no escritório piloto, conclua M03, confira o inventário e demonstre a exclusão dos caminhos antigos. O banco hoje recusa `nova` por uma razão válida. Mantenha a trava até que os documentos dependentes tenham dono.
4. Na próxima sessão com a PO, encaminhe **Q-V11-01** do [registro](docs/engineering/PO-DECISIONS.md). A modelagem dos documentos pode avançar independentemente da resposta.

## Evidência que muda o trabalho

- **T05 / 02-F**. Em 24/12 no laboratório, um pedido cancelado continuou marcado como cancelado e a cópia periódica enviou XML e PDF de CT-e. Com o escritório suspenso, nenhum dos dois saiu. [Prova e critério de substituição](docs/engineering/TEST-STRATEGY.md).
- **R11/N4 e N7**. A seleção de ZIPs ainda está isolada. O XML de CT-e precisa seguir mesmo com falha no PDF. Não gastar outra rodada em filtros pontuais do mecanismo antigo.
- **Monitores**. R41–R47 têm evidência local. Rever R49 de ponta a ponta e conferir em homologação a resposta 526 da SVRS. [Pendências e responsáveis](docs/architecture/MIGRATION-PLAN.md).
- **Limites**. Sem homologação V08 e sem autorização para produção. A incorporação deste plano não habilita rotas nem altera o código do produto.

Ao entregar um marco, atualize aqui a data, a base examinada, o PR de evidência, a etapa, quem assumiu, os impeditivos e a próxima ação. A [matriz anterior](docs/engineering/V1.0.0-ESTABILIZACAO-PLANO.md) guarda os IDs históricos. A sequência de trabalho atual está no [plano V1.1](docs/architecture/MIGRATION-PLAN.md).
