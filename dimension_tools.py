import logging
_LOGGER = logging.getLogger(__name__)

from qgis.PyQt.QtCore import QVariant
from qgis.PyQt.QtGui import QColor

from qgis.core import (
    QgsProject,
    QgsVectorLayer,
    QgsField,
    QgsFeature,
    QgsGeometry,
    QgsPointXY,
    QgsWkbTypes,
    QgsPalLayerSettings,
    QgsTextFormat,
    QgsVectorLayerSimpleLabeling,
    QgsUnitTypes,
)


def _safe_text(value):
    if value is None:
        return ""
    return str(value).strip()


def _make_memory_layer(geom_type, name, crs_authid):
    uri = f"{geom_type}?crs={crs_authid}" if crs_authid else geom_type
    return QgsVectorLayer(uri, name, "memory")


def _set_point_labels(layer, field_name="PNO", size_mm=1.5, point_size_mm=1.25, offset_mm=1.5):
    try:
        # Point symbol size
        try:
            symbol = layer.renderer().symbol()
            if symbol is not None:
                symbol.setSize(point_size_mm)
                try:
                    symbol.setSizeUnit(QgsUnitTypes.RenderMillimeters)
                except Exception:
                    _LOGGER.debug("Non-critical operation failed", exc_info=True)
        except Exception:
            _LOGGER.debug("Non-critical operation failed", exc_info=True)
        # Point number labels
        fmt = QgsTextFormat()
        fmt.setSize(size_mm)
        fmt.setSizeUnit(QgsUnitTypes.RenderMillimeters)
        fmt.setColor(QColor(0, 0, 0))

        settings = QgsPalLayerSettings()
        settings.enabled = True
        settings.fieldName = field_name
        settings.setFormat(fmt)
        try:
            settings.placement = QgsPalLayerSettings.OverPoint
        except Exception:
            _LOGGER.debug("Non-critical operation failed", exc_info=True)
        try:
            settings.dist = offset_mm
            settings.distUnits = QgsUnitTypes.RenderMillimeters
        except Exception:
            _LOGGER.debug("Non-critical operation failed", exc_info=True)
        layer.setLabeling(QgsVectorLayerSimpleLabeling(settings))
        layer.setLabelsEnabled(True)
        layer.triggerRepaint()
    except Exception:
        _LOGGER.debug("Non-critical operation failed", exc_info=True)
def _set_line_labels(layer, field_name="LENGTH_TXT", size_mm=2.0):
    try:
        fmt = QgsTextFormat()
        fmt.setSize(size_mm)
        fmt.setSizeUnit(QgsUnitTypes.RenderMillimeters)
        fmt.setColor(QColor(0, 0, 0))

        settings = QgsPalLayerSettings()
        settings.enabled = True
        settings.fieldName = field_name
        settings.setFormat(fmt)
        try:
            settings.placement = QgsPalLayerSettings.Line
        except Exception:
            _LOGGER.debug("Non-critical operation failed", exc_info=True)
        try:
            settings.placementFlags = QgsPalLayerSettings.AboveLine
        except Exception:
            _LOGGER.debug("Non-critical operation failed", exc_info=True)
        layer.setLabeling(QgsVectorLayerSimpleLabeling(settings))
        layer.setLabelsEnabled(True)
        layer.triggerRepaint()
    except Exception:
        _LOGGER.debug("Non-critical operation failed", exc_info=True)
def _rings_from_polygon_geometry(geom):
    """
    Returns list of rings as lists of QgsPointXY without duplicated closing point.
    Supports Polygon and MultiPolygon. Keeps exterior and interior rings.
    """
    rings = []
    if geom is None or geom.isEmpty():
        return rings

    try:
        if QgsWkbTypes.isMultiType(geom.wkbType()):
            polygons = geom.asMultiPolygon()
        else:
            polygons = [geom.asPolygon()]

        for poly in polygons:
            for ring in poly:
                pts = [QgsPointXY(p) for p in ring]
                if len(pts) > 1 and pts[0] == pts[-1]:
                    pts = pts[:-1]
                if len(pts) >= 3:
                    rings.append(pts)
    except Exception:
        _LOGGER.debug("Non-critical operation failed", exc_info=True)
    return rings


