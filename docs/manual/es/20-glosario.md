# 20 · Glosario

| Término | Significado en zt-nms |
|---|---|
| **Alerta** | Condición abierta sobre un nodo o interfaz, por una regla de métrica o un trap. Se cierra con evidencia |
| **Auditoría** | Registro de solo anexar de quién hizo qué y cuándo |
| **Catálogo** | Lo que un equipo realmente expone tras el descubrimiento, por categoría |
| **CLI (solo lectura)** | Comandos `display`/`show` de una lista permitida por el perfil, sin texto libre ni modo configuración |
| **Consola SAFE** | Acceso por puerto serie, vía un servidor de consolas, para leer un equipo cuya gestión no responde |
| **Descubrimiento** | Identificar el equipo y leer lo que expone (SNMP y CLI) |
| **DDM** | Diagnóstico digital de ópticas (potencias, temperatura) |
| **Evento** | Registro de algo que pasó (alta, cambio de estado, descubrimiento). No es la auditoría |
| **Grafo externo** | Fuente de datos de transporte (Neo4j) leída en solo lectura |
| **Ítem por OID** | Métrica definida por el operador con su OID, cuando ningún perfil la cubre |
| **LLDP** | Protocolo de vecinos; zt-nms lo lee solo por CLI |
| **MIB** | Descripción de objetos SNMP de un fabricante; sirve para nombrar y explicar |
| **Nemónico** | Código corto de un sitio (por ejemplo ZZ902) |
| **Nodo** | Equipo de red que zt-nms monitorea |
| **OID** | Identificador numérico de un objeto SNMP |
| **Perfil** | Descripción de *cómo entender* una familia de equipos; no es una plantilla de métricas |
| **Poller** | Servicio que recolecta lo que se activó |
| **Política** | Dice *cómo y cuándo* recolectar y qué activar del catálogo; nunca lista OIDs |
| **RAG** | Búsqueda en guías cargadas que el asistente cita |
| **Reconocer** | Anotar que se tomó nota de una alerta; no la cierra |
| **Rol** | Función del nodo (PE, P, agregación, acceso, transporte, otro) |
| **Sitio (POP)** | Lugar donde están los equipos; todo nodo pertenece a uno |
| **SNMP v2c / v3** | Protocolo de consulta; v2c con comunidad, v3 con usuario y claves |
| **Trap** | Aviso que un equipo envía por SNMP; se reciben v2c |
| **`zt-trapd`** | Servicio que recibe traps |
| **`ZTNMS_*`** | Variables de configuración del servidor, en el `.env` |

## Enlaces

- Anterior: [19 · Casos prácticos](19-casos.md) · Índice: [Manual](index.md)
