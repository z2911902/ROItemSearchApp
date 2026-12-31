"""Adapters between the editor's slot rows and Rust NativeProject v3."""
import csv
import json
import re
import sys
import warnings
from functools import lru_cache
from pathlib import Path

META = "_roitemsearch_build"
COMBAT = "_roitemsearch_combat"
STATS = {"BaseLv": "base_level", "JobLv": "job_level", **{
    name: name.lower() for name in "STR AGI VIT INT DEX LUK POW STA WIS SPL CON CRT MHP MSP".split()
}}
ENEMY = "size element race class mdef mdefc mres def defc res element_lv monster_luk".split()
GRADES = "NDCBA"
CATEGORIES = {100: "Rune", 101: "Pet", 102: "Skill"}
CATEGORY = "_roitemsearch_category_preset"
EQUIPMENT = "_roitemsearch_equipment"
CATALOG_FILE = "build_ids.json"


def bundled_catalog():
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "data" / CATALOG_FILE


def read_catalog(path):
    """Check the entire ID table before an online update replaces the last valid file."""
    info = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(info, dict) or not all(isinstance(info.get(k), kind) and info[k]
            for k, kind in (("buffs", list), ("rules", list), ("codes", dict))):
        raise ValueError("存檔 ID 對照表缺少 buffs、rules 或 codes")

    def positive(value):
        return type(value) is int and value > 0

    def custom(value):
        return isinstance(value, str) and re.fullmatch(r"custom:[0-9a-f]{32}", value)

    for row in info["buffs"]:
        if not (isinstance(row, list) and len(row) == 4 and custom(row[0])
                and isinstance(row[1], str) and row[1].strip()
                and isinstance(row[2], list) and all(map(positive, row[2]))
                and isinstance(row[3], list) and all(isinstance(g, str) for g in row[3])):
            raise ValueError("存檔 Buff ID 對照格式錯誤")
    for row in info["rules"]:
        if not (isinstance(row, list) and len(row) == 3 and positive(row[0])
                and isinstance(row[1], str) and row[1].strip() and custom(row[2])):
            raise ValueError("存檔觸發規則 ID 對照格式錯誤")
    if not all(k.strip() and positive(v) for k, v in info["codes"].items()):
        raise ValueError("存檔技能 ID 對照格式錯誤")
    if (len({r[0] for r in info["buffs"]}) != len(info["buffs"])
            or len({r[2] for r in info["rules"]}) != len(info["rules"])
            or len({(r[0], r[1]) for r in info["rules"]}) != len(info["rules"])
            or len(set(info["codes"].values())) != len(info["codes"])):
        raise ValueError("存檔 ID 對照表有重複的識別碼或觸發條件")
    return info


@lru_cache(maxsize=1)
def catalog():
    root = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
    directory = root / "data"
    path = directory / CATALOG_FILE
    fallback = bundled_catalog()
    try:
        info = read_catalog(path)
    except (OSError, ValueError) as exc:
        if path == fallback or not fallback.is_file():
            raise
        if not isinstance(exc, FileNotFoundError):
            warnings.warn(f"無法讀取 {path}，改用內建存檔對照表：{exc}", RuntimeWarning)
        info = read_catalog(fallback)
    # Current skill codes win. Keep retired mappings for reading older projects.
    skills = directory / "skillneme.csv"
    current_codes = {}
    if skills.is_file():
        with skills.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                code, key = (row.get("Code") or "").strip(), (row.get("ID") or "").strip()
                if code and key.isdecimal() and int(key) > 0:
                    current_codes[code] = int(key)
    info["codes"].update(current_codes)
    info["by_source"] = {(item, source): rule for item, source, rule in info["rules"]}
    info["by_rule"] = {rule: (item, source) for item, source, rule in info["rules"]}
    info["by_code_id"] = {v: k for k, v in info["codes"].items()}
    info["by_code_id"].update({v: k for k, v in current_codes.items()})
    return info


