# 11 · Migração para a nuvem e entrada no Mekaverso

*Aberto em 11/12/2026.* Resolve a pendência "PC da Meka, datacenter ou nuvem" que a KB da `dev-hugo` registrava desde 16/11/2026.

## A decisão

- **O Meka DW vai para a nuvem.** O Rodolfo (diretoria) aprovou (Hugo, conversa de 11/12/2026). Junto veio
  o status: o Meka DW é **ferramenta oficial da Mekatronik** e entra no stack do **Mekaverso**.
- **Onde:** primeiro numa VM na **OCI do Hugo** (a mesma tenancy do `mkxxx-chlorum-cloud`), depois numa
  **tenancy Mekatronik**. A troca de tenancy muda só DNS e IP liberado; nada no Mekaverso muda.
- **A VM do DW é separada da VM do Mekaverso.** Para não mexer na infra alheia, o Mekaverso ganha só um
  container leve de proxy (`meka-dw-proxy`) que autentica pela sessão do Mekaverso e repassa por mTLS.
- **Nasce sem Airbyte e sem OpenMetadata.**

## O pedido ao Mekaverso

O pedido ao agente de quem mantém o Mekaverso (Tarcísio / Tito Hazin) está em
[`migracao-cloud/01-pedido-proxy-mekaverso.md`](../migracao-cloud/01-pedido-proxy-mekaverso.md). A resposta
deve chegar como `meka-dw-proxy-retorno.md`; guardar em `migracao-cloud/02-retorno-proxy-mekaverso.md`.

O que se combinou no pedido, em resumo:

| ponto | decisão |
|---|---|
| Endereço | preferência por `dw.mekaverso.com`; alternativa `mekaverso.com/m/meka-dw/` (escolha deles) |
| Login | sessão do Mekaverso (NextAuth/Google); permissão nova `view_meka_dw`, e `admin_meka_dw` para operadores |
| Identidade | cabeçalhos `X-Meka-User-Email/Name/Id/Roles` e `X-Meka-Request-Id`, regravados pelo proxy |
| Canal | HTTPS com mTLS; a CA é do DW; a chave privada do proxy fica na VM deles (mandam só o CSR) |
| Upstream | nome `meka-dw.mekatronik.com.br:443`, liberado só para o IP de saída do Mekaverso |
| Autorização fina | do lado do DW (o `/airflow/` só para `admin_meka_dw`) |
| Postgres via proxy | fase 2, só com consumidor concreto |

## O que se sabe do Mekaverso (11/12/2026)

Visto de fora e pelos guias do MCP: Next.js com NextAuth (Google e credenciais) atrás de Caddy em
`163.176.103.3`; servidor OAuth próprio em `mekaverso.com` (authorization_code + PKCE, registro dinâmico);
MCP em `mcp.mekaverso.com/mcp`; módulos em `/m/<modulo>/` (core, governance, Meka Business, VoE, MMGP,
Portal do Cliente). Roda numa VM **Ampere A1 (ARM)** na OCI, operada pelo Tarcísio, ~R$ 82/mês
(`mkxxx-chlorum-cloud`, kb/01 §4). Detalhe dos módulos: `~/industrial-dataops/ferramentas/smart-suite/meka-smart-suite/conhecimento/relatos/mekaverso-guias.md`.

## O stack na nuvem

| camada | on-prem (até a migração) | nuvem |
|---|---|---|
| Ingestão | Airbyte (abctl/kind), ~250 conexões | **extratores Python próprios** ("claudebyte") como DAGs do Airflow |
| Banco | PostgreSQL 14.22, database `postgres` | PostgreSQL 16, restaurado do `pg_dump -Fc` |
| Transformação | Airflow 3.1.5 (Celery) + Cosmos + dbt | Airflow com **LocalExecutor** (padrão da casa, seção 11) + Cosmos + dbt |
| Catálogo | OpenMetadata 1.11.5 + Elasticsearch | **catálogo leve** (abaixo) |
| Borda | Caddy do portal, sem SSO | nginx na 443 com mTLS, atrás do proxy do Mekaverso |
| Power BI | `192.168.0.157:5432` / Tailscale | `dw.mekatronik.com.br:47832` direto do serviço do Power BI, sem gateway; Postgres com TLS, role só leitura, limite de conexões por IP (exceção declarada ao "tudo pela 443") |

### Ingestão sem Airbyte ("claudebyte")

Um extrator por fonte, em Python, rodando como DAG. **Requisito duro:** gravar os mesmos schemas e nomes
de tabela que o Airbyte gravava (`raw_cronogramas.mkXXX_00___ATIVIDADES`, `public.<pessoa>_BANCO_BI`,
`raw_planilhas.*`, `raw_flowup.*`, `raw_agilizatronik.*`, `raw_mmgp.*`), para os modelos dbt não mudarem.
A lista de planilhas deixa de ser "uma conexão por planilha" e vira uma tabela de configuração versionada.
Ganho esperado: some o kind, que derrubou a VM em 06/11 e 13/11/2026, e os ~45 GB de banco e log do Airbyte.

### Catálogo: por que não OpenMetadata, e o que entra

- **Fora:** o OpenMetadata pede servidor, Elasticsearch e Postgres próprios (~4 a 6 GB de RAM), quebrou
  em silêncio depois de reboot (porta 8585, 14 a 23/10/2026), o `ingest-dbt` nunca criou lineage e o
  lineage que existe foi escrito à mão pela API.
- **Também fora:** `dbt docs` sozinho não serve, porque os marts são criados dinamicamente por
  `run_query` e não são nós dbt (não aparecem). DataHub e Amundsen são mais pesados que o OpenMetadata.
- **Entra ("claude-metadata"):** as descrições das DAGs `om_docs_*` viram **YAML versionado** no repositório
  (tabela, coluna, dono, tier, domínio, lineage declarado); uma task do pipeline grava `COMMENT ON` no
  Postgres e gera uma **página estática** (com contagem de linhas, tamanho e data, como o profile do OM)
  mais um `catalogo.json`. Zero serviço novo. O comentário vai junto com o banco e aparece no DBeaver e
  em qualquer cliente; o JSON serve a um MCP depois.

### Linhagem do dado no Claude-Metadata (24/12/2026)

Pedido do Hugo em 24/12: linhagem completa, de **tabela e de coluna**, da fonte do Claude-byte até o Power BI
e a Planilha de Gestão, para trás e para frente, com destaque da coluna ao passar o mouse ou clicar.

