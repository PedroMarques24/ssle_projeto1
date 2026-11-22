# PENDÊNCIAS PARA A ENTREGA — o que preciso que confirmes/forneças

O relatório está revisto de forma cirúrgica: erros técnicos corrigidos, afirmações não
suportadas pelos logs retiradas ou reescritas como "configurado mas não observado", e a
discussão tornada crítica. O que não consigo fazer sozinho está abaixo, por ordem de
prioridade. Está tudo a apontar para `tex/report.tex` + `tex/report.pdf`.

## 1. EVIDÊNCIAS (screenshots) — obrigatório para os \evidence do relatório

Há 3 caixas `[EVIDENCE TO INCLUDE]` no PDF. Preciso de capturas de ecrã (ou texto
copiado) para as preencher:

1. **Prometheus** (`http://<ip-k3s-master>:30090`):
   - gráfico de `service_http_rate_limited_total` a subir durante a rajada de 30;
   - painel Targets (todos UP) e Rules (alertas carregados);
   - gauge `sensor_reputation_score{device_id="rogue-sensor-99"}` (ou o valor 0).
2. **Wazuh dashboard** (`https://<ip-wazuh>/` → Threat Hunting):
   - alerta **100220** (Shellshock) — existe garantidamente em `alerts.json`
     (execução de 01:02 UTC), deve aparecer no dashboard;
   - alerta **100240** (Telemetry fraud) — idem (execuções de 00:02 e 01:13 UTC);
   - procurar também `rule.id:100229`, `rule.id:100230`, `rule.id:100241` e
     `full_log:*SSLE_RATE_LIMIT*` — **diz-me o que aparecer** (mesmo que nada).

Se os containers Incus ainda estiverem a correr, isto são 10 minutos. Se já estiverem
parados: `sudo incus start wazuh-container k3s-master k3s-node1` (o dashboard guarda
os alertas em disco, não é preciso repetir ataques).

## 2. CONFIRMAÇÕES FACTUAIS (não tenho como verificar)

- **Autoria/número**: o PDF diz "Pedro Marques — 118895". Confirma que está certo.
- **Data**: 22 de novembro de 2026. É a data de entrega correta?
- **Idioma**: o relatório está em inglês; o guião não impõe idioma. Confirma que o
  professor aceita inglês (senão diz-me e converto o essencial, mas isso já não é
  "cirúrgico" — decide depressa).
- **Formato de entrega**: PDF único? Repositório (git remote) a entregar junto?
  Limites de páginas? Página de rosto própria da faculdade?
- **Demo**: há demonstração em classe mais tarde — queres que deixe o `run_all.sh`
  a pointed para repetir a demo, ou o ambiente pode ser desmontado depois da entrega?

## 3. SE TIVERES ~30 MINUTOS (melhora a secção do Shellshock)

O ponto fraco honesto do relatório é que o `firewall-drop` nunca bloqueou o atacante.
A minha explicação (INPUT chain vs. tráfego FORWARD pod-a-pod no K3s) é plausível mas
inferida. Para a confirmar ou refutar:

1. Repetir só a secção 11 do `run_all.sh` (ou manualmente: ataque + pedido seguinte).
2. No nó onde corre o pod analytics, **antes e depois** do ataque:
   `sudo incus exec k3s-master -- iptables -L INPUT -n` (e `iptables -L FORWARD -n`,
   e o mesmo no k3s-node1). Se aparecer uma regra DROP com o IP do pod atacante,
   diz-me em que chain e nó — ajusto a análise do relatório em 5 minutos.

Se não tiveres tempo, fica como está: a análise atual é honesta e diferencia
"observado" de "inferido".

## 4. DECISÕES QUE FICARAM PENDENTES NO TEXTO

- Mantive as caixas `\evidence{}` como placeholders — quando tiveres as capturas,
  meto-as como `\includegraphics` (diz-me a pasta, ex.: `tex/figs/`).
- O abstract e as conclusões agora assumem que os alertas 100229/100230/100241
  **não** existem no dashboard. Se o ponto 1.2 mostrar o contrário, avisa e eu
  volto a marcá-los como observados.

## 5. O QUE JÁ ESTÁ FEITO (não precisas de tocar)

- Métricas corrigidas para os nomes/labels reais (`status`, `source_ip`,
  `temperature_readings_ingested_total`, etc.).
- Tabela de defesas agora distingue "configurado" vs "observado".
- Post-mortem do Shellshock reescrito para o que aconteceu: 403 confirmado,
  pedido seguinte **passou** (200), 100220 disparou numa execução anterior,
  resposta ativa nunca bloqueou — com explicação técnica.
- Post-mortem da fraude com os outputs reais (201/rep 100; 422/score 6.0/rep 40;
  rajada 8×110 rejeitada) e a crítica de que `ABNORMAL_GRADIENT`/`CADENCE_BURST`
  nunca podem disparar para um dispositivo nunca aceite (histórico só se grava em
  leituras aceites).
- Rate limit: 20×200/10×429 confirmado; explicado porque a query Prometheus veio
  vazia (rate de 1m precisa de 2 scrapes de 15s).
- Nova subsecção "What was and was not validated" e conclusões reescritas
  (contribuição iv: resultado negativo documentado — o guião diz que isso vale
  pontos).
- `report.pdf` recompilado, sem erros.
