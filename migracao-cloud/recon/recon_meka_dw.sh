#!/usr/bin/env bash
# recon_meka_dw.sh: retrato completo do meka-dw em produção, para montar a cópia na nuvem (kb/11).
#
# Uso, na VM, como root:
#   sudo bash recon_meka_dw.sh                 # tudo (dumps incluídos), ~10 a 15 min
#   sudo bash recon_meka_dw.sh --sem-dumps     # só inventário e arquivos, ~2 min
#   sudo bash recon_meka_dw.sh --saida /outro/dir
#
# Só LÊ. Não sobe, não para e não reinicia nada (nem Airbyte, nem Airflow, nem OM).
# Serviço parado fica registrado como parado e a parte dele é pulada.
#
# O pacote final leva CREDENCIAIS EM CLARO (.env, inspect dos containers, secrets do k8s,
# conexões do Airflow e do Airbyte, chave do Google). Nunca vai para git nem para pasta compartilhada.

set -uo pipefail

USUARIO=mkadmin
HOME_U=/home/$USUARIO
SAIDA_BASE=$HOME_U/recon
COM_DUMPS=1
KCFG=$HOME_U/.airbyte/abctl/abctl.kubeconfig
NS=airbyte-abctl
LIMITE_ARQ=200M   # arquivo maior que isso fica fora do tar (a lista vai junto)

while [ $# -gt 0 ]; do
  case "$1" in
    --sem-dumps) COM_DUMPS=0 ;;
    --saida) SAIDA_BASE="$2"; shift ;;
    -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
    *) echo "opção desconhecida: $1"; exit 2 ;;
  esac
  shift
done

if [ "$(id -u)" -ne 0 ]; then echo "Rode com sudo: sudo bash $0"; exit 1; fi

CARIMBO=$(date +%Y%m%d_%H%M)
NOME=meka-dw-recon_$CARIMBO
OUT=$SAIDA_BASE/$NOME
mkdir -p "$OUT"/{sistema,queda,rede,docker,dw,airflow,airbyte,openmetadata,arquivos,git}
chmod 700 "$SAIDA_BASE" "$OUT"
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
LOG=$OUT/_execucao.log
FALHAS=0
INICIO=$(date +%s)

msg() { echo "[$(date +%H:%M:%S)] $*" | tee -a "$LOG"; }

# run <arquivo relativo> <comando em string> [timeout s]
run() {
  local f="$OUT/$1" cmd="$2" t="${3:-120}"
  mkdir -p "$(dirname "$f")"
  if timeout "$t" bash -c "$cmd" <"${RUN_IN:-/dev/null}" >"$f" 2>&1; then
    echo "ok        $1" >>"$LOG"
  else
    echo "FALHA($?)  $1  ::  $cmd" >>"$LOG"; FALHAS=$((FALHAS+1))
  fi
}

# runbin: igual ao run, mas stderr separado (para dump binário)
runbin() {
  local f="$OUT/$1" cmd="$2" t="${3:-1800}"
  mkdir -p "$(dirname "$f")"
  if timeout "$t" bash -c "$cmd" >"$f" 2>"$f.stderr"; then
    echo "ok        $1 ($(du -h "$f" | cut -f1))" >>"$LOG"; [ -s "$f.stderr" ] || rm -f "$f.stderr"
  else
    echo "FALHA($?)  $1  ::  $cmd" >>"$LOG"; FALHAS=$((FALHAS+1))
  fi
}

rodando() { [ "$(docker inspect -f '{{.State.Running}}' "$1" 2>/dev/null)" = "true" ]; }
achar() { docker ps -a --format '{{.Names}}' | grep -E "$1" | head -1; }

msg "recon do meka-dw em $OUT (dumps: $COM_DUMPS)"
LIVRE=$(df -BG --output=avail "$SAIDA_BASE" | tail -1 | tr -dc 0-9)
[ "${LIVRE:-0}" -lt 6 ] && msg "ATENÇÃO: só ${LIVRE} GB livres em $SAIDA_BASE; o pacote pode passar de 2 GB"

