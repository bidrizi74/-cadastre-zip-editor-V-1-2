def classFactory(iface):
    from .plugin import CadastreZipEditor
    return CadastreZipEditor(iface)