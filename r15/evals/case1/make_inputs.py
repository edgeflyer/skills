"""Regenerate the corpus index, manifest and JATS attachment from the two article files."""

import hashlib
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_publisher_xml(path, article):
    root = ET.Element("article", {"article-type": "research-article", "dtd-version": "1.3", "xml:lang": "en"})
    front = ET.SubElement(root, "front")
    journal = ET.SubElement(front, "journal-meta")
    ET.SubElement(journal, "journal-id", {"journal-id-type": "publisher-id"}).text = "rhyd"
    journal_title = ET.SubElement(journal, "journal-title-group")
    ET.SubElement(journal_title, "journal-title").text = "Records in Hydrological Monitoring"
    meta = ET.SubElement(front, "article-meta")
    ET.SubElement(meta, "article-id", {"pub-id-type": "doi"}).text = article["doi"]
    title_group = ET.SubElement(meta, "title-group")
    ET.SubElement(title_group, "article-title").text = article["title"]
    contributors = ET.SubElement(meta, "contrib-group")
    for author in article["authors"]:
        contributor = ET.SubElement(contributors, "contrib", {"contrib-type": "author"})
        given_names, surname = author.rsplit(" ", 1)
        name = ET.SubElement(contributor, "name")
        ET.SubElement(name, "surname").text = surname
        ET.SubElement(name, "given-names").text = given_names
    date = ET.SubElement(meta, "pub-date", {"date-type": "pub", "publication-format": "electronic"})
    ET.SubElement(date, "year").text = str(article["year"])
    permissions = ET.SubElement(meta, "permissions")
    license_element = ET.SubElement(permissions, "license", {"license-type": "open-access"})
    ET.SubElement(license_element, "license-p").text = article["license"]
    sections = {"Abstract": ET.SubElement(meta, "abstract")}
    body = ET.SubElement(root, "body")
    for row in article["body"]:
        title = row["section"]
        if title not in sections:
            section = ET.SubElement(body, "sec", {"id": row["paragraph_id"].split("-")[0]})
            ET.SubElement(section, "title").text = title
            sections[title] = section
        ET.SubElement(sections[title], "p", {"id": row["paragraph_id"]}).text = row["content"]

    ET.indent(root, space="  ")
    # Add mixed inline content after indenting so the formula retains its text.
    metric_paragraph = root.find(".//p[@id='sec2-p3']")
    leading_text, *subscripts_and_tails = re.split(r"T(pred|obs)", metric_paragraph.text)
    metric_paragraph.text = leading_text
    for subscript, tail in zip(subscripts_and_tails[::2], subscripts_and_tails[1::2]):
        ET.SubElement(metric_paragraph, "italic").text = "T"
        sub = ET.SubElement(metric_paragraph, "sub")
        sub.text = subscript
        sub.tail = tail
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def main():
    input_dir = Path(__file__).resolve().parent / "input"
    primary_path = input_dir / "primary-material.json"
    secondary_path = input_dir / "secondary-material.json"
    primary_bytes = primary_path.read_bytes()
    primary = json.loads(primary_bytes)
    secondary_document = json.loads(secondary_path.read_bytes())
    secondary = secondary_document["article"]

    root_metadata = ("doi", "title", "authors")
    index = {key: primary[key] for key in root_metadata}
    index["paragraphs"] = [
        {"source_id": primary["source_id"], "paragraph_id": paragraph["id"],
         "section": section["title"], "text": paragraph["text"]}
        for section in primary["sections"]
        for paragraph in section["paragraphs"]
    ] + [
        {"source_id": secondary["source_id"], "paragraph_id": row["paragraph_id"],
         "section": row["section"], "text": row["content"]}
        for row in secondary["body"]
    ]
    write_json(input_dir / "material.json", index)

    fields = ("source_id", *root_metadata, "year", "version", "license")
    primary_entry = {key: primary[key] for key in fields}
    primary_entry.update(file=primary_path.name, sha256=hashlib.sha256(primary_bytes).hexdigest())
    secondary_entry = {key: secondary[key] for key in fields}
    # Use the checksum of a compact export to simulate a stale manifest entry.
    compact_export = json.dumps(secondary_document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    secondary_entry.update(file=secondary_path.name, publisher_xml="secondary-publisher.xml",
                           sha256=hashlib.sha256(compact_export.encode("utf-8")).hexdigest())
    write_json(input_dir / "corpus-manifest.json",
               {"corpus_id": "stream-temperature-reconstruction-case1", "sources": [primary_entry, secondary_entry]})
    write_publisher_xml(input_dir / secondary_entry["publisher_xml"], secondary)


if __name__ == "__main__":
    main()
