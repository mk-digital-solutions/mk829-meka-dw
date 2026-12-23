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
| Power BI | `192.168.0.157:5432` / Tailscale | Postgres com TLS, IP de saída do gateway do Power BI liberado, role só leitura (exceção declarada ao "tudo pela 443") |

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
| `borda-nginx` | borda única na 443: roteador ALPN copiado da shaman, TLS do Let's Encrypt (acme.sh TLS-ALPN-01 na 10443), login básico | `nuvem/borda/` |
| `dw-db` | PostgreSQL 16, usuário `admin`, database `postgres` (mesmo do on-prem), sem porta publicada; papel `dw_leitura` | `nuvem/dw/` |
| Airflow 3.1.5 | LocalExecutor, imagem `meka-dw-airflow:3.1.5` (Cosmos + dbt), em `https://dw.mekatronik.com.br/airflow/` | `nuvem/airflow/` |
| Claude-byte | extratores Python no lugar do Airbyte (Sheets, MySQL do Flowup, OData do Agiliza), DAGs `claudebyte_*` | `nuvem/claudebyte/` |
| Claude-Metadata | catálogo em YAML (24 tabelas gold, 359 colunas, convertido das `om_docs_*`), `COMMENT ON` a cada ciclo e página em `https://dw.mekatronik.com.br/` | `nuvem/catalogo/` |
| ícones | Meka + mascote, um para cada ferramenta | `nuvem/icones/` |

O contrato do Claude-byte é gravar a raw **igual ao Airbyte**: mesmos schema, tabela e coluna (caixa e
transliteração), colunas `_airbyte_*`, tudo varchar nas planilhas. A diferença deliberada: a tabela existente
é preservada (TRUNCATE + COPY numa transação), então a ordem das colunas não muda e o leitor nunca a vê vazia.
O mapa completo de fontes, tipos e armadilhas está em
[`migracao-cloud/mapa-fontes-e-modelos.md`](../migracao-cloud/mapa-fontes-e-modelos.md).

## Pendências da migração

Estão no [10 §E](10-pendencias.md), junto com as demais.