# ---------------------------------------------------------------- 1. sistema
msg "1/9 sistema"
run sistema/os.txt          "cat /etc/os-release; echo; uname -a; echo; hostnamectl; echo; timedatectl; echo; uptime; echo; locale"
run sistema/hardware.txt    "lscpu; echo; free -h; echo; cat /proc/meminfo; echo; lsblk -f; echo; df -hT; echo; findmnt"
run sistema/carga.txt       "cat /proc/pressure/memory /proc/pressure/cpu /proc/pressure/io; echo; vmstat 1 5; echo; top -b -n1 | head -60; echo; ps aux --sort=-rss | head -50"
run sistema/pacotes.txt     "dpkg -l"
run sistema/pacotes_manuais.txt "apt-mark showmanual"
run sistema/apt_fontes.txt  "cat /etc/apt/sources.list /etc/apt/sources.list.d/* 2>/dev/null"
run sistema/systemd_units.txt   "systemctl list-units --all --no-pager; echo; systemctl list-unit-files --no-pager"
run sistema/systemd_falhas.txt  "systemctl --failed --no-pager"
run sistema/timers.txt      "systemctl list-timers --all --no-pager"
run sistema/crontabs.txt    "for u in \$(cut -d: -f1 /etc/passwd); do c=\$(crontab -l -u \$u 2>/dev/null) && printf '### %s\n%s\n\n' \$u \"\$c\"; done; echo '### /etc/crontab'; cat /etc/crontab; ls -la /etc/cron.*"
run sistema/usuarios.txt    "cat /etc/passwd; echo; cat /etc/group; echo; for u in root $USUARIO; do echo \"## \$u\"; id \$u; done"
run sistema/versoes.txt     "for b in docker kubectl abctl k3s helm tailscale python3 pip3 git psql caddy nginx node; do printf '%-10s ' \$b; (command -v \$b >/dev/null && \$b --version 2>&1 | head -1) || echo '(não instalado)'; done; docker compose version"
run sistema/python_host.txt "python3 -m pip list 2>/dev/null; ls -la $HOME_U/.local/bin 2>/dev/null; find $HOME_U -maxdepth 3 -name pyvenv.cfg 2>/dev/null"

# ---------------------------------------------------------------- 2. a queda (por que caiu)
msg "2/9 diagnóstico da queda"
run queda/boots.txt          "journalctl --list-boots --no-pager; echo; last -x | head -60"
run queda/boot_anterior_fim.txt "journalctl -b -1 -n 3000 --no-pager" 180
run queda/boot_anterior_avisos.txt "journalctl -b -1 -p warning --no-pager | tail -2000" 180
run queda/boot_anterior_kernel_oom.txt "journalctl -k -b -1 --no-pager | grep -iE 'oom|out of memory|killed process|hung task|blocked for more|soft lockup|hv_|hyperv|I/O error|ext4' | tail -500" 180
run queda/boot_atual_avisos.txt "journalctl -b 0 -p warning --no-pager | tail -2000" 180
run queda/dmesg.txt          "dmesg -T | tail -1000"
run queda/journald_persistente.txt "ls -la /var/log/journal 2>&1; grep -v '^#' /etc/systemd/journald.conf | grep ."

# ---------------------------------------------------------------- 3. rede
msg "3/9 rede"
run rede/ip.txt         "ip -d addr; echo; ip route; echo; ip -6 route; echo; ip rule"
run rede/portas.txt     "ss -tulpn"
run rede/firewall.txt   "iptables-save 2>&1; echo; ip6tables-save 2>&1; echo; nft list ruleset 2>&1"
run rede/dns.txt        "cat /etc/hosts; echo; cat /etc/resolv.conf; echo; resolvectl status 2>&1; echo; cat /etc/systemd/resolved.conf /etc/systemd/resolved.conf.d/* 2>/dev/null"
run rede/interfaces.txt "cat /etc/network/interfaces /etc/network/interfaces.d/* 2>/dev/null; ls -la /etc/network/"
run rede/tailscale.txt  "tailscale status; echo; tailscale ip; echo; tailscale debug prefs 2>&1; echo; tailscale serve status 2>&1"
run rede/tailscale_status.json "tailscale status --json"
run rede/saida_internet.txt "getent hosts pypi.org github.com docs.google.com; curl -sS -m 10 -o /dev/null -w 'https google: %{http_code}\n' https://www.google.com; curl -sS -m 10 https://ifconfig.me; echo"

