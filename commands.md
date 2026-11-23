# Comandos do Projeto 1

## 1. Criar ambiente e instalar dependências

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e '.[test]'
```

## 2. Validar a fundação

```bash
. .venv/bin/activate
python -m pytest -q
```

## 3. Arrancar a arquitetura local

```bash
sudo docker compose down --volumes
docker compose config
sudo docker compose up --build -d
docker compose ps
```

Confirmar o registo automático dos serviços:

```bash
curl -fsS http://localhost:5050/services
```

### Execução manual sem Compose

Se os serviços forem arrancados com `uvicorn` em terminais separados, usar as seguintes variáveis. O registry deve estar ativo antes dos restantes serviços.

**Terminal 1 — Registry**

```bash
. .venv/bin/activate
uvicorn app.registry:app --host 0.0.0.0 --port 5050
```

**Terminal 2 — Storage**

```bash
. .venv/bin/activate
SERVICE_URL=http://localhost:5002 \
REGISTRY_URL=http://localhost:5050 \
DATABASE_PATH=/tmp/ssle-temperatures.db \
uvicorn app.storage:app --host 0.0.0.0 --port 5002
```

**Terminal 3 — Ingestion**

```bash
. .venv/bin/activate
SERVICE_URL=http://localhost:5001 \
REGISTRY_URL=http://localhost:5050 \
STORAGE_URL=http://localhost:5002 \
uvicorn app.ingestion:app --host 0.0.0.0 --port 5001
```

**Terminal 4 — Analytics**

```bash
. .venv/bin/activate
SERVICE_URL=http://localhost:5003 \
REGISTRY_URL=http://localhost:5050 \
STORAGE_URL=http://localhost:5002 \
uvicorn app.analytics:app --host 0.0.0.0 --port 5003
```

**Terminal 5 — Sensor**

```bash
. .venv/bin/activate
SERVICE_URL=http://localhost:5004 \
REGISTRY_URL=http://localhost:5050 \
INGESTION_URL=http://localhost:5001 \
LOCATION=local \
SENSOR_DEVICE_ID=sensor-001 \
SENSOR_INTERVAL_SECONDS=5 \
SENSOR_MIN_TEMPERATURE=20 \
SENSOR_MAX_TEMPERATURE=30 \
uvicorn app.sensor:app --host 0.0.0.0 --port 5004
```

## 4. Verificar os serviços

```bash
curl -fsS http://localhost:5050/healthz
curl -fsS http://localhost:5001/healthz
curl -fsS http://localhost:5002/healthz
curl -fsS http://localhost:5003/healthz
curl -fsS http://localhost:5004/healthz
curl -fsS http://localhost:5050/services
```

## 5. Enviar uma leitura e consultar analytics

```bash
curl -fsS -X POST http://localhost:5001/ingest \
  -H 'Content-Type: application/json' \
  -d '{"device_id":"sensor-001","temperature":24.5}'

curl -fsS http://localhost:5003/average
```

## 6. Consultar métricas diretamente

```bash
curl -fsS http://localhost:5001/metrics
curl -fsS http://localhost:5002/metrics
curl -fsS http://localhost:5003/metrics
curl -fsS http://localhost:5004/metrics
```

## 7. Configurar e validar Prometheus

Abrir `http://localhost:9090` no navegador.

Em `Status -> Targets`, confirmar que todos os targets do job `ssle-services` estão em estado `UP`. Em `Status -> Rules`, confirmar que as regras de saúde estão carregadas.

Consultas PromQL:

**Estado dos serviços**

```promql
up{job="ssle-services"}
```

**Taxa de pedidos HTTP**

```promql
rate(service_http_requests_total[5m])
```

**Média atual das temperaturas**

```promql
temperature_average_celsius
```

**Evolução da temperatura média**

```promql
temperature_average_celsius{service="storage"}
```

**Percentil 95 da latência HTTP**

```promql
histogram_quantile(0.95,
  sum by (service, le) (
    rate(service_http_request_duration_seconds_bucket[5m])
  )
)
```

Também podem ser consultados os endpoints HTTP:

```bash
curl -fsS 'http://localhost:9090/api/v1/query?query=up'
curl -fsS 'http://localhost:9090/api/v1/rules'
```

## 8. Deploy no Incus/K3s

Os containers Incus `docker`, `k3s-master` e `k3s-node1` devem estar criados.

### 8.1. Preparar os containers

Parar o Docker Compose local e ligar os containers Incus:

```bash
sudo docker compose down --volumes

sudo sysctl -w vm.overcommit_memory=1
sudo sysctl -w kernel.panic=10
sudo sysctl -w kernel.panic_on_oops=1

sudo incus start docker k3s-master k3s-node1
```

Aguardar que o Docker esteja disponível:

```bash
sudo incus exec docker -- sh -lc 'until docker info >/dev/null 2>&1; do sleep 2; done'
```

