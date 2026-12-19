# /// script
# dependencies = ["fonttools[woff]==4.69.1", "uharfbuzz==0.57.0"]
# ///
"""Export the editable guide diagrams to SVG with outlined labels."""

import argparse
import base64
from functools import cache
from io import BytesIO
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.ttLib import TTFont
import uharfbuzz as hb

ASSETS = Path(__file__).resolve().parent
SVG = "{http://www.w3.org/2000/svg}"
ET.register_namespace("", SVG[1:-1])


@cache
def load_font(family, weight):
    font_css = (ASSETS / "diagram-fonts.css").read_text(encoding="utf-8")
    encoded = re.search(
        rf'font-family: "{re.escape(family)}"[^}}]*;base64,([^"]+)', font_css
    ).group(1)
    font = TTFont(BytesIO(base64.b64decode(encoded, validate=True)))
    glyphs = font.getGlyphSet(location={"wght": weight} if "fvar" in font else None)
    font.flavor = None
    binary = BytesIO()
    font.save(binary)
    shaper = hb.Font(hb.Face(binary.getvalue()))
    if "fvar" in font:
        shaper.set_variations({"wght": weight})
    return font, glyphs, shaper


def outline_labels(svg, diagram):
    definitions = svg.find(SVG + "defs")
    properties = (
        "fill", "font-family", "font-size", "font-weight", "font-style",
        "letter-spacing", "text-anchor",
    )
    inherited = {svg: {key: svg.get(key) for key in properties}}
    for parent in svg.iter():
        for child in parent:
            inherited[child] = {key: child.get(key, inherited[parent][key]) for key in properties}

    drawn = {}
    for parent in svg.iter():
        for index, label in enumerate(parent):
            if label.tag != SVG + "text":
                continue
            if len(label) or set(label.attrib) - {"x", "y", *properties}:
                raise ValueError(f"Unsupported label layout in {diagram}: {label.attrib}")
            value = label.text or ""
            style = inherited[label]
            is_mono = "IBM Plex Mono" in (style["font-family"] or "")
            family = "IBM Plex Mono" if is_mono else "Archivo"
            weight = int(style["font-weight"] or 400) if family == "Archivo" else 400
            size = float((style["font-size"] or "16").removesuffix("px"))
            font, glyphs, shaper = load_font(family, weight)
            scale = size / font["head"].unitsPerEm
            spacing = style["letter-spacing"] or "0"
            if spacing.endswith("em"):
                spacing_px = float(spacing[:-2]) * size
            else:
                spacing_px = float(spacing.removesuffix("px"))
            tracking = spacing_px / scale

            buffer = hb.Buffer()
            buffer.add_str(value)
            buffer.guess_segment_properties()
            hb.shape(shaper, buffer)
            positions = buffer.glyph_positions
            width = sum(p.x_advance + tracking for p in positions) * scale
            anchor = {"start": 0, "middle": 0.5, "end": 1}[style["text-anchor"] or "start"]
            x = float(label.get("x")) - anchor * width
            y = float(label.get("y"))
            group = ET.Element(SVG + "g", {
                "fill": style["fill"] or "#eff4fb",
                "aria-label": value,
                "transform": f"translate({x:.4f} {y:g}) scale({scale:.8g} {-scale:.8g})",
            })
            if style["font-style"] == "italic":
                group.set("transform", group.get("transform") + " skewX(11)")
            advance = 0
            for glyph, position in zip(buffer.glyph_infos, positions, strict=True):
                if glyph.codepoint == 0:
                    raise ValueError(f"A glyph is missing from {family}: {value!r}")
                key = (family, weight, glyph.codepoint)
                if key not in drawn:
                    name = font.getGlyphName(glyph.codepoint)
                    pen = SVGPathPen(
                        glyphs, ntos=lambda number: f"{number:.2f}".rstrip("0").rstrip("."),
                    )
                    glyphs[name].draw(pen)
                    shape = pen.getCommands()
                    glyph_id = f"{diagram}-letter-{len(drawn)}" if shape else None
                    drawn[key] = glyph_id
                    if glyph_id:
                        ET.SubElement(definitions, SVG + "path", {"id": glyph_id, "d": shape})
                if drawn[key]:
                    ET.SubElement(group, SVG + "use", {
                        "href": f"#{drawn[key]}",
                        "x": f"{advance + position.x_offset:g}",
                        "y": f"{position.y_offset:g}",
                    })
                advance += position.x_advance + tracking
            group.tail = label.tail
            parent[index] = group


def export_diagrams(exporter):
    sources = sorted(ASSETS.glob("*.html"))
    with TemporaryDirectory(dir=ASSETS) as temp:
        for source in sources:
            output = Path(temp) / source.with_suffix(".svg").name
            subprocess.run(
                [sys.executable, str(exporter), str(source), str(output), "--system-fonts"],
                check=True,
            )
            parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
            svg = ET.parse(output, parser=parser).getroot()
            outline_labels(svg, source.stem)
            xml = ET.tostring(svg, encoding="utf-8", xml_declaration=True)
            output.write_bytes(b"\n".join(line.rstrip() for line in xml.splitlines()) + b"\n")

        for source in sources:
            svg = source.with_suffix(".svg")
            (Path(temp) / svg.name).replace(svg)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exporter", type=Path, help="Path to Diagram Design's export_svg.py")
    export_diagrams(parser.parse_args().exporter)