- **Onde nasce:** `nuvem/catalogo/linhagem.py` (montagem e consulta, sem acesso a banco) e o passo novo do
  `claudemetadata.py`, que grava `linhagem.json` ao lado do `index.html` em `/catalogo/`. Roda a cada
  `claudemetadata_catalogo`, que o `pipeline_transformacao` dispara no fim de cada ciclo, e às 06:00.
  Falha na linhagem deixa a DAG vermelha, mas a página do catálogo sai assim mesmo.
- **Fontes:** `fontes.yaml` vivo do Claude-byte (planilha com link e aba, Flowup, OData, fontes genéricas) →
  tabela de chegada pela mesma regra de nome do Claude-byte. Cabeçalho da planilha → coluna raw é **exato**
  quando a aba tem a lista `colunas` no `fontes.yaml`; sem ela, a ligação é **inferida** pelo nome da coluna.
- **dbt:** `dbt compile` num diretório temporário (perfil montado do `DW_PG_DSN`, apagado no fim) e o SQL
  compilado lido pelo sqlglot coluna a coluna, com CTE, UNION, LATERAL e JOIN resolvidos até a tabela física.
  Cada passo é marcado `direta` (só cast, trim, coalesce) ou `transformada`. Os modelos que fazem DDL no Jinja
  (`planilhas_raw`, `planilhas_stg`, `planilhas_mart`, `flowup_mart`, `mmgp_mart`) **não são compilados**,
  porque compilar executaria o DROP/CREATE: entram pela regra de cópia das variáveis das DAGs (exata). Os
  modelos de contribuição (`models/contrib`) compilam normalmente.
- **Consumidores:** a Planilha de Gestão pelas `ABAS` e `MAPA_MANUAL` da DAG `sheets_planilha_gestao` (exato
  pelo mapa ou pela regra de cabeçalho, inferido no resto); o Power BI pelos dumps de Power Query de
  14/09/2026 (`nuvem/catalogo/consumidores.yml`, tudo inferido, ver [10 §E13](10-pendencias.md)); e um nó
  "Power BI, conexão direta" ligado, por inferência, a todos os `mart_*` (o kb/06 diz que o BI lê os marts).
- **Tamanho (24/12):** cerca de 3.160 nós, 3.150 ligações de tabela e 29 mil de coluna, ~31 s por geração;
  `linhagem.json` com 5,5 MB, servido com gzip na borda (~0,3 MB).
- **Tela:** aba "Linhagem" no detalhe da tabela: grafo em camadas por distância, para trás, ambas ou para
  frente; tabelas irmãs (as 221 planilhas de cronograma, as 92 `<pessoa>_BANCO_BI`) agrupadas numa caixa que
  abre com um clique; mouse numa coluna acende o caminho dela, clique fixa e lista cada passo com
  exata/inferida e direta/transformada. Clique na linha da tabela de colunas abre a linhagem já fixada.
- **MCP:** `catalogo_ver_linhagem(tabela?, coluna?, direcao?)`, leitura para todos os papéis. Sem `tabela`
  devolve as regras declaradas antigas (`linhagem.yml`); com `tabela` e sem `coluna`, a linhagem da tabela;
  com `coluna`, a da coluna. Grupos de mais de 4 irmãs vêm resumidos com contagem e exemplos.
- **Conferido em 24/12 (dados reais):** `mart_planilhas.fct_banco_bi._Fat__Servico_` volta, exata em todos os
  passos, até o cabeçalho " Fat. Serviço " das 92 planilhas BANCO_BI; `_FAT__SERVICO_` do cronograma mk926
  segue, exato, por stg, int e mart até a aba BANCO_ENTREGAS_BI da Planilha de Gestão e, inferido, a 5 tabelas
  do Power BI; `E_A_P__ENTREGA` chega ao cabeçalho "Nº EAP - ENTREGAS" da Planilha de Gestão pelo `MAPA_MANUAL`.
- **sqlglot** (26.33.0) ainda não está na imagem do Airflow: o script instala em `nuvem/catalogo/_vendor/`
  (fora do git, pasta do uid 50000 na tauren) até o próximo build, que já o tem no `requirements.txt`.

## Recon de produção (23/12/2026)

Antes de montar a VM da nuvem, tira-se um retrato completo da VM atual com
[`migracao-cloud/recon/recon_meka_dw.sh`](../migracao-cloud/recon/LEIAME.md): sistema, rede, Docker (compose
renderizado, inspect, histórico das imagens), dumps do DW, do Airflow, do banco de configuração do Airbyte e
do OM, as conexões do Airbyte em JSON (fontes, destinos, catálogo e estado, para reescrever a ingestão), as
connections e variables do Airflow, o estado git de cada repositório da VM e um tar do home do `mkadmin` e do
`/etc`. Só lê, não religa nada. Complementa o `backup_meka_dw.sh` do [07](07-operacao-e-manutencao.md), que
é cópia para restaurar no mesmo tipo de máquina; o recon é para reconstruir em outra. O pacote leva
credenciais em claro e não entra no git. Em 23/12/2026, o Hugo combinou com o Rafael Rocha que ele roda o
recon (o Wollace passou o acesso); a VM estava fora do ar ([10 §E8](10-pendencias.md)).

## A VM da nuvem: tauren (23/12/2026)

Criada em 23/12/2026 pelo Cloud Shell da OCI do Hugo (tenancy `hafonseca`, us-phoenix-1, AD-2), na mesma
VCN e subnet da raven, farseer e shaman. O nome era `kodo` e mudou para **tauren** no mesmo dia (Kodo é uma
máquina física do Hugo).

| item | valor |
|---|---|
| Forma | VM.Standard.A1.Flex, **ARM**, 4 OCPU, 24 GB, boot de 200 GB, Ubuntu 24.04 aarch64 |
| IP | privado 10.0.0.47, público reservado **161.153.46.190** (`tauren-ip`) |
| DNS | `dw.mekatronik.com.br` → 161.153.46.190 (registro A na DreamHost, "por hora", palavra do Hugo) |
| Acesso | `ssh tauren` (usuário `ubuntu`, chave `raven-a4.key`); só 22 e 443 abertos |
| Custo | **centro de custo 00 Administrativo na RDP**, a pedido do Rodolfo (Hugo, 23/12/2026); tags `projeto=MK829-meka-dw`, `centro-de-custo=00-administrativo` na instância |

A decisão ARM x x86 (antiga pendência E4) foi fechada pelo Hugo em 23/12/2026: A1 4 OCPU/24 GB ARM.

### O que roda (padrão da casa, rede `datahub-net`, log 20m x 5)

Tudo em `/data/apps/meka-dw/` (cópia de [`nuvem/`](../nuvem) do repositório; segredos em
`/data/apps/meka-dw/segredos/`, fora do git, e no `~/.config/meka/meka-dw-nuvem.env` do NETHERWING).