Iniciar os serviços K3s e aguardar a disponibilidade do cluster:

```bash
sudo incus exec k3s-master -- systemctl start k3s
sudo incus exec k3s-node1 -- systemctl start k3s-agent

sudo incus exec k3s-master -- sh -lc 'until k3s kubectl get nodes >/dev/null 2>&1; do sleep 3; done'
sudo incus exec k3s-master -- k3s kubectl get nodes
```

### 8.2. Construir e importar a imagem Docker

Copiar os ficheiros necessários para o container `docker`:

```bash
sudo incus exec docker -- mkdir -p /tmp/ssle-project
sudo incus file push Dockerfile docker/tmp/ssle-project/Dockerfile
sudo incus file push pyproject.toml docker/tmp/ssle-project/pyproject.toml
sudo incus file push -r app docker/tmp/ssle-project/app
```

Construir e guardar a imagem:

```bash
sudo incus exec docker -- docker build -t ssle-project1:security-v1 -t ssle-project1:local /tmp/ssle-project
sudo incus exec docker -- docker save ssle-project1:security-v1 ssle-project1:local -o /tmp/ssle-project1.tar
```

Transferir a imagem do container `docker` para Kali:

```bash
sudo incus file pull docker/tmp/ssle-project1.tar /tmp/ssle-project1.tar
```

Enviar a imagem para os dois nós e importar para o containerd:

```bash
sudo incus file push /tmp/ssle-project1.tar k3s-master/root/ssle-project1.tar
sudo incus file push /tmp/ssle-project1.tar k3s-node1/root/ssle-project1.tar

sudo incus exec k3s-master -- k3s ctr --address /run/k3s/containerd/containerd.sock -n k8s.io images import /root/ssle-project1.tar
sudo incus exec k3s-node1 -- k3s ctr --address /run/k3s/containerd/containerd.sock -n k8s.io images import /root/ssle-project1.tar
```

### 8.3. Aplicar os manifests

Copiar e aplicar os manifests Kubernetes:

```bash
sudo incus file push -r k3s k3s-master/tmp/ssle-k3s
sudo incus exec k3s-master -- k3s kubectl apply -k /tmp/ssle-k3s
```

### 8.4. Verificar o cluster

```bash
sudo incus exec k3s-master -- k3s kubectl get nodes
sudo incus exec k3s-master -- k3s kubectl -n ssle-project get pods -o wide
sudo incus exec k3s-master -- k3s kubectl -n ssle-project get svc
sudo incus exec k3s-master -- k3s kubectl -n ssle-project get pvc
```

Os pods devem ficar em estado `Running` e `READY 1/1`.

Confirmar os serviços principais:

```bash
sudo incus exec k3s-master -- k3s kubectl -n ssle-project logs deploy/storage
sudo incus exec k3s-master -- k3s kubectl -n ssle-project logs deploy/registry
```

### 8.5. Aceder aos serviços

Obter os endereços IP dos containers:

```bash
sudo incus list '^k3s-master$|^k3s-node1$'
```

O Prometheus fica disponível através do NodePort `30090`:

```text
http://<IP_DO_K3S_MASTER>:30090
```

Testar o registry através da rede interna do Kubernetes:

```bash
sudo incus exec k3s-master -- k3s kubectl -n ssle-project run curl-registry \
  --restart=Never --image=curlimages/curl -- \
  curl -fsS http://registry.ssle-project.svc.cluster.local:5050/services

sudo incus exec k3s-master -- k3s kubectl -n ssle-project wait pod/curl-registry \
  --for=jsonpath='{.status.phase}'=Succeeded --timeout=60s

sudo incus exec k3s-master -- k3s kubectl -n ssle-project logs pod/curl-registry
sudo incus exec k3s-master -- k3s kubectl -n ssle-project delete pod curl-registry
```

Testar o analytics:

```bash
sudo incus exec k3s-master -- k3s kubectl -n ssle-project run curl-analytics \
  --restart=Never --image=curlimages/curl -- \
  curl -fsS http://analytics.ssle-project.svc.cluster.local:5003/average

sudo incus exec k3s-master -- k3s kubectl -n ssle-project wait pod/curl-analytics \
  --for=jsonpath='{.status.phase}'=Succeeded --timeout=60s

sudo incus exec k3s-master -- k3s kubectl -n ssle-project logs pod/curl-analytics
sudo incus exec k3s-master -- k3s kubectl -n ssle-project delete pod curl-analytics
```

## 9. Integrar Wazuh

Esta fase utiliza o manager Wazuh existente no container Incus `wazuh-container` e os agentes nos dois nós K3s.

### 9.1. Iniciar o manager existente

Não recriar o container nem executar novamente `wazuh-install.sh -a -i`.

