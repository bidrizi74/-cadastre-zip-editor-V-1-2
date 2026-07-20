import logging
_LOGGER = logging.getLogger(__name__)

import os
import shutil
import tempfile
import zipfile
try:
    from defusedxml import ElementTree as ET
except Exception:
    from xml.etree import ElementTree as ET  # nosec B405 - fallback only if defusedxml is unavailable in local QGIS runtime

from qgis.core import QgsWkbTypes


WFS_NS = "http://www.opengis.net/wfs"
GML_NS = "http://www.opengis.net/gml"
AKN_NS = "http://www.openplans.org/topp"
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"

ET.register_namespace("wfs", WFS_NS)
ET.register_namespace("gml", GML_NS)
ET.register_namespace("akn", AKN_NS)
ET.register_namespace("xsi", XSI_NS)


PARCEL_FIELD_ORDER = [
    "ID",
    "ID_PROC",
    "ID_PROC_EXPORT",
    "ID_PARC",
    "ID_PP",
    "MAIN_PARCEL",
    "OPS_KOPS",
    "PLIST",
    "BROJ",
    "DEL",
    "BZG",
    "KLASA",
    "SKICA",
    "SOPS",
    "AREA",
    "PARCNO",
    "CADMUN",
    "GIS_ELAB",
    "GIS_WORK",
    "KULT",
    "MESTO",
    "LOCK_ID_PROC",
]

BUILDING_FIELD_ORDER = [
    "ID",
    "ID_PROC",
    "ID_PROC_EXPORT",
    "ID_PARC",
    "ID_PP",
    "MAIN_PARCEL",
    "GIS_WORK",
    "CADMUN",
    "BUILDNO",
    "PARCNO",
    "OPS",
    "PLIST",
    "BROJ",
    "DEL",
    "BZG",
    "KLASA",
    "SKICA",
    "SOPS",
    "AREA",
    "GIS_ELAB",
    "KULT",
    "MESTO",
    "TYPE",
    "ADDRESS",
    "OWNER",
    "LOCK_ID_PROC",
]


def _pretty_indent(elem, level=0):
    i = "\n" + level * "  "
    if len(elem):
        if not elem.text or not elem.text.strip():
            elem.text = i + "  "
        for e in elem:
            _pretty_indent(e, level + 1)
        if not e.tail or not e.tail.strip():
            e.tail = i
    if level and (not elem.tail or not elem.tail.strip()):
        elem.tail = i


def _strip_xml_whitespace(elem):
    """Remove formatting whitespace so elab.xml matches MakEdit compact style."""
    if elem.text is not None and elem.text.strip() == "":
        elem.text = None
    if elem.tail is not None and elem.tail.strip() == "":
        elem.tail = None
    for child in list(elem):
        _strip_xml_whitespace(child)


def _coords_from_polygon_geometry(geom):
    if geom is None or geom.isEmpty():
        return None

    if QgsWkbTypes.geometryType(geom.wkbType()) != QgsWkbTypes.PolygonGeometry:
        return None

    if QgsWkbTypes.isMultiType(geom.wkbType()):
        multi = geom.asMultiPolygon()
        if not multi or len(multi) != 1:
            return None
        poly = multi[0]
    else:
        poly = geom.asPolygon()

    if not poly:
        return None

    outer = poly[0]
    holes = poly[1:] if len(poly) > 1 else []

    def ring_to_text(ring):
        return " ".join([f"{pt.x()},{pt.y()}" for pt in ring])

    return {
        "outer": ring_to_text(outer),
        "holes": [ring_to_text(h) for h in holes],
    }


def _add_polygon_geometry(parent_elem, geom):
    coords = _coords_from_polygon_geometry(geom)
    if coords is None:
        return

    geom_elem = ET.SubElement(parent_elem, f"{{{AKN_NS}}}GEOMETRY")
    poly_elem = ET.SubElement(geom_elem, f"{{{GML_NS}}}Polygon")

    outer_elem = ET.SubElement(poly_elem, f"{{{GML_NS}}}outerBoundaryIs")
    outer_ring = ET.SubElement(outer_elem, f"{{{GML_NS}}}LinearRing")
    outer_coords = ET.SubElement(outer_ring, f"{{{GML_NS}}}coordinates")
    outer_coords.text = coords["outer"]

    for hole in coords["holes"]:
        inner_elem = ET.SubElement(poly_elem, f"{{{GML_NS}}}innerBoundaryIs")
        inner_ring = ET.SubElement(inner_elem, f"{{{GML_NS}}}LinearRing")
        inner_coords = ET.SubElement(inner_ring, f"{{{GML_NS}}}coordinates")
        inner_coords.text = hole