# ---------------------------------------------------------------- 4. docker
msg "4/9 docker"
run docker/info.txt        "docker version; echo; docker info"
run docker/daemon.json     "cat /etc/docker/daemon.json"
run docker/ps.txt          "docker ps -a --no-trunc --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}\t{{.Networks}}'"
run docker/containers_inspect.json "docker inspect \$(docker ps -aq)"
run docker/imagens.txt     "docker images --digests --no-trunc"
run docker/imagens_inspect.json "docker image inspect \$(docker images -q | sort -u)"
run docker/volumes.json    "docker volume inspect \$(docker volume ls -q)"
run docker/redes.json      "docker network inspect \$(docker network ls -q)"
run docker/system_df.txt   "docker system df -v" 300
run docker/compose_ls.txt  "docker compose ls -a"
run docker/stats.txt       "docker stats --no-stream --no-trunc"

# compose: cada projeto renderizado (com as variáveis do .env resolvidas)
docker ps -a --format '{{.Label "com.docker.compose.project"}}|{{.Label "com.docker.compose.project.working_dir"}}|{{.Label "com.docker.compose.project.config_files"}}' \
  | grep -v '^|' | sort -u > "$OUT/docker/compose_projetos.txt"
while IFS='|' read -r proj wd files; do
  [ -z "$proj" ] && continue
  fargs=""; IFS=',' read -ra FS <<<"$files"; for f in "${FS[@]}"; do fargs="$fargs -f '$f'"; done
  run "docker/compose_config/$proj.yaml" "cd '$wd' && docker compose -p '$proj' $fargs --project-directory '$wd' config"
done < "$OUT/docker/compose_projetos.txt"

# imagens construídas aqui: como foram feitas (para reconstruir, inclusive em ARM)
for img in $(docker images --format '{{.Repository}}:{{.Tag}}' | grep -E 'airflow|portal|meka' | grep -v '<none>'); do
  run "docker/historico_imagens/$(echo "$img" | tr '/:' '__').txt" "docker history --no-trunc '$img'"
done

# logs recentes de cada container
for c in $(docker ps -a --format '{{.Names}}'); do
  run "docker/logs/$c.log" "docker logs --tail 800 --timestamps '$c'" 60
done

