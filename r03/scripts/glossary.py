#!/usr/bin/env python3


import argparse
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unicodedata


ENGLISH_WORD = re.compile(r"[A-Za-z]+(?:['’-][A-Za-z]+)*")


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


def dehyphenate(text):
    return re.sub(
        r"-[ \t]*\r?\n[ \t]*([^\W\d_])",
        lambda match: match[1] if match[1].islower() else match[0],
        text,
    )


def normalize_text(text):
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    text = dehyphenate(text).translate(str.maketrans("‘’“”‐‑‒–—−", "''\"\"------"))
    return " ".join(text.split()).casefold()


def issue(severity, code, message, **where):
    return {"severity": severity, "code": code, "message": message, "where": where}


def write_report(path, script, counts, issues, **details):
    ok = all(item["severity"] != "error" for item in issues)
    write_json(path, {"script": script, "ok": ok, "counts": counts, "issues": issues, **details})


def term_form(text):
    """术语匹配用的形式：在 normalize_text 基础上把词内连字符当空格（holdout-block、recorder‐hour 与术语表写法一致）。"""
    return re.sub(r"(?<=\w)-(?=\w)", " ", normalize_text(text))


def term_pattern(term, inflected=False):
    prefix = r"(?<![a-z0-9_])" if re.match(r"[a-z0-9_]", term) else ""
    suffix = r"(?![a-z0-9_])" if re.search(r"[a-z0-9_]$", term) else ""
    endings = r"(?:s|es)?" if inflected and re.search(r"[a-z]$", term) else ""
    return re.compile(prefix + re.escape(term) + endings + suffix)


def term_exceptions(row):
    """术语表条目里的 exceptions：[{"seg_id": "P022", "reason": "此处 reach 是动词'达到'"}]，理由不能为空。"""
    result = {}
    for item in row.get("exceptions") or []:
        if isinstance(item, dict) and item.get("seg_id") and str(item.get("reason") or "").strip():
            result[str(item["seg_id"])] = " ".join(str(item["reason"]).split())
    return result


def check_glossary(segments, translations, glossary):
    entries = {}
    conflicts = set()
    exceptions = {}
    issues = []
    for row in glossary:
        source = row["src"]
        key = term_form(source)
        target = row.get("tgt") or ""
        keep_original = row.get("keep_original", False)
        expected = source if keep_original else target
        signature = (normalize_text(target), normalize_text(expected))
        if key in entries and entries[key][2] != signature and key not in conflicts:
            conflicts.add(key)
            issues.append(issue("error", "GLOSSARY_CONFLICT",
                                "术语 {} 有不同的译法".format(source), term=source))
        entries.setdefault(key, (source, expected, signature, keep_original))
        exceptions.setdefault(key, {}).update(term_exceptions(row))

    rules = []
    for key, (source, expected, signature, keep_original) in entries.items():
        if key and key not in conflicts:
            target = signature[1]
            rules.append((key, source, expected, term_pattern(key, inflected=True),
                          target, term_pattern(term_form(target)) if keep_original else None))
    occurrences = applied = excepted = 0
    for segment in segments:
        if not segment["translate"]:
            continue
        seg_id = segment["seg_id"]
        source_text = term_form(segment["text"])
        target_text = normalize_text(translations.get(seg_id, ""))
        for key, source, expected, pattern, target, kept in rules:
            if not pattern.search(source_text):
                continue
            occurrences += 1
            if target and (kept.search(term_form(target_text)) if kept else target in target_text):
                applied += 1
            elif seg_id in exceptions.get(key, {}):
                excepted += 1
                issues.append(issue("info", "TERM_EXCEPTION", "术语 {} 在本段不套用 {}：{}".format(
                    source, expected, exceptions[key][seg_id]), seg_id=seg_id))
            else:
                issues.append(issue("error", "TERM_NOT_APPLIED",
                                    "术语 {} 应译为 {}".format(source, expected), seg_id=seg_id))
    return {"terms": len(entries), "occurrences": occurrences, "applied": applied,
            "exceptions": excepted}, issues


STOP_WORDS = set("""
    a an and are as at be been being both but by can could did do does each either
    for from had has have here how i if in into is it its may me might must my
    neither no nor not of on only or our out over per same shall she should so some
    such than that the their them then there these they this those through to too
    under until up upon us use used using very via was we were what when where
    which while who will with within without would you your all also across any
    after before about between during et al see shown show provide provides however
""".split())
ABBREVIATION = re.compile(r"(?<![A-Za-z0-9_])([A-Z][A-Z0-9]{1,11})(?![A-Za-z0-9_])")
DEFINITION = re.compile(r"\(([A-Z][A-Z0-9]{1,11})\)")


