# 04 · Credentials

**Goal.** Record once how to log in to devices (SNMP, SSH/Telnet and SAFE consoles) and reuse it on every node.
**Permissions.** Administrator (create and edit); operator (choose them when adding nodes).
**Prerequisites.** Know the device's SNMP v2c community or v3 user and keys; for the CLI, an SSH/Telnet user and password.

## How they work

Credentials are **named profiles** chosen when adding or importing a node; the node stores the *name*, not the secret. Secrets are
stored **encrypted** in the database (the key is `ZTNMS_SECRET_KEY` on the server) and are **never shown again**. An import file
never carries keys: only the name of an already saved credential.

Inheritance is **node → site → default profile**: the node uses its own credential; if it has none, the site's; if neither, the
default profile.

![Credentials](../../capturas/demo-presentacion/credenciales-en.png)
*Figure 1. Inventory → Credentials, with its tabs.*

## The tabs

| Tab | What it is for |
|---|---|
| **SNMP** | v2c (community) or v3 profiles used by discovery and collection. A credential can be marked **"use for traps"**: only traps whose community belongs to such a profile are accepted |
| **SSH/Telnet** | Users and passwords for the read-only CLI. A named set exists, with **backup credentials** tried if the first one is rejected |
| **SAFE consoles** | Console servers (one TCP port per serial line), their lines and each line's credential |
| **Assign to nodes** | Assigns a credential to many nodes at once, with per-node review before confirming |

## Procedure: create an SNMP credential

1. **Inventory → Credentials → SNMP → new credential**.
2. Choose **v2c** (community) or **v3** (user, security level and keys) and give it a name that identifies it (for example
   `lab-huawei`).
3. Use **Test credentials** against a device's IP to check that it answers before saving.
4. If you want every node to use it without further instruction, choose it as **Default profile**.

When adding a node you can also create a credential without leaving the form (**+ New credential**).

## Procedure: SSH/Telnet access

- On the node (creation or device page) choose the **access method**: inherit, SSH or Telnet, the credential and the port.
- **SSH requires accepting the device's identity before authenticating.** zt-nms does not send credentials to a device whose SSH key
  an administrator has not accepted. Accept it in **Operations → CLI → Device SSH identity** («Trust and continue»), one by one or
  in bulk. An accepted key that changes **blocks** access until reviewed.
- **Telnet** sends credentials in clear text and does not verify identity: use it only on an isolated management network. Telnet and
  SAFE console lines also ask for an authorization before being read.

## SAFE consoles

The SAFE console lets you **read** a device through its serial port when its usual management does not answer. In **SAFE consoles**
you register console servers and, for each line, the device expected at the prompt and whether it matches its `sysName`; identity is
verified **before** sending commands. Saving a node with a console **does not open sessions**.

![SAFE consoles](../../capturas/consola-safe/credenciales-consolas-safe-en.png)
*Figure 2. Console servers, assigned lines and identity verification.*

## Expected result

The credential appears in the list (without its secret), **Test credentials** answers and the node using it is identified.

## Common errors

| Symptom | What to check |
|---|---|
| **Test credentials** does not answer | Wrong community or v3 user, or the device does not allow SNMP from the zt-nms server's IP |
| The node stays «CLI pending verification» | Its SSH identity has not been accepted (**Operations → CLI → Device SSH identity**) |
| A trap arrives «rejected» | Its community does not belong to a profile marked "for traps", or the source is unknown |
| I changed `ZTNMS_SECRET_KEY` and credentials cannot be read | The key must be the one they were saved with; use the «Change `ZTNMS_SECRET_KEY`» procedure in [INSTALL.md](../../INSTALL.md) |

## Links

- Previous: [03 · Interface](03-interfaz.md) · Next: [05 · Inventory](05-inventario.md)
