"""Serialize nanopublications as matching TriG and JSON-LD datasets."""

import argparse
import base64
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import quote


PREFIXES = {
    "np": "http://www.nanopub.org/nschema#",
    "prov": "http://www.w3.org/ns/prov#",
    "dct": "http://purl.org/dc/terms/",
    "pav": "http://purl.org/pav/",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "xsd": "http://www.w3.org/2001/XMLSchema#",
}
IRI_FORBIDDEN = re.compile(r'[\s\x00-\x1f<>"{}|\\^\x60]')
IRI_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
DATE_TIME = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]+)?(?:Z|[+-][0-9]{2}:[0-9]{2})?"
)


class SerializationError(ValueError):
    pass


# Trusty URI（RA 模块思路）：先用占位符生成整篇 nanopub，对排序去重后的四元组按
# "图 / 主语 / 谓语 / 宾语" 逐项序列化后取 SHA-256，base64url 去掉补位，前缀 RA，共 45 个字符；
# 再把占位符换成这个码。内容任何一处改动都会让码变化，可用 trusty_code() 复算核对。
TRUSTY_PLACEHOLDER = "~~~ARTIFACTCODE~~~"
XSD_STRING = "http://www.w3.org/2001/XMLSchema#string"


def trusty_code(graphs, placeholder=TRUSTY_PLACEHOLDER):
    def term(value):
        return value.replace(placeholder, " ") + "\n"

    quads = set()
    for graph in graphs:
        for subject, predicate, obj in graph.triples:
            if "@id" in obj:
                value = term(obj["@id"])
            else:
                text = obj["@value"].replace("\\", "\\\\").replace("\n", "\\n")
                value = "^" + obj.get("@type", XSD_STRING) + " " + text + "\n"
            quads.add((term(graph.name), term(subject), term(predicate), value))
    digest = hashlib.sha256("".join("".join(quad) for quad in sorted(quads)).encode("utf-8")).digest()
    return "RA" + base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def read_text(path):
    data = path.read_bytes()
    for encoding in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding).lstrip("\ufeff")
        except UnicodeDecodeError:
            pass
    return data.decode("utf-8", errors="replace")


def read_jsonl(path):
    text = read_text(path)
    for line_number, line in enumerate(text.split("\n"), 1):
        if line.strip():
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError("需要 JSON 对象")
            except ValueError as exc:
                raise ValueError("{} 第 {} 行：{}".format(path, line_number, exc)) from exc
            yield line_number, row


def write_atomic(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8",
                                     newline="\n", delete=False) as handle:
        temporary = handle.name
        try:
            handle.write(content)
            handle.close()
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