# ---------------------------------------------------------------- 5. Postgres do DW
msg "5/9 Postgres do DW"
PG=postgres_db
if rodando $PG; then
  # q <arquivo> <sql> [banco]: o SQL vai pela entrada padrão, sem briga de aspas
  q() { printf '%s\n' "$2" >"$TMP/q.sql"; RUN_IN="$TMP/q.sql" run "$1" "docker exec -i $PG sh -c 'psql -U \"\$POSTGRES_USER\" -d ${3:-postgres} -X -A -F\";\" -P footer=off'" 300; }
  q dw/versao.txt          "select version()"
  q dw/bancos.csv          "select datname, pg_size_pretty(pg_database_size(datname)), pg_database_size(datname) from pg_database order by 3 desc"
  q dw/configuracao.csv    "select name, setting, unit, source from pg_settings where source <> 'default' order by 1"
  q dw/extensoes.csv       "select extname, extversion from pg_extension"
  q dw/schemas.csv         "select n.nspname, pg_size_pretty(sum(pg_total_relation_size(c.oid))), count(*) from pg_class c join pg_namespace n on n.oid=c.relnamespace where c.relkind in ('r','m','p') and n.nspname not in ('pg_catalog','information_schema') and n.nspname not like 'pg_toast%' group by 1 order by sum(pg_total_relation_size(c.oid)) desc"
  q dw/tabelas.csv         "select n.nspname, c.relname, c.relkind, c.reltuples::bigint as linhas_estimadas, pg_total_relation_size(c.oid) as bytes, (select max(greatest(last_vacuum,last_autovacuum,last_analyze,last_autoanalyze)) from pg_stat_user_tables s where s.relid=c.oid) as ultima_manutencao, s2.n_tup_ins, s2.n_tup_upd, s2.n_tup_del from pg_class c join pg_namespace n on n.oid=c.relnamespace left join pg_stat_user_tables s2 on s2.relid=c.oid where c.relkind in ('r','v','m','p','f') and n.nspname not in ('pg_catalog','information_schema') and n.nspname not like 'pg_toast%' order by 1,2"
  q dw/colunas.csv         "select table_schema, table_name, ordinal_position, column_name, data_type, is_nullable from information_schema.columns where table_schema not in ('pg_catalog','information_schema') order by 1,2,3"
  q dw/comentarios.csv     "select n.nspname, c.relname, a.attname, d.description from pg_description d join pg_class c on c.oid=d.objoid join pg_namespace n on n.oid=c.relnamespace left join pg_attribute a on a.attrelid=c.oid and a.attnum=d.objsubid where n.nspname not in ('pg_catalog','information_schema') order by 1,2,3"
  q dw/roles.csv           "select rolname, rolsuper, rolcanlogin, rolcreatedb, rolcreaterole from pg_roles order by 1"
  q dw/privilegios.csv     "select grantee, table_schema, privilege_type, count(*) from information_schema.role_table_grants where table_schema not in ('pg_catalog','information_schema') group by 1,2,3 order by 1,2,3"
  q dw/conexoes_ativas.csv "select usename, application_name, client_addr, state, backend_start, left(query,200) from pg_stat_activity where datname is not null"
  run dw/pg_hba.conf       "docker exec $PG sh -c 'cat \"\$PGDATA/pg_hba.conf\"'"
  run dw/globals.sql       "docker exec $PG sh -c 'pg_dumpall -U \"\$POSTGRES_USER\" --globals-only'"
  for db in $(docker exec $PG sh -c 'psql -U "$POSTGRES_USER" -d postgres -X -A -t -c "select datname from pg_database where not datistemplate"' 2>/dev/null); do
    run "dw/schema_$db.sql" "docker exec $PG sh -c 'pg_dump -U \"\$POSTGRES_USER\" -d \"\$0\" --schema-only' '$db'" 600
    if [ $COM_DUMPS = 1 ]; then
      M=$(date +%-M); if [ "$M" -ge 27 ] && [ "$M" -le 37 ]; then msg "   esperando o :38 para não brigar com o dbt/sync do :30"; sleep $(( (38-M)*60 )); fi
      msg "   pg_dump -Fc do banco $db (o do DW leva alguns minutos)"
      runbin "dw/dump_$db.dump" "docker exec $PG sh -c 'pg_dump -U \"\$POSTGRES_USER\" -d \"\$0\" -Fc' '$db'"
    fi
  done
else
  echo "postgres_db NÃO está rodando; nada do DW foi lido" | tee "$OUT/dw/PARADO.txt" >>"$LOG"
fi

# ---------------------------------------------------------------- 6. Airflow
msg "6/9 Airflow"
AF=$(achar 'airflow-scheduler'); [ -z "$AF" ] && AF=$(achar 'airflow-worker')
if [ -n "$AF" ] && rodando "$AF"; then
  afx() { run "airflow/$1" "docker exec $AF $2" "${3:-180}"; }
  afx versao.txt        "airflow version"
  afx info.txt          "airflow info"
  afx config.txt        "airflow config list"
  afx dags.json         "airflow dags list -o json"
  afx dags_erros.txt    "airflow dags list-import-errors"
  afx pip_freeze.txt    "pip freeze"
  afx dbt_versao.txt    "bash -c 'dbt --version; ls -la /opt/airflow/dags /opt/airflow/dags/dbt 2>/dev/null'"
  afx providers.txt     "airflow providers list"
  for k in connections variables pools; do
    run "airflow/${k}.json" "docker exec $AF bash -c 'airflow $k export /tmp/recon_$k.json >/dev/null && cat /tmp/recon_$k.json && rm -f /tmp/recon_$k.json'"
  done
  run airflow/connections_lista.json "docker exec $AF airflow connections list -o json"
  cat >"$TMP/runs.sh" <<'EOS'
