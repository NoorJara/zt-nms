# 11 · SNMP traps

**Goal.** Understand which traps zt-nms receives, how it explains them and how to turn them into alerts with your own rules.
**Permissions.** Operator (rules); read-only (view). **Prerequisites.** Devices configured to send SNMP v2c traps to the zt-nms
server (UDP port of the `zt-trapd` service) and a credential marked **"use for traps"**.

## What is received and what is rejected

`zt-trapd` receives **SNMP v2c** traps and explains them with the loaded MIBs. **Alerts → Trap events and rules** has three
sub-tabs: **Received traps**, **Trap rules** and **L2 loop correlation**.

![Received traps](../../capturas/demo-presentacion/traps-en.png)
*Figure 1. Received traps, with filters by type, OID, node or source and last hours.*

| State | What it means |
|---|---|
| **received** | Came from a known device with an accepted community. It is associated to the node and the exact interface (for example `linkDown` with its `ifIndex`), and an **Open** link leads to the alert it opened. Full variables are shown under «N variables» |
| **rejected** | Came from an unknown source or with an unaccepted community. Only communities of profiles marked "for traps" are accepted. **The community is never stored** |

> **Current limit.** v2c traps are received. v1 and v3 traps are deferred. It was not tested with traps from real devices: the lab
> uses a synthetic generator.

## Explained traps

Each trap is shown with its meaning according to the loaded MIBs (import the vendor's in **Operations → MIBs**). Without an exact
definition, the OID is shown and it says it could not be resolved. From a trap you can open the rule that watches it.

![A trap already interpreted](../../capturas/tuning/trap-interpretado-en.png)
*Figure 2. A trap with its explanation according to the MIB.*

## Trap rules

The operator defines **which trap opens a fault**, visible on Home and in the chat: in **Trap rules** you choose the OID, the
conditions, the grouping (device + VLAN + MAC, for example), how many receptions in what window open the alarm and which trap closes
it. A trap missing any grouping field does not count and this is reported. If there is no recovery trap, the alarm is closed by
hand: **silence does not prove recovery**.

## L2 loop correlation

The **L2 loop correlation** sub-tab joins MAC flapping traps with other signals (STP changes, interface states) to suggest a
possible layer-2 loop. A MAC flapping trap **alone does not prove a loop**: the system presents it as a hypothesis.

## Life cycle of an alert opened by a trap

| Opens by trap | Closes by poll |
|---|---|
| ![](../../capturas/ciclo-alarmas/8-trap-abre-en.png) | ![](../../capturas/ciclo-alarmas/9-trap-cerrada-en.png) |

## Expected result

Traps from known devices appear as "received" and associated to their node and interface; the rest, as "rejected".

## Common errors

| Symptom | What to check |
|---|---|
| All traps show "rejected" | The community does not belong to a profile marked "for traps", or the source is not a registered node |
| No traps arrive | The device must point at the server's IP and the UDP port of `zt-trapd` must be reachable; large bursts need a bigger UDP buffer (`sysctl net.core.rmem_max`) |
| The trap is not explained | The vendor MIB has not been imported |
| No alert opens with a trap | There is no trap rule watching it, or the reception threshold was not reached |

## Links

- Previous: [10 · Alerts](10-alertas.md) · Next: [12 · Topology](12-topologia.md)
