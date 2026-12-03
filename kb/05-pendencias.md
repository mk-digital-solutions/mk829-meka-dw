# 05 · Pendências, divergências e o que precisa de decisão

Projeto encerrado ainda tem cauda. Estas são as pontas soltas — divergências
entre fontes ficam registradas com **as duas versões**, não resolvidas no chute.

---

## 1. 🟡 Quantas horas o MK829 consumiu? Três números diferentes

| valor | fonte | o que exatamente mede |
|---|---|---|
| **753 h** | apuração da sessão de set/2026 (Flowup, ano fiscal) | horas no ano fiscal — janela e recorte não registrados aqui |
| **784,7 h** | `flowup/feedback-mensal/frentes.json` → `wollace_meka_dw.base` | **só as horas do Wollace**, jan–ago/2026 (13,3% das 5.916,4 h do segmento) |
| **812 h / 2 pessoas** | `site-industrial-devops/.../DADOS-FLOWUP.md`, consulta de 03/09/2026 | portfólio por projeto |
| **816,91 h / 3 pessoas** | soma mês a mês de `flowup/resultados-mes/*.json`, mar–set/2026 | todo mundo, mês-calendário, incluindo os 10 h de set |

**São recortes diferentes, não necessariamente contradição** — 784,7 é só o
Wollace até agosto; 816,91 é todo mundo até setembro. Mas **753 não se explica
por nenhum dos recortes acima**, e 812 × 816,91 diverge em 5 h (a consulta do
site é de 03/09, antes de fechar setembro).

**Decisão do Hugo:** fixar qual número é o oficial antes de citá-lo em qualquer
peça externa. Todos são defensáveis; usar dois em documentos diferentes não é.

---

## 2. 🔴 A pendência contábil — a mais cara, e está aberta

Registrada em `flowup/feedback-mensal/frentes.json` →
`despesas.wollace_ate_agosto`:

- **O quê:** até o fim de agosto/2026 o custo do Wollace era **investimento da
  empresa (Meka DW)**, não custo do segmento DevOps.
- **Efeito duplo:** reclassificar tira **custo direto** do segmento **e** reduz a
  **base de folha**, que é a base do rateio. Os dois efeitos somam.
- **Magnitude estimada:** **R$ 30.000** — `status: "mecanismo confirmado,
  magnitude a apurar"`.
- **Identificável no sistema hoje: apenas R$ 8.262,55** — pessoal variável
  R$ 7.343,00 + pessoal fixo R$ 468,00 + informática R$ 451,55.
- **Efeito no rateio se a folha dele sair: R$ 7.607,00.**
- 🔴 **O bloqueio:** *"R$ 143.996 da folha do segmento (56% do total) está
  lançada SEM colaborador atribuído. O salário do Wollace está dentro desse
  bolo, então o sistema não consegue isolar o custo dele hoje."* **Atribuir esse
  bolo é o pré-requisito da análise.**

Um segundo bloco do mesmo arquivo (`wollace_meka_dw`) dá o cálculo por rateio de
horas, com **duas leituras**: **conservadora R$ 30.507,76** (só as horas no
MK829) e **cheia R$ 39.877,42** (todas as horas dele). Status: *"A CONFIRMAR se
o financeiro já retirou."*

**Ação:** confirmar com o financeiro. Enquanto os R$ 143.996 não tiverem
colaborador atribuído, o número exato não sai do sistema.

**O que o WhatsApp acrescenta (ingestão de WhatsApp, 11/11/2026):** em 25/08
Hugo registrou no grupo da equipe que o custo do Wollace deveria estar sendo
repassado à Gestão e não estava, saindo do resultado do segmento (WhatsApp,
mk-interno---ind-dataops-272812, 2026-08-25). Em 11/09 levou a dúvida à
Controladoria (Cris Lira Trité): o custo já saiu do segmento? (WhatsApp,
cris-lira-trité-437041, 2026-09-11). A resposta, em 14/09, foi que o caminho é
**abrir um Agiliza para o financeiro** fazer a modificação na fonte, dizendo
para qual centro de custo o valor deve ir e quem autorizou, com o print da
validação (WhatsApp, cris-lira-trité-437041, 2026-09-14). Nenhuma fonte desta
KB diz se esse Agiliza foi aberto.

