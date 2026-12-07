"""Read original decompiled Rune tables without executing or rewriting Lua."""
import json
from pathlib import Path
import re


RUNE_FILES = (
    "runesystemid.lua", "rune_info.lua", "rune_desc.lua",
    "runeset_info.lua", "runeset_desc.lua",
    "runeSystem_table.lua",
)


def read_rune_tables(text, namespace):
    """Parse the data-only subset used by the client's Rune files."""
    token = re.compile(r'\s+|--[^\n]*|"(?:\\.|[^"\\])*"|-?\d+|[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*|[{}\[\]=,;]')
    tokens = []
    pos = 0
    while pos < len(text):
        match = token.match(text, pos)
        if not match:
            raise ValueError(f"Unsupported Rune Lua near {text[pos:pos + 40]!r}")
        value = match.group()
        pos = match.end()
        if not value.isspace() and not value.startswith("--"):
            tokens.append(value)
    index = 0

    def take(expected=None):
        nonlocal index
        value = tokens[index]
        index += 1
        if expected is not None and value != expected:
            raise ValueError(f"Expected {expected}, got {value}")
        return value

    def value():
        current = take()
        if current == "{":
            result = {}
            array_index = 1
            while tokens[index] != "}":
                if tokens[index] == "[":
                    take("[")
                    key = value()
                    take("]")
                    take("=")
                elif index + 1 < len(tokens) and tokens[index + 1] == "=":
                    key = take()
                    take("=")
                else:
                    key = array_index
                    array_index += 1
                result[key] = value()
                if tokens[index] in (",", ";"):
                    take()
            take("}")
            return result
        if current.startswith('"'):
            return json.loads(current)
        if re.fullmatch(r"-?\d+", current):
            return int(current)
        resolved = namespace
        for part in current.split("."):
            resolved = resolved[part]
        return resolved

    while index < len(tokens):
        name = take()
        take("=")
        namespace[name] = value()
        if index < len(tokens) and tokens[index] == ";":
            take()


def load_rune_items(data_dir):
    """Adapt original tables to the shared in-memory item lookup, keyed by ID."""
    tables = {}
    for filename in RUNE_FILES:
        path = Path(data_dir) / filename
        # Existing installations can still run until the new data is downloaded.
        if not path.is_file():
            return {}
        read_rune_tables(path.read_text(encoding="utf-8-sig"), tables)
    # Reserved fallback, deliberately disabled for now:
    # read_rune_tables((Path(data_dir) / "USER_rune_info.lua").read_text(encoding="utf-8-sig"), tables)
    items = {}
    for tag_id, sets in tables["RuneSettbl_desc"].items():
        for item_id, description in sets.items():
            info = tables["RuneSettbl_info"][tag_id][item_id]
            lines = []
            for threshold, texts in sorted(description["RuneSetDescription"].items()):
                if lines:
                    lines.append("")
                lines.append(f"{threshold}組套裝效果。")
                lines.extend(texts.values())
            name = description["RuneSetDisplayName"]
            items[item_id] = {
                "name": name, "base_name": name,
                "kr_name": info["RuneSetRes"], "slot": 0,
                "description": lines, "is_rune_monument": True,
                "rune_tag_id": tag_id,
                "rune_slots": list(info["RuneSet_SlotList"].values()),
                "rune_max_groups": sum(bool(slot) for slot in info["RuneSet_SlotList"].values()),
                "rune_descriptions": description["RuneSetDescription"],
            }
    return items


def merge_rune_items(parsed_items, data_dir):
    """Rune descriptions take precedence over incomplete iteminfo placeholders."""
    result = dict(parsed_items)
    for item_id, rune in load_rune_items(data_dir).items():
        result[item_id] = {**result.get(item_id, {}), **rune}
    return result


def rune_material_catalog(data_dir, parsed_items, query=""):
    """Resolve original activation/upgrade list indices; never rewrite sources."""
    tables = {}
    for filename in RUNE_FILES:
        read_rune_tables((Path(data_dir) / filename).read_text(encoding="utf-8-sig"), tables)

    def materials(list_id):
        if list_id not in tables["RuneTable_itemList"]:
            raise ValueError(f"找不到符文材料清單 {list_id}")
        return [dict(item_id=row[1], quantity=row[2],
                     name=parsed_items.get(row[1], {}).get("name", f"ID:{row[1]}"))
                for row in tables["RuneTable_itemList"][list_id].values()]

    entries = []
    for tag_id, sets in tables["RuneSettbl_info"].items():
        for stone_id, info in sets.items():
            desc = tables["RuneSettbl_desc"][tag_id][stone_id]
            runes = []
            for slot, rune_id in info["RuneSet_SlotList"].items():
                if not rune_id:
                    continue
                rune = tables["Runetbl_info"][tag_id][rune_id]
                runes.append(dict(slot=slot, rune_id=rune_id,
                                  name=tables["Runetbl_desc"][tag_id][rune_id]["Rune_DisplayName"],
                                  materials=materials(rune["Rune_ActiveList"])))
            entry = dict(item_id=stone_id, name=desc["RuneSetDisplayName"], tag_id=tag_id,
                         activation=materials(info["RuneSetActiveList"]), runes=runes,
                         upgrades=[dict(from_level=level - 1, to_level=level, materials=materials(list_id))
                                   for level, list_id in info["RuneSet_UpGradeList"].items()])
            # Search names, IDs, and every material in the same in-memory view.
            search_text = json.dumps(entry, ensure_ascii=False).casefold()
            if all(word.casefold() in search_text for word in str(query).split()):
                entries.append(entry)
    return sorted(entries, key=lambda entry: entry["item_id"])
