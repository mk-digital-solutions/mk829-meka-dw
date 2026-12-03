# 01 · Arquitetura e ambiente

> Tudo aqui está no **passado**. Não há garantia de que a VM, o container ou o
> Airbyte ainda existam — nenhuma fonte desta pasta registra desmobilização, e
> nenhuma registra que continua de pé. **Confirme antes de assumir qualquer
> coisa como viva.**

## A infraestrutura, como documentada

| camada | o que era | fonte |
|---|---|---|
| Servidor físico | "Mekatronik" (servidor da casa) | `readme.md` |
| SO do host | Windows Server 2025 | `readme.md` |
| Virtualização | Hyper-V | `readme.md` |
| VM | Linux Debian | `readme.md` |
| IP da VM | **192.168.0.168** | `readme.md`, `playbook.html` |
| Hostname do Postgres no Airbyte | `Meka-dw` | `airbyte.md`, `playbook.html` |
| Banco | PostgreSQL 14 em Docker, container `postgres_db`, porta 5432 exposta no host | `docker-compose.yaml` |
| Ingestão | Airbyte OSS, instalado via `abctl` sobre **K3S** | `readme.md`, `playbook.html` |

**Rede interna 192.168.0.x — não há VPN, túnel ou acesso externo documentado.**
Se o ambiente for reativado, presuma que só se chega nele de dentro da rede da
Mekatronik.

## O `docker-compose.yaml` — leia antes de rodar

O arquivo provisiona um único serviço: `postgres:14`, banco `mkdw_db`, usuário
`admin`, volume nomeado `db_data`, `restart: always`, porta **5432 publicada no
host** (sem bind em 127.0.0.1 — qualquer máquina da LAN alcançava o banco).

**Dois problemas conhecidos, ambos ainda presentes no arquivo:**

1. 🔴 **O arquivo contém marcadores de conflito de merge não resolvidos**
   (`<<<<<<< HEAD` / `=======` / `>>>>>>> 848108c1…`) no bloco
   `POSTGRES_PASSWORD`. **Ele não é um YAML válido — `docker compose up` falha.**
   Está assim desde 15/04/2026 e nunca foi corrigido. Se você for reaproveitar
   este compose, resolver o conflito é o passo zero.
2. 🔴 **Senha do Postgres em texto plano** no lado `HEAD` do conflito, e
   portanto **no histórico do repositório publicado no GitHub**. A senha em si
   não está reproduzida nesta KB de propósito — ela está no arquivo e no
   histórico git. Ver [05-pendencias §4](05-pendencias.md).

O lado correto do conflito é `POSTGRES_PASSWORD: ${PG_PASSWORD}`, lido do
`.env` (que está no `.gitignore` e contém uma única chave, `PG_PASSWORD`).

## O `abctl` — armadilha silenciosa

`abctl` é o instalador oficial do Airbyte. **O arquivo `abctl` desta pasta tem
9 bytes e contém literalmente o texto `Not Found`.** É um download de release
que falhou (404 salvo em arquivo) e foi commitado assim, sem `chmod +x` e sem
ninguém perceber. Ele nunca funcionou.

Consequência prática: **`readme.md` e `playbook.html` descrevem o `abctl` como
um componente do projeto, e ele nunca esteve aqui.** Quem for reinstalar o
Airbyte precisa baixar o binário do repositório oficial do Airbyte, não usar
este arquivo.

## Os dois fluxos Airbyte que existiram

Documentados passo a passo em [`airbyte.md`](../airbyte.md) (o manual completo,
com telas e troubleshooting) e replicados em [`playbook.html`](../playbook.html).

### Fluxo 1 — Google Sheets → PostgreSQL

- Source `google_sheets_MKXXX`, autenticação por **Service Account Key (JSON)**
- Row Batch Size 200
- Destination `postgres_mkdw`, schema `raw_airbyte`, SSL Mode `require`
- Sync **Full Refresh — Overwrite**, a cada 12 h

