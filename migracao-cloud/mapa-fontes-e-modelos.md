# Mapa de fontes e modelos: insumo para o claudebyte e o claude-metadata

> Análise somente leitura do repositório em 23/12/2026 (branch `dev-hugo`). Nada foi executado no servidor.
> Citações no formato `arquivo:linha`. `kb/NN` é `kb/NN-*.md`. DAGs e modelos ficam em
> `Backup_Airflow/dags/` e `Backup_Airflow/dags/dbt/meka-dw/models/` (abreviados abaixo como `dags/` e `models/`).
> **Inferência** marca o que foi deduzido do código e não está escrito em lugar nenhum; **gap** vai para a seção 5.
> Segredos que existem nos arquivos (JWT do bot do OM, senhas de compose) não são reproduzidos aqui.

## 0. Resumo executivo (o que o claudebyte tem de respeitar)

1. **O dbt é o contrato.** Nenhum modelo lista colunas das tabelas raw de planilha: tudo é descoberto por
   `information_schema` e `dbt_utils.union_relations` (`models/cronogramas_stg/atividades_stg.sql:35,54-69`,
   `models/planilhas_stg/planilhas_stg.sql:47-63`). Por isso o que importa na raw é: **nome do schema, nome da tabela
   (com caixa), nome da coluna (com caixa), tipo da coluna e ordem das colunas**. A ordem importa porque
   `ORDER BY MIN(ordinal_position)` define a ordem do stg/int/mart (`atividades_stg.sql:60`) e o consumidor Power BI
   "Alocação Individual" lê por posição (`models/planilhas_stg/fct_banco_bi.sql:184-186`).
2. **Os tipos dirigem ramos do dbt.** `flowup_mart`, `mmgp_mart` e `planilhas_mart` decidem o tratamento pelo
   `data_type` da coluna raw (texto vira `''`, número vira `0`, timestamp/date vira **text**, resto passa)
   (`flowup_mart.sql:49-60`, `mmgp_mart.sql:61-80`, `planilhas_mart.sql:52-60`). Tipo errado na raw muda o tipo do mart
   e quebra o Power BI.
3. **Tudo que cair em certos schemas é copiado sem filtro.** `planilhas_raw` copia **toda** tabela base de `public`
   (`planilhas_raw.sql:22-29,35-44`); `flowup_mart` e `mmgp_mart` copiam toda tabela de `raw_flowup`/`raw_mmgp`
   (`flowup_mart.sql:19-26`). Tabela de controle do claudebyte (estado, log) **não pode morar em `public`, `raw_flowup`,
   `raw_mmgp`, `raw_planilhas`**; usar schema próprio (por exemplo `claudebyte`) que nenhum modelo toque.
4. **Hoje cada MK, pessoa e tabela é uma conexão**; o claudebyte troca isso por uma tabela de configuração
   (`kb/11:55-57`). A lista de ~163 + ~85 planilhas e as abas só existem no estado do Airbyte (gap 1).
5. **Os marts são destruídos e recriados toda hora** (`DROP TABLE ... CASCADE` + `CREATE TABLE AS`:
   `planilhas_mart.sql:63-67`, `flowup_mart.sql:65-69`; os de cronogramas/agilizatronik são `materialized='table'`).
   **`COMMENT ON` feito uma vez some no run seguinte.** A task do claude-metadata tem de rodar **depois** de cada
   passagem do dbt e reaplicar tudo (seção 3.6).
6. **O repositório não compila sozinho.** Faltam no git `macros/` (incluindo `conversao_tipos.sql`),
   `dbt_project.yml`, `packages.yml`, `pipeline_transformacao.py`, `sheets_planilha_gestao.py` (seção 2.4).

---

## 1. Fontes raw consumidas

### 1.1 Como o Airbyte nomeava e tipava as coisas

| item | regra observada | evidência |
|---|---|---|
| Schema de destino | cronogramas: namespace = destino → `raw_cronogramas`; alocação e demais planilhas: `public`; flowup: `raw_flowup`; agilizatronik: `raw_agilizatronik`; mmgp: `raw_mmgp` | `kb/02:123`, `kb/00:14-19`, `models/schema.yml:23-62` |
| Nome da tabela de planilha | `<prefixo da conexão>` + nome do stream com cada caractere não alfanumérico trocado por `_` (sem colapsar): stream `00 - ATIVIDADES` + prefixo `mk829_` = `mk829_00___ATIVIDADES`; stream `BANCO_BI` + prefixo `wollace_dantas_` = `wollace_dantas_BANCO_BI`. **Caixa preservada** (`ATIVIDADES` maiúsculo, `mk829` minúsculo) | `kb/02:124-129,143-150` |
| Prefixo de cronograma | **`mkXXX_` minúsculo, com o `_`.** `MK921_` derrubou o stg inteiro em 26-28/10/2026 | `kb/02:131-136`; `atividades_stg.sql:16-17` monta `lower(...) ~ '_00___ATIVIDADES'` |
| Nome de coluna de planilha | derivado do cabeçalho da linha 1: transliteração de acentos (`Ç`→`C`, `Í`→`I`, `º`→`o`), **cada** caractere não `[A-Za-z0-9]` vira `_` (sem colapsar, sem aparar), caixa preservada. **Inferência**, confirmada pelos exemplos abaixo | exemplos: `Nº EAP`→`No_EAP`; `% CONCLUÍDA`→`__CONCLUIDA`; `Valor entregue (Cliente)`→`Valor_entregue__Cliente_`; `FAT. PESSOAL PRD.`→`FAT__PESSOAL_PRD_`; `" % Faturado "`→`___Faturado_`; `E.A.P. ENTREGA`→`E_A_P__ENTREGA` (`om_docs_cronogramas_mart.py:54-115`, `om_docs_planilhas_mart.py:81-167`, `entregas_int.sql:12-18`) |
| Tipo das colunas de planilha | **varchar/text em tudo**; os modelos convertem depois (`varchar -> numeric/date`) | `atividades_stg.sql:45-46`, `documentacao_airflow_dbt_om.md:51-54`, `planilhas_stg.sql:40-44` |
| Valor da célula | o texto **como exibido** na planilha: `R$ 1.234,56`, `50%`, `DD/MM/AAAA`, `DD/MM/AA`; célula sem formato de data vem como **número de série** de 5 dígitos (`46310`) | `kb/04:50-60`, `kb/06:208-219`, `fct_banco_bi.sql:95`, `planilhas_stg.sql:13-15`. Equivale a `valueRenderOption=FORMATTED_VALUE` (**inferência**, gap 5) |
| Colunas técnicas | `_airbyte_raw_id`, `_airbyte_extracted_at`, `_airbyte_meta`, `_airbyte_generation_id` (as quatro estão em `AIRBYTE_COLS`, `om_docs_planilhas_mart.py:43`) | ver 1.2 |
| Tabelas temporárias | durante o sync existem `<schema><stream><md5 de 32 hex>` no mesmo schema (`public<stream><hash>`, `raw_cronogramasmkXXX_...<hash>`, `raw_voe.raw_voefct_*`). `planilhas_raw` as exclui pelo regex `^public.*[0-9a-f]{32}$` | `planilhas_raw.sql:19-29`, `kb/02:138`, `kb/07:26` |
| Overwrite | `full_refresh/overwrite` em 612 de 632 streams (08/10/2026); os outros 20 não estão identificados no repositório (gap 9) | `kb/02:114` |
| Mudança de schema | `nonBreakingChanges = propagate_columns` (algumas conexões de out/2026 vieram com `ignore`) | `kb/02:127` |

### 1.2 Colunas técnicas do Airbyte de que o dbt depende

| coluna | tipo esperado | quem usa | evidência |
|---|---|---|---|
| `_airbyte_raw_id` | varchar (uuid) | passa intacta no stg/mart; selecionada nominalmente em agilizatronik | `agilizatronik_stg.sql:12`, `agilizatronik_mart.sql:12` |
| `_airbyte_extracted_at` | timestamp com fuso (inferência) | idem | `agilizatronik_stg.sql:13` |
| `_airbyte_meta` | **jsonb** (usa `->>` e `?`) com chave `sync_id` (bigint) e `changes` | `mapear_sincronizacoes_banco_bi` lê `_airbyte_meta ->> 'sync_id'` e `_airbyte_meta ? 'sync_id'`; `agilizatronik_stg.sql:14` | `dags/dbt_planilhas_raw.py:78-82`, `kb/02:149-150` |
| `_airbyte_generation_id` | inteiro (usa `COALESCE(...,0)`) | agilizatronik mart; em cronogramas/planilhas só passa adiante | `agilizatronik_mart.sql:15` |

Regras de passagem: nos modelos dinâmicos, toda coluna que começa com `_airbyte` é copiada intacta e as demais passam pela
`conv__lista_select` (`atividades_stg.sql:63-68`, `planilhas_stg.sql:58-72`). Se uma tabela raw **não** tiver alguma dessas
colunas, o stg e o mart simplesmente não a terão (o `union_relations` preenche NULL onde faltar em outra planilha).
Nada exige as quatro nas planilhas, mas o OM documenta o conjunto e o Power BI pode ler (gap 7).

### 1.3 Planilhas de cronograma (`raw_cronogramas`)

