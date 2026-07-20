"""Topology repair helpers for Cadastre ZIP Editor.

This module implements two complementary repair stages:

1. segment-by-segment boundary noding, which creates shared vertices at exact
   crossings and T-junctions; and
2. a QGIS-native self-snap pass (equivalent to Processing Toolbox -> Snap
   geometries to layer) for small boundary mismatches which cannot be repaired
   by inserting a node alone.

All changes are applied as undoable edit commands. Attribute values are never
modified by this module.
"""

from math import hypot

from qgis.core import QgsGeometry, QgsPoint, QgsPointXY, QgsRectangle, QgsWkbTypes


DEFAULT_TOLERANCE = 0.01  # metres for EPSG:6316


def _point_key(point, tolerance):
    scale = 1.0 / max(tolerance, 1e-12)
    return (int(round(point.x() * scale)), int(round(point.y() * scale)))


def _distance(a, b):
    return hypot(a.x() - b.x(), a.y() - b.y())


def _geometry_has_vertex(geometry, point, tolerance):
    if geometry is None or geometry.isEmpty():
        return False
    tol2 = tolerance * tolerance
    try:
        for vertex in geometry.vertices():
            dx = vertex.x() - point.x()
            dy = vertex.y() - point.y()
            if dx * dx + dy * dy <= tol2:
                return True
    except Exception:
        return False
    return False


def _point_segment_distance(point, a, b):
    dx = b.x() - a.x()
    dy = b.y() - a.y()
    length2 = dx * dx + dy * dy
    if length2 <= 1e-24:
        return _distance(point, a)
    t = ((point.x() - a.x()) * dx + (point.y() - a.y()) * dy) / length2
    t = max(0.0, min(1.0, t))
    px = a.x() + t * dx
    py = a.y() + t * dy
    return hypot(point.x() - px, point.y() - py)


def _point_on_segment(point, a, b, tolerance):
    return _point_segment_distance(point, a, b) <= tolerance


def _rings_from_polygon(geometry):
    """Return polygon rings as lists of QgsPointXY, including closure."""
    rings = []
    if geometry is None or geometry.isEmpty():
        return rings
    try:
        if QgsWkbTypes.isMultiType(geometry.wkbType()):
            polygons = geometry.asMultiPolygon()
        else:
            polygons = [geometry.asPolygon()]
    except Exception:
        return rings

    for polygon in polygons:
        for ring in polygon:
            pts = [QgsPointXY(p.x(), p.y()) for p in ring]
            if len(pts) < 2:
                continue
            if _distance(pts[0], pts[-1]) > 1e-12:
                pts.append(QgsPointXY(pts[0]))
            rings.append(pts)
    return rings


def _segments_from_polygon(geometry):
    segments = []
    for ring in _rings_from_polygon(geometry):
        for i in range(len(ring) - 1):
            a, b = ring[i], ring[i + 1]
            if _distance(a, b) > 1e-12:
                segments.append((a, b))
    return segments


def _cross(ax, ay, bx, by):
    return ax * by - ay * bx


def _segment_intersection_points(a, b, c, d, tolerance):
    """Return exact/near segment intersection nodes.

    Handles proper crossings, endpoint/T-junction contacts and collinear
    overlap endpoints. The function intentionally returns only points already
    located on both segments; it does not reshape a boundary.
    """
    points = []
    seen = set()

    def add(point):
        key = _point_key(point, tolerance)
        if key not in seen:
            seen.add(key)
            points.append(point)

    rx, ry = b.x() - a.x(), b.y() - a.y()
    sx, sy = d.x() - c.x(), d.y() - c.y()
    qpx, qpy = c.x() - a.x(), c.y() - a.y()
    denom = _cross(rx, ry, sx, sy)
    scale = max(hypot(rx, ry), hypot(sx, sy), 1.0)
    eps = tolerance / scale

    if abs(denom) > eps:
        t = _cross(qpx, qpy, sx, sy) / denom
        u = _cross(qpx, qpy, rx, ry) / denom
        if -eps <= t <= 1.0 + eps and -eps <= u <= 1.0 + eps:
            p = QgsPointXY(a.x() + t * rx, a.y() + t * ry)
            if _point_on_segment(p, a, b, tolerance) and _point_on_segment(p, c, d, tolerance):
                add(p)
    else:
        # Parallel or collinear. Endpoints lying on the opposite segment are
        # exactly the nodes required to make an overlap topologically shared.
        for p in (a, b):
            if _point_on_segment(p, c, d, tolerance):
                add(QgsPointXY(p))
        for p in (c, d):
            if _point_on_segment(p, a, b, tolerance):
                add(QgsPointXY(p))

    # Robust T-junction fallback for floating-point differences.
    for p in (a, b):
        if _point_on_segment(p, c, d, tolerance):
            add(QgsPointXY(p))
    for p in (c, d):
        if _point_on_segment(p, a, b, tolerance):
            add(QgsPointXY(p))

    return points


