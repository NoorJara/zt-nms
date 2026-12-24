# 09 · Charts: time series

**Goal.** See and read the history of what is monitored.
**Permissions.** Everyone. **Prerequisites.** Active items on a node ([07 · Monitoring](07-monitoreo.md)) and at least one collection round.

## Procedure

1. On the node's device page, **Data**.
2. Choose the **Period** (24 hours and others) and press **View**.
3. At the top it says how many items are active and the time of the last reading.
4. Links: **Back to node** and **Catalog (what to monitor)**.

![A node's data](../../capturas/demo-presentacion/datos-en.png)
*Figure 1. Charts of what is being monitored: sensor temperature, CPU, memory, traffic…*

## How to read a chart

- **Continuous line**: valid readings stored by the poller.
- **Gap («No samples»)**: there was no reading (before the item was activated, or the device did not answer). It is not a state.
- **Point**: a single reading at that moment.
- For **state** items (for example an interface's `up`/`down`), the legend distinguishes "expected state" from "unexpected state".

Raw data is kept 30 days by default and an hourly aggregate is kept longer (365 days) (`ZTNMS_RETENTION_RAW_DAYS`,
`ZTNMS_RETENTION_1H_DAYS`; TimescaleDB does the purge and **System → Health** warns if expired data was not deleted).

## Expected result

The chart shows points at the cadence of the chosen interval. If you have just activated the item, wait for the first round.

## Common errors

| Symptom | What to check |
|---|---|
| The chart is empty | Is the item active? Has the interval elapsed? Check **System → Health**: last useful job and next expected poll |
| Gaps in the line | The device did not answer in those readings: look at the node's events and availability |
| I only see one point | There was a single reading in the period; widen the period or wait for more rounds |

## Links

- Previous: [08 · Import](08-importacion.md) · Next: [10 · Alerts](10-alertas.md)
