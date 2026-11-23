#!/usr/bin/env bash
# =============================================================================
# run_all.sh — Executa o workflow completo do commands.md (secções 1-14),
# por ordem, com esperas e verificações entre passos.
#
# Uso:
#   ./run_all.sh            # interativo (pausa para verificações manuais)
#   ./run_all.sh -y         # não pausa nem pede confirmação (cuidado)
#
# Pré-requisitos: estar na raiz do projeto; sudo sem senha ou introduzir a
# password no primeiro sudo. Os containers Incus (docker, k3s-master,
# k3s-node1, wazuh-container) já devem existir (Guiões 2 e 4).
# =============================================================================
set -Euo pipefail

cd "$(dirname "$0")"
ROOT="$(pwd)"
LOGDIR="$ROOT/logs"
mkdir -p "$LOGDIR"
LOG="$LOGDIR/run_$(date +%Y%m%d_%H%M%S).log"
exec > >(tee -a "$LOG") 2>&1

ASSUME_YES=0
[[ "${1:-}" == "-y" ]] && ASSUME_YES=1

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
hr()    { printf '\n\033[1;36m================ %s ================\033[0m\n' "$*"; }
step()  { printf '\n\033[1;33m---> %s\033[0m\n' "$*"; }
info()  { printf '\033[0;34m[INFO]\033[0m %s\n' "$*"; }
ok()    { printf '\033[0;32m[ OK ]\033[0m %s\n' "$*"; }
die()   { printf '\033[0;31m[FAIL]\033[0m %s\n' "$*" >&2; exit 1; }

run() {
  # Executa um comando; aborta em caso de erro.
  printf '\033[0;90m$ %s\033[0m\n' "$*"
  if ! "$@"; then
    die "comando falhou: $*"
  fi
}

run_sh() {
  # run() para comandos com shell (pipes, &&, variáveis).
  printf '\033[0;90m$ %s\033[0m\n' "$*"
  if ! bash -c "$*"; then
    die "comando falhou: $*"
  fi
}

confirm() {
  [[ $ASSUME_YES -eq 1 ]] && return 0
  local reply
  read -r -p "$1 [y/N] " reply
  [[ "$reply" =~ ^[Yy] ]]
}

pause() {
  [[ $ASSUME_YES -eq 1 ]] && return 0
  read -r -p "$1 (Enter para continuar) "
}

wait_http() {
  # wait_http <url> [timeout_s]
  local url="$1" t="${2:-120}" i=0
  step "Aguardar $url"
  while true; do
    if curl -fsS --max-time 3 "$url" >/dev/null 2>&1; then
      ok "$url respondeu"
      return 0
    fi
    i=$((i+2)); [[ $i -ge $t ]] && die "timeout à espera de $url"
    sleep 2
  done
}

wait_systemd() {
  # Espera pelo bus systemd dentro de um container Incus (evita
  # "Failed to connect to bus: No such file or directory").
  local c="$1" i=0 state
  step "Aguardar systemd no container $c"
  while true; do
    state="$(sudo incus exec "$c" -- systemctl is-system-running 2>/dev/null || true)"
    if [[ "$state" == "running" || "$state" == "degraded" ]]; then
      ok "systemd em $c: $state"
      return 0
    fi
    i=$((i+2)); [[ $i -ge 180 ]] && die "systemd não ficou pronto em $c (último estado: '$state')"
    sleep 2
  done
}

wait_unit_active() {
  # wait_unit_active <container> <unit> [timeout_s]
  local c="$1" u="$2" t="${3:-180}" i=0
  step "Aguardar unidade $u em $c"
  while true; do
    if sudo incus exec "$c" -- systemctl is-active "$u" 2>/dev/null | grep -q '^active$'; then
      ok "$u ativo em $c"
      return 0
    fi
    i=$((i+3)); [[ $i -ge $t ]] && { sudo incus exec "$c" -- journalctl -u "$u" -n 20 --no-pager 2>/dev/null || true; die "unidade $u não ficou ativa em $c"; }
    sleep 3
  done
}

wait_nodes() {
  step "Aguardar nós K3s Ready"
  local i=0
  while true; do
    if sudo incus exec k3s-master -- k3s kubectl get nodes 2>/dev/null \
         | awk '$2=="Ready"||$2=="Ready,SchedulingDisabled"{r++} END{exit !(r>=2)}'; then
      ok "dois nós Ready"
      sudo incus exec k3s-master -- k3s kubectl get nodes
      return 0
    fi
    i=$((i+5)); [[ $i -ge 300 ]] && die "nós K3s não ficaram Ready"
    sleep 5
  done
}