---

## 3. 🔴 ~800 horas, 58 KB de artefato — o descasamento

Este é o achado central desta KB, e ele precisa ser dito sem rodeio:

**Um desenvolvedor em dedicação praticamente integral de abril a agosto/2026
deixou, nesta pasta, 10 arquivos e 58 KB — dos quais 51 KB são documentação e
apenas 5,6 KB são código (uma única query SQL, não commitada).**

Não há nesta pasta: um único modelo `stg_`/`int_`/`mart_`/`dim_`/`fct_`, um
projeto dbt, um dump ou DDL do banco, um export de configuração do Airbyte, um
`.pbix` ou qualquer artefato de BI, um script de carga, um teste.

**Três hipóteses, nesta ordem de probabilidade:**

1. **O trabalho está no GitHub e nunca foi trazido para cá.** É a hipótese mais
   forte: `origin/main` está à frente desde 29/05, com último fetch em 23/07, e
   existe a branch remota **`chlorum-novos-modelos-dbt`** — cujo nome é
   literalmente "novos modelos dbt". **Verificar isto é a primeira coisa a
   fazer.** Repo: `github.com/mk-digital-solutions/mk829-meka-dw`.
2. **O trabalho está no ambiente, não no repositório** — configuração do Airbyte
   (que vive no `.airbyte/`, ignorado pelo git), objetos criados direto no
   Postgres da VM 192.168.0.168, planilhas do Google. Nesse caso, **desligar a VM
   apaga o projeto.**
3. **As horas foram majoritariamente de operação, aprendizado e configuração**,
   não de produção de artefato versionável.

**As três exigem a mesma ação:** olhar o remoto e olhar a VM **antes** de dar o
MK829 por documentado. Ver [03-o-que-sobrou.md](03-o-que-sobrou.md).

---

## 4. 🔴 Senha do PostgreSQL exposta no histórico do repositório

O `docker-compose.yaml` tem um conflito de merge não resolvido, e o lado `HEAD`
carrega o `POSTGRES_PASSWORD` **em texto plano**. O commit de 09/04/2026
("Added .env interaction with docker compose") trocou o literal por
`${PG_PASSWORD}`, mas **o literal continua no histórico do git** — e o
repositório está no GitHub.

**A senha não foi copiada para esta KB de propósito.** Ela está no arquivo e no
histórico.

**Ação:** se o banco `mkdw_db` ainda existir em qualquer lugar, **rotacionar a
senha**. Reescrever histórico não é necessário se a senha for trocada — e é o
caminho mais seguro. Decidir também se o repositório e o GitHub Pages devem
continuar publicados.

---

## 5. 🟡 Dois IPs para o mesmo banco

| IP | fonte |
|---|---|
| **192.168.0.168** | `readme.md` e `playbook.html` — "IP da VM" |
| **192.168.0.156** | cabeçalho de `queries/dataset_apontamentos_diario.sql` — *"Fonte: banco postgres @ 192.168.0.156"* |
| **192.168.0.25** | WhatsApp, hugo-carvalho-mk-757805, 2026-07-09: Hugo, no plano de split DNS, desenha `dw.mekatronik.com.br` → CNAME `meka-dw` → `192.168.0.25`, apresentado como "algo do gênero" (pode ser só exemplo). Acrescentado na ingestão de WhatsApp de 11/11/2026 |

O SQL é **duas semanas mais recente** que o readme (30/04 × 16/04). Duas
leituras possíveis, e nenhuma fonte decide entre elas: **(a)** a VM mudou de IP e
o readme ficou desatualizado; **(b)** são duas máquinas — a do DW e uma réplica
do Flowup. `192.168.0.156` não aparece em nenhum outro arquivo de nenhum projeto
do `~/`.

