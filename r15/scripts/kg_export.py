"""Export a local knowledge graph to GraphML, CSV, DOT, PDF, and an image preview."""

import argparse
import csv
from io import StringIO
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import xml.etree.ElementTree as ET


GRAPHML_NS = "http://graphml.graphdrawing.org/xmlns"
SVG_NS = "http://www.w3.org/2000/svg"
XML_ILLEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
NODE_FIELDS = ("node_id", "label", "type", "scope", "source_id", "aliases", "instance_of", "attributes", "evidence")
EDGE_FIELDS = ("edge_id", "head", "relation", "tail", "source_id", "polarity", "evidence_strength", "derived",
               "conditions", "evidence")
COLORS = ("#83c6ed", "#f6b087", "#9cdbab", "#c8b5ee", "#f0ce75", "#e7a9c8", "#8cd6d4", "#c9bd9d")


def read_text(path):
    data = path.read_bytes()
    for encoding in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding).lstrip("\ufeff")
        except UnicodeDecodeError:
            pass
    return data.decode("utf-8", errors="replace")


def write_atomic(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="wb", delete=False) as handle:
        temporary = handle.name
        try:
            handle.write(content.encode("utf-8") if isinstance(content, str) else content)
            handle.close()
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


def evidence_summary(row):
    parts = []
    for item in (row.get("evidence") or [])[:3]:
        if not isinstance(item, dict):
            continue
        source = item.get("source_id") or ""
        paragraph = item.get("paragraph_id") or ""
        location = ":".join(str(value) for value in (source, paragraph) if value)
        quote = " ".join(str(item.get("quote") or "").split())
        if len(quote) > 100:
            quote = quote[:99] + "…"
        parts.append(" ".join(value for value in (location, quote) if value))
    return " | ".join(parts)


def field_text(value):
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def csv_text(rows, fields):
    handle = StringIO(newline="")
    writer = csv.DictWriter(handle, fieldnames=(*fields, "evidence_summary"), lineterminator="\r\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({**{key: field_text(row.get(key)) for key in fields},
                         "evidence_summary": evidence_summary(row)})
    return handle.getvalue()


def graphml_ids(rows, field, prefix):
    raw = {row[field] for row in rows}
    used = set()
    for index, row in enumerate(rows):
        value = row[field]
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.:-]*", value) and value not in used:
            identifier = value
        else:
            identifier = "{}{}".format(prefix, index)
            while identifier in raw or identifier in used:
                identifier += "_"
        used.add(identifier)
        yield identifier


def graphml_text(nodes, edges):
    root = ET.Element("graphml", {"xmlns": GRAPHML_NS})
    fields = {
        "node": ("node_id", "label", "type", "scope", "source_id", "evidence"),
        "edge": ("edge_id", "relation", "source_id", "polarity", "evidence"),
    }
    for kind, attributes in fields.items():
        for name in attributes:
            ET.SubElement(root, "key", {"id": kind + "_" + name, "for": kind,
                                        "attr.name": name, "attr.type": "string"})

    def add_data(element, kind, row):
        for name in fields[kind]:
            value = evidence_summary(row) if name == "evidence" else field_text(row.get(name))
            ET.SubElement(element, "data", key=kind + "_" + name).text = XML_ILLEGAL.sub("\ufffd", value)

    graph = ET.SubElement(root, "graph", id="G", edgedefault="directed")
    ids = {}
    for row, identifier in zip(nodes, graphml_ids(nodes, "node_id", "node_")):
        ids[row["node_id"]] = identifier
        add_data(ET.SubElement(graph, "node", id=identifier), "node", row)
    for row, identifier in zip(edges, graphml_ids(edges, "edge_id", "edge_")):
        element = ET.SubElement(graph, "edge", id=identifier, source=ids[row["head"]], target=ids[row["tail"]])
        add_data(element, "edge", row)
    return ET.tostring(root, encoding="unicode", xml_declaration=True) + "\n"


def dot_value(value):
    value = XML_ILLEGAL.sub("\ufffd", field_text(value))
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\n") + '"'


