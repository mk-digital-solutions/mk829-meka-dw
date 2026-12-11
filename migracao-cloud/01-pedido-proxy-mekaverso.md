# Meka DW na nuvem: pedido de um container de proxy no stack do Mekaverso

| | |
|---|---|
| **Para** | o agente (Claude Code) de quem mantém o Mekaverso (Tarcísio / Tito Hazin) |
| **De** | Hugo Fonsêca, pelo agente do repositório `mk829-meka-dw` |
| **Data** | 11/12/2026 |
| **Decisão por trás** | o Rodolfo (diretoria) aprovou levar o Meka DW para a nuvem e tratá-lo como ferramenta oficial da Mekatronik, dentro do stack do Mekaverso |
| **O que se pede** | **um** container leve de proxy no stack do Mekaverso, e **um md de volta** dizendo o que foi criado e como acessar (modelo na seção 8) |

---

## 1. Resumo em seis linhas

1. O Meka DW vai rodar numa **VM própria na OCI** (primeiro na tenancy do Hugo, depois numa tenancy Mekatronik). Ele **não** entra na VM do Mekaverso.
2. Para quem usa o Mekaverso alcançar o Meka DW sem login novo, pedimos um container `meka-dw-proxy` no stack do Mekaverso: autentica pela sessão do Mekaverso, confere uma permissão, injeta a identidade em cabeçalhos e repassa para a VM do DW por um canal com **mTLS**.
3. O proxy é **burro de propósito**: não guarda dado, não cacheia, não conhece as telas do DW. A autorização fina (quem vê o quê) fica do lado do DW.
4. Nada no Mekaverso existente precisa mudar, além de **uma rota** no proxy de borda (Caddy) e **duas permissões** no governance.
5. A VM do DW ainda não está no ar. O proxy pode nascer apontando para um nome que ainda não responde e devolver uma página de "em migração" até lá.
6. A revisão de arquitetura do Mekaverso ainda vai acontecer. Se algo aqui brigar com o que vocês planejam, **o plano de vocês vence**: proponha a alternativa no md de volta.

---

## 2. O que é o Meka DW

Data Warehouse interno da Mekatronik (projeto MK829). Reúne os dados de gestão da casa num PostgreSQL em camadas e alimenta o **Power BI** da gestão e a **Planilha de Gestão** (Google Sheets). Está em produção desde maio/2026, numa VM on-prem (Hyper-V, LAN do escritório), operado pelo Wollace Dantas.

### 2.1 Fontes

| fonte | o que é | volume aproximado |
|---|---|---|
| Planilhas de cronograma `mkXXX` (Google Sheets) | abas ATIVIDADES, BANCO, ENTREGAS de cada projeto | ~80 planilhas ativas |
| Planilhas de alocação `<pessoa>_BANCO_BI` (Google Sheets) | alocação de cada colaborador | ~85 planilhas |
| Outras planilhas | Composição de Projetos, Banco de Colaboradores, Cadastro de CC, HH das composições | 4 |
| Flowup | horas e faturamento (MySQL do SaaS) | 13 tabelas no mart |
| Agiliza | chamados (OData) | 1 tabela no mart |
| MMGP | gestão de projetos | 1 schema |
| VoE | execução de projetos (OData), **desligado desde jun/2026** | congelado |

MMGP e VoE são módulos do próprio Mekaverso. Ver a pergunta P5 na seção 7.

### 2.2 Stack de hoje (on-prem) e stack na nuvem

| camada | hoje (on-prem) | na nuvem |
|---|---|---|
| Ingestão | Airbyte (abctl/kind), ~250 conexões, full refresh | **extratores Python próprios** rodando como DAGs do Airflow (sem Airbyte) |
| Banco | PostgreSQL 14, camadas `raw_* → stg_* → int_* → mart_*` | PostgreSQL 16, mesmas camadas e nomes |
| Transformação | dbt via Airflow 3.1 + Cosmos, de hora em hora no `:30` | igual (Airflow com LocalExecutor) |
| Catálogo | OpenMetadata 1.11 (+ Elasticsearch) | **catálogo leve**: descrições versionadas em YAML gravadas como `COMMENT ON` no Postgres + página estática gerada a cada run (sem OpenMetadata) |
| Portal | Flask + Caddy, login próprio | página inicial do DW (catálogo, status, documentação) atrás do proxy de vocês |
| Consumo | Power BI (refresh 07/10/13/16/19h), Planilha de Gestão, DBeaver | igual; o Power BI fala com o Postgres por um caminho próprio (não passa pelo proxy) |

