# Codex · LotiVisse XML

Comece por [STATE.md](STATE.md), pelas [frentes de trabalho](WORKSTREAMS.md) e pela [rotina compartilhada](docs/engineering/ENGINEERING-GUIDELINES.md). Confira alterações remotas e comentários antes de editar. Compare o comportamento com as decisões da PO e o [contrato da arquitetura](docs/architecture/ARCHITECTURE-V1.1.md).

O Codex mantém os contratos, registra as contraprovas e revisa a integração. Pode implementar um recorte delimitado no plano, com revisão independente. Se surgir uma dúvida funcional, registre no Git para a sessão que tiver acesso direto à PO. Não atribua à PO uma conclusão técnica ou uma preferência do revisor.

Antes de corrigir, identifique o efeito no escritório, a evidência e o limite da solução atual. Preserve o publicador único. Execute a [validação proporcional ao risco](docs/engineering/TEST-STRATEGY.md) e entregue uma revisão consolidada. Não presuma que outra sessão assumiu o item. Registre o que foi simulado e o que ainda depende de homologação.

## Integração da V1.1

Enquanto o código de referência estiver no PR #78, use uma branch curta por entrega a partir da ponta da branch de integração indicada em STATE. Abra o PR contra essa mesma base para isolar a revisão. Não use o PR #80 para reaplicar o que já entrou no #78. Confira main e a ancestralidade da base antes de começar. Se houver divergência funcional, combine a integração com o responsável antes de misturar históricos. Não force atualizações nem descarte alterações locais. Merge, tag, implantação e uso de dados reais exigem autorização específica.

## Fluxo geral fora desta migração

- Use `main` como referência das últimas atualizações do projeto. Antes de cada rodada, leia a versão atual de `main` e confira as mudanças desde a base da branch de trabalho.
- Use a branch geral `codex/trabalho` para as alterações do Codex. Se ela não existir, crie-a a partir da `main` atual.
- Incorpore as atualizações de `main` na branch de trabalho antes de novas alterações. Preserve mudanças pendentes; não sobrescreva nem redefina a branch à força.
- Faça alterações e validações na branch de trabalho e abra ou atualize um pull request para `main`.
- Só faça o merge após aprovação explícita do usuário para as alterações apresentadas. Não habilite merge automático.
- Ao entregar, informe o pull request, os testes realizados e o endereço do preview da Vercel quando disponível. Diferencie o preview da publicação em produção.
