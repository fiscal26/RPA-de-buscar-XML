# Ativação da V1

Para quem opera o servidor, com a LotiVisse acompanhando. São duas partes: **atualizar o sistema** (uma vez) e **ligar a entrega nova** (um escritório por vez).
Nada aqui pode ser feito em produção sem homologação concluída e autorização da LotiVisse. Na homologação, faça os mesmos passos no ambiente de teste.

Os comandos `sudo` são do terminal da VPS. Os comandos SQL são do **SQL Editor** do Supabase do portal de XML.

## Parte 1. Atualizar o sistema

Reserve uma hora, longe das 4h da manhã (a VPS religa os robôs nesse horário). O portal continua no ar. Pedidos feitos durante a troca esperam na fila.

1. **Prepare a volta.** Se a V1 der errado, estas anotações são o caminho de volta. Guarde o commit e as bibliotecas de hoje:

   ```bash
   sudo mkdir -p /home/lotivisse/xml/banco
   ```

   ```bash
   sudo -u lotivisse git -C /home/lotivisse/xml/app rev-parse HEAD | sudo tee /home/lotivisse/xml/banco/commit-anterior.txt
   ```

   ```bash
   sudo -u lotivisse /home/lotivisse/xml/venv/bin/pip freeze | sudo tee /home/lotivisse/xml/banco/bibliotecas-anteriores.txt
   ```

   Na Vercel, anote qual é a publicação atual de produção e confira que a variável `NEXT_PUBLIC_SITE_URL` tem o endereço do portal. Sem ela, o link dos e-mails de senha usa o endereço que veio no pedido. No SQL Editor, `show server_version;` diz a versão do PostgreSQL. Instale o programa de cópia da **mesma** versão (no exemplo, 17):

   ```bash
   sudo apt-get install -y postgresql-common && sudo /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y && sudo apt-get install -y postgresql-client-17
   ```

   Tenha em mãos a senha do banco (Supabase › *Connect*). Trocar essa senha não afeta o portal nem o robô.
2. **Fila vazia.** Espere esta consulta dar 0: `select count(*) from public.xml_tarefas where status in ('processando', 'entregando');`
3. **Biblioteca nova.** Instale antes, para o robô novo já ligar com ela:

   ```bash
   sudo -u lotivisse /home/lotivisse/xml/venv/bin/pip install -q pypdf==7.4.2
   ```

4. **Pare o robô:**

   ```bash
   sudo systemctl stop lotivisse-robo@xml
   ```

   Se `systemctl is-active lotivisse-mei-cadastros` responder `active`, pare-o também:

   ```bash
   sudo systemctl stop lotivisse-mei-cadastros
   ```

   Dois minutos depois, confira que nenhum robô deu sinal nesse tempo: `select id, now() - ultimo_sinal as ha_quanto_tempo from public.xml_robos order by 2;`

   **Robô de XML em outro computador:** feche-o e atualize-o para a V1 ou desinstale-o. A versão antiga não pode mais ser aberta: ela pegaria pedidos, marcaria como concluídos e nada chegaria à pasta `Empresas`.
   Robô que não envia ao Drive precisa de `"so_neste_computador": true` em `pastas`, no `config.json`. Sem isso, ele espera um Drive que não existe.
5. **Último envio com a versão antiga.** Ele deixa o Drive igual ao servidor. Pare o envio automático:

   ```bash
   sudo systemctl stop lotivisse-xml-drive.timer
   ```

   Repita o comando abaixo até ele responder `inactive` ou `failed`. Se responder `activating`, um envio ainda está em andamento, e ele pode ter começado antes de o robô parar:

   ```bash
   systemctl is-active lotivisse-xml-drive.service
   ```

   Só então, e pelo menos três minutos depois da parada do robô, rode um envio novo:

   ```bash
   sudo systemctl start lotivisse-xml-drive.service
   ```

   O comando só volta quando o envio termina. Se voltar com erro, veja `tail -n 30 /home/lotivisse/xml/drive.log`, resolva e repita.
   Se este passo for pulado ou feito fora da ordem, o que o robô antigo refez por último fica com a versão velha no Drive para sempre.