| item | detalhe |
|---|---|
| Tabelas | `raw_cronogramas.mk{NNN}_00___ATIVIDADES`, `..._00___BANCO`, `..._00___ENTREGAS` para cada código `mkNNN` (`kb/02:129`). Abas de origem: `00 - ATIVIDADES`, `00 - BANCO`, `00 - ENTREGAS` (`kb/00:14`, `kb/02:125`). Aba extra `00 - A GASTAR` apareceu em MK921/MK926 e **não** é lida por nenhum modelo (`kb/02:134`) |
| Quantidade | ~163 conexões (84 desativadas por projeto 100% concluído, 61+18 ativas) (`kb/02:102`). Tabelas das desativadas **continuam existindo e alimentando o mart**: precisam sobreviver ao corte (restaurar do dump) |
| Quem lê | `atividades_stg`, `banco_stg`, `entregas_stg` (`models/cronogramas_stg/*.sql`), via var `cronogramas` (lista `mkXXX`, XCom de `buscar_cronogramas`, `dags/dbt_cronogramas_stg.py:30-45,86`) e var `raw_schema=raw_cronogramas` (`:84`). Detecção: `pg_tables` com `ILIKE 'mk%_00___BANCO'` etc. (`:36-41`; `_` do LIKE é curinga, então o padrão casa frouxo) |
| Resolução da tabela | `adapter.get_relation(schema=raw_schema, identifier=lower(split('_')[0]) ~ '_00___ATIVIDADES')` (`atividades_stg.sql:16-24`); tabela inexistente é ignorada em silêncio (`:26-28`) |
| Código do cronograma | `codigo_cronograma = lower(substring(tabela_origem from '(?i)mk[0-9]+'))` (`atividades_stg.sql:80`): o `mkNNN` tem de estar no identificador da tabela |
| Colunas usadas | **todas** (union por nome); as conhecidas por catálogo estão no Apêndice A |
| Tipos | todas varchar; conversão por `conv__lista_select` (macro fora do git); `entregas_stg` força numérico em `FAT__PRODUTO` e `FAT__PESSOAL_PRD_` porque só trazem o placeholder `R$ -` (`entregas_stg.sql:71-78`); `Valor_entregue__Cliente_` vira numeric a partir de `R$ 1.234,56` (`kb/04:34`) |
| Colunas alternadas (cabeçalhos com e sem espaço) | `entregas_int` faz `COALESCE` dos pares `_COMISSAO_`/`COMISSAO`, `_FAT__PRODUTO_`/`FAT__PRODUTO`, `_FAT__SERVICO_`/`FAT__SERVICO`, `FAT__PESSOAL_PRD_`/`_FAT__PESSOAL_PRD__`, `FAT__PESSOAL_SERV_`/`_FAT__PESSOAL_SERV__` e renomeia para `COMISSAO`, `FAT. PRODUTO`, `FAT. SERVICO`, `FAT. PESSOAL PRD.`, `FAT. PESSOAL SERV.` (`entregas_int.sql:12-18,46-48`). **O claudebyte tem de reproduzir os dois nomes de coluna crus**, conforme o cabeçalho de cada planilha, não normalizar |
| Colunas lidas pelo dbt nominalmente fora do union | `CENTRO_DE_CUSTO`, `ENTREGA`, `DATA_DE_CONCLUSAO` de `mart_cronogramas.fct_entregas` (lidas por `fct_banco_bi`, `fct_banco_bi.sql:168-178`) e, no Power BI, `MK` de `fct_banco` (`kb/06:196-201`) |
| Destino | `stg_cronogramas.fct_{atividades,banco,entregas}` → `int_cronogramas.*` → `mart_cronogramas.*` (aliases em `config(...)` de cada modelo; schema com `_` prefixo para ser literal, ver 2.3) |

### 1.4 Planilhas de alocação e cadastros (`public` → `raw_planilhas`)

| tabela em `public` | origem | quem lê | observações |
|---|---|---|---|
| `<pessoa>_BANCO_BI` (68 em 19/09, 82 a 85 conexões em out) | planilha de alocação de cada colaborador, aba `BANCO_BI`, conexão `google_sheets_<pessoa> → Postgres_mkdw` (ou `Postgres_Alocacao`, `kb/02:101,145`) com prefixo `<pessoa>_` | `planilhas_raw` (cópia 1:1); `planilhas_stg` **ignora** (`LIKE '%\_BANCO\_BI'`, `planilhas_stg.sql:33`); `fct_banco_bi` une (`fct_banco_bi.sql:32-50`) | slug = `lower(substring(tabela_origem from '(?i)([A-Za-z0-9_]+)_BANCO_BI'))` (`:117`), `nome_sobrenome` ASCII minúsculo; os tokens do slug são comparados com o texto da entrega (`:131-136,214-224`). Exemplos: `wollace_dantas`, `hugo_leite`, `geraldo_vinicius`, `vanessa_barbalho` |
| `BANCO_BI` (sem prefixo) | modelo antigo, parou em 16/09 18:05 | `planilhas_raw`/`planilhas_stg`/`planilhas_mart` copiam; OM documenta; `mapear_sincronizacoes_banco_bi` lê `raw_planilhas."BANCO_BI"` | tabela **estagnada**; decidir se congela (gap 11) |
| `BANCO_COLABORADORES` | cadastro; colunas `EQUIPE, No_A1, __CUSTO, EMPRESA, NOME_B1, STATUS_, FORNECEDOR, NOME_FLOWUP, NOME_ABREVIADO` | cópia; `__CUSTO` é percentual convertido para fração (`planilhas_stg.sql:15`); `queries/dataset_apontamentos_diario.sql:58-65` lê `EMPRESA`, `EQUIPE`, `NOME_FLOWUP`; aba `BANCO_COLABORADORES_BI` da Planilha de Gestão (`kb/06:234`) | planilha de origem não identificada (gap 1) |
| `CADASTRO_CC` | cadastro de centros de custo (21 colunas, Apêndice A) | cópia | idem |
| `COMPOSICAO_PROJETOS` ("PA - Composição Projetos", stream `COMPOSIÇÃO PROJETOS`, conexão `google_sheets_pa`, id `a88c9ef9-a33d-4b00-898c-3ea5890e09c1`) | ~180 colunas | cópia; colunas de data `Data_de_Emissao_do_Pedido`, `Data_de_Fechamento_Comercial`, `Data_de_Inicio` ficam `date`; valores `Valor_Pedido_Servicos`, `Valor_Pedido_Produto`, `Valor_Materiais_Prev_` numéricos | `kb/02:156-157` diz destino `raw_planilhas.COMPOSICAO_PROJETOS`, mas o modelo copia de `public`; confirmar onde a tabela nasce (gap 11) |
| `HH_COMPOSICOES` | 6 colunas: `CARGO, QUANT_HH, VALOR_HH, COMISSAO, Valor_HH_Prev_, CONCAT_CC___Composicao` | cópia | planilha de origem não identificada |

Cadeia dbt: `public` → `raw_planilhas` (`planilhas_raw.sql`, DROP/CREATE AS SELECT *) → `stg_planilhas` (`planilhas_stg.sql`, tipagem;
mais `fct_banco_bi`) → `mart_planilhas` (`planilhas_mart.sql`, nulos). Colunas lidas nominalmente de `raw_planilhas`/`stg_planilhas`:
em `fct_banco_bi`: a primeira coluna cujo nome contém `entrega` (hoje `_Entrega_`), a coluna `DATA`, `___Faturado_`
(`fct_banco_bi.sql:96,99-104`); em `planilhas_stg`: `BANCO_COLABORADORES.__CUSTO`.
Colunas esperadas em `<pessoa>_BANCO_BI` (do catálogo do OM): `DATA, _Entrega_, _Proposta_, _Comissao_, ___Faturado_, _Fat__Produto_,
_Fat__Servico_, _Valor_de_Venda_, _Comissao_Venda_, _Comissao_Gestao_, _Fat__Pessoal_Prd__, _Fat__Pessoal_Serv__,
_Fat__Pessoal_Gestao_, _Comissao_Assistencia_, _Faturamento_Assistencia_, _Alocacao__Centro_de_Custo__,
_Faturamento__Centro_de_Custo__` (17, `om_docs_planilhas_mart.py:105-123`).
Também alimentam `mart_cronogramas.fct_entregas` (join por `CENTRO_DE_CUSTO` + `ENTREGA`, `fct_banco_bi.sql:166-179,225-227`).

### 1.5 Flowup (MariaDB/MySQL → `raw_flowup`)

- Fonte: MySQL apontado como MariaDB (`readme.md:38-41`); destino `Postgres_flowup`; cron Quartz `0 0 0/2 * * ?` America/Sao_Paulo, a cada 2 h (`kb/02:104`).
- **Nomes das tabelas:** `raw_flowup.fct_<tabela_mysql_em_minúsculo>`: o catálogo do OM só faz sentido com o prefixo `fct_` já na raw, porque `flowup_mart` copia com o mesmo nome e `om_lineage_flowup_mmgp` casa `raw_flowup.T` com `mart_flowup.T` (`om_lineage_flowup_mmgp.py:35-38,104-115`). As 14 tabelas documentadas (13 "consumidas no Power BI" mais `fct_servicesales`, ver 3.3):
  `fct_reportagem, fct_membro, fct_cashflowitems, fct_costcenters, fct_suppliers, fct_abono, fct_tagtasks, fct_boards, fct_status, fct_tags, fct_productsales, fct_productsaleitems, fct_products, fct_servicesales`.
  Colunas conhecidas por tabela: Apêndice A. Nomes de coluna **idênticos aos do MySQL** (PascalCase com `_Id`: `Membro_Id`, `CostCenterId`, `Timestamp`...).