def needs_format_confirmation(path, *, preset=False):
    """Prompt before replacing a legacy file or a file of unknown format."""
    path = Path(path)
    if path.suffix.lower() != ".json" or not path.exists():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            return True
        if preset:
            marker = data.get(EQUIPMENT) or data.get(CATEGORY) or {}
            return marker.get("version") != 1 or marker.get("schema") not in {
                "ROItemSearchApp.EquipmentPreset", "ROItemSearchApp.PetPreset",
                "ROItemSearchApp.SkillPreset", "ROItemSearchApp.RunePreset"}
        return not (data.get(META) == {"schema": "ROItemSearchApp.CharacterBuild", "version": 3}
                    and isinstance(data.get("equipment"), list) and isinstance(data.get("stats"), dict)
                    and "slots" not in data)
    except (OSError, ValueError, AttributeError):
        return True


def number(value, maximum=65535):
    if value is None or value == "":
        return 0
    if not str(value).isdecimal() or int(value) > maximum:
        raise ValueError(f"數值超出 Rust 存檔範圍：{value!r} (0–{maximum})")
    return int(value)


def identifier(value):
    if not value:
        return None
    if str(value).isdecimal() and 0 < int(value) < 2 ** 64:
        return int(value)
    if re.fullmatch(r"custom:[0-9a-f]{32}", str(value)):
        return value
    return None


def grade(value):
    return GRADES.index(value) if isinstance(value, str) and len(value) == 1 and value in GRADES else number(value, 4)


def learned(note):
    result = {}
    for match in re.finditer(r"EnableSkill\(\s*(\d+)\s*,\s*(\d+)\s*\)", note):
        key = number(match[1], 2**32 - 1)
        if key:
            result[key] = number(match[2])
    return [[k, v] for k, v in result.items()]


def skill_text(skills):
    return "\n".join(f"EnableSkill({key}, {level})" for key, level in skills)


def piece(slot, item, fields, items):
    count = int(items.get(item, {}).get("slot", 0) or 0)
    row = dict(slot=slot, item=item, refine=number(fields.get("refine"), 20),
               grade=grade(fields.get("grade")), cards=[None]*4, enchants=[None]*4)
    for i in range(4):
        row["cards" if i < count else "enchants"][i] = identifier(fields.get(f"card{i+1}"))
    return row


def expand_piece(row):
    fields = {"equip": row["item"], "refine": str(row["refine"]), "grade": GRADES[row["grade"]]}
    for key in ("cards", "enchants"):
        for i, value in enumerate(row[key]):
            field = f"card{i+1}"
            if value is not None:
                if i >= 4 or field in fields:
                    raise ValueError("Rust 卡片與附魔位置重疊或超出四洞")
                fields[field] = value
    return fields


def selections(buff_ids, extras):
    groups, result = set(), []
    for key, label, ids, exclusive in catalog()["buffs"]:
        if (set(ids).intersection(buff_ids) or label in extras) and not groups.intersection(exclusive):
            groups.update(exclusive)
            result.append(key)
    return result


