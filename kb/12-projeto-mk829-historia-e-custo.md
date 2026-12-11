# 12 · O projeto MK829: história, horas, custo e o que virou ativo da casa

*Unificado em 11/12/2026* a partir da KB que vivia na branch `dev-hugo` (capítulos 00, 03, 04 e 05 de
lá, montados em 06/09/2026 e alimentados pelas ingestões de e-mail e WhatsApp de 24/09 a 16/11/2026). Os
capítulos 00 a 10 cobrem o **ambiente**; este cobre o **projeto** como investimento da casa. O que era
pendência lá e ficou resolvido pela KB técnica virou frase afirmativa aqui; o que segue aberto está no
[10 §D](10-pendencias.md).

## Projeto encerrado, ambiente vivo

São duas coisas com o mesmo nome:

- **O projeto MK829** (centro de custo no Flowup, janela de investimento) **fechou em setembro/2026**, no
  prazo. O Wollace foi realocado em 01/09/2026 para o MK903 (M. Dias Branco SAP APM), em part-time, e
  seguiu sustentando o DW.
- **O Meka DW** (o ambiente) **está em produção desde maio/2026** e a Gestão depende dele para o Power BI.
  Em 11/12/2026 virou **ferramenta oficial da Mekatronik**, com a migração para a nuvem aprovada pela
  diretoria ([11](11-migracao-nuvem.md)).

## Linha do tempo do projeto

| quando | o quê | fonte |
|---|---|---|
| 03/02/2026 | "Reunião Datawarehouse": Hugo apresenta Airflow, OpenMetadata e dbt contra as limitações do CronSQL; José Almeida mostra uma infraestrutura de DW já construída. A ligação com o MK829 é do roteamento da ingestão (ver [10 §D](10-pendencias.md)) | e-mail, thread 1856126130398270797 |
| 24/03/2026 | kickoff: evoluir a infraestrutura de dados de Gestão e Processos e reduzir o uso de planilhas. Fases: inicial (1 mês), intermediária (2), ajustes (2), final (1, com o executor livre para outros projetos) | WhatsApp, grupo MK829 - MK839 - MK840, 2026-03-24 |
| 25/03/2026 | TAP emitido (`MK2603240938_HF_R01_MEKATRONIK_TAP_MEKA DW.pdf`), com mais duas composições (gestão e cyber); *inferência pelo nome do grupo:* MK839 e MK840 | WhatsApp, 2026-03-25 |
| 09/04/2026 | primeiro commit | git |
| 15/04/2026 | Entrega 01: gateway do Power BI no servidor acessando o PostgreSQL | e-mail, thread 1862559850459943952 |
| 28/05/2026 | Entrega 3: Airflow e dbt; decisão de levar as transformações pesadas do Power Query para o dbt | e-mail, thread 1866459286671535771 |
| 04 e 08/06/2026 | entrega 4 do produto de dados 1: tabelas `mart_*` no `.pbix`, escopo de dados e modelo, não de visual | WhatsApp, 2026-06-04 e 2026-06-08 |
| 18/06/2026 | OpenMetadata com domínio Meka-DW, owner MKADMIN, tier e descrições | WhatsApp, 2026-06-18 |
| 09/07 e 22–23/07/2026 | entrega 5 (treinamento); portal no ar para o Hugo em 09/07 e lançado para a Gestão em 23/07 | WhatsApp, 2026-07-09; e-mail, threads 1871447900068149394 e 1871536062366461551 |
| 22/07/2026 | DRE e as planilhas de gestão entram na linha principal; plataforma Pulse adiada | e-mail, thread 1871447900068149394 |
| 01/09/2026 | Wollace realocado para o MK903; fim da janela do MK829 | `flowup/feedback-mensal/frentes.json` |
| 14/10/2026 | validação do "Produto de dados 06" (remarcada de 08/10) | e-mail, threads 1878333610353397433 e 1878571786581832325 |
| 12–13/11/2026 | VM cai; a Gestão fica sem BI e cobra solução estrutural. Discussão PC da Meka x datacenter x nuvem | WhatsApp, 2026-11-12 e 2026-11-13 |
| 11/12/2026 | diretoria aprova a nuvem e o Meka DW como ferramenta oficial | [11](11-migracao-nuvem.md) |

## Horas e pessoas

Flowup, apuração por mês-calendário (`~/flowup/resultados-mes/resultado-devops-mes-2026-*.json`, campo
`equipe[].projetos_mk.MK829`):