def singular(word):
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith(("sses", "ches", "shes", "xes", "zes", "biases", "aliases", "statuses", "buses")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is", "ics")):
        return word[:-1]
    return word


def acronym_start(words, abbr):
    # Read backwards through the possible expansion. The first abbreviation
    # letter must match the first letter of a word.
    letters = [letter.lower() for letter in abbr if letter.isalpha()]
    remaining = len(letters)
    if remaining < 2:
        return None
    for word_index in range(len(words) - 1, -1, -1):
        word = words[word_index]
        for char_index in range(len(word) - 1, -1, -1):
            if word[char_index] != letters[remaining - 1]:
                continue
            if remaining == 1:
                if char_index == 0 and word not in STOP_WORDS:
                    return word_index
            else:
                remaining -= 1
    return None


def extract_terms(segments, top):
    candidates, definitions, runs = {}, {}, []

    def note(source, index, position, seg_id, abbr=None):
        if source not in candidates:
            candidates[source] = {"src": source, "abbr": None, "count": 0, "first_seg": seg_id,
                                  "first": (index, position)}
        record = candidates[source]
        record["count"] += 1
        if (index, position) < record["first"]:
            record["first_seg"] = seg_id
            record["first"] = (index, position)
        if abbr is not None and record["abbr"] is None:
            record["abbr"] = abbr

    for index, segment in enumerate(segments):
        if not segment["translate"]:
            continue
        text = unicodedata.normalize("NFKC", segment["text"])
        seg_id = segment["seg_id"]
        for match in ABBREVIATION.finditer(text):
            token = match[1]
            note(token, index, match.start(), seg_id, token)

        words = []
        previous_end = 0
        segment_runs = []
        for match in ENGLISH_WORD.finditer(text):
            if text[previous_end:match.start()].strip() and words:
                segment_runs.append(words)
                words = []
            words.append(match)
            previous_end = match.end()
        if words:
            segment_runs.append(words)

        # Match definitions in the run immediately before the opening parenthesis.
        runs_by_end = {run[-1].end(): run for run in segment_runs}
        for match in DEFINITION.finditer(text):
            abbr = match[1]
            end = match.start()
            while end and text[end - 1].isspace():
                end -= 1
            window = runs_by_end.get(end, [])[-min(2 * len(abbr), len(abbr) + 5):]
            start = acronym_start([word[0].lower() for word in window], abbr)
            if start is not None:
                phrase = tuple(singular(word[0].lower()) for word in window[start:])
                definitions.setdefault(phrase, abbr)
        for run in segment_runs:
            runs.append((index, seg_id, [(word.start(), word[0].lower()) for word in run]))

    definition_lengths = {}
    for phrase in definitions:
        definition_lengths.setdefault(phrase[0], set()).add(len(phrase))
    for index, seg_id, run in runs:
        base = [singular(word) for _, word in run]
        for start, (pos, word) in enumerate(run):
            if word in STOP_WORDS:
                continue
            for length in range(2, min(5, len(run) - start + 1)):
                if run[start + length - 1][1] in STOP_WORDS:
                    break
                phrase = tuple(base[start:start + length])
                note(" ".join(phrase), index, pos, seg_id, definitions.get(phrase))
            for length in definition_lengths.get(base[start], ()):
                phrase = tuple(base[start:start + length])
                if (len(phrase) == length and phrase in definitions
                        and (length not in range(2, 5)
                             or any(token in STOP_WORDS for _, token in run[start:start + length]))):
                    note(" ".join(phrase), index, pos, seg_id, definitions[phrase])

    defined = {" ".join(phrase) for phrase in definitions}
    terms = [record for record in candidates.values()
             if record["count"] >= 2 or record["src"] in defined]
    terms.sort(key=lambda record: (-record["count"], record["first"], record["src"]))
    return [{key: value for key, value in record.items() if key != "first"}
            for record in terms[:top]]


def main():
    work = Path(os.getenv("CASE_WORK_DIR", "/app/work"))
    parser = argparse.ArgumentParser(description="提取候选术语或检查术语译法")
    subs = parser.add_subparsers(dest="action", required=True)
    extract = subs.add_parser("extract", help="提取候选术语")
    extract.add_argument("--segments", type=Path, required=True)
    extract.add_argument("--out", type=Path, default=work / "terms.json")
    extract.add_argument("--top", type=int, default=60)
    check = subs.add_parser("check", help="核对译文与术语表")
    check.add_argument("--segments", type=Path, required=True)
    check.add_argument("--translations", type=Path, required=True)
    check.add_argument("--glossary", type=Path, required=True)
    check.add_argument("--report", type=Path, default=work / "checks/glossary.json")
    args = parser.parse_args()
    paths = [args.segments]
    if args.action == "check":
        paths.extend((args.translations, args.glossary))
    elif args.top < 0:
        parser.error("--top 必须是非负整数")
    for path in paths:
        if not path.is_file():
            parser.error("找不到输入文件 {}".format(path))
    segments = read_json(args.segments)["segments"]
    if args.action == "extract":
        terms = extract_terms(segments, args.top)
        write_json(args.out, terms)
        print("{} 条候选术语 → {}".format(len(terms), args.out))
    else:
        counts, issues = check_glossary(
            segments, read_translations(args.translations), read_json(args.glossary))
        write_report(args.report, "glossary", counts, issues)
        print("术语命中 {}/{}，{} 条问题 → {}".format(
            counts["applied"], counts["occurrences"], len(issues), args.report))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(" ".join((str(exc) or type(exc).__name__).split()), file=sys.stderr)
        sys.exit(1)
