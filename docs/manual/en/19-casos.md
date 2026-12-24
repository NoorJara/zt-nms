# 19 · Practical cases

Four complete scenarios, with the real interface steps. Device and site names come from the synthetic lab.

## Case 1 · Onboard a Huawei ATN (access device) and monitor what matters

**Goal.** Get a Huawei ATN identified, with interfaces, optics and sensors in view, and alerts.

1. **Inventory → Credentials → SNMP**: create or confirm the device's credential and check it with **Test credentials**.
2. **Inventory → Add node**: management IP, site, **Node type: ATN** (gives the default access role), SNMP credential and, if you want LLDP neighbors, CLI access with its credential.
   Leave **Discover and choose later**. **Add and onboard**.
3. If you used SSH, accept the device's identity in **Operations → CLI → Device SSH identity**.
4. Open the device page: check that the vendor is Huawei and review family, model and operating system (zt-nms deduces them from `sysObjectID` and `sysDescr`; the vendor hint in the creation form is only verified against that). If something failed, read the reason and use
   **Re-discover**.
5. **Open catalog**: check the recommended (★) items under **System** and **Interfaces**, and **Optics** if the device has them;
   **Review selection → Activate monitoring of N items**.
6. After a few minutes, **Data** shows the charts; the metric rules already watch what was activated.

![Device page of an access device](../../capturas/demo-presentacion/ficha-atn-en.png)

**Result.** Device identified, metrics active and alerts watching.

## Case 2 · Diagnose a `linkDown`

**Goal.** Understand why an interface-down alert opened.

1. On **Home**, press the critical alerts counter or open **Monitoring → Alerts → Active**.
2. Open the alert: origin (trap or metric), node, interface and the **evidence**. In **Received traps** the `linkDown` trap appears
   associated to its node and interface.
3. Check the live state: **Operations → Validator** on that node, or the **CLI** console with the interfaces command.
4. Look at **Impact if it goes down** on the device page to know which neighbors depend on the device.
5. If you need help, **Ask about this alarm** opens the assistant scoped to that alert.
6. **Acknowledge** the alert. It will close by itself when a later poll shows the interface "up".

![An alert opened by a trap](../../capturas/demo-presentacion/alerta-trap-en.png)

**Result.** Cause and scope known, alert acknowledged and closure with evidence.

## Case 3 · Import 100 devices

**Goal.** Load a whole spreadsheet without doing it one by one.

1. First create the SNMP and CLI credentials you will use, with clear names.
2. **Inventory → Import → Download template**. Fill in at least `ip_gestion` and `sitio`; use `credencial_snmp_primaria` with the
   **name** of a saved credential. Never put keys in the file.
3. Upload the file. Set the batch policy, or leave "choose later".
4. Review the **preview**: which rows are imported, which are not and why. Fix the file or the sites and confirm.
5. Follow the progress and the **batch review**. Choose what to monitor by capability and, at the end, **verify the samples**.
6. To fix something later in bulk (site, role, credentials), use **Update existing nodes**, with a preview per change.

> The volume was tested with synthetic spreadsheets of up to 10,000 rows; with 100 real production devices it is pending.

**Result.** The nodes are discovered and have the policy applied.

## Case 4 · Diagnosis with the AI assistant

**Goal.** Know what to check first when a device does not answer.

1. Open the "node without response" alert. You will see the **transport and evidence report** and the diagnosis attempts (ICMP,
   SNMP, CLI and, if they fail, the SAFE console).
2. **Ask about this alarm** and type "what should I check first?".
3. Read the answer with its **References** and **How this answer was obtained**. If it proposes a live diagnosis, confirm the
   button that names the device: typing does not connect.
4. Finish with the **Shift handover** to leave the summary for the next shift.

![The assistant with a device](../../capturas/demo-presentacion/ia-nodo-en.png)

**Result.** A checklist with evidence and what remains to be established, with no automatic actions on the network.

## Links

- Previous: [18 · Troubleshooting](18-problemas.md) · Next: [20 · Glossary](20-glosario.md)