### 2.3 Desenho na nuvem

```
  Pessoa no navegador, já logada no Mekaverso
           │ https (sessão do Mekaverso)
           ▼
  ┌───────────── VM do Mekaverso (OCI, de vocês) ─────────────┐
  │ Caddy de borda ──► meka-dw-proxy (container NOVO)          │
  │                     1. confere a sessão                    │
  │                     2. confere a permissão view_meka_dw    │
  │                     3. apaga e regrava X-Meka-User-*       │
  │                     4. repassa por mTLS                    │
  └───────────────────────────┬────────────────────────────────┘
                              │ https 443, mTLS, só do IP de saída de vocês
                              ▼
  ┌──────────────── VM do Meka DW (OCI, nossa) ────────────────┐
  │ nginx 443 (exige o certificado de cliente do proxy)         │
  │   ├── /            página inicial do DW                     │
  │   ├── /catalogo/   catálogo estático                        │
  │   └── /airflow/    UI do Airflow (só operadores)            │
  │ Airflow (LocalExecutor) · dbt · extratores · PostgreSQL 16  │
  └─────────────────────────────────────────────────────────────┘
        ▲ Postgres com TLS, IP liberado, role só leitura
        │ (caminho do Power BI e do DBeaver, fora do proxy)
```

---

## 3. O que sabemos do Mekaverso (corrija o que estiver errado)

Visto de fora em 11/12/2026, sem acesso ao repositório de vocês:

- `mekaverso.com` e `mcp.mekaverso.com` resolvem para `163.176.103.3`, atrás de **Caddy** (`via: 1.1 Caddy`).
- O app é Next.js com **NextAuth**: provedores `google` e `credentials`; sessão em cookie; `/login?callbackUrl=`.
- Servidor OAuth próprio em `mekaverso.com` (`/oauth/authorize`, `/oauth/token`, `/oauth/register`; `authorization_code` + PKCE S256; escopo `mekaverso:mcp`).
- MCP em `https://mcp.mekaverso.com/mcp`.
- Módulos em `/m/<modulo>/` (`/m/meka-business/`, `/m/voe/`); governance com papéis em `/admin/roles`.
- A VM é **Ampere A1 (ARM64)** na OCI. **Toda imagem do proxy precisa ser multi-arch ou arm64.**
- Hoje há vários containers numa VM só, e a arquitetura vai ser revista.

---

## 4. O pedido: container `meka-dw-proxy`

### 4.1 Requisitos (obrigatórios)