- **Tipos** vêm do MariaDB e importam (`flowup_mart.sql:49-60`): varchar/text → `COALESCE(...,'')`; inteiros/decimais → `COALESCE(...,0)`; `timestamp*`/`date` → `COALESCE("col"::text,'0000-00-00 00:00:00.000')` (a coluna do mart vira **text** e o formato textual depende do tipo raw e do fuso da sessão); `boolean`, `time`, json etc. passam sem mudança. Logo `tinyint(1)`→boolean, `decimal`→numeric, `datetime`→timestamp precisam sair iguais ao que o Airbyte gravava (gap 2).
- A raw pode ter **mais tabelas** que as 14 documentadas: `flowup_mart` copia todas (`:19-26`), e o legado `queries/dataset_apontamentos_diario.sql` (banco `192.168.0.156`, schema `public`) usa `reportagem`, `membro`, `projeto`, `cargo`, `carga_horaria`, `feriado` (`:33-35,85-88,122-132`) e `BANCO_COLABORADORES`. Esses seis nomes existem no MySQL do Flowup sem prefixo; se há `fct_projeto`, `fct_cargo`, `fct_carga_horaria`, `fct_feriado` na raw atual é gap 3. A query hoje aponta para um banco antigo, não para o DW.
- Sync: 20 dos 632 streams do Airbyte **não** são full refresh; os candidatos naturais são tabelas Flowup grandes com coluna `Timestamp` (`fct_reportagem`, `fct_cashflowitems`...). **Inferência**; gap 9. Há registro de FlowUp sem dados desde 25/10 por jobs travados (`kb/02:181`).

### 1.6 Agilizatronik (OData → `raw_agilizatronik`)

- Fonte: OData do Agilizatronik (app Mendix da casa), construído no **Connector Builder** do Airbyte (`readme.md:57-62`, `kb/00:18`); destino `Postgres_agilizatronik`; cron a cada 6 h (`kb/02:105`).
- **Única tabela raw declarada:** `raw_agilizatronik.fct_Meka_OData_Agilizatronik` (`models/schema.yml:30`; `agilizatronik_stg.sql:66` `source('raw_agilizatronik','fct_Meka_OData_Agilizatronik')`). Caixa mista **preservada**.
- Colunas lidas (17 + 4 técnicas, `agilizatronik_stg.sql:12-64`) e tipos que o SQL exige:

| coluna | tipo que o dbt assume | tratamento |
|---|---|---|
| `ID_` | inteiro/numérico | `COALESCE(...,0)` no mart (`agilizatronik_mart.sql:16`) |
| `Body` | texto com HTML | `regexp_replace` em 3 passos, trim (`stg:19-27`) |
| `Status`, `Priority` | texto `_N_NOME` (ex. `_7_COMPLETED`) | `regexp_replace(col,'^_\d+_','')` (`stg:30-31`) |
| `Followers`, `Accountables` | **jsonb array** de objetos (`FullName`, `Email`) | `jsonb_array_elements` + `string_agg` (`stg:34-37,52-55`) |
| `Department`, `TicketType`, `RequesterDepartment` | **jsonb objeto** com `Description` | `col->>'Description'` (`stg:40,45,62`) |
| `Estimation` | texto (COALESCE `''`) | `agilizatronik_mart.sql:22` |
| `Satisfaction` | numérico (COALESCE `0`) | `agilizatronik_mart.sql:29` |
| `CanBeClosed`, `IsConclusionNotified` | boolean (sem COALESCE) | passa |
| `changedDate`, `createdDate`, `ExpectedDate` | timestamp (sem COALESCE) | passa |
| `BriefDescription` | texto | COALESCE `''` |

  Os tipos jsonb são exigência dura: `jsonb_array_elements("Followers")` falha se a coluna for text/json.
  O nome da entidade OData, URL, paginação, autenticação e se há outras colunas na raw: gap 8.

### 1.7 MMGP e VoE

- **MMGP**: `raw_mmgp.*` (`dbt_mmgp_mart.py:55`, `models/mmgp_mart/mmgp_mart.sql:9`). **Nenhum nome de tabela ou coluna aparece no repositório**:
  a lista de tabelas do `padrao_nomenclaturas.md:148-158` (`mmgp_projetos`, `mmgp_oportunidades`...) é exemplo de convenção, não inventário.
  O que se sabe do tipo: `mmgp_mart` prefixa `'R$ '` em colunas (texto ou numérico) cujo nome minúsculo contém `cost`, `comission` ou `value`
  (`mmgp_mart.sql:14,53-76`), e converte timestamp/date em text como o flowup. Origem: módulo do Mekaverso (`kb/10:128`, `kb/11:37`); gap 8.
- **VoE**: `raw_voe` (5,6 GB), conexão inativa desde 21/06/2026; **nenhum modelo lê** (`kb/00:20`). Fora do escopo do claudebyte; as 29 tabelas `raw_voe.raw_voefct_*` são sobras.

### 1.8 Cadências a replicar

| fonte | destino Airbyte | frequência | evidência |
|---|---|---|---|
| cronogramas (61 ativas + 18 sem atividade) | `Postgres_cronogramas` | 1 h | `kb/02:102` |
| alocação (85 conexões) | `Postgres_Alocacao` / `Postgres_mkdw` | 1 h | `kb/02:103` |
| flowup | `Postgres_flowup` | 2 h (`0 0 0/2 * * ?`, Brazil/East) | `kb/02:104` |
| agilizatronik | `Postgres_agilizatronik` | 6 h | `kb/02:105` |
| pipeline dbt | n/a | `30 * * * *` (UTC, minuto igual em BRT) | `kb/03:209,223-226` |
| Power BI refresh | n/a | 07, 10, 13, 16, 19 h BRT | `kb/06:181` |

Sync mode: **full refresh / overwrite** (`airbyte.md:92-98`). Uma leva de ~248 syncs durava 35 a 75 min com 5 workers (`kb/02:94`).

---

## 2. Cadeia de DAGs, Cosmos e perfil dbt

### 2.1 Pipeline

`pipeline_transformacao` (`schedule 30 * * * *`, `max_active_runs=1`) **não está no git** (`kb/03:209-221`, `kb/10:20`). Pela KB, `CADEIAS`:

1. `dbt_cronogramas_stg` → `dbt_cronogramas_int` → `dbt_cronogramas_mart` → `sheets_planilha_gestao`
2. `dbt_planilhas_raw` → `dbt_planilhas_stg` → `dbt_planilhas_mart`
3. `dbt_agilizatronik_stg` → `dbt_agilizatronik_mart`
4. `dbt_flowup_mart`
5. `dbt_mmgp_mart`

Final `verificar_falhas`. Disparo por `TriggerDagRunOperator(wait_for_completion=True, deferrable=True, execution_timeout=30 min)`; primeira DAG
de cada cadeia com `trigger_rule=ALL_DONE`. Ciclo completo ~4 min (`kb/03:211-221`). **O claudebyte não está nesta cadeia hoje**: precisa de um passo
anterior ("extrair") ou de DAGs próprias com agendamento por fonte (1 h, 2 h, 6 h) e a cadeia dbt começando no :30 só depois de extrair.

### 2.2 DAGs versionadas (todas `schedule=None`, `catchup=False`, `start_date=2024-01-01`)

| dag_id | arquivo | select Cosmos | vars passadas ao dbt | extras |
|---|---|---|---|---|
| `dbt_cronogramas_stg` | `dags/dbt_cronogramas_stg.py:49` | `atividades_stg banco_stg entregas_stg` (`:73,89`) | `raw_schema=raw_cronogramas`, `cronogramas={{ xcom }}`, `modo_debug` (`:83-88`) | task `buscar_cronogramas` (PostgresHook, `pg_tables`), `render_template_as_native_obj=True` (`:55`), `--fail-fast` |
| `dbt_cronogramas_int` | `dags/dbt_cronogramas_int.py:28` | `atividades_int banco_int entregas_int` | `stg_schema` (não usada pelos modelos), `modo_debug` | |
| `dbt_cronogramas_mart` | `dags/dbt_cronogramas_mart.py:28` | `atividades_mart banco_mart entregas_mart` | `int_schema` (não usada) | |
| `dbt_planilhas_raw` | `dags/dbt_planilhas_raw.py:110` | `path:models/planilhas_raw/planilhas_raw.sql` (`:128`) | `raw_schema=public`, `target_schema=raw_planilhas` (`:141-142`) | depois `mapear_sincronizacoes_banco_bi` (API do Airbyte, grava `audit_airbyte.sincronizacoes_conexoes`, `:38-106`) e depois task group `fct_banco_bi_colaboradores` (`:157-172`) |
| `dbt_planilhas_stg` | `dags/dbt_planilhas_stg.py:28` | `path:models/planilhas_stg` (`:46`: `planilhas_stg` + `fct_banco_bi`) | `raw_schema=raw_planilhas`, `target_schema=stg_planilhas` (`:59-60`) | |
| `dbt_planilhas_mart` | `dags/dbt_planilhas_mart.py:28` | `planilhas_mart` | `raw_schema=stg_planilhas` (`:55`; o default do modelo seria `raw_planilhas`) | |
| `dbt_agilizatronik_stg` | `dags/dbt_agilizatronik_stg.py:28` | `agilizatronik_stg` | `raw_schema=raw_agilizatronik` (var não usada: o modelo usa `source()`) | |
| `dbt_agilizatronik_mart` | `dags/dbt_agilizatronik_mart.py:28` | `agilizatronik_mart` | `stg_schema` | |
| `dbt_flowup_mart` | `dags/dbt_flowup_mart.py:28` | `flowup_mart` | `raw_schema=raw_flowup` | |
| `dbt_mmgp_mart` | `dags/dbt_mmgp_mart.py:28` | `mmgp_mart` | `raw_schema=raw_mmgp` | |