wait_pods_ready() {
  step "Aguardar pods Running/Ready no namespace ssle-project"
  local i=0 total notready
  while true; do
    total="$(sudo incus exec k3s-master -- k3s kubectl -n ssle-project get pods \
          --no-headers 2>/dev/null | wc -l)"
    notready="$(sudo incus exec k3s-master -- k3s kubectl -n ssle-project get pods \
          --no-headers 2>/dev/null | awk '$3!="Running"||$2!="1/1"' | wc -l)"
    if [[ "$total" -gt 0 && "$notready" -eq 0 ]]; then
      sudo incus exec k3s-master -- k3s kubectl -n ssle-project get pods -o wide
      ok "todos os pods Running"
      return 0
    fi
    i=$((i+5)); [[ $i -ge 300 ]] && { sudo incus exec k3s-master -- k3s kubectl -n ssle-project get pods -o wide; die "pods não ficaram Running"; }
    sleep 5
  done
}

wait_pod() {
  run sudo incus exec k3s-master -- k3s kubectl -n ssle-project wait "pod/$1" \
      --for=condition=Ready --timeout=120s
}

incus_ip() {
  # incus_ip <container> -> primeiro IPv4 da interface eth0 (evita cni0/docker0)
  sudo incus exec "$1" -- sh -c 'ip -4 -o addr show dev eth0' 2>/dev/null \
    | awk '{print $4}' | cut -d/ -f1 | head -n1
}

build_and_import_image() {
  # build_and_import_image <tag> [extra-save-tag]
  local tag="$1" extra="${2:-}"
  step "Construir imagem ssle-project1:$tag no container docker"
  run sudo incus exec docker -- rm -rf /tmp/ssle-project
  run sudo incus exec docker -- mkdir -p /tmp/ssle-project
  run sudo incus file push Dockerfile docker/tmp/ssle-project/Dockerfile
  run sudo incus file push pyproject.toml docker/tmp/ssle-project/pyproject.toml
  run sudo incus file push -r app docker/tmp/ssle-project/app
  run sudo incus exec docker -- docker build -t "ssle-project1:$tag" /tmp/ssle-project
  run sudo incus exec docker -- docker save "ssle-project1:$tag" -o /tmp/ssle-project-img.tar
  info "transferir e importar imagem nos dois nós"
  run sudo incus file pull docker/tmp/ssle-project-img.tar /tmp/ssle-project-img.tar
  run sudo incus file push /tmp/ssle-project-img.tar k3s-master/root/ssle-project-img.tar
  run sudo incus file push /tmp/ssle-project-img.tar k3s-node1/root/ssle-project-img.tar
  run sudo incus exec k3s-master -- k3s ctr --address /run/k3s/containerd/containerd.sock -n k8s.io images import /root/ssle-project-img.tar
  run sudo incus exec k3s-node1  -- k3s ctr --address /run/k3s/containerd/containerd.sock -n k8s.io images import /root/ssle-project-img.tar
  ok "imagem $tag importada nos dois nós"
}

integrate_active_response() {
  step "Integrar decoder, regras e resposta ativa no manager Wazuh (idempotente)"
  # 1. Decoder — extrai srcip dos logs SSLE para que firewall-drop saiba o IP a bloquear
  run sudo incus file push wazuh/local_decoder.xml wazuh-container/var/ossec/etc/decoders/local_decoder.xml
  # 2. Regras locais
  run sudo incus file push wazuh/local_rules.xml wazuh-container/var/ossec/etc/rules/local_rules.xml
  # 3. Active response — idempotente: remove bloco anterior e reescreve com marcadores
  run sudo incus file push wazuh/active_response.xml wazuh-container/root/active_response.xml
  run_sh "sudo incus exec wazuh-container -- bash -c '
    sed -i \"/<!-- SSLE-AR-BEGIN -->/,/<!-- SSLE-AR-END -->/d\" /var/ossec/etc/ossec.conf
    printf \"<!-- SSLE-AR-BEGIN -->\\n\" >> /var/ossec/etc/ossec.conf
    cat /root/active_response.xml >> /var/ossec/etc/ossec.conf
    printf \"<!-- SSLE-AR-END -->\\n\" >> /var/ossec/etc/ossec.conf
  '"
  run sudo incus exec wazuh-container -- grep -A5 firewall-drop /var/ossec/etc/ossec.conf | head -10
  run sudo incus exec wazuh-container -- systemctl restart wazuh-manager
  wait_unit_active wazuh-container wazuh-manager
}