for d in $(airflow dags list -o plain 2>/dev/null | awk 'NR>1{print $1}'); do
  echo "## $d"; (airflow dags list-runs "$d" -o plain 2>/dev/null || airflow dags list-runs -d "$d" -o plain 2>/dev/null) | head -8
done
EOS
  RUN_IN="$TMP/runs.sh" run airflow/execucoes_recentes.txt "docker exec -i $AF bash" 900
else
  echo "nenhum container do Airflow rodando" | tee "$OUT/airflow/PARADO.txt" >>"$LOG"
fi
PGAF=$(achar '^postgres_airflow$')
if [ $COM_DUMPS = 1 ] && [ -n "$PGAF" ] && rodando "$PGAF"; then
  runbin airflow/metadados_airflow.dump "docker exec $PGAF sh -c 'pg_dump -U \"\$POSTGRES_USER\" -d \"\$POSTGRES_DB\" -Fc'"
fi

# ---------------------------------------------------------------- 7. Airbyte (kind)
msg "7/9 Airbyte"
KC="kubectl --kubeconfig $KCFG"
if rodando airbyte-abctl-control-plane && timeout 20 $KC get ns >/dev/null 2>&1; then
  run airbyte/abctl.txt      "sudo -u $USUARIO -H abctl version; sudo -u $USUARIO -H abctl local status" 120
  run airbyte/credenciais_abctl.txt "sudo -u $USUARIO -H abctl local credentials" 60
  run airbyte/memoria_container.txt "docker inspect airbyte-abctl-control-plane --format 'Memory={{.HostConfig.Memory}} MemorySwap={{.HostConfig.MemorySwap}}'"
  run airbyte/k8s_tudo.txt   "$KC get all -A -o wide" 120
  run airbyte/k8s_pods.txt   "$KC get pods -A -o wide --sort-by=.metadata.creationTimestamp | tail -300" 120
  run airbyte/k8s_eventos.txt "$KC get events -A --sort-by=.lastTimestamp | tail -300" 120
  run airbyte/k8s_deploys.yaml "$KC -n $NS get deploy,statefulset,svc,ingress,pvc -o yaml" 120
  run airbyte/k8s_configmaps.yaml "$KC -n $NS get configmap -o yaml" 120
  run airbyte/k8s_secrets.yaml "$KC -n $NS get secret -o yaml" 120
  run airbyte/k8s_top.txt    "$KC top pods -A; $KC top nodes" 60
  run airbyte/values.yaml    "cat $HOME_U/.airbyte/abctl/values.yaml 2>/dev/null || ls -la $HOME_U/.airbyte/abctl/"
  DBPOD=$($KC -n $NS get pods -o name 2>/dev/null | grep -E 'airbyte-db' | head -1 | cut -d/ -f2)
  if [ -n "$DBPOD" ]; then
    # o essencial para reescrever a ingestão sem Airbyte (claudebyte): fontes, destinos, conexões com catálogo, estado
    for t in actor actor_definition actor_definition_version connection connection_operation operation state secrets workspace; do
      run "airbyte/config/$t.jsonl" "$KC -n $NS exec $DBPOD -- psql -U airbyte -d db-airbyte -X -A -t -c 'select row_to_json(x) from $t x'" 300
    done
    run airbyte/config/resumo_conexoes.csv "$KC -n $NS exec $DBPOD -- psql -U airbyte -d db-airbyte -X -A -F';' -c \"select c.name, c.status, c.schedule_type, c.schedule_data::text, c.namespace_definition, c.namespace_format, c.prefix, s.name as fonte, d.name as destino, (select max(j.created_at) from jobs j where j.scope=c.id::text) as ultimo_job from connection c join actor s on s.id=c.source_id join actor d on d.id=c.destination_id order by c.name\"" 300
    run airbyte/config/ultimos_jobs.csv "$KC -n $NS exec $DBPOD -- psql -U airbyte -d db-airbyte -X -A -F';' -c \"select j.id, j.scope, j.status, j.created_at, j.updated_at from jobs j order by j.created_at desc limit 1000\"" 300
    [ $COM_DUMPS = 1 ] && runbin airbyte/db-airbyte.dump "$KC -n $NS exec $DBPOD -- pg_dump -U airbyte -d db-airbyte -Fc --exclude-table-data=attempts --exclude-table-data=jobs --exclude-table-data=stream_stats --exclude-table-data=sync_stats"
  else
    echo "pod do airbyte-db não encontrado" >>"$LOG"
  fi