**16/11/2026 (ingestão de WhatsApp):** em 13/11/2026 o Wollace descreveu a configuração atual da VM
`meka-dw` com **eth0 fixo em `192.168.0.157`** e eth1 desligada (rede 10.10) (WhatsApp,
mk829---mk839---mk840---mekatronik---meka-dw-918753, 2026-11-13). É um quarto IP; vale a leitura (a),
a VM mudou de IP, ao menos para a máquina de hoje. Ver [01](01-arquitetura-e-ambiente.md).

---

## 6. 🟡 O `docker-compose.yaml` está quebrado desde 15/04/2026

Marcadores de conflito no arquivo ⇒ **não é YAML válido** ⇒ `docker compose up`
falha. Ficou assim quase cinco meses sem ninguém corrigir — o que sugere que
**ninguém subiu o ambiente a partir deste clone depois de abril**.

Não corrigi o arquivo: a regra desta KB é não editar arquivo do projeto. Mas é
correção de um minuto, se o ambiente voltar a ser usado.

---

## 7. 🟡 `queries/` nunca foi versionado

`queries/dataset_apontamentos_diario.sql` não está no índice do git. Existe só
neste disco. **Se esta pasta for apagada, ele some.** É o artefato de código mais
avançado do projeto — vale um commit, ou pelo menos uma cópia em lugar seguro.

---

## 8. 🟡 O readme e o playbook estão escritos no presente

Ambos dizem "o projeto **está sendo executado**" e listam "**Próximos Passos**"
que nunca aconteceram (APIs, conector MySQL do Flowup, modelagem, dbt, Power BI).
Lidos hoje, **descrevem um projeto vivo que não existe mais** — e o `readme.md` e
o `playbook.html` foram copiados nesse estado para o acervo do site
(`site-industrial-devops/06-cases/mekatronik-dw/`), de onde podem sair para um
deck comercial.

**Decisão:** ou marcar os originais como encerrados, ou garantir que quem usar o
case saiba disso. Este `CLAUDE.md`/`kb` é a rede de segurança enquanto isso não
for feito.

---

## 9. 🟢 Sem pendência: o Meka Strategy nunca foi fonte prevista

Registro explícito para evitar retrabalho: **nenhuma fonte desta pasta menciona
o Meka Strategy** como origem de dados do DW. O financeiro entraria pelo Flowup
(`flowup_despesas`). Se alguém propuser "o DW já puxava do Meka Strategy", está
enganado.

---

## 10. 🔴 dbt, Power BI e entregas: a KB diz "nunca aconteceram", as atas dizem outra coisa

*Aberta na ingestão de e-mail de 24/09/2026.*

| versão | o que diz | fonte |
|---|---|---|
| **KB** | O readme e o playbook listam dbt, modelagem e Power BI como "Próximos Passos" que **nunca aconteceram** (§8 acima); "só o `raw_airbyte` tem evidência de ter existido" ([02](02-modelo-de-dados.md)); nenhuma fonte diz que houve dashboard entregue ou consumo; "o que existe documentado é a infraestrutura, o padrão e o desenho" ([00](00-visao-geral.md)) | `readme.md`, `playbook.html`, `padrao_nomenclaturas.md` e o inventário da pasta local ([04](04-indice-fontes.md)) |
| **E-mail** | 15/04: validação da **Entrega 01**, com Power BI Gateway instalado no servidor para acessar o PostgreSQL. 28/05: validação da **Entrega 3**, "implementação de Airflow e dbt permite automação e organização de fluxos", OpenMetadata centraliza a documentação, e **decisão** de migrar as transformações pesadas do Power Query para modelos dbt no PostgreSQL; o grupo desenvolveria o modelo de transformações do **dashboard de faturamento** para a entrega seguinte. 22/07 e 23/07: portal lançado ([03](03-o-que-sobrou.md)) | e-mail, thread 1862559850459943952, 15/04/2026; thread 1866459286671535771, 28/05/2026; threads 1871447900068149394 e 1871536062366461551, 22 e 23/07/2026 |
| **WhatsApp** (ingestão de 11/11/2026) | 26/05: Wollace pede reunião para mostrar "os avanços das transformações dos dados do meka-DW". 04/06: ele carregava no `.pbix` os dados "que transformamos e armazenamos no postgres", na **entrega 4 do produto de dados 1** ([00](00-visao-geral.md)). 08/06: "já importei as **tabelas mart** pro arquivo .pbix". 18/06: OpenMetadata ligado ao banco, mostrando para **cada tabela mart** linhas, colunas e tamanho de forma dinâmica (variando com as execuções do Airbyte e das DAGs do Airflow), com domínio "Meka-DW", owner "MKADMIN", camada de criticidade conforme o uso da Gestão e descrição de tabelas e colunas. 09/07: projeto na **entrega 5** (treinamento), portal no ar ([03](03-o-que-sobrou.md)) | WhatsApp, 55-81-98715-1261-151261, 2026-05-26, 2026-06-04, 2026-06-18 e 2026-07-09; mk-interno---ind-dataops-272812, 2026-06-08 |