```bash
sudo incus start wazuh-container
sudo incus exec wazuh-container -- systemctl start wazuh-indexer
sudo incus exec wazuh-container -- systemctl start wazuh-manager
sudo incus exec wazuh-container -- systemctl start wazuh-dashboard
```

Obter o endereço IP do manager:

```bash
sudo incus list wazuh-container
```

Abrir o Dashboard:

```text
http://<IP_DO_WAZUH_CONTAINER>/
```

### 9.2. Instalar os agentes nos nós K3s

Substituir `<WAZUH_IP>` pelo endereço IP do manager.

Executar no `k3s-master`:

```bash
sudo incus exec k3s-master -- apt install -y gpg curl

sudo incus exec k3s-master -- bash -lc \
  'curl -s https://packages.wazuh.com/key/GPG-KEY-WAZUH | gpg --dearmor -o /usr/share/keyrings/wazuh.gpg'

sudo incus exec k3s-master -- bash -lc \
  'echo "deb [signed-by=/usr/share/keyrings/wazuh.gpg] https://packages.wazuh.com/4.x/apt/ stable main" > /etc/apt/sources.list.d/wazuh.list'

sudo incus exec k3s-master -- apt update

sudo incus exec k3s-master -- bash -lc \
  'WAZUH_MANAGER=<WAZUH_IP> apt install -y wazuh-agent'

sudo incus exec k3s-master -- systemctl daemon-reload
sudo incus exec k3s-master -- systemctl enable --now wazuh-agent
```

Repetir no `k3s-node1`:

```bash
sudo incus exec k3s-node1 -- apt install -y gpg curl

sudo incus exec k3s-node1 -- bash -lc \
  'curl -s https://packages.wazuh.com/key/GPG-KEY-WAZUH | gpg --dearmor -o /usr/share/keyrings/wazuh.gpg'

sudo incus exec k3s-node1 -- bash -lc \
  'echo "deb [signed-by=/usr/share/keyrings/wazuh.gpg] https://packages.wazuh.com/4.x/apt/ stable main" > /etc/apt/sources.list.d/wazuh.list'

sudo incus exec k3s-node1 -- apt update

sudo incus exec k3s-node1 -- bash -lc \
  'WAZUH_MANAGER=<WAZUH_IP> apt install -y wazuh-agent'

sudo incus exec k3s-node1 -- systemctl daemon-reload
sudo incus exec k3s-node1 -- systemctl enable --now wazuh-agent
```

### 9.3. Configurar a recolha dos logs Kubernetes

O Wazuh deve monitorizar os logs dos containers do namespace `ssle-project`.

O snippet de configuração encontra-se em `wazuh/ossec.conf.snippet`.

Enviar para os dois agentes:

```bash
sudo incus file push wazuh/ossec.conf.snippet k3s-master/root/ssle-ossec.conf-snippet.xml
sudo incus file push wazuh/ossec.conf.snippet k3s-node1/root/ssle-ossec.conf-snippet.xml
```

O conteúdo relevante do snippet é:

```xml
<localfile>
  <log_format>syslog</log_format>
  <location>/var/log/containers/*_ssle-project_*.log</location>
</localfile>
<localfile>
  <log_format>syslog</log_format>
  <location>/var/log/pods/ssle-project_*/*/*.log</location>
</localfile>
```

Acrescentar o conteúdo aos ficheiros de configuração existentes:

```bash
sudo incus exec k3s-master -- bash -c 'cat /root/ssle-ossec.conf-snippet.xml >> /var/ossec/etc/ossec.conf'
sudo incus exec k3s-node1 -- bash -c 'cat /root/ssle-ossec.conf-snippet.xml >> /var/ossec/etc/ossec.conf'
```

Reiniciar os agentes:

```bash
sudo incus exec k3s-master -- systemctl restart wazuh-agent
sudo incus exec k3s-node1 -- systemctl restart wazuh-agent
```

### 9.4. Configurar as regras customizadas

As regras estão definidas em `wazuh/local_rules.xml`.

Copiar o ficheiro para o manager:

```bash
sudo incus file push wazuh/local_rules.xml wazuh-container/var/ossec/etc/rules/local_rules.xml
```

As regras relevantes para o rate limiting são:

- `100229`, nível 7: identifica cada evento `SSLE_RATE_LIMIT`.
- `100230`, nível 10: dispara após 5 eventos de rate limiting numa janela de 10 segundos (frequência 4, atendendo à contagem de eventos anteriores do Wazuh).

Validar a configuração e reiniciar o manager:

```bash
sudo incus exec wazuh-container -- grep -n -A5 -B2 '100229\|100230' /var/ossec/etc/rules/local_rules.xml
sudo incus exec wazuh-container -- systemctl restart wazuh-manager
sudo incus exec wazuh-container -- systemctl is-active wazuh-manager
```

O reinício é suficiente para verificar que a árvore de regras é carregada sem
erros. Em caso de falha, consultar:

