# «¿Qué reviso primero y por qué?» — alerta #383 (copia aislada de dev, `llama3.1:8b`, datos SINTÉTICOS)

Respuesta literal de Ollama (con las otras comprobaciones plegadas; el texto plegado no aparece):

```text
¿qué reviso primero y por qué?

Alcance: Alerta #383 · MAC flapping recurrente · SINTETICO-traps

Contexto: alerta #383

Qué recomienda la documentación

REVISA PRIMERO

Revise en la tabla de direcciones MAC del equipo entre qué puertos se mueve la dirección en esa VLAN.

Motivo (de la guía): porque el aviso de la trampa no identifica por sí solo las dos interfaces.

Fuente: SINTÉTICO — Guía de MAC flapping (prueba, no es de un fabricante) · sección 1 · «MAC flapping informado por un equipo»

Se conserva el orden de la guía: el modelo proponía otro, pero ni la guía ni la evidencia dan un motivo para priorizarlo.

Ver las otras 3 comprobaciones

Aplicabilidad sin confirmar: no se conoce el fabricante del equipo.

Documentación buscada por tipo MAC flapping · equipo sin identificar.

Qué se observó
Alerta #383 «MAC flapping recurrente — SINTETICO-SW-1 · VLAN 300, MAC 00:11:22:33:44:cc», severidad crítica, desde el 2026-11-27 23:35 UTC: abierta (hace 1 h), pendiente. Equipo: SINTETICO-SW-1 (198.18.99.1). Registro de la alerta #383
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
Referencias (15)

Motor: llm:llama3.1:8b · confianza: Probable · 2026-11-28 01:17:19 UTC
```

Las tres plegadas, en orden: spanning tree (2), qué hay conectado en esos puertos (3) y tráfico de broadcast (4); ver `revisa-primero.png`.

## Sin guía aplicable (guía borrada solo en la copia aislada)

```text
¿qué reviso primero y por qué?

Alcance: Alerta #383 · MAC flapping recurrente · SINTETICO-traps

Contexto: alerta #383

Qué recomienda la documentación

No hay documentación incorporada con comprobaciones pertinentes para MAC flapping en este equipo. Quedan los datos observados. Falta orientación documental: una guía de diagnóstico de MAC flapping con pasos de comprobación, aplicable a este equipo (fabricante sin identificar). Se carga en IA / ML → Documentos.

Documentación buscada por tipo MAC flapping · equipo sin identificar.

Qué se observó
Alerta #383 «MAC flapping recurrente — SINTETICO-SW-1 · VLAN 300, MAC 00:11:22:33:44:cc», severidad crítica, desde el 2026-11-27 23:35 UTC: abierta (hace 1 h), pendiente. Equipo: SINTETICO-SW-1 (198.18.99.1). Registro de la alerta #383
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

Motor: rules · confianza: Datos insuficientes · 2026-11-28 01:17:53 UTC
```
