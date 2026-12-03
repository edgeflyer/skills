"""Index the corpus by organizer-assigned paragraph IDs."""

import argparse
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unicodedata
import xml.etree.ElementTree as ET


SOURCE_IDS = ("source_id", "id", "key", "role")
SOURCE_REFS = ("source_id", "source", "doc", "paper", "document", "paper_id", "doc_id",
               "document_id", "article_id", "source_key", "role")
TEXT_KEYS = ("text", "content", "paragraph", "body", "value")
PARAGRAPH_IDS = ("paragraph_id", "id", "pid", "para_id", "xml_id", "anchor")
METADATA_KEYS = {
    "doi": ("doi", "DOI"),
    "title": ("title", "article_title", "article-title"),
    "authors": ("authors", "author"),
    "license": ("license", "licence", "license_url"),
    "sha256_expected": ("sha256", "sha256_expected", "source_sha256", "hash"),
}
FILE_KEYS = ("file", "files", "filename", "file_name", "path", "material", "material_file",
             "source_file", "publisher_file", "publisher_xml", "json", "xml", "json_file", "xml_file",
             "jats", "jats_file", "file_path", "material_json")
TRANSLATION = str.maketrans("‘’“”‐‑‒–—−", "''\"\"------")
SUFFIX_FORMATS = {".json": "json", ".xml": "xml", ".nxml": "xml", ".jats": "xml"}
NOT_STRUCTURED = {".pdf", ".md", ".markdown", ".docx", ".doc", ".png", ".jpg", ".jpeg", ".gif",
                  ".tif", ".tiff", ".svg", ".zip", ".gz", ".tar", ".csv", ".tsv", ".bib", ".ris",
                  ".tex", ".py", ".sh"}


def file_format(path):
    """JSON or XML, judged by content; .json/.xml suffixes are trusted (renamed copies such as *.txt are sniffed)."""
    suffix = path.suffix.lower()
    if suffix in SUFFIX_FORMATS:
        return SUFFIX_FORMATS[suffix]
    if suffix in NOT_STRUCTURED:
        return None
    try:
        with path.open("rb") as handle:
            head = handle.read(4096)
    except OSError:
        return None
    head = head.decode("utf-8", errors="ignore").lstrip("﻿ \t\r\n")
    if head.startswith("<?xml") or re.match(r"<(?:!DOCTYPE\s+)?[A-Za-z][\w:.-]*[\s>/]", head):
        return "xml"
    if head[:1] in ("{", "["):
        return "json"
    return None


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


def normalize(text):
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    text = re.sub(r"-\r?\n([^\W\d_])",
                  lambda match: match[1] if match[1].islower() else match[0], text)
    return " ".join(text.translate(TRANSLATION).split()).casefold()


def issue(issues, severity, code, message, where):
    issues.append({"severity": severity, "code": code, "message": message, "where": where})


def report_check(name, path, counts, issues):
    ok = not any(item["severity"] == "error" for item in issues)
    write_json(path, {"script": name, "ok": ok, "counts": counts, "issues": issues})
    print("{} [{}] {}".format(name, "OK" if ok else "ERROR",
                             " ".join("{}={}".format(key, value) for key, value in counts.items())))
    print("报告 {}".format(path))
    for item in sorted(issues, key=lambda item: ("error", "warn", "info").index(item["severity"]))[:3]:
        print("{} {}".format(item["code"], " ".join(item["message"].split())[:180]))


def first_text(row, keys, *, allow_blank=False):
    for key in keys:
        value = row.get(key)
        if isinstance(value, str) and (allow_blank or value.strip()):
            return value
    return None


