"""Evidence-oriented lexical discovery for a subset of Oracle stored objects."""

import re
from bisect import bisect_left

# Consume comments, quoted identifiers and literals before recognizing keywords.
LEX = re.compile(
    r"""--[^\n]*|/\*[\s\S]*?(?:\*/|\Z)|"(?:[^"]|"")*(?:"|\Z)|"""
    r"""'(?:[^']|'')*(?:'|\Z)|[\w$#]+|[^\s]"""
)
QQUOTE = re.compile(r"(?i)(?:n?q)'([^\s])")
KINDS = {"PROCEDURE", "FUNCTION", "PACKAGE", "TRIGGER"}
ACTIONS = {"SELECT", "INSERT", "UPDATE", "DELETE", "MERGE", "CREATE", "TRUNCATE",
           "CURSOR", "COMMIT", "ROLLBACK", "EXCEPTION"}
MONTH = {"LAST_DAY", "ADD_MONTHS", "MONTHS_BETWEEN"}


def tokenize(source):
    newlines = [i for i, c in enumerate(source) if c == "\n"]
    words, lines, comments = [], [], []
    pos = 0
    while pos < len(source):
        if source[pos].isspace():
            pos += 1
            continue
        line = 1 + bisect_left(newlines, pos)
        quoted = QQUOTE.match(source, pos)
        if quoted:
            delimiter = quoted[1]
            closing = {"[": "]", "{": "}", "(": ")", "<": ">"}.get(delimiter, delimiter)
            end = source.find(closing + "'", quoted.end())
            pos = len(source) if end < 0 else end + 2
            word = "'literal'"
        else:
            match = LEX.match(source, pos)
            word = match[0]
            pos = match.end()
        if word.startswith(("--", "/*")):
            comments.append({"line": line, "text": word})
            continue
        words.append(word if word.startswith('"') else "'literal'" if word.startswith("'") else word.upper())
        lines.append(line)
    return words, lines, comments


def identifier(word):
    return word.startswith('"') or re.fullmatch(r"[^\W\d][\w$#]*", word) is not None


def name_at(words, i):
    if i >= len(words) or not identifier(words[i]):
        return "", i
    parts = [words[i]]
    i += 1
    while i + 1 < len(words) and words[i] == "." and identifier(words[i + 1]):
        parts.append(words[i + 1])
        i += 2
    return ".".join(parts), i


def insert_select(words, i, lines):
    """Resolve only single-source INSERT ... SELECT with explicit target columns."""
    table, j = name_at(words, i + 2)
    if not table or words[j:j + 1] != ["("]:
        return []
    try:
        stop = words.index(";", j)
        close = words.index(")", j, stop)
        start_from = words.index("FROM", close, stop)
    except ValueError:
        return []
    columns = words[j + 1:close]
    if (words[close + 1:close + 2] != ["SELECT"] or not columns
            or not all(identifier(col) for col in columns[::2])
            or columns[1::2] != [","] * (len(columns[::2]) - 1)):
        return []
    source, after = name_at(words, start_from + 1)
    if not source or after != stop:
        return []
    expressions = " ".join(words[close + 2:start_from]).split(" , ")
    if len(expressions) != len(columns[::2]):
        return []
    result = []
    for column, expression in zip(columns[::2], expressions):
        parts = expression.split()
        if len(parts) == 1 and identifier(parts[0]) and parts[0] != "NULL":
            field, mode = parts[0], "Direct candidate"
        elif (len(parts) == 4 and parts[0] in {"SUM", "AVG", "MIN", "MAX"}
              and parts[1] == "(" and identifier(parts[2]) and parts[3] == ")"):
            field, mode = parts[2], "Aggregate candidate"
        else:
            continue
        result.append({"source_relation": source, "source_column": field, "target_relation": table,
                       "target_column": column, "expression": expression, "kind": mode,
                       "line": lines[i], "end_line": lines[stop], "status": "Inferred"})
    return result