def source_colors(nodes):
    sources = dict.fromkeys(node["source_id"] for node in nodes if isinstance(node.get("source_id"), str))
    colors = {source: COLORS[index % len(COLORS)] for index, source in enumerate(sources)}
    colors[None] = "#dae2eb"
    return colors


def node_color(node, colors):
    value = node.get("source_id")
    return colors[value] if isinstance(value, str) else colors[None]


def dot_text(nodes, edges, colors):
    lines = ['digraph knowledge_graph {', '  graph [overlap=false];',
             '  node [shape=box, style=filled];']
    for row in nodes:
        lines.append("  {} [label={}, fillcolor={}, tooltip={}];".format(
            dot_value(row["node_id"]), dot_value(row.get("label")), dot_value(node_color(row, colors)),
            dot_value(evidence_summary(row))))
    for row in edges:
        lines.append("  {} -> {} [label={}, tooltip={}];".format(
            dot_value(row["head"]), dot_value(row["tail"]), dot_value(row.get("relation")),
            dot_value(evidence_summary(row))))
    return "\n".join([*lines, "}", ""])


def circle(nodes):
    size = min(2400, max(640, 160 + 28 * len(nodes)))
    center = size / 2
    radius = (center - 90) if len(nodes) > 1 else 0
    positions = {}
    for index, node in enumerate(nodes):
        angle = math.tau * index / len(nodes) - math.pi / 2
        positions[node["node_id"]] = (center + radius * math.cos(angle), center + radius * math.sin(angle))
    return size, positions


def edge_shapes(edges, positions):
    for edge in edges:
        start = positions[edge["head"]]
        end = positions[edge["tail"]]
        distance = math.hypot(end[0] - start[0], end[1] - start[1])
        label = edge.get("relation") or ""
        if distance == 0:
            x, y = start
            yield ((x - 8, y - 6), (x - 32, y - 46), (x + 32, y - 46), (x + 8, y - 6)), (x, y - 39), label
            continue
        dx, dy = (end[0] - start[0]) / distance, (end[1] - start[1]) / distance
        padding = min(14, distance / 3)
        a = (start[0] + dx * padding, start[1] + dy * padding)
        b = (end[0] - dx * padding, end[1] - dy * padding)
        bend = min(17, distance / 6)
        control = ((a[0] + b[0]) / 2 - dy * bend, (a[1] + b[1]) / 2 + dx * bend)
        label_at = ((a[0] + b[0]) / 4 + control[0] / 2, (a[1] + b[1]) / 4 + control[1] / 2)
        yield (a, control, b), label_at, label


def label_lines(node):
    label = " ".join(str(node.get("label") or node["node_id"]).split())
    return textwrap.wrap(label, width=24, max_lines=2, placeholder="…")