Fora do pipeline, versionadas: `ingest_postgres_metadata` (`30 2 * * *`), `ingestion_final_v6_clean` (`0 3 * * *`, `ingest-dbt`), `gera_docs_dbt` (`GeraDocs.py`, `0 2 * * *`),
`om_lineage_flowup_mmgp` (`30 3 * * *`), `om_lineage_planilhas` (`45 3 * * *`), `om_docs_flowup_mart` (`0 4 * * 1`), `om_docs_cronogramas_mart` (`10 4 * * 1`),
`om_docs_agilizatronik_mart` (`20 4 * * 1`), `om_docs_planilhas_mart` (`30 4 * * 1`). Todas as seis de OM e a `gera_docs_dbt` saem de cena com a migração.
`.airflowignore`/`.gitignore` de `dags/` ignoram `dbt/meu_projeto` (legado) e `__pycache__` (`dags/.gitignore`, `dags/.airflowignore`).

### 2.3 Cosmos, perfil e schemas

- **Perfil (todas as DAGs dbt):** `ProfileConfig(profile_name="meka_dw_postgres", target_name="dev", profile_mapping=PostgresUserPasswordProfileMapping(conn_id="mekadw_airflow", profile_args={"schema": "mart", "dbname": "postgres"}))`
  (`dbt_cronogramas_stg.py:16-23`; igual nas demais). Variações: `GeraDocs.py:56-60` usa `schema=raw_cronogramas`; `ingestion_final.py:21-26` usa `profile_name="meu_perfil_postgres"`, `schema=public`.
- `target.schema` = `mart`, e é isso que gera `mart_planilhas`, `mart_flowup`, `mart_mmgp` nos modelos dinâmicos (`target.schema ~ '_planilhas'`: `planilhas_mart.sql:10`, `flowup_mart.sql:10`, `mmgp_mart.sql:10`).
- **Schemas literais por macro `generate_schema_name`** (fora do git): `config(schema='_stg_cronogramas')` produz `stg_cronogramas` (`kb/04:31-32`); `config(schema='flowup')` na tabela de log resulta em `mart_flowup.flowup_log_execucao` (**inferência**: o macro concatena `target.schema_custom` quando não há `_` inicial).
  Mapa completo modelo → schema.tabela:

| modelo | `config(schema, alias)` | tabela(s) final(is) |
|---|---|---|
| `atividades_stg/banco_stg/entregas_stg` | `_stg_cronogramas`, alias `fct_atividades/banco/entregas` | `stg_cronogramas.fct_*` |
| `atividades_int/banco_int/entregas_int` | `_int_cronogramas` | `int_cronogramas.fct_*` |
| `atividades_mart/banco_mart/entregas_mart` | `_mart_cronogramas` | `mart_cronogramas.fct_*` |
| `agilizatronik_stg` / `agilizatronik_mart` | `_stg_agilizatronik` / `_mart_agilizatronik`, alias `fct_agilizatronik` | `stg_agilizatronik.fct_agilizatronik`, `mart_agilizatronik.fct_agilizatronik` |
| `planilhas_raw` | `_raw_planilhas`, alias `planilhas_log_execucao` | cópia 1:1 + `raw_planilhas.planilhas_log_execucao` |
| `planilhas_stg` | `_stg_planilhas`, alias `planilhas_log_execucao` | tabelas de `stg_planilhas` + log |
| `fct_banco_bi` | `_stg_planilhas`, alias `fct_banco_bi` | `stg_planilhas.fct_banco_bi` |
| `planilhas_mart` | `planilhas` → `mart_planilhas`, alias `planilhas_log_execucao` | tabelas de `mart_planilhas` + log |
| `flowup_mart` | `flowup`, alias `flowup_log_execucao` | `mart_flowup.*` + log |
| `mmgp_mart` | `mmgp`, alias `mmgp_log_execucao` | `mart_mmgp.*` + log |

- **Modo de carga:** as DAGs versionadas usam `RenderConfig(select=[...], dbt_deps=False)` com o `load_method` padrão (AUTOMATIC → `dbt ls` no parse) e `operator_args={"install_deps": False}`; **não** usam manifest. A KB diz que a recomendação nova é `LoadMode.DBT_MANIFEST` e que só o `DBT_filtro.py` (gitignorado) faz assim (`kb/03:258-266`). Executável: `/home/airflow/.local/bin/dbt` (`dbt_cronogramas_stg.py:13`); `ExecutionConfig` padrão (LOCAL); projeto em `/opt/airflow/dags/dbt/meka-dw`.
- **Nome da conexão de banco:** `mekadw_airflow` (PostgresHook e Cosmos). Outras: `airbyte_api` (HTTP, login/senha = client_id/secret, `dbt_planilhas_raw.py:21`) e `google_sheets_gestao` (service account de escrita na Planilha de Gestão, `kb/06:239`). `airbyte_api` e `audit_airbyte` morrem com o Airbyte.
- Escrita direta no banco pelo dbt: todos os modelos dinâmicos usam `run_query` com `CREATE SCHEMA IF NOT EXISTS`, `DROP TABLE IF EXISTS ... CASCADE`, `CREATE TABLE ... AS SELECT` (a cada hora, sem transação por tabela). O usuário do DW precisa de DDL nesses schemas. O `CASCADE` derruba qualquer view dependente (por exemplo, criada por BI/DBeaver).

### 2.4 O que a KB diz que está FORA do git

(`kb/10:18-33`, `kb/09:30,38`, `kb/04:48`)

| item | papel | consequência |
|---|---|---|
| `dbt/meka-dw/dbt_project.yml` | nome `cronogramas`, profile `meka_dw_postgres`, bloco `models:` ainda com `meu_projeto`, `vars` do OM (inclui **JWT do bot**) | sem ele nenhum `dbt` roda; tirar o JWT antes de versionar |
| `dbt/meka-dw/packages.yml` e `dbt_packages/` | `dbt_utils` (usa `union_relations`), `codegen`, vendados | versão do `dbt_utils` desconhecida (gap) |
| `dbt/meka-dw/macros/` inteira | `conversao_tipos.sql` (`conv__lista_select`, `conv__tipos_colunas`, `conv__detectar_tipos`, `conv__expr_is_serial`, `conv__cast_data`), `generate_schema_name.sql`, `filtroData.sql`, `filtro_hora.sql`, `TimescaleUtils.sql` | `planilhas_stg`, `fct_banco_bi` e os stg de cronogramas **não compilam** sem ela (`kb/10:25-26`). **É a especificação de tipagem**: precisa ser trazida do servidor antes de qualquer coisa |
| `pipeline_transformacao.py` | orquestração horária | recriar com a nova cadeia |
| `sheets_planilha_gestao.py` | grava a Planilha de Gestão (5 abas, `kb/06:228-240`) a partir de `mart_cronogramas.fct_{banco,atividades,entregas}`, `mart_planilhas.fct_banco_bi`, `mart_planilhas.BANCO_COLABORADORES` | consumidor das mesmas tabelas; sem mudança se o mart não mudar |
| `dbt_atividades.py`, `DBT_filtro.py` (`dbt_entregas`, gitignorado, pausada, oficial desde 19/10) | legado/auxiliar | `DBT_filtro.py` é o modelo de DAG por manifest |
| `fct_banco_bi_colaboradores.sql` | obsoleto, **mas ainda referenciado** por `dbt_planilhas_raw.py:157-170` e por `models/schema.yml:308` | num clone limpo a DAG referencia um modelo inexistente; remover junto com `mapear_sincronizacoes_banco_bi` |
| `openmetadata.yaml` em `dbt/meka-dw/` | `hostPort` e `jwtToken` lidos pelas `om_docs_*`/`om_lineage_*` (`om_docs_flowup_mart.py:37,333-340`) | sai com o OM |
| `profiles/`, `.env`, `sheetsproject-*.json`, `manutencao/` | segredos e cron de manutenção | não versionados por regra |
| JWT do bot do OM | está em texto puro em `dags/ingest_postgres_metadata.py:27` (**versionado**) além do `dbt_project.yml` | rotacionar antes de qualquer publicação do repositório |

