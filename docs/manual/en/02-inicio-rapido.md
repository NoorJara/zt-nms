# 02 · Quick start: your first monitored device

**Goal.** Get a device identified, with its data in view and alerts, in about 15 minutes.
**Permissions.** An administrator to create the credential; an operator is enough to add the node and choose what to monitor.
**Prerequisites.** zt-nms installed ([INSTALL.md](../../INSTALL.md)); the management IP of a device with SNMP enabled and its v2c
community (or v3 user); network access from the zt-nms server to that device.

> **Before loading real data**, read «Web access: management network or HTTPS proxy» in INSTALL.md (section 2.6): without HTTPS,
> passwords travel in clear text over the network.

## Step 1. Log in and change the password

Open `http://<server>:8480` (the port is chosen by the installation). The installer showed a *temporary password* for the `admin`
administrator **only once**.

![Login screen](../../capturas/demo-presentacion/ingreso-en.png)
*Figure 1. Login screen.*

The first time, zt-nms asks you to change it before continuing: **Current password**, **New password** and **Repeat new password**
(at least 10 characters and different from the user name).

![Password change](../../capturas/demo-presentacion/cambiar-contrasena-en.png)
*Figure 2. Mandatory password change on first login.*

## Step 2. Create an SNMP credential

*Role: administrator.* **Inventory → Credentials → SNMP**: create a v2c (community) or v3 profile and pick it as **Default profile**
if you want every node to use it. Secrets are stored encrypted and never shown again. **Test credentials** checks the profile
against an IP before you use it.

![Credentials](../../capturas/demo-presentacion/credenciales-en.png)
*Figure 3. Inventory → Credentials.*

## Step 3. Add the node

**Inventory → Add node**:

1. **Management IP**: the one SNMP and CLI will use.
2. **Site**: the mnemonic of the site where the device is. If it does not exist, it is created with the node (**Site data if new**
   appears).
3. **SNMP credential**: "inherit" (uses the default profile) or choose a saved profile.
4. Under **What to monitor**, leave **Discover and choose later** for the first devices.
5. **Test credentials** (optional but recommended), then **Add and onboard**.

![Node creation form](../../capturas/demo-presentacion/agregar-nodo-en.png)
*Figure 4. Creation form. Advanced fields (prompt, backup credential, vendor hints) are collapsed.*

On saving, zt-nms identifies the device and discovers its interfaces, neighbors and the catalog of what it exposes. If the device
does not answer, the node is saved anyway and its page states the reason.

## Step 4. Review the device page

**Inventory → Nodes →** the node. The **device page** shows the name, vendor, family, model, operating system and the credential
used. If a discovery stage failed, it states the reason; **Re-discover** repeats the whole discovery.

![A node's device page](../../capturas/demo-presentacion/ficha-atn-en.png)
*Figure 5. Device page of an already discovered node.*

## Step 5. Choose what to monitor

From the device page, **Open catalog**. Check what you want to collect, press **Review selection** and confirm with **Activate monitoring of N items**. Details in [07 · Monitoring](07-monitoreo.md).

![Node catalog](../../capturas/demo-presentacion/catalogo-en.png)
*Figure 6. Catalog with the recommended items checked (★).*

## Step 6. See the first data

After the first collection round (from a few seconds to a few minutes, depending on the interval), **Data** on the node shows the
charts of what you activated, with a **Period** selector.

![A node's time series](../../capturas/demo-presentacion/datos-en.png)
*Figure 7. Charts of what is being monitored.*

![Demo: the whole flow, from Inventory → Nodes to activated monitoring](../../capturas/demo-presentacion/demo-agregar-nodo-en.gif)
*Figure 8. The whole flow in one animation (English interface, synthetic lab device).*

## Expected result

- The node appears in **Inventory → Nodes** with its full identification.
- **Home** counts the node under «Node availability».
- The items you confirmed show data in **Data**.

## What traffic zt-nms generates toward a device

With **Discover and choose later** no metrics are collected until you confirm them, **but the device is not left without queries**.
In the meantime zt-nms:

- checks that it answers over SNMP **every 5 minutes** if it has an applicable SNMP profile and the collector does not cover it yet
  (`ZTNMS_STATUS_CHECK_S`);
- **rediscovers** it completely **every 24 hours** by default (`ZTNMS_REDISCOVERY_INTERVAL_S`; a policy can change it and set a time
  window);
- with CLI access and if the policy allows it, re-reads the **LLDP neighbors every 12 hours**.

Once items are activated, the reads at the intervals you chose are added.

## Common errors

| Symptom | What to check |
|---|---|
| The node stays "not monitored" and unidentified | The management IP, the chosen SNMP profile (correct community or v3 user?) and that the device allows SNMP from the server's IP |
| The page says «CLI pending verification» | zt-nms does not send credentials to a device whose SSH identity an administrator has not accepted: accept it in **Operations → CLI → Device SSH identity** |
| The catalog is empty | Discovery did not finish or failed: see the reason on the device page and use **Re-discover** |
| No data appears in **Data** | Did you confirm the selection? Checking does not activate anything. Look at **System → Health** (last useful job and next expected poll) |

## Links

- Next: [03 · User interface](03-interfaz.md)
- Installation and first steps for the administrator: [INSTALL.md](../../INSTALL.md)
