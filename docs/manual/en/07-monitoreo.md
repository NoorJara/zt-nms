# 07 · Monitoring: choosing what to collect

**Goal.** Choose, from a device's catalog, the metrics to collect, and leave that choice as a reusable policy.
**Permissions.** Operator (choose and apply policies); administrator (**How to collect**).
**Prerequisites.** An already discovered node ([02 · Quick start](02-inicio-rapido.md)).

## How it works

zt-nms uses no templates. After discovery it shows **what the device really has**, grouped by category (system, interfaces, optics,
protocols, environment…). You choose what to activate; until you confirm, **none of it is polled periodically** (the availability
check and rediscovery do run: see «What traffic zt-nms generates» in chapter 02).

> **Checking does not activate anything.** A checked box only prepares the selection. Monitoring starts when you confirm the review.

## Procedure: choose a node's metrics

1. **Inventory → Nodes.** On the node's row, the **«N items»** link opens its catalog (also from the device page: **Open catalog**).
2. Expand the category you care about. Each item shows a **checkbox**, a **★** if it is *recommended*, its **current reading** and a
   proposed polling **interval**, in seconds, which you can change.
3. Check what you want to collect. The per-category buttons help:
   - **Check recommended**: the ★ items of that category on this device;
   - **Check those recommended by the fleet**: those recommended by the profile plus what similar nodes already monitor (only appears
     if there is a fleet to compare with);
   - **Check the whole category** and **Uncheck the category**.
4. Review the intervals. At the bottom, the bar shows «**Found · chosen · to activate**».
5. Press **Review selection**: it opens the «Confirm monitoring of…» page listing what will be activated and what was already active.
6. Press **Activate monitoring of N items** (for example «Activate monitoring of 10 items»). Only then does collection start; **Back without changes** cancels it.

![Node catalog with a selection](../../capturas/demo-presentacion/catalogo-en.png)
*Figure 1. Catalog: checkboxes, ★ for recommended, current reading, interval (300 s) and the «Found · chosen · to activate» bar with
**Review selection**.*

## Policies: choosing for many devices

**Monitoring → What to monitor** stores **policies**: what to activate from each device's catalog, by category and with selectors
such as "only UP interfaces". A policy **never** contains lists of OIDs or metrics per device type; it applies to what each device
really exposes. It can be applied to a node, a selection, a vendor, a site or a role, **and also to what is discovered later**.

![Monitoring policies](../../capturas/demo-presentacion/que-monitorear-en.png)
*Figure 2. Monitoring → What to monitor.*

## When and how often it is collected

**Monitoring → How to collect** (administrator) sets the weekly **windows** for monitoring and rediscovery, the intervals and the
discovery budget. Values are inherited in this order: **global → site → role → node**; the most specific wins.

![How to collect](../../capturas/demo-presentacion/como-recolectar-en.png)
*Figure 3. Monitoring → How to collect.*

## Expected result

The confirmed items become active. After the first samples, **Data** on the node shows its charts with a **Period** selector; at the
top it says how many items are active and the time of the last reading.

![A node's data](../../capturas/demo-presentacion/datos-en.png)
*Figure 4. Data: time series of what is monitored.*

## Common errors

| Symptom | What to do |
|---|---|
| I checked items and there is no data | Confirmation is missing: press **Review selection** and then **Activate monitoring of N items** |
| The item is active but the chart is empty | Wait for the first round according to the interval; if much longer passes, see **System → Health**: the collector's *last useful job* and *next expected poll* |
| Data for an item that used to exist is missing | Check the device credentials and that the node still answers (state on Home and on the device page) |
| Optics, radio or another category does not appear | The device does not expose it or discovery did not read it: see the reason on the device page and use **Re-discover** |
| I want to deactivate a metric | In the catalog, uncheck it and confirm the review; you can also **Activate/deactivate an item** on a node selection from the Nodes list |

## Links

- Previous: [03 · Interface](03-interfaz.md)
- Collector health: earlier manual §9 · Charts: [09 · Charts](09-graficos.md)
- Policies: [`ARCHITECTURE.md`](../../ARCHITECTURE.md)
