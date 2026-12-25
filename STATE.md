# LotiVisse V1.1 · Ponto de retomada

**25/12/2026 · Em migração · Ainda sem aceite para cliente real**

| Referência | Estado observado |
|---|---|
| Integração | [PR #78](https://github.com/fiscal26/RPA-de-buscar-XML/pull/78) · `release/v1.0.0-stabilization` → `homologacao` |
| Base conferida | [61ade39](https://github.com/fiscal26/RPA-de-buscar-XML/commit/61ade398f4dedb9b214ef6bcc1da63f059766f63) · confira a ponta antes de continuar. |
| Trabalho anterior | `38af47a` do [#80](https://github.com/fiscal26/RPA-de-buscar-XML/pull/80) já entrou no #78 em `2ce8643`. Decisões posteriores mudaram parte dele. |
| Objetivo | Resolver os impeditivos para os primeiros clientes reais. [Critérios](docs/engineering/RELEASE-CRITERIA.md) |
| Em curso | **M02 e M03** da origem `sefaz_pb`. Banco, seleção, publicador, documentos, avisos e encerramento programados e provados com PostgreSQL real e Drive simulado. A revisão independente é parcial. Faltam o ensaio com Drive real e a validação do candidato. Ver [pareceres](docs/engineering/V1.0.0-ESTABILIZACAO-PARECERES.md), "Spec 03, passo 4". |

## Comece aqui

1. Confira [quem está trabalhando em quê](WORKSTREAMS.md). Consulte [arquitetura](docs/architecture/ARCHITECTURE-V1.1.md), [M02](docs/architecture/MIGRATION-PLAN.md#m02-fluxo-mínimo) e [M03](docs/architecture/MIGRATION-PLAN.md#m03-inventário-e-corte), [decisões da PO](docs/engineering/PO-DECISIONS.md) e [regras da equipe](docs/engineering/ENGINEERING-GUIDELINES.md).
2. A rota nova já é aceita pelo banco (`preparando → nova ↔ pausada`), sem desligar gatilho, conforme ensaio local. Nenhum piloto real foi validado nesta revisão. Em `nova`, só o publicador da pasta escreve naquela origem. Em `preparando` ou `pausada`, a publicação espera.
3. O próximo passo de produto é o portal (apelido, bloqueios e conferência de versões). Em paralelo, a sessão de João pode conferir a cobertura da M03 após combinar o escopo. Antes do piloto: inventário da pasta atual, ensaio com Drive real em conta de teste e [implantação em duas fases de banco](docs/engineering/HANDOFF-CLAUDE-PR78.md#implantação-em-homologação).
4. **Q-V11-01** foi respondida em 24/12: ao liberar, exigir novo pedido ([PO-78-38](docs/engineering/PO-DECISIONS.md)). Desenho no complemento de 24/12 da [Spec 02](docs/engineering/V1.0.0-SPEC02-DESENHO.md). A regra já está no código. A mudança só vale no banco após `20261224190000`.

## Evidência que muda o trabalho

- **T05 / 02-F**. Na rota antiga a cópia periódica enviou XML e PDF de CT-e de pedido cancelado. No ensaio de `61ade39` com a rota nova, os dois ficaram fora após o cancelamento. Na suspensão, os arquivos já coletados só saíram após a liberação. Drive simulado e timer local. [Prova e critério de substituição](docs/engineering/TEST-STRATEGY.md).
- **R11/N4 e N7**. A seleção está integrada ao publicador da pasta. O XML de CT-e precisa seguir mesmo com falha no PDF. Não gastar outra rodada em filtros pontuais do mecanismo antigo.
- **Monitores**. R41–R47 têm evidência local. Rever R49 de ponta a ponta e conferir em homologação a resposta 526 da SVRS. [Pendências e responsáveis](docs/architecture/MIGRATION-PLAN.md).
- **Caixa ATF**. Recuperação automática de consultas adiada. O [procedimento de conferência](robo/ATF.md) continua válido. Não limpar travas automaticamente. Ver [ensaio e limites](docs/engineering/TEST-STRATEGY.md#interrupção-do-atf). O ajuste local de mensagens ainda não entrou em `61ade39`.
- **Limites**. Sem homologação V08 e sem autorização para produção. A incorporação deste plano não habilita rotas nem altera o código do produto.

Ao entregar um marco, atualize aqui a data, a base examinada, o PR de evidência, a etapa, quem assumiu, os impeditivos e a próxima ação. A [matriz anterior](docs/engineering/V1.0.0-ESTABILIZACAO-PLANO.md) guarda os IDs históricos. A sequência de trabalho atual está no [plano V1.1](docs/architecture/MIGRATION-PLAN.md).