| peça | o que é | onde |
|---|---|---|
| `borda-nginx` | borda única na 443: roteador ALPN copiado da shaman, TLS do Let's Encrypt (acme.sh TLS-ALPN-01 na 10443), login Google (oauth2-proxy, lista `emails-autorizados`); o Airflow entra com o mesmo login (`AUTH_REMOTE_USER` pelo `X-Auth-Request-Email` que o nginx sobrescreve) e não publica porta própria | `nuvem/borda/` |
| `dw-db` | PostgreSQL 16, usuário `admin`, database `postgres` (mesmo do on-prem); 47832 com TLS só para o Power BI (abaixo); papel `dw_leitura` | `nuvem/dw/` |
| Airflow 3.1.5 | LocalExecutor, imagem `meka-dw-airflow:3.1.5` (Cosmos + dbt), em `https://dw.mekatronik.com.br/airflow/` | `nuvem/airflow/` |
| Claude-byte | extratores Python no lugar do Airbyte (Sheets, MySQL do Flowup, OData do Agiliza e fontes genéricas), DAGs `claudebyte_*`; tela de cadastro em `https://dw.mekatronik.com.br/claudebyte/` (serviço `claudebyte`) | `nuvem/claudebyte/` |
| Claude-Metadata | catálogo em YAML (24 tabelas gold, 359 colunas, convertido das `om_docs_*`), `COMMENT ON` a cada ciclo e página em `https://dw.mekatronik.com.br/catalogo/` | `nuvem/catalogo/` |
| ícones | Meka + mascote, um para cada ferramenta | `nuvem/icones/` |

O contrato do Claude-byte é gravar a raw **igual ao Airbyte**: mesmos schema, tabela e coluna (caixa e
transliteração), colunas `_airbyte_*`, tudo varchar nas planilhas. A diferença deliberada: a tabela existente
é preservada (TRUNCATE + COPY numa transação), então a ordem das colunas não muda e o leitor nunca a vê vazia.
O mapa completo de fontes, tipos e armadilhas está em
[`migracao-cloud/mapa-fontes-e-modelos.md`](../migracao-cloud/mapa-fontes-e-modelos.md).

### Claude-byte: fontes genéricas, presets e a tela de cadastro (24/12/2026)

**Qualquer fonte, sem mexer no que já roda.** O `fontes.yaml` ganhou a seção `fontes:` (tipos `mysql`,
`odata`, `api_json`, `csv_url`), extraída pela DAG `claudebyte_fontes` no :10, cada fonte só na hora
múltipla do seu `a_cada_horas`. As seções `sheets`, `flowup` e `odata` não mudaram: as 435 tabelas ativas
que a camada nova calcula a partir do `fontes.yaml` batem, uma a uma, com as que existem no DW (conferido
em 24/12). Segredo de fonte genérica só por variável `CLAUDEBYTE_SEGREDO_<NOME>` no arquivo
`segredos/claudebyte-fontes.env` da tauren (opcional, entra nos containers do Airflow e no `claudebyte`);
depois de acrescentar uma, `docker compose up -d` em `airflow/` recria os containers. O valor nunca passa
pela tela nem pelo yaml.

**Presets** ([`nuvem/claudebyte/presets.yaml`](../nuvem/claudebyte/presets.yaml)): cronograma, alocação
individual (BANCO_BI), planilha avulsa, tabelas de MySQL, entidade OData, API JSON e CSV por URL. O preset
trava o que tem regra: no cronograma, o código MK vira sozinho o nome `mkXXX` e o prefixo `mkXXX_` minúsculo,
o schema é `raw_cronogramas` e as abas são as três do modelo; na alocação, "Maria Souza" vira
`maria_souza_BANCO_BI` em `public`. Destino livre só em `public` ou `raw_*` (camadas do dbt ficam fora).
Os 95 de `public` são 92 BANCO_BI e três planilhas únicas (colaboradores, desejado, PA), cobertas pela
planilha avulsa.

**Camada de serviço** ([`claudebyte/servico.py`](../nuvem/claudebyte/claudebyte/servico.py)): `listar_presets`,
`listar_fontes`, `validar_fonte`, `cadastrar_fonte`, `desativar_fonte`, `reativar_fonte`, `rodar_fonte`,
`ver_resultado`, `remover_fonte` e `ver_auditoria`, com os nomes das ferramentas MCP `dw__claudebyte_*`. Toda
escrita exige o e-mail de quem faz e grava em `claudebyte.auditoria` (schema que o `dw_leitura` não enxerga).
A escrita no `fontes.yaml` é textual (o arquivo de 7 mil linhas não é reformatado), com trava, backup em
`claudebyte/.backups/` (últimos 100), releitura e conferência de que só a entrada mudou. `remover_fonte` só
vale para fonte cadastrada pela tela ou pelo MCP; as que vieram do Airbyte se desativam.

**A tela** (`/claudebyte/`, atrás do login Google, `X-Auth-Request-Email` da borda) confere antes de gravar:
acesso da conta de serviço (sem acesso, X vermelho com o e-mail para copiar, botão para abrir a planilha, os
cinco passos do compartilhamento e reconferência a cada 5 s até virar verde), abas (nome parecido pede
"renomeie X para Y"), código e planilha já cadastrados, tabela de destino de outra fonte, MK duplicado na
própria aba BANCO e em qualquer outro cronograma (lido das `raw_cronogramas.*_00___BANCO`, ver
[06](06-consumo-power-bi-e-sheets.md)), título da planilha com outro código, colunas fora do padrão e datas
fora de DD/MM/AAAA com a célula. Bloqueio impede gravar; aviso pede uma caixa de "li e quero seguir".
"Cadastrar e trazer agora" grava e extrai na hora; o dbt pega no próximo `pipeline_transformacao` (:30),
porque `dbt_cronogramas_stg` e `fct_banco_bi` descobrem as tabelas pelo nome. Desde 24/12 o `fontes.yaml`
vivo é o da tauren: o do repositório pode ficar para trás nas fontes cadastradas pela tela.

**Como foi feita** (procedimentos do Meka Gateway): `app-construir-com-testes`, com um ponto de teste só, a API
da tela, e simulação só do Google, do DW e da extração (21 testes em
[`claudebyte/testes/test_tela.py`](../nuvem/claudebyte/testes/test_tela.py), `python -m unittest discover -s
testes` dentro da imagem do Airflow); `meka-design-system` (cores, raio até 8 px, sem sombra nem gradiente),
com a fonte Mulish por decisão do Hugo em vez da Syne; `verificar-pagina-web` nas larguras 390, 768, 1024 e
1440 px, sem rolagem lateral e sem fonte abaixo de 12 px (o kit de portões do procedimento não foi
instalado no repositório). Teste de ponta a ponta em 24/12 com planilhas de teste no Drive do Hugo (já na
lixeira): sem acesso, compartilhamento detectado sozinho, abas faltando, MK duplicado contra o mk926, código
já cadastrado, cadastro, desativar, rodar, reativar e remover; o `fontes.yaml` voltou ao md5 de antes.