### Fluxo 2 — PostgreSQL → Google Sheets ("PLANILHA_GESTÃO")

- Volta para uma planilha de gestão, um stream por aba
- Também Full Refresh — Overwrite, a cada 12 h

⚠️ **Full Refresh — Overwrite nos dois sentidos.** Edição manual, tanto na
tabela do Postgres quanto na planilha de gestão, é apagada no próximo sync. Isso
está avisado em ambos os documentos e é a pegadinha número um do desenho.

⚠️ **O Fluxo 2 fecha um ciclo Sheets → Postgres → Sheets.** Se alguma planilha
de origem do Fluxo 1 for também destino do Fluxo 2, o desenho tem um laço. Nada
nas fontes diz se isso chegou a acontecer — mas é o primeiro lugar onde eu
olharia se alguém relatar "a planilha zerou sozinha".

## O que as atas de reunião acrescentam (ingestão de e-mail, 24/09/2026)

As atas abaixo foram geradas automaticamente (Gemini, Google Meet) e trazem o
aviso de que "podem conter erros". Nada daqui foi verificado no ambiente.

| o quê | detalhe | fonte |
|---|---|---|
| **Power BI Gateway** | Instalado no servidor da Mekatronik para o Power BI acessar o PostgreSQL. O fluxo de consumo validado era Google Sheets (conta de serviço) → Airbyte → PostgreSQL → Power BI via Gateway | e-mail, thread 1862559850459943952, 15/04/2026 (ata "MK829 - Validação Entrega 01") |
| **Valores nulos no PostgreSQL** | Atribuídos a possível limitação do Airbyte com cadeias complexas de fórmulas nas planilhas de origem. Sem solução registrada na data | idem |
| **Frequência do sync** | Ajustada de 12 h para **1 h**, para testes rápidos. Nenhuma fonte diz se voltou a 12 h; a tabela do Fluxo 1 acima reflete o `airbyte.md` de 09/04 | idem |
| **Cadastro de cronogramas** | Cada cronograma novo era cadastrado **manualmente** no Airbyte, "por enquanto". Levantou-se a necessidade de mapear os links dos cronogramas no PostgreSQL, com a API do Airbyte como possível futuro produto de dados | idem |
| **Credenciais e treinamento adiados** | Alteração de credenciais e treinamento da equipe adiados para julho/2026, por instabilidade do servidor e pendências de infraestrutura. Nenhuma fonte diz se a alteração aconteceu; a rotação do [05 §4](05-pendencias.md) continua aberta | idem |
| **Requisitos de segurança** | Arquitetura em medalhão com adesão à LGPD, Single Sign-On e autenticação multifator, declarados na apresentação do portal | e-mail, thread 1871447900068149394, 22/07/2026 |
| **Rede "Eng-meka"** | O hub do projeto era acessível ao time de gestão pela rede "Eng-meka". Coerente com a ausência de acesso externo documentado acima | e-mail, thread 1871536062366461551, 23/07/2026 |
| **Licença do Windows Server** | Em 18/09/2026, Wollace marcou a reunião "Tomada de decisão - Licença windows server Meka-DW" para **05/01/2027**, com Hugo e José Almeida. A decisão estava pendente nessa data. *Inferência (do convite):* o host Windows Server não tinha sido desmobilizado até 18/09, e a questão do licenciamento sobrevive ao encerramento do MK829 | e-mail, thread 1876667899637299617, 18/09/2026 |

## O que o WhatsApp acrescenta (ingestão de WhatsApp, 11/11/2026)

Conversas do Hugo com o Wollace e com a equipe. Item marcado "(áudio)" veio de
transcrição automática.