Há ainda convites de agenda para Entrega 1 a 4 e para "Produto de dados 02" e
"Pré-Validação Produto de dados 02 e 03", sem conteúdo além da data (e-mail,
lote de 2026-04 a 2026-08). E um convite do Wollace Dantas ao Hugo e à Vanessa
Barbalho para **"Validação - Produto de dados 06 - MK829"**, quinta, **08/10/2026,
14h às 15h** (e-mail, thread 1878333610353397433, 06/10/2026): há validação de
entrega marcada depois do "encerrado em set/26" do índice global. Em 09/10 o Wollace
remarcou para **quarta, 14/10/2026, 15h às 16h** (e-mail, thread 1878571786581832325).

**Não resolvido aqui.** As atas são geradas automaticamente e registram decisão e
intenção, não artefato: nenhuma diz que o dashboard de faturamento foi entregue.
*Inferência (das datas):* o fetch que trouxe a branch `chlorum-novos-modelos-dbt`
é de 29/05/2026, um dia depois da ata que decide migrar para dbt, o que reforça a
hipótese 1 do §3. **Ação:** a mesma do §3, olhar o GitHub (e o portal, se ainda
estiver de pé) antes de dizer o que o MK829 entregou.

---

## 11. 🟡 Quando o Meka DW começou, e com quem

*Aberta na ingestão de e-mail de 24/09/2026.*

| versão | o que diz | fonte |
|---|---|---|
| **KB** | Janela **mar/2026 → set/2026**; um executor, Wollace (~95% das horas), com Hugo como arquiteto; primeiro commit em 09/04/2026 | `flowup/feedback-mensal/frentes.json`, `flowup/resultados-mes/*.json`, metadado do `.git/` ([00](00-visao-geral.md), [04](04-indice-fontes.md)) |
| **E-mail** | Em **03/02/2026**, na "Reunião Datawarehouse", Hugo apontou as limitações do CronSQL em controle e monitoramento de execuções e apresentou Airflow, OpenMetadata e dbt (grafado "DB3" no resumo automático); **José Almeida apresentou a infraestrutura já construída** da plataforma de Data Warehousing, e os itens de ação eram de capacitação de Lucas Tejo Sena em dbt e Airflow | e-mail, thread 1856126130398270797, 03/02/2026 (resumo automático do read.ai) |

**Ressalva sobre a atribuição:** a ata de 03/02 não cita "MK829" nem "Meka-DW";
foi ligada a este projeto pelo roteamento da ingestão. O que a sustenta é José
Almeida reaparecer como convidado da reunião sobre a licença do Windows Server do
Meka-DW, em 18/09/2026 (e-mail, thread 1876667899637299617). Duas leituras, e
nenhuma fonte decide: **(a)** o DW teve uma fase anterior a março, não apontada
no MK829 do Flowup; **(b)** a reunião de 03/02 era sobre outra plataforma de DW.
**Ação:** Hugo confirma de memória; se (a), o [00](00-visao-geral.md) ganha a
fase anterior e o §1 ganha mais um recorte de horas.

---

## 12. 🟡 Flowup e VOE: "nunca configurados" ou já no ambiente?

