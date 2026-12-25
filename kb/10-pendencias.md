# 10 · Pendências, divergências e decisões em aberto

Contradição entre fontes fica aqui com **as duas versões**, não é resolvida no chute. Pendência resolvida
sai daqui e vira frase afirmativa no capítulo do assunto.

---

## 0 · Urgente (13/11/2026)

### 0.1 OpenMetadata e portal parados

Em 13/11/2026 ~15h, `openmetadata_server`, `openmetadata_elasticsearch`, `openmetadata_postgresql`,
`meka-dw-portal` e `meka-dw-caddy` estavam `Exited` havia ~3 h (contenção da queda do Airbyte). Enquanto
estiverem parados, as DAGs do OM falham e o portal fica fora do ar. Subir primeiro o Postgres do OM e o ES,
depois o server; o portal pelo `docker compose up -d`. Observar a memória (VM com 20 GB, ~7 GB livres na
hora).

### 0.2 Código de produção fora do git

Rodam em produção sem estar versionados: `pipeline_transformacao.py`, `sheets_planilha_gestao.py`,
`dbt_atividades.py`, `macros/` inteira (incluindo `conversao_tipos.sql`), `dbt_project.yml`, `packages.yml`,
`fct_banco_bi_colaboradores.sql`, `manutencao/`, `handover (1).md`. E `DBT_filtro.py` (a DAG oficial
`dbt_entregas`) está **no `.gitignore`**. Os arquivos versionados que estavam modificados foram commitados
em 13/11/2026 (`152c902`, `dev-wollace`), mas `planilhas_stg.sql` já chama `conv__lista_select(...,
dividir_cem=...)`, que só existe na `macros/` não versionada: um clone limpo não compila. Um disco perdido
leva junto o pipeline.
Pelo Padrão da Casa ("uma branch encalhada produz conclusões erradas sobre o estado do projeto"), isso é a
pendência mais cara do repositório.

**Antes de versionar `dbt_project.yml`:** tirar o JWT do bot do OM das `vars` (passar para variável de
ambiente, `env_var()`) e **rotacionar** o token, que não expira.

## A · Divergências entre fontes

| # | assunto | versão 1 | versão 2 | valendo |
|---|---|---|---|---|
| A1 | Onde roda o Airbyte | `readme.md`: "instalação via Kubernetes (K3S)" | memórias: abctl/kind no container `airbyte-abctl-control-plane`; k3s do host sem apps | kind |
| A2 | Agendamento das DAGs de planilhas | `documentacao_airflow_dbt_om.md` §3.1: `0 1`, `15 1`, `30 1 * * *` | código: `schedule=None`, disparadas pelo `pipeline_transformacao` (15/10) | pipeline |
| A3 | Frequência padrão do Airbyte | `airbyte.md`: "a cada 6 horas" (Fluxo 1), 12 h (Fluxo 2) | memória de 15/10: 1 h para cronogramas e alocação; Fluxo 2 aposentado | memória |
| A4 | Schema raw | `padrao_nomenclaturas.md`: `raw_airbyte`, tabelas `fonte_entidade` | realidade: `raw_cronogramas`, `raw_planilhas`… com nome de stream | realidade; decidir se o padrão muda |
| A5 | Horário da `sheets_planilha_gestao` | memória de 14/10: 01:30 e 13:30 UTC | código: `schedule=None`, última etapa da cadeia de cronogramas (hora em hora) | código |
| A6 | Ritmo da Planilha de Gestão | `handover (1).md`: PoC a cada 5 min | DAG em produção: a cada 1 h | produção; o handover é a PoC |
| A7 | Teto de memória do kind | memória, 13/11: `docker update --memory 10g`; trecho final: "teto atual: 14g" | `docker inspect` às ~15h de 13/11: **12 GiB** | 12 GiB (medido); confirmar se foi intencional |
| A8 | Database do DW | compose: `POSTGRES_DB: mkdw_db` | dados reais em `postgres`; DAGs usam `dbname: postgres` | `postgres` |
| A9 | Treinamento do portal | ensina o Fluxo 2 (Airbyte → Sheets) | Fluxo 2 aposentado em 14/10 | atualizar o treinamento |

## B · Pendências técnicas

1. **Correção definitiva da 8585**: ligar o Airflow à rede `openmetadata-1115_meka-dw-net` e usar
   `http://openmetadata_server:8585` nas DAGs ([05](05-openmetadata.md)).
