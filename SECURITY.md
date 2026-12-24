# Política de seguridad

## Versiones con corrección de seguridad

Solo la **última versión publicada** recibe correcciones de seguridad. Si usa una anterior, actualice
(ver [docs/INSTALL.md](docs/INSTALL.md); actualizar conserva los datos).

## Cómo reportar una vulnerabilidad

**No abra una incidencia pública** ni publique detalles antes de que haya una corrección.

Use el reporte privado de GitHub: en la pestaña **Security** del repositorio, **Report a vulnerability**. Incluya:

- la versión de zt-nms y cómo está instalado;
- qué falla y qué impacto tiene (acceso no autorizado, fuga de credenciales, ejecución de comandos, etc.);
- los pasos para reproducirlo;
- si es posible, una propuesta de corrección.

**No incluya** credenciales, comunidades SNMP, claves ni datos de una red real en el reporte.

Se responde acusando recibo lo antes posible; el proyecto lo mantiene una persona, así que los plazos son de mejor esfuerzo.

## Qué se considera dentro del alcance

- omisión de autenticación o de permisos por rol (lectura, operador, administrador);
- fuga o exposición de credenciales, claves o tokens (en la base, los logs, las respuestas de la API o el navegador);
- ejecución de comandos fuera de la lista permitida de la CLI de solo lectura, o cualquier escritura hacia un equipo;
- inyección (SQL, comandos, plantillas), falsificación de peticiones (CSRF) o scripts entre sitios (XSS);
- pérdida o alteración del registro de auditoría;
- vulnerabilidades en la imagen o el instalador que comprometan el servidor.

Fuera de alcance: ataques que exigen acceso previo de administrador al servidor, denegación de servicio por volumen sin
una debilidad concreta, y los límites ya documentados (por ejemplo Telnet sin cifrado, o HTTP sin proxy HTTPS en una red de
gestión).

## Recomendaciones de despliegue

- Use **HTTPS** (proxy inverso) para cualquier red que no sea una red de gestión aislada; sin él, las contraseñas viajan en claro
  ([docs/INSTALL.md](docs/INSTALL.md), «Acceso web: red de gestión o proxy HTTPS»).
- No exponga a internet el puerto de la web ni el de PostgreSQL.
- Guarde el archivo `.env` (contiene `ZTNMS_SECRET_KEY`) y los respaldos **fuera del servidor y dentro de su red**.
- Cree un usuario por persona y use el rol mínimo necesario.
- Zt-nms está validado en laboratorio; la validación con equipos de producción está pendiente. Pruebe en un entorno no crítico
  antes de usarlo en una red real.
