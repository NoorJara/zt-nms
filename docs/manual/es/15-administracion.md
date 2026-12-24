# 15 · Administración: usuarios, permisos y auditoría

**Objetivo.** Crear usuarios con el rol justo y poder demostrar quién hizo qué.
**Permisos.** Administrador. **Requisitos.** Haber ingresado como administrador ([02 · Inicio rápido](02-inicio-rapido.md)).

## Usuarios

**Sistema → Usuarios** lista las cuentas con su rol y su estado, y permite **crear**, **cambiar el rol**, **desactivar** y
**restablecer la contraseña** de un usuario.

| Rol | Qué puede hacer |
|---|---|
| **Lectura** | Ver |
| **Operador** | Agregar e importar nodos, elegir qué monitorear, usar la CLI de solo lectura y reconocer alertas |
| **Administrador** | Todo lo anterior más credenciales, usuarios, auditoría, respaldos, fuentes de datos y el motor de IA |

![Usuarios](../../capturas/demo-presentacion/usuarios.png)
*Figura 1. Sistema → Usuarios.*

### Procedimiento: crear un usuario

1. **Sistema → Usuarios → Crear usuario**, con nombre de usuario, rol y una contraseña inicial (mínimo 10 caracteres).
2. Entregue la contraseña por un canal seguro. En su primer ingreso, el usuario debe cambiarla.
3. Si olvida su contraseña, un administrador usa **Restablecer contraseña**. Si no queda ningún administrador:
   `docker compose -p zt-nms run --rm --no-deps -T zt-migrate create-admin --username admin2` en el servidor.
4. **Datos opcionales:** nombre completo y correo (al crear o en el detalle). Sobre la lista hay un buscador (usuario, nombre o correo) y filtros por rol y estado (activos, inactivos, bloqueados).
5. **Detalle** (enlace «Detalle»): edite nombre y correo; vea las **Sesiones activas** (inicio, última actividad, IP y navegador) y use **Cerrar todas las sesiones**; use **Desbloquear cuenta** si se bloqueó por 5 intentos fallidos (el bloqueo dura 5 minutos).
6. **Eliminar usuario:** solo si nunca ingresó ni dejó registros de auditoría, con casilla de confirmación. Si tiene historial se desactiva, para conservar la auditoría. No puede eliminarse a sí mismo ni al último administrador activo.
7. Al final de la página, la tabla **Qué puede hacer cada rol** muestra cada permiso y los roles que lo tienen (admin ⊃ operador ⊃ lectura). Todo cambio de usuarios queda en la auditoría.

![Detalle de un usuario con sus sesiones activas](../../capturas/demo-presentacion/usuario-detalle.png)

![Cuenta bloqueada: botón para desbloquearla](../../capturas/demo-presentacion/usuario-bloqueado.png)

![Qué puede hacer cada rol](../../capturas/demo-presentacion/usuarios-roles.png)

Cada usuario elige además su **idioma** (**Contraseña → Idioma de la interfaz**).

## Auditoría

**Sistema → Auditoría** registra **quién hizo qué y cuándo**: ingresos, cambios de credenciales, borrados, aceptación de claves
SSH, ejecuciones de CLI y cambios de configuración. Se filtra por usuario, acción y fechas. Es un registro de solo anexar: ni la
aplicación puede editarlo o borrarlo, y la purga conserva siempre 30 días.

![Auditoría](../../capturas/demo-presentacion/auditoria.png)
*Figura 2. Sistema → Auditoría.*

## Seguridad de las cuentas

- El ingreso tiene **freno de intentos**; tras varios fallos se bloquea un tiempo. Tras un proxy HTTPS el freno usa la última
  dirección de `X-Forwarded-For` ([INSTALL.md](../../INSTALL.md)).
- Las sesiones usan una cookie; con proxy HTTPS la cookie es `Secure`.
- **Use HTTPS** para cualquier red que no sea una red de gestión aislada: sin él las contraseñas viajan en claro.

## Resultado esperado

Cada persona entra con su cuenta y su rol, y cada acción relevante queda en la auditoría con su autor.

## Errores frecuentes

| Síntoma | Qué revisar |
|---|---|
| Un operador no ve una entrada | Su rol no la permite (p. ej. credenciales y usuarios son del administrador) |
| Olvidé la contraseña del administrador | Otro administrador la restablece, o use `create-admin` como arriba |
| No encuentro una acción en la auditoría | Revise el filtro de fechas; la purga conserva al menos 30 días |

## Enlaces

- Anterior: [14 · IA](14-ia.md) · Siguiente: [16 · Salud del sistema](16-salud.md)