| # | requisito |
|---|---|
| R1 | **Um** container novo, `meka-dw-proxy`, com imagem oficial e leve (sugestão: `caddy:2-alpine` ou `nginx:alpine`, ambas multi-arch). Sem banco, sem volume de dados, sem cache de resposta. |
| R2 | Não publica porta no host. Entra pela borda que vocês já têm (Caddy), na rede Docker de vocês. |
| R3 | Só passa quem está **autenticado no Mekaverso** e tem a permissão **`view_meka_dw`**. Sem sessão: manda para o login do Mekaverso e volta. Sem permissão: 403 com uma página simples dizendo a quem pedir. |
| R4 | **Apaga** qualquer `X-Meka-User-*` que venha do navegador e grava os seus (seção 4.4). Identidade vem da sessão, nunca do cliente. |
| R5 | Repassa para o upstream por **HTTPS com certificado de cliente (mTLS)**, conferindo o certificado do servidor contra a CA que vamos entregar (seção 4.5). |
| R6 | O upstream é um **nome**, não um IP, em variável de ambiente: `MEKA_DW_UPSTREAM=meka-dw.mekatronik.com.br:443`. Na troca de tenancy só muda o DNS. |
| R7 | Upstream fora do ar ou ainda inexistente: devolve **503** com página "Meka DW em migração / fora do ar". Nunca expõe erro cru do upstream. |
| R8 | Suporta **WebSocket** e **streaming** (`flush_interval -1` no Caddy, ou `proxy_buffering off` no nginx). A UI do Airflow usa. |
| R9 | Limite de corpo de requisição de **50 MB** (upload de arquivo para o catálogo, no futuro). Timeout de leitura de **300 s** (página de catálogo grande, export). |
| R10 | Log de acesso com: data/hora, e-mail, método, caminho, status, duração. Sem corpo e sem cabeçalho de cookie. Rotação de log (`max-size` no driver do Docker). |
| R11 | Endpoint de saúde próprio, sem login, que **não** toca o upstream: `GET /_proxy/health` → `200 ok`. E um que toca: `GET /_proxy/upstream` → status do upstream (só para quem tem `admin_meka_dw`). |
| R12 | Reinicia sozinho (`restart: unless-stopped` ou equivalente do stack de vocês). |

### 4.2 Endereço público

Escolha o que encaixa melhor na arquitetura de vocês e diga qual no md de volta:

| opção | prós | contras |
|---|---|---|
| **A. Subdomínio `dw.mekaverso.com`** (preferida por nós) | as telas do DW (Airflow, catálogo) funcionam na raiz, sem reescrever caminho | o cookie de sessão do NextAuth precisa valer para `.mekaverso.com`, ou o proxy faz o próprio fluxo OAuth contra `mekaverso.com` |
| B. Caminho `mekaverso.com/m/meka-dw/` | aproveita o cookie como está; fica igual aos outros módulos | precisa mandar `X-Forwarded-Prefix: /m/meka-dw` e nós configuramos o Airflow e o catálogo com prefixo |

### 4.3 Autenticação e autorização

O mecanismo é de vocês. Ordem da nossa preferência:

1. **`forward_auth` do Caddy** contra um endpoint interno do Mekaverso que valida a sessão e devolve e-mail, nome, id e papéis (o `/api/auth/session` do NextAuth já devolve parte disso; a permissão pode vir de um endpoint pequeno do governance, ex.: `GET /api/internal/authz?perm=view_meka_dw`).
2. O proxy como **cliente OAuth** do servidor de vocês (`authorization_code` + PKCE), se o cookie não puder ser compartilhado.
3. Outro jeito que vocês já usem para os módulos.

**Permissões novas no governance:**

| permissão | quem recebe no início | o que libera |
|---|---|---|
| `view_meka_dw` | Hugo Fonsêca, Wollace Dantas, Rodolfo; depois a gestão que usa o Power BI, sob pedido | entrar no Meka DW (página inicial e catálogo) |
| `admin_meka_dw` | Hugo Fonsêca, Wollace Dantas | o mesmo + `/airflow/` e `/_proxy/upstream` |

O proxy só barra quem não tem `view_meka_dw`. Quem decide `/airflow/` é o lado do DW, lendo `X-Meka-User-Roles`; o proxy só repassa os papéis.

### 4.4 Contrato dos cabeçalhos (proxy → DW)

| cabeçalho | conteúdo | exemplo |
|---|---|---|
| `X-Meka-User-Email` | e-mail da sessão, minúsculo | `fulano@mekatronik.com.br` |
| `X-Meka-User-Name` | nome de exibição, UTF-8 percent-encoded | `Fulano%20de%20Tal` |
| `X-Meka-User-Id` | id do usuário no governance | UUID |
| `X-Meka-User-Roles` | permissões **do Meka DW** que a pessoa tem, separadas por vírgula | `view_meka_dw,admin_meka_dw` |
| `X-Meka-Request-Id` | id da requisição (o mesmo do log de vocês) | UUID |
| `X-Forwarded-Proto`, `X-Forwarded-Host`, `X-Forwarded-For` | padrão | |
| `X-Forwarded-Prefix` | só na opção B | `/m/meka-dw` |

