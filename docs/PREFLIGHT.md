# Chequeo previo a actualizar

`install.sh` analiza, **antes de tocar nada**, qué accesos de la instalación actual dejarían de funcionar con la versión nueva
(reglas de identidad SSH, consentimiento de Telnet y consola SAFE, perfil de traps por nodo). No es opcional en una
actualización: corre solo, también sin supervisión. No corre en una instalación nueva ni en una restauración.

```bash
sudo ./install.sh --preflight                 # solo analiza; no cambia .env, base ni contenedores
sudo ./install.sh --preflight --format json   # igual, en JSON (sin secretos)
sudo ./install.sh --ack-impact <ID>           # acepta ese informe exacto y deja continuar
sudo ./install.sh --recheck                   # después de actualizar: compara lo real con lo previsto
```

## Cómo decide
Lee la base anterior en una transacción de solo lectura (sin Alembic y sin levantar la app nueva) y compara **por destino**
(nodo, propósito, dirección, puerto), no por totales. Cada destino es una de estas cosas:
- **PÉRDIDA**: antes funcionaba y con la versión nueva quedará pendiente.
- **RIESGO**: no se puede asegurar (p. ej. varios perfiles de traps admitidos y no se sabe cuál se usaba).
- **YA PENDIENTE**: ya estaba bloqueado en la versión instalada; no es una pérdida nueva.
- Sin hallazgo: sigue igual (p. ej. SSH con huella verificada).

SSH según la versión instalada (0.18.0 en adelante ya verifica claves): con huella verificada para ese destino sigue operativo;
sin huella funcionaba solo si había una **transición «report» vigente** que cubría al nodo (ahí es PÉRDIDA); con `enforce`, con la
transición vencida o con un nodo creado después de habilitarla ya estaba bloqueado (YA PENDIENTE); una huella cambiada o
revocada ya detenía la sesión y se revisa aparte. Una conexión previa **no** prueba identidad. Telnet y consola SAFE piden
autorización explícita por destino (la 0048 anuló las anteriores y no se restauran). Traps: antes de 0.19.1 se aceptaba cualquier
community de un perfil marcado «para traps»; ahora solo la del perfil que aplica al nodo.

## Códigos de salida
| Código | Significado |
|---|---|
| 0 | Compatible: continúa sola |
| 20 | Hay pérdida o riesgo: se detiene antes de modificar; continuar exige `--ack-impact` con el ID exacto |
| 21 | Aceptación rechazada (vencida, de otro informe o de otro estado) |
| 40 | Análisis incompleto (base inaccesible, esquema no entendido): se detiene; nunca se acepta un informe de otra corrida |
| 50 | La actualización ya se aplicó y hay una pérdida **inesperada** (el chequeo la debió prever) |

Aceptar **no otorga ningún acceso**: solo reconoce que se sabe lo que quedará pendiente. La aceptación vale 24 h, queda con
quién la hizo y exactamente qué cubría, y se revalida contra la base justo antes de aplicar. Nunca se aceptan huellas solas,
no se envían contraseñas durante el análisis y no se cae a Telnet.

## Archivos (`/opt/zt-nms/preflight/`, modo 0400)
`report-<ID>.json`, `before-<ID>.json` (referencia de «antes»), `latest.json`, `ack-<ID>.json`, `post-<ID>.json`. El ID es un
hash del contenido sin horas. No contienen contraseñas, communities ni claves privadas.

## Después de actualizar
La comparación separa **pérdidas previstas** (ya avisadas), **pérdidas inesperadas** (fallo del chequeo; código 50) y
**pendientes** (ya lo estaban o falta evidencia), y muestra la cobertura de monitoreo aparte de la salud técnica de los
servicios. Un trap espontáneo puede tardar: que no haya llegado no prueba una falla. `--recheck` vuelve a evaluar sin reinstalar.

## Pruebas
`pytest tests/unit/test_preflight.py tests/integration/test_preflight_db.py` y, en el servidor aislado,
`scripts/test_preflight_upgrade.sh loss|enforce|expired|compatible <paquete anterior> <paquete nuevo>` (una carpeta por
versión y ejecución; el laboratorio contrasta el análisis con lo que decide el código de la versión anterior).