---

## 3. O que as DAGs `om_docs_*` e `om_lineage_*` escrevem

### 3.1 Parâmetros comuns (copiados em cada `om_docs_*`)

- Serviço `mekadw_openmetadata`, database `postgres` (param `om_database`), FQN `mekadw_openmetadata.postgres.<schema>.<tabela>` (`om_docs_flowup_mart.py:39-41,493`).
- Params de DAG: `om_database` (string, default `postgres`) e `dry_run` (bool). Idempotentes; semanal segunda 04:00/04:10/04:20/04:30.
- **Owner:** usuário `mkadmin` (`mkadmin@mekatronik.com.br`, displayName `MKADMIN`), criado se não existir (`:43-46`). Em `om_docs_flowup_mart.py:12` o docstring diz `contato@mekatronik.com.br`, mas o código usa `mkadmin@`.
- **Domínio:** `Meka DW` (tipo `Aggregate`, descrição "Dominio global do Data Warehouse Mekatronik (marts consumidos no Power BI)") atribuído a todas as tabelas (`:48-49`, `_ensure_domain`).
- **Tier:** `Tier.Tier2` por padrão; overrides por tabela. Gravado como tag de classificação (`labelType Manual`, `state Confirmed`), preservando tags não-Tier.
- **Profile por tabela:** `rowCount` = `count(*)`, `sizeInByte` = `pg_total_relation_size`, `columnCount`, `createDateTime` = data da 1ª versão da entidade no OM (`_put_profile`, `_om_created_at`). Para o claude-metadata, `createDateTime` não tem equivalente útil.
- Mecânica: JSON Patch em descrição, `/owners`, `/domains`, `/tags` e `/columns/<i>/description`; coluna não encontrada vira aviso. `om_docs_planilhas_mart` e as demais tentam o lote e caem para coluna a coluna.
- Só **gold** é documentado. As tabelas de `raw_*`, `stg_*`, `int_*` não recebem descrição das DAGs (só a que o `ingest-dbt` trouxer do `schema.yml`).

### 3.2 Contagens

| DAG | schema | tabelas | colunas com descrição explícita | Tier1 | Tier2 |
|---|---|---|---|---|---|
| `om_docs_flowup_mart` | `mart_flowup` | 14 (a KB e o docstring dizem 13) | 188 | `fct_reportagem` | 13 |
| `om_docs_cronogramas_mart` | `mart_cronogramas` | 3 (`fct_banco`, `fct_atividades`, `fct_entregas`) | 53 (14 + 17 + 22) | 0 | 3 |
| `om_docs_agilizatronik_mart` | `mart_agilizatronik` | 1 (`fct_agilizatronik`) | 17 | `fct_agilizatronik` | 0 |
| `om_docs_planilhas_mart` | `mart_planilhas` | 6 (`fct_banco_bi`, `BANCO_BI`, `BANCO_COLABORADORES`, `CADASTRO_CC`, `COMPOSICAO_PROJETOS`, `HH_COMPOSICOES`) | 74 explícitas (21 + 17 + 9 + 21 + 6) + `COMPOSICAO_PROJETOS` (27 explícitas + o resto gerado por padrão de nome) | `COMPOSICAO_PROJETOS`, `HH_COMPOSICOES`, `fct_banco_bi` | 3 |
| **Total** | 4 schemas | **24 tabelas** | **332 explícitas** + ~150 geradas | **5** | **19** |

A KB (`kb/05:128,133`) fala em 13 tabelas no flowup e coloca `fct_agilizatronik` entre as Tier1; o código confirma Tier1 para agilizatronik e traz 14 tabelas no flowup (diverge da KB: incluir `fct_servicesales`).

### 3.3 Estrutura para virar YAML

Onde está cada pedaço (todos em dicionários Python de topo, fáceis de extrair por `ast.literal_eval`):

| dado | variável | arquivo:linha |
|---|---|---|
| descrição de tabela | `DESCRICOES = {tabela: str}` | `om_docs_flowup_mart.py:58`, `om_docs_cronogramas_mart.py:42`, `om_docs_agilizatronik_mart.py:41`, `om_docs_planilhas_mart.py:49` |
| descrição de coluna | `COLUNAS = {tabela: {coluna: str}}` | `om_docs_flowup_mart.py:113`, `om_docs_cronogramas_mart.py:54`, `om_docs_agilizatronik_mart.py:48`, `om_docs_planilhas_mart.py:81` |
| tier | `TIER_DEFAULT` + `TIER_OVERRIDES = {tabela: "Tier.TierN"}` | `om_docs_flowup_mart.py:52-53`; `om_docs_planilhas_mart.py:45-47`; `om_docs_agilizatronik_mart.py:38-39`; `om_docs_cronogramas_mart.py:39-40` |
| descrições padrão de `COMPOSICAO_PROJETOS` | `COMPOSICAO_EXPLICITAS` (27) + `_descreve_composicao` (prefixos `HH_`, `Comissao_`, `Valor_`, `__`, resto = "Alocação/quantidade do cargo ...") | `om_docs_planilhas_mart.py:169-226` |
| owner, domínio | constantes `OWNER_*`, `DOMAIN_*` | cabeçalho de cada arquivo |
| catálogo dos modelos dbt | `models/schema.yml`: 5 `sources`, 18 `models`, `meta.layer/schema/alias/owner` (owners `equipe_dados@mekatronik.com.br` para stg/int/raw e `equipe_bi@mekatronik.com.br` para mart, **nunca aplicados** como owner no OM) e `tags` | `models/schema.yml:23-62,67-422` |

Esquema sugerido: `catalogo/<schema>/<tabela>.yml` com `descricao`, `owner`, `tier`, `dominio`, `camada`, `fonte` (sistema de origem), `colunas: {nome: descricao}`, e `lineage: {de: [schema.tabela], regra: ...}`. As descrições de coluna têm que ser aplicadas por `COMMENT ON COLUMN schema.tabela."coluna"`: as duas colunas que o OM não aceitava (`FAT. PESSOAL PRD.`, `FAT. PESSOAL SERV.`, nome terminando em `.`, `kb/05:141-142`) funcionam normalmente com identificador entre aspas.

Descrições **por tabela e por coluna estão completas e únicas** nos quatro arquivos (Apêndice A lista os nomes de coluna). O que não está no código: descrições editadas à mão na UI do OM, descrições que o `ingest-dbt` copiou do `schema.yml` para `stg_*`/`int_*` e as de `COMPOSICAO_PROJETOS` geradas (gap 13).

### 3.4 Lineage

Todas as arestas foram escritas por `PUT /v1/lineage` com `lineageDetails.source="Manual"` e `columnsLineage` **1:1 por nome de coluna**
(`om_lineage_flowup_mmgp.py:70-90`, `om_lineage_planilhas.py:78-98`). Regras de geração (a aresta existe quando a tabela de mesmo nome existe nos dois schemas **e** está catalogada no OM):

| regra | pares de schema | exclusões | arquivo |
|---|---|---|---|
| R1 | `raw_flowup.T → mart_flowup.T` | nenhuma (inclui `flowup_log_execucao`? só se existir nos dois) | `om_lineage_flowup_mmgp.py:35-38` |
| R2 | `raw_mmgp.T → mart_mmgp.T` | idem | idem |
| R3 | `raw_planilhas.T → stg_planilhas.T` | `planilhas_log_execucao` (`:40`); as `<pessoa>_BANCO_BI` ficam de fora porque não existem no stg | `om_lineage_planilhas.py:43-46,113-123` |
| R4 | `stg_planilhas.T → mart_planilhas.T` | `planilhas_log_execucao` | idem |

Arestas que a KB diz existirem **e que não estão no código versionado**: 82 `<pessoa>_BANCO_BI` + `fct_entregas` → `stg_planilhas.fct_banco_bi` → mart (`kb/05:153`), e a cadeia
`raw_cronogramas.mkXXX_00___{ATIVIDADES,BANCO,ENTREGAS}` → `stg_cronogramas.fct_*` → `int_cronogramas.fct_*` → `mart_cronogramas.fct_*` e
`raw_agilizatronik.fct_Meka_OData_Agilizatronik` → `stg_agilizatronik.fct_agilizatronik` → `mart_agilizatronik.fct_agilizatronik`, criadas por
**script one-off de 27/05/2026 sem DAG** (`kb/05:152-155`). Dá para **declarar** todas por regra a partir dos modelos:

| aresta | derivação |
|---|---|
| `raw_cronogramas.mkNNN_00___X → stg_cronogramas.fct_x` (X = ATIVIDADES, BANCO, ENTREGAS) | união por `mkNNN` (`atividades_stg.sql:16-28`) |
| `stg_cronogramas.fct_x → int_cronogramas.fct_x → mart_cronogramas.fct_x` | `ref()` (`atividades_int.sql:12`, `atividades_mart.sql:11,33`) |
| `raw_agilizatronik.fct_Meka_OData_Agilizatronik → stg_agilizatronik.fct_agilizatronik → mart_agilizatronik.fct_agilizatronik` | `source()` e `ref()` |
| `public.T → raw_planilhas.T` | `planilhas_raw.sql:35-38` (o OM nem cataloga `public`, ver 3.5) |
| `raw_planilhas.<pessoa>_BANCO_BI → stg_planilhas.fct_banco_bi`; `mart_cronogramas.fct_entregas → stg_planilhas.fct_banco_bi`; `stg_planilhas.fct_banco_bi → mart_planilhas.fct_banco_bi` | `fct_banco_bi.sql:37,175` |