def analyze(source):
    words, lines, comments = tokenize(source.replace("\r\n", "\n").replace("\r", "\n"))
    starts = []
    for i, word in enumerate(words):
        if word != "CREATE":
            continue
        j = i + 1
        if words[j:j + 2] == ["OR", "REPLACE"]:
            j += 2
        if j == len(words) or words[j] not in KINDS:
            continue
        kind = words[j]
        j += 1
        if kind == "PACKAGE" and words[j:j + 1] == ["BODY"]:
            kind = "PACKAGE BODY"
            j += 1
        name, body = name_at(words, j)
        if name:
            starts.append((i, kind, name, body))

    objects = []
    for n, (start, kind, name, body) in enumerate(starts):
        end = starts[n + 1][0] if n + 1 < len(starts) else len(words)
        wrapped = False
        for j in range(body, end):
            if words[j] in {"AS", "IS", "BEGIN", ";"}:
                break
            if words[j] == "WRAPPED":
                wrapped = True
                break
        actions, refs, qualified, calls = [], [], [], []
        dates = set()
        lineage = []
        depth = 0
        cte_names = {}
        relation_positions = set()
        merge_statement = False
        for i in range(body, body if wrapped else end):
            word = words[i]
            following = words[i + 1:i + 2]
            if word == ";":
                cte_names.clear()
                merge_statement = False
            elif word == "MERGE":
                merge_statement = True
            elif word == "(":
                depth += 1
            elif word == ")":
                cte_names.pop(depth, None)
                depth = max(0, depth - 1)
            elif word == "WITH" or (word == "," and depth in cte_names):
                # Recognize a query name with an optional explicit column list.
                alias, j = name_at(words, i + 1)
                if words[j:j + 1] == ["("]:
                    while j < end and words[j] not in {")", ";"}:
                        j += 1
                    j += 1
                if alias and words[j:j + 2] == ["AS", "("]:
                    cte_names.setdefault(depth, set()).add(alias)
            action = "EXECUTE IMMEDIATE" if word == "EXECUTE" and following == ["IMMEDIATE"] else word
            if action in ACTIONS or action == "EXECUTE IMMEDIATE":
                actions.append({"action": action, "line": lines[i]})
            if word == "INSERT" and following == ["INTO"]:
                lineage.extend(insert_select(words, i, lines))
            if word in MONTH:
                dates.add(word)
            target = None
            if word in {"JOIN", "FROM"}:
                target = ("write" if words[i - 1] == "DELETE" else "read", i + 1)
            elif word == "INTO" and words[i - 1] in {"INSERT", "MERGE"}:
                target = ("write", i + 1)
            elif word == "USING" and merge_statement and following != ["("]:
                target = ("read", i + 1)
            elif word == "UPDATE" and words[i - 1] not in {"FOR", "THEN"}:
                target = ("write", i + 1)
            elif word == "TABLE" and words[i - 1] in {"CREATE", "TRUNCATE"}:
                target = ("write", i + 1)
            if target:
                obj, _ = name_at(words, target[1])
                relation_positions.add(target[1])
                query_alias = target[0] == "read" and any(obj in names for names in cte_names.values())
                if obj and obj != "SET" and not query_alias:
                    refs.append({"name": obj, "role": target[0], "line": lines[i]})
            if i not in relation_positions and identifier(word) and words[i - 1] != "." and following == ["."]:
                candidate, after = name_at(words, i)
                item = {"name": candidate, "line": lines[i]}
                if words[after:after + 1] == ["("]:
                    calls.append(item)
                else:
                    qualified.append(item)

        objects.append({
            "name": name, "kind": kind, "line": lines[start], "end_line": lines[end - 1],
            "status": "Unsupported" if wrapped else "Partially Parsed",
            "actions": actions, "relation_candidates": refs, "qualified_references": qualified,
            "qualified_call_candidates": calls, "month_functions": sorted(dates),
            "daily_assessment": "Date Refactoring Required" if dates else "Unknown",
            "column_lineage": lineage, "business_meaning": "Unknown",
        })
    return {"objects": objects, "comments": comments}
