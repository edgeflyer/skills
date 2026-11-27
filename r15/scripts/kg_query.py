"""Run local queries over a knowledge graph and collect their source evidence."""

import argparse
from collections import defaultdict, deque
import json
import os
from pathlib import Path
import sys
import tempfile


OPERATIONS = ("match", "neighbors", "path", "shared_concepts")
FILTERS = ("node_id", "label_contains", "type", "scope", "source_id")
MISSING = object()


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


def matches(node, spec):
    for key, value in spec.items():
        if key == "label_contains":
            if not isinstance(value, str):
                raise ValueError("label_contains 必须是字符串")
            labels = [node.get("label")] + (node.get("aliases") or [])
            if not any(isinstance(label, str) and value.casefold() in label.casefold() for label in labels):
                return False
        elif node.get(key) != value:
            return False
    return True


def matching_nodes(nodes, spec):
    if not isinstance(spec, dict) or set(spec).difference(FILTERS):
        raise ValueError("无效的节点过滤器：{}".format(spec))
    return [key for key, node in nodes.items() if matches(node, spec)]


def parse_relations(value):
    if value is None:
        return None
    if isinstance(value, str):
        return {value}
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return set(value)
    raise ValueError("关系过滤器必须是字符串或字符串数组")


def nonnegative_depth(value, key):
    if type(value) is not int or value < 0:
        raise ValueError("{} 必须是非负整数".format(key))
    return value


def dotted_value(value, path):
    for part in path.split("."):
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and part.isascii() and part.isdecimal() and int(part) < len(value):
            value = value[int(part)]
        else:
            return MISSING
    return value


def matches_edge(edge, filters):
    for path, expected in filters.items():
        actual = dotted_value(edge, path)
        if actual != expected or isinstance(actual, bool) != isinstance(expected, bool):
            return False
    return True


def group_results(results, path):
    groups = {}
    for item in results:
        value = dotted_value(item, path)
        if value is MISSING and "edge" in item:
            value = dotted_value(item["edge"], path)
        if value is MISSING:
            key = "(缺失)"
        elif isinstance(value, str):
            key = value
        else:
            key = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        groups.setdefault(key, []).append(item)
    return groups


def add_evidence(target, rows, identifier):
    for row in rows:
        for entry in row.get("evidence") or []:
            if not isinstance(entry, dict):
                continue
            fields = {key: entry.get(key) for key in ("source_id", "paragraph_id", "quote")}
            if not all(isinstance(value, str) and value.strip() for value in fields.values()):
                continue
            marker = (identifier, row[identifier], *fields.values())
            target.setdefault(marker, {identifier: row[identifier], **fields})


