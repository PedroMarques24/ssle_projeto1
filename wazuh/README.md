# Wazuh integration

A integração deve separar monitorização quantitativa de correlação de segurança:

- **Prometheus**: disponibilidade, latência, throughput, CPU, memória e métricas de aplicação;
- **Wazuh**: logs, regras de segurança, agentes, correlação e active response;
- **Incus**: isolamento do laboratório e separação do manager dos nós K3s.

## Componentes

- `wazuh-container`: manager, API e dashboard já existentes do ambiente prático;
- `k3s-master`: agente Wazuh do nó de controlo;
- `k3s-node1`: agente Wazuh do nó worker.

## Ficheiros

- `local_rules.xml`: regras customizadas do projeto;
- `ossec.conf.snippet`: localfiles sugeridos para os agentes;
- `active_response.xml`: bloqueio curto inicial para Shellshock e repetidos erros 5xx.
- Regras `100229/100230`: detetam eventos `SSLE_RATE_LIMIT` e correlacionam 5 blocos HTTP em 10 segundos.

## Correlation workflow

```text
Prometheus metric anomaly
        |
        +-- corroboration --> Wazuh log event
                                  |
                                  +-- custom rule
                                  |       |
                                  |       +-- alert severity
                                  |
                                  +-- source IP/process/service identification
                                          |
                                          +-- limited active response
                                          +-- post-mortem evidence
```

## Recommended validations

1. Confirm agents are active in Wazuh.
2. Generate one controlled Shellshock or application error event.
3. Verify the event appears in Threat Hunting.
4. Correlate source, timestamp and affected service with Prometheus.
5. Test active response for 60 seconds only.
6. Restore network/firewall state and record evidence.

A resposta ativa deve ser testada apenas em IPs e interfaces privados do laboratório.
Não recriar nem reinstalar o `wazuh-container`; reutilizar a instalação, os
serviços e as credenciais já existentes nas aulas práticas.