def to_native(data, items, candidates):
    state = dict(data[COMBAT])
    previous = data.get("_native_v3", {})
    details = {key: list(rows) for key, rows in previous.get("details", {}).items()}
    result = {META: data[META], "region": previous.get("region", "TWRO"),
              "job_id": number(data.get("JOB"), 2**32-1),
              "stats": {dest: int(data[src]) for src, dest in STATS.items() if data.get(src) not in ("", None)},
              "equipment": [], "skills": [], "target": None, "details": details, COMBAT: state}
    for key in ENEMY:
        if data.get(key) not in (None, ""):
            state[key] = data[key]
    monster = state.get("monster") or {}
    result["target"] = identifier(monster.get("monster_id"))
    attack = identifier(state.pop("skill_id", None))
    level = state.pop("skill_level", None)
    details.update(attack_skill=attack, attack_level=number(level) if attack and level not in ("", None) else None,
                   formula_override=state.pop("formula_override", None) or None,
                   rune=None, pet=None, slot_notes=[], attack_selections=[], legacy_skill_note=None)
    if details["formula_override"] in ("None", "null"):
        details["formula_override"] = None
    if not attack and level is not None:
        state["skill_level"] = level
    ids = list(dict.fromkeys(int(v) for v in str(data.get("buff") or "").split(",") if v.strip().isdigit() and int(v)))
    details["legacy_buff_ids"] = ids
    extras = state.pop("unnumbered_buffs", [])
    details["selected_buffs"] = selections(ids, extras)
    codes = state.pop("skill_trigger_codes", [])
    details["dynamic_skills"] = list(dict.fromkeys(catalog()["codes"][c] for c in codes if c in catalog()["codes"]))
    if previous.get("buff_input") == [ids, extras, codes]:
        details.update(previous["buff_output"])
    for key, value in previous.get("combat", {}).items():
        state.setdefault(key, value)

    def omitted(field, value):
        # A migration record keeps unresolved text out of executable ID fields.
        details.setdefault("migration_corrections", []).append(
            {"field": field, "from": str(value), "to": "", "reason": "unresolved_legacy_value"})

    if not attack and data.get("skill_name"):
        omitted("skill_name", data["skill_name"])
    for code in codes:
        if code not in catalog()["codes"]:
            omitted("skill_trigger_codes", code)
    for label in extras:
        if not any(label == name for _, name, _, _ in catalog()["buffs"]):
            omitted("unnumbered_buffs", label)
    for stat in ("263", "264"):
        if data.get(stat) and not data["slots"].get("100", {}).get("equip") and str(data[stat]) != "0":
            omitted(stat, data[stat])
    for key, fields in data["slots"].items():
        slot = int(key)
        name = fields.get("equip")
        item = identifier(name)
        note = fields.get("note", "")
        refine = number(fields.get("refine"), 20)
        if name and not item:
            omitted(f"slots.{slot}.equip", name)
        if slot == 102:
            result["skills"] = learned(note)
            details["legacy_skill_note"] = note or None
            continue
        if slot in (100, 101) and not item:
            for field in ("refine", "grade"):
                if fields.get(field) not in ("", "0", 0, None, "N"):
                    omitted(f"slots.{slot}.{field}", fields[field])
        if slot == 100:
            if item:
                details["rune"] = dict(item=item, groups=number(data.get("263") or fields.get("grade"), 6),
                                       refine=number(data.get("264") or refine, 20))
            continue
        if slot == 101:
            if item:
                details["pet"] = dict(item=item, intimacy=number(fields.get("grade"), 4))
            continue
        row = piece(slot, item, fields, items)
        if item:
            result["equipment"].append(row)
        elif refine or row["grade"]:
            details.setdefault("empty_slot_metadata", []).append(dict(slot=slot, refine=refine, grade=row["grade"]))
        if note:
            details["slot_notes"].append(dict(slot=slot, refine=refine, grade=row["grade"], script=note))
        for i in range(4):
            value = fields.get(f"card{i+1}")
            ref = identifier(value)
            if not value or (item and ref):
                continue
            if ref and slot in (*range(30, 36), *range(41, 45)):
                details.setdefault("slot_enchants", []).append(dict(slot=slot, socket=i, item=ref))
            elif ref or candidates.get(value):
                details.setdefault("dormant_attachments", []).append(dict(
                    slot=slot, socket=i, item=ref, candidates=[ref] if ref else candidates[value],
                    source_name=str(value), intended_host=item, requires_review=not bool(ref),
                    reason="preconfigured_without_host" if ref else "ambiguous_legacy_name"))
            else:
                omitted(f"slots.{slot}.card{i+1}", value)

    for entry in state.pop("attack_trigger_selections", []):
        slot, pos = entry.get("part"), entry.get("position", 0)
        rule = catalog()["by_source"].get((entry.get("item_id"), entry.get("source")))
        if not rule:
            omitted("attack_trigger_selections", json.dumps(entry, ensure_ascii=False))
            continue
        host = next((r for r in result["equipment"] if r["slot"] == slot), None)
        kind = "card" if pos and host and host["cards"][pos-1] else "enchant"
        details["attack_selections"].append(dict(slot=slot, socket={kind: pos-1} if pos else "equipment", rule=rule))
    return result