install_wazuh_agent() {
  # install_wazuh_agent <node> <wazuh_ip>
  local node="$1" wip="$2"
  step "Instalar agente Wazuh em $node (idempotente)"
  if sudo incus exec "$node" -- dpkg-query -W -f '${Status}' wazuh-agent 2>/dev/null | grep -q 'install ok installed'; then
    ok "wazuh-agent já instalado em $node"
  else
    run sudo incus exec "$node" -- apt-get update -y
    run_sh "sudo incus exec '$node' -- apt-get install -y gpg curl"
    run_sh "sudo incus exec '$node' -- bash -lc 'curl -s https://packages.wazuh.com/key/GPG-KEY-WAZUH | gpg --dearmor -o /usr/share/keyrings/wazuh.gpg'"
    run_sh "sudo incus exec '$node' -- bash -lc 'echo \"deb [signed-by=/usr/share/keyrings/wazuh.gpg] https://packages.wazuh.com/4.x/apt/ stable main\" > /etc/apt/sources.list.d/wazuh.list'"
    run sudo incus exec "$node" -- apt-get update -y
    run_sh "sudo incus exec '$node' -- bash -lc 'WAZUH_MANAGER=$wip apt-get install -y wazuh-agent'"
  fi
  # Garantir que o agente aponta para o IP atual do manager (o DHCP do Incus
  # pode ter alterado o endereço desde a instalação).
  run_sh "sudo incus exec '$node' -- bash -c \"sed -i 's|<address>[^<]*</address>|<address>$wip</address>|' /var/ossec/etc/ossec.conf\""
  run sudo incus exec "$node" -- systemctl daemon-reload
  run sudo incus exec "$node" -- systemctl enable --now wazuh-agent
  run sudo incus exec "$node" -- systemctl restart wazuh-agent
  wait_unit_active "$node" wazuh-agent
}

# ---------------------------------------------------------------------------
# Início
# ---------------------------------------------------------------------------
hr "SSLE Project 1 — execução completa"
confirm "Este script reconstrói e reimplanta todo o laboratório (remove volumes, dados e o namespace ssle-project). Continuar?" || exit 0

# ============================ Secção 0 =====================================
hr "0. Reset e verificação do ambiente"

step "Verificar ferramentas necessárias"
for tool in incus docker python3 curl; do
  command -v "$tool" >/dev/null 2>&1 || die "ferramenta '$tool' não encontrada no PATH"
done
ok "incus, docker, python3 e curl disponíveis"

step "Verificar ficheiros do projeto"
for f in Dockerfile pyproject.toml docker-compose.yml .dockerignore \
         app/ingestion.py app/analytics.py app/observability.py \
         k3s/kustomization.yaml k3s/prometheus-config.yaml \
         wazuh/local_rules.xml wazuh/local_decoder.xml \
         wazuh/active_response.xml wazuh/ossec.conf.snippet \
         wazuh/agent_internal_options.conf \
         prometheus/prometheus.yml prometheus/alerts.yml; do
  [[ -f "$f" ]] || die "ficheiro necessário em falta: $f"
done
ok "ficheiros do projeto presentes"

step "Verificar containers Incus (Guiões 2 e 4)"
for c in docker k3s-master k3s-node1 wazuh-container; do
  sudo incus list "$c" --format csv -c n 2>/dev/null | grep -qx "$c" \
    || die "container Incus '$c' não existe — criar primeiro (Guião 2/4)"
done
ok "containers docker, k3s-master, k3s-node1 e wazuh-container existem"

step "Reset: parar tudo o que possa estar a correr de execuções anteriores"
run_sh 'sudo docker compose down --volumes --remove-orphans 2>/dev/null || true'
run_sh 'sudo incus stop docker k3s-master k3s-node1 wazuh-container 2>/dev/null || true'
run rm -f /tmp/ssle-project-img.tar
sleep 3
ok "ambiente limpo (compose em baixo, containers parados, sem artefactos)"

