"""Event texts stored built in Spanish; harvested for the English catalog only."""

from ztnms.i18n import translate_text as _t


def _catalog_only() -> None:  # never called
    _t("Discovery de %(n)s: %(c)s componentes")
    _t("Nodo %(ip)s agregado")
    _t("%(n)s: %(a)s vecinos nuevos, %(b)s perdidos")
    _t("%(n)s: vuelve a responder; cadencia normal")
    _t("Sistema: %(x)s")
    _t("%(n)s: %(a)s → %(b)s")
    _t("%(n)s: %(a)s → %(b)s (%(r)s)")
    _t("sin monitorear")
    _t("reinicio reciente")
    _t("Recolector %(s)s")
    _t("carril %(l)s: %(x)s")
    _t("carril %(l)s")