class KnowledgeGraph:
    def __init__(self, graph):
        self.nodes = {}
        for node in graph["nodes"]:
            identifier = node.get("node_id")
            if isinstance(identifier, str) and identifier.strip():
                self.nodes.setdefault(identifier, node)

        self.edges = []
        self.adjacency = defaultdict(list)
        for edge in graph["edges"]:
            edge_id, head, tail = (edge.get(key) for key in ("edge_id", "head", "tail"))
            if not all(isinstance(key, str) for key in (edge_id, head, tail)):
                continue
            if head not in self.nodes or tail not in self.nodes:
                continue
            index = len(self.edges)
            self.edges.append(edge)
            self.adjacency[head].append((tail, index))
            if head != tail:
                self.adjacency[tail].append((head, index))

        self.instances = defaultdict(lambda: defaultdict(list))
        for key, node in self.nodes.items():
            concept = node.get("instance_of")
            source = node.get("source_id")
            if node.get("scope") == "instance" and isinstance(concept, str) and isinstance(source, str):
                self.instances[concept][source].append(key)

    def match(self, spec, edge_where):
        heads = set(matching_nodes(self.nodes, spec.get("head", {})))
        tails = set(matching_nodes(self.nodes, spec.get("tail", {})))
        relations = parse_relations(spec.get("relation"))
        if not heads:
            return [], "没有节点匹配 head 过滤条件"
        if not tails:
            return [], "没有节点匹配 tail 过滤条件"
        outgoing = [edge for edge in self.edges if edge["head"] in heads]
        if not outgoing:
            return [], "有 head 节点，但这些节点没有出边"
        related = [edge for edge in outgoing
                   if relations is None or edge.get("relation") in relations]
        if not related:
            return [], "有 head 节点但没有 relation={} 的边".format(spec.get("relation"))
        results = [
            {"edge": edge, "head": self.nodes[edge["head"]], "tail": self.nodes[edge["tail"]]}
            for edge in related if edge["tail"] in tails
        ]
        if not results:
            return [], "有符合关系的出边，但终点均不匹配 tail 过滤条件"
        results = [item for item in results if matches_edge(item["edge"], edge_where)]
        return results, None if results else "候选边均不匹配 edge_where 过滤条件"

    def neighbors(self, spec, edge_where):
        starts = matching_nodes(self.nodes, spec.get("node", {}))
        depth = nonnegative_depth(spec.get("depth", 1), "depth")
        relations = parse_relations(spec.get("relations"))
        if not starts:
            return [], "没有节点匹配 node 过滤条件"

        reached = set(starts)
        links = set()
        filtered = False
        queue = deque((key, 0) for key in starts)
        while queue:
            key, distance = queue.popleft()
            if distance == depth:
                continue
            for neighbor, index in self.adjacency[key]:
                edge = self.edges[index]
                if relations is not None and edge.get("relation") not in relations:
                    continue
                if not matches_edge(edge, edge_where):
                    filtered = True
                    continue
                links.add(index)
                if neighbor not in reached:
                    reached.add(neighbor)
                    queue.append((neighbor, distance + 1))
        nodes = [node for key, node in self.nodes.items() if key in reached]
        edges = [self.edges[index] for index in sorted(links)]
        if filtered and not edges:
            return [], "邻接边均不匹配 edge_where 过滤条件"
        return [{"nodes": nodes, "edges": edges}], None

    def path(self, spec, edge_where):
        starts = matching_nodes(self.nodes, spec.get("from", {}))
        goals = set(matching_nodes(self.nodes, spec.get("to", {})))
        limit = nonnegative_depth(spec.get("max_hops", 3), "max_hops")
        if not starts:
            return [], "没有节点匹配 from 过滤条件"
        if not goals:
            return [], "没有节点匹配 to 过滤条件"

        prior = dict.fromkeys(starts)
        queue = deque((key, 0) for key in starts)
        while queue:
            key, distance = queue.popleft()
            if key in goals:
                return [self.trace_path(key, prior)], None
            if distance == limit:
                continue
            for neighbor, index in self.adjacency[key]:
                if neighbor not in prior and matches_edge(self.edges[index], edge_where):
                    prior[neighbor] = (key, index)
                    queue.append((neighbor, distance + 1))
        reason = "from 与 to 匹配的节点之间在 {} 跳内没有路径".format(limit)
        return [], reason + ("（应用 edge_where 后）" if edge_where else "")

    def trace_path(self, destination, prior):
        current = destination
        nodes = [self.nodes[current]]
        edges = []
        while prior[current] is not None:
            previous, index = prior[current]
            edge = self.edges[index]
            direction = "forward" if edge["head"] == previous else "backward"
            edges.append({**edge, "direction": direction, "from": previous, "to": current})
            current = previous
            nodes.append(self.nodes[current])
        return {"nodes": nodes[::-1], "edges": edges[::-1], "hops": len(edges)}

    def shared_concepts(self, spec, edge_where):
        sources = spec.get("sources")
        if not isinstance(sources, list) or not all(isinstance(source, str) and source for source in sources):
            raise ValueError("sources 必须是来源 ID 数组")
        if not sources:
            return [], "未指定需要比较的来源"
        instances_by_concept = self.instances
        if edge_where:
            links = {(edge["head"], edge["tail"]) for edge in self.edges
                     if edge.get("relation") == "is_instance_of" and matches_edge(edge, edge_where)}
            instances_by_concept = {
                key: {source: [node for node in nodes if (node, key) in links]
                      for source, nodes in instances.items()}
                for key, instances in self.instances.items()
            }
        results = []
        for key, instances in instances_by_concept.items():
            concept = self.nodes.get(key)
            if concept and concept.get("scope") == "concept" and all(instances.get(source) for source in sources):
                results.append({"concept": concept, "instances": {source: instances[source] for source in sources}})
        reason = "没有概念在每个指定来源中都有 instance"
        return results, None if results else reason + ("（应用 edge_where 后）" if edge_where else "")

    def query(self, row):
        keys = [operation for operation in OPERATIONS if operation in row]
        if len(keys) != 1 or not isinstance(row[keys[0]], dict):
            raise ValueError("每项查询需要恰好一个查询对象")
        operation = keys[0]
        spec = row[operation]
        edge_where = row.get("edge_where", {})
        group_by = row.get("group_by")
        if not isinstance(edge_where, dict) or not all(all(path.split(".")) for path in edge_where):
            raise ValueError("edge_where 必须是从点号路径到期望值的对象")
        if "group_by" in row and (not isinstance(group_by, str) or not all(group_by.split("."))):
            raise ValueError("group_by 必须是点号路径")
        results, reason = getattr(self, operation)(spec, edge_where)

        evidence = {}
        for item in results:
            if operation == "match":
                nodes = (item["head"], item["tail"])
                edges = (item["edge"],)
            elif operation == "shared_concepts":
                nodes = [item["concept"]]
                nodes.extend(self.nodes[key] for keys in item["instances"].values() for key in keys)
                edges = []
            else:
                nodes, edges = item["nodes"], item["edges"]
            add_evidence(evidence, edges, "edge_id")
            add_evidence(evidence, nodes, "node_id")
        response = {"query_id": row["query_id"], "question": row["question"],
                    "spec": {operation: spec}, "n_results": len(results), "results": results,
                    "evidence": list(evidence.values()), "empty_reason": reason}
        if "edge_where" in row:
            response["spec"]["edge_where"] = edge_where
        if group_by is not None:
            response["spec"]["group_by"] = group_by
            response["groups"] = group_results(results, group_by)
        return response


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", type=Path, required=True)
    parser.add_argument("--queries", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        graph = KnowledgeGraph(json.loads(read_text(args.graph)))
        queries = json.loads(read_text(args.queries))
        if not isinstance(queries, list):
            raise ValueError("queries 需要 JSON 数组")
        results = [graph.query(row) for row in queries]
        write_json(args.out, results)
        limit = 19 if len(results) > 20 else len(results)
        for row in results[:limit]:
            print("{} {}".format(" ".join(str(row["query_id"]).split()), row["n_results"]))
        if len(results) > limit:
            print("其余 {} 条查询见 {}".format(len(results) - limit, args.out))
    except Exception as exc:
        print("kg_query: " + " ".join(str(exc).split()), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