Quantidade de arestas: R1/R2 = número de tabelas de `raw_flowup`/`raw_mmgp` em produção (>= 14 para o flowup); R3/R4 = tabelas de `raw_planilhas`/`stg_planilhas` (cinco cadastros + `BANCO_BI`, mais `fct_banco_bi` em R4); a contagem real exige o recon (gap 13).

### 3.5 Catalogação e o que não é catalogado

`ingest_postgres_metadata` (`dags/ingest_postgres_metadata.py:32`) só cataloga os schemas `raw_.*`, `stg_.*`, `int_.*`, `mart_.*` (regex). `public` (onde o Airbyte grava as planilhas de alocação) e `audit_airbyte` **não** entram no OM. O `ingest-dbt` (`ingestion_final.py`) roda, mas "não cria arestas" (`kb/05:148`) e depende do `manifest.json`/`catalog.json` gerados por `gera_docs_dbt` (`GeraDocs.py:35`).

### 3.6 Armadilha para o `COMMENT ON`

Os marts de `flowup`, `mmgp` e `planilhas` são recriados com `DROP TABLE IF EXISTS ... CASCADE` seguido de `CREATE TABLE ... AS` a cada passada (hora cheia :30), e os de cronogramas e agilizatronik são `materialized='table'` (o dbt recria a tabela). Comentário de tabela e coluna não sobrevive a isso, a não ser que `persist_docs` esteja ativo (não se sabe: `dbt_project.yml` fora do git) e, mesmo assim, só valeria para modelos que são nós dbt (os 3+3+1+1 estáticos), nunca para os `mart_flowup.*`, `mart_mmgp.*`, `mart_planilhas.*` gerados por `run_query`.
Conclusão: a task do claude-metadata roda **ao fim de cada ciclo**, para todos os schemas, e é idempotente.

---

## 4. Pacotes, versões e variáveis de ambiente

### 4.1 Imagem e pacotes

| item | valor | evidência |
|---|---|---|
| Base | `apache/airflow:3.1.5` | `Dockerfile:2` |
| Extra do SO | `git` | `Dockerfile:5` |
| Pip | `astronomer-cosmos`, `dbt-postgres` **sem versão** | `Dockerfile:10-12` |
| Versões instaladas em out/2026 | cosmos 1.14.1, dbt-core 1.11.8, dbt-postgres 1.10.0 | `kb/03:195-197` (memória, não do arquivo) |
| Python da imagem | provavelmente 3.12 (padrão da 3.1.x), **confirmar** com `pip freeze` do recon | inferência |
| Importados pelas DAGs | `requests`, `yaml` (PyYAML), `psycopg2` (provider postgres), `cosmos`, `airflow.providers.standard`, `airflow.providers.postgres`, `airflow.sdk` (`Param`, `BaseHook`); `airflow.operators.bash` e `airflow.hooks.base` (caminhos antigos) em `ingestion_final.py`/`ingest_postgres_metadata.py` | cabeçalhos das DAGs |
| Venvs criados em runtime | `openmetadata-ingestion[postgres]==1.11.5.0` e `[dbt]==1.11.5.0` + `cachetools`, via `pip install` a cada execução | `ingest_postgres_metadata.py:114-117`, `ingestion_final.py:52-54` (saem com o OM) |
| Pacotes dbt | `dbt_utils` (usa `union_relations`), `codegen`, vendados em `dbt_packages/` | `kb/03:260-263`, `kb/04:11` |
| Dependências novas do claudebyte | não definidas no repo; o que o Airbyte fazia exige: `google-api-python-client`/`gspread` (Sheets, service account), driver MySQL/MariaDB (`pymysql` ou `mysql-connector`) para o Flowup, `requests` (OData e MMGP), `psycopg2` (COPY) | proposta |

### 4.2 Compose do Airflow (`docker-compose-airflow.yaml`)

| item | valor | linha |
|---|---|---|
| Build | `build: .` (usa o Dockerfile), `env_file: .env` | `:53,60` |
| DNS dos containers | `8.8.8.8`, `1.1.1.1` (por causa do resolver do Tailscale) | `:57-59` |
| `AIRFLOW__CORE__EXECUTOR` | `CeleryExecutor` (o `airflow.cfg` versionado diz `LocalExecutor`; **a env vence**) | `:64`; `config/airflow.cfg:51` |
| `AIRFLOW__CORE__AUTH_MANAGER` | `FabAuthManager` (o cfg diz `SimpleAuthManager`) | `:65`; `config/airflow.cfg:57` |
| `AIRFLOW__DATABASE__SQL_ALCHEMY_CONN` / `AIRFLOW__CELERY__RESULT_BACKEND` | Postgres `postgres_airflow` (credenciais padrão `airflow`) | `:66-67` |
| `AIRFLOW__CELERY__BROKER_URL` | `redis://:@redis:6379/0` | `:68` |
| `AIRFLOW__CORE__FERNET_KEY` | vazio na env (o cfg tem uma chave; conferir qual vale) | `:69`; `config/airflow.cfg:171` |
| `AIRFLOW__CORE__DAGS_ARE_PAUSED_AT_CREATION` | `'true'` | `:70` |
| `AIRFLOW__CORE__LOAD_EXAMPLES` | `'true'` (cfg também `True`) | `:71`; `config/airflow.cfg:149` |
| `AIRFLOW__CORE__EXECUTION_API_SERVER_URL` | `http://airflow-apiserver:8080/execution/` | `:72` |
| `AIRFLOW__SCHEDULER__ENABLE_HEALTH_CHECK` | `'true'` | `:77` |
| `AIRFLOW_CONFIG` | `/opt/airflow/config/airflow.cfg` | `:82` |
| `_PIP_ADDITIONAL_REQUIREMENTS` | vazio | `:80,309` |
| `AIRFLOW_UID` / `AIRFLOW_PROJ_DIR` | `.env` (padrão 50000 / `.`) | `:88,83-86` |
| Init | usuário admin padrão `mkadmin` com senha padrão **em texto no compose** | `:306-308` |
| Volumes | `dags`, `logs`, `config`, `plugins` | `:83-86` |
| Rede | `meka-dw-net` (externa) | `:352-354` |
| Serviços | `postgres:16` (`postgres_airflow`), `redis:7.2-bookworm`, `airflow-apiserver` (porta `8086:8080`), `scheduler`, `dag-processor`, `worker` (celery), `triggerer`, `init`, `cli` (profile debug), `flower` (profile flower, 5555) | `:99-353` |
| Valores relevantes de `config/airflow.cfg` | `dags_folder=/opt/airflow/dags`, `default_timezone=utc`, `parallelism=32`, `max_active_tasks_per_dag=16`, `max_active_runs_per_dag=16`, `dagbag_import_timeout=30`, `dag_file_processor_timeout=50`, `min_file_process_interval=600`, `worker_concurrency=16`, `test_connection=Disabled`, `remote_logging=False` | `config/airflow.cfg:7,43,93,104,118,177,2195,2212,2391,431,648` |

DW (`docker-compose.yaml`): `postgres:14`, container `postgres_db`, `POSTGRES_DB=mkdw_db`, `POSTGRES_USER=admin`, porta 5432, volume `db_data`, rede `meka-dw-net`. A senha está em texto no arquivo (e no histórico, `kb/10:100`). Na prática o database usado é `postgres` (`kb/00:28`, `AGENTS.md`: "Usuário do Postgres do DW é `admin`, database `postgres`").

### 4.3 Variáveis e conexões que o código lê

- Connections Airflow: `mekadw_airflow` (Postgres), `airbyte_api` (HTTP; vai embora), `google_sheets_gestao` (Sheets de saída).
- Vars dbt passadas via DAG: `raw_schema`, `target_schema`, `cronogramas`, `modo_debug`, `stg_schema`, `int_schema`; vars de projeto em `dbt_project.yml` (service e host do OM, JWT): fora do git.
- Params de DAG: `modo_debug`, `full_refresh`, `num_threads` (4) nas dbt; `om_database`, `dry_run` nas `om_*`.
- Cosmos injeta host/porta/usuário/senha da connection como variáveis de ambiente do dbt (via `PostgresUserPasswordProfileMapping`).
- Arquivos: `/opt/airflow/dags/dbt/meka-dw/openmetadata.yaml` (`workflowConfig.openMetadataServerConfig.hostPort` e `securityConfig.jwtToken`).
- Variáveis por conta do Airbyte (que o claudebyte substitui): `airbyte_api` (host, port, client_id, client_secret) e a service account JSON do Google para as fontes Sheets (`airbyte.md:52,140`; `kb/06:239` cita a SA de escrita `sheets-teste@sheetsproject-490617`, **a de leitura pode ser outra**).

---

## 5. Lacunas que só o recon de produção responde

Numeradas como citadas acima. Todas são lidas pelo `migracao-cloud/recon/recon_meka_dw.sh` (pastas `dw/`, `airflow/`, `airbyte/config/`, `openmetadata/`, `git/`, `arquivos/`), exceto onde indicado.

