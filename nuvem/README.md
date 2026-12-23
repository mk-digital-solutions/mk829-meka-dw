# nuvem: o Meka DW na OCI (VM tauren)

Cópia versionada do que roda em `tauren:/data/apps/meka-dw/`. Contexto e decisões no
[kb/11](../kb/11-migracao-nuvem.md); mapa de fontes em [`migracao-cloud/mapa-fontes-e-modelos.md`](../migracao-cloud/mapa-fontes-e-modelos.md).

| pasta | o que é |
|---|---|
| `bootstrap-vm.sh` | prepara a VM (pacotes, hardening do ssh, iptables 22/443, Docker, `datahub-net`, acme.sh) |
| `borda/` | nginx na 443 (roteador ALPN, TLS, login) e `emitir-certificado.sh` |
| `dw/` | PostgreSQL 16 (`dw-db`) e `restaurar.sh`, que carrega o dump do recon |
| `airflow/` | Airflow 3.1.5 LocalExecutor com Cosmos e dbt; DAGs do Claude-byte e do Claude-Metadata |
| `claudebyte/` | extratores no lugar do Airbyte; `fontes.yaml` (gerado do recon por `gerar_fontes.py`) diz o que ler |
| `catalogo/` | Claude-Metadata: `tabelas/*.yml`, `linhagem.yml`, `claudemetadata.py` e o modelo da página |
| `icones/` | ícones das duas ferramentas e o gerador |

Implantar uma mudança:

```bash
rsync -a --omit-dir-times --exclude .env --exclude __pycache__ nuvem/ tauren:/data/apps/meka-dw/
```

Segredos (`.env`, `google-sa.json`, `htpasswd`) ficam em `tauren:/data/apps/meka-dw/segredos/` e nunca entram aqui.