```bash
sudo incus exec wazuh-container -- journalctl -u wazuh-manager -n 50 --no-pager
sudo incus exec wazuh-container -- tail -n 50 /var/ossec/logs/ossec.log
```

### 9.5. Confirmar os agentes

No Dashboard Wazuh, abrir `Agents management -> Summary`.

Os agentes `k3s-master` e `k3s-node1` devem aparecer ativos.

Também é possível consultar o estado através do manager:

```bash
sudo incus exec wazuh-container -- /var/ossec/bin/agent_control -lc
```

## 10. Teste HTTP de rate limiting e deteção Wazuh

Este ensaio utiliza exclusivamente a infraestrutura própria do laboratório.

A aplicação limita cada origem a 20 pedidos numa janela de 10 segundos. Os pedidos excedentes recebem HTTP `429 Too Many Requests`.

### 10.1. Construir e aplicar a imagem com rate limiting

A partir da raiz do projeto, atualizar o contexto Docker:

```bash
sudo incus exec docker -- rm -rf /tmp/ssle-project
sudo incus exec docker -- mkdir -p /tmp/ssle-project

sudo incus file push Dockerfile docker/tmp/ssle-project/Dockerfile
sudo incus file push pyproject.toml docker/tmp/ssle-project/pyproject.toml
sudo incus file push -r app docker/tmp/ssle-project/app
```

Construir e guardar a nova imagem:

```bash
sudo incus exec docker -- docker build -t ssle-project1:rate-limit-v1 /tmp/ssle-project
sudo incus exec docker -- docker save ssle-project1:rate-limit-v1 -o /tmp/ssle-project-rate-limit.tar
```

Transferir a imagem para Kali:

```bash
sudo incus file pull docker/tmp/ssle-project-rate-limit.tar /tmp/ssle-project-rate-limit.tar
```

Enviar e importar nos dois nós:

```bash
sudo incus file push /tmp/ssle-project-rate-limit.tar k3s-master/root/ssle-project-rate-limit.tar
sudo incus file push /tmp/ssle-project-rate-limit.tar k3s-node1/root/ssle-project-rate-limit.tar

sudo incus exec k3s-master -- k3s ctr --address /run/k3s/containerd/containerd.sock -n k8s.io images import /root/ssle-project-rate-limit.tar
sudo incus exec k3s-node1 -- k3s ctr --address /run/k3s/containerd/containerd.sock -n k8s.io images import /root/ssle-project-rate-limit.tar
```

Atualizar o deployment analytics:

```bash
sudo incus exec k3s-master -- k3s kubectl -n ssle-project set image deployment/analytics analytics=ssle-project1:rate-limit-v1

sudo incus exec k3s-master -- k3s kubectl -n ssle-project set env deployment/analytics SSLE_RATE_LIMIT_REQUESTS=20 SSLE_RATE_LIMIT_WINDOW_SECONDS=10

sudo incus exec k3s-master -- k3s kubectl -n ssle-project rollout status deployment/analytics --timeout=120s
```

### 10.2. Confirmar a configuração

Verificar as variáveis de ambiente e o estado do deployment:

```bash
sudo incus exec k3s-master -- k3s kubectl -n ssle-project exec deploy/analytics -- sh -lc \
  'printf "limit="; printenv SSLE_RATE_LIMIT_REQUESTS; printf "window="; printenv SSLE_RATE_LIMIT_WINDOW_SECONDS'

sudo incus exec k3s-master -- k3s kubectl -n ssle-project get pods -o wide
```

Consultar o baseline no Prometheus:

```bash
curl -fsS 'http://<IP_DO_K3S_MASTER>:30090/api/v1/query?query=up'
curl -fsS 'http://<IP_DO_K3S_MASTER>:30090/api/v1/alerts'
sudo incus exec k3s-master -- k3s kubectl -n ssle-project exec deploy/analytics -- \
  python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:5003/healthz').read().decode())"
```

### 10.3. Executar o teste limitado

Criar um pod temporário para enviar 30 pedidos consecutivos:

```bash
sudo incus exec k3s-master -- k3s kubectl -n ssle-project delete pod load-client --ignore-not-found

sudo incus exec k3s-master -- k3s kubectl -n ssle-project run load-client \
  --restart=Never --image=curlimages/curl --command -- sleep 300

sudo incus exec k3s-master -- k3s kubectl -n ssle-project wait pod/load-client \
  --for=condition=Ready --timeout=60s
```

Enviar os pedidos:

```bash
sudo incus exec k3s-master -- k3s kubectl -n ssle-project exec load-client -- sh -lc \
  'for i in $(seq 1 30); do curl -s -o /dev/null -w "%{http_code}\n" http://analytics:5003/healthz; done | sort | uniq -c'
```

Resultado esperado:

```text
20 200
10 429
```