def from_native(values, state):
    if not isinstance(values.get("equipment"), list) or not isinstance(values.get("stats"), dict):
        raise ValueError("Rust v3 專案缺少 equipment 或 stats")
    native = dict(values)
    values.clear()
    values["JOB"] = native["job_id"]
    details = native.get("details", {})
    for src, dest in STATS.items():
        if dest in native["stats"]:
            values[src] = str(native["stats"][dest])
    for key in ENEMY:
        if key in state:
            raw = state.pop(key)
            values[key] = int(raw) if key in ("size", "element", "race", "class") else str(raw)
    previous = {"region": native["region"], "details": {},
                "combat": {k: state[k] for k in ("rrf_import_evidence", "movement", "enemy_flee",
                           "enemy_required_cri", "enemy_luck", "editor_force_search", "target_conditions") if k in state}}
    if native.get("target"):
        previous["target"] = native["target"]
        state["monster"] = {**(state.get("monster") or {}), "monster_id": native["target"]}
    if details.get("attack_skill") is not None:
        state["skill_id"] = details["attack_skill"]
    for src, dest in (("attack_level", "skill_level"), ("formula_override", "formula_override")):
        if details.get(src) is not None:
            state[dest] = details[src]
    selected = details.get("selected_buffs", [])
    ids = list(details.get("legacy_buff_ids", []))
    extras = []
    for key, name, numbers, _ in catalog()["buffs"]:
        if key in selected:
            ids.extend(i for i in numbers if i not in ids)
            if not numbers:
                extras.append(name)
    values["buff"] = ",".join(map(str, ids))
    codes = [catalog()["by_code_id"][i] for i in details.get("dynamic_skills", []) if i in catalog()["by_code_id"]]
    if codes:
        state["skill_trigger_codes"] = codes
    if extras:
        state["unnumbered_buffs"] = extras
    previous["buff_input"] = [ids, extras, codes]
    previous["buff_output"] = {k: details[k] for k in ("selected_buffs", "legacy_buff_ids", "dynamic_skills") if k in details}
    slots = values["slots"] = {}
    for row in native["equipment"]:
        key = str(row["slot"])
        if key in slots:
            raise ValueError("Rust v3 裝備部位重複")
        slots[key] = expand_piece(row)
    for row in details.get("enhancement_preferences", []):
        if str(row["slot"]) in slots:
            slots[str(row["slot"])].update(refine=str(row["refine"]), grade=GRADES[row["grade"]])
    for key in ("empty_slot_metadata", "slot_notes"):
        for row in details.get(key, []):
            fields = slots.setdefault(str(row["slot"]), {})
            fields.setdefault("refine", str(row["refine"]))
            fields.setdefault("grade", GRADES[row["grade"]])
            if key == "slot_notes":
                fields["note"] = row["script"]
    for key in ("slot_enchants", "dormant_attachments"):
        for row in details.get(key, []):
            fields = slots.setdefault(str(row["slot"]), {})
            fields[f'card{row["socket"]+1}'] = row.get("item") or row["source_name"]
    rune, pet = details.get("rune"), details.get("pet")
    if rune:
        values["263"], values["264"] = str(rune["groups"]), str(rune["refine"])
        slots["100"] = dict(equip=rune["item"], grade=values["263"], refine=values["264"])
    if pet:
        slots["101"] = dict(equip=pet["item"], grade=pet["intimacy"])
    note = details.get("legacy_skill_note") or ""
    if note or native["skills"]:
        slots["102"] = {"note": note if dict(learned(note)) == dict(native["skills"]) else skill_text(native["skills"])}
    for entry in details.get("attack_selections", []):
        rule = catalog()["by_rule"].get(entry["rule"])
        if not rule:
            raise ValueError(f'找不到 Rust 觸發規則 {entry["rule"]}')
        socket = entry["socket"]
        pos = 0 if socket == "equipment" else next(iter(socket.values()))+1
        state.setdefault("attack_trigger_selections", []).append(
            dict(part=entry["slot"], position=pos, item_id=rule[0], source=rule[1]))
    for key in ("shared_occupancy", "unverified_equipment", "confirmed_legacy_attachments"):
        if details.get(key):
            previous["details"][key] = details[key]
    for row in details.get("migration_corrections", []):
        field, text = row["field"], row["from"]
        if row["reason"] != "unresolved_legacy_value":
            previous["details"].setdefault("migration_corrections", []).append(row)
        elif match := re.fullmatch(r"slots\.(\d+)\.(equip|card[1-4]|grade|refine)", field):
            if match[1] == "101" and match[2] == "grade" and text.isdecimal():
                text = int(text)
            slots.setdefault(match[1], {}).setdefault(match[2], text)
        elif field in ("263", "264"):
            values.setdefault(field, text)
        elif field == "skill_name":
            values.setdefault(field, text)
        elif field in ("skill_trigger_codes", "unnumbered_buffs"):
            state.setdefault(field, []).append(text)
        elif field == "attack_trigger_selections":
            state.setdefault(field, []).append(json.loads(text))
    values["_native_v3"] = previous