# ============================ Secção 1 =====================================
hr "1. Ambiente e dependências"
if [[ ! -d .venv ]]; then
  run python3 -m venv .venv
fi
run_sh ". .venv/bin/activate && python -m pip install --upgrade pip"
run_sh ". .venv/bin/activate && python -m pip install -e '.[test]'"

# ============================ Secção 2 =====================================
hr "2. Validar a fundação"
run_sh ". .venv/bin/activate && python -m pytest"

# ============================ Secção 3 =====================================
hr "3. Arrancar a arquitetura local (Compose)"
run sudo docker compose down --volumes
run docker compose config
run sudo docker compose up --build -d
run sudo docker compose ps
wait_http http://localhost:5050/services
run_sh "curl -fsS http://localhost:5050/services"

# ============================ Secção 4 =====================================
hr "4. Verificar os serviços"
for p in 5050 5001 5002 5003 5004; do
  wait_http "http://localhost:$p/healthz"
  run_sh "curl -fsS http://localhost:$p/healthz"
done

# ============================ Secção 5 =====================================
hr "5. Enviar uma leitura e consultar analytics"
run_sh "curl -fsS -X POST http://localhost:5001/ingest -H 'Content-Type: application/json' -d '{\"device_id\":\"sensor-001\",\"temperature\":24.5}'"
wait_http http://localhost:5003/average
run_sh "curl -fsS http://localhost:5003/average"

# ============================ Secção 6 =====================================
hr "6. Métricas diretas"
for p in 5001 5002 5003 5004; do
  run_sh "curl -fsS http://localhost:$p/metrics | head -5"
done

# ============================ Secção 7 =====================================
hr "7. Prometheus"
wait_http http://localhost:9090/-/ready
sleep 20   # dar tempo ao primeiro ciclo de scrape (intervalo de 15s)
run_sh "curl -fsS 'http://localhost:9090/api/v1/query?query=up' | head -3"
run_sh "curl -fsS 'http://localhost:9090/api/v1/rules' | head -3"
pause "Abrir http://localhost:9090 (Targets/Rules) e confirmar targets UP"

# ============================ Secção 8 =====================================
hr "8. Deploy no Incus/K3s"
run sudo docker compose down --volumes
run sudo sysctl -w vm.overcommit_memory=1
run sudo sysctl -w kernel.panic=10
run sudo sysctl -w kernel.panic_on_oops=1
run_sh 'sudo incus start docker k3s-master k3s-node1 2>/dev/null || true'
step "Aguardar Docker no container docker"
i=0; until sudo incus exec docker -- docker info >/dev/null 2>&1; do i=$((i+2)); [[ $i -ge 180 ]] && die "docker não ficou pronto"; sleep 2; done
ok "docker pronto"
run sudo incus exec k3s-master -- systemctl start k3s
run sudo incus exec k3s-node1 -- systemctl start k3s-agent
wait_unit_active k3s-master k3s 300
wait_unit_active k3s-node1 k3s-agent 300
wait_nodes

build_and_import_image security-v1

step "Remover namespace anterior (se existir de execuções passadas)"
run_sh 'sudo incus exec k3s-master -- k3s kubectl delete namespace ssle-project --ignore-not-found --wait=true'

step "Aplicar manifests"
run sudo incus file push -r k3s k3s-master/tmp/ssle-k3s
run sudo incus exec k3s-master -- k3s kubectl apply -k /tmp/ssle-k3s
wait_pods_ready

run sudo incus exec k3s-master -- k3s kubectl -n ssle-project get svc
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project get pvc

step "Testes internos (curl-registry / curl-analytics)"
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project delete pod curl-registry --ignore-not-found
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project run curl-registry \
    --restart=Never --image=curlimages/curl -- \
    curl -fsS http://registry.ssle-project.svc.cluster.local:5050/services
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project wait pod/curl-registry \
    --for=jsonpath='{.status.phase}'=Succeeded --timeout=120s
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project delete pod curl-registry --ignore-not-found

K3S_IP="$(incus_ip k3s-master)"
[[ -n "$K3S_IP" ]] || die "não foi possível obter o IP do k3s-master"
info "IP do k3s-master: $K3S_IP (Prometheus em http://$K3S_IP:30090)"

