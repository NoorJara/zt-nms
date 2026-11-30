# Ronda de uso en turno de operación (2026-11-30)

Pedida mientras se espera la VM piloto. Partida: `895f6f8` (producto de `2bd9823`). Cambios en `8887522` y `30f9de9`. Sin migración,
versión, bundle ni despliegue. Datos sintéticos. Se recorrió una **copia aislada** de la base de desarrollo (`ztnms_iso_web`, web
`zt-test-web-api` en `127.0.0.1:8490`, sin poller, trapd ni worker). «Analizar con IA» se probó con un **modelo simulado** que repite la
evidencia: no se llamó a `ollama-general`.

## 1. Mapa de pantallas

Todas abrieron en escritorio (1440) y móvil (390) con `tests/browser/web_walk.py`. Evidencia: `dist/proofs/web-turno/` (`antes/`,
`despues-mapa/`, `map.json`). «Recorrida» significa que abrió y se leyó; las acciones que escriben solo se probaron donde se indica.

| Módulo · vista | Ruta | Tarea | Recorrido |
|---|---|---|---|
| Inicio | `/` (fallas abiertas, actividad reciente, `?falla=`) | Estado, falla elegida, pregunta | Completo, con preguntas |
| Nodos, ficha, datos, catálogo | `/inventory/nodes`, `/…/866`, `/data`, `/catalog` | Inventario, estado, series | Lectura. La selección de monitoreo está en la ficha; no se activó nada |
| Interfaces | `/inventory/interfaces` | Interfaces de todos los nodos | Lectura; desborda en móvil |
| Mapa | `/inventory/pops/map` | POPs y transporte | Error 500 **en la copia** (la clave de cifrado es otra y la fuente no se descifra); comprobar en desarrollo |
| Discovery: agregar, importar | `/m/discovery/nodes/new`, `/m/discovery/bulk` | Alta de nodos | Solo formularios; sin importar ni descubrir |
| Credenciales | `/inventory/credentials` | SNMP, CLI, asignación | Lectura |
| Cómo recolectar, qué monitorear | `/inventory/policies`, `/policies` | Políticas | Lectura |
| Alertas, ficha, reglas de traps | `/m/alerting/`, `/alert/380…383`, `/trap-rules` | Atender alarmas | Lectura y paso al asistente |
| Eventos | `/events` | Registro del sistema | Lectura |
| Topología, impacto, rutas OSPF | `/m/topology/`, `/impact/867`, `/ospf` | Vecindades e impacto | Lectura; error de consola CSP en topología |
| Fuentes de datos | `/m/datasources/` | Grafo externo | Lectura |
| Asistente, anomalías, entrega de turno | `/m/ai/assistant`, `/m/ai/`, `/m/ai/briefing` | Preguntar, analizar, entregar | Completo |
| Documentos, página, búsqueda | `/documents`, `/74`, `/74/pages/1`, `/search` | Guías y citas | Citas completas; sin subir documentos |
| Motor del asistente | `/m/ai/settings` | Configuración | Lectura (fuera del rediseño) |
| Validador, MIBs, CLI | `/m/validators/`, `/m/mibdb/`, `/m/cli/` | Operación | Solo pantalla; sin consultar equipos |
| Salud, usuarios, auditoría, respaldos, acerca de | `/m/selfhealth/`, `/admin/*`, `/m/about/` | Sistema | Lectura |

## 2. Problemas reproducidos y cambios

| # | Antes | Ahora |
|---|---|---|
| 1 | Preguntar por un equipo (por nombre o desde su selección) respondía **500** si la fuente de transporte fallaba: un `rollback` caducaba el nodo ya leído | La consulta de transporte usa su propio savepoint (prueba de regresión que falla con el código anterior) |
| 2 | El asistente era un formulario; ignoraba `?node_id=` y pedía el identificador del ítem | Pregunta con contexto visible (alarma, equipo o red), preguntas listas verificadas, botón desde la alarma y desde el equipo; la consulta detallada queda plegada y la serie se elige por nombre |
| 3 | La ruta OSPF respondía con el estado general de la red | Responde sobre la ruta; sus campos aparecen cuando la pregunta los necesita |
| 4 | Las citas no ofrecían volver | La página citada enlaza «Volver a la alerta #N» y la conversación sigue |
| 5 | La respuesta no decía aparte qué guía usaba | «Guía usada» con su aplicabilidad; se rotula qué es telemetría y qué es texto de guía |
| 6 | Anomalías: 27 series internas encabezaban el selector | Pestañas «Métricas de red» e «Internas», nombres legibles, muestras en 24 h, alcance escrito, los tres detectores |
| 7 | Con la última muestra de hace días decía «se requieren 12 muestras» | «No hay muestras en las últimas 24 h» y la hora de la última |
| 8 | El resumen contaba 4 alertas y detallaba 3 (`rows[:3]`, sin decirlo); el recuento se cortaba además en 200 | Cuenta todas, detalla hasta 10, declara el límite y enlaza el total |
| 9 | Resumen sin período ni cambios, con `unmonitored`, `warning`, `info` | Entrega de turno: período (8, 12, 24 h, 7 días), pendiente, cambios desde el historial, estado traducido; cada línea con su fuente, sin repetir la lista |
| 10 | Preguntar por un equipo mostraba «Alerta warning … (active)» y «Toda la red · equipo …» | «Alerta de advertencia … (pendiente)», «Equipo …» |