| o quê | detalhe | fonte |
|---|---|---|
| **Roteiro da validação de 15/04** | Mostrar o Airbyte e o banco (via DBeaver) instalados no Meka-DW; os fluxos de entrada dos "160 e poucos" cronogramas para o Postgres; o fluxo de saída da tabela de cronogramas para uma planilha de teste e só depois para a nova planilha de gestão, com as dificuldades (formatação, `INDIRECT`, valores null); e o Power BI Web com o gateway e um modelo semântico de testes configurados | WhatsApp, 55-81-98715-1261-151261, 2026-04-15 |
| **Valores null: o detalhe** | A hipótese do Wollace (áudio): a aba de entregas dos cronogramas referencia células com fórmulas encadeadas (um PROCX cujo valor procurado também é fórmula), e a extração às vezes não resolve o valor a tempo; por isso o dado ora chega certo, ora null. Ele esclareceu que o Airbyte lê o valor já calculado na célula, não a fórmula. Sem solução registrada na conversa | WhatsApp, 55-81-98715-1261-151261, 2026-04-15 |
| **Segmentação de rede** | Hugo Carvalho segmentava as VLANs para um mínimo de segurança, e o SSH no `meka-dw` foi barrado "por enquanto" | WhatsApp, mk-interno---ind-dataops-272812, 2026-06-08 |
| **Power BI Desktop travando** | O Power BI Desktop passou a travar com o Power Query em algumas colunas grandes; Wollace priorizou o OpenMetadata enquanto isso | WhatsApp, 55-81-98715-1261-151261, 2026-06-18 |
| **Monitorar performance** | Hugo (áudio): monitorar a saúde do banco e da máquina (CPU, RAM, I/O de disco), porque uma amostra de 10 a 20 linhas no laboratório engana e o volume real trava. Wollace respondeu que até então estava estável | WhatsApp, 55-81-98715-1261-151261, 2026-06-18 |
| **Plano de DNS interno** | O DHCP do pfSense entrega o DNS interno 10.10.0.1 e o domínio `mekatronik.local` (o DNS local já estava em produção). Plano de split DNS: `dw.mekatronik.com.br` apontando, por CNAME `meka-dw`, para o IP interno, com certificados Let's Encrypt por desafio DNS-01, para publicar aplicações internas em HTTPS sem expô-las na internet. Nenhuma fonte diz se foi implantado. O IP usado no exemplo diverge dos desta KB: ver [05 §5](05-pendencias.md) | WhatsApp, hugo-carvalho-mk-757805, 2026-07-09 |
| **Windows Server em avaliação** | O host rodava Windows Server em período de avaliação, com expiração em **22/09/2026**. Em 26/08 Wollace propôs o rearme (comando PowerShell, possível uma única vez, +180 dias, até março/2027) em vez de formatar, e formatar em março se a licença não chegasse. Hugo aprovou e pediu para rodar em 19 ou 20/09, para ter margem de plano B | WhatsApp, 55-81-98715-1261-151261, 2026-08-26 |
| **Rearme executado** | Em **18/09/2026** Wollace avisou que fez o procedimento e a contagem resetou: mais 6 meses. Hugo pediu um lembrete para dali a 3 a 4 meses decidir o que fazer. *Inferência (das datas):* o lembrete é a reunião "Tomada de decisão - Licença windows server Meka-DW" de 05/01/2027, convidada no mesmo dia (tabela acima) | WhatsApp, 55-81-98715-1261-151261, 2026-09-18 |

## A publicação do playbook

`.github/workflows/deploy.yml` publica **`playbook.html` como `index.html` no
GitHub Pages** a cada push em `main`. Repositório:
`github.com/mk-digital-solutions/mk829-meka-dw`.

**Isso significa que o playbook é (ou foi) público na web.** Ele não contém
senha nem URL de planilha — verifiquei —, mas contém o IP interno
`192.168.0.168`, a topologia do servidor e os nomes dos sistemas internos da
casa (Flowup, Agilizatronik, MMGP, VOE). Se o Pages ainda estiver ligado, vale
decidir se isso deve continuar público.
