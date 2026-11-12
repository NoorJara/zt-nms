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