else
  echo "Airbyte (kind) parado ou sem resposta; nada lido e NADA religado (regra 6 do AGENTS.md)" | tee "$OUT/airbyte/PARADO.txt" >>"$LOG"
fi
run airbyte/k3s_host.txt "cat /etc/rancher/k3s/config.yaml 2>&1; systemctl is-active k3s 2>&1; k3s kubectl get pods -A 2>&1 | head -40" 60

# ---------------------------------------------------------------- 8. OpenMetadata (sai na nuvem, mas as descrições ficam)
msg "8/9 OpenMetadata"
run openmetadata/versao.txt "curl -sS -m 10 http://localhost:8585/api/v1/system/version"
OMPG=$(achar 'openmetadata_postgresql')
if [ $COM_DUMPS = 1 ] && [ -n "$OMPG" ] && rodando "$OMPG"; then
  runbin openmetadata/openmetadata_db.dump "docker exec $OMPG sh -c 'pg_dump -U \"\${POSTGRES_USER:-postgres}\" -d \"\${POSTGRES_DB:-openmetadata_db}\" -Fc'"
fi

# ---------------------------------------------------------------- 9. arquivos (código, config, .env, chaves)
msg "9/9 arquivos"
run arquivos/du_home.txt "du -xh --max-depth=3 $HOME_U 2>/dev/null | sort -h | tail -80" 300
run arquivos/backups_existentes.txt "ls -la $HOME_U/backups 2>&1"
run arquivos/chaves_google.txt "find / -xdev \\( -name 'sheetsproject-*.json' -o -name '*service*account*.json' \\) 2>/dev/null; true"

# repositórios git: o que está em produção e não está no git (kb/10 §0.2)
for g in $(find $HOME_U /opt /srv -xdev -maxdepth 4 -name .git -type d 2>/dev/null); do
  r=$(dirname "$g"); n=$(echo "${r#/}" | tr '/' '_')
  run "git/$n.txt" "cd '$r' && export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0='*'; git remote -v; echo; git status -sb; echo; git log --oneline -15; echo; git stash list; echo '### não rastreados'; git ls-files --others --exclude-standard; echo '### ignorados'; git ls-files --others --ignored --exclude-standard | grep -v -E '/(logs|__pycache__|target)/' | head -300"
  run "git/$n.diff" "cd '$r' && GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0='*' git diff HEAD"
done

# lista do que fica de fora por tamanho
find $HOME_U -xdev -type f -size +$LIMITE_ARQ 2>/dev/null | sed 's#^/##' > "$OUT/arquivos/fora_por_tamanho.txt"
du -h $(sed 's#^#/#' "$OUT/arquivos/fora_por_tamanho.txt") 2>/dev/null > "$OUT/arquivos/fora_por_tamanho_du.txt"

