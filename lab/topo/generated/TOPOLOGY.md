# Topología esperada del laboratorio (generado)

Generado por `lab/scripts/gen_lab_topology.py` desde `lab/topo/topology.yaml`. **Todo es ficticio.** `<-->` = vecinos LLDP recíprocos; `-->` = el vecino solo se ve desde un extremo; `-.-` = enlace de transporte.

```mermaid
graph LR
  pe1["PE-RAN-LAB1<br/>172.31.10.110<br/>PE-RAN (Huawei NE8000)"]
  pe2["PE-RAN-LAB2<br/>172.31.10.111<br/>PE-RAN (Huawei NE40E/CX)"]
  r6k["R6K-LAB-TXL01<br/>172.31.10.112<br/>R6K (Ericsson Router 6000)"]
  atn["CSG-ATN-LAB-TXL03<br/>172.31.10.113<br/>ATN (Huawei ATN 910C)"]
  acsr["CSG-ACSR-LAB-TXL04<br/>172.31.10.114<br/>ACSR (Huawei)"]
  rc["RC-SW-LAB-TXL05<br/>172.31.10.115<br/>Transporte (Raisecom ROS)"]
  mw["MW-TN-LAB-TXL05<br/>172.31.10.116<br/>Transporte (Ericsson MINI-LINK TN)"]
  iso["CSG-ATN-AISLADO-TXL06<br/>172.31.10.117<br/>ATN (Huawei ATN 910C)"]
  pe1 <-->|"L1: GigabitEthernet0/8/0 / GigabitEthernet0/3/4"| pe2
  pe1 <-->|"L2: GigabitEthernet0/8/1 / GigabitEthernet0/2/0"| atn
  pe2 <-->|"L3: GigabitEthernet0/3/5 / GigabitEthernet0/2/1"| atn
  atn <-->|"L4: GigabitEthernet0/2/2 / GigabitEthernet0/2/0"| acsr
  pe1 -->|"L5: GigabitEthernet0/8/2 / port ethernet 6/1"| r6k
  acsr <-->|"L6: GigabitEthernet0/2/1 / gigaethernet1/2/1"| rc
  rc -.->|"L7: gigaethernet1/2/2 / ficticio-ge-1"| mw
  %% iso is isolated on purpose
```

## Nodos

| Nodo | IP | Sitio | Rol | Familia | Simulación | CLI |
|---|---|---|---|---|---|---|
| `PE-RAN-LAB1` | 172.31.10.110 | TXL01 | PE | PE-RAN (Huawei NE8000) | **recording** | huawei_vrp |
| `PE-RAN-LAB2` | 172.31.10.111 | TXL02 | PE | PE-RAN (Huawei NE40E/CX) | **recording** | huawei_vrp |
| `R6K-LAB-TXL01` | 172.31.10.112 | TXL01 | agregacion | R6K (Ericsson Router 6000) | **generic** | — |
| `CSG-ATN-LAB-TXL03` | 172.31.10.113 | TXL03 | acceso | ATN (Huawei ATN 910C) | **generic** | huawei_vrp |
| `CSG-ACSR-LAB-TXL04` | 172.31.10.114 | TXL04 | acceso | ACSR (Huawei) | **generic** | huawei_vrp |
| `RC-SW-LAB-TXL05` | 172.31.10.115 | TXL05 | transporte | Transporte (Raisecom ROS) | **recording** | raisecom_ros |
| `MW-TN-LAB-TXL05` | 172.31.10.116 | TXL05 | transporte | Transporte (Ericsson MINI-LINK TN) | **ficticio** | — |
| `CSG-ATN-AISLADO-TXL06` | 172.31.10.117 | TXL06 | acceso | ATN (Huawei ATN 910C) | **generic** | huawei_vrp |

## Enlaces y vecinos LLDP esperados

| Enlace | Extremo A | Extremo B | LLDP | Tipo | Para qué |
|---|---|---|---|---|---|
| L1 | `PE-RAN-LAB1` `GigabitEthernet0/8/0` | `PE-RAN-LAB2` `GigabitEthernet0/3/4` | recíproco | ethernet | núcleo PE–PE |
| L2 | `PE-RAN-LAB1` `GigabitEthernet0/8/1` | `CSG-ATN-LAB-TXL03` `GigabitEthernet0/2/0` | recíproco | ethernet | uplink principal del acceso |
| L3 | `PE-RAN-LAB2` `GigabitEthernet0/3/5` | `CSG-ATN-LAB-TXL03` `GigabitEthernet0/2/1` | recíproco | ethernet | enlace REDUNDANTE del acceso |
| L4 | `CSG-ATN-LAB-TXL03` `GigabitEthernet0/2/2` | `CSG-ACSR-LAB-TXL04` `GigabitEthernet0/2/0` | recíproco | ethernet | ATN → ACSR |
| L5 | `PE-RAN-LAB1` `GigabitEthernet0/8/2` | `R6K-LAB-TXL01` `port ethernet 6/1` | solo PE-RAN-LAB1 | ethernet | PE → R6K (solo lo ve el PE) |
| L6 | `CSG-ACSR-LAB-TXL04` `GigabitEthernet0/2/1` | `RC-SW-LAB-TXL05` `gigaethernet1/2/1` | recíproco | ethernet | ACSR → Raisecom |
| L7 | `RC-SW-LAB-TXL05` `gigaethernet1/2/2` | `MW-TN-LAB-TXL05` `ficticio-ge-1` | solo RC-SW-LAB-TXL05 | transport | Raisecom → radioenlace MINI-LINK (solo lo ve el Raisecom) |

## Familias con simulación genérica o ficticia (pendientes de datos reales)

- **R6K (Ericsson Router 6000)** (`R6K-LAB-TXL01`, generic): simulación GENÉRICA con la grabación de un SSR 8020 (IPOS); el R6K real está pendiente. Sin LLDP por CLI (no hay parser Ericsson)
- **ATN (Huawei ATN 910C)** (`CSG-ATN-LAB-TXL03`, generic): ATN sintético escrito para el lab (todas las categorías del catálogo); el ATN real está pendiente
- **ACSR (Huawei)** (`CSG-ACSR-LAB-TXL04`, generic): simulación GENÉRICA (reutiliza el ATN sintético): el patrón de la familia acsr está sin validar, falta un sysDescr/sysObjectID reales
- **Transporte (Ericsson MINI-LINK TN)** (`MW-TN-LAB-TXL05`, ficticio): FICTICIO (ADR-044): modulación adaptativa y capacidad inventadas; sin LLDP por CLI (no hay parser Ericsson)
- **ATN (Huawei ATN 910C)** (`CSG-ATN-AISLADO-TXL06`, generic): nodo AISLADO a propósito: sin ningún enlace ni vecino

## Familias con grabación real de un equipo de esa familia

- **PE-RAN (Huawei NE8000)** (`PE-RAN-LAB1`): grabación real de un NE8000 M8; el modelo de PE-RAN real (NE40E o CX) está pendiente de confirmar
- **PE-RAN (Huawei NE40E/CX)** (`PE-RAN-LAB2`): grabación real de un VRP sin modelo en el sysDescr (¿NE40E o CX?): pendiente del dato real
- **Transporte (Raisecom ROS)** (`RC-SW-LAB-TXL05`): grabación real de un Raisecom RAX711; el parser LLDP de Raisecom sigue con muestras sintéticas
