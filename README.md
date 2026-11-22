# Projeto 1 — Threat Detection, Monitoring and Prevention

Este diretório contém a implementação incremental do projeto. A primeira fase
implementa uma arquitetura de serviços mínima, executável localmente e
preparada para ser empacotada em containers:

```text
sensor -> ingestion -> storage -> analytics
             |
             +-> registry

Prometheus scrapes /metrics from the services
```

## Serviços

- `registry`: registo e descoberta de endpoints, com TTL e health checks.
- `ingestion`: recebe leituras, valida-as e encaminha-as para `storage`.
- `storage`: persiste leituras SQLite através de uma API própria.
- `analytics`: consulta `storage` e expõe médias e anomalias simples.
- `sensor`: cliente gerador de leituras para demonstração.

Todos os serviços HTTP expõem:

- `GET /healthz`: estado de liveness;
- `GET /metrics`: métricas em formato Prometheus.

Os serviços usam variáveis de ambiente para configuração. Não devem ser
introduzidos endereços fixos no código de aplicação.

Quando `SERVICE_URL` e `REGISTRY_URL` estão definidos, cada serviço
regista-se automaticamente no arranque, envia heartbeats periódicos e
remove-se do registry no shutdown. O modo manual está documentado em
[`commands.md`](./commands.md).

## Execução

Os comandos de instalação, arranque, testes e limpeza estão em
[`commands.md`](./commands.md), pela ordem em que devem ser executados.

## Prometheus

O ficheiro [`prometheus/prometheus.yml`](./prometheus/prometheus.yml) faz
scraping dos endpoints `/metrics` dos quatro serviços. As regras iniciais em
[`prometheus/alerts.yml`](./prometheus/alerts.yml) detetam:

- serviços indisponíveis;
- taxa elevada de respostas HTTP 5xx;
- latência p95 superior a um segundo.

Prometheus fica disponível em `http://localhost:9090` após o arranque.
A métrica `temperature_average_celsius` é exposta pelo storage e pode ser
consultada diretamente no Prometheus.

## Deployment Kubernetes/K3s

Os manifests em [`k3s/`](./k3s) implementam o namespace, deployments,
services, persistent volume claim e Prometheus no cluster K3s. A ingestão é
executada inicialmente com duas réplicas para demonstrar balanceamento e
identificação por pod.

Os procedimentos para construir, importar e executar a imagem nos nós Incus,
aplicar os manifests e verificar o deployment estão em
[`commands.md`](./commands.md), na secção Incus/K3s.

## Wazuh / SIEM

A integração preparada em [`wazuh/`](./wazuh) usa um manager Wazuh separado
num container Incus e agentes nos nós `k3s-master` e `k3s-node1`. Prometheus
continua responsável pelas séries temporais; Wazuh correlaciona logs, gera
alertas e prepara active response curta.

Os ficheiros incluem regras para erros HTTP 5xx repetidos, Shellshock e
atividade relacionada com C2/Meterpreter. Os comandos de instalação estão em
[`commands.md`](./commands.md), na secção Wazuh.

## Dashboards

Os dashboards personalizados devem separar três vistas: disponibilidade e
throughput no Prometheus, eventos e agentes no Wazuh, e correlação de incidentes
entre os dois sistemas. Um guia de criação, filtros e PromQL está em
[`commands.md`](./commands.md), na secção **Criar dashboards personalizados**.

## Próximas fases

- [x] Implementar o sensor gerador de leituras.
- [x] Forçar expiry de entradas inativas no registry.
- [x] Adicionar deployment para Incus/K3s.
- [x] Validar a ligação dos agentes Wazuh ao manager existente.
- [x] Preparar o primeiro cenário de carga HTTP limitada.
- [x] Implementar os três cenários de ameaça, com respostas controladas.
  - [x] Defesa HTTP por limite de taxa por origem (20 pedidos / 10 segundos).
  - [x] Deteção e mitigação de exploração Shellshock (CVE-2014-6271) com resposta ativa Wazuh.
  - [x] Deteção e mitigação de fraude na telemetria e data poisoning (reputation scoring / SpamAssassin).

O primeiro cenário é executado exclusivamente contra endereços privados do
laboratório. Todos os serviços incluem defesa por limite de taxa por IP:
20 pedidos por janela de 10 segundos. O excesso recebe HTTP 429, gera
`SSLE_RATE_LIMIT` nos logs e expõe `service_http_rate_limited_total` no
Prometheus. O script [`scripts/bounded_http_load.py`](./scripts/bounded_http_load.py) impõe no máximo 80 pedidos, concorrência 2 e timeout de 10 segundos. O
procedimento de baseline, execução e recolha de evidências está em
[`commands.md`](./commands.md), na secção **Ataque HTTP limitado**.

O segundo cenário aborda a exploração remota via Shellshock (CVE-2014-6271) através de cabeçalhos HTTP maliciosos (`User-Agent`, `Referer`, etc.). O middleware inspeciona os headers, rejeita a tentativa com HTTP 403, emite logs de segurança estruturados `SSLE_SECURITY_ALERT Shellshock attack detected` (recolhidos pelo Wazuh para a regra `100220`, nível 10) e expõe a métrica `service_security_events_total{threat="shellshock"}` com alerta Prometheus `ShellshockAttackDetected`. A resposta ativa do Wazuh (`firewall-drop`) bloqueia temporariamente o tráfego do IP atacante. O procedimento de ensaio está em [`commands.md`](./commands.md), na secção **11. Teste de exploração Shellshock e resposta ativa Wazuh**.

O terceiro cenário aborda fraude na telemetria, envenenamento de dados (data poisoning) e junk data (Reputation Systems do programa e pontuação heurística inspirada no SpamAssassin do Guião 6). O serviço de ingestão avalia cada leitura segundo regras heurísticas ponderadas (dispositivo desconhecido, valores térmicos impossíveis, gradientes abruptos e rajadas). Leituras com pontuação igual ou superior a 5.0 são marcadas com a flag de spam, rejeitadas com HTTP 422 Unprocessable Entity, decrementam a reputação do sensor e emitem `SSLE_SECURITY_ALERT Telemetry fraud detected`. O Prometheus regista a métrica `service_security_events_total{threat="telemetry_fraud"}` e o gauge `sensor_reputation_score`, acionando o alerta `TelemetryFraudDetected`. O Wazuh correlaciona o incidente através das regras `100240` e `100241` (nível 12), acionando resposta ativa `firewall-drop` em caso de ataque repetido. O procedimento de ensaio está em [`commands.md`](./commands.md), na secção **12. Teste de fraude na telemetria (Data Poisoning) e motor de reputação**.

O sensor gera automaticamente uma leitura a cada cinco segundos por defeito,
aciona a ingestão e pode ser suspenso através de
`POST /sensor/disable`. Consulta o estado em `GET /sensor`.