def _expanded_rectangle(rectangle, tolerance):
    return QgsRectangle(
        rectangle.xMinimum() - tolerance,
        rectangle.yMinimum() - tolerance,
        rectangle.xMaximum() + tolerance,
        rectangle.yMaximum() + tolerance,
    )


def find_missing_shared_vertices(layer, tolerance=DEFAULT_TOLERANCE):
    """Find missing shared vertices by segment-by-segment noding.

    Returns ``{feature_id: [QgsPointXY, ...]}``. Every polygon pair is analysed
    at segment level, avoiding dependence on GEOS collection output types.
    """
    missing = {}
    if layer is None or not layer.isValid():
        return missing

    features = list(layer.getFeatures())
    data = {}
    for feature in features:
        geometry = QgsGeometry(feature.geometry())
        if geometry is None or geometry.isEmpty():
            continue
        if QgsWkbTypes.geometryType(geometry.wkbType()) != QgsWkbTypes.PolygonGeometry:
            continue
        data[feature.id()] = {
            "geometry": geometry,
            "bbox": _expanded_rectangle(geometry.boundingBox(), tolerance),
            "segments": _segments_from_polygon(geometry),
        }

    fids = list(data.keys())
    keys_by_fid = {}

    for i, fid_a in enumerate(fids):
        item_a = data[fid_a]
        for fid_b in fids[i + 1:]:
            item_b = data[fid_b]
            if not item_a["bbox"].intersects(item_b["bbox"]):
                continue

            candidates = []
            candidate_keys = set()
            for a, b in item_a["segments"]:
                # cheap bbox test at segment level
                box_a = QgsRectangle(
                    min(a.x(), b.x()) - tolerance,
                    min(a.y(), b.y()) - tolerance,
                    max(a.x(), b.x()) + tolerance,
                    max(a.y(), b.y()) + tolerance,
                )
                for c, d in item_b["segments"]:
                    box_b = QgsRectangle(
                        min(c.x(), d.x()) - tolerance,
                        min(c.y(), d.y()) - tolerance,
                        max(c.x(), d.x()) + tolerance,
                        max(c.y(), d.y()) + tolerance,
                    )
                    if not box_a.intersects(box_b):
                        continue
                    for point in _segment_intersection_points(a, b, c, d, tolerance):
                        key = _point_key(point, tolerance)
                        if key not in candidate_keys:
                            candidate_keys.add(key)
                            candidates.append(point)

            for point in candidates:
                for fid in (fid_a, fid_b):
                    geometry = data[fid]["geometry"]
                    if _geometry_has_vertex(geometry, point, tolerance):
                        continue
                    key = _point_key(point, tolerance)
                    keys = keys_by_fid.setdefault(fid, set())
                    if key in keys:
                        continue
                    keys.add(key)
                    missing.setdefault(fid, []).append(point)

    return missing


def _add_topological_point(geometry, point, tolerance):
    if _geometry_has_vertex(geometry, point, tolerance):
        return False
    before = geometry.asWkb()
    try:
        geometry.addTopologicalPoint(QgsPoint(point.x(), point.y()), tolerance, 1e-12)
    except (TypeError, AttributeError):
        try:
            geometry.addTopologicalPoint(point, tolerance, 1e-12)
        except Exception:
            return False
    except Exception:
        return False
    return geometry.asWkb() != before or _geometry_has_vertex(geometry, point, tolerance)