*Aberta na ingestão de WhatsApp de 11/11/2026.*

| versão | o que diz | fonte |
|---|---|---|
| **KB** | No catálogo de fontes, **Flowup** aparece como "❌ listado como próximo passo" e **VOE** como "❌ nunca configurado". O próprio [02](02-modelo-de-dados.md) registra que o schema nativo do Flowup já estava replicado num Postgres (`public`, `192.168.0.156`), fora do `raw_airbyte` | `readme.md`, `playbook.html`, `padrao_nomenclaturas.md`, `queries/dataset_apontamentos_diario.sql` ([02](02-modelo-de-dados.md)) |
| **WhatsApp** | 18/06: Wollace verificou no ambiente "a tabela reportagem do flowup", com mais de 160 mil linhas, estável. 26/05: ele pediu sugestão do Hugo "em relação aos dados do VOE" (a conversa não diz se o VOE chegou a ser carregado) | WhatsApp, 55-81-98715-1261-151261, 2026-06-18 e 2026-05-26 |

**Não resolvido aqui.** O Flowup no ambiente pode ser a mesma réplica em
`public` do [02](02-modelo-de-dados.md) ou uma carga nova; nenhuma fonte decide.
**Ação:** a mesma do §3, olhar o GitHub e o banco antes de corrigir a tabela de
fontes do [02](02-modelo-de-dados.md).

---

## 13. 🟡 Encerrado em setembro ou pausado com o Wollace em part-time?

*Aberta na ingestão de WhatsApp de 11/11/2026.*

| versão | o que diz | fonte |
|---|---|---|
| **KB** | "Encerrado no prazo em setembro/2026", fim de janela; Wollace realocado em 01/09 para o MK903, com "desligamento abrupto em setembro"; "Está terminado. Fale dele no passado" | `flowup/feedback-mensal/frentes.json`, bloco `MK829`; `flowup/resultados-mes/*.json` ([00](00-visao-geral.md)) |
| **WhatsApp** | 26/08 (áudio): Hugo avisa que o projeto novo começa em 01/09 e, "como o projeto vai ser part-time", Wollace ainda poderia contribuir no Meka-DW, e "a gente vai precisar pausar as atividades". O kickoff de 24/03 já previa uma fase final de 1 mês com o executor disponível para outros projetos do segmento. Depois disso, o Wollace ainda executou o rearme do servidor em 18/09 e apresentou o MK829 na reunião de equipe de 16/09 | WhatsApp, 55-81-98715-1261-151261, 2026-08-26 e 2026-09-18; mk829---mk839---mk840---mekatronik---meka-dw-918753, 2026-03-24; mk-interno---ind-dataops-272812, 2026-09-16 |

*Inferência (da transcrição):* o projeto novo veio como "AMD" no áudio; pela data
de 01/09 é provavelmente o MK903 (M. Dias Branco SAP APM) que o [00](00-visao-geral.md)
cita. Junto com os convites de validação de outubro (§10), a leitura "pausa com
contribuição parcial" compete com a de "encerrado". **16/11/2026:** em nov/2026 o ambiente está vivo e em uso: a Gestão depende dele para o BI (Flowup e cronogramas sincronizando para o Power BI) e ficou sem BI quando a VM caiu em 12 e 13/11 (§15). O nome do grupo segue "MK829 - MK839 - MK840". **Ação:** Hugo decide qual
estado vale e, se for pausa, o roteador e o [00](00-visao-geral.md) deixam de
dizer "encerrado".

## 14. 🟡 Só de dentro da rede, ou também pelo Tailscale?

*Aberta na ingestão de WhatsApp de 11/11/2026.*

| versão | o que diz | fonte |
|---|---|---|
| **KB** | "Rede interna 192.168.0.x, não há VPN, túnel ou acesso externo documentado. Se o ambiente for reativado, presuma que só se chega nele de dentro da rede da Mekatronik" | `readme.md` ([01](01-arquitetura-e-ambiente.md)) |
| **WhatsApp** | 08/06: Tailscale em produção na rede da Meka (plano free, 6 usuários, 2 admins, 4 usuários genéricos a organizar), dando acesso à VM e a "tudo dentro da nossa sala", como se fosse presencial. 09/07: Hugo acessou o portal `meka-dw:8090` pelo Tailscale | WhatsApp, mk-interno---ind-dataops-272812, 2026-06-08; 55-81-98715-1261-151261, 2026-07-09 |

