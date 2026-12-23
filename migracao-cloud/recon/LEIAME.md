# Recon de produção do meka-dw

`recon_meka_dw.sh` tira o retrato completo da VM `meka-dw` para montar a cópia na nuvem ([kb/11](../../kb/11-migracao-nuvem.md)).
Ele **só lê**: não sobe, não para e não reinicia nenhum serviço. Serviço parado fica registrado como parado.

## Como rodar

1. A VM precisa estar de pé e com ssh. Se ela caiu, religue pelo Hyper-V e, **antes de qualquer coisa no Airbyte**,
   siga o roteiro "Religar o Airbyte com segurança" do [kb/07](../../kb/07-operacao-e-manutencao.md): sem pausar o
   `workload-launcher`, a fila de syncs atrasados enche a memória em ~2 min e derruba a VM de novo.
2. Da sua máquina (na LAN, ou pelo Tailscale com o nome `meka-dw`):

```bash
scp recon_meka_dw.sh mkadmin@meka-dw:/tmp/ && ssh -t mkadmin@meka-dw 'sudo bash /tmp/recon_meka_dw.sh'
```

3. No fim ele imprime o caminho do pacote. Para trazer:

```bash
scp 'mkadmin@meka-dw:/home/mkadmin/recon/meka-dw-recon_*.tar.gz' .
```

Leva de 10 a 15 min com os dumps. `--sem-dumps` faz só o inventário e os arquivos em ~2 min.
Se o minuto estiver entre :27 e :37, ele espera o :38 antes do dump do DW, para não segurar lock junto com o dbt.

## O que vem no pacote

| pasta | conteúdo |
|---|---|
| `RESUMO.md` | containers, projetos compose, bancos, número de conexões do Airbyte, falhas |
| `queda/` | journal do boot anterior, OOM e erros de kernel, `last -x`: por que a VM caiu |
| `sistema/`, `rede/` | SO, pacotes, systemd, cron, IPs, portas, firewall, DNS, Tailscale |
| `docker/` | inspect de containers, imagens, volumes e redes; compose renderizado de cada projeto; histórico das imagens construídas aqui; últimos logs |
| `dw/` | versão, configuração, schemas, tabelas com tamanho, colunas, comentários, roles, `pg_hba`; `globals.sql`; schema e dump `-Fc` de cada banco |
| `airflow/` | versão, `pip freeze`, DAGs e erros de import, connections, variables e pools exportados, execuções recentes, dump dos metadados |
| `airbyte/` | estado do kind, secrets e configmaps do k8s, `values.yaml`, e em `config/` as fontes, destinos, conexões com catálogo e estado em JSON: é a base para reescrever a ingestão sem Airbyte |
| `openmetadata/` | versão e dump do banco do OM (as descrições que viram YAML) |
| `git/` | cada repositório da VM: status, não rastreados, ignorados e `git diff`, o código de produção fora do git ([kb/10 §0.2](../../kb/10-pendencias.md)) |
| `arquivos/` | tar do home do `mkadmin` (código, `.env`, dags, macros, manutenção, portal, memórias do Claude) e do `/etc`, sem logs, sem dados do kind e sem arquivo acima de 200 MB (a lista dos que ficaram de fora vem junto) |

Fica de fora de propósito: logs do Airflow e do Airbyte, o Temporal e o histórico de jobs do Airbyte (só a
estrutura dessas tabelas vai no dump), as imagens Docker (a VM nova pode ser ARM; o `docker history` e o
`pip freeze` bastam para reconstruir) e a identidade do Tailscale.

## Cuidado

O pacote tem **credenciais em claro** (`.env`, inspect dos containers, secrets do k8s, conexões do Airflow e
do Airbyte, chave do Google). Vai direto para o Hugo; nunca para git nem pasta compartilhada.
