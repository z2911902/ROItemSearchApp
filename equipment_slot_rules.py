"""Load the shared, editable equipment slot policy without hidden defaults."""
import json
from pathlib import Path
import re
import sys


def load_equipment_slot_rules(path=None):
    if path is None:
        root = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
        path = root / "data" / "equipment_slot_rules.json"
        if not path.exists() and getattr(sys, "frozen", False):
            path = Path(getattr(sys, "_MEIPASS", root)) / "data" / "equipment_slot_rules.json"
    path = Path(path)
    try:
        rules = json.loads(path.read_text(encoding="utf-8-sig"))
        if rules["schema_version"] != 1 or not isinstance(rules["enabled"], bool):
            raise ValueError("schema_version 必須為 1，enabled 必須為布林值")
        for key in ("head_parts", "accessory_parts", "special_parts", "weapon_series"):
            if not isinstance(rules[key], list) or not all(isinstance(v, str) for v in rules[key]):
                raise ValueError(f"{key} 必須是文字陣列")
        for key in ("part_aliases", "costume_mapping", "shadow_mapping"):
            if not isinstance(rules[key], dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in rules[key].items()):
                raise ValueError(f"{key} 必須是文字對照表")
        re.compile(rules["pet_egg"]["pattern"])
        if not isinstance(rules["pet_egg"]["part"], str):
            raise ValueError("pet_egg.part 必須是文字")
        costume = rules["costume_cards"]
        if not all(isinstance(v, str) for v in costume["keywords"]):
            raise ValueError("costume_cards.keywords 必須是文字陣列")
        for rule in costume["slots"].values():
            re.compile(rule["pattern"])
            if not isinstance(rule["label"], str) or not isinstance(rule["exact_names"], list):
                raise ValueError("服飾欄位規則缺少 label 或 exact_names")
        for rule in rules["card_target_overrides"]:
            for key in ("part", "equipped_allowed_part", "target"):
                if not isinstance(rule[key], str):
                    raise ValueError(f"card_target_overrides.{key} 必須是文字")
        for policy in rules["field_policies"].values():
            exclusion = policy.get("exclude_costume_names")
            if exclusion is not None:
                if not isinstance(exclusion["enabled"], bool):
                    raise ValueError("exclude_costume_names.enabled 必須是布林值")
                for pattern in exclusion["patterns"]:
                    re.compile(pattern)
                if not isinstance(exclusion["exact_names"], list) or not all(isinstance(v, str) for v in exclusion["exact_names"]):
                    raise ValueError("exclude_costume_names.exact_names 必須是文字陣列")
            if "allow_missing_location" in policy and not isinstance(policy["allow_missing_location"], bool):
                raise ValueError("allow_missing_location 必須是布林值")
            if not isinstance(policy["reject_kinds"], list):
                raise ValueError("reject_kinds 必須是陣列")
            for key in ("check_location", "allow_unknown"):
                if not isinstance(policy[key], bool):
                    raise ValueError(f"{key} 必須是布林值")
        for rule in rules["equipment_location_overrides"]:
            if not all(isinstance(rule[key], str) for key in ("part", "allowed_part")):
                raise ValueError("equipment_location_overrides 必須是部位對照")
        for key in ("force_calculation", "kro"):
            if not isinstance(rules["bypass"][key], bool):
                raise ValueError(f"bypass.{key} 必須是布林值")
        if not isinstance(rules["search"]["require_effect_data"], bool):
            raise ValueError("search.require_effect_data 必須是布林值")
        if not isinstance(rules["pet_egg"]["block_other_fields"], bool):
            raise ValueError("pet_egg.block_other_fields 必須是布林值")
        return rules
    except (OSError, ValueError, KeyError, TypeError, AttributeError, re.error) as exc:
        raise RuntimeError(f"裝備部位規則載入失敗：{path}：{exc}") from exc