2. **Lineage de agilizatronik e cronogramas sem DAG** (script one-off de 27/05/2026); criar `om_lineage_dbt`.
3. **`ingest-dbt` não cria lineage**: motivo não diagnosticado (olhar o log do `ingestion_final_v6_clean`).
4. **Capacidade do Airbyte**: escalonar horários, reduzir frequência das não críticas, limitar paralelismo;
   expurgar jobs antigos do db-airbyte (~0,45 GB/mês; 24,5 → 30,7 GB entre 08 e 13/11/2026, o que pede
   remedição). Validar o roteiro de religar ([07](07-operacao-e-manutencao.md)).
5. **Fixar versões** no `Dockerfile` (cosmos 1.14.1, dbt-core 1.11.8, dbt-postgres 1.10.0) e só depois
   limpar o cache de build.
6. **Volume `mkadmin_db_data`**: `pg_dump` e remover; o `/home/mkadmin/docker-compose.yaml` tem senha em
   texto puro.
7. **VOE**: decidir se volta. Se não, arquivar e dropar `raw_voe` (5,6 GB) e as sobras `raw_voe.raw_voefct_*` (1,6 GB).
8. **`dbt_entregas` pausada** e **`dbt_atividades`** rodando às 03h fora do pipeline: decidir o papel
   das duas (despausar, incorporar ao pipeline ou aposentar).
9. **Colunas `FAT. PESSOAL PRD.` / `SERV.`**: renomear na origem para documentar no OM.
10. **`profiles/profiles.yaml` desatualizado** (dbt_user/dbt_pass não autentica): corrigir ou remover.
11. **`vigia_memoria_airbyte.sh`** existe mas não está no cron: documentar ou remover.
12. **Rascunhos no diretório de DAGs** (`ingesting.py`, `Run_Timestamp.py`, `Teste_Gera_Doc.py`) são
    parseados pelo Airflow: mover para fora de `dags/`.

## C · Decisões de terceiros

1. **Registro DNS `meka-dw.mekatronik.com.br → 192.168.0.157`** (DreamHost ou DNS interno): destrava o
   acesso por nome e o SSO Google do portal ([08](08-portal-meka-dw.md)).
2. **Rota 192.168.0.0/24 na tailnet**: quem administra a tailnet precisa parar de anunciar a rota a
   partir de um nó que não entrega (hoje `ServerDevops`), ou corrigir o encaminhamento ([01](01-infraestrutura-e-rede.md)).
3. **Uso de `kb-index.md` global** (Padrão da Casa, roteamento entre projetos): este servidor não tem
   `~/.claude/kb-index.md`, `kb-status.sh` nem `kb-init.sh`; decidir se o MK829 entra no índice da casa.

## D · Projeto, custo e histórico (vindas da KB da `dev-hugo`, unificadas em 11/12/2026)

1. **Qual é o número oficial de horas do MK829.** Quatro recortes, nenhum fixado:

   | valor | fonte | o que mede |
   |---|---|---|
   | 753 h | apuração de set/2026 (Flowup, ano fiscal) | janela e recorte não registrados |
   | 784,7 h | `flowup/feedback-mensal/frentes.json` → `wollace_meka_dw.base` | só o Wollace, jan–ago/2026 |
   | 812 h / 2 pessoas | `site-industrial-devops/.../DADOS-FLOWUP.md`, 03/09/2026 | portfólio por projeto, antes de fechar setembro |
   | 816,91 h / 3 pessoas | soma de `flowup/resultados-mes/*.json`, mar–set/2026 | todos, mês-calendário ([12](12-projeto-mk829-historia-e-custo.md)) |

   753 h não se explica por nenhum recorte. **Decisão do Hugo** antes de citar horas em peça externa.

2. **Reclassificar o custo do Wollace até agosto/2026 (investimento, não custo do segmento).** Magnitude
   estimada R$ 30 mil (`despesas.wollace_ate_agosto`, "mecanismo confirmado, magnitude a apurar"); por
   rateio de horas, conservadora R$ 30.507,76 e cheia R$ 39.877,42 (`wollace_meka_dw`). Só R$ 8.262,55 é
   identificável no sistema; efeito no rateio se a folha sair, R$ 7.607,00. **Bloqueio:** R$ 143.996 da
   folha do segmento (56%) estão sem colaborador atribuído, e o salário do Wollace está nesse bolo. Em
   14/09/2026 a Controladoria orientou abrir um **Agiliza para o financeiro** com o centro de custo de
   destino, quem autorizou e o print da validação (WhatsApp, cris-lira-trité-437041, 2026-09-14); nenhuma
   fonte diz se foi aberto. Skills `meka-strategy` e `flowup`.

3. **Senha do Postgres no histórico do git.** O commit de 09/04/2026 trocou o literal do `docker-compose.yaml`
   por `${PG_PASSWORD}`, mas o literal segue no histórico, e o repositório está no GitHub. Se aquela senha
   ainda vale em algum banco, **rotacionar** (com a migração para a nuvem, todas as senhas nascem novas).
   O `/home/mkadmin/docker-compose.yaml` da VM também tem senha em texto puro (B6).

