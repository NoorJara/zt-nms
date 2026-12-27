"""Alert titles stored built in Spanish; harvested for the English catalog only."""

from ztnms.i18n import translate_text as _t


def _catalog_only() -> None:  # never called
    _t("Nodo sin respuesta")
    _t("CPU alta")
    _t("CPU crítica")
    _t("Memoria alta")
    _t("Memoria crítica")
    _t("Temperatura alta")
    _t("Temperatura crítica")
    _t("Interfaz caída")
    _t("Errores de entrada")
    _t("Errores de salida")
    _t("Potencia Rx baja")
    _t("Potencia Rx perdida")
    _t("Potencia Rx alta")
    _t("Potencia Tx baja")
    _t("Potencia Tx alta")
    _t("Temperatura del transceptor alta")
    _t("Potencia Rx de radio baja")
    _t("Potencia Rx de radio perdida")
    _t("Transmisor de radio apagado")
    _t("Portadora de radio caída o degradada")
    _t("Sesión BGP caída")
    _t("Vecino OSPF caído")
    _t("Sesión LDP caída")
    _t("Pseudowire caído")
    _t("Túnel MPLS caído")
    _t("VRF caída")
    _t("Recolección vencida o detenida (poller)")
    _t("Modulación por debajo de la máxima (capacidad menor que el techo del equipo)")
    _t("Trap %(x)s")
    _t("Trap linkDown")
    _t("Incidente de loop L2")
    _t(
        "%(n)s: la clave SSH de %(t)s cambió respecto de la verificada; "
        "la sesión se detuvo antes de autenticar"
    )
    _t("enlace visto")
    _t("comando por CLI o consola SAFE")
    _t("lectura")
    _t("lectura de un ítem")
    _t("muestra del colector")
    _t("prueba del motor")
    _t("sincronización")
    _t("trap procesado")
    _t("etapa de incorporación")
    _t("No hay perfil SNMP: asigne uno al nodo o al sitio, o defina el perfil por defecto.")
    _t("Nodo %(ip)s (%(n)s) eliminado%(how)s")
    _t("POP %(l)s borrado%(how)s")
    _t("sin nombre")
    _t(" (quedó vacío al borrar el nodo)")
    _t(" (quedó vacío al borrar nodos)")
    _t(" (borrado masivo)")
    _t(" (borrado masivo de POPs)")
    _t(" (borrado del POP %(l)s)")
    _t(
        "la línea no responde el equipo esperado (mostró «%(r)s»); no se envió ningún comando "
        "(pero las credenciales del nodo sí llegaron al login de esa línea: "
        "su nombre solo se ve después)"
    )
    _t("volvió a su rango normal")
    _t("%(st)s: No hay perfil SNMP: asigne uno al nodo o al sitio, o defina el perfil por defecto.")
    _t("no se pudo identificar: %(r)s")
    _t(
        "no se pudo identificar: No hay perfil SNMP: asigne uno al nodo o al sitio, "
        "o defina el perfil por defecto."
    )