1. **Inventário de planilhas.** Para cada conexão: spreadsheet id, abas (streams) selecionadas, prefixo, destino (schema), estado (ativa/inativa), frequência. Fonte: `airbyte/config/` (sources, destinations, connections com catálogo). Inclui os ~163 cronogramas, ~85 `<pessoa>_BANCO_BI`, `google_sheets_pa` e as planilhas de `BANCO_COLABORADORES`, `CADASTRO_CC`, `HH_COMPOSICOES` (nenhuma delas tem origem no repositório). Mais: se uma mesma conexão leva outras abas além das conhecidas.
2. **Schema real de cada raw.** `information_schema.columns` (nome, `data_type`, `ordinal_position`, `character_maximum_length`, `numeric_precision/scale`, `is_nullable`) de `raw_cronogramas`, `public`, `raw_planilhas`, `raw_flowup`, `raw_agilizatronik`, `raw_mmgp`, mais índices, PKs e `COMMENT`s existentes. É o gabarito de teste: depois de cada extrator, `diff` do `information_schema` contra o snapshot.
3. **Tabelas de `raw_flowup`/`raw_mmgp`/`raw_agilizatronik`** além das já citadas; existe `fct_projeto`, `fct_cargo`, `fct_carga_horaria`, `fct_feriado`? O mart copia tudo, então toda tabela existente hoje precisa continuar existindo (o Power BI lê "13 tabelas", mas o `flowup_mart` produz todas).
4. **Versões do Airbyte**: `source-google-sheets`, `source-mysql`, `destination-postgres` e a imagem do Connector Builder. Definem o formato exato das colunas técnicas (existe `_airbyte_generation_id`, portanto destino Postgres 2.x), a existência de `airbyte_internal`, a política de truncagem de identificadores >63 caracteres (`<prefixo>_<stream>` longo, ex. pessoa com nome grande) e o comportamento de tabela temporária.
5. **Comportamento do Google Sheets source**: `valueRenderOption` (formatado vs bruto), tratamento de cabeçalho vazio (aparece a coluna `_`), cabeçalhos duplicados, linhas vazias ao fim, células com erro (`#N/A`, que aparece em "títulos `#N/A`", `kb/02:108`), colunas além do cabeçalho, tamanho de lote (200), colunas que mudam de nome entre syncs (`propagate_columns`). Teste prático: reextrair 3 planilhas conhecidas e comparar com a raw de produção, linha a linha.
6. **Conteúdo de `_airbyte_meta` e `_airbyte_extracted_at`** em produção (amostra), e se algum consumidor (Power BI, Planilha de Gestão, `sheets_planilha_gestao`) lê `_airbyte_extracted_at` como "última atualização".
7. **Quem consome colunas `_airbyte_*`** no mart: o `COALESCE` do mart as passa como estão. Confirmar se o Power BI as importa (se não, dá para simplificar sem mudar o contrato).
8. **Fontes não planilha**: Flowup (host, usuário, lista de tabelas e colunas, cursor/sync mode por stream); Agilizatronik (URL, nome da entidade OData, autenticação, paginação, `$select`, mapeamento de tipos para jsonb); MMGP (sistema, API, tabelas, colunas, autenticação): o repositório **não tem nenhum nome de tabela do MMGP**.
9. **Os 20 streams que não são overwrite**: quais são, modo e cursor (provável: Flowup com `Timestamp`). Precisa de decisão: reproduzir incremental ou sempre full (o dbt reconstrói tudo de qualquer forma).
10. **Tamanho e duração**: linhas e GB por tabela (para dimensionar o tempo do extrator: 248 syncs levavam 35-75 min); quota da Sheets API (cerca de 60 leituras/min/usuário) frente a ~250 planilhas por hora; estratégia de lote com `batchGet`.
11. **Tabelas órfãs e fora do padrão**: `public.BANCO_BI` (estagnada), `raw_voe.*`, tabelas `raw_cronogramasmkXXX_...<hash>` vazias, `MKxxx_*` maiúsculas, `audit_airbyte.sincronizacoes_conexoes`; onde nasce `COMPOSICAO_PROJETOS` (`public` ou `raw_planilhas`); se `raw_planilhas.*` tem alguma tabela que **não** vem de `public` (o `planilhas_raw` só sobrescreve o que existe em `public`).
12. **Código fora do git** (seção 2.4): `macros/conversao_tipos.sql`, `generate_schema_name.sql`, `dbt_project.yml`, `packages.yml` (versão do `dbt_utils`), `pipeline_transformacao.py`, `sheets_planilha_gestao.py`, `DBT_filtro.py`, `dbt_atividades.py`, `fct_banco_bi_colaboradores.sql`, `openmetadata.yaml`. Sem eles, nenhum teste do dbt roda. Recon: `git/` (diffs e não rastreados) e `arquivos/`.
13. **Metadados vivos no OM**: dump do banco do OM (`openmetadata/`) para (a) comparar descrições aplicadas com os dicionários das DAGs, (b) achar edições manuais e descrições de `stg_*`/`int_*`/`raw_*`, (c) contar as arestas de lineage reais, (d) conferir owners/tiers/domínios e glossários eventualmente criados, (e) ver `COMPOSICAO_PROJETOS`: nomes e descrições geradas (~150).
14. **Connections e variáveis do Airflow** (`airflow/`: connections, variables, pools): parâmetros de `mekadw_airflow`, `google_sheets_gestao`, `airbyte_api`.
15. **Power BI**: quais tabelas e colunas o modelo lê, por nome e por posição (o `fct_banco_bi.sql:184-186` registra consumo por posição), tipo esperado de cada coluna de data, e se há views criadas sobre os marts (o `CASCADE` as derrubaria). Não está no repositório (`kb/06:183-184`).
16. **`persist_docs`, hooks `on-run-end` e `vars` do `dbt_project.yml`**, para saber se já há comentário no banco e se o dbt faz algo além do que os modelos mostram.
17. **Fuso horário do banco e das sessões** (`SHOW timezone`; `TimeZone` do usuário `admin`): o `::text` de `timestamp/date` no mart e a conversão de datas do Sheets dependem disso.
18. **Divergências a fechar**: nome do destino de alocação (`Postgres_Alocacao` em `kb/02:101` vs `Postgres_mkdw` em `kb/02:145`), 68/82/85 tabelas de `BANCO_BI`, 13 vs 14 tabelas do flowup, se o DAG de lineage de planilhas em produção difere do versionado (as arestas de `fct_banco_bi` da KB não estão no código), e o `docstring` do owner (`contato@` vs `mkadmin@`).

---

## Apêndice A. Colunas conhecidas por tabela (extraído dos dicionários das DAGs `om_docs_*`)

Nomes literais, na ordem em que aparecem nos dicionários (que **não** é a ordem física da tabela). Cada lista é o mínimo que a raw/mart precisa ter; a raw
real tem as colunas `_airbyte_*` e pode ter mais colunas.

### mart_flowup (`om_docs_flowup_mart.py`)