### Bancos da tauren

| database | para quê |
|---|---|
| `postgres` | o DW da nuvem: restaurado do dump de produção às 16:28 de 23/12/2026 e, desde então, alimentado pelo Claude-byte e pelo dbt |
| `producao_recon` | cópia intacta do dump de produção de 23/12/2026, só para comparar (`nuvem/validacao/comparar.py`) |
| `dbt_teste` | cópia do `producao_recon` onde a cadeia dbt roda sobre a mesma entrada de produção, para comparar os marts |

`producao_recon` e `dbt_teste` podem ser apagados depois da virada (`dropdb`), liberando ~15 GB.

## Validação do clone (23/12/2026)

**Raw (Claude-byte x Airbyte).** `comparar.py` compara cada tabela do `postgres` com o `producao_recon`:
colunas, tipos, contagem e um hash por linha sem as `_airbyte_*`. Foi o que achou as regras do Airbyte que
o extrator tinha que copiar (todas conferidas contra as 11.776 colunas de catálogo de produção):

- planilha lida com o valor **formatado**; célula vazia ou só com espaços vira NULL; linha toda vazia sai;
- só entram as colunas escolhidas no catálogo da conexão (no Flowup isso deixa de fora `Password`, `Salt` e
  `Token` do `membro`); coluna do catálogo que sumiu da aba entra NULL;
- cabeçalho repetido ganha a célula no nome (`NOME` em B1 e em F1 viram `NOME_B1` e `NOME_F1`);
- nome: espaços em volta de quebra de linha viram um espaço, acento sai, todo caractere fora de
  `[A-Za-z0-9_]` vira `_` sem colapsar, e nome que começa com dígito ganha `_` (`16/11/2026` → `_16_11_2026`);
  o prefixo da conexão entra antes da regra (`mk921_` + `00 - BANCO` → `mk921_00___BANCO`);
- no Flowup, texto vazio vira NULL (só espaços fica), número sai como o JSON do Airbyte (`0.00` → `0`,
  `3.0` → `3`), e o MySQL exige TLS.

Resultado às 19:10: das 946 tabelas de `public`, `raw_cronogramas` e `raw_flowup`, **o conteúdo bate em todas**,
salvo edições feitas nas planilhas e no Flowup depois do dump das 02:15 (conferidas uma a uma: uma data de
status mudada, um apontamento com horário corrigido, tarefas reordenadas, linhas novas). As 548 tabelas que a
nuvem não extrai são de conexões inativas ou depreciadas em produção, e nenhuma delas recebeu carga de
produção depois de 28/10/2026. A cadência é a de produção: planilhas de hora em hora (195 conexões ativas, um
`batchGet` por planilha, ~7 min para todas com 4 em paralelo) e Flowup a cada 2 h (32 tabelas em ~1 min). As
conexões OData (Agilizatronik, VoE, MMGP) estão inativas em produção, e a `claudebyte_agiliza` fica pausada.

**Cota do Google.** A service account `sheets-teste@sheetsproject-490617` é a mesma do Airbyte de produção,
e a cota é de 60 leituras por minuto por usuário. Enquanto os dois rodam, disputam a cota; o extrator espera
e tenta de novo (9 tentativas, até 64 s). A disputa acaba quando o Airbyte on-prem parar.

**Leitura incremental das planilhas (25/12/2026).** A rodada horária levava ~8 min: 195 planilhas × 2
chamadas (lista de abas + `batchGet`) = 390 leituras contra a cota de 60/min, e cada 429 parava as 6 tarefas
paralelas por ~62 s (a espera 2+4+8+16+32 s). Desde 25/12 a `claudebyte_sheets` é uma tarefa só
(`rodar.rodar_sheets`):
- uma chamada ao Drive (`files.list`, escopo `drive.metadata.readonly`, cota separada) traz a última edição
  de cada planilha, e só se lê a planilha editada depois da última leitura, a nunca lida e a que teve a
  entrada do `fontes.yaml` alterada (hash da entrada). O estado fica em `claudebyte.sheets_estado`;
- uma leitura por planilha: o `batchGet` vai direto, e a lista de abas só é buscada quando o Google recusa o
  lote com 400 (aba que não existe mais);
- as leituras correm em 6 threads no ritmo da cota (`CLAUDEBYTE_SHEETS_LEITURAS_MIN`, padrão 55), sem bater
  no 429;
- a leitura completa roda a cada 6 h (3, 9, 15 e 21 h de Recife) ou com `{"completa": true}` no disparo,
  porque fórmula volátil (AGORA(), IMPORTRANGE) muda o valor sem mudar a data de edição no Drive.

Medido em 25/12: leitura completa em 3 min 40 s (era 7 min 57 s), 401 tabelas, nenhum erro; incremental sem
mudança em 1,9 s. O Airbyte on-prem usa a mesma service account e disputa a mesma cota até ser desligado.

**Marts (dbt).** As DAGs de produção rodam na nuvem nas mesmas versões (Cosmos 1.14.1, dbt-core 1.11.8,
dbt-postgres 1.10.0). As dez DAGs da cadeia passaram no `postgres` às 19:22 com os dados novos. Para
comparar com produção, a mesma cadeia rodou no `dbt_teste`, sobre a entrada idêntica à de produção (as DAGs
fixam `dbname: postgres` no `profile_args`, então o teste usa uma cópia delas com o nome trocado, só dentro do
container de teste): **das 1.261 tabelas de `stg_*`, `int_*`, `mart_*` e `audit_airbyte`, todas têm a mesma
contagem, 1.246 batem no hash e as outras 15 diferem só na coluna `tabela_origem` (que leva o nome do banco)
e no carimbo de hora dos `*_log_execucao`**. O Postgres da nuvem roda em `Etc/UTC`, como o de produção, para
`now()`, `current_date` e o texto de `timestamptz` darem o mesmo.

**Armadilha do caminho `/airflow`.** Com o `base_url` em `https://dw.mekatronik.com.br/airflow/`, o apiserver
monta a Execution API em `/airflow/execution/`, e o `EXECUTION_API_SERVER_URL` tem de apontar para lá. Em
`/execution/`, toda task agendada morre com 404 antes de começar (o log da task fica vazio e o scheduler só
diz "uhoh"); o `dags test` não passa pela API e não mostra o problema. Corrigido em 23/12/2026.