def _selected_features(layer):
    if layer is None or not layer.isValid():
        return []
    selected = list(layer.selectedFeatures())
    return selected


def _point_key(p, decimals=4):
    return (round(p.x(), decimals), round(p.y(), decimals))


def _segment_key(p1, p2, decimals=4):
    a = (round(p1.x(), decimals), round(p1.y(), decimals))
    b = (round(p2.x(), decimals), round(p2.y(), decimals))
    return tuple(sorted([a, b]))


def _get_or_create_memory_layer(geom_type, name, crs_authid, fields):
    """Reuse existing temporary layer in current QGIS project, or create it."""
    try:
        matches = QgsProject.instance().mapLayersByName(name)
        for lyr in matches:
            if lyr is not None and lyr.isValid():
                return lyr, False
    except Exception:
        _LOGGER.debug("Non-critical operation failed", exc_info=True)
    lyr = _make_memory_layer(geom_type, name, crs_authid)
    provider = lyr.dataProvider()
    provider.addAttributes(fields)
    lyr.updateFields()
    return lyr, True


def _load_existing_point_numbers(point_layer):
    """
    Reads existing point labels from the current project layer.
    Returns:
    - seen_points: coordinate key -> point number
    - max_no: maximum existing point number
    """
    seen_points = {}
    max_no = 0

    if point_layer is None or not point_layer.isValid():
        return seen_points, max_no

    for f in point_layer.getFeatures():
        geom = f.geometry()
        if geom is None or geom.isEmpty():
            continue
        try:
            pt = geom.asPoint()
            pkey = _point_key(QgsPointXY(pt))
            pno = int(f["PNO"])
            seen_points[pkey] = pno
            if pno > max_no:
                max_no = pno
        except Exception:
            _LOGGER.debug("Skipping invalid item", exc_info=True)
            continue
    return seen_points, max_no


def _load_existing_segments(line_layer):
    """Reads existing segment geometries so shared/current segments are not duplicated."""
    seen_segments = set()

    if line_layer is None or not line_layer.isValid():
        return seen_segments

    for f in line_layer.getFeatures():
        geom = f.geometry()
        if geom is None or geom.isEmpty():
            continue
        try:
            line = geom.asPolyline()
            if len(line) >= 2:
                p1 = QgsPointXY(line[0])
                p2 = QgsPointXY(line[-1])
                seen_segments.add(_segment_key(p1, p2))
        except Exception:
            _LOGGER.debug("Skipping invalid item", exc_info=True)
            continue
    return seen_segments