O ensaio fica limitado a 30 pedidos sequenciais. Não utilizar 5000 pedidos ou concorrência elevada.

Com 10 eventos `SSLE_RATE_LIMIT` dentro da janela de 10 segundos, a regra Wazuh
`100230` (nível 10, frequência 4) dispara de forma fiável.

### 10.4. Consultar métricas e logs

Consultar a métrica de pedidos limitados:

```bash
curl -GfsS 'http://<IP_DO_K3S_MASTER>:30090/api/v1/query' \
  --data-urlencode 'query=sum by (service) (service_http_rate_limited_total)'
```

Consultar os alertas Prometheus:

```bash
curl -fsS 'http://<IP_DO_K3S_MASTER>:30090/api/v1/alerts'
```

Consultar os logs do analytics:

```bash
sudo incus exec k3s-master -- k3s kubectl -n ssle-project logs deploy/analytics --tail=50
```

Os logs devem conter eventos semelhantes a:

```text
SSLE_RATE_LIMIT source_ip=<origem> path=/healthz limit=20/10.0s
```

### 10.5. Confirmar os alertas Wazuh

No Dashboard Wazuh, abrir `Threat Hunting` e procurar:

```text
full_log:*SSLE_RATE_LIMIT*
```

Para filtrar diretamente pelas regras:

```text
rule.id: 100229 OR rule.id: 100230
```

Resultado esperado:

- `100229`, nível 7: alerta por cada evento de rate limiting.
- `100230`, nível 10: alerta após 5 eventos correspondentes em 10 segundos.
Também é possível consultar os alertas no manager:

```bash
sudo incus exec wazuh-container -- \
  grep 'SSLE_RATE_LIMIT' /var/ossec/logs/alerts/alerts.json | tail -20
```

### 10.6. Confirmar a recuperação

Aguardar 11 segundos para terminar a janela de rate limiting:

```bash
sleep 11
```

Enviar um pedido isolado:

```bash
sudo incus exec k3s-master -- k3s kubectl -n ssle-project exec load-client -- \
  curl -i --max-time 5 http://analytics:5003/healthz
```

O pedido deverá voltar a receber HTTP `200`.

Remover o pod temporário:

```bash
sudo incus exec k3s-master -- k3s kubectl -n ssle-project delete pod load-client
```

Guardar no relatório as seguintes evidências:

- Estado inicial dos serviços.
- Resultado dos 30 pedidos HTTP.
- Métricas Prometheus.
- Logs `SSLE_RATE_LIMIT`.
- Alertas Wazuh `100229` e `100230`.
- Recuperação após 10 segundos.

## 11. Teste de exploração Shellshock e resposta ativa Wazuh

Este ensaio simula uma tentativa de execução remota de comandos através da vulnerabilidade Shellshock (CVE-2014-6271), explorando cabeçalhos HTTP (`User-Agent`).
A aplicação deteta o padrão malicioso, emite `SSLE_SECURITY_ALERT Shellshock attack detected`, incrementa a métrica `service_security_events_total{threat="shellshock"}`, devolve HTTP `403 Forbidden` e aciona a regra Wazuh `100220` (nível 10) com resposta ativa `firewall-drop` durante 60 segundos.

### 11.1. Construir e aplicar a imagem com proteção Shellshock

A partir da raiz do projeto, atualizar o contexto Docker com o middleware de segurança:

```bash
sudo incus exec docker -- rm -rf /tmp/ssle-project
sudo incus exec docker -- mkdir -p /tmp/ssle-project

sudo incus file push Dockerfile docker/tmp/ssle-project/Dockerfile
sudo incus file push pyproject.toml docker/tmp/ssle-project/pyproject.toml
sudo incus file push -r app docker/tmp/ssle-project/app
```

Construir e guardar a nova imagem:

```bash
sudo incus exec docker -- docker build -t ssle-project1:security-v1 /tmp/ssle-project
sudo incus exec docker -- docker save ssle-project1:security-v1 -o /tmp/ssle-project-security.tar
```

Transferir a imagem para Kali:

```bash
sudo incus file pull docker/tmp/ssle-project-security.tar /tmp/ssle-project-security.tar
```

Enviar e importar nos dois nós K3s:

```bash
sudo incus file push /tmp/ssle-project-security.tar k3s-master/root/ssle-project-security.tar
sudo incus file push /tmp/ssle-project-security.tar k3s-node1/root/ssle-project-security.tar

sudo incus exec k3s-master -- k3s ctr --address /run/k3s/containerd/containerd.sock -n k8s.io images import /root/ssle-project-security.tar
sudo incus exec k3s-node1 -- k3s ctr --address /run/k3s/containerd/containerd.sock -n k8s.io images import /root/ssle-project-security.tar
```

Atualizar o deployment `analytics` para utilizar a nova imagem:

```bash
sudo incus exec k3s-master -- k3s kubectl -n ssle-project set image deployment/analytics analytics=ssle-project1:security-v1
sudo incus exec k3s-master -- k3s kubectl -n ssle-project rollout status deployment/analytics --timeout=120s
```

### 11.2. Atualizar regras e configuração do Prometheus e Wazuh

Aplicar as regras atualizadas no Prometheus do K3s:

```bash
sudo incus file push -r k3s k3s-master/tmp/ssle-k3s
sudo incus exec k3s-master -- k3s kubectl apply -k /tmp/ssle-k3s
```

Atualizar as regras customizadas e a configuração de resposta ativa no Wazuh Manager:

```bash
sudo incus file push wazuh/local_rules.xml wazuh-container/var/ossec/etc/rules/local_rules.xml

# Integrar a resposta ativa no ossec.conf (idempotente)
sudo incus file push wazuh/active_response.xml wazuh-container/root/active_response.xml
sudo incus exec wazuh-container -- bash -c \
  'grep -q "rules_id>100220" /var/ossec/etc/ossec.conf || cat /root/active_response.xml >> /var/ossec/etc/ossec.conf'

sudo incus exec wazuh-container -- systemctl restart wazuh-manager
sudo incus exec wazuh-container -- systemctl is-active wazuh-manager
```

Confirmar que a resposta ativa ficou carregada:

```bash
sudo incus exec wazuh-container -- grep -A5 'firewall-drop' /var/ossec/etc/ossec.conf
```

### 11.3. Executar o ensaio de exploração Shellshock
Criar um pod temporário de teste:

```bash
sudo incus exec k3s-master -- k3s kubectl -n ssle-project delete pod attack-client --ignore-not-found

sudo incus exec k3s-master -- k3s kubectl -n ssle-project run attack-client \
  --restart=Never --image=curlimages/curl --command -- sleep 300

sudo incus exec k3s-master -- k3s kubectl -n ssle-project wait pod/attack-client \
  --for=condition=Ready --timeout=60s
```

Enviar o pedido com o payload Shellshock no header `User-Agent`:

```bash
sudo incus exec k3s-master -- k3s kubectl -n ssle-project exec attack-client -- \
  curl -i -s -H 'User-Agent: () { :; }; /bin/cat /etc/passwd' http://analytics:5003/healthz
```

Resultado esperado:

```text
HTTP/1.1 403 Forbidden
content-length: 49
content-type: application/json

{"detail":"Forbidden: malicious payload detected"}
```

O pedido é bloqueado imediatamente pela camada de aplicação, impedindo a interpretação de comandos.

### 11.4. Consultar métricas e logs

Consultar a métrica de eventos de segurança no Prometheus:

```bash
curl -GfsS 'http://<IP_DO_K3S_MASTER>:30090/api/v1/query' \
  --data-urlencode 'query=sum by (service) (service_security_events_total{threat="shellshock"})'
```

Consultar os alertas Prometheus ativos:

```bash
curl -fsS 'http://<IP_DO_K3S_MASTER>:30090/api/v1/alerts'
```

O alerta `ShellshockAttackDetected` (severidade `critical`) deverá constar como ativo/disparado.

Consultar os logs do deployment `analytics`:

```bash
sudo incus exec k3s-master -- k3s kubectl -n ssle-project logs deploy/analytics --tail=30
```

Os logs contêm o evento estruturado:

```text
SSLE_SECURITY_ALERT Shellshock attack detected source_ip=<origem> path=/healthz header=user-agent
```

### 11.5. Confirmar os alertas Wazuh e a Resposta Ativa

No Dashboard Wazuh, aceder a `Threat Hunting` e filtrar por:

```text
rule.id: 100220 OR full_log:*Shellshock*
```

Resultado esperado:
- Regra `100220`, nível 10: "Possible Shellshock exploitation attempt detected".
- Identificação do IP de origem atacante.

Consultar diretamente no manager os alertas gerados:

```bash
sudo incus exec wazuh-container -- \
  grep -E '100220|Shellshock' /var/ossec/logs/alerts/alerts.json | tail -10
```

Validar o efeito da resposta ativa (`firewall-drop` durante 60 segundos):

```bash
sudo incus exec k3s-master -- k3s kubectl -n ssle-project exec attack-client -- \
  curl -i --max-time 5 http://analytics:5003/healthz
```

O pedido subsequente da mesma origem esgota o timeout ou é descartado na firewall, confirmando o isolamento automático do atacante.

### 11.6. Confirmar a recuperação

Aguardar o término do timeout de 60 segundos da resposta ativa:

```bash
sleep 65
```

Enviar um pedido legítimo a partir do mesmo cliente:

```bash
sudo incus exec k3s-master -- k3s kubectl -n ssle-project exec attack-client -- \
  curl -i --max-time 5 http://analytics:5003/healthz
```

O serviço volta a responder HTTP `200 OK`:

