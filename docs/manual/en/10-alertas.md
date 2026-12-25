# 10 · Alerts

**Goal.** Handle, understand and close alerts, and adjust the rules that generate them.
**Permissions.** Operator (acknowledge, edit rules); read-only (view). **Prerequisites.** Monitored items or received traps.

## The four tabs

**Monitoring → Alerts** has: **Active**, **History**, **Trap events and rules** and **Metric rules**.

![Active alerts](../../capturas/demo-presentacion/alertas-en.png)
*Figure 1. Active alerts: counters by severity and filters.*

**Active** shows counters by severity (critical, warnings, informational, acknowledged) and filters by **Status**, **Severity**,
**Site**, **Type**, **Node** and dates. Each row has severity, alert (linked to its detail), node, site, since when, status and the
**Acknowledge** button.

## Procedure: handle an alert

1. In **Active**, open the alert to see its **detail**: severity and status, node, origin (SNMP trap or metric rule), when it opened
   and, if it closed, **when and why**.
2. Review the **evidence** and the **Timeline**, an append-only record: nothing is edited or deleted.
3. **Acknowledge** means you took note; it **does not close it**.
4. **Ask about this alarm** opens the assistant already scoped to that alert ([14 · Artificial intelligence](14-ia.md)).

![Detail of an alert opened by a trap](../../capturas/demo-presentacion/alerta-trap-en.png)
*Figure 2. Alert detail: origin, evidence and timeline.*

## When an alert closes

An alert closes by itself **only with evidence**: for example, a later poll showing the port "up". If an item stops being monitored
or the rule changes, the alert closes *without confirmed recovery* and the timeline says so. A recovery that the evidence does not
support is never declared.

## Alarm for a node that does not answer

When the alert of a node that stopped answering opens, zt-nms runs a **read-only diagnosis** tied to that episode: ICMP → SNMP →
SSH/Telnet over the management IP and, only if all of that fails, the node's **SAFE console line** (with identity verified before
sending commands). Each attempt is recorded with its result, time and path.

The alert also carries a **transport and evidence report**: the probable segment, what allows pointing at it, what happened, the
probable cause, what to check first, evidence for and against, missing data, the cited guide and the audits of the last 24 h. It
distinguishes what was observed from what is recorded on the map and does not declare a cause the evidence does not support.
zt-nms writes it with rules, without a language model.

![Report for the alarm of a node without management](../../capturas/consola-safe/informe-alarma-en.png)
*Figure 3. Transport and evidence report.*

## Metric rules

**Metric rules** defines thresholds per rule; the editor has a **preview**. Factory values come from a rules file (CPU, memory,
temperature, interface down, errors, optical power…) and can be adjusted per batch or per node.

![Rule editor with preview](../../capturas/ronda-3/regla-editor-vista-previa-en.png)
*Figure 4. Metric rule editor with preview.*

## Alarm life cycle

An alarm can open, worsen, improve and recover; if the device stops answering the node-without-response alarm opens, and if the item
is deactivated it closes without recovery. The gallery in `docs/capturas/ciclo-alarmas/` walks through the whole cycle:

| 1 · opens | 2 · worsens | 3 · improves | 7 · recovers |
|---|---|---|---|
| ![](../../capturas/ciclo-alarmas/1-abre-en.png) | ![](../../capturas/ciclo-alarmas/2-empeora-en.png) | ![](../../capturas/ciclo-alarmas/3-mejora-en.png) | ![](../../capturas/ciclo-alarmas/7-se-recupera-en.png) |

## Expected result

Open alerts reflect real problems and close with evidence; the history keeps when and why.

## Common errors

| Symptom | What to check |
|---|---|
| No alert opens for an outage | The item must be monitored and the rule active (**Metric rules**) |
| The alert does not close by itself | A later reading proving recovery is missing: silence does not close it |
| Too many warnings from a threshold | Adjust the rule's threshold (per batch or per node) with the preview |
| An alert says "closed without confirmed recovery" | The item stopped being monitored or the rule changed; there was no evidence of recovery |

## Links

- Previous: [09 · Charts](09-graficos.md) · Next: [11 · SNMP traps](11-traps.md)
