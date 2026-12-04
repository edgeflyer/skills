#!/usr/bin/env python3


import argparse
import html
import json
import os
from pathlib import Path
import sys
import tempfile


def read_text(path):
    for encoding in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            value = path.read_text(encoding=encoding)
            return value[1:] if value.startswith("\ufeff") else value
        except UnicodeDecodeError:
            continue
    return path.read_text(encoding="utf-8", errors="replace")


def read_json(path):
    return json.loads(read_text(path))


def write_text(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False
    ) as output:
        temporary = output.name
        try:
            output.write(value)
            output.close()
            os.replace(temporary, path)
        finally:
            output.close()
            if os.path.exists(temporary):
                os.unlink(temporary)


def write_json(path, value):
    write_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def read_translations(path):
    data = read_json(path)
    if isinstance(data, list):
        data = {item["seg_id"]: item["target"] for item in data}
    if not isinstance(data, dict) or any(
        target is not None and not isinstance(target, str) for target in data.values()
    ):
        raise ValueError("译文必须是段 ID 到文本的映射，或包含 seg_id、target 的列表")
    return {seg_id: target or "" for seg_id, target in data.items()}


def markdown_cell(text):
    return " ".join(text.split()).replace("|", r"\|")


def main():
    parser = argparse.ArgumentParser(description="拼装段落级双语 Markdown 和对照 JSON")
    parser.add_argument("--segments", type=Path, required=True)
    parser.add_argument("--translations", type=Path, required=True)
    parser.add_argument("--glossary", type=Path)
    parser.add_argument("--out-md", type=Path, required=True)
    parser.add_argument("--out-json", type=Path, required=True)
    args = parser.parse_args()
    for path in (args.segments, args.translations, args.glossary):
        if path is not None and not path.is_file():
            parser.error("找不到输入文件 {}".format(path))
    if args.out_md.resolve() == args.out_json.resolve():
        parser.error("--out-md 和 --out-json 必须指向不同文件")

    segments = read_json(args.segments)["segments"]
    translations = read_translations(args.translations)
    glossary = read_json(args.glossary) if args.glossary is not None else None
    alignment, markdown = [], []
    translated, translatable = 0, 0
    for segment in segments:
        seg_id = segment["seg_id"]
        source = segment["text"]
        target = translations.get(seg_id, "") if segment["translate"] else ""
        status = "not_translated"
        if segment["translate"]:
            translatable += 1
            status = "translated" if target.strip() else "missing"
            translated += status == "translated"
        alignment.append({
            "seg_id": seg_id, "unit_ids": segment["unit_ids"],
            "paragraph_ids": segment.get("paragraph_ids") or [], "page": segment["page"],
            "section": segment["section"], "kind": segment["kind"], "source": source,
            "target": target if status == "translated" else None, "status": status,
        })
        if segment.get("keep_reason"):
            alignment[-1]["keep_reason"] = segment["keep_reason"]  # 例如 references：参考文献按约定保留原文
        display = target if status == "translated" else "【未译】" if status == "missing" else ""
        if segment["kind"] == "heading":
            level = segment.get("level")
            if type(level) is not int or level < 1:
                level = 1
            heading = "#" * (level + 1) + " " + " ".join(source.split())
            if display:
                heading += " / " + " ".join(display.split())
            markdown.append(heading)
        else:
            label = "**{}**".format(seg_id)
            if segment["page"] is not None:
                label += " · p.{}".format(segment["page"])
            markdown.extend(['<a id="{}"></a>\n{}'.format(html.escape(seg_id, quote=True), label),
                             "\n".join("> " + line for line in source.split("\n"))])
            if display:
                markdown.append(display)
    if glossary is not None:
        table = ["| 原文术语 | 译文术语 | 依据与例外 |", "| --- | --- | --- |"]
        for term in glossary:
            source = term["src"]
            target = source if term.get("keep_original") else term.get("tgt", "")
            basis = [str(term.get("note") or "").strip()]
            basis += ["{} 不套用：{}".format(item["seg_id"], item.get("reason", ""))
                      for item in term.get("exceptions") or [] if isinstance(item, dict) and item.get("seg_id")]
            table.append("| {} | {} | {} |".format(markdown_cell(source), markdown_cell(target),
                                                   markdown_cell("；".join(x for x in basis if x))))
        markdown.extend(["## 术语表", "\n".join(table)])
    write_json(args.out_json, alignment)
    write_text(args.out_md, "\n\n".join(markdown) + ("\n" if markdown else ""))
    rate = "{:.1%}".format(translated / translatable) if translatable else "无待译段"
    print("翻译覆盖率 {}/{}（{}） → {}、{}".format(
        translated, translatable, rate, args.out_md, args.out_json))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(" ".join((str(exc) or type(exc).__name__).split()), file=sys.stderr)
        sys.exit(1)