6. **Banco.** Primeiro a cópia, com o robô e o envio já parados. **Sem a mensagem "Cópia guardada", não continue:** o banco ainda não mudou, então basta religar tudo como estava, como até o passo 5. O programa vem da V1, sem trocar o código em uso. Troque `COMMIT_DA_V1` pelo último commit do pull request que vai ser publicado:

   ```bash
   sudo -u lotivisse git -C /home/lotivisse/xml/app fetch -q origin && sudo -u lotivisse git -C /home/lotivisse/xml/app show COMMIT_DA_V1:servidor/banco.sh | sudo tee /home/lotivisse/xml/banco/banco.sh > /dev/null
   ```

   ```bash
   sudo bash /home/lotivisse/xml/banco/banco.sh copiar
   ```

   Anote o nome da cópia. Ela tem dados fiscais e senhas cifradas: não a tire do servidor. Depois, cole o `web/supabase/schema.sql` da V1, inteiro, no SQL Editor e clique em **Run**. Ele leva o banco à V1 a partir de qualquer versão anterior e não apaga dados. Se parar no meio (o portal pode estar usando uma tabela), rode de novo inteiro.
   Se ele se recusar porque já há escritório na entrega nova (só pode acontecer no ambiente de teste), aplique apenas as migrações que faltam, em ordem.
   Confira com `select public.xml_monitor_na_pasta() and (select count(*) = 2 from information_schema.columns where table_schema = 'public' and column_name = 'reconsulta_sem_resposta');`, que precisa dar `true`. Anote a última migração incluída, `20261231190000_reconsulta_sem_resposta.sql`.
7. **Portal.** Publique a versão da V1 na Vercel (é o merge autorizado na `main`) e espere o *deploy* terminar. As variáveis estão em `web/IMPLANTACAO.md`, seção 8.
8. **Robô.** Atualize. O comando já religa o robô:

   ```bash
   sudo lotivisse atualizar xml
   ```

   ```bash
   sudo -u lotivisse /home/lotivisse/xml/venv/bin/pip install -q -r /home/lotivisse/xml/app/servidor/requirements.txt
   ```

   ```bash
   sudo systemctl restart lotivisse-robo@xml
   ```

   Confira que o código é o da V1. O comando mostra o mesmo commit publicado no portal:

   ```bash
   sudo -u lotivisse git -C /home/lotivisse/xml/app log -1 --oneline
   ```

9. **Envio.** Instale o envio novo:

   ```bash
   sudo bash /home/lotivisse/xml/app/servidor/drive.sh
   ```

   São três perguntas. Na conta e na pasta, Enter mantém as atuais. Na terceira, sobre a raiz do Drive ser administrada pelo robô, Enter responde **não**, mesmo que antes fosse sim: responda conforme a instalação.
   Se ele disser "O primeiro envio falhou", olhe `tail -n 30 /home/lotivisse/xml/drive.log`. Se só houver "immutable file modified", é arquivo que alguém alterou no Drive: pode seguir. Qualquer outro erro, pare.
10. **Verificação de MEI.** Se ela estava ligada no passo 4, religue:

    ```bash
    sudo systemctl start lotivisse-mei-cadastros
    ```

11. **Confira.** No portal, "Robô ligado" e um pedido de uma empresa de teste até o fim. Acompanhe com `lotivisse log xml`. Nenhum escritório mudou de entrega ainda, então é normal o pedido dizer "este pedido não acompanha a chegada".

**Se um passo falhar, pare e chame a engenharia.** Com o robô parado, os pedidos esperam na fila e nada se perde. Até o passo 5, basta religar o robô e o envio antigos
(`sudo systemctl start lotivisse-robo@xml lotivisse-xml-drive.timer`). **Depois de rodar o `schema.sql` (passo 6), não religue o robô antigo**, a não ser pelo roteiro de volta, abaixo.

**Daqui em diante, o banco só recebe migração nova**, em ordem, com a última aplicada anotada. O `schema.sql` inteiro se recusa a rodar enquanto houver escritório na entrega nova. Se usar `psql`, passe `-v ON_ERROR_STOP=1`:
sem isso, ele ignora a recusa. Nunca rode sozinha uma migração antiga: ela traz de volta funções antigas.

Na primeira passada da NFS-e de cada empresa, cancelamentos antigos podem ser corrigidos de uma vez, com vários avisos no mesmo dia. É esperado.

### Voltar para a versão anterior

**Só dá para voltar antes de ligar a entrega nova no primeiro escritório** (Parte 2), e quanto antes, melhor. Depois disso, pause o escritório e chame a engenharia: a correção é para a frente.

A volta devolve o banco ao momento da cópia. **Perde-se o que foi feito no portal depois dela:** pedidos, escritórios, empresas, logins, certificados, usuários, suspensões e reativações. O programa lista o que precisa ser refeito.
Os arquivos já baixados continuam no servidor e no Drive. Antes de apagar, o programa guarda também o banco da V1. Faça a volta longe das 4h da manhã, quando a VPS religa os robôs.