def _feature_sort_key(feature, primary_field, secondary_field="ID"):
    v1 = feature[primary_field] if primary_field in feature.fields().names() else ""
    v2 = feature[secondary_field] if secondary_field in feature.fields().names() else ""
    return (str(v1 or ""), str(v2 or ""), feature.id())


def _build_root(schema_location):
    root = ET.Element(
        f"{{{WFS_NS}}}FeatureCollection",
        {
            f"{{{XSI_NS}}}schemaLocation": schema_location
        }
    )
    return root


def write_parcels_gml(layer, output_path):
    schema_location = (
        "http://www.openplans.org/topp "
        "http://128.128.0.105/MakEditProxy/dzgr_build_trans.xsd "
        "http://www.opengis.net/wfs "
        "http://128.128.0.105/MakEditProxy/WFS-basic.xsd"
    )

    root = _build_root(schema_location)

    features = sorted(
        list(layer.getFeatures()),
        key=lambda f: _feature_sort_key(f, "PARCNO", "ID")
    )

    for idx, feat in enumerate(features, start=1):
        member = ET.SubElement(root, f"{{{GML_NS}}}featureMember")
        parcel_elem = ET.SubElement(
            member,
            f"{{{AKN_NS}}}PARC_TRANS",
            {"fid": f"PARC_TRANS.{idx}"}
        )

        for field_name in PARCEL_FIELD_ORDER:
            child = ET.SubElement(parcel_elem, f"{{{AKN_NS}}}{field_name}")
            value = feat[field_name]
            child.text = "" if value is None else str(value)

        _add_polygon_geometry(parcel_elem, feat.geometry())

    _pretty_indent(root)
    tree = ET.ElementTree(root)
    tree.write(output_path, encoding="utf-8", xml_declaration=True)


def write_buildings_gml(layer, output_path):
    schema_location = (
        "http://www.openplans.org/topp "
        "http://128.128.0.105/MakEditProxy/dzgr_parc_trans.xsd "
        "http://www.opengis.net/wfs "
        "http://128.128.0.105/MakEditProxy/WFS-basic.xsd"
    )

    root = _build_root(schema_location)

    features = sorted(
        list(layer.getFeatures()),
        key=lambda f: _feature_sort_key(f, "BUILDNO", "ID")
    )

    for idx, feat in enumerate(features, start=1):
        member = ET.SubElement(root, f"{{{GML_NS}}}featureMember")
        building_elem = ET.SubElement(
            member,
            f"{{{AKN_NS}}}BUILDINGS_TRANS",
            {"fid": f"BUILDINGS_TRANS.{idx}"}
        )

        for field_name in BUILDING_FIELD_ORDER:
            child = ET.SubElement(building_elem, f"{{{AKN_NS}}}{field_name}")
            value = feat[field_name]
            child.text = "" if value is None else str(value)

        _add_polygon_geometry(building_elem, feat.geometry())

    _pretty_indent(root)
    tree = ET.ElementTree(root)
    tree.write(output_path, encoding="utf-8", xml_declaration=True)



def _format_coord_num(value):
    try:
        txt = f"{float(value):.2f}"
        return txt.rstrip("0").rstrip(".") if "." in txt else txt
    except Exception:
        return str(value)


def _polygon_wkt_from_geometry(geom, comma_space=True):
    coords = _coords_from_polygon_geometry(geom)
    if coords is None:
        return ""

    # Use exterior ring only for MakEdit-style new_building metadata.
    ring_text = coords["outer"]
    pts = []
    for pair in ring_text.split():
        try:
            x, y = pair.split(",")[:2]
            pts.append(f"{_format_coord_num(x)} {_format_coord_num(y)}")
        except Exception:
            _LOGGER.debug("Skipping invalid item", exc_info=True)
            continue
    sep = ", " if comma_space else ","
    return "POLYGON((" + sep.join(pts) + "))"


def _normalize_area_for_elab(value):
    if value is None:
        return ""
    txt = str(value).strip().replace(",", ".")
    if txt == "":
        return ""
    try:
        return f"{float(txt):.2f}"
    except Exception:
        return txt


def _text_or_empty(value):
    if value is None:
        return ""
    return str(value)


def _is_new_building_feature(feat):
    names = feat.fields().names()
    gis_work = str(feat["GIS_WORK"]).strip().upper() if "GIS_WORK" in names and feat["GIS_WORK"] is not None else ""
    gis_elab = str(feat["GIS_ELAB"]).strip() if "GIS_ELAB" in names and feat["GIS_ELAB"] is not None else ""
    return gis_work == "P" or gis_elab == "1"