def write_json(path, value):
    write_atomic(path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def iri(value):
    if not isinstance(value, str) or not IRI_SCHEME.match(value) or IRI_FORBIDDEN.search(value):
        raise SerializationError("IRI 非法：{}".format(value))
    return value


def literal(value):
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def created_at(value):
    if not DATE_TIME.fullmatch(value):
        raise argparse.ArgumentTypeError("需要 ISO 8601 日期及时间")
    try:
        datetime.fromisoformat(value[:19])
        offset = value[-6:]
        if offset[0] in "+-" and (int(offset[1:3]) > 14 or int(offset[4:]) >= 60
                                   or offset[1:3] == "14" and offset[4:] != "00"):
            raise ValueError
    except ValueError:
        raise argparse.ArgumentTypeError("需要有效的 ISO 8601 日期及时间") from None
    return value


def source_iri(source):
    doi = source.get("doi")
    if doi:
        doi = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", doi.strip(), flags=re.I)
        if doi:
            return iri("https://doi.org/" + quote(doi, safe="/!$&'()*+,;=:@%"))
    sha = source.get("sha256")
    title = source.get("title")
    if not sha and title:
        sha = hashlib.sha256(title.encode("utf-8")).hexdigest()
    return iri("urn:local:doc:" + quote(sha, safe="")) if sha else None


def table_cells(item):
    """(table id, row, [columns]) of a table-cell locator, or None."""
    table = item.get("table")
    if not isinstance(table, dict):
        return None
    columns = table.get("column", table.get("columns"))
    columns = [columns] if isinstance(columns, (str, int, float)) else columns if isinstance(columns, list) else []
    return (table.get("id") or item.get("paragraph_id"), table.get("row"),
            [literal(column) for column in columns if column is not None])


def evidence_locator(item):
    source = item.get("source_id")
    if item.get("unit_id"):
        base = item["unit_id"]
    elif source and item.get("paragraph_id"):
        base = "{}:{}".format(source, item["paragraph_id"])
    elif source and item.get("page") is not None:
        base = "{}:p{}".format(source, item["page"])
    else:
        base = None
    cells = table_cells(item)
    if cells:
        table, row, columns = cells
        parts = ["{}={}".format(key, literal(value)) for key, value in (("table", table), ("row", row)) if value is not None]
        if columns:
            parts.append("column=" + ",".join(columns))
        base = "{}#{}".format(base or source or "", ";".join(parts))
    return base


def compact(value):
    for prefix, namespace in PREFIXES.items():
        if value.startswith(namespace):
            local = value[len(namespace):]
            if re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", local):
                return prefix + ":" + local
    return "<{}>".format(value)


class NamedGraph:
    def __init__(self, name):
        self.name = iri(name)
        self.triples = []

    def add(self, subject, predicate, value, *, resource=False, datatype=None):
        if value is not None:
            obj = {"@id": iri(value)} if resource else {"@value": literal(value)}
            if datatype:
                obj["@type"] = iri(datatype)
            self.triples.append((iri(subject), iri(predicate), obj))

    def trig(self):
        lines = ["<{}> {{".format(self.name)]
        for subject, predicate, obj in self.triples:
            if "@id" in obj:
                value = compact(obj["@id"])
            else:
                value = json.dumps(obj["@value"], ensure_ascii=False)
                if "@type" in obj:
                    value += "^^" + compact(obj["@type"])
            lines.append("  {} {} {} .".format(compact(subject), compact(predicate), value))
        lines.append("}")
        return "\n".join(lines)

    def substitute(self, old, new):
        graph = NamedGraph(self.name.replace(old, new))
        for subject, predicate, obj in self.triples:
            obj = {key: value.replace(old, new) if key != "@value" else value for key, value in obj.items()}
            graph.triples.append((subject.replace(old, new), predicate.replace(old, new), obj))
        return graph

    def jsonld(self):
        nodes = {}
        for subject, predicate, obj in self.triples:
            node = nodes.setdefault(subject, {"@id": subject})
            node.setdefault(predicate, []).append(obj)
        return {"@id": self.name, "@graph": list(nodes.values())}


def make_graphs(assertion, sources, relations, args, created, identifier=None):
    np, prov, dct, pav, rdf, rdfs, xsd = PREFIXES.values()
    base = args.base_uri
    vocab = base + "vocab#"
    identifier = identifier or base + quote(assertion["np_id"], safe="")
    head, facts, provenance, pubinfo = (
        NamedGraph(identifier + "#" + name)
        for name in ("Head", "assertion", "provenance", "pubinfo")
    )
    head.add(identifier, rdf + "type", np + "Nanopublication", resource=True)
    for predicate, graph in (("hasAssertion", facts), ("hasProvenance", provenance),
                             ("hasPublicationInfo", pubinfo)):
        head.add(identifier, np + predicate, graph.name, resource=True)

    subject, obj, statement = (identifier + "#" + name for name in ("subject", "object", "claim"))
    relation = assertion["predicate"]
    relation = relations.get(relation) or vocab + quote(relation, safe="")
    facts.add(subject, rdfs + "label", assertion["subject"]["label"])
    object_data = assertion["object"]
    comparison = object_data.get("comparison")
    facts.add(obj, rdfs + "label", object_data["label"])
    facts.add(obj, vocab + "value", object_data.get("value"))
    if object_data.get("value") is not None or isinstance(comparison, dict):
        facts.add(obj, vocab + "unit", object_data.get("unit"))
    if isinstance(comparison, dict):
        comparison_node = identifier + "#comparison"
        facts.add(obj, vocab + "comparison", comparison_node, resource=True)
        for key in ("statistic", "interval", "test"):
            facts.add(comparison_node, vocab + key, comparison.get(key))
        for position, group in enumerate(comparison.get("groups") or [], 1):
            group_node = identifier + "#comparison-group-" + str(position)
            facts.add(comparison_node, vocab + "group", group_node, resource=True)
            facts.add(group_node, rdfs + "label", group.get("label"))
            facts.add(group_node, vocab + "value", group.get("value"))
    if assertion["polarity"] == "positive":
        facts.add(subject, relation, obj, resource=True)
    for predicate, value in (("type", rdf + "Statement"), ("subject", subject),
                             ("predicate", relation), ("object", obj)):
        facts.add(statement, rdf + predicate, value, resource=True)
    facts.add(statement, rdfs + "comment", assertion["claim_text"])
    for key in ("polarity", "modality"):
        facts.add(statement, vocab + key, assertion.get(key))
    for key, value in assertion.get("conditions", {}).items():
        if value is not None:
            facts.add(statement, vocab + "condition", "{}: {}".format(key, literal(value)))

    referenced = {}
    unresolved = 0
    for position, item in enumerate(assertion.get("evidence", []), 1):
        node = identifier + "#evidence-" + str(position)
        evidence_source = sources.get(item.get("source_id"), {})
        document = source_iri(evidence_source)
        if document:
            referenced.setdefault(document, evidence_source)
        else:
            unresolved += 1
        provenance.add(node, rdf + "type", prov + "Entity", resource=True)
        provenance.add(node, prov + "value", item.get("quote"))
        provenance.add(node, prov + "wasDerivedFrom", document, resource=True)
        provenance.add(node, vocab + "locator", evidence_locator(item))
        cells = table_cells(item)
        if cells:
            provenance.add(node, vocab + "table", cells[0])
            provenance.add(node, vocab + "tableRow", cells[1])
            for column in cells[2]:
                provenance.add(node, vocab + "tableColumn", column)
        provenance.add(node, vocab + "evidenceType", item.get("evidence_type"))
        provenance.add(facts.name, prov + "wasDerivedFrom", node, resource=True)
    for key, predicate in (("attribution", "attribution"), ("confidence", "confidence"),
                           ("confidence_basis", "confidenceBasis")):
        provenance.add(facts.name, vocab + predicate, assertion.get(key))

    pubinfo.add(identifier, dct + "created", created, datatype=xsd + "dateTime")
    if getattr(args, "trusty", False):
        pubinfo.add(identifier, dct + "identifier", assertion.get("np_id"))
    pubinfo.add(identifier, dct + "creator", args.creator)
    pubinfo.add(identifier, pav + "version", "1")
    for document, metadata in referenced.items():
        pubinfo.add(identifier, dct + "source", document, resource=True)
        pubinfo.add(document, dct + "title", metadata.get("title"))
        for author in metadata.get("authors") or []:
            pubinfo.add(document, dct + "creator", author)
        pubinfo.add(document, dct + "date", metadata.get("year"))
        pubinfo.add(document, pav + "version", metadata.get("version"))
    return (head, facts, provenance, pubinfo), unresolved


def verify_trig(trig):
    """Check the subset of TriG emitted here, keeping literals opaque."""
    resource = r"(?:<[^<>]+>|(?:{})\:[A-Za-z_][A-Za-z_0-9]*)".format("|".join(PREFIXES))
    literal_pattern = r'"(?:[^"\\\r\n]|\\(?:[\\/"bfnrt]|u[0-9a-fA-F]{4}))*"'
    triple = re.compile(r"  {0} {0} (?:{0}|{1}(?:\^\^{0})?) \.".format(resource, literal_pattern))
    tokens = re.compile(r'{}|<([^<>]+)>'.format(literal_pattern))
    inside = False
    for line in trig.split("\n"):
        if not line:
            continue
        if inside:
            if line == "}":
                inside = False
                continue
            if not triple.fullmatch(line):
                raise SerializationError("图内语句格式错误：{}".format(line[:120]))
        elif line.startswith("@prefix ") and line.endswith(" ."):
            pass
        elif re.fullmatch(r"<[^<>]+> \{", line):
            inside = True
        else:
            raise SerializationError("命名图格式错误：{}".format(line[:120]))
        for token in tokens.finditer(line):
            if token[1] is not None:
                iri(token[1])
    if inside:
        raise SerializationError("命名图花括号不配对")


def verify(trig, jsonld):
    verify_trig(trig)
    try:
        import rdflib
        from rdflib.plugin import PluginException
    except ImportError:
        return
    try:
        rdf_trig = rdflib.Dataset()
        rdf_trig.parse(data=trig, format="trig")
        rdf_jsonld = rdflib.Dataset()
        rdf_jsonld.parse(data=json.dumps(jsonld, ensure_ascii=False), format="json-ld")
        if set(rdf_trig.quads()) != set(rdf_jsonld.quads()):
            raise SerializationError("TriG 和 JSON-LD 解析所得四元组不一致")
    except (ImportError, PluginException):
        return
    except Exception as exc:
        raise SerializationError(str(exc)) from exc


def export(args):
    iri(args.base_uri)
    rows = json.loads(read_text(args.source))
    sources = {row["source_id"]: row for row in rows if row.get("source_id")} if isinstance(rows, list) else {
        rows["source_id"]: rows
    }
    relations = {}
    if args.vocab:
        relations = {entry["name"]: entry.get("uri") for entry in json.loads(read_text(args.vocab))}
    invalid_ids = set()
    invalid_lines = set()
    if args.only_valid:
        for item in json.loads(read_text(args.check_report))["issues"]:
            if item["severity"] == "error":
                where = item["where"]
                if item.get("code") == "DUPLICATE_NP_ID" and where.get("line") is not None:
                    # 只跳过后出现的那条，先出现的同名断言照常按自己的问题判断
                    invalid_lines.add(where["line"])
                elif isinstance(where.get("np_id"), str) and where["np_id"].strip():
                    invalid_ids.add(where["np_id"])
                elif where.get("line") is not None:
                    invalid_lines.add(where["line"])

    created = args.created or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    graphs = []
    skipped = []
    unresolved = 0
    exported = 0
    exported_ids = set()
    id_map = {}
    for line, assertion in read_jsonl(args.assertions):
        identifier = assertion.get("np_id")
        if line in invalid_lines or isinstance(identifier, str) and identifier in invalid_ids:
            skipped.append(identifier or "第 {} 行".format(line))
            continue
        if isinstance(identifier, str) and identifier in exported_ids:
            # 同名 np_id 会生成同名命名图，解析时两条断言会合并成一张图
            skipped.append("{}（第 {} 行，np_id 重复）".format(identifier, line))
            continue
        if isinstance(identifier, str):
            exported_ids.add(identifier)
        if args.trusty:
            group, missing = make_graphs(assertion, sources, relations, args, created,
                                         identifier=args.base_uri + TRUSTY_PLACEHOLDER)
            code = trusty_code(group)
            group = [graph.substitute(TRUSTY_PLACEHOLDER, code) for graph in group]
            if trusty_code([graph.substitute(code, TRUSTY_PLACEHOLDER) for graph in group]) != code:
                raise SerializationError("Trusty URI 复算不一致：{}".format(identifier))
            id_map[str(identifier)] = args.base_uri + code
        else:
            group, missing = make_graphs(assertion, sources, relations, args, created)
            id_map[str(identifier)] = args.base_uri + quote(str(identifier), safe="")
        graphs.extend(group)
        unresolved += missing
        exported += 1

    prefix_lines = ["@prefix {}: <{}> .".format(key, value) for key, value in PREFIXES.items()]
    trig = "\n".join(prefix_lines) + "\n\n" + "\n\n".join(graph.trig() for graph in graphs) + "\n"
    jsonld = {"@context": PREFIXES, "@graph": [graph.jsonld() for graph in graphs]}
    verify(trig, jsonld)
    write_atomic(args.out_trig, trig)
    write_json(args.out_jsonld, jsonld)
    if args.id_map:
        write_json(args.id_map, {"base_uri": args.base_uri, "trusty": bool(args.trusty), "created": created,
                                 "exported": exported, "skipped": [str(item) for item in skipped], "ids": id_map})
    print("导出 {} 条，跳过 {} 条{}".format(exported, len(skipped), "（Trusty URI，RA 码已复算核对）" if args.trusty else ""))
    if skipped:
        print("跳过 {}".format(", ".join(" ".join(str(item).split()) for item in skipped)))
    if unresolved:
        print("{} 条证据缺少可用的来源 IRI".format(unresolved))
    print(args.out_trig)
    print(args.out_jsonld)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assertions", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--vocab", type=Path, help="可选关系词表，用于指定谓词 IRI")
    parser.add_argument("--base-uri", default="http://example.org/np/")
    parser.add_argument("--created", type=created_at)
    parser.add_argument("--creator")
    parser.add_argument("--out-trig", type=Path, required=True)
    parser.add_argument("--out-jsonld", type=Path, required=True)
    parser.add_argument("--only-valid", action="store_true")
    parser.add_argument("--check-report", type=Path)
    parser.add_argument("--trusty", action="store_true",
                        help="用内容哈希（RA 码）作 nanopub IRI：<base-uri>RA…；np_id 写进 pubinfo 的 dct:identifier")
    parser.add_argument("--id-map", type=Path, help="写出 np_id → nanopub IRI 的对照表（JSON）")
    args = parser.parse_args()
    if args.only_valid and args.check_report is None:
        parser.error("--only-valid 需要 --check-report")
    if args.out_trig.resolve() == args.out_jsonld.resolve():
        parser.error("两个输出文件路径必须不同")
    try:
        export(args)
    except SerializationError as exc:
        print("np_export 自检失败：" + " ".join(str(exc).split()))
        return 1
    except Exception as exc:
        print("np_export: " + " ".join(str(exc).split()), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