def objects(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from objects(child)
    elif isinstance(value, list):
        for child in value:
            yield from objects(child)


def manifest_entries(manifest):
    identifying_keys = set(FILE_KEYS)
    for group in METADATA_KEYS.values():
        identifying_keys.update(group)

    def candidates(value, key=""):
        if isinstance(value, list):
            if value and all(isinstance(row, dict) for row in value):
                strengths = [len(identifying_keys.intersection(row)) for row in value]
                if min(strengths) >= 1:
                    named = key in ("sources", "papers", "articles", "documents", "materials")
                    yield (named, sum(strengths) / len(value), len(value)), value
            for child in value:
                yield from candidates(child)
        elif isinstance(value, dict):
            for name, child in value.items():
                yield from candidates(child, name.casefold())

    found = max(candidates(manifest), default=None, key=lambda item: item[0])
    if not found:
        raise ValueError("corpus-manifest.json 未找到来源对象数组")
    return found[1]


def fill_metadata(source, row, keys=None):
    for key in keys or METADATA_KEYS:
        aliases = METADATA_KEYS[key]
        value = next((row[name] for name in aliases if row.get(name)), None)
        if source.get(key) is None and value is not None:
            source[key] = value


def source_reference(row, refs, inherited, keys):
    for key in keys:
        if key not in row:
            continue
        value = row[key]
        if isinstance(value, dict):
            value = first_text(value, (*SOURCE_IDS, "doi", "title"))
        if isinstance(value, str) and value.strip():
            return refs.get(source_key(value)), value
    return inherited


def source_key(value):
    value = value.strip().casefold()
    return re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", value)


def source_aliases(entries, sources):
    choices = defaultdict(set)
    for index, (entry, source) in enumerate(zip(entries, sources)):
        conventional = (("primary", "secondary")[index],) if index < 2 else ()
        candidates = [source["source_id"], "S{}".format(index + 1), *conventional]
        candidates.extend(entry.get(key) for key in (*SOURCE_IDS, "doi", "DOI", "title"))
        candidates.extend(source.get(key) for key in ("doi", "title"))
        for value in candidates:
            if isinstance(value, str) and value.strip():
                choices[source_key(value)].add(source["source_id"])
    aliases = {alias: next(iter(ids)) for alias, ids in choices.items() if len(ids) == 1}
    aliases.update((source_key(source["source_id"]), source["source_id"]) for source in sources)
    return aliases


def file_names(value):
    if isinstance(value, str):
        if value.strip() and len(value) <= 255 and "\n" not in value:
            yield value.strip()
    elif isinstance(value, list):
        for item in value:
            yield from file_names(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from file_names(key)
            yield from file_names(item)


def associate_files(root, entries, sources):
    manifest = root / "corpus-manifest.json"
    aggregate = root / "material.json"
    every = {path: file_format(path) for path in sorted(root.rglob("*"))
             if path.is_file() and path not in (manifest, aggregate)}
    formats = {path: kind for path, kind in every.items() if kind}
    files = [path for path, kind in formats.items() if kind]
    relative = {path.relative_to(root).as_posix(): path for path in files}
    relative_all = {path.relative_to(root).as_posix(): path for path in every}
    basenames = defaultdict(list)
    basenames_all = defaultdict(list)
    for path in files:
        basenames[path.name].append(path)
    for path in every:
        basenames_all[path.name].append(path)
    assigned = {}
    for entry, source in zip(entries, sources):
        identifier = source["source_id"]
        for key in FILE_KEYS:
            for name in file_names(entry.get(key)):
                candidate = Path(name)
                found = relative.get(candidate.as_posix())
                if found is None and len(basenames[candidate.name]) == 1:
                    found = basenames[candidate.name][0]
                if found is not None:
                    if found in assigned and assigned[found] != identifier:
                        raise ValueError("同一材料文件被分配给两篇来源：{}".format(found))
                    assigned[found] = identifier
    # manifest 点名的 PDF/文本等非结构化文件：不参与段落解析，但归属本篇（供哈希核对与补建索引）
    for entry, source in zip(entries, sources):
        identifier = source["source_id"]
        for key in FILE_KEYS:
            for name in file_names(entry.get(key)):
                candidate = Path(name)
                found = relative_all.get(candidate.as_posix())
                if found is None and len(basenames_all[candidate.name]) == 1:
                    found = basenames_all[candidate.name][0]
                if found is not None and formats.get(found) is None:
                    assigned.setdefault(found, identifier)
    for path in files:
        for index, role in enumerate(("primary", "secondary")):
            if index < len(sources) and role in path.name.casefold():
                assigned.setdefault(path, sources[index]["source_id"])
                break
    return assigned, {path: formats.get(path) for path in assigned}


def json_paragraphs(value, section=None, refs=None, inherited=(None, None), in_array=False, *, root=False):
    if isinstance(value, dict):
        heading_keys = ("section", "heading", "name") if root and refs is not None else (
            "section", "title", "heading", "name"
        )
        local_section = first_text(value, heading_keys) or section
        paragraph_id = first_text(value, PARAGRAPH_IDS) if in_array else None
        text = first_text(value, TEXT_KEYS, allow_blank=True) if in_array else None
        if refs is not None:
            keys = SOURCE_REFS if root else SOURCE_REFS + ("doi", "DOI")
            if not root and text is None:
                keys += tuple(key for key in ("id", "key") if isinstance(value.get(key), str)
                              and source_key(value[key]) in refs)
            inherited = source_reference(value, refs, inherited, keys)
        if paragraph_id is not None and text is not None:
            style = (first_text(value, ("kind", "type", "tag", "paragraph_type")) or "").casefold()
            heading = value.get("is_heading") is True or style in (
                "title", "heading", "section_title", "section_heading"
            )
            yield paragraph_id, text, local_section, heading, inherited
            return
        for child in value.values():
            yield from json_paragraphs(child, local_section, refs, inherited)
    elif isinstance(value, list):
        for child in value:
            yield from json_paragraphs(child, section, refs, inherited, in_array=True)


def xml_document(file):
    """Parse a JATS file once: (paragraphs, DOI from article-meta)."""
    def tag(element):
        return element.tag.rsplit("}", 1)[-1]

    root = ET.parse(file).getroot()
    doi = next(("".join(element.itertext()).strip() for element in root.iter()
                if tag(element) == "article-id" and (element.get("pub-id-type") or "").casefold() == "doi"), None)
    return list(xml_paragraphs(root)), doi or None


def xml_paragraphs(root):
    def tag(element):
        return element.tag.rsplit("}", 1)[-1]

    def visit(element, section):
        name = tag(element)
        if name in ("sec", "abstract", "app"):
            heading = next((child for child in element if tag(child) == "title"), None)
            if heading is not None:
                section = "".join(heading.itertext()).strip() or section
        paragraph_id = element.get("id") or element.get("{http://www.w3.org/XML/1998/namespace}id")
        if name == "p" and paragraph_id:
            yield paragraph_id, "".join(element.itertext()), section
        for child in element:
            yield from visit(child, section)

    yield from visit(root, None)


def same_text(first, second):
    """Equal after normalization; whitespace-insensitive so linearized sub/superscripts still compare."""
    first, second = normalize(first), normalize(second)
    return first == second or "".join(first.split()) == "".join(second.split())


def own_doi(content):
    for block in metadata_blocks(content):
        for name in METADATA_KEYS["doi"]:
            if isinstance(block.get(name), str) and block[name].strip():
                return block[name].strip()
    return None


def make_unit(source, paragraph, file, text, section, heading=False):
    return {"unit_id": "{}:{}".format(source, paragraph), "source_id": source,
            "source_file": str(file.resolve()), "kind": "heading" if heading else "paragraph",
            "paragraph_id": paragraph, "page": None, "bbox": None, "section": section,
            "text": text, "loc": {"type": "jats_paragraph", "value": paragraph}}


def remember_json(units, unit, counts, issues):
    paragraph = unit["paragraph_id"]
    earlier = units.setdefault(paragraph, unit)
    if earlier is not unit and normalize(earlier["text"]) != normalize(unit["text"]):
        counts["text_mismatches"] += 1
        issue(issues, "warn", "TEXT_MISMATCH", "同一段落在两个 JSON 记录中的文本不同",
              {"source_id": unit["source_id"], "paragraph_id": paragraph,
               "kept_file": earlier["source_file"], "other_file": unit["source_file"]})


def collect_xml(json_units, documents, source, counts, check):
    supplements = defaultdict(list)
    seen = set(json_units)
    xml_ids = set()
    for path, paragraphs in documents:
        pending = []
        for paragraph, text, section in paragraphs:
            counts["xml_paragraphs"] += 1
            check["paragraphs"] += 1
            xml_ids.add(paragraph)
            if paragraph in json_units:
                counts["xml_matched"] += 1
                check["same_id"] += 1
                if same_text(json_units[paragraph]["text"], text):
                    check["text_equal"] += 1
                else:
                    check["text_differ"].append(paragraph)
                supplements[paragraph].extend(pending)
                pending = []
            elif paragraph not in seen:
                seen.add(paragraph)
                check["xml_only"].append(paragraph)
                unit = make_unit(source, paragraph, path, text, section)
                pending.append(dict(unit, from_xml=True))
        supplements[None].extend(pending)
    if documents:
        check["json_only"] = [paragraph for paragraph in json_units if paragraph not in xml_ids]

    for paragraph, unit in json_units.items():
        yield from supplements.get(paragraph, ())
        yield unit
    yield from supplements.get(None, ())


def record_hash(source, file, root, issues):
    expected = source["sha256_expected"]
    actual = hashlib.sha256(file.read_bytes()).hexdigest() if file else None
    hash_ok = None
    if isinstance(expected, str) and actual:
        hash_ok = expected.strip().casefold() == actual
        if not hash_ok:
            issue(issues, "warn", "HASH_MISMATCH", "材料文件的 SHA-256 与 manifest 不符",
                  {"source_id": source["source_id"], "file": file.relative_to(root).as_posix()})
    elif expected:
        issue(issues, "warn", "HASH_UNVERIFIED", "没有可用的材料文件或预期散列值",
              {"source_id": source["source_id"]})
    source.update(sha256_actual=actual, hash_ok=hash_ok)


def build_corpus(args):
    root = args.input_dir
    manifest = json.loads(read_text(root / "corpus-manifest.json"))
    entries = manifest_entries(manifest)
    sources = []
    for index, entry in enumerate(entries, 1):
        source = dict.fromkeys(METADATA_KEYS)
        source["source_id"] = first_text(entry, SOURCE_IDS) or "S{}".format(index)
        fill_metadata(source, entry)
        sources.append(source)
    if len({source["source_id"] for source in sources}) != len(sources):
        raise ValueError("manifest 中的来源 ID 重复")
    manifest_dois = {source["source_id"]: source["doi"] for source in sources}

    counts = {"sources": len(sources), "units": 0, "by_source": {}, "xml_paragraphs": 0,
              "xml_matched": 0, "text_mismatches": 0}
    issues = []
    assigned, formats = associate_files(root, entries, sources)
    json_units = {source["source_id"]: {} for source in sources}
    source_files = defaultdict(list)
    xml_documents = defaultdict(list)
    declared_dois = defaultdict(list)

    by_id = {source["source_id"]: source for source in sources}
    for path, identifier in assigned.items():
        source_files[identifier].append(path)
        relative = path.relative_to(root).as_posix()
        if formats.get(path) is None:
            continue  # PDF/文本等非结构化文件只归属来源（哈希核对、r15_prepare 补建索引），不在本脚本解析
        try:
            if formats[path] == "xml":
                paragraphs, doi = xml_document(path)
                xml_documents[identifier].append((path, paragraphs))
                declared_dois[identifier].append((relative, doi))
                continue
            content = json.loads(read_text(path))
        except (ET.ParseError, ValueError) as exc:
            code = "XML_PARSE_FAILED" if formats[path] == "xml" else "JSON_PARSE_FAILED"
            issue(issues, "warn", code, "材料文件无法解析，已跳过：{}".format(" ".join(str(exc).split())[:120]),
                  {"source_id": identifier, "file": relative})
            continue
        source = by_id[identifier]
        declared_dois[identifier].append((relative, own_doi(content)))
        for metadata in metadata_blocks(content):
            fill_metadata(source, metadata, ("doi", "title", "authors", "license"))
        for paragraph, text, section, heading, _ in json_paragraphs(content):
            unit = make_unit(identifier, paragraph, path, text, section, heading)
            remember_json(json_units[identifier], unit, counts, issues)

    aggregate = root / "material.json"
    aggregate_audit = None
    aggregate_checks = {}
    content = None
    if aggregate.is_file():
        try:
            content = json.loads(read_text(aggregate))
        except ValueError as exc:
            issue(issues, "warn", "JSON_PARSE_FAILED", "汇总索引无法解析，已跳过，只用逐篇文件：{}".format(
                " ".join(str(exc).split())[:120]), {"file": "material.json"})
            aggregate_audit = {"file": "material.json", "parse_error": True}
    if content is not None:
        aggregate_audit = {"file": "material.json", "root_doi": None, "root_title": None,
                           "root_metadata_belongs_to": None, "paragraphs_by_source": {},
                           "paragraphs_without_source": 0}
        if isinstance(content, dict) and any(key in content for key in ("doi", "DOI", "title", "authors", "author")):
            fill_metadata(sources[0], content, ("doi", "title", "authors"))
            issue(issues, "info", "ROOT_METADATA_FIRST_SOURCE_ONLY", "汇总材料的根级元数据只归第一篇",
                  {"source_id": sources[0]["source_id"]})
            aggregate_audit.update(root_doi=own_doi(content), root_title=first_text(content, METADATA_KEYS["title"]),
                                   root_metadata_belongs_to=sources[0]["source_id"])
        refs = source_aliases(entries, sources)
        for paragraph, text, section, heading, (identifier, reference) in json_paragraphs(content, refs=refs, root=True):
            if identifier is None:
                aggregate_audit["paragraphs_without_source"] += 1
                issue(issues, "warn", "PARAGRAPH_SOURCE_UNKNOWN", "汇总段落缺少可确认的来源",
                      {"paragraph_id": paragraph, "source_reference": reference})
                continue
            if aggregate not in source_files[identifier]:
                source_files[identifier].append(aggregate)
            check = aggregate_checks.setdefault(identifier, {"paragraphs": 0, "text_equal": 0,
                                                             "text_differ": [], "only_in_index": []})
            check["paragraphs"] += 1
            earlier = json_units[identifier].get(paragraph)
            if earlier is None:
                check["only_in_index"].append(paragraph)
            elif same_text(earlier["text"], text):
                check["text_equal"] += 1
            else:
                check["text_differ"].append(paragraph)
            unit = make_unit(identifier, paragraph, aggregate, text, section, heading)
            remember_json(json_units[identifier], unit, counts, issues)
        aggregate_audit["paragraphs_by_source"] = {key: value["paragraphs"] for key, value in aggregate_checks.items()}

    units = []
    audits = []
    for source in sources:
        identifier = source["source_id"]
        files = source_files[identifier]
        named_files = [path for path in files if path != aggregate]
        material = next((path for path in named_files if formats.get(path) == "json"),
                        named_files[0] if named_files else None)
        record_hash(source, material, root, issues)
        xml_check = {"files": [path.relative_to(root).as_posix() for path, _ in xml_documents[identifier]],
                     "paragraphs": 0, "same_id": 0, "text_equal": 0, "text_differ": [], "xml_only": [], "json_only": []}
        discovered = list(collect_xml(json_units[identifier], xml_documents[identifier], identifier, counts, xml_check))
        source["files"] = [path.relative_to(root).as_posix() for path in files]
        source["paragraphs"] = len(discovered)
        counts["by_source"][identifier] = len(discovered)
        if not discovered:
            issue(issues, "warn", "SOURCE_EMPTY", "这一篇没有可用段落（文件缺失或无法解析）", {"source_id": identifier})
        if xml_check["text_differ"]:
            issue(issues, "warn", "XML_TEXT_DIFFERS", "出版方 XML 与正文 JSON 同 ID 段落文本不同",
                  {"source_id": identifier, "paragraph_ids": xml_check["text_differ"][:20]})
        for unit in discovered:
            unit["order"] = len(units)
            units.append(unit)
        audits.append(source_audit_entry(source, manifest_dois[identifier], declared_dois[identifier],
                                         material and material.relative_to(root).as_posix(),
                                         xml_check if xml_check["files"] else None,
                                         aggregate_checks.get(identifier), issues))
    counts["units"] = len(units)
    counts["hash_mismatch"] = sum(source["hash_ok"] is False for source in sources)

    if aggregate_audit and aggregate_audit.get("root_doi") and manifest_dois[sources[0]["source_id"]]:
        aggregate_audit["root_doi_matches_first_source"] = (
            source_key(aggregate_audit["root_doi"]) == source_key(manifest_dois[sources[0]["source_id"]]))
    audit = {"manifest": "corpus-manifest.json",
             "corpus_id": first_text(manifest, ("corpus_id", "id", "name")) if isinstance(manifest, dict) else None,
             "locator_rule": "证据位置用组织方段落 ID（paragraph_id）；材料不含 PDF 页码，page 一律为 null",
             "aggregate_index": aggregate_audit, "sources": audits,
             "issues": sorted({item["code"] for item in issues if item["severity"] != "info"})}

    write_atomic(args.out_units, "".join(json.dumps(unit, ensure_ascii=False, allow_nan=False) + "\n" for unit in units))
    write_json(args.out_sources, sources)
    write_json(args.out_audit, audit)
    report_check("kg_corpus", args.report, counts, issues)
    for entry in audits:
        print("来源 {}：{}".format(entry["source_id"], entry["assessment"]))
    print("原文单元 {}".format(args.out_units))
    print("来源 {}".format(args.out_sources))
    print("来源核验 {}（写进契约里的来源核验字段）".format(args.out_audit))


def source_audit_entry(source, manifest_doi, declared, material, xml_check, aggregate_check, issues):
    """One verifiable record per paper: identity, hash, publisher-XML cross-check, aggregate-index check."""
    if source["hash_ok"] is True:
        hash_status = "match"
    elif source["hash_ok"] is False:
        hash_status = "mismatch"
    else:
        hash_status = "unverified" if source.get("sha256_expected") else "not_declared"
    file_dois = {name: doi for name, doi in declared if doi}
    if not manifest_doi or not file_dois:
        identity = "not_checked"
    elif all(source_key(doi) == source_key(manifest_doi) for doi in file_dois.values()):
        identity = "consistent"
    else:
        identity = "conflict"
        issue(issues, "warn", "IDENTITY_CONFLICT", "文件内 DOI 与 manifest 不一致",
              {"source_id": source["source_id"], "manifest_doi": manifest_doi, "file_doi": file_dois})

    parts = [{"match": "{} 的 SHA-256 与 manifest 一致",
              "mismatch": "{} 的 SHA-256 与 manifest 登记值不符，不能确认是登记的那一版字节",
              "unverified": "无法核对 {} 的哈希（缺文件或预期值）",
              "not_declared": "manifest 未登记 {} 的哈希"}[hash_status].format(material or "材料文件")]
    if identity == "consistent":
        parts.append("文件内 DOI 与 manifest 一致")
    elif identity == "conflict":
        parts.append("文件内 DOI 与 manifest 不一致")
    if xml_check:
        text = "出版方 XML {}/{} 个同 ID 段落与正文文本一致".format(xml_check["text_equal"], xml_check["same_id"])
        if xml_check["text_differ"]:
            text += "，不一致：" + "、".join(xml_check["text_differ"][:8])
        if xml_check["xml_only"]:
            text += "，仅 XML 有 {} 段（已补入索引）".format(len(xml_check["xml_only"]))
        if xml_check["json_only"]:
            text += "，仅 JSON 有 {} 段".format(len(xml_check["json_only"]))
        parts.append(text)
        if hash_status == "mismatch" and xml_check["same_id"] and not xml_check["text_differ"]:
            parts.append("正文已用出版方 XML 逐段交叉核对，证据可按 paragraph_id 复核")
    if aggregate_check:
        text = "汇总索引里 {} 段归本篇".format(aggregate_check["paragraphs"])
        compared = aggregate_check["paragraphs"] - len(aggregate_check["only_in_index"])
        if compared:
            text += "，{}/{} 段与逐篇文件一致".format(aggregate_check["text_equal"], compared)
        if aggregate_check["text_differ"]:
            text += "，不一致：" + "、".join(aggregate_check["text_differ"][:8])
        if aggregate_check["only_in_index"]:
            text += "，{} 段只在汇总索引里（证据取自索引）".format(len(aggregate_check["only_in_index"]))
        parts.append(text)
    return {"source_id": source["source_id"], "doi": source.get("doi"), "title": source.get("title"),
            "authors": source.get("authors"), "license": source.get("license"),
            "files": source.get("files"), "evidence_file": material, "paragraphs": source.get("paragraphs"),
            "hash": {"file": material, "expected": source.get("sha256_expected"),
                     "actual": source.get("sha256_actual"), "status": hash_status},
            "identity": {"manifest_doi": manifest_doi, "file_doi": file_dois, "status": identity},
            "publisher_xml": xml_check, "aggregate_index": aggregate_check,
            "assessment": "；".join(parts)}


def metadata_blocks(value):
    if isinstance(value, dict):
        yield value
        for key in ("metadata", "article", "paper", "document", "front", "article-meta", "article_meta"):
            yield from metadata_blocks(value.get(key))


def main():
    work = Path(os.getenv("CASE_WORK_DIR", "/app/work"))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=Path(os.getenv("CASE_INPUT_DIR", "/input")))
    parser.add_argument("--out-units", type=Path, default=work / "units.jsonl")
    parser.add_argument("--out-sources", type=Path, default=work / "sources.json")
    parser.add_argument("--report", type=Path, default=work / "checks" / "kg_corpus.json")
    parser.add_argument("--out-audit", type=Path, default=None,
                        help="来源核验对象（身份、哈希、出版方 XML 逐段比对），默认与 --out-sources 同目录的 source_audit.json")
    args = parser.parse_args()
    if args.out_audit is None:
        args.out_audit = args.out_sources.parent / "source_audit.json"
    if len({path.resolve() for path in (args.out_units, args.out_sources, args.report, args.out_audit)}) != 4:
        parser.error("输出文件和报告的路径必须各不相同")
    try:
        build_corpus(args)
    except Exception as exc:
        print("kg_corpus: " + " ".join(str(exc).split()), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
