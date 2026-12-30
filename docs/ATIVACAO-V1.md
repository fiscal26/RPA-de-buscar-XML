# Ativação da V1

Para quem opera o servidor, com a LotiVisse acompanhando. São duas partes: **atualizar o sistema** (uma vez) e **ligar a entrega nova** (um escritório por vez).
Nada aqui pode ser feito em produção sem homologação concluída e autorização da LotiVisse. Na homologação, faça os mesmos passos no ambiente de teste.

Os comandos `sudo` são do terminal da VPS. Os comandos SQL são do **SQL Editor** do Supabase do portal de XML.

## Parte 1. Atualizar o sistema

Reserve uma hora, longe das 4h da manhã (a VPS religa os robôs nesse horário). O portal continua no ar. Pedidos feitos durante a troca esperam na fila.

1. **Cópia do banco.** Em Supabase, *Database › Backups*, confirme que há uma cópia de hoje ou faça uma. A volta para a versão anterior ainda não foi ensaiada: sem cópia, não comece.
2. **Fila vazia.** Espere não haver pedido em coleta: `select count(*) from public.xml_tarefas where status = 'processando';` precisa dar 0.
3. **Pare o robô:**

   ```bash
   sudo systemctl stop lotivisse-robo@xml
   ```

   Se `systemctl is-active lotivisse-mei-cadastros` responder `active`, pare-o do mesmo jeito (`sudo systemctl stop lotivisse-mei-cadastros`) e religue no passo 10.
   Se houver robô de XML em outro computador, feche-o também. Dois minutos depois, confira que nenhum deu sinal depois da parada: `select id, ultimo_sinal from public.xml_robos order by 2 desc;`
4. **Último envio com a versão antiga.** Espere três minutos desde a parada e rode o envio que já está instalado. Ele deixa o Drive igual ao servidor. Se pular este passo, o que o robô antigo refez por último fica com a versão velha no Drive para sempre.

   ```bash
   sudo systemctl start lotivisse-xml-drive.service
   ```

   O comando só volta quando o envio termina. Se voltar com erro, veja `tail -n 30 /home/lotivisse/xml/drive.log`, resolva e repita.
5. **Pare o envio automático** e confira que ele parou (a resposta precisa ser `inactive`):

   ```bash
   sudo systemctl stop lotivisse-xml-drive.timer
   ```

   ```bash
   systemctl is-active lotivisse-xml-drive.service
   ```

6. **Banco.** Cole o `web/supabase/schema.sql` da V1, inteiro, no SQL Editor e clique em **Run**. Ele leva o banco à V1 a partir de qualquer versão anterior e não apaga dados. Se parar no meio (o portal pode estar usando uma tabela), rode de novo inteiro.
   Confira com `select public.xml_monitor_na_pasta();`, que precisa dar `true`. Anote a última migração incluída, `20261231180000_monitores_busca.sql`.
7. **Portal.** Publique a versão da V1 na Vercel (é o merge autorizado na `main`) e espere o *deploy* terminar. As variáveis estão em `web/IMPLANTACAO.md`, seção 8.
8. **Robô.** Atualize, pare de novo (o comando religa o robô antes das bibliotecas) e instale as bibliotecas, que incluem uma nova, `pypdf`:

   ```bash
   sudo lotivisse atualizar xml
   ```

   ```bash
   sudo systemctl stop lotivisse-robo@xml
   ```

   ```bash
   sudo -u lotivisse /home/lotivisse/xml/venv/bin/pip install -q -r /home/lotivisse/xml/app/servidor/requirements.txt
   ```

   Confira que o código é o da V1: `sudo -u lotivisse git -C /home/lotivisse/xml/app log -1 --oneline` mostra o mesmo commit publicado no portal.
9. **Envio.** Instale o envio novo. Ele pergunta a conta e a pasta: Enter mantém as atuais.

   ```bash
   sudo bash /home/lotivisse/xml/app/servidor/drive.sh
   ```

10. **Ligue o robô** e acompanhe com `lotivisse log xml`:

    ```bash
    sudo systemctl start lotivisse-robo@xml
    ```

11. **Confira.** No portal, "Robô ligado" e um pedido de uma empresa de teste até o fim. Nenhum escritório mudou de entrega ainda.

**Daqui em diante, o banco só recebe migração nova**, em ordem, com a última aplicada anotada. O `schema.sql` inteiro se recusa a rodar enquanto houver escritório na entrega nova. Se usar `psql`, passe `-v ON_ERROR_STOP=1`:
sem isso, ele ignora a recusa. Nunca rode sozinha uma migração antiga: ela traz de volta funções antigas.

Na primeira passada da NFS-e de cada empresa, cancelamentos antigos podem ser corrigidos de uma vez, com vários avisos no mesmo dia. É esperado.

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
2. **Confirme as pastas.** No portal, em **Empresas › Pastas no Drive**, confirme o código e o apelido de cada empresa como estão na Domínio. Empresa sem confirmação não recebe até alguém confirmar. Nada se perde.
3. **Espere 15 minutos e rode o programa de novo.**
   - **"PODE LIGAR":** rode o SQL mostrado, logo em seguida.
   - **"Falta":** faça o que ele diz e confira de novo.
   - **"Atenção":** não impede. Anote: são documentos que você pode precisar pedir depois.
4. **Confira na pasta.** Nos monitores, resolva em **Pastas no Drive** as notas que não entraram. No ATF e na NFS-e, peça uma competência e veja o mês chegar em `Empresas`.

**Não tem volta.** Depois de `nova`, só dá para pausar. O robô também não pode voltar a uma versão anterior à V1: ele não conhece a entrega nova e para o envio de **todos** os escritórios.

Pausar um escritório (nele, a do ATF para todas). Para retomar, rode o programa: ele mostra o comando.

```sql
update public.organizacoes set drive_rotas = drive_rotas || '{"sefaz_pb": "pausada"}'
 where id = 'ESCRITORIO' and drive_rotas->>'sefaz_pb' = 'nova' returning nome, drive_rotas;
```

**Não apague linhas** de `xml_publicacoes`, `xml_entregas` nem `xml_monitor_buscas`. Elas dizem o que já está na pasta e até onde a numeração foi consultada.