def pdf_bytes(nodes, edges, colors):
    size, positions = circle(nodes)
    content = ["0.35 0.44 0.52 RG 0.8 w"]

    def pdf_label(label):
        text = " ".join(str(label).split())
        try:
            return "F1", text.encode("cp1252").hex(), len(text) * 4.2
        except UnicodeEncodeError:
            return "F2", text.encode("utf-16-be", errors="replace").hex(), len(text) * 7

    def draw_label(x, y, label):
        font, encoded, width = label
        content.append(f"BT /{font} 7 Tf 0.12 0.20 0.28 rg {x - width / 2:.2f} {size - y:.2f} Td <{encoded}> Tj ET")

    shapes = list(edge_shapes(edges, positions))
    for points, _, _ in shapes:
        for index, (x, y) in enumerate(points):
            content.append(f"{x:.2f} {size - y:.2f} {'l' if index else 'm'}")
        content.append("S")
    for _, (x, y), label in shapes:
        draw_label(x, y - 3, pdf_label(label))

    for node in nodes:
        x, y = positions[node["node_id"]]
        labels = [pdf_label(line) for line in label_lines(node)]
        width = max((label[2] for label in labels), default=0) + 10
        height = len(labels) * 9 + 6
        color = node_color(node, colors)
        rgb = " ".join(f"{int(color[i:i + 2], 16) / 255:.3f}" for i in (1, 3, 5))
        content.append(f"{rgb} rg {x - width / 2:.2f} {size - y - height / 2:.2f} {width:.2f} {height} re B")
        for index, label in enumerate(labels):
            draw_label(x, y - height / 2 + 10 + index * 9, label)

    stream = ("\n".join(content) + "\n").encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {size} {size}] "
         "/Resources << /Font << /F1 5 0 R /F2 6 0 R >> >> /Contents 4 0 R >>").encode("ascii"),
        f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"endstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type0 /BaseFont /STSong-Light /Encoding /UniGB-UTF16-H /DescendantFonts [7 0 R] >>",
        b"<< /Type /Font /Subtype /CIDFontType0 /BaseFont /STSong-Light /DW 1000 "
        b"/CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) /Supplement 4 >> "
        b"/FontDescriptor << /Type /FontDescriptor /FontName /STSong-Light /Flags 6 "
        b"/FontBBox [-25 -254 1000 880] /ItalicAngle 0 /Ascent 880 /Descent -120 /CapHeight 700 /StemV 80 >> >>",
    ]
    pdf = bytearray(b"%PDF-1.5\n")
    offsets = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f"{number} 0 obj\n".encode("ascii") + obj + b"\nendobj\n")
    xref = len(pdf)
    count = len(objects) + 1
    pdf.extend(f"xref\n0 {count}\n0000000000 65535 f \n".encode("ascii"))
    for offset in offsets:
        pdf.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    pdf.extend(f"trailer\n<< /Size {count} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("ascii"))
    return pdf


def svg_text(nodes, edges, colors, size, positions):
    root = ET.Element("svg", xmlns=SVG_NS, width=str(size), height=str(size),
                      viewBox="0 0 {0} {0}".format(size))
    ET.SubElement(root, "rect", width="100%", height="100%", fill="#fbfcff")
    defs = ET.SubElement(root, "defs")
    marker = ET.SubElement(defs, "marker", id="arrow", markerWidth="8", markerHeight="8", refX="7",
                           refY="4", orient="auto", viewBox="0 0 8 8")
    ET.SubElement(marker, "path", d="M0 0 L8 4 L0 8 Z", fill="#5c7185")

    def draw_text(x, y, label, color, font_size):
        element = ET.SubElement(root, "text", x="{:.2f}".format(x), y="{:.2f}".format(y), fill=color,
                                **{"text-anchor": "middle", "font-family": "sans-serif", "font-size": font_size})
        element.text = XML_ILLEGAL.sub("\ufffd", label)

    shapes = list(edge_shapes(edges, positions))
    for points, _, _ in shapes:
        pairs = ["{:.2f},{:.2f}".format(x, y) for x, y in points]
        command = "M " + pairs[0] + (" Q " if len(points) == 3 else " C ") + " ".join(pairs[1:])
        ET.SubElement(root, "path", d=command, fill="none", stroke="#5c7185",
                      **{"stroke-width": "1.2", "marker-end": "url(#arrow)"})
    for _, (x, y), label in shapes:
        draw_text(x, y - 4, str(label), "#354a60", "10")
    for node in nodes:
        x, y = positions[node["node_id"]]
        element = ET.SubElement(root, "circle", cx="{:.2f}".format(x), cy="{:.2f}".format(y), r="10",
                                fill=node_color(node, colors), stroke="#354a60")
        ET.SubElement(element, "title").text = XML_ILLEGAL.sub("\ufffd", str(node.get("label") or node["node_id"]))
        for line, label in enumerate(label_lines(node)):
            draw_text(x, y + 23 + 13 * line, label, "#243548", "11")
    return ET.tostring(root, encoding="unicode", xml_declaration=True) + "\n"


def matplotlib_preview(path, nodes, edges, colors, size, positions, config):
    original = os.environ.get("MPLCONFIGDIR")
    os.environ["MPLCONFIGDIR"] = str(config)
    try:
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.figure import Figure
        from matplotlib.path import Path as PlotPath
        from matplotlib.patches import FancyArrowPatch
    except ImportError:
        return False
    finally:
        if original is None:
            os.environ.pop("MPLCONFIGDIR", None)
        else:
            os.environ["MPLCONFIGDIR"] = original

    figure = Figure(figsize=(size / 100, size / 100), dpi=100, facecolor="#fbfcff")
    FigureCanvasAgg(figure)
    axes = figure.add_axes((0, 0, 1, 1), xlim=(0, size), ylim=(size, 0))
    axes.set_axis_off()
    axes.set_aspect("equal")
    for points, (x, y), label in edge_shapes(edges, positions):
        code = PlotPath.CURVE3 if len(points) == 3 else PlotPath.CURVE4
        path_shape = PlotPath(points, [PlotPath.MOVETO] + [code] * (len(points) - 1))
        axes.add_patch(FancyArrowPatch(path=path_shape, arrowstyle="-|>", mutation_scale=8,
                                       color="#5c7185", linewidth=0.8))
        axes.text(x, y - 4, str(label).replace("$", r"\$"), ha="center", va="bottom", fontsize=7, color="#354a60")
    for node in nodes:
        x, y = positions[node["node_id"]]
        axes.scatter(x, y, s=140, color=node_color(node, colors), edgecolors="#354a60")
        label = "\n".join(label_lines(node)).replace("$", r"\$")
        axes.text(x, y + 15, label, ha="center", va="top", fontsize=8, color="#243548")
    figure.savefig(path, format="png")
    return True


def command_succeeds(executable, args):
    path = shutil.which(executable)
    if not path:
        return False
    try:
        result = subprocess.run([path, *map(str, args)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                stdin=subprocess.DEVNULL, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def valid_png(path):
    try:
        with path.open("rb") as handle:
            return handle.read(8) == b"\x89PNG\r\n\x1a\n"
    except OSError:
        return False


def render_preview(directory, nodes, edges, colors):
    size, positions = circle(nodes)
    png = directory / "graph.png"
    svg = directory / "graph.svg"
    with tempfile.TemporaryDirectory(dir=directory, prefix=".graph-preview-") as folder:
        tmp = Path(folder).resolve()
        staging = tmp / "graph.png"
        try:
            painted = matplotlib_preview(staging, nodes, edges, colors, size, positions, tmp / "mpl")
        except Exception:
            painted = False
        if painted and valid_png(staging):
            os.replace(staging, png)
            return [png]
        if command_succeeds("dot", ("-Tpng", directory / "graph.dot", "-o", staging)) and valid_png(staging):
            os.replace(staging, png)
            return [png]

        write_atomic(svg, svg_text(nodes, edges, colors, size, positions))
        if command_succeeds("rsvg-convert", ("-o", staging, svg)) and valid_png(staging):
            os.replace(staging, png)
            return [svg, png]
        profile = "-env:UserInstallation=" + (tmp / "lo-profile").as_uri()
        args = (profile, "--headless", "--convert-to", "png", "--outdir", tmp, svg.resolve())
        if command_succeeds("soffice", args) and valid_png(staging):
            os.replace(staging, png)
            return [svg, png]
    png.unlink(missing_ok=True)
    return [svg]


def export(graph, directory):
    nodes = {}
    for node in graph["nodes"]:
        identifier = node.get("node_id")
        if isinstance(identifier, str) and identifier.strip():
            nodes.setdefault(identifier, node)
    edges = [edge for edge in graph["edges"] if all(isinstance(edge.get(key), str)
             for key in ("head", "tail", "edge_id")) and edge["head"] in nodes and edge["tail"] in nodes]
    skipped = len(graph["nodes"]) + len(graph["edges"]) - len(nodes) - len(edges)
    nodes = list(nodes.values())
    colors = source_colors(nodes)
    files = {
        "graph.graphml": graphml_text(nodes, edges),
        "nodes.csv": csv_text(nodes, NODE_FIELDS),
        "edges.csv": csv_text(edges, EDGE_FIELDS),
        "graph.dot": dot_text(nodes, edges, colors),
        "graph.pdf": pdf_bytes(nodes, edges, colors),
    }
    directory.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        write_atomic(directory / name, content)
    preview = render_preview(directory, nodes, edges, colors)
    for path in (*(directory / name for name in files), *preview):
        print(path)
    if skipped:
        print("{} 条记录因 ID 无效、节点重复或边缺少端点而未导出".format(skipped))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        export(json.loads(read_text(args.graph)), args.out_dir)
    except Exception as exc:
        print("kg_export: " + " ".join(str(exc).split()), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