4. **`playbook.html` no GitHub Pages.** O workflow publica a cada push em `main`, expondo o IP interno e os
   nomes dos sistemas da casa, e o texto lista como "próximos passos" coisas que já foram feitas. O mesmo
   arquivo está copiado como case em `~/site-industrial-devops/06-cases/mekatronik-dw/`. Decidir se segue
   publicado e, se for virar case, atualizar antes (skill `meka-brand`).

5. **A reunião de 03/02/2026 era do Meka DW?** A ata ("Reunião Datawarehouse", José Almeida mostrando uma
   infraestrutura já construída) não cita MK829 nem Meka-DW. Duas leituras: (a) houve uma fase anterior a
   março, sem apontamento no MK829; (b) era outra plataforma. Hugo confirma de memória.

6. **IP `192.168.0.168`.** O `readme.md` dá esse IP para a VM; o [01](01-infraestrutura-e-rede.md) lista
   `.89 → .156 → .157` e não cita o `.168`. Provavelmente outra fase da VM; sem fonte que decida.

7. **`CLAUDE.md` versionado x regra do Hugo.** A regra global do Hugo é manter o roteador fora do git; aqui
   ele é versionado (commit do Wollace de 13/11/2026). Tirar do índice apagaria o arquivo da pasta do Wollace
   no próximo pull. Combinar com o Wollace antes de mudar.

## E · Migração para a nuvem (desde 11/12/2026, ver [11](11-migracao-nuvem.md))

1. **Flowup direto x regra do Gateway.** O DW lê o MySQL do Flowup direto; a diretriz do Dênis
   (22/10/2026) é que só o Meka Gateway conecte direto ao Flowup. Decidir se o extrator lê pela ponte do
   Gateway (conta de serviço, `flowup:leitura`) ou se o DW vira exceção declarada.
2. **Agiliza por OData.** O Gateway já desligou o conector OData e o Agiliza quer fechar o OData. O
   extrator do Agiliza precisa de outro caminho.
3. **MMGP e VoE são módulos do Mekaverso.** Perguntado ao Mekaverso (P5 do pedido) qual o jeito certo de
   o DW ler dados de lá na nuvem.