**Não resolvido aqui.** O Tailscale é da rede da Meka, não do MK829, e nenhuma
fonte diz se continua ativo. **Ação:** confirmar antes de presumir qualquer um
dos dois caminhos.

---

## 15. 🔴 O Meka DW de hoje: manter no PC da Meka, num datacenter ou em nuvem

*Aberta na ingestão de 16/11/2026.* Decisão de infraestrutura, não de dado.

Em 12/11/2026 a Vanessa Barbalho (Gestão) avisou no grupo do projeto que a Gestão estava **sem BI**
pela instabilidade do Meka DW, que lê como algo estrutural, e pediu reunião com o Wollace, o Hugo e
mais uma pessoa marcada no grupo (não identificada no lote); se não houvesse solução, propôs voltar à metodologia anterior e tentar
de novo a partir de 30/11. Em 13/11 de manhã o **Guilherme Barros** e o **Wollace** recuperaram a VM
("um processo bem delicado"): o Flowup voltou e os cronogramas voltaram a sincronizar; o Wollace
aplicaria a atualização no Power BI. Causas apontadas pelo Guilherme: instabilidade de energia e alto
consumo de recursos (WhatsApp, mk829---mk839---mk840---mekatronik---meka-dw-918753, 2026-11-12 e
2026-11-13; WhatsApp, mk850-mk851---interno---indorama-cyber-834614, 2026-11-13).

As três opções, no resumo do Hugo à Vanessa (13/11):

| opção | quem defendeu | o que se sabe |
|---|---|---|
| seguir com o PC da Meka | Hugo, como razão para estar local: acesso local e VMs futuras (um supervisório, por exemplo) com acesso L2 e L3 aos CLPs da Meka | é o que caiu em 13/11 |
| levar o PC a um datacenter, cuidado por parceiro | proposta inicial do Guilherme, em datacenter próximo interligado à Meka, a conversar com o Renato | sem cotação |
| migrar para nuvem | Hugo prefere Oracle (OCI) a AWS ou Azure, pelo preço; o Guilherme apoia, por crescimento, disponibilidade, segurança, backup automatizado e acesso restrito, e por entrar na política de continuidade de serviços que a Meka quer iniciar em 2027 | cotação do Hugo: **VM.Standard.A1.Flex (ARM Ampere), 4 OCPU, 32 GB, 200 GB, ~R$ 400/mês**, mais R$ 30 a 45/mês de backup do Block Volume, **~R$ 450/mês**, a R$ 5,50 por dólar. O Hugo sobe em 15 min no tenant pessoal dele e migra depois para uma conta institucional da Meka, com janela curta só para o DNS |

Próximo passo combinado: o Guilherme leva a cotação ao Renato e ao Rodolfo para validar com a
diretoria na semana de 16/11. A Vanessa pediu um resumo do que falta definir.

*Nota:* a cotação em ARM contraria a regra do `mkxxx-chlorum-cloud` (x86, nunca ARM, para cliente); lá a
regra é para contrato com cliente, e aqui o uso é interno. Fica para o Hugo confirmar a arquitetura.

**Configuração atual da VM (Wollace, 13/11/2026):** Hyper-V geração 2 (UEFI), **Debian 13**, 10 vCPU
(host i7-12700KF), 20 GB de RAM, 250 GB de disco (65% usado, 79 GB livres) e 12,9 GB de swap, eth0 em
`192.168.0.157` fixo, eth1 desligada (rede 10.10). Na conversa o Hugo estimava 32 GB de RAM, i7 e 100 a 200 GB
de disco; vale o que o Wollace mediu. O Wollace diz que a KB do MK829 atualizada está na branch
`dev-wollace` (não lida nesta ingestão).