def update_elab_xml_with_new_buildings(elab_xml_path, buildings_layer):
    """
    Adds MakEdit-compatible <new_building> entries to elab.xml for newly added buildings.
    New buildings are identified by GIS_WORK='P' or GIS_ELAB='1'.
    """
    if buildings_layer is None:
        return

    try:
        tree = ET.parse(elab_xml_path)  # nosec B314 - elab.xml is parsed from selected cadastral package; defusedxml is used when available
        root = tree.getroot()
    except Exception:
        return

    procedure = root.find("procedure")
    if procedure is None:
        procedure = ET.SubElement(root, "procedure")

    # Avoid duplicated entries when export is repeated from a copied/processed elab.xml.
    for child in list(procedure):
        if child.tag == "new_building":
            procedure.remove(child)

    new_buildings = [f for f in buildings_layer.getFeatures() if _is_new_building_feature(f)]

    for order, feat in enumerate(new_buildings, start=1):
        names = feat.fields().names()

        nb = ET.SubElement(procedure, "new_building", {"order": str(order)})
        input_elem = ET.SubElement(nb, "input")

        geom_txt = _polygon_wkt_from_geometry(feat.geometry(), comma_space=True)
        geom_orig_txt = _polygon_wkt_from_geometry(feat.geometry(), comma_space=False)

        geometry = ET.SubElement(input_elem, "geometry")
        geometry.text = geom_txt
        geometry_original = ET.SubElement(input_elem, "geometry_original")
        geometry_original.text = geom_orig_txt

        result = ET.SubElement(nb, "result")
        building = ET.SubElement(result, "building")

        def add(tag, value=""):
            elem = ET.SubElement(building, tag)
            elem.text = _text_or_empty(value)
            return elem

        # MakEdit-style elab.xml keeps optional descriptive fields empty in the
        # <new_building>/<result>/<building> block. Core identifiers and area
        # are written; PLIST, city, culture, owner, etc. are emitted as empty tags.
        add("cadmun", feat["CADMUN"] if "CADMUN" in names else "")
        add("parcno", feat["PARCNO"] if "PARCNO" in names else "")
        add("buildno", feat["BUILDNO"] if "BUILDNO" in names else "")
        add("plist", "")
        add("area", _normalize_area_for_elab(feat["AREA"] if "AREA" in names else ""))
        add("owner", "")
        add("street", "")
        add("house_no", "")
        add("city", "")
        add("culture", "")
        add("legal", "")
        add("usage", "")
        add("build_usage", "")
        ET.SubElement(building, "building_parts")

    try:
        # Do not pretty-indent elab.xml. MakEdit writes this file compactly, and
        # empty optional tags are serialized as <tag/>.
        _strip_xml_whitespace(root)
        tree.write(elab_xml_path, encoding="ISO-8859-1", xml_declaration=True, short_empty_elements=True)
    except Exception:
        _LOGGER.debug("Non-critical operation failed", exc_info=True)
def export_final_zip(package, session_info, output_zip_path):
    if package is None:
        raise Exception("No source package loaded.")

    if session_info is None:
        raise Exception("No editable layers available.")

    parcels_layer = session_info["parcels_layer"]
    buildings_layer = session_info["buildings_layer"]

    work_dir = tempfile.mkdtemp(prefix="cadastre_export_")

    parcels_gml = os.path.join(work_dir, "parcels.gml")
    buildings_gml = os.path.join(work_dir, "buildings.gml")
    parcels_o_gml = os.path.join(work_dir, "parcels_o.gml")
    buildings_o_gml = os.path.join(work_dir, "buildings_o.gml")
    elab_xml = os.path.join(work_dir, "elab.xml")

    write_parcels_gml(parcels_layer, parcels_gml)
    write_buildings_gml(buildings_layer, buildings_gml)

    shutil.copy2(package.get_path("parcels_o.gml"), parcels_o_gml)
    shutil.copy2(package.get_path("buildings_o.gml"), buildings_o_gml)
    shutil.copy2(package.get_path("elab.xml"), elab_xml)

    update_elab_xml_with_new_buildings(elab_xml, buildings_layer)

    with zipfile.ZipFile(output_zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(parcels_o_gml, arcname="parcels_o.gml")
        zf.write(parcels_gml, arcname="parcels.gml")
        zf.write(buildings_o_gml, arcname="buildings_o.gml")
        zf.write(buildings_gml, arcname="buildings.gml")
        zf.write(elab_xml, arcname="elab.xml")

    return output_zip_path