def apply_missing_shared_vertices(layer, missing=None, tolerance=DEFAULT_TOLERANCE):
    """Insert all detected boundary nodes as one undoable edit command."""
    summary = {"features_changed": 0, "vertices_added": 0, "missing_before": 0}
    if layer is None or not layer.isValid():
        return summary
    if missing is None:
        missing = find_missing_shared_vertices(layer, tolerance)
    summary["missing_before"] = sum(len(points) for points in missing.values())
    if not missing:
        return summary
    if not layer.isEditable() and not layer.startEditing():
        return summary

    layer.beginEditCommand("Create shared intersection vertices")
    signals_were_blocked = layer.signalsBlocked()
    layer.blockSignals(True)
    try:
        for fid, points in missing.items():
            feature = layer.getFeature(fid)
            if not feature.isValid():
                continue
            geometry = QgsGeometry(feature.geometry())
            added = 0
            for point in points:
                if _add_topological_point(geometry, point, tolerance):
                    added += 1
            if added and layer.changeGeometry(fid, geometry):
                summary["features_changed"] += 1
                summary["vertices_added"] += added
        layer.endEditCommand()
    except Exception:
        layer.destroyEditCommand()
        raise
    finally:
        layer.blockSignals(signals_were_blocked)
        layer.triggerRepaint()
    return summary


def snap_geometries_to_same_layer(layer, tolerance=DEFAULT_TOLERANCE):
    """Run QGIS native self-snap and write repaired geometries back.

    This mirrors Processing Toolbox -> Snap geometries to layer with behaviour
    0 (prefer closest point and insert extra vertices where required). It is a
    fallback for small gaps caused by near-coincident boundaries. The operation
    is undoable and leaves all attributes untouched.
    """
    summary = {"features_changed": 0, "available": False, "error": ""}
    if layer is None or not layer.isValid() or layer.featureCount() == 0:
        return summary
    try:
        import processing
        result = processing.run(
            "native:snapgeometries",
            {
                "INPUT": layer,
                "REFERENCE_LAYER": layer,
                "TOLERANCE": float(tolerance),
                "BEHAVIOR": 0,
                "OUTPUT": "memory:",
            },
        )
        output = result.get("OUTPUT")
        if output is None or not output.isValid():
            return summary
        summary["available"] = True
    except Exception as exc:
        summary["error"] = str(exc)
        return summary

    source_features = list(layer.getFeatures())
    output_features = list(output.getFeatures())
    if len(source_features) != len(output_features):
        summary["error"] = "Self-snap output feature count differs from input."
        return summary

    if not layer.isEditable() and not layer.startEditing():
        summary["error"] = "Layer could not be placed in edit mode."
        return summary

    layer.beginEditCommand("Snap geometries and create shared boundary nodes")
    signals_were_blocked = layer.signalsBlocked()
    layer.blockSignals(True)
    try:
        for source_feature, output_feature in zip(source_features, output_features):
            new_geometry = output_feature.geometry()
            old_geometry = source_feature.geometry()
            if new_geometry is None or new_geometry.isEmpty():
                continue
            if old_geometry.asWkb() == new_geometry.asWkb():
                continue
            if layer.changeGeometry(source_feature.id(), QgsGeometry(new_geometry)):
                summary["features_changed"] += 1
        layer.endEditCommand()
    except Exception:
        layer.destroyEditCommand()
        raise
    finally:
        layer.blockSignals(signals_were_blocked)
        layer.triggerRepaint()
    return summary


def find_gap_boundary_vertices(layer, tolerance=DEFAULT_TOLERANCE):
    """Compatibility wrapper retained for the existing validation workflow."""
    return find_missing_shared_vertices(layer, tolerance)


def merge_missing_vertex_maps(*maps):
    merged = {}
    keys_by_fid = {}
    for mapping in maps:
        if not mapping:
            continue
        for fid, points in mapping.items():
            keys = keys_by_fid.setdefault(fid, set())
            for point in points:
                key = _point_key(point, DEFAULT_TOLERANCE)
                if key in keys:
                    continue
                keys.add(key)
                merged.setdefault(fid, []).append(point)
    return merged