```text
HTTP/1.1 200 OK
content-type: application/json

{"status":"ok","service":"analytics"}
```

Remover o pod temporário:

```bash
sudo incus exec k3s-master -- k3s kubectl -n ssle-project delete pod attack-client
```

Guardar no relatório as seguintes evidências:

- Estado inicial do serviço `analytics`.
- Resposta HTTP `403 Forbidden` ao ataque Shellshock via header.
- Métrica `service_security_events_total{threat="shellshock"}` e alerta `ShellshockAttackDetected` no Prometheus.
- Registo de log `SSLE_SECURITY_ALERT Shellshock attack detected`.
- Alerta Wazuh `100220` (nível 10) e execução do active response `firewall-drop`.
- Bloqueio de comunicação durante a janela de resposta ativa.
- Recuperação e retorno ao estado normal após 60 segundos.

## 12. Teste de fraude na telemetria (Data Poisoning) e motor de reputação

Este ensaio simula tentativas de envenenamento de dados (data poisoning / telemetry fraud) e spam de leituras, aplicando o modelo de pontuação heurística ponderada do **Guião 6 (SpamAssassin)** no serviço de ingestão.
O sistema avalia regras heurísticas (`ALL_TRUSTED`, `UNTRUSTED_DEVICE`, `TEMP_OUT_OF_BOUNDS`, `ABNORMAL_GRADIENT`, `CADENCE_BURST`).
Leituras que atingem ou ultrapassam o limiar `required_score = 5.0` recebem a flag `X-Spam-Flag: YES`, são rejeitadas com `HTTP 422 Unprocessable Entity`, degradam o `sensor_reputation_score`, incrementam a métrica `service_security_events_total{threat="telemetry_fraud"}` e emitem `SSLE_SECURITY_ALERT Telemetry fraud detected`, acionando a regra Wazuh `100240` (e `100241` com `firewall-drop` em caso de repetição).

### 12.1. Atualizar e aplicar a imagem no cluster K3s

Reconstruir a imagem sem cache com a nova tag e atualizá-la no cluster:

```bash
sudo incus exec docker -- rm -rf /tmp/ssle-project
sudo incus exec docker -- mkdir -p /tmp/ssle-project

sudo incus file push Dockerfile docker/tmp/ssle-project/Dockerfile
sudo incus file push pyproject.toml docker/tmp/ssle-project/pyproject.toml
sudo incus file push -r app docker/tmp/ssle-project/app

sudo incus exec docker -- bash -c "
  cd /tmp/ssle-project &&
  docker build --no-cache -t ssle-project1:fraud-v1 . &&
  docker save ssle-project1:fraud-v1 -o /tmp/ssle-project1-fraud.tar
"

sudo incus exec docker -- cat /tmp/ssle-project1-fraud.tar | sudo incus exec k3s-master -- k3s ctr --address /run/k3s/containerd/containerd.sock -n k8s.io images import -
sudo incus exec docker -- cat /tmp/ssle-project1-fraud.tar | sudo incus exec k3s-node1 -- k3s ctr --address /run/k3s/containerd/containerd.sock -n k8s.io images import -

sudo incus exec k3s-master -- k3s kubectl -n ssle-project set image deployment/ingestion ingestion=ssle-project1:fraud-v1
sudo incus exec k3s-master -- k3s kubectl -n ssle-project rollout status deploy/ingestion --timeout=90s

# Uma única réplica durante o ensaio: garante que os eventos de fraude chegam
# sempre ao mesmo agente Wazuh, tornando fiável a correlação da regra 100241.
sudo incus exec k3s-master -- k3s kubectl -n ssle-project scale deployment/ingestion --replicas=1
sudo incus exec k3s-master -- k3s kubectl -n ssle-project rollout status deploy/ingestion --timeout=90s

# Atualizar configuração do Prometheus com as novas regras de alerta de fraude
sudo incus file push k3s/prometheus-config.yaml k3s-master/tmp/prometheus-config.yaml
sudo incus exec k3s-master -- k3s kubectl apply -f /tmp/prometheus-config.yaml
sudo incus exec k3s-master -- k3s kubectl -n ssle-project rollout restart deploy/prometheus
sudo incus exec k3s-master -- k3s kubectl -n ssle-project rollout status deploy/prometheus --timeout=90s
```

### 12.2. Atualizar as regras do Wazuh Manager

Copiar as novas regras locais e integrar a resposta ativa no ossec.conf do manager:

```bash
sudo incus file push wazuh/local_rules.xml wazuh-container/var/ossec/etc/rules/local_rules.xml
sudo incus file push wazuh/active_response.xml wazuh-container/root/active_response.xml

# Integrar a resposta ativa (idempotente)
sudo incus exec wazuh-container -- bash -c \
  'grep -q "rules_id>100220" /var/ossec/etc/ossec.conf || cat /root/active_response.xml >> /var/ossec/etc/ossec.conf'

sudo incus exec wazuh-container -- systemctl restart wazuh-manager
sudo incus exec wazuh-container -- systemctl is-active wazuh-manager
```

