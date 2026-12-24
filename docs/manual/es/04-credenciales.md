# 04 · Credenciales

**Objetivo.** Registrar una sola vez cómo entrar a los equipos (SNMP, SSH/Telnet y consolas SAFE) y reutilizarlo en todos los nodos.
**Permisos.** Administrador (crear y editar); operador (elegirlas al agregar nodos).
**Requisitos.** Conocer la comunidad SNMP v2c o el usuario y las claves v3 del equipo; para la CLI, usuario y contraseña SSH/Telnet.

## Cómo funcionan

Las credenciales son **perfiles con nombre** que se eligen al agregar o importar un nodo; el nodo guarda el *nombre*, no el
secreto. Los secretos se guardan **cifrados** en la base de datos (la clave está en `ZTNMS_SECRET_KEY` del servidor) y **no se
vuelven a mostrar**. Un archivo de importación nunca trae claves: solo el nombre de una credencial ya guardada.

La herencia es **nodo → sitio → perfil por defecto**: el nodo usa su credencial propia; si no tiene, la del sitio; si tampoco, el
perfil por defecto.

![Credenciales](../../capturas/demo-presentacion/credenciales.png)
*Figura 1. Inventario → Credenciales, con sus pestañas.*

## Las pestañas

| Pestaña | Para qué sirve |
|---|---|
| **SNMP** | Perfiles v2c (comunidad) o v3 que usan el descubrimiento y la recolección. Una credencial se puede marcar **«usar para traps»**: solo se aceptan traps cuya comunidad pertenezca a un perfil así |
| **SSH/Telnet** | Usuarios y contraseñas para la CLI de solo lectura. Hay un conjunto con nombre, con **credenciales de respaldo** que se prueban si la primera es rechazada |
| **Consolas SAFE** | Servidores de consola (un puerto TCP por línea serie), sus líneas y la credencial de cada una |
| **Asignar a nodos** | Asigna una credencial a muchos nodos de una vez, con revisión por nodo antes de confirmar |

## Procedimiento: crear una credencial SNMP

1. **Inventario → Credenciales → SNMP → nueva credencial**.
2. Elija **v2c** (comunidad) o **v3** (usuario, nivel de seguridad y claves) y póngale un nombre que la identifique (por ejemplo
   `lab-huawei`).
3. Use **Probar credenciales** contra la IP de un equipo para comprobar que responde antes de guardarla.
4. Si quiere que la usen todos los nodos sin otra indicación, elíjala como **Perfil por defecto**.

Al agregar un nodo también puede crear una credencial sin salir del formulario (**+ Nueva credencial**).

## Procedimiento: acceso SSH/Telnet

- En el nodo (alta o ficha) elija el **método de acceso**: heredar, SSH o Telnet, la credencial y el puerto.
- **SSH exige aceptar la identidad del equipo antes de autenticar.** zt-nms no envía credenciales a un equipo cuya clave SSH no haya
  aceptado un administrador. Acéptela en **Operación → CLI → Identidad SSH de los equipos** («Confiar y continuar»), uno a uno o en
  lote. Una clave aceptada que cambia **bloquea** el acceso hasta que se revise.
- **Telnet** transmite las credenciales en texto plano y no verifica identidad: úselo solo en una red de gestión aislada. Telnet y
  las líneas de consola SAFE también piden una autorización antes de leerse.

## Consolas SAFE

La consola SAFE permite **leer** un equipo por su puerto serie cuando su gestión habitual no responde. En **Consolas SAFE** se
registran los servidores de consola y, para cada línea, el equipo que se espera en el prompt y si coincide con su `sysName`; la
identidad se verifica **antes** de enviar comandos. Guardar un nodo con consola **no abre sesiones**.

![Consolas SAFE](../../capturas/consola-safe/credenciales-consolas-safe.png)
*Figura 2. Servidores de consola, líneas asignadas y verificación de identidad.*

## Resultado esperado

La credencial aparece en la lista (sin su secreto), **Probar credenciales** responde y el nodo que la use se identifica.

## Errores frecuentes

| Síntoma | Qué revisar |
|---|---|
| **Probar credenciales** no responde | Comunidad o usuario v3 incorrectos, o el equipo no permite SNMP desde la IP del servidor de zt-nms |
| El nodo queda «CLI pendiente de verificar» | Falta aceptar su identidad SSH (**Operación → CLI → Identidad SSH de los equipos**) |
| Un trap llega «rechazado» | Su comunidad no pertenece a un perfil marcado «para traps» o el origen es desconocido |
| Cambié `ZTNMS_SECRET_KEY` y no se leen las credenciales | La clave debe ser la misma con la que se guardaron; use el procedimiento «Cambiar `ZTNMS_SECRET_KEY`» de [INSTALL.md](../../INSTALL.md) |

## Enlaces

- Anterior: [03 · Interfaz](03-interfaz.md) · Siguiente: [05 · Inventario](05-inventario.md)
