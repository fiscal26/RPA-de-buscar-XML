# Arquitetura de entrega da LotiVisse V1.1

**Objetivo de produto.** O escritório recebe os documentos corretos no Drive, na estrutura usada pelo Domínio. Uma indisponibilidade do destino não pode cobrar uma segunda consulta fiscal nem transformar uma coleta em entrega concluída.

Esta é a arquitetura de destino. O [estado da implementação](../../STATE.md) identifica o que já foi provado. Continuamos com o portal, PostgreSQL, robô Python e armazenamento local existentes. Os componentes abaixo são responsabilidades do código. Não exigem novos serviços de infraestrutura.

```mermaid
flowchart TD
    U["Portal e operação"] --> F["Fila do escritório"]
    F --> C["Coordenador de coleta"]
    C --> A["ATF e documentos"]
    C --> B["NFS-e e monitores"]
    A --> S["Originais na VPS"]
    B --> S
    S --> V["Seleção e organização"]
    V --> R["Registro de documentos"]
    R --> P["Publicador único"]
    P -->|"Autorizado"| D["Drive"]
    D -->|"Conteúdo conferido"| K["Recibo no banco"]
    K --> H["Histórico e alertas"]
    P -->|"Falha recuperável"| R
    V -->|"Versões divergentes"| Q["Conferência interna"]
    Q --> H
    H --> U
```

## Contratos entre componentes

| Responsável | Recebe e entrega | Limite |
|---|---|---|
| Portal e fila | Pedido explícito, escritório, serviços, empresas e período. Cria tarefas e tentativas. | Explica consequências e respeita a permissão. A tela não concede autorização de envio. |
| Conectores fiscais | Tentativa vigente. Gravam originais e identificam a origem de cada documento. | Encerram a coleta após registro durável. O Drive não ocupa a vaga de coleta. |
| Armazenamento e seleção | Originais, chave fiscal quando existir, versão, caminho e qualidade. Selecionam o conjunto visível. | Preservam a prova original. Não elegem uma versão divergente em nome da PO. |
| Banco | Pedido, documento, versão, destino e intenção antes do envio. | Decide qual rota pode operar, registra tentativa, resultado e recibo. |
| Publicador | Intenções elegíveis. Confere autorização próxima da gravação, conteúdo e destino. | Só ele escreve na pasta migrada. Retoma do registro após falha, sem chamar o fisco. |
| Histórico e alertas | Estado da coleta, da entrega e da conferência. | Distingue arquivo pendente, conflito, falha e recuperação. Permite agir sem expor detalhes internos. |

## Caminho de uma entrega

1. Reutilizar `xml_tarefas`, `xml_entregas`, `xml_entrega_tarefas` e as funções de registro, autorização e confirmação. A etapa M02 deve explicitar a identidade da pasta, dos itens e da versão. Não duplicar a fila. Arquivos sem chave fiscal, como planilhas e avisos, também têm identidade e versão.
2. O registro de coleta libera a vaga do escritório. A tarefa pode permanecer em `entregando`. Confirmar cada documento após conferir o destino. Se houver interrupção entre escrita e recibo, conferir o que já existe antes de reenviar.
3. Antes de escrever, validar escritório, rota, pedido, tentativa e versão. Ao cancelar o pedido, impedir nova publicação vinculada apenas a ele. Se um documento servir a mais de um pedido, conferir os demais vínculos. Suspender o escritório é outra operação, regida por PO-78-27, 28, 30 e 32.
4. Preservar arquivos alterados pelo escritório. Para trocas e retiradas, seguir a [Spec 03, seções 5 e 6](../engineering/V1.0.0-SPEC03-DESENHO.md). Um nome de arquivo igual não prova propriedade. Usar o identificador no Drive e conferir os bytes. O prazo de retenção começa na entrega confirmada, conforme PO-78-24 e 25.

## Um único responsável por pasta

A unidade de migração é **escritório e origem**. A primeira origem é `sefaz_pb`. O legado fica disponível como referência fora do piloto. Não usar a cópia antiga como recuperação automática.

| Fase | Comportamento esperado |
|---|---|
| Observação | Inventariar arquivos e comparar com o registro e o destino, sem publicar. |
| `preparando` | Interromper novas escritas na origem. Esperar ciclo iniciado após a mudança e confirmar exclusões na cópia periódica, reativação, regravados, reconciliação de PDF e movimentação de ZIP. |
| `nova` | Somente o publicador registrado pode escrever. Exigir cobertura de M03 e transição aceita pela migração normal. |
| `pausada` | Suspender publicação, conservar arquivos e recibos, corrigir e retomar pelo mesmo caminho. |

Observação é uma atividade de diagnóstico. Em `61ade39`, a migração `20261224180000` permite passar de `preparando` para `nova` e alternar entre `nova` e `pausada`. A transição foi ensaiada em laboratório. Não desabilitar gatilhos nem ativar o piloto sem autorização e prova de cobertura.

## Fontes para mudança

Consulte os [ADRs](decisions/README.md), o [registro da PO](../engineering/PO-DECISIONS.md) e o [plano](MIGRATION-PLAN.md). A proposta técnica não altera por si só o produto contratado.
