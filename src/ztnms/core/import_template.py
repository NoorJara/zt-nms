# ruff: noqa: E501  (the column descriptions are documentation text)
"""The import CSV template: the exact columns the system recognises, in a fixed order.

One source for the downloadable file, the table on the import screen and ``docs/IMPORTACION.md``
(a test keeps them together). The first block is the minimum a node needs; the second block is
optional data of the POP (the site) the node belongs to.
"""

from __future__ import annotations

# (column, required, what it is / valid values)
COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("ip_gestion", "sí", "IP con la que se monitorea el nodo (SNMP/CLI). Es la clave: no puede repetirse."),
    ("ip_safe", "no", "Segunda IP (red de administración/segura). Solo informativa por ahora."),
    ("sitio", "sí", "Nemónico del sitio donde está el nodo (p. ej. ZZ902). Si no existe, se crea."),
    ("nodo", "no", "Nombre/hostname. Si se deja vacío lo descubre el discovery."),
    ("tipo_nodo", "no", "ATN, ACSR, R6K, PE u OTRO. Informa y filtra; da el rol por defecto."),
    ("latitud", "no", "Latitud del sitio (grados decimales; -33.45 o -33,45)."),
    ("longitud", "no", "Longitud del sitio (grados decimales; -70.66 o -70,66)."),
    ("credencial_snmp_primaria", "no", "Nombre de una credencial SNMP ya guardada."),
    ("credencial_snmp_respaldo", "no", "Nombre de otra credencial SNMP guardada: se prueba si la primaria no responde."),
    ("credencial_cli_primaria", "no", "Nombre de una credencial CLI (SSH/Telnet) ya guardada."),
    ("credencial_cli_respaldo", "no", "Nombre de otra credencial CLI guardada: se prueba si la primaria es rechazada."),
    ("protocolo", "no", "Acceso CLI del nodo: ssh, telnet o ninguno. Vacío = hereda."),
    ("categorias_monitoreo", "no", "Categorías a monitorear, separadas por «;»: base (cpu, ram), interfaces (errores, descartes), optics, protocols (ospf, bgp), mpls, lldp, environment, alarms, transport_radio."),
    ("rol", "no", "PE, P, agregacion, acceso, transporte u otro. Vacío = el que da tipo_nodo."),
    ("vendor", "no", "Pista del fabricante (se verifica contra lo que dice el equipo)."),
    ("modelo", "no", "Pista del modelo (se verifica contra lo que dice el equipo)."),
    ("nombre_sitio", "no", "Nombre del sitio (solo si el sitio es nuevo; por defecto, el nemónico)."),
    ("tipo_sitio", "no", "Tipo del sitio: RE, POP, NOC o DATACENTER."),
    ("region", "no", "Región del sitio."),
    ("comuna", "no", "Comuna del sitio."),
    ("direccion_sitio", "no", "Dirección del sitio."),
    ("servidor_consola", "no", "Consola SAFE: nombre o IP del servidor de consolas (no es la IP safe). Si no está registrado, un administrador lo registra al confirmar."),
    ("puerto_linea", "no", "Consola SAFE: puerto TCP de la línea (p. ej. 2001). Va junto con servidor_consola."),
    ("protocolo_consola", "no", "Consola SAFE: telnet o ssh. Vacío = el del servidor registrado; telnet si es nuevo."),
    ("credencial_safe", "no", "Consola SAFE: nombre de una credencial guardada. Vacío = pendiente de credencial SAFE."),
    ("credencial_servidor_consola", "no", "Consola SAFE: credencial guardada del servidor, solo para un servidor SSH nuevo."),
    ("nombre_prompt", "no", "Consola SAFE: nombre exacto esperado en el prompt (solo administradores)."),
)  # fmt: skip

HEADER = tuple(c for c, _r, _d in COLUMNS)


def csv_text() -> str:
    """The template: the header row only (an example row would import itself if left in)."""
    return "﻿" + ",".join(HEADER) + "\r\n"