4. **ARM ou x86 na VM do DW.** Fechada em 23/12/2026: A1 ARM, ver [11 §tauren](11-migracao-nuvem.md#a-vm-da-nuvem-tauren-23122026).
5. **Caminho do Power BI.** Sem gateway desde 24/12/2026: o serviço conecta direto na 47832 (TLS, só
   `dw_leitura`, limite por IP, ver [11 §Power BI](11-migracao-nuvem.md#power-bi-na-nuvem)). Falta
   confirmar, no primeiro refresh, que o conector de nuvem do Power BI aceita o TLS obrigatório com o
   certificado Let's Encrypt.
6. **Código de produção fora do git** ([0.2](#02-código-de-produção-fora-do-git)): sem ele no repositório,
   a VM nova não sobe o pipeline. É pré-requisito da migração.
7. **Retorno do Mekaverso.** Aguardando o `meka-dw-proxy-retorno.md` (CSR, IP de saída, respostas P1 a P7).
8. **VM fora do ar e recon de produção (23/12/2026).** O Albert perguntou ao Wollace se o DW tinha caído; o
   Wollace confirmou que nem o ssh responde. O Hugo pediu ao Rafael Rocha que, com a VM de pé, rode o
   [`recon_meka_dw.sh`](../migracao-cloud/recon/LEIAME.md); o Wollace passou o acesso a ele. O pacote é a
   base para montar a VM da nuvem e traz em `queda/` o journal do boot anterior. Causa da queda: não
   apurada; suspeita (inferência, pelo histórico de 06/11 e 13/11) de OOM do kind do Airbyte.
9. **Virada.** O clone está restaurado e validado ([11 §Validação](11-migracao-nuvem.md#validação-do-clone-23122026));
   a virada segue o [roteiro](11-migracao-nuvem.md#virada-roteiro) e depende de alguém com acesso à VM
   on-prem para os passos 1 e 4, e do item 5.
10. **Claude-byte: `fontes.yaml` vivo na tauren (24/12/2026).** Com a tela de cadastro, a fonte nova entra
    no `fontes.yaml` da tauren e não no repositório. Falta decidir se uma rotina traz o arquivo de volta ao
    git (commit automático na `dev-hugo`) ou se a tauren fica declarada como fonte de verdade da lista.
    Também a registrar: as duas fontes Mulish (`nuvem/borda/site/fontes/*.woff2`, 15 KB cada) entraram no
    repositório como binário, sem exceção registrada nas decisões do projeto.
11. Resolvido em 24/12/2026: tipos de Cybersegurança 103 a 106 criados, ver
    [11 §Governança](11-migracao-nuvem.md#governança-de-acesso-pedidos-pelo-agiliza-24122026).
    Aberto em seguida: Meka Kaizen #25 (falha de autorização do Agiliza usada para isso), convidados
    Rafael Lira, Tiago e Guilherme; acompanhar até as ferramentas MCP saírem e a regra ser fechada.
12. **MCP do DW: o que falta (24/12/2026, ver [11 §MCP](11-migracao-nuvem.md#mcp-do-meka-dw-e-governança-de-acesso-24122026)).**
    a) e b) resolvidos em 24/12/2026: conexão do Hugo às 21:03, catálogo com 38 ferramentas (21 leitura,
    17 escrita) e as escritas da gestão concedidas ao grupo "DW — gestão" (ver [11](11-migracao-nuvem.md)).
    Chamada de ponta a ponta feita em 24/12 21:10 pelo Hugo noutra sessão (`painel_ver_saude` e
    `airflow_listar_dags`, ok na auditoria do DW). c) Mônica Bezerra e Maria Vitória Lima têm papel
    no DW mas não têm conta no gateway: entram nos grupos depois do primeiro login. d) Limite de chamadas
    por minuto do sistema `dw` no gateway: só pela tela Conexões (o servidor já limita 120 por minuto por
    pessoa). e) A Vanessa decide em 28/12/2026 se a gestão continua com validação, com validador interno
    (`validador_gestao`) ou liberada: muda com `admin_configurar_validacao`, sem código. f) Modelos que
    entram por contribuição ficam no projeto dbt da tauren, não no git: `governanca.dbt_propostas` com
    `estado = 'aplicada'` e `no_git = false` é a lista do que falta trazer ao repositório. g) Os nomes da
    cybersegurança, quando o segmento crescer, entram com papel `elevado` e equipe `ciberseguranca`.
    h) `segredos/.env` da tauren tem uma linha solta (a 18, um "l") que dá "command not found" quando o
    arquivo é lido pelo shell; o compose ignora, mas convém apagar.
13. **Linhagem do Claude-Metadata (24/12/2026, ver [11 §Linhagem](11-migracao-nuvem.md#linhagem-do-dado-no-claude-metadata-24122026)).**
    a) **Duas planilhas de gestão:** a DAG `sheets_planilha_gestao` escreve na `1sUAXt551TbR2snogO8wLlWDX779fLwNcrDWke2X8uKs`;
    os dumps de Power Query de 14/09/2026 (Gestão e Capacidade) leem as abas BANCO_ENTREGAS_BI,
    BANCO_CRONOGRAMAS_BI e BANCO_ATIVIDADES_BI da `1ePwNqLT0svErR84KemxuETKD5ElOXmfgCty0GzJ3jd0` (mesmos gids
    que a planilha do Natto, então são cópias do mesmo modelo). Não se sabe qual é a de produção nem se uma
    alimenta a outra; até decidir, a ligação Planilha de Gestão → Power BI fica marcada como inferida.
    b) Consumo direto dos `mart_*` pelo Power BI (kb/06) entra como nó inferido; trocar pela lista real de
    tabelas quando houver dump novo do Power BI apontando para a tauren.
    c) sqlglot vem de `_vendor` até a imagem `meka-dw-airflow` ser reconstruída.
    d) Feito em 24/12/2026 22:42: `sistema_atualizar_ferramentas dw` rodado (38 ferramentas), e
    `catalogo_ver_linhagem` responde pelo gateway com o comportamento novo.
    e) Abas sem a lista `colunas` no `fontes.yaml` ligam cabeçalho a coluna por inferência; acrescentar a
    lista no cadastro (tela do Claude-byte) torna a ligação exata.
14. **Power BI pelo service principal: falta permissão para ler o modelo (24/12/2026, ver
    [11 §modelo semântico](11-migracao-nuvem.md#leitura-do-modelo-semântico-do-power-bi-pela-tauren-24122026)).**
    O `meka-dw-powerbi` é Leitor no MEKATRONIK e no Financeiro e autentica pelo certificado do OCI Vault,
    mas `executeQueries` (INFO.VIEW, base do hash do modelo e das medidas) pede **Build** nos datasets, e o
    `Export` do PBIX (páginas e visuais) deu 401 com Leitor. Decisão do Hugo: Build nos três datasets [APP]
    (só leitura) e, para páginas e visuais, Contribuidor no workspace ou a API de admin (scanner) com as
    opções de admin liberadas só para o grupo `sg-meka-dw-powerbi-api`.
