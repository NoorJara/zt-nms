# Plan zt-lab-vrp (aprobado)

## Arquitectura
4 nodos Huawei VRP sobre containerlab con vrnetlab (kind: huawei_vrp, VM QEMU dentro de contenedor):
- PE1 (NE40E) — lab/vendor-images/NE40E.img
- P (NE40E) — misma imagen
- PE2 (NE40E) — misma imagen
- CX (CX600) — lab/vendor-images/CX.img — un solo intento: si no arranca, se descarta y se sigue con 3 nodos

Topología: PE1–P–PE2 en cadena (MPLS core), CX conectado a PE1 como acceso.

## Red de gestión
- Red Docker: zt-lab-vrp-mgmt, 172.31.20.0/24, --internal (sin salida a internet ni a la red del host)
- NO agregar reglas iptables
- Cada nodo ~4 GB RAM (4 nodos = ~16 GB; la VM tiene 36 GB, alcanza)

## Decisiones (D1–D3)
- D1: usar containerlab con kind huawei_vrp (vrnetlab). Instalar containerlab si no está.
- D2: topología en `lab/vrp/topology.yml`, `make lab-vrp-up` y `make lab-vrp-down` en el Makefile.
  Capturas y logs del lab fuera de git (.gitignore).
- D3: validar perfiles Huawei (fingerprint, OIDs de CPU/memoria/interfaces/ópticos) contra los nodos VRP
  levantados. Si algún OID no responde en VRP virtualizado, documentarlo como limitación conocida.

## Reglas
- Solo prefijo zt-* en nombres Docker.
- Imágenes VRP no van a git ni al bundle (están en `lab/vendor-images/`, ya en .gitignore).
- Solo comandos read-only contra los nodos (display/show).
- Chequeo de memoria mínima: 32 GB.
- Si CX no arranca en el primer intento, skip y continuar con 3 nodos NE40E.

Después de validar los perfiles Huawei, cerrar M4: tag v0.4.0, bundle, test-install, test-upgrade 0.3.0→0.4.0.

## Resultado del intento (2026-11-12) — laboratorio NO operativo
- Se construyó la imagen vrnetlab (`hellt/vrnetlab`, directorio `huawei/huawei_vrp`, clon en `lab/reference/vrnetlab`,
  fuera de git) con la base `ghcr.io/srl-labs/vrnetlab-base:0.3.0`. Los `.img` son discos **VDI** de VirtualBox
  (no qcow2): se convirtieron con `qemu-img convert -f vdi -O qcow2` dentro de un contenedor `zt-*` y se
  etiquetaron `zt-lab/huawei_vrp:ne40e-lab` y `:ne40e-cx` (CX: un solo intento, usando el camino NE40E).
- `make lab-vrp-up` levantó los 4 contenedores (red `zt-lab-vrp-mgmt` `--internal`, sin iptables), pero **ninguna VM
  llegó al prompt `<HUAWEI>`** en 10 minutos: la consola serie no emite nada con disco virtio. Prueba directa con
  QEMU y disco **IDE** (`-snapshot`, 5 minutos): carga "Linux 4.4.73 / initial ramdisk" y no muestra más por serie.
- Conclusión: imágenes VDI incompatibles con el arranque de vrnetlab por consola serie (probablemente la consola
  del VRP no está en `ttyS0`). **Pendiente:** conseguir qcow2 oficial para vrnetlab, o probar otra configuración
  QEMU (VGA/otra consola, otro tipo de máquina). CX queda descartado (un solo intento, sin éxito); el lab de 3 nodos
  tampoco arranca por el mismo motivo.
- Los perfiles Huawei se validan por ahora con las grabaciones SNMP del simulador (`make profiles-check`,
  `lab/recordings/`), no con VRP virtualizado: **limitación conocida**.
- Quedan versionados `lab/vrp/topology.yml`, `lab/vrp/config/*.cfg` y `make lab-vrp-up/down`
  (`lab/scripts/vrp_lab.sh`, chequeo ≥ 32 GB) para retomarlo.
- Validación de perfiles Huawei con grabaciones: `make profiles-check` 11/11 casos OK (6 de `huawei-vrp`: NE8000, NE40E,
  NE05E, S5720, CE12804, ATN sintético). Con `--check-mib-names`, `hw_entity_state` y `hw_optical` quedan sin verificar
  (SKIP): `HUAWEI-ENTITY-EXTENT-MIB` no compila porque `HUAWEI-MIB` de la referencia falla con "Duplicate symbol
  USG6635F". Es un defecto de esa MIB, no del perfil.