| mês | total | quem |
|---|---:|---|
| 03/2026 | 41,75 | Wollace 34,0 · Hugo 7,75 |
| 04/2026 | 154,83 | Wollace 149,33 · Hugo 5,5 |
| 05/2026 | 141,50 | Wollace 138,5 · J. Roberto 2,5 · Hugo 0,5 |
| 06/2026 | 148,50 | Wollace 146,0 · J. Roberto 2,5 |
| 07/2026 | 152,50 | Wollace 150,5 · Hugo 2,0 |
| 08/2026 | 167,83 | Wollace 166,33 · Hugo 1,5 |
| 09/2026 | 10,00 | Wollace 10,0 |
| **soma** | **816,91** | |

Há outros recortes (753 h, 784,7 h, 812 h) e nenhum foi fixado como oficial: [10 §D1](10-pendencias.md).
**Para qualquer número de horas, a fonte é a skill `flowup`**, não esta tabela.

Receita: **R$ 0,00**. Era investimento interno com janela definida.

## Por que o MK829 mexe na contabilidade

O MK829 é o único centro de custo em `MK_INTERNOS` no Flowup (`flowup/feedback-mensal/coleta.py`):

1. **Fica fora da disponibilidade para projetos faturável.** Hora em MK829 é hora em MK, mas não vendável.
2. **O custo do Wollace até agosto/2026 era investimento, não custo do segmento.** Reclassificar tira
   custo direto e reduz a base de folha do rateio. A pendência está aberta: [10 §D2](10-pendencias.md).

## O que o projeto entregou

O que as primeiras versões da KB local tratavam como dúvida ("~800 horas, 58 KB de artefato") está
resolvido: o trabalho estava no GitHub e na VM, não no clone antigo. O MK829 entregou o pipeline inteiro
descrito nos capítulos [00](00-visao-geral.md) a [08](08-portal-meka-dw.md): ingestão de cronogramas,
alocação, Flowup, Agiliza, MMGP (e VoE até jun/2026), dbt em camadas, catálogo no OpenMetadata, Power BI,
Planilha de Gestão e o portal. A branch `chlorum-novos-modelos-dbt` é de outro contexto (modelos do
dashboard de produção da Chlorum, commit do Cauê de 21/05/2026) e não faz parte do DW.

## O que virou ativo da casa

| ativo | onde | situação |
|---|---|---|
| Padrão de nomenclatura de DW | [`padrao_nomenclaturas.md`](../padrao_nomenclaturas.md) | genérico, vale para qualquer projeto de dados; cópia no acervo do site em `~/site-industrial-devops/03-arquitetura-e-stack/padroes-uns/`, **na pasta errada** (pendência 8f da KB do site). Mexa aqui, na origem |
| Manual do Airbyte | [`airbyte.md`](../airbyte.md) | passo a passo Sheets ↔ Postgres e troubleshooting; o Fluxo 2 foi aposentado ([06](06-consumo-power-bi-e-sheets.md)) e a nuvem nasce sem Airbyte |
| Playbook publicado sozinho | `playbook.html` + `.github/workflows/deploy.yml` | template de documentação navegável no GitHub Pages; copiado como case para `~/site-industrial-devops/06-cases/mekatronik-dw/` em 11/08/2026 |
| Query de horas úteis por dia | [`queries/dataset_apontamentos_diario.sql`](../queries/dataset_apontamentos_diario.sql) | regra de feriado, meio-expediente e normalização de `MKxxx`; vale como referência de regra, não como fonte. Duas limitações no cabeçalho: ~40 pessoas com `horas_uteis = 0` (join por nome) e `'N/D'` para quem não está no `BANCO_COLABORADORES` |
| Desenho de sincronização Postgres → Sheets | `handover (1).md` (fora do git) e a DAG `sheets_planilha_gestao` | substituiu o Airbyte → Sheets ([06](06-consumo-power-bi-e-sheets.md)) |

## Fontes deste capítulo fora do repositório

`~/flowup/feedback-mensal/frentes.json` (blocos `MK829`, `wollace_meka_dw`, `despesas.wollace_ate_agosto`),
`~/flowup/resultados-mes/*.json`, `~/flowup/feedback-mensal/coleta.py`, `~/site-industrial-devops/` (case e
`DADOS-FLOWUP.md`), as ingestões de e-mail (24/09, 07/10, 14/10/2026) e de WhatsApp (11/11 e 16/11/2026).
O histórico completo daquela KB está no git da `dev-hugo` (commit `770a654` e anteriores).