### Qué responde el backend sin modelo (comprobado)

- **Sobre una alarma:** qué revisar primero, las demás comprobaciones, por qué se abrió, si sigue ocurriendo, quién la atiende.
- **Sobre un equipo:** su estado guardado y sus fallas.
- **Sobre la red:** fallas abiertas o resueltas por período y tipo, traps recibidos, ruta OSPF entre dos routers.
- **No interpreta texto libre:** una pregunta fuera de eso devuelve el estado guardado y lo dice al final de la respuesta.

## 3. Anomalías: qué analiza hoy

- **Entrada:** una serie numérica (`gauge`) activa. Los contadores (tráfico, errores) y los estados no entran.
- **Referencia:** hasta 60 muestras anteriores de las últimas 24 h; mínimo **12**. Perfil horario: 7 días, 4 muestras de la misma hora.
- **Detectores:** distancia a la media (3 desviaciones, da el título), aislamiento (0,65) y perfil horario (3,5). La entrega de turno
  lista una serie solo si el conjunto ve desviación, y revisa como máximo las 20 series de red leídas más recientemente.
- **No concluye:** última muestra de más de 3 intervalos o con error de lectura posterior.
- **Por qué salía `zt-nms-self`:** el selector ordenaba por identificador de nodo (el interno es el primero), solo lista ítems activos
  y en desarrollo casi todos los activos son internos. La RX de la #382 está desactivada.

Respuestas literales de la prueba (serie sintética sembrada en la copia):

> **Desviación detectada** · Potencia óptica recibida (RX) · SINTETICO-SERIES-1. Distancia de la última muestra respecto de la media:
> umbral de 3 desviaciones. Muestras anteriores disponibles en 24 h: 59 (mínimo 12). Valor −18 dBm · media −10.2034 · dispersión
> 0.162571 · z = 47.96. Distancia a la media: ve desviación. Aislamiento: ve desviación. Perfil horario: sin datos suficientes.
> Conjunto: desviación.

> **Datos insuficientes** · Potencia óptica recibida (RX) · SINTETICO-SERIES-1. Se requieren 12 muestras anteriores válidas. Muestras
> anteriores disponibles en 24 h: 5 (mínimo 12). Conjunto: sin datos suficientes.

## 4. Documentos y RAG

#383: cuatro citas, cada una abre su frase marcada en `/documents/77/pages/1` y vuelve con la conversación. #382: las fuentes cambian a
`/documents/74`. Casos de guía sobre la #382 (cambiando los datos del documento en la copia):

| Caso | Respuesta |
|---|---|
| Guía del modelo del equipo | «Guía usada … Coincide con el modelo o la familia» |
| Guía de otro modelo (la actual: NE20E frente a NE40E-X8) | La usa y pide confirmar que aplique |
| Guía de otro fabricante | La descarta, lo dice y declara la falta de orientación |
| Sin guía | Declara la falta; quedan los datos observados |

El documento 77 no declara fabricante y el equipo de la #383 tampoco: la respuesta dice «aplicabilidad sin confirmar».

## 5. Limitaciones que requieren backend o quedan abiertas

- Anomalías de contadores (tráfico, errores) y estados, referencia semanal, pronóstico y revisión de toda la red.
- Interpretación de texto libre sin modelo.
- La entrega de turno no guarda quién entrega, notas ni la hora del último relevo; «cambios» sale del historial de alarmas y de eventos
  retenidos.
- El asistente sin modelo no responde por una serie concreta desde la pregunta (sí desde Anomalías o la consulta detallada).
- Fuera de las cuatro experiencias, sin cambios: la ficha de nodo y «Interfaces» desbordan en móvil; estados `new`, `ok`,
  `unreachable` sin traducir en la ficha; error de consola CSP en Topología.
- Las respuestas con un modelo real no se evaluaron en esta ronda.

## 6. Pruebas

| Prueba | Resultado |
|---|---|
| `tests/integration/test_operator_round.py` | 14 pasadas |
| `tests/browser/operator_flow.py` (copia, escritorio y móvil) | 112 comprobaciones, 0 fallos |
| `web_round_flow.py` en la copia, código anterior → nuevo | 62 pasan y 3 fallan → 65 pasan |
| `ask_flow.py` · `priority_flow.py` · `diagnosis_flow.py` (código nuevo, modelo simulado) | 63 · 51 · 20, 0 fallos |
| `scripts/test_browser_ai.sh` sobre la base de la copia | 76 pasan, 0 fallos |

`ai_model_flow.py` y `ai_live_flow.py` no se ejecutaron (piden un modelo real). 
**Suite completa sobre `30f9de9`: FALLA** (1476 pasadas, 1 fallida por el rótulo «Equipo X»); desarrollo no se actualizó
([HANDOFF](HANDOFF.md)). Corregida la prueba en `cb6ba89`, la suite **pasa**: 1477, 0 fallidas.
