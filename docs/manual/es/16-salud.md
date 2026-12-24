# 16 · Salud del sistema

**Objetivo.** Saber si zt-nms mismo funciona bien: recolector, base de datos, disco y respaldo.
**Permisos.** Lectura. **Requisitos.** Ninguno.

## Sistema → Salud

Muestra el estado de cada componente (poller, receptor de traps, worker, base de datos) con su lectura reciente y el **trabajo
vencido**: no solo si el servicio está arriba, sino si **hizo trabajo útil** a tiempo.

![Salud del sistema](../../capturas/demo-presentacion/salud.png)
*Figura 1. Sistema → Salud.*

- **Poller**: último trabajo útil y próximo sondeo previsto. «Degradado» se declara por el trabajo vencido y la señal del
  recolector, no por una sola lectura lenta.
- **Alertas del propio sistema**: un aviso por incidente y una recuperación cuando hay una muestra válida.
- **Disco y respaldo**: avisa con **menos de 10 % de disco libre**, y si el **respaldo falla, no responde o tiene más de 26 horas**.
- **Retención**: cuánto se conserva y si hay datos vencidos sin purgar (los crudos 30 días y el agregado horario 365 por defecto).
- **Evidencia de actualización**: qué versión corre y el resultado de la última actualización.

## Acerca de

**Sistema → Acerca de** muestra la versión instalada y el estado de cada módulo.

![Acerca de](../../capturas/demo-presentacion/acerca-de.png)
*Figura 2. Sistema → Acerca de.*

La versión también está en el pie de cada página. Si ve una versión vieja, esa instalación no se actualizó.

## Salud para scripts

`GET /health/ready` responde si el servidor está listo y, si algo falla, qué.

## Resultado esperado

Todos los componentes en «sano», respaldo reciente y disco con margen.

## Errores frecuentes

| Síntoma | Qué revisar |
|---|---|
| Poller «Degradado» | Mire el último trabajo útil; si es viejo, revise `docker compose -p zt-nms logs zt-poller` |
| «Respaldo con más de 26 h» | Vea [17 · Respaldos](17-respaldos.md): el servicio `zt-backup` o el directorio |
| Poco disco | Se mide el disco de Docker y el de respaldos; un volumen de la base en otro disco no se mide |

## Enlaces

- Anterior: [15 · Administración](15-administracion.md) · Siguiente: [17 · Respaldos](17-respaldos.md)
