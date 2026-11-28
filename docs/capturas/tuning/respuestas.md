# Respuestas literales del chat (dev :8480, 2026-11-27 23:37 UTC, `llama3.1:8b`, datos SINTÉTICOS)

Alerta #383. Los enlaces de documento apuntan a la guía cargada en esa pasada (#76); la que queda en dev es la #77 (mismo texto, recargada tras la prueba sin guía).

## ¿Qué pasó?

```text
¿Qué pasó?

Alcance: Alerta #383 · MAC flapping recurrente · SINTETICO-traps

Contexto: alerta #383

Qué se observó
Alerta #383 «MAC flapping recurrente — SINTETICO-SW-1 · VLAN 300, MAC 00:11:22:33:44:cc», severidad crítica, desde el 2026-11-27 23:35 UTC: abierta (hace 2 min), pendiente. Equipo: SINTETICO-SW-1 (198.18.99.1). Registro de la alerta #383
Última observación de la alerta: 2026-11-27 23:35 UTC. Registro de la alerta #383
Trap recibido 2026-11-27 23:35:04 UTC, contó para abrirla: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Trap recibido 2026-11-27 23:35:06 UTC, contó para abrirla: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Trap recibido 2026-11-27 23:35:15 UTC, contó para abrirla: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Trap recibido 2026-11-27 23:35:18 UTC, posterior: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Qué significa según la MIB
ZT-SINTETICO-TRAPS-MIB::sztMacFlapping: MAC flapping informado por el emisor sintetico: una direccion MAC cambio de puerto en una VLAN. Por si sola no demuestra un bucle de capa 2. Definición en la MIB
sztVlanId = 300. VLAN en la que el emisor sintetico informa el cambio de la direccion MAC. ZT-SINTETICO-TRAPS-MIB::sztVlanId
sztMacAddress = 00:11:22:33:44:cc. Direccion MAC que el emisor sintetico informa como inestable. ZT-SINTETICO-TRAPS-MIB::sztMacAddress
sztPortNumber = 7. Numero de puerto propio del emisor sintetico, que envia siempre 7. No es un ifIndex ni un nombre de interfaz y no esta correlacionado con ninguna interfaz del inventario. ZT-SINTETICO-TRAPS-MIB::sztPortNumber
Por qué se abrió
La regla «MAC flapping recurrente» pide 3 traps 1.3.6.1.4.1.99999.7.0.1 en 5 min del mismo equipo, MAC 00:11:22:33:44:cc, VLAN 300. Se abrió con 3 recepciones entre 23:35:04 y 23:35:15 UTC del 2026-11-27 (11 s). Después se sumaron 1: 4 en total en la misma alarma. Abrir la regla «MAC flapping recurrente»

Recepciones que contaron: 23:35:04 UTC, contó para abrirla · 23:35:06 UTC, contó para abrirla · 23:35:15 UTC, contó para abrirla

Qué recomienda la documentación
Revise en la tabla de direcciones MAC del equipo entre qué puertos se mueve la dirección en esa VLAN, porque el aviso de la trampa no identifica por sí solo las dos interfaces.
SINTÉTICO — Guía de MAC flapping (prueba, no es de un fabricante) · sección 1 · «MAC flapping informado por un equipo»
Identifique qué hay conectado en esos puertos, porque un servidor con dos tarjetas, una máquina virtual migrada o una agregación mal armada también mueven una MAC sin que exista un bucle.
SINTÉTICO — Guía de MAC flapping (prueba, no es de un fabricante) · sección 1 · «MAC flapping informado por un equipo»

Aplicabilidad sin confirmar: no se conoce el fabricante del equipo.

Selección y orden propuestos por llama3.1:8b; el texto es literal del documento y el porqué es el que dé la cita. Documentación buscada por tipo MAC flapping · equipo sin identificar.

Qué falta verificar
No consta el trap de recuperación: que la alarma siga abierta no demuestra que el problema continúe ahora, y el silencio tampoco demuestra que terminó.
Un bucle de capa 2 es solo una hipótesis: lo guardado son traps de MAC flapping, que por sí solos no lo demuestran.
El resultado de las comprobaciones citadas: zt-nms no las ejecutó ni tocó el equipo.
Abrir el registro de la alerta #383
Referencias (13)

Motor: llm:llama3.1:8b · confianza: Probable · 2026-11-27 23:37:32 UTC
```

## ¿Por qué se abrió?