Desde as 19:40 de 23/12/2026 o ciclo agendado roda na nuvem em paralelo com o on-prem (o primeiro
`pipeline_transformacao` completo, com as dez DAGs dbt e o catálogo, fechou às 19:58, e a extração das 20:00
passou nas 195 planilhas em 7 min, sem falha), com tudo despausado
menos a `sheets_planilha_gestao` (a trava da Variable segura a escrita na Planilha de Gestão) e a
`claudebyte_agiliza`.

## Power BI na nuvem

O conector do Power BI (Npgsql) abre com o `SSLRequest` do protocolo Postgres antes do TLS, e por isso o
nginx não consegue rotear o banco pela 443 por SNI, como pede o padrão da casa. A exceção, declarada no
`nuvem/dw/compose.yaml`:

- o banco sai na **47832** do host (5432 dentro do container), só em IPv4, com TLS (o mesmo certificado Let's Encrypt da borda, copiado por
  `nuvem/dw/certificado-pg.sh`, que o acme.sh chama na renovação);
- `nuvem/dw/pg_hba.conf`: de fora só entra o `dw_leitura`, com TLS e senha; o gateway da `datahub-net`
  (por onde o docker-proxy entrega conexão sem a origem real) é recusado; o `admin` só de dentro da rede;
- `dw_leitura`: `SELECT` em todos os schemas menos `claudebyte`, transação só leitura, até 20 conexões; o
  Claude-Metadata reconcede o acesso a cada ciclo para os schemas que o dbt criar; senha em
  `segredos/.env` (`DW_LEITURA_PASSWORD`);
- a porta fica aberta a qualquer origem, com limite de conexões novas por IP (30 por minuto, rajada de
  60) na cadeia `DW-PG` da `DOCKER-USER` (`nuvem/dw/firewall-pg.sh`, unidade `dw-pg-firewall.service`;
  `origens-pg` lista origens isentas do limite, vazia por padrão). Com a senha de 31 caracteres do
  `dw_leitura`, força bruta é inviável.

**Sem gateway (decisão do Hugo, 24/12/2026).** Com o banco na internet, o serviço do Power BI conecta
direto, e o gateway on-prem (que roda no Windows que hospeda a VM do meka-dw, no escritório) sai da cadeia:
se essa máquina for desligada, o refresh não para junto. Os IPs da Microsoft mudam, por isso a porta não
filtra origem; a porta alta (no lugar da 5432) é só para fugir das varreduras automáticas, a segurança está
no TLS, no papel só leitura e no limite por IP. Testado de fora (internet residencial) em 24/12/2026:
`dw_leitura` com `verify-full` contra o bundle de CA do sistema passa (TLS 1.3), lê `mart_flowup.fct_tasks`
e não escreve nem lê `claudebyte`; sem TLS, como `admin`, noutro database ou com senha errada, recusa;
passada a rajada de 60, as conexões novas do mesmo IP caem no DROP; a 5432 não responde mais.
Testado em 23/12/2026: `dw_leitura` com `verify-full` passa
(TLS 1.3, certificado válido para `dw.mekatronik.com.br`), lê os marts e não escreve; sem TLS, ou como
`admin` por fora, o banco recusa; 5432 e 8080 fechadas para a internet.

### Leitura do modelo semântico do Power BI pela tauren (24/12/2026)

Objetivo: levar ao Claude-Metadata o modelo semântico (medidas com DAX, tabelas, colunas, relações) e,
depois, as páginas e visuais, para a linhagem ir do visual do painel até a planilha. Sem exportar à mão:
a tauren lê sozinha.

- **Identidade:** aplicativo `meka-dw-powerbi` no Entra do tenant Mekatronik (client_id
  `6c2edbf8-10e1-42cc-bb10-a9faa38a0555`), autenticação por **certificado**, sem client secret. O
  certificado público está no Entra e em `segredos/powerbi/sp.crt` na tauren; vence em **24/12/2028**.
- **Chave privada:** gerada na tauren e gravada direto no **OCI Vault `meka-dw`** (chave mestra
  `meka-dw-segredos`, proteção Software), segredo `meka-dw-powerbi-sp-key`. O arquivo foi apagado do disco
  (`shred`) depois de conferir que o que volta do cofre é igual. A tauren lê o segredo com a própria
  identidade (instance principal): grupo dinâmico `meka-dw-tauren` (só o `instance.id` da tauren) e a
  política `meka-dw-tauren-segredos`, restrita ao cofre e à chave do `meka-dw`. Nenhuma credencial em
  disco, nenhum valor passou por chat nem por tela. SDK em `/data/apps/meka-dw/ferramentas/oci-venv`.
- **Custo:** zero. Registro de aplicativo no Entra é gratuito; cofre padrão, chave Software e segredos
  entram no Always Free da OCI (fonte de terceiros cita 150 segredos; conferir o limite oficial antes de
  usar o cofre para muitos segredos).
- **Power BI:** as opções de tenant "service principals podem usar as APIs" e "API REST de execução de
  consultas" já estavam ligadas para a organização inteira; não foram mudadas. O grupo
  `sg-meka-dw-powerbi-api` (com o aplicativo) existe para restringi-las depois, se a gestão quiser. O
  aplicativo é **Leitor** nos workspaces MEKATRONIK e Financeiro (dado pelo portal de admin, porque a conta
  do Hugo não é membro do MEKATRONIK).
- **Testado em 24/12/2026, lendo a chave do cofre:** token da Microsoft ok, os dois workspaces, os 7 + 3
  datasets e os relatórios aparecem. **Negados:** `executeQueries` (DAX/INFO.VIEW) dá 404, porque Leitor
  não tem permissão Build no dataset; `Export` do PBIX dá 401. **Decisão (Hugo, 24/12/2026):** nada
  disso é preciso. O modelo vem pelo **scanner** (API de admin só leitura: `getInfo` com `datasetSchema` e
  `datasetExpressions`), com as três opções de admin ligadas só para o grupo `sg-meka-dw-powerbi-api`;
  sem Build (consultar dado do Power BI não está no escopo) e sem páginas e visuais (layout não importa
  ao Meka DW). Script em `/data/apps/meka-dw/ferramentas/powerbi/scanner.py` na tauren.

**Como ficou (no ar desde 24/12/2026 23:55):**