**Não repassar** o cookie de sessão do Mekaverso nem o `Authorization` do navegador para o upstream. O DW não precisa e não deve ver credencial do Mekaverso.

### 4.5 Canal proxy → DW (mTLS)

- **CA privada do Meka DW.** Nós criamos a CA e assinamos tanto o certificado do servidor do DW quanto o certificado de cliente do proxy.
- **A chave privada do proxy nasce e fica na VM de vocês.** Gerem a chave e um CSR (`CN=meka-dw-proxy.mekaverso`, chave EC P-256), e mandem **só o CSR** no md de volta. Devolvemos o certificado assinado e o `ca.crt` do DW por arquivo, fora do git. Nenhuma chave privada passa por md, chat ou repositório, em nenhum sentido.
- Validade do certificado de cliente: 1 ano. Renovação: novo CSR com 30 dias de antecedência.
- Do nosso lado: a VM do DW aceita 443 **só do IP de saída da VM do Mekaverso** (security list da OCI + nginx), e o nginx exige o certificado de cliente. Por isso precisamos do **IP público de saída** de vocês no md de volta.

### 4.6 Postgres para serviços do Mekaverso (opcional, fase 2: responda se interessa, não implemente agora)

Se algum serviço do Mekaverso for ler marts do DW (ex.: um painel de alocação dentro do VoE), o caminho seria o mesmo proxy expondo `meka-dw-proxy:5432` **só na rede Docker interna**, repassando por TLS para o Postgres do DW, com um role só leitura por serviço consumidor. Não abrimos isso sem um consumidor concreto. Diga no md de volta se há algum.

### 4.7 O que NÃO fazer

- Não publicar porta do proxy no host nem abrir regra nova na security list do Mekaverso para entrada.
- Não mexer em container, rede ou volume existente, fora a rota nova no Caddy de borda.
- Não guardar resposta do DW (sem cache, sem log de corpo): há dado de pessoa (alocação, horas).
- Não criar usuário nem dar permissão a ninguém além da tabela da seção 4.3.
- Não versionar chave privada, certificado de cliente nem `.env` no git de vocês.

---

## 5. Como testar antes de a VM do DW existir

A VM do DW ainda vai ser criada. Para não depender dela:

1. Suba um upstream falso na rede de vocês (ex.: `traefik/whoami`, multi-arch) atrás de um TLS autoassinado com exigência de certificado de cliente, e aponte `MEKA_DW_UPSTREAM` para ele.
2. Critérios de pronto, todos com evidência (comando e saída) no md de volta:

| # | teste | esperado |
|---|---|---|
| T1 | abrir o endereço sem sessão | redireciona para o login do Mekaverso e volta ao DW depois |
| T2 | logado, sem `view_meka_dw` | 403 com a página de pedido de acesso |
| T3 | logado, com `view_meka_dw` | o `whoami` mostra os `X-Meka-User-*` certos e **nenhum** cookie do Mekaverso |
| T4 | `curl -H 'X-Meka-User-Email: falso@x.com'` logado | o upstream recebe o e-mail da sessão, não o falso |
| T5 | upstream parado | 503 com a página de "em migração" |
| T6 | `GET /_proxy/health` sem login | `200 ok` |
| T7 | WebSocket pelo proxy (ex.: `websocat`) | conecta e troca mensagem |
| T8 | `docker inspect` do proxy | sem porta publicada no host, `restart` configurado, arquitetura `arm64` |

3. Depois, troque `MEKA_DW_UPSTREAM` para `meka-dw.mekatronik.com.br:443` e deixe o proxy devolvendo 503 até avisarmos que o DW subiu. O teste ponta a ponta com o DW real fazemos juntos.

---

## 6. Fases