```text
¿Por qué se abrió?

Alcance: Alerta #383 · MAC flapping recurrente · SINTETICO-traps

Contexto: alerta #383

Por qué se abrió
La regla «MAC flapping recurrente» pide 3 traps 1.3.6.1.4.1.99999.7.0.1 en 5 min del mismo equipo, MAC 00:11:22:33:44:cc, VLAN 300. Se abrió con 3 recepciones entre 23:35:04 y 23:35:15 UTC del 2026-11-27 (11 s). Después se sumaron 1: 4 en total en la misma alarma. Abrir la regla «MAC flapping recurrente»

Recepciones que contaron: 23:35:04 UTC, contó para abrirla · 23:35:06 UTC, contó para abrirla · 23:35:15 UTC, contó para abrirla

Qué se observó
Alerta #383 «MAC flapping recurrente — SINTETICO-SW-1 · VLAN 300, MAC 00:11:22:33:44:cc», severidad crítica, desde el 2026-11-27 23:35 UTC: abierta (hace 2 min), pendiente. Equipo: SINTETICO-SW-1 (198.18.99.1). Registro de la alerta #383
Última observación de la alerta: 2026-11-27 23:35 UTC. Registro de la alerta #383
Trap recibido 2026-11-27 23:35:04 UTC, contó para abrirla: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Trap recibido 2026-11-27 23:35:06 UTC, contó para abrirla: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Trap recibido 2026-11-27 23:35:15 UTC, contó para abrirla: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Trap recibido 2026-11-27 23:35:18 UTC, posterior: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Qué significa según la MIB
ZT-SINTETICO-TRAPS-MIB::sztMacFlapping: MAC flapping informado por el emisor sintetico: una direccion MAC cambio de puerto en una VLAN. Por si sola no demuestra un bucle de capa 2. Definición en la MIB
sztVlanId = 300. VLAN en la que el emisor sintetico informa el cambio de la direccion MAC. ZT-SINTETICO-TRAPS-MIB::sztVlanId
sztMacAddress = 00:11:22:33:44:cc. Direccion MAC que el emisor sintetico informa como inestable. ZT-SINTETICO-TRAPS-MIB::sztMacAddress
sztPortNumber = 7. Numero de puerto propio del emisor sintetico, que envia siempre 7. No es un ifIndex ni un nombre de interfaz y no esta correlacionado con ninguna interfaz del inventario. ZT-SINTETICO-TRAPS-MIB::sztPortNumber
Qué recomienda la documentación
Revise en la tabla de direcciones MAC del equipo entre qué puertos se mueve la dirección en esa VLAN, porque el aviso de la trampa no identifica por sí solo las dos interfaces.
SINTÉTICO — Guía de MAC flapping (prueba, no es de un fabricante) · sección 1 · «MAC flapping informado por un equipo»
Identifique qué hay conectado en esos puertos, porque un servidor con dos tarjetas, una máquina virtual migrada o una agregación mal armada también mueven una MAC sin que exista un bucle.
SINTÉTICO — Guía de MAC flapping (prueba, no es de un fabricante) · sección 1 · «MAC flapping informado por un equipo»

Aplicabilidad sin confirmar: no se conoce el fabricante del equipo.

Selección y orden propuestos por llama3.1:8b; el texto es literal del documento y el porqué es el que dé la cita. Documentación buscada por tipo MAC flapping · equipo sin identificar.

Qué falta verificar
No consta el trap de recuperación: que la alarma siga abierta no demuestra que el problema continúe ahora, y el silencio tampoco demuestra que terminó.
Un bucle de capa 2 es solo una hipótesis: lo guardado son traps de MAC flapping, que por sí solos no lo demuestran.
El resultado de las comprobaciones citadas: zt-nms no las ejecutó ni tocó el equipo.
Abrir el registro de la alerta #383
Referencias (13)

Motor: llm:llama3.1:8b · confianza: Probable · 2026-11-27 23:37:34 UTC
```

## ¿Qué reviso primero y por qué?