def generate_vertex_segment_report(parcels_layer, buildings_layer, output_txt_path):
    """
    Creates/reuses two temporary layers in the current project:
    - Cadastre Vertex Numbers: vertex points with labels
    - Cadastre Segment Lengths: segment lines with length labels above line

    Important rules:
    - existing points in the current project are not duplicated
    - numbering continues from the highest existing PNO
    - shared vertices between selected polygons are stored once
    - shared segment labels are stored once
    - TXT header is Nr, Y, X, while the values remain: second column = X, third column = Y
    """
    if not output_txt_path:
        raise ValueError("Output TXT path is missing.")

    items = []
    if parcels_layer is not None:
        for f in _selected_features(parcels_layer):
            items.append(("PARC_TRANS", parcels_layer, f))
    if buildings_layer is not None:
        for f in _selected_features(buildings_layer):
            items.append(("BUILDINGS_TRANS", buildings_layer, f))

    if not items:
        raise ValueError("Select one or more parcel/building polygons first.")

    crs_authid = None
    if parcels_layer is not None and parcels_layer.isValid():
        crs_authid = parcels_layer.crs().authid()
    elif buildings_layer is not None and buildings_layer.isValid():
        crs_authid = buildings_layer.crs().authid()

    point_layer, point_new = _get_or_create_memory_layer(
        "Point",
        "Cadastre Vertex Numbers",
        crs_authid,
        [
            QgsField("PNO", QVariant.Int),
            QgsField("X", QVariant.Double),
            QgsField("Y", QVariant.Double),
        ],
    )
    line_layer, line_new = _get_or_create_memory_layer(
        "LineString",
        "Cadastre Segment Lengths",
        crs_authid,
        [
            QgsField("LENGTH", QVariant.Double),
            QgsField("LENGTH_TXT", QVariant.String),
            QgsField("LAYER", QVariant.String),
            QgsField("SRC_FID", QVariant.Int),
            QgsField("RING", QVariant.Int),
        ],
    )

    point_provider = point_layer.dataProvider()
    line_provider = line_layer.dataProvider()

    point_features = []
    line_features = []

    seen_points, max_point_no = _load_existing_point_numbers(point_layer)
    seen_segments = _load_existing_segments(line_layer)
    point_no = max_point_no + 1

    for layer_name, _layer, feat in items:
        geom = feat.geometry()
        rings = _rings_from_polygon_geometry(geom)
        ring_no = 0

        for ring in rings:
            ring_no += 1

            for pt in ring:
                pkey = _point_key(pt)
                if pkey in seen_points:
                    continue

                pf = QgsFeature(point_layer.fields())
                pf.setGeometry(QgsGeometry.fromPointXY(pt))
                pf.setAttributes([
                    point_no,
                    round(pt.x(), 2),
                    round(pt.y(), 2),
                ])
                point_features.append(pf)
                seen_points[pkey] = point_no
                point_no += 1

            n = len(ring)
            for i in range(n):
                p1 = ring[i]
                p2 = ring[(i + 1) % n]
                key = _segment_key(p1, p2)
                if key in seen_segments:
                    continue
                seen_segments.add(key)

                seg_geom = QgsGeometry.fromPolylineXY([p1, p2])
                length = float(seg_geom.length())
                lf = QgsFeature(line_layer.fields())
                lf.setGeometry(seg_geom)
                lf.setAttributes([
                    round(length, 2),
                    f"{length:.2f} m",
                    layer_name,
                    int(feat.id()),
                    ring_no,
                ])
                line_features.append(lf)

    if point_features:
        point_provider.addFeatures(point_features)
        point_layer.updateExtents()
    if line_features:
        line_provider.addFeatures(line_features)
        line_layer.updateExtents()

    _set_point_labels(point_layer, "PNO", 1.5, 1.25, 1.5)
    _set_line_labels(line_layer, "LENGTH_TXT", 2.0)

    if line_new:
        QgsProject.instance().addMapLayer(line_layer)
    if point_new:
        QgsProject.instance().addMapLayer(point_layer)

    # Export all current project points from the reused layer, ordered by point number.
    rows = []
    for f in point_layer.getFeatures():
        try:
            rows.append((int(f["PNO"]), float(f["X"]), float(f["Y"])))
        except Exception:
            _LOGGER.debug("Skipping invalid item", exc_info=True)
            continue
    rows.sort(key=lambda r: r[0])

    txt_rows = ["Nr\tY\tX"]
    for pno, x, y in rows:
        # Header is intentionally Y, X; values remain as before: column 2 = X, column 3 = Y.
        txt_rows.append(f"{pno}\t{x:.2f}\t{y:.2f}")

    with open(output_txt_path, "w", encoding="utf-8") as f:
        f.write("\n".join(txt_rows))
        f.write("\n")

    return {
        "points": len(point_features),
        "segments": len(line_features),
        "txt": output_txt_path,
    }