- **Scanner:** `nuvem/powerbi/scanner.py`, na tauren em `ferramentas/powerbi/`, roda pelo
  `meka-dw-powerbi.timer` (de hora em hora, aos 17 min, como ubuntu). Lê só os workspaces MEKATRONIK e
  Financeiro e grava `catalogo/_dados/powerbi_modelo.json` (a pasta `catalogo-site` é do uid do Airflow).
  A propagação das opções de admin levou cerca de 25 minutos, não os 15 que a Microsoft promete.
- **Primeira leitura:** 10 conjuntos de dados, entre eles [APP] Gestão Mekatronik (81 tabelas, 377
  medidas) e [APP] Capacidade de Entrega (15 tabelas, 369 medidas). Nome repetido em dois workspaces
  ([APP] Financeiro) leva o workspace entre parênteses.
- **Hash:** sai só de tabelas, colunas, colunas calculadas, medidas, Power Query e relações
  (`nuvem/catalogo/powerbi.py`). Mudou, o scanner dispara a DAG `claudemetadata_catalogo`.
- **Linhagem:** cada tabela do Power BI é um nó, `consumidor:powerbi/<dataset>/<tabela>`. Medidas e colunas
  calculadas entram como colunas dele, ligadas ao que o DAX cita, e a origem vem do Power Query: tabela do
  DW, aba da Planilha de Gestão, planilha do Claude-byte, ou planilha lida direto pelo Power BI, fora do
  DW. O gid da planilha vira nome da aba pela API do Sheets, com a conta de serviço e cache em
  `catalogo-site/powerbi_gids_cache.json`.
- **Retrato substituído:** com o scanner, o retrato de 14/09 do `consumidores.yml` e a inferência
  "o Power BI lê todos os mart_*" saem. Por isso a linhagem caiu de 3.164 para 2.517 nós: saíram cerca de 940
  marts que só apareciam pela inferência.
- **MCP:** `dw__catalogo_ver_medida` responde "como é calculada a medida X" com o DAX, a tabela, os
  relatórios do conjunto e o caminho de volta até o DW e a planilha. Coberta pela leitura de sistema dos
  cinco grupos do DW; 39 ferramentas no gateway.
- **Certificado:** a linhagem avisa quando faltarem menos de 30 dias para o vencimento (24/12/2028).

**Migrar para um tenant OCI da Mekatronik:** o lado Microsoft não muda. Na OCI nova, recriar cofre, chave
Software, grupo dinâmico com o `instance.id` da VM nova e a política (os três `Allow` estão na política
`meka-dw-tauren-segredos`); gerar na VM nova um par novo, gravar no cofre novo e trocar o certificado no
Entra (subir o novo, apagar o antigo). O cofre atual vive no tenant pessoal do Hugo (`hafonseca`), como
a tauren.

## Virada (roteiro)

A nuvem já roda em paralelo com o on-prem (acima). No dia:

1. **On-prem para de escrever.** Pausar o `pipeline_transformacao` no Airflow on-prem (é ele que escreve na
   Planilha de Gestão) e conter o Airbyte como manda a regra 6 (pausar o `workload-launcher` antes de
   qualquer coisa). Quem faz: quem tem acesso à VM on-prem (Wollace ou Rafael).
2. **Nuvem passa a escrever.** `airflow variables set nuvem_escreve_planilha_gestao sim` no scheduler da
   tauren. No próximo :30 a `sheets_planilha_gestao` entra na cadeia.
3. **Banco aberto ao Power BI.** Já feito em 24/12/2026: 47832 publicada, limite por IP e regra de
   entrada TCP 47832 de 0.0.0.0/0 na lista de segurança da subnet na OCI.
4. **Trocar a fonte no Power BI.** Nos conjuntos de dados (Configurações > Credenciais da fonte, como
   conexão de nuvem, sem gateway): servidor `dw.mekatronik.com.br:47832`, banco `postgres`, usuário
   `dw_leitura`, criptografia ligada. No Desktop, o mesmo `servidor:porta` no campo Servidor. Atualizar um
   conjunto à mão e conferir.
5. **Conferir.** Painel em `https://dw.mekatronik.com.br/painel/` (cargas e falhas), refresh agendado das
   07, 10, 13, 16 e 19h, e a Planilha de Gestão no ciclo seguinte.

**Volta atrás:** Variable em `nao` na nuvem, despausar o `pipeline_transformacao` e o Airbyte on-prem e
devolver a fonte do Power BI para `192.168.0.157` pelo gateway on-prem (que não é desinstalado). Nada no on-prem é apagado na virada.

## Governança de acesso: pedidos pelo Agiliza (24/12/2026)

Pedido de trabalho no Meka DW e pedido de autorização passam pelo Agiliza, para ficar no radar de quem
atende e com prazo. Criados pelo Hugo em 24/12/2026, na tela Configurações > Gerenciar Tipos de
Solicitações do Agiliza (nenhuma ferramenta do gateway cria tipo).

**DataOps: segmento Industrial DevOps (29, setor Transformação Digital), SLA de 72 h.** Responsáveis de
todos: Hugo Fonsêca, Wollace Dantas, Rafael Rocha, Ewerton Santos, Igor Cabral, José Almeida e Maria
Vitória Lima. O setor Transformação Digital está sem líder cadastrado, então ninguém mais entra por
padrão; o Dênis não recebe chamado destes tipos (decisão do Hugo: ele tem o mesmo acesso que o Hugo em
tudo, mas não é responsável, seguidor nem notificado).

| id | tipo |
|---|---|
| 88 | Meka DW: cadastro de nova fonte de dados (aponta para a tela do Claude-byte no caso de cronograma) |
| 89 | Meka DW: criação de modelo dbt |
| 90 | Meka DW: alteração de modelo dbt |
| 91 | Meka DW: desativação de fonte ou modelo |
| 92 | Meka DW: correção de dado ou falha de carga |

Cada tipo traz instruções e o modelo de campos (o texto que abre preenchido nos detalhes). Conferido
com `agiliza__listar_tipos_de_solicitacao(29)`.

**SLA mínimo de 72 h em todo tipo.** O Agiliza conta o SLA em horas corridas, não úteis: um chamado de
48 h aberto na sexta estouraria no domingo. Por isso o Hugo fixou 72 h como piso (24/12/2026), e os
5 tipos acima foram ajustados; conferido com `agiliza__listar_tipos_de_solicitacao(29)`.

**Cybersegurança é segmento da Transformação Digital, não setor.** No organograma, o segmento de cyber
saiu de Automação para Transformação Digital em nov/2026, acompanhando a gerência do Hugo; o Agiliza não
refletia isso. Em 24/12/2026 foi criado o segmento **42** dentro da Transformação Digital, responsável
**Guilherme Henrique** (coordenador), descrição "Cibersegurança e governança de acesso (Meka Gateway, Meka
DW). Coordenação: Guilherme Henrique." No mesmo dia foi renomeado para **Cybersegurança** (com Y,
autorizado pelo Hugo) para testar se o nome igual ao do setor antigo bloqueava a criação de tipos; não
bloqueava (ver [10 §E11](10-pendencias.md)), e o nome com Y ficou.

