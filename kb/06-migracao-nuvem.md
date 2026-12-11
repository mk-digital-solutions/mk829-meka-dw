# 06 · Migração para a nuvem e entrada no Mekaverso

*Aberto em 11/12/2026.* Resolve a antiga pendência 15 do [05](05-pendencias.md) (PC da Meka, datacenter ou nuvem).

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

## Pendências da migração

1. **Flowup direto x regra do Gateway.** O DW lê o MySQL do Flowup direto; a diretriz do Dênis
   (22/10/2026) é que só o Meka Gateway conecte direto ao Flowup. Decidir se o extrator lê pela ponte do
   Gateway (conta de serviço, `flowup:leitura`) ou se o DW vira exceção declarada.
2. **Agiliza por OData.** O Gateway já desligou o conector OData e o Agiliza quer fechar o OData. O
   extrator do Agiliza precisa de outro caminho.
3. **MMGP e VoE são módulos do Mekaverso.** Perguntado ao Mekaverso (P5 do pedido) qual o jeito certo de
   o DW ler dados de lá na nuvem.
4. **ARM ou x86 na VM do DW.** A cotação de 13/11 foi A1 Ampere (~R$ 450/mês com backup). A regra
   "x86, nunca ARM" do `mkxxx-chlorum-cloud` é para contrato com cliente; aqui é uso interno. Hugo decide.
5. **Caminho do Power BI.** Confirmar o IP de saída do gateway do Power BI (escritório) e se o conector
   aceita o Postgres com TLS obrigatório.
6. **A KB rica está na `dev-wollace`** (11 capítulos, 13 e 16/11/2026: infraestrutura, Airflow, dbt, OM,
   consumo, operação, backup). Esta KB (`dev-hugo`) ainda fala do MK829 como encerrado. Unificar as duas
   antes de começar a migração; o plano técnico da migração parte do capítulo 07 de lá (backup completo).
7. **Código de produção fora do git** (KB da `dev-wollace`, pendência 0.2): `pipeline_transformacao.py`,
   `macros/`, `dbt_project.yml` e outros. Sem isso no repositório, a VM nova não sobe o pipeline. Tirar o
   JWT do OpenMetadata do `dbt_project.yml` antes de versionar.