Confirmar que a resposta ativa ficou carregada:

```bash
sudo incus exec wazuh-container -- grep -A5 'firewall-drop' /var/ossec/etc/ossec.conf
```

### 12.3. Executar o ensaio de fraude na telemetria

Executar o pod temporário de teste no cluster K3s:

```bash
sudo incus exec k3s-master -- k3s kubectl -n ssle-project delete pod test-client --ignore-not-found

sudo incus exec k3s-master -- k3s kubectl -n ssle-project run test-client \
  --image=curlimages/curl:8.10.1 \
  --restart=Never \
  --command -- sleep 3600

sudo incus exec k3s-master -- k3s kubectl -n ssle-project wait pod/test-client \
  --for=condition=Ready --timeout=60s
```

**1. Leitura legítima (sensor-001 confiável):**

```bash
sudo incus exec k3s-master -- k3s kubectl -n ssle-project exec test-client -- \
  curl -i -s -X POST http://ingestion:5001/ingest \
  -H "Content-Type: application/json" \
  -d '{"device_id": "sensor-001", "temperature": 22.5}'
```

Resultado esperado: `HTTP/1.1 201 Created`, header `X-Spam-Flag: NO` e `stored: true`.

**2. Leitura fraudulenta de dispositivo não confiável e fora dos limites:**

```bash
sudo incus exec k3s-master -- k3s kubectl -n ssle-project exec test-client -- \
  curl -i -s -X POST http://ingestion:5001/ingest \
  -H "Content-Type: application/json" \
  -d '{"device_id": "rogue-sensor-99", "temperature": 95.0}'
```

Resultado esperado: `HTTP/1.1 422 Unprocessable Entity`, header `X-Spam-Flag: YES`, `X-Fraud-Score: 6.0` (acima do limiar 5.0) e corpo detalhando as regras violadas (`UNTRUSTED_DEVICE`, `TEMP_OUT_OF_BOUNDS`).

**3. Repetir rajada fraudulenta para acionar alerta repetido Wazuh (o `ingestion` corre
com uma única réplica durante este ensaio, pelo que os 8 eventos chegam ao mesmo
agente):**

```bash
for i in {1..8}; do
  sudo incus exec k3s-master -- k3s kubectl -n ssle-project exec test-client -- \
    curl -s -X POST http://ingestion:5001/ingest \
    -H "Content-Type: application/json" \
    -d '{"device_id": "rogue-sensor-99", "temperature": 110.0}'
  sleep 1
done
```

### 12.4. Verificar métricas Prometheus e Logs

Consultar os alertas no Prometheus:

```bash
run_sh "curl -GfsS \"http://$K3S_IP:30090/api/v1/query\" --data-urlencode 'query=sum by (service)(service_security_events_total{threat="telemetry_fraud"})
```

O alerta `TelemetryFraudDetected` deverá constar como disparado.

Consultar os logs de segurança no deployment `ingestion`:

```bash
sudo incus exec k3s-master -- k3s kubectl -n ssle-project logs deploy/ingestion --tail=30
```

Os logs contêm o registo:

```text
SSLE_SECURITY_ALERT Telemetry fraud detected device_id=rogue-sensor-99 score=6.0 rules=UNTRUSTED_DEVICE (+3.0);TEMP_OUT_OF_BOUNDS (+3.0) source_ip=<origem> temperature=95.00
```

### 12.5. Confirmar os alertas no Wazuh

Consultar diretamente no manager os alertas gerados (regras `100240` e `100241`):

```bash
sudo incus exec wazuh-container -- \
  grep -E '100240|100241|Telemetry fraud' /var/ossec/logs/alerts/alerts.json | tail -10
```

Limpar o pod temporário:

```bash
sudo incus exec k3s-master -- k3s kubectl -n ssle-project delete pod test-client
```

Guardar no relatório as seguintes evidências:

- Resposta `201 Created` para a leitura legítima do `sensor-001` com `X-Spam-Flag: NO`.
- Resposta `422 Unprocessable Entity` para o ataque com `X-Spam-Flag: YES` e pontuação detalhada.
- Log estruturado `SSLE_SECURITY_ALERT Telemetry fraud detected`.
- Métrica `service_security_events_total{threat="telemetry_fraud"}` e gauge `sensor_reputation_score` no Prometheus.
- Alertas Wazuh regras `100240` e `100241`.

## 13. Remover o deployment K3s

```bash
sudo incus exec k3s-master -- k3s kubectl delete namespace ssle-project
```

Esta operação remove os recursos do namespace, incluindo os dados persistentes associados às PVC.

## 14. Limpar o ambiente

```bash
sudo incus stop -a
```