**Se a V1 parou no passo 6 ou 7 da Parte 1,** o robô e o envio antigos nem foram trocados: faça os passos 1 a 4 e o 7, e pule o 5 e o 6.

1. **Avise** os escritórios para não usarem o portal.
2. **Pare tudo:**

   ```bash
   sudo systemctl stop lotivisse-robo@xml lotivisse-xml-drive.timer
   ```

   Se `systemctl is-active lotivisse-mei-cadastros` responder `active`, pare-o também:

   ```bash
   sudo systemctl stop lotivisse-mei-cadastros
   ```

   Repita até responder `inactive` ou `failed`:

   ```bash
   systemctl is-active lotivisse-xml-drive.service
   ```

   **Robô da V1 em outro computador:** feche-o. Ele não funciona com o banco antigo e precisa receber de volta a versão anterior. Dois minutos depois, confira que nenhum robô deu sinal nesse tempo:
   `select id, now() - ultimo_sinal as ha_quanto_tempo from public.xml_robos order by 2;`
3. **Portal.** Se a V1 já tinha sido publicada, volte na Vercel à publicação anotada no passo 1 da Parte 1 (*Instant Rollback*). Não faça merge na `main` enquanto durar a volta.
4. **Banco.** Use o nome da cópia:

   ```bash
   sudo bash /home/lotivisse/xml/banco/banco.sh voltar /home/lotivisse/xml/banco/NOME-DA-COPIA.copia
   ```

   Guarde tudo o que ele mostrar. Se ele responder com erro, o banco não mudou: pare e chame a engenharia.
   **Faça agora, antes de religar o robô, o que ele listar no fim,** a começar pelos escritórios a suspender de novo: a volta os deixa ativos.
5. **Código e bibliotecas.** Não use `lotivisse atualizar xml` durante a volta: ele traria a V1 de novo.

   ```bash
   sudo -u lotivisse git -C /home/lotivisse/xml/app checkout -q "$(sudo cat /home/lotivisse/xml/banco/commit-anterior.txt)"
   ```

   ```bash
   sudo -u lotivisse /home/lotivisse/xml/venv/bin/pip install -q -r /home/lotivisse/xml/banco/bibliotecas-anteriores.txt
   ```

6. **Envio.** O envio antigo manda tudo o que está no servidor. Estes comandos o impedem de enviar o que a V1 segurou, como as notas de escritório suspenso:

   ```bash
   sudo mkdir -p /etc/systemd/system/lotivisse-xml-drive.service.d
   ```

   ```bash
   printf '%s\n' '/Arquivos por empresa v2/_*/**' '.v2-*' | sudo tee /etc/lotivisse/volta-exclusoes.txt > /dev/null
   ```

   ```bash
   sudo cat /home/lotivisse/xml/arquivos/_diagnostico/drive-exclusoes.txt | sudo tee -a /etc/lotivisse/volta-exclusoes.txt
   ```

   Se este último responder "No such file or directory", o envio da V1 nunca rodou, e não há nada a acrescentar: siga.

   ```bash
   printf '[Service]\nEnvironment=RCLONE_EXCLUDE_FROM=/etc/lotivisse/volta-exclusoes.txt\n' | sudo tee /etc/systemd/system/lotivisse-xml-drive.service.d/volta.conf
   ```

   ```bash
   sudo bash /home/lotivisse/xml/app/servidor/drive.sh
   ```

   Se um escritório suspenso for reativado durante a volta, apague do `volta-exclusoes.txt` a linha com o código dele (`org_...`). Sem isso, ele não recebe.
7. **Religue o robô** e o envio, e refaça o resto da lista:

   ```bash
   sudo systemctl start lotivisse-robo@xml lotivisse-xml-drive.timer
   ```

   Se a verificação de MEI estava ligada antes, religue-a também: `sudo systemctl start lotivisse-mei-cadastros`.
8. **Avise os escritórios** do que muda enquanto durar a versão anterior:
   - Os arquivos da SEFAZ (ATF) voltam a sair em `Arquivos baixados`. Um mês que a V1 já tinha entregue fica também em `Arquivos por empresa v2`: importe só um dos dois.
   - Na NFS-e, a versão anterior não reconhece um dos tipos de cancelamento (evento `e305101`). A nota cancelada pode voltar ao lote e à receita: confira antes de apurar.
9. **Olhe o Monitor Fiscal no dia seguinte.** O banco voltou a um ponto da fila da SEFAZ que o robô já tinha passado. Se o registro (`lotivisse log xml`) repetir "NSU local X, NSU da SEFAZ Y" para uma empresa, sem avançar, chame a engenharia.
   As notas desse intervalo já estão no servidor, mas não aparecem no portal.

