def classFactory(iface):
    from .plugin import Lumio
    return Lumio(iface)
