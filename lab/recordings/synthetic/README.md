# Grabaciones sintéticas del lab

Escritas para zt-nms. **Ninguna contiene datos de equipos reales ni de la red de la empresa.**

| Archivo | Qué es | Generador |
|---|---|---|
| `generic-linux.snmprec` | net-snmp Linux con contadores que avanzan | — |
| `huawei-atn-sim.snmprec` | Huawei ATN 910C-B sintético con todas las categorías del catálogo | `lab/scripts/gen_huawei_atn_sim.py` |
| `ericsson-minilink-ficticio.snmprec` | **FICTICIO** (M11, ADR-044): MINI-LINK TN con valores inventados | `lab/scripts/gen_ericsson_minilink_ficticio.py` |

`ericsson-minilink-ficticio` existe porque la grabación real del TN (`librenms/ericsson-tn_tn`) no trae modulación
adaptativa (ACM) ni capacidad. Sus OIDs son los que define XF-RADIOLINK-RLT-MIB (compila en el repo) pero los
valores son inventados: prueba que el perfil lee esas tablas, **no** que un TN real responda así. No se modifican
las grabaciones existentes.