O setor 33 "Cibersegurança" foi criado errado e **foi para a lixeira em 24/12/2026**, autorizado pelo Hugo;
`agiliza__listar_setores` conferiu que o 33 sumiu e o 42 continua. Como estava antes: setor de topo, sem
pai, líder Hugo Carvalho (hugo.carvalho@, que não coordena mais cyber), descrição "IT/OT e
Cibersegurança", nenhum segmento, nenhum tipo de solicitação e nenhuma solicitação visível ao Hugo. Era
nele que o cadastro de membro do Guilherme marcava "Cibersegurança": depois da lixeira o campo
Setor/Segmento do Guilherme ficou vazio; no mesmo dia o segmento 42 foi marcado no cadastro dele e
salvo, e ele voltou a ser membro de cyber.

**Tipos de Cybersegurança: segmento 42, SLA de 72 h, criados em 24/12/2026.** Chegam a Hugo Fonsêca,
Guilherme Henrique, Tiago Cavalcanti e Rafael Lira (o "Rafa Gomes" do Hugo: Gomes e Lira são os dois
sobrenomes dele, admin do gateway). Conferidos com `agiliza__listar_tipos_de_solicitacao(42)`. Os textos
ficam em [`migracao-cloud/agiliza-tipos-cyberseguranca.md`](../migracao-cloud/agiliza-tipos-cyberseguranca.md).

| id | tipo |
|---|---|
| 103 | Meka Gateway: concessão de acesso a sistema ou ferramenta |
| 104 | Meka Gateway: revogação de acesso |
| 105 | Meka Gateway: integração de novo sistema (MCP) |
| 106 | Meka DW: concessão ou mudança de papel (admin, DataOps e cibersegurança, gestão, leitor) |