```text
¿Qué reviso primero y por qué?

Alcance: Alerta #383 · MAC flapping recurrente · SINTETICO-traps

Contexto: alerta #383

Qué recomienda la documentación
Revise en la tabla de direcciones MAC del equipo entre qué puertos se mueve la dirección en esa VLAN, porque el aviso de la trampa no identifica por sí solo las dos interfaces.
SINTÉTICO — Guía de MAC flapping (prueba, no es de un fabricante) · sección 1 · «MAC flapping informado por un equipo»
Identifique qué hay conectado en esos puertos, porque un servidor con dos tarjetas, una máquina virtual migrada o una agregación mal armada también mueven una MAC sin que exista un bucle.
SINTÉTICO — Guía de MAC flapping (prueba, no es de un fabricante) · sección 1 · «MAC flapping informado por un equipo»

Aplicabilidad sin confirmar: no se conoce el fabricante del equipo.

Selección y orden propuestos por llama3.1:8b; el texto es literal del documento y el porqué es el que dé la cita. Documentación buscada por tipo MAC flapping · equipo sin identificar.

Qué se observó
Alerta #383 «MAC flapping recurrente — SINTETICO-SW-1 · VLAN 300, MAC 00:11:22:33:44:cc», severidad crítica, desde el 2026-11-27 23:35 UTC: abierta (hace 2 min), pendiente. Equipo: SINTETICO-SW-1 (198.18.99.1). Registro de la alerta #383
Última observación de la alerta: 2026-11-27 23:35 UTC. Registro de la alerta #383
Trap recibido 2026-11-27 23:35:04 UTC, contó para abrirla: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Trap recibido 2026-11-27 23:35:06 UTC, contó para abrirla: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Trap recibido 2026-11-27 23:35:15 UTC, contó para abrirla: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Trap recibido 2026-11-27 23:35:18 UTC, posterior: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Qué significa según la MIB
ZT-SINTETICO-TRAPS-MIB::sztMacFlapping: MAC flapping informado por el emisor sintetico: una direccion MAC cambio de puerto en una VLAN. Por si sola no demuestra un bucle de capa 2. Definición en la MIB
sztVlanId = 300. VLAN en la que el emisor sintetico informa el cambio de la direccion MAC. ZT-SINTETICO-TRAPS-MIB::sztVlanId
sztMacAddress = 00:11:22:33:44:cc. Direccion MAC que el emisor sintetico informa como inestable. ZT-SINTETICO-TRAPS-MIB::sztMacAddress
sztPortNumber = 7. Numero de puerto propio del emisor sintetico, que envia siempre 7. No es un ifIndex ni un nombre de interfaz y no esta correlacionado con ninguna interfaz del inventario. ZT-SINTETICO-TRAPS-MIB::sztPortNumber
Por qué se abrió
La regla «MAC flapping recurrente» pide 3 traps 1.3.6.1.4.1.99999.7.0.1 en 5 min del mismo equipo, MAC 00:11:22:33:44:cc, VLAN 300. Se abrió con 3 recepciones entre 23:35:04 y 23:35:15 UTC del 2026-11-27 (11 s). Después se sumaron 1: 4 en total en la misma alarma. Abrir la regla «MAC flapping recurrente»

Recepciones que contaron: 23:35:04 UTC, contó para abrirla · 23:35:06 UTC, contó para abrirla · 23:35:15 UTC, contó para abrirla

Qué falta verificar
No consta el trap de recuperación: que la alarma siga abierta no demuestra que el problema continúe ahora, y el silencio tampoco demuestra que terminó.
Un bucle de capa 2 es solo una hipótesis: lo guardado son traps de MAC flapping, que por sí solos no lo demuestran.
El resultado de las comprobaciones citadas: zt-nms no las ejecutó ni tocó el equipo.
Abrir el registro de la alerta #383
Referencias (13)

Motor: llm:llama3.1:8b · confianza: Probable · 2026-11-27 23:37:35 UTC
```

## Fuentes abiertas desde la tercera respuesta (todas contenían lo dicho)

### Trap y registro (valores observados)

- Registro de la alerta #383 — `/m/alerting/alert/383`
- Trap recibido — `/m/alerting/traps/event?id=389&at=2026-11-27T23%3A35%3A04.601222%2B00%3A00`
- Trap recibido — `/m/alerting/traps/event?id=390&at=2026-11-27T23%3A35%3A06.769650%2B00%3A00`
- Trap recibido — `/m/alerting/traps/event?id=391&at=2026-11-27T23%3A35%3A15.654455%2B00%3A00`
- Trap recibido — `/m/alerting/traps/event?id=393&at=2026-11-27T23%3A35%3A18.165857%2B00%3A00`

### MIB (significado)

- ZT-SINTETICO-TRAPS-MIB::sztMacFlapping: MAC flapping informado por el emisor sintetico: una direccion MAC cambio de puerto en una VLAN. Por si sola no demuestra un bucle de capa 2. — `/m/mibdb/notifications/76`
- sztVlanId = 300. VLAN en la que el emisor sintetico informa el cambio de la direccion MAC. — `/m/mibdb/objects/3896`
- sztMacAddress = 00:11:22:33:44:cc. Direccion MAC que el emisor sintetico informa como inestable. — `/m/mibdb/objects/3893`
- sztPortNumber = 7. Numero de puerto propio del emisor sintetico, que envia siempre 7. No es un ifIndex ni un nombre de interfaz y no esta correlacionado con ninguna interfaz del inventario. — `/m/mibdb/objects/3895`