H=${HOME_U#/}   # caminho relativo do home, como o tar enxerga
# pastas de compose fora do home também entram
EXTRA=$(cut -d'|' -f2 "$OUT/docker/compose_projetos.txt" | grep -v "^$HOME_U" | sort -u | sed 's#^/##' | tr '\n' ' ')

msg "   tar do home do $USUARIO (código, .env, dags, macros, manutenção, portal, memórias do Claude) e do /etc"
runbin arquivos/home_e_etc.tar.gz "tar -C / -czf - --warning=no-file-changed --ignore-failed-read \
  --exclude='$H/.vscode-server' --exclude='$H/.cache' --exclude='$H/.npm' \
  --exclude='$H/.airbyte/abctl/data' --exclude='$H/recon' \
  --exclude='$H/backups/meka-dw_*' \
  --exclude='*/logs' --exclude='*/docker-volume' --exclude='*/pgdata' --exclude='*/node_modules' --exclude='*/__pycache__' \
  --exclude='etc/shadow*' --exclude='etc/gshadow*' \
  --exclude-from='$OUT/arquivos/fora_por_tamanho.txt' \
  $H etc var/spool/cron $EXTRA" 1800

# ---------------------------------------------------------------- resumo e pacote
DUR=$(( ($(date +%s)-INICIO)/60 ))
{
  echo "# Recon do meka-dw, $(date '+%d/%m/%Y %H:%M')"
  echo
  echo "- host: $(hostname), uptime: $(uptime -p), boots no journal: $(journalctl --list-boots --no-pager 2>/dev/null | wc -l)"
  echo "- memória: $(free -h | awk '/Mem/{print $3" usados de "$2}'), disco /: $(df -h / | awk 'NR==2{print $4" livres de "$2}')"
  echo "- IP eth0: $(ip -4 -o addr show eth0 2>/dev/null | awk '{print $4}'), tailscale: $(tailscale ip -4 2>/dev/null)"
  echo "- dumps: $([ $COM_DUMPS = 1 ] && echo sim || echo não), duração: ${DUR} min, falhas: $FALHAS (ver _execucao.log)"
  echo
  echo "## Containers"; echo '```'; docker ps -a --format 'table {{.Names}}\t{{.Status}}' ; echo '```'
  echo
  echo "## Projetos compose"; echo '```'; cat "$OUT/docker/compose_projetos.txt"; echo '```'
  echo
  echo "## Bancos"; echo '```'; cat "$OUT/dw/bancos.csv" 2>/dev/null; echo '```'
  echo
  echo "## Conexões do Airbyte"; R="$OUT/airbyte/config/resumo_conexoes.csv"; if [ -f "$R" ]; then echo "$(( $(wc -l <"$R") - 1 )) conexões (airbyte/config/resumo_conexoes.csv)"; else echo "não lidas (Airbyte parado ou sem resposta)"; fi
  echo
  echo "## Onde olhar"
  echo "- por que caiu: queda/"
  echo "- código e config que rodam (inclusive fora do git): arquivos/home_e_etc.tar.gz e git/"
  echo "- reescrever a ingestão sem Airbyte: airbyte/config/*.jsonl"
  echo "- restaurar o DW: dw/globals.sql + dw/dump_postgres.dump (pg_restore -Fc)"
  echo "- variáveis e conexões do Airflow: airflow/*.json"
  echo
  echo "**Contém credenciais em claro. Não vai para git nem para pasta compartilhada.**"
} > "$OUT/RESUMO.md"

(cd "$OUT" && find . -type f ! -name SHA256SUMS -print0 | xargs -0 sha256sum > SHA256SUMS)
msg "empacotando"
tar -C "$SAIDA_BASE" -czf "$SAIDA_BASE/$NOME.tar.gz" "$NOME" && rm -rf "$OUT"
chown -R $USUARIO: "$SAIDA_BASE"; chmod 600 "$SAIDA_BASE/$NOME.tar.gz"

echo
echo "PRONTO em ${DUR} min, $FALHAS falha(s)."
echo "Pacote: $SAIDA_BASE/$NOME.tar.gz ($(du -h "$SAIDA_BASE/$NOME.tar.gz" | cut -f1))"
echo "Para puxar para a sua máquina:"
echo "  scp $USUARIO@meka-dw:$SAIDA_BASE/$NOME.tar.gz ."