# ============================ Secção 9 =====================================
hr "9. Integrar Wazuh"
run_sh 'sudo incus start wazuh-container 2>/dev/null || true'
wait_systemd wazuh-container
# Remover artefactos de execuções anteriores (ex.: /tmp/active_response.xml
# com permissões inválidas que faziam falhar o incus file push).
run_sh "sudo incus exec wazuh-container -- rm -f /tmp/active_response.xml"
# Os três serviços arrancam sequencialmente, cada um com verificação.
run sudo incus exec wazuh-container -- systemctl start wazuh-indexer
wait_unit_active wazuh-container wazuh-indexer 300
run sudo incus exec wazuh-container -- systemctl start wazuh-manager
wait_unit_active wazuh-container wazuh-manager 300
run sudo incus exec wazuh-container -- systemctl start wazuh-dashboard
wait_unit_active wazuh-container wazuh-dashboard 300
ok "stack Wazuh de pé"

WAZUH_IP="$(incus_ip wazuh-container)"
[[ -n "$WAZUH_IP" ]] || die "não foi possível obter o IP do wazuh-container"
info "IP do wazuh-container: $WAZUH_IP"

install_wazuh_agent k3s-master "$WAZUH_IP"
install_wazuh_agent k3s-node1  "$WAZUH_IP"

step "Configurar recolha de logs Kubernetes e suprimir ruído rootcheck (idempotente)"
run sudo incus file push wazuh/ossec.conf.snippet k3s-master/root/ssle-ossec.conf-snippet.xml
run sudo incus file push wazuh/ossec.conf.snippet k3s-node1/root/ssle-ossec.conf-snippet.xml
run sudo incus file push wazuh/agent_internal_options.conf k3s-master/var/ossec/etc/local_internal_options.conf
run sudo incus file push wazuh/agent_internal_options.conf k3s-node1/var/ossec/etc/local_internal_options.conf

# Apply snippet: remove any previous SSLE block (between SSLE-BEGIN and SSLE-END markers)
# then append the current one — makes the step truly idempotent across runs.
# Also inject <ignore>/dev/.lxc</ignore> into the existing <rootcheck> block to
# suppress the Incus /dev/.lxc noise (rule 510) without creating a duplicate block.
for node in k3s-master k3s-node1; do
  run_sh "incus exec $node -- bash -c '
    # Remove previous SSLE localfile block if present
    sed -i \"/<!-- SSLE-BEGIN -->/,/<!-- SSLE-END -->/d\" /var/ossec/etc/ossec.conf
    # Append new localfile block with markers
    printf \"<!-- SSLE-BEGIN -->\\n\" >> /var/ossec/etc/ossec.conf
    cat /root/ssle-ossec.conf-snippet.xml >> /var/ossec/etc/ossec.conf
    printf \"<!-- SSLE-END -->\\n\" >> /var/ossec/etc/ossec.conf
    # Inject /dev/.lxc into the existing <rootcheck> block (idempotent)
    grep -q \"<ignore>/dev/.lxc</ignore>\" /var/ossec/etc/ossec.conf || \
      sed -i \"s|</rootcheck>|  <ignore>/dev/.lxc</ignore>\\n  </rootcheck>|\" /var/ossec/etc/ossec.conf
    echo done
  '"
done

run sudo incus exec k3s-master -- systemctl restart wazuh-agent
run sudo incus exec k3s-node1 -- systemctl restart wazuh-agent
wait_unit_active k3s-master wazuh-agent 120
wait_unit_active k3s-node1 wazuh-agent 120
info "Aguardar 35s para o logcollector executar o primeiro re-scan de globs (reload_interval=30s)"
sleep 35

integrate_active_response

step "Estado dos agentes"
sleep 10
run sudo incus exec wazuh-container -- /var/ossec/bin/agent_control -lc
pause "No dashboard Wazuh (http://$WAZUH_IP/), confirmar agentes k3s-master e k3s-node1 ativos"

# ============================ Secção 10 ====================================
hr "10. Rate limiting e deteção Wazuh"
build_and_import_image rate-limit-v1
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project set image deployment/analytics analytics=ssle-project1:rate-limit-v1
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project set env deployment/analytics SSLE_RATE_LIMIT_REQUESTS=20 SSLE_RATE_LIMIT_WINDOW_SECONDS=10
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project rollout status deployment/analytics --timeout=180s