### Regla (umbral)

- Abrir la regla «MAC flapping recurrente» — `/m/alerting/trap-rules/1`

### Documento (procedimiento sugerido)

- Revise en la tabla de direcciones MAC del equipo entre qué puertos se mueve la dirección en esa VLAN, porque el aviso de la trampa no identifica por sí solo las dos interfaces. — `/documents/76/pages/1?q=direcciones+or+identifica+or+interfaces+or+direcci%C3%B3n`
- Identifique qué hay conectado en esos puertos, porque un servidor con dos tarjetas, una máquina virtual migrada o una agregación mal armada también mueven una MAC sin que exista un bucle. — `/documents/76/pages/1?q=Identifique+or+agregaci%C3%B3n+or+conectado+or+servidor`

## Sin guía pertinente (guía borrada por la web; «¿Qué reviso primero y por qué?»)

```text
¿Qué reviso primero y por qué?

Alcance: Alerta #383 · MAC flapping recurrente · SINTETICO-traps

Contexto: alerta #383

Qué recomienda la documentación

No hay documentación incorporada con comprobaciones pertinentes para MAC flapping en este equipo. Quedan los datos observados.

Documentación buscada por tipo MAC flapping · equipo sin identificar.

Qué se observó
Alerta #383 «MAC flapping recurrente — SINTETICO-SW-1 · VLAN 300, MAC 00:11:22:33:44:cc», severidad crítica, desde el 2026-11-27 23:35 UTC: abierta (hace 2 min), pendiente. Equipo: SINTETICO-SW-1 (198.18.99.1). Registro de la alerta #383
Última observación de la alerta: 2026-11-27 23:35 UTC. Registro de la alerta #383
Trap recibido 2026-11-27 23:35:04 UTC, contó para abrirla: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Trap recibido 2026-11-27 23:35:06 UTC, contó para abrirla: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Trap recibido 2026-11-27 23:35:15 UTC, contó para abrirla: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Trap recibido 2026-11-27 23:35:18 UTC, posterior: sztMacFlapping en SINTETICO-SW-1 (198.18.99.1) (sztVlanId=300 · sztMacAddress=00:11:22:33:44:cc · sztPortNumber=7). Trap recibido
Qué significa según la MIB
ZT-SINTETICO-TRAPS-MIB::sztMacFlapping: MAC flapping informado por el emisor sintetico: una direccion MAC cambio de puerto en una VLAN. Por si sola no demuestra un bucle de capa 2. Definición en la MIB
sztVlanId = 300. VLAN en la que el emisor sintetico informa el cambio de la direccion MAC. ZT-SINTETICO-TRAPS-MIB::sztVlanId
sztMacAddress = 00:11:22:33:44:cc. Direccion MAC que el emisor sintetico informa como inestable. ZT-SINTETICO-TRAPS-MIB::sztMacAddress
sztPortNumber = 7. Numero de puerto propio del emisor sintetico, que envia siempre 7. No es un ifIndex ni un nombre de interfaz y no esta correlacionado con ninguna interfaz del inventario. ZT-SINTETICO-TRAPS-MIB::sztPortNumber
Por qué se abrió
La regla «MAC flapping recurrente» pide 3 traps 1.3.6.1.4.1.99999.7.0.1 en 5 min del mismo equipo, MAC 00:11:22:33:44:cc, VLAN 300. Se abrió con 3 recepciones entre 23:35:04 y 23:35:15 UTC del 2026-11-27 (11 s). Después se sumaron 1: 4 en total en la misma alarma. Abrir la regla «MAC flapping recurrente»

Recepciones que contaron: 23:35:04 UTC, contó para abrirla · 23:35:06 UTC, contó para abrirla · 23:35:15 UTC, contó para abrirla

Qué falta verificar
No consta el trap de recuperación: que la alarma siga abierta no demuestra que el problema continúe ahora, y el silencio tampoco demuestra que terminó.
Un bucle de capa 2 es solo una hipótesis: lo guardado son traps de MAC flapping, que por sí solos no lo demuestran.
Un procedimiento documentado para distinguir las causas posibles.
Abrir el registro de la alerta #383
Referencias (11)

Motor: rules · confianza: Datos insuficientes · 2026-11-27 23:37:50 UTC
```