| fase | quem | o quê |
|---|---|---|
| 1 | vocês | proxy com upstream falso, testes T1 a T8, md de volta com o CSR e o IP de saída |
| 2 | nós | VM do DW na OCI, CA, certificado do servidor, certificado de cliente assinado entregue a vocês, DNS `meka-dw.mekatronik.com.br` |
| 3 | vocês | instalar o certificado de cliente e o `ca.crt`, apontar para o upstream real |
| 4 | juntos | teste ponta a ponta com uma pessoa real de cada permissão |
| 5 | nós, depois | migração da VM do DW para a tenancy Mekatronik: muda só DNS e o IP liberado; o proxy não muda |

---

## 7. Perguntas para responder no md de volta

| # | pergunta |
|---|---|
| P1 | Qual opção de endereço (A ou B da seção 4.2) e por quê. |
| P2 | Como ficou a autenticação (seção 4.3) e qual endpoint do Mekaverso o proxy consulta. |
| P3 | IP público **de saída** da VM do Mekaverso (é o que vamos liberar). Ele é reservado (não muda no reboot)? |
| P4 | A revisão de arquitetura do Mekaverso muda algo disso (sair de VM única, k8s, outra borda)? Quando? |
| P5 | **Direção inversa:** o Meka DW hoje lê MMGP e VoE (módulos do Mekaverso). Qual é o jeito certo de o DW ler dados do Mekaverso na nuvem: role só leitura numa réplica, API com identidade de serviço (o mesmo jwt-bearer pedido pelo Result Monitor em 22/10), export agendado? Só a recomendação, sem implementar. |
| P6 | Algum serviço do Mekaverso quer ler marts do DW (seção 4.6)? |
| P7 | Há restrição do stack de vocês que a gente deva respeitar do lado do DW (nome de cabeçalho, CSP, tamanho de cookie, iframe)? |

---

## 8. Modelo do md de volta

Salve como `meka-dw-proxy-retorno.md` e mande para o Hugo. Preencha tudo; o que não se aplica, escreva "não se aplica" e o motivo.

```markdown
# meka-dw-proxy: o que foi criado e como acessar

Data: <dd/mm/aaaa>  ·  Autor: <pessoa> via <agente>  ·  Versão do stack do Mekaverso: <commit/tag>

## 1. O que foi criado
| item | valor |
|---|---|
| container | nome, imagem:tag, digest, arquitetura |
| arquivo de definição | caminho no repositório de vocês (compose/manifest) e commit |
| rede(s) Docker | nome |
| rota na borda | trecho do Caddyfile (ou equivalente), sem segredo |
| permissões criadas no governance | nomes e descrição |
| quem recebeu cada permissão | lista |
| variáveis de ambiente | nomes e valores não secretos; segredos só pelo nome |

## 2. Como acessar
- URL para pessoas: <...>
- Saúde: <...>/_proxy/health  ·  Upstream: <...>/_proxy/upstream
- Como pedir acesso (quem concede view_meka_dw e onde): <...>

## 3. Contrato entregue ao DW
- Cabeçalhos efetivamente enviados (nome → origem do valor): <...>
- Cabeçalhos removidos antes de repassar: <...>
- Prefixo de caminho (se opção B): <...>

## 4. Canal proxy → DW
- IP público de saída da VM do Mekaverso: <...>  (reservado? sim/não)
- CSR do certificado de cliente (PEM, só o CSR):
  -----BEGIN CERTIFICATE REQUEST-----
  ...
  -----END CERTIFICATE REQUEST-----
- Onde o proxy espera o certificado assinado e o ca.crt (caminho na VM, permissões): <...>

## 5. Testes T1 a T8
| # | comando/ação | resultado observado | ok? |

## 6. Respostas P1 a P7

## 7. Operação
- Como reiniciar, ver log, desligar só o proxy: <comandos>
- Como desfazer tudo (rollback): <passos>
- Consumo medido (RAM/CPU em repouso): <...>

## 8. O que ficou pendente ou diferente do pedido
```

---

## 9. Contato

Dúvida que trave o trabalho: pergunte ao Hugo antes de improvisar. Dúvida que não trave: decida, registre na seção 8 do md de volta e siga.