**Quem pode criar tipo num segmento.** O campo Setor/Segmento do Novo Tipo lista só os segmentos da
associação `Shared.Department_Member` da conta logada (entidade `Shared.Member`); ser líder do segmento
não basta (testado). A conta Google do Hugo é um `Shared.Member` com papéis User e Manager e não aparece
na tela Membros, que não deixa editar os segmentos dela (o "Cadastrar Membro" cria outra conta local, com
senha). Em 24/12/2026 o segmento 42 foi acrescentado aos segmentos da própria conta do Hugo pela API de
cliente do Mendix na página (`addReferences` e `commit`, aceito pelo servidor), autorizado por ele ("cria
meu cadastro de membro no segmento 42"); a conta ficou com 29 e 42, e o segmento 42 com os membros Hugo e
Guilherme e o Guilherme como líder (a liderança passou ao Hugo só durante o teste e voltou).
Esse atalho é falha de autorização do Agiliza (a regra de acesso do servidor deixa o papel Manager
gravar o que a tela não oferece): registrada no **Meka Kaizen #25** em 24/12/2026, com o pedido de
corrigir só depois de o Agiliza ter ferramentas MCP para gerir segmento, membro e tipo. Os passos ficam
só com a Cybersegurança.

**Procedimento no gateway:** `pedir-autorizacao-no-agiliza` (v4, publicado em 24/12/2026, todos os
papéis). Quando uma ferramenta do gateway é recusada por falta de grupo, permissão ou papel, de qualquer
sistema (inclusive o `dw`), o agente não contorna, explica a recusa e propõe a solicitação certa no
Agiliza, preenchida com sistema, ferramenta recusada, o que a pessoa queria e por quê, e só abre com o ok
dela. A v4 traz a tabela com os tipos 103 a 106 (Cybersegurança) e 88 a 92 (Industrial DevOps) e tirou o
desvio "abrir sem tipo", que fica só para o caso de o tipo sumir da lista.

## MCP do Meka DW e governança de acesso (24/12/2026)

O DW tem um servidor MCP próprio (`nuvem/mcp`, serviço `mcp` do compose do Airflow, imagem
`meka-dw-airflow:3.1.5`, uvicorn na 8090, sem porta publicada), ligado ao Meka Gateway como o sistema
**`dw`** (oauth_broker, escopo `dw`, restrito a grupos). O cliente vê `meka-gateway__dw__<ferramenta>`;
os nomes seguem `<area>_<verbo>[_objeto]`, padrão aprovado pelo Hugo em 24/12/2026.

**Endereços** (borda, `nuvem/borda/nginx/conf.d/10-dw.conf`): `/mcp`, `/oauth/register`, `/oauth/token` e
`/.well-known/oauth-*` passam sem o login da borda, com os cabeçalhos de identidade zerados; só
`/oauth/authorize` fica atrás do login Google (o mesmo cliente do oauth2-proxy, sem mudança no Google
Console) e leva `X-Auth-Request-Email` mais `X-Borda-Segredo`, que o MCP compara em tempo constante. O
segredo fica em `segredos/nginx-mcp.conf` e `segredos/mcp.env` (com `MCP_SECRET` e
`DW_PROPOSTA_PASSWORD`), ambos 600, fora do git. OAuth conforme o procedimento
`app-google-login-mcp-gateway`: DCR só com o callback do gateway, PKCE S256, código de 5 min de uso único,
access de 1 h, refresh de 90 dias com rotação e reuso que derruba a concessão inteira, tokens guardados
por hash em `governanca.oauth_*`.

**Fonte de verdade do acesso: `governanca.papeis`** (schema `governanca` no DW, fora do `dw_leitura`).
Desenho do Hugo, 24/12/2026, com os ajustes das 20:34 e 20:43:

| papel | pode | Airflow | quem (semente) |
|---|---|---|---|
| `admin` | tudo, inclusive `admin_conceder`, `admin_revogar`, a regra de validação e as equipes | Admin | Hugo Fonsêca, Dênis Leite, Wollace Dantas, Vanessa Barbalho, Guilherme Henrique |
| `elevado` | toda leitura e escrita menos gerir papéis | Admin | Rafael Rocha, Ewerton Santos, Igor Cabral, José Almeida, Maria Vitória Lima |
| `gestao` | leituras, cadastrar e rodar fontes do Claude-byte, propor modelos dbt | Viewer | Mônica Bezerra, Albert Gomes, Gideon Neto |
| `leitor` | só leituras | Viewer | ninguém hoje |

Equipes são rótulo, não poder: `dataops` e `ciberseguranca` (Hugo e Dênis nas duas, Guilherme em
cibersegurança, Wollace e os elevados em dataops). O Dênis tem sempre o mesmo acesso do Hugo, mas não entra
em fluxo de aprovação nem de aviso (o MCP não notifica ninguém e não tem aprovador designado por nome).

O MCP sincroniza a tabela, de forma idempotente, a cada mudança e a cada 5 min: a lista do oauth2-proxy
(`/data/apps/meka-dw/acesso/emails-autorizados`, troca atômica; o oauth2-proxy relê sozinho, conferido no
log) e os papéis do Airflow (tabelas `ab_user*` do banco de metadados, porque a API FAB de usuários devolve
401; quem perde o papel é desativado). O `webserver_config.py` também lê o papel a cada login e recusa
quem não tem. A semente (`nuvem/mcp/semente-emails`) só vale com a tabela vazia. A última conta admin não
sai nem é rebaixada. Histórico em `governanca.historico_papeis` e toda chamada em `governanca.auditoria`
(as duas só aceitam inclusão).

**Ferramentas (38: 21 de leitura, 17 de escrita).** Leitura (todos os papéis, salvo indicação): `painel_ver_saude`,
`airflow_listar_dags`, `airflow_ver_dag`, `airflow_listar_execucoes`, `airflow_ver_execucao`,
`airflow_ver_log`, `catalogo_buscar_tabela`, `catalogo_ver_tabela`, `catalogo_ver_linhagem`,
`banco_consultar_sql` (como `dw_leitura`, transação só leitura, 30 s, até 500 linhas),
`claudebyte_listar_presets`, `claudebyte_listar_fontes`, `claudebyte_ver_resultado`,
`claudebyte_validar_fonte` (gestao ou mais), `claudebyte_ver_auditoria` (elevado ou mais),
`dbt_listar_modelos`, `dbt_listar_propostas`, `dbt_ver_proposta`, `admin_listar`, `admin_ver_historico`,
`admin_ver_auditoria` (as três admin_ de elevado ou mais). Escrita: `airflow_disparar_dag`,
`airflow_pausar_dag`, `airflow_retomar_dag`, `airflow_reexecutar_falhas`, `claudebyte_desativar_fonte`,
`claudebyte_reativar_fonte` (elevado ou mais); `claudebyte_cadastrar_fonte`, `claudebyte_rodar_fonte`,
`dbt_propor_modelo`, `dbt_aprovar_proposta`, `dbt_recusar_proposta` (gestao ou mais, a aprovação conforme a
regra); `claudebyte_remover_fonte` (admin, destrutiva), `admin_conceder`, `admin_revogar` (destrutiva),
`admin_definir_equipes`, `admin_configurar_validacao`, `admin_marcar_validador` (admin). Toda escrita de
papel e toda destrutiva exige `confirm = true`. Toda resposta com dado de terceiros vem marcada como
conteúdo não confiável. Limites: 120 chamadas por minuto por pessoa, 30 escritas a cada 10 min, 20
consultas SQL por minuto. Recusa por falta de papel volta com `isError` e manda pedir no Agiliza (setor
Cibersegurança, tipo de concessão de papel no Meka DW), com o agente propondo abrir a solicitação só com o
OK da pessoa. `agiliza_numero` (opcional) fica gravado em `admin_conceder`, `claudebyte_cadastrar_fonte` e
`dbt_propor_modelo` (tabela `governanca.agiliza_vinculos`) e aparece nas listagens; o servidor do DW
nunca chama o Agiliza.

**Contribuição de modelos dbt.** A proposta traz camada (stg, int, mart), domínio (schema
`<camada>_<dominio>`), nome com prefixo `fct_`/`dim_`/`stg_`/`int_`, um SELECT (Jinja só
`{{ source() }}` e `{{ ref('contrib_…') }}`; tabelas antigas se leem pelo nome completo) e a
documentação. O MCP constrói numa cópia do projeto, no schema `prop_<id>`, com o papel `dw_proposta` (lê o
que o `dw_leitura` lê e só cria o próprio schema). Regra em `governanca.validacao`, trocável sem código por
`admin_configurar_validacao`: até a decisão da Vanessa, `gestao` exige validação de admin ou elevado (o
autor nunca aprova a própria); `admin` e `elevado` entram direto se o teste passa. Há também o atributo
`validador_gestao` (`admin_marcar_validador`). Aprovada, a proposta vai para
`dags/dbt/meka-dw/models/contrib/` na tauren e a DAG `dbt_contribuicoes` (fim do `pipeline_transformacao`,
antes do catálogo) a constrói; o MCP dispara essa DAG na hora.

**No gateway (24/12/2026, autorizado pelo Hugo às 20:25):** sistema `dw` criado e descoberto (cliente
registrado), e cinco grupos, todos com a leitura do `dw`: "DW — admin" (escrita completa; Hugo, Dênis,
Wollace, Vanessa, Guilherme), "DW — elevado" (escrita completa; Rafael Rocha, Ewerton, Igor, José
Almeida), "DW — cybersegurança" (escrita completa; Hugo, Guilherme, Dênis), "DW — gestão" (leitura mais, desde 24/12 21:10,
`claudebyte_cadastrar_fonte`, `claudebyte_rodar_fonte`, `dbt_propor_modelo`, `dbt_aprovar_proposta` e
`dbt_recusar_proposta`, com o DW decidindo quem aprova o quê; Albert, Gideon) e "DW — leitura" (vazio). O DW confere o papel de novo em toda chamada, então a
escrita completa do elevado não alcança as ferramentas de admin. O Hugo conectou o `dw` em Minhas conexões às
21:03 de 24/12; o catálogo saiu com 38 ferramentas, 21 de leitura e 17 de escrita, como planejado.

**Testes** (`nuvem/mcp/testes`, rodam no container): `test_governanca` (13 casos num banco descartável
`mcp_teste`: última conta admin, só admin gere papéis, semente, auditoria só inclusão, validação, equipes,
anotações e matriz de permissão, checagens de SQL) e `test_ponta_a_ponta` (11 casos contra o servidor de
verdade: OAuth inteiro, tools/list, todas as leituras, recusa de SQL de escrita, recusa com orientação do
Agiliza, `confirm`, conceder, entrar no Airflow, subir a elevado, revogar e conferir que a lista e o
Airflow voltaram ao estado inicial, refresh com rotação e reuso, e uma proposta dbt de gestão testada,
recusada e apagada). Todos passaram em 24/12/2026.

```bash
docker exec -w /opt/mcp airflow-mcp-1 python -m unittest testes.test_governanca testes.test_ponta_a_ponta -v
```

## Pendências da migração

Estão no [10 §E](10-pendencias.md), junto com as demais.