def preset(slot, fields, items):
    item = identifier(fields.get("equip"))
    if fields.get("equip") and not item:
        raise ValueError("裝備名稱無法唯一對應 ID，請從搜尋結果選取。")
    if slot in CATEGORIES:
        if slot == 102:
            note = fields.get("note", "")
            if any(not re.fullmatch(r"EnableSkill\(\s*\d+\s*,\s*\d+\s*\)", line.strip())
                   for line in note.splitlines() if line.strip()):
                raise ValueError("技能預設只能包含 EnableSkill 配點。")
            value = learned(note)
        elif slot == 100:
            value = dict(item=item, groups=number(fields["grade"], 6), refine=number(fields["refine"], 20)) if item else None
        else:
            value = dict(item=item, intimacy=number(fields["grade"], 4)) if item else None
        return {CATEGORY: {"schema": f"ROItemSearchApp.{CATEGORIES[slot]}Preset", "version": 1}, "value": value}
    if not item or any(v and not identifier(v) for v in fields["cards"]):
        raise ValueError("部位預設需要可辨識的裝備與卡片 ID。")
    row = piece(slot, item, {**fields, **{f"card{i+1}": v for i, v in enumerate(fields["cards"])}}, items)
    return {EQUIPMENT: {"schema": "ROItemSearchApp.EquipmentPreset", "version": 1},
            "equipment": row, "note": fields.get("note", "")}


def unpack_preset(slot, data):
    if CATEGORY in data:
        if slot not in CATEGORIES or data[CATEGORY] != {"schema": f"ROItemSearchApp.{CATEGORIES[slot]}Preset", "version": 1}:
            raise ValueError("特殊預設類型或版本不符")
        value = data["value"]
        if slot == 102:
            return {"note": skill_text(value)}
        value = value or {}
        return dict(equip=value.get("item"), grade=value.get("groups", value.get("intimacy", 0)), refine=value.get("refine", 0))
    if EQUIPMENT in data:
        if data[EQUIPMENT] != {"schema": "ROItemSearchApp.EquipmentPreset", "version": 1} or data["equipment"]["slot"] != slot:
            raise ValueError("裝備預設部位或版本不符")
        fields = expand_piece(data["equipment"])
        return {**fields, "cards": [fields.get(f"card{i+1}", "") for i in range(4)], "note": data.get("note", "")}
    if not any(k in data for k in ("equip", "cards", "note", "grade", "refine")):
        raise ValueError("檔案不是部位預設")
    return data