info "Aguardar 35s para o logcollector apanhar o novo ficheiro de log do pod analytics (reload_interval=30s)"
sleep 35

step "Confirmar env e baseline"
run_sh "sudo incus exec k3s-master -- k3s kubectl -n ssle-project exec deploy/analytics -- sh -lc 'printf \"limit=\"; printenv SSLE_RATE_LIMIT_REQUESTS; printf \"window=\"; printenv SSLE_RATE_LIMIT_WINDOW_SECONDS'"
run_sh "sudo incus exec k3s-master -- k3s kubectl -n ssle-project exec deploy/analytics -- python -c \"import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:5003/healthz').read().decode())\""

step "Pod load-client e rajada de 30 pedidos"
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project delete pod load-client --ignore-not-found
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project run load-client \
    --restart=Never --image=curlimages/curl --command -- sleep 600
wait_pod load-client

step "Enviando 30 pedidos sequenciais (esperado: 20x200, 10x429)"
RESULT="$(sudo incus exec k3s-master -- k3s kubectl -n ssle-project exec load-client -- sh -lc \
  'for i in $(seq 1 30); do curl -s -o /dev/null -w "%{http_code}\n" http://analytics:5003/healthz; done | sort | uniq -c' || true)"
echo "$RESULT"
echo "$RESULT" | grep -q '20.*200' || die "esperados 20 codigos 200"
echo "$RESULT" | grep -q '10.*429' || die "esperados 10 codigos 429 (rate limit nao atuou?)"

step "Métricas e logs"
run_sh "curl -GfsS \"http://$K3S_IP:30090/api/v1/query\" --data-urlencode 'query=sum by (service) (service_http_rate_limited_total)' || true"
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project logs deploy/analytics --tail=50 | grep -E 'SSLE_RATE_LIMIT' || true

step "Recuperação (janela de 10s)"
sleep 11
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project exec load-client -- curl -i --max-time 5 http://analytics:5003/healthz
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project delete pod load-client --ignore-not-found
pause "No Wazuh (Threat Hunting: full_log:*SSLE_RATE_LIMIT*), confirmar 100229 e 100230"

# ============================ Secção 11 ====================================
hr "11. Shellshock e resposta ativa"
build_and_import_image security-v1
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project set image deployment/analytics analytics=ssle-project1:security-v1
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project rollout status deployment/analytics --timeout=180s
run sudo incus file push -r k3s k3s-master/tmp/ssle-k3s
run sudo incus exec k3s-master -- k3s kubectl apply -k /tmp/ssle-k3s
integrate_active_response

info "Aguardar 35s para o logcollector apanhar o novo ficheiro de log do pod analytics (reload_interval=30s)"
sleep 35

step "Pod attack-client e pedido Shellshock"
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project delete pod attack-client --ignore-not-found
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project run attack-client \
    --restart=Never --image=curlimages/curl --command -- sleep 600
wait_pod attack-client
sleep 3
HTTP_OUT="$(sudo incus exec k3s-master -- k3s kubectl -n ssle-project exec attack-client -- \
  curl -i -s --max-time 10 -H 'User-Agent: () { :; }; /bin/cat /etc/passwd' http://analytics:5003/healthz || true)"
echo "$HTTP_OUT"
echo "$HTTP_OUT" | grep -q '403' || die "esperado HTTP 403 (Shellshock nao bloqueado?)"

step "Métricas e logs"
run_sh "curl -GfsS \"http://$K3S_IP:30090/api/v1/query\" --data-urlencode 'query=sum by (service) (service_security_events_total{threat=\"shellshock\"})' || true"
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project logs deploy/analytics --tail=30 | grep -E 'SSLE_SECURITY_ALERT' || true

step "Resposta ativa: pedido subsequente deve ser bloqueado (firewall-drop, 60s)"
sleep 5
BLOCK_OUT="$(sudo incus exec k3s-master -- k3s kubectl -n ssle-project exec attack-client -- \
  curl -i --max-time 5 http://analytics:5003/healthz 2>&1 || true)"
echo "$BLOCK_OUT"
if echo "$BLOCK_OUT" | grep -q '200 OK'; then
  info "AVISO: o pedido passou — a resposta ativa pode não ter bloqueado a origem"
else
  ok "pedido bloqueado ou sem resposta (comportamento esperado do firewall-drop)"