- `mart_flowup.fct_reportagem` (16 colunas, Tier1): `Id`, `Dia`, `Sabado`, `Task_Id`, `Board_Id`, `Detalhes`, `Membro_Id`, `HorarioFim`, `Projeto_Id`, `CreditoHoras`, `ReportStatus`, `HorarioInicio`, `DomingoFeriado`, `AdicionalNoturno`, `HorasTrabalhadas`, `PercentualNoturno`
- `mart_flowup.fct_membro` (4 colunas, Tier2): `Id`, `Nome`, `Email`, `DataDesativacao`
- `mart_flowup.fct_cashflowitems` (36 colunas, Tier2): `Id`, `Date`, `Type`, `Value`, `Rebate`, `DueDate`, `CheckNum`, `Executed`, `Client_Id`, `Generated`, `Parent_Id`, `Person_Id`, `Scheduled`, `Timestamp`, `Company_Id`, `BilledValue`, `Category_Id`, `Description`, `InvoiceDate`, `Supplier_Id`, `Transfer_Id`, `CostCenter_Id`, `ImportInfo_Id`, `InvoiceNumber`, `PrevisionEmit`, `RefundedValue`, `TransactionId`, `BankAccount_Id`, `CompetenceDate`, `ApprovedPayment`, `ExpectedTaxName`, `ApprovedPaymentDate`, `ServiceSaleInvoice_Id`, `AlternativeDescription`, `ApprovedPaymentUser_Id`, `RecurrentAsGenerated_Id`
- `mart_flowup.fct_costcenters` (7 colunas, Tier2): `Id`, `Name`, `Color`, `Active`, `Client_Id`, `Timestamp`, `ApportionRule`
- `mart_flowup.fct_suppliers` (19 colunas, Tier2): `Id`, `Name`, `Email`, `Active`, `Agency`, `Phone1`, `Phone2`, `Account`, `Bank_Id`, `Contact`, `PixType`, `IdNumber`, `PixValue`, `Timestamp`, `Address_Id`, `Observations`, `SupplierType`, `CorporateName`, `BankAccountType`
- `mart_flowup.fct_abono` (6 colunas, Tier2): `Id`, `DataAbono`, `Descricao`, `Membro_Id`, `Projeto_Id`, `ValorHoras`
- `mart_flowup.fct_tagtasks` (2 colunas, Tier2): `Tag_Id`, `Task_Id`
- `mart_flowup.fct_boards` (16 colunas, Tier2): `Id`, `Name`, `Active`, `EndDate`, `IsGantt`, `OwnerId`, `Archived`, `IsPrivate`, `SortOrder`, `StartDate`, `IsTemplate`, `Description`, `RealEndDate`, `CostCenterId`, `ServiceSaleId`, `StatusTemplateId`
- `mart_flowup.fct_status` (7 colunas, Tier2): `Id`, `Name`, `Type`, `Order`, `Active`, `BoardId`, `TemplateId`
- `mart_flowup.fct_tags` (4 colunas, Tier2): `Id`, `Name`, `Color`, `Active`
- `mart_flowup.fct_productsales` (18 colunas, Tier2): `Id`, `Date`, `Guid`, `Notes`, `Serie`, `Total`, `Closed`, `User_Id`, `Canceled`, `Client_Id`, `Delivered`, `Timestamp`, `Company_Id`, `SaleNumber`, `CostCenterId`, `BankAccountId`, `BankAgreement_Id`, `StockLocation_Id`
- `mart_flowup.fct_productsaleitems` (10 colunas, Tier2): `Id`, `Guid`, `Value`, `Sale_Id`, `Discount`, `Quantity`, `Timestamp`, `Product_Id`, `Description`, `AdditionalCosts`
- `mart_flowup.fct_products` (15 colunas, Tier2): `Id`, `EAN`, `NCM`, `CFOP`, `Code`, `Guid`, `Name`, `Sells`, `Active`, `NoStock`, `Timestamp`, `Category_Id`, `Description`, `SellingPrice`, `CashFlowCategory_Id`
- `mart_flowup.fct_servicesales` (28 colunas, Tier2): `Id`, `Date`, `Notes`, `Serie`, `Total`, `Closed`, `User_Id`, `Canceled`, `IsActual`, `Client_Id`, `Delivered`, `Timestamp`, `Company_Id`, `IsApproved`, `SaleNumber`, `isRecurring`, `CostCenterId`, `BankAccountId`, `VersionNumber`, `ServiceType_Id`, `BankAgreement_Id`, `IsWithHoldingISS`, `ParentVersion_Id`, `RecurringSale_Id`, `WithholdingTaxes`, `ServiceSubType_Id`, `ShippingDetails_Id`, `ParentRecurringSale_Id`

### mart_cronogramas (`om_docs_cronogramas_mart.py`)

- `mart_cronogramas.fct_banco` (14 colunas, Tier2): `codigo_cronograma`, `tabela_origem`, `_`, `MK`, `Imped_`, `Esforco`, `Estoque`, `Status_Data`, `Status_Comentario`, `Data_de_Conclusao`, `Licoes_Aprendidas`, `Responsavel_Pendencia`, `Fora_de_Orcamento`, `Valor_entregue__Cliente_`
- `mart_cronogramas.fct_atividades` (17 colunas, Tier2): `codigo_cronograma`, `tabela_origem`, `CC`, `No_EAP`, `RESUMO`, `ERFORCO`, `__CONCLUIDA`, `RESPONSAVEL`, `DATA_DE_INICIO`, `E_A_P__ENTREGA`, `TITULO_DA_TAA`, `TITULO_DA_TAREFA`, `DATA_DE_CONCLUSAO`, `No_EAP___ENTREGAS`, `VALOR_DA_ATIVIDADE`, `DATA_DE_INICIO__LINHA_DE_BASE_`, `DATA_DE_CONCLUSAO__LINHA_DE_BASE_`
- `mart_cronogramas.fct_entregas` (22 colunas, Tier2): `codigo_cronograma`, `tabela_origem`, `_`, `ENTREGA`, `SEGMENTO`, `_CLIENTE_`, `RESPONSAVEL`, `E_A_P__ENTREGA`, `CENTRO_DE_CUSTO`, `DATA_DE_INICIO`, `COMISSAO_GESTAO`, `DATA_DE_CONCLUSAO`, `No_EAP_ATIVIDADE`, `FAT__PESSOAL_GESTAO`, `DATA_DE_INICIO__LINHA_DE_BASE_`, `DATA_DE_CONCLUSAO__LINHA_DE_BASE_`, `RESPONSAVEL_GESTAO`, `COMISSAO`, `FAT. PRODUTO`, `FAT. SERVICO`, `FAT. PESSOAL PRD.`, `FAT. PESSOAL SERV.`

### mart_agilizatronik (`om_docs_agilizatronik_mart.py`)

- `mart_agilizatronik.fct_agilizatronik` (17 colunas, Tier1): `ID_`, `Body`, `Status`, `Priority`, `Followers`, `Department`, `Estimation`, `TicketType`, `CanBeClosed`, `changedDate`, `createdDate`, `Accountables`, `ExpectedDate`, `Satisfaction`, `BriefDescription`, `RequesterDepartment`, `IsConclusionNotified`

### mart_planilhas (`om_docs_planilhas_mart.py`)

- `mart_planilhas.fct_banco_bi` (21 colunas, Tier1): `colaborador_planilha`, `tabela_origem`, `DATA`, `_Entrega_`, `CENTRO_DE_CUSTO`, `DATA_DE_CONCLUSAO`, `_Proposta_`, `_Comissao_`, `___Faturado_`, `_Fat__Produto_`, `_Fat__Servico_`, `_Valor_de_Venda_`, `_Comissao_Venda_`, `_Comissao_Gestao_`, `_Fat__Pessoal_Prd__`, `_Fat__Pessoal_Serv__`, `_Fat__Pessoal_Gestao_`, `_Comissao_Assistencia_`, `_Faturamento_Assistencia_`, `_Alocacao__Centro_de_Custo__`, `_Faturamento__Centro_de_Custo__`
- `mart_planilhas.BANCO_BI` (17 colunas, Tier2): `DATA`, `_Entrega_`, `_Proposta_`, `_Comissao_`, `___Faturado_`, `_Fat__Produto_`, `_Fat__Servico_`, `_Valor_de_Venda_`, `_Comissao_Venda_`, `_Comissao_Gestao_`, `_Fat__Pessoal_Prd__`, `_Fat__Pessoal_Serv__`, `_Fat__Pessoal_Gestao_`, `_Comissao_Assistencia_`, `_Faturamento_Assistencia_`, `_Alocacao__Centro_de_Custo__`, `_Faturamento__Centro_de_Custo__`
- `mart_planilhas.BANCO_COLABORADORES` (9 colunas, Tier2): `EQUIPE`, `No_A1`, `__CUSTO`, `EMPRESA`, `NOME_B1`, `STATUS_`, `FORNECEDOR`, `NOME_FLOWUP`, `NOME_ABREVIADO`
- `mart_planilhas.CADASTRO_CC` (21 colunas, Tier2): `_`, `CC`, `HH`, `ID`, `Setor`, `Pedido`, `Status`, `Cliente`, `Empresa`, `Receita`, `Tipo_PR`, `Segmento`, `Cronograma`, `Tipo_de_Venda`, `Data_de_Inicio`, `Responsavel_1`, `Responsavel_2`, `Descricao_Projeto`, `Planilha_de_Resultado`, `Data_de_Conclusao_Prevista`, `Data_de_Fechamento_Comercial`
- `mart_planilhas.HH_COMPOSICOES` (6 colunas, Tier1): `CARGO`, `QUANT_HH`, `VALOR_HH`, `COMISSAO`, `Valor_HH_Prev_`, `CONCAT_CC___Composicao`
- `mart_planilhas.COMPOSICAO_PROJETOS` (Tier1): ~180 colunas; descrições geradas por padrão de nome, 27 explícitas: `CC`, `ID`, `Pedido`, `No_Pedido`, `Empresa`, `Tipo_PR`, `Outros`, `Deslocamento`, `Alimentacao`, `Lucro_Previsto`, `Valor_Entregue`, `Descricao_Projeto`, `Data_Atualizacao`, `Data_de_Emissao_do_Pedido`, `Data_de_Conclusao_Prevista`, `Data_de_Fechamento_Comercial`, `Condicao_de_Pagamento`, `Indicador_da_Oportunidade`, `Responsavel_Oportunidade`, `Responsavel_Comercial`, `Planilha_de_Resultado`, `CONCAT_CC___Composicao`, `Valor_Pedido_Produto`, `Valor_Pedido_Servicos`, `Valor_Materiais_Prev_`, `Valor_Outros_Prev_`, `Valor_Adm__Prev_`

### Colunas de `stg_agilizatronik.fct_agilizatronik` / `mart_agilizatronik.fct_agilizatronik` (modelo, não OM)

`_airbyte_raw_id, _airbyte_extracted_at, _airbyte_meta, _airbyte_generation_id, ID_, Body, Status, Priority, Followers, Department, Estimation, TicketType, CanBeClosed, changedDate, createdDate, Accountables, ExpectedDate, Satisfaction, BriefDescription, RequesterDepartment, IsConclusionNotified` (`agilizatronik_stg.sql:12-64`; mesma ordem no mart).