**Para subir à V1 de novo,** repita a Parte 1 inteira, com uma cópia nova e três diferenças. Não as antecipe: até o robô antigo parar, elas fariam a V1 rodar no banco antigo, ou o envio antigo mandar o que está bloqueado.

- **No passo 7,** publique a versão corrigida. Se a volta não foi por defeito da V1, basta desfazer o *rollback* na Vercel. Enquanto o *rollback* estiver valendo, os próximos merges não vão ao ar sozinhos: confira na Vercel qual publicação está em produção.
- **Logo antes do passo 8,** volte o código ao ramo principal:

  ```bash
  sudo -u lotivisse git -C /home/lotivisse/xml/app checkout -q main
  ```

- **Logo antes do passo 9,** tire o bloqueio do envio. Com ele, a V1 deixaria de enviar arquivo sem avisar:

  ```bash
  sudo rm -f /etc/systemd/system/lotivisse-xml-drive.service.d/volta.conf && sudo systemctl daemon-reload
  ```

O monitor de NFC-e começa do zero e pode gastar de novo consultas pagas já feitas.

**Se a volta foi engano,** a engenharia pode devolver também o banco da V1, com a cópia `antes-da-volta-...` e o mesmo programa.

## Parte 2. Ligar a entrega nova em um escritório

Antes de liberar a V1, todos precisam estar ligados: `select * from public.xml_rotas_faltando();` tem de vir vazio. Cada linha é um escritório ativo e uma entrega que falta:

| Entrega | O que leva |
|---|---|
| `sefaz_pb` | ATF. É sempre a primeira: as outras dependem dela |
| `nfse_nacional` | NFS-e |
| `nfe_recebidas`, `nfe_emitidas`, `nfce_monitor` | Monitores |

**Comece por um escritório de teste.** Depois, um escritório por vez e uma entrega por vez.

**Avise o escritório antes.** Os arquivos passam a chegar na pasta `Empresas`, e a Domínio deve apontar só para ela. O que já foi entregue continua na pasta antiga. O mês da troca fica nas duas, e a pasta antiga não deve mais ser importada.

O programa abaixo confere tudo e diz o próximo passo. Ele só lê: quem liga é você, com o comando SQL que ele mostra. Troque `ESCRITORIO` pelo `org_id` da consulta acima e `sefaz_pb` pela entrega:

```bash
sudo -u lotivisse /home/lotivisse/xml/venv/bin/python /home/lotivisse/xml/app/robo/conferir_rota.py ESCRITORIO sefaz_pb
```

1. **Rode o programa.** Se ele disser "Pode começar", rode o SQL mostrado (põe em `preparando`). A partir daí, o envio automático deixa a pasta de lado e os pedidos novos esperam.
2. **Confirme as pastas.** No portal, em **Empresas › Pastas no Drive**, confirme o código e o apelido de cada empresa como estão na Domínio, inclusive das que só estão no Monitor Fiscal.
   Na NFS-e, se um CNPJ tem mais de uma inscrição, preencha também a coluna **ID** da planilha. Empresa sem confirmação não recebe até alguém confirmar. Nada se perde.
3. **Espere 15 minutos e rode o programa de novo.**
   - **"PODE LIGAR":** rode o SQL mostrado, logo em seguida.
   - **"Falta":** faça o que ele diz e confira de novo.
   - **"Atenção":** não impede. Anote: são documentos que você pode precisar pedir depois.
   - **Desistiu:** use o comando que ele mostra. Na NFS-e, apague à mão o `Aviso do Sistema - NFS-e.txt` que tiver ido para a pasta antiga.
4. **Confira na pasta.** Nos monitores, resolva em **Pastas no Drive** as notas que não entraram. No ATF e na NFS-e, peça uma competência e veja o mês chegar em `Empresas`.

**Não tem volta.** Depois de `nova`, só dá para pausar. O robô também não pode voltar a uma versão anterior à V1: ele não conhece a entrega nova e para o envio de **todos** os escritórios.

**Pausar.** O comando abaixo pausa a entrega do ATF e, com ela, todas as entregas novas daquele escritório. Os outros não mudam. Para retomar, rode o programa: ele mostra o comando.

```sql
update public.organizacoes set drive_rotas = drive_rotas || '{"sefaz_pb": "pausada"}'
 where id = 'ESCRITORIO' and drive_rotas->>'sefaz_pb' = 'nova' returning nome, drive_rotas;
```

**Não apague linhas** de `xml_publicacoes`, `xml_entregas` nem `xml_monitor_buscas`. Elas dizem o que já está na pasta e até onde a numeração foi consultada.
