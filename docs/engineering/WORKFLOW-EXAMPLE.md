# GitHub Actions · proposta de ativação

Este exemplo fica fora de `.github/workflows/` até a revisão de ativação. O exemplo abaixo é um primeiro trabalho de validação documental, para ativar em PR próprio após revisar as permissões do repositório. Os demais trabalhos estão no [plano de automação](GITHUB.md).

```yaml
name: Documentação da V1.1
on:
  pull_request:
    paths:
      - 'docs/**'
      - '*.md'
      - '.github/**/*.md'
permissions:
  contents: read
jobs:
  continuidade:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          persist-credentials: false
      - name: Conferir entradas e etapas
        shell: bash
        run: |
          set -euo pipefail
          for file in CLAUDE.md AGENTS.md STATE.md docs/engineering/PO-DECISIONS.md docs/architecture/MIGRATION-PLAN.md
          do
            test -s "$file"
          done
          for n in 1 2 3 4 5 6 7 8 9
          do
            grep -Fq "| M0$n " docs/architecture/MIGRATION-PLAN.md
          done
```

Antes da ativação, revisar a versão da ação, fixar a revisão de confiança e ampliar a verificação a links internos. A validação documental não substitui a [estratégia funcional](TEST-STRATEGY.md).
