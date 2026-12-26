"""Texts of the alarm summary that other modules build; harvested for the English catalog only."""

# ruff: noqa: E501

from ztnms.i18n import translate_text as _t


def _catalog_only() -> None:  # never called
    _t("Qué")
    _t("Tendencia")
    _t("hace %(n)s s")
    _t("hace %(n)s min")
    _t("hace %(n)s h")
    _t("hace %(n)s d")
    _t("sin fecha")
    _t("potencia recibida")
    _t("potencia transmitida")
    _t("temperatura del transceptor")
    _t("Potencia fuera de los límites del transceptor (%(k)s)")
    _t("Nodo sin respuesta")
    _t("%(n)s en %(p)s, interfaz %(i)s.")
    _t("%(n)s en %(p)s.")
    _t("Alarma abierta (%(age)s), pendiente, sin responsable.")
    _t("Alarma abierta (%(age)s), reconocida por %(who)s.")
    _t("Alarma resuelta automáticamente el %(at)s.")
    _t("Alarma resuelta por %(who)s el %(at)s.")
    _t("El %(at)s, por la regla %(r)s (esa regla abre en %(t)s y se suelta en %(c)s).")
    _t("El %(at)s, por la regla %(r)s.")
    _t("La alarma no guarda el umbral que se cruzó.")
    _t("Ahora la sostiene la regla %(k)s.")
    _t("no registrada")
    _t("%(n)s %(v)s, %(at)s UTC (%(age)s).")
    _t("En el mismo puerto: %(x)s.")
    _t("No hay ninguna lectura guardada de %(n)s.")
    _t(
        "%(at)s UTC (%(age)s). La pone el evaluador al revisar lo guardado; no es una consulta al equipo."
    )
    _t(
        "%(at)s UTC (%(age)s). No es una consulta al equipo, y no hay una medición asociada a esta alarma."
    )
    _t(
        "No se puede saber: no hay una medición asociada. Que la alarma siga abierta no demuestra que la condición continúe."
    )
    _t(
        "No se puede saber con lo guardado. Esta alarma se cierra cuando una administración acepta la clave SSH nueva, o a mano."
    )
    _t("No se puede saber con lo que se puede consultar.")
    _t("El inventario del equipo no está disponible.")
    _t("Abrir la regla «%(n)s»")
    _t("contó para abrirla")
    _t("posterior a la apertura")
    _t("Trap recibido")
    _t("Definición en la MIB")
    _t("sin descripción en la MIB.")
    _t("Datos del equipo")
    _t("Intento fallido")
    _t("Lectura exitosa")
    _t("Intento fallido: %(x)s")
    _t("Lectura exitosa: %(x)s")
    _t("Otro intento fallido: %(x)s")
    _t("Alerta #%(i)s «%(t)s», abierta el %(at)s.")
    _t("Registro de la alerta #%(i)s")
    _t("%(n)s: %(v)s, %(at)s.")
    _t("por el estado «%(s)s»")
    _t("(la alarma no guarda el estado que la abrió)")
    _t("%(at)s UTC (%(age)s), por la regla %(r)s %(w)s.")
    _t("%(at)s UTC (%(age)s) · %(proto)s, %(how)s: %(res)s.")
    _t("consulta de estado (sysUpTime)")
    _t("respondió")
    _t("entregó un valor")
    _t("terminó con respuesta")
    _t("SNMP sin respuesta en consultas consecutivas")
    _t("%(r)s; fallos consecutivos contados: %(n)s")
    _t("ítem %(m)s")
    _t("etapa de %(s)s")
    _t("identificación")
    _t("descubrimiento")
    _t("catálogo")
    _t("descripciones")
    _t("vecinos LLDP")
    _t("sin motivo registrado")
    _t("sin respuesta")
    _t("%(r)s (%(n)s intentos)")
    _t("No consta ninguna lectura exitosa registrada de este nodo.")
    _t("No consta un intento fallido verificable en lo guardado.")
    _t(
        "No consta un resultado de sondeo verificable: el nodo figura sin monitorear (sin credencial SNMP aplicable)."
    )
    _t("Sigue sin respuesta: %(at)s UTC.")
    _t("Es lo que consta hasta esa hora, no una consulta al equipo en este momento.")
    _t("Alarma crítica.")
    _t("Alarma en aviso.")
    _t("Alarma informativa.")
    _t("El último intento registrado (%(at)s UTC) tampoco obtuvo una respuesta válida.")
    _t(
        "El resultado más reciente que consta (%(at)s UTC) sí obtuvo respuesta; la alarma sigue abierta. No es una consulta al equipo en este momento."
    )
    _t(
        "No se puede saber: no consta un resultado de sondeo verificable. La actualización de la alarma no es una consulta al equipo."
    )
    _t(
        "No se puede saber: el último intento registrado es del %(at)s UTC y no consta ninguno posterior."
    )
    _t("Cerrada a mano por %(w)s el %(at)s UTC%(why)s; no es una recuperación confirmada.")
    _t(
        "Cerrada automáticamente el %(at)s UTC (%(why)s); no consta una recuperación confirmada por sondeo."
    )
    _t("Cerrada sin recuperación confirmada, el %(at)s UTC: %(r)s.")
    _t(" Última lectura al cerrar: %(v)s.")
    _t("Recuperación confirmada por sondeo; la alarma se cerró sola el %(at)s UTC.")
    _t("Abrió con %(a)s el %(at)s UTC y cerró con %(b)s.")
    _t("%(s)s %(v)s, lectura del %(at)s UTC.")
    _t("La alarma se cerró sola el %(at)s UTC.")
    _t("Recuperación confirmada por sondeo: %(x)s")
    _t("%(s)s %(v)s, lectura del %(at)s UTC")
    _t("RX de radio")
    _t("Memoria")
    _t("Temperatura")
    _t("Temperatura del transceptor")
    _t("La lectura")
    _t("crítica")
    _t("en aviso")
    _t("informativa")
    _t("Alarma %(s)s.")
    _t("%(s)s empeoró a %(v)s.")
    _t("%(s)s mejoró a %(v)s.")
    _t("%(s)s sigue en %(v)s.")
    _t("Frente a la lectura anterior, %(m)s: %(a)s (%(at1)s UTC) → %(b)s (%(at2)s UTC).")
    _t("Al abrir la alarma: %(v)s (%(at)s UTC).")
    _t("sin cambio")
    _t("empeoró")
    _t("mejoró")
    _t("Sigue «%(s)s»: lectura del puerto del %(at)s UTC. No consta un trap linkUp.")
    _t(
        "No se puede saber desde el %(at)s UTC: no hay una lectura reciente que sirva para evaluar. La última válida es %(v)s."
    )
    _t("No se puede saber: no hay ninguna lectura guardada de este ítem.")
    _t(
        "Sigue «%(s)s»: lectura del %(at)s UTC. La alarma cierra cuando una lectura vuelva a un estado normal."
    )
    _t(
        "Recuperación confirmada por sondeo: puerto «%(s)s» en la consulta iniciada el %(a)s UTC, posterior al linkDown del %(d)s UTC."
    )