fi
step "Alertas Wazuh 100220"
run_sh "sudo incus exec wazuh-container -- bash -c \"grep -E '100220|Shellshock' /var/ossec/logs/alerts/alerts.json | tail -10\" || true"

step "Recuperação após 65s"
sleep 65
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project exec attack-client -- curl -i --max-time 5 http://analytics:5003/healthz
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project delete pod attack-client --ignore-not-found
pause "No Wazuh (Threat Hunting: rule.id:100220), confirmar alerta e active response"

# ============================ Secção 12 ====================================
hr "12. Fraude na telemetria (Data Poisoning)"
build_and_import_image fraud-v1
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project set image deployment/ingestion ingestion=ssle-project1:fraud-v1
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project rollout status deploy/ingestion --timeout=180s
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project scale deployment/ingestion --replicas=1
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project rollout status deploy/ingestion --timeout=180s

info "Aguardar 35s para o logcollector apanhar o novo ficheiro de log do pod ingestion (reload_interval=30s)"
sleep 35

step "Prometheus: config e restart"
run sudo incus file push k3s/prometheus-config.yaml k3s-master/tmp/prometheus-config.yaml
run sudo incus exec k3s-master -- k3s kubectl apply -f /tmp/prometheus-config.yaml
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project rollout restart deploy/prometheus
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project rollout status deploy/prometheus --timeout=180s

integrate_active_response

step "Pod test-client"
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project delete pod test-client --ignore-not-found
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project run test-client \
    --image=curlimages/curl:8.10.1 --restart=Never --command -- sleep 1800
wait_pod test-client

step "1) Leitura legítima (esperado 201, X-Spam-Flag: NO)"
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project exec test-client -- \
  curl -i -s --max-time 10 -X POST http://ingestion:5001/ingest \
  -H 'Content-Type: application/json' \
  -d '{"device_id": "sensor-001", "temperature": 22.5}'

step "2) Leitura fraudulenta (esperado 422, X-Spam-Flag: YES, X-Fraud-Score: 6.0)"
FRAUD_OUT="$(sudo incus exec k3s-master -- k3s kubectl -n ssle-project exec test-client -- \
  curl -i -s --max-time 10 -X POST http://ingestion:5001/ingest \
  -H 'Content-Type: application/json' \
  -d '{"device_id": "rogue-sensor-99", "temperature": 95.0}' || true)"
echo "$FRAUD_OUT"
echo "$FRAUD_OUT" | grep -q '422' || die "esperado HTTP 422 (fraude nao detetada?)"

step "3) Rajada fraudulenta (5 pedidos sem pausa para disparar 100241)"
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project exec test-client -- sh -c '
  for i in 1 2 3 4 5; do
    curl -s -o /dev/null --max-time 10 -X POST http://ingestion:5001/ingest \
      -H "Content-Type: application/json" \
      -d "{\"device_id\":\"rogue-sensor-99\",\"temperature\":110.0}"
  done
  echo "burst done"
'

step "Métricas e logs"
run_sh "curl -GfsS \"http://$K3S_IP:30090/api/v1/query\" --data-urlencode 'query=sum by (service) (service_security_events_total{threat="telemetry_fraud"})' || true"
run sudo incus exec k3s-master -- k3s kubectl -n ssle-project logs deploy/ingestion --tail=30 | grep -E 'SSLE_SECURITY_ALERT' || true

step "Alertas Wazuh 100240/100241"
sleep 20
run_sh "sudo incus exec wazuh-container -- bash -c \"grep -E '100240|100241|Telemetry fraud' /var/ossec/logs/alerts/alerts.json | tail -10\" || true"

run sudo incus exec k3s-master -- k3s kubectl -n ssle-project delete pod test-client --ignore-not-found
pause "No Wazuh, confirmar 100240 e 100241; recolher evidências para o relatório"

# ============================ Secção 13 ====================================
hr "13. Remover o deployment K3s"
if confirm "Eliminar o namespace ssle-project (remove PVCs)?"; then
  run sudo incus exec k3s-master -- k3s kubectl delete namespace ssle-project --wait=true
fi

# ============================ Secção 14 ====================================
hr "14. Limpar o ambiente"
if confirm "Parar todos os containers Incus (sudo incus stop -a)?"; then
  run sudo incus stop -a
fi

hr "CONCLUÍDO"
ok "Log completo em $LOG"
