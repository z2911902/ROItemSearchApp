"""Resolve local attack triggers for one search, including gear not worn at startup."""
from collections import defaultdict
from functools import lru_cache
from itertools import product
from pathlib import Path
import re

import ro_core as core


def short_name(name):
    return re.sub(r"(?: \[\d+\])?(?: \(ID:\d+\))?$", "", name)


def meets_levels(gear, source, groups, outfit):
    """Some local trigger descriptions contain thresholds absent from their Lua."""
    grade = re.match(r"\[([ABCD])階級\]", source)
    if grade and core._character_build_grade_index("", gear.grade) < core._character_build_grade_index("", grade[1]):
        return False
    refine = re.search(r"精煉(?:值為|\+)(\d+)", source)
    if refine and core._stage17_int(gear.refine) < int(refine[1]):
        return False
    total = re.search(r"精煉值總[和合]為\+?(\d+)", source)
    each = re.search(r"各為([ABCD])階級以上", source)
    if not total and not each:
        return True
    for group in groups:
        partners = [[g for g in outfit.values() if name in (g.name, short_name(g.name))] for name in group]
        for pieces in product(*partners):
            members = (gear, *pieces)
            if total and sum(core._stage17_int(g.refine) for g in members) < int(total[1]):
                continue
            if each and any(core._character_build_grade_index("", g.grade) < core._character_build_grade_index("", each[1])
                            for g in members):
                continue
            return True
    return False


def applies(attack, factors):
    if "一般" in attack and "一般攻擊" not in (factors.skill or ""):
        return False
    if "近距離" in attack or "遠距離" in attack:
        return factors.attack[:3] in attack
    if "物理" in attack or "魔法" in attack:
        return ("魔法" if factors.magic else "物理") in attack
    return True


class TriggerIndex:
    def __init__(self, search, rows):
        self.entries = defaultdict(list)
        self.automatic = search.trigger_mode == "all"
        self.sets = set()
        self.ids = set()
        self.slots = {p: info["slot"] for p, info in search.context["refine_parts"].items()}
        self.data = search.runtime.data
        self.dependencies = search.runtime.core.dependencies
        self.factors = search.factors
        self.modifiers = search.estimate_modifiers
        self.stats = search.magic_stats
        self.parse = lru_cache(maxsize=4096)(self._parse)
        self.matches = lru_cache(maxsize=16384)(self._matches)
        if search.trigger_mode == "off":
            return
        if search.trigger_mode == "current":
            for (part, pos, name, source, groups), calls in search.attack_triggers.items():
                self.entries[name].append((part, pos, source, groups, calls))
        else:
            if rows is None:
                path = Path(search.runtime.data_dir) / core.ATTACK_TRIGGER_FILENAME
                rows = core.read_attack_triggers(path.read_text(encoding="utf-8-sig"))
            if not rows:
                raise ValueError("沒有可搜尋的觸發能力資料，請檢查 USER_AttackTriggers.lua。")
            by_name = {search.items[i]["name"]: i for i in rows if i in search.items}
            for name, i in by_name.items():
                for j, (source, groups, calls) in enumerate(core.item_attack_triggers(rows, search.items, i)):
                    attack = getattr(rows, "conditions", {}).get((i, j), ("",))[0]
                    if calls and applies(attack, search.factors):
                        self.entries[name].append((None, None, source, groups, calls))
        if not self.entries:
            return
        # Resolve shorthand set names in the same way as missing_trigger_items.
        aliases = defaultdict(list)
        for i, item in search.items.items():
            name = item["name"]
            short = short_name(name)
            if short != name:
                aliases[short].append(i)
        for name, entries in self.entries.items():
            owners = search.index.get(name, ())
            self.ids.update(owners)
            for _, _, _, groups, _ in entries:
                for group in groups:
                    choices = [(*search.index.get(n, ()), *aliases.get(n, ())) for n in group]
                    for members in product(owners, *choices):
                        self.sets.add(frozenset(members))
                        self.ids.update(members)

    def _matches(self, part, name, cards):
        return tuple(((part, pos, item, source, groups), calls)
                     for pos, item in enumerate((name, *cards))
                     for p, j, source, groups, calls in self.entries.get(item, ())
                     if p is None or (p == part and j == pos))

    def _parse(self, calls, slot, grade, levels):
        data = self.data
        lines = core.parse_lua_effects_with_variables(
            calls, dict(levels), {}, grade, data.unit_map, data.size_map, data.effect_map,
            current_location_slot=slot, dependencies=core.fork_core_dependencies(self.dependencies))
        bonuses = [line for line in lines if not line.startswith(("📌", "✅", "❌"))]
        if not bonuses:
            return None
        effects = core.add_effect_lines({}, bonuses, "")
        modifiers, fixed = self.modifiers(effects)
        values = self.factors(effects) + modifiers + self.stats(effects)
        return tuple((j, v) for j, v in enumerate(values) if v), fixed

    def resolve(self, outfit):
        if not self.entries:
            return
        slots = levels = None
        for part, gear in outfit.items():
            for key, calls in self.matches(part, gear.name, gear.cards):
                if self.automatic and not meets_levels(gear, key[3], key[4], outfit):
                    continue
                if key[4]:
                    if slots is None:
                        slots = [core.EquipmentSlotInput(p, self.slots[p], g.name, cards=list(g.cards))
                                 for p, g in outfit.items()]
                    if core.missing_trigger_items(key[4], slots):
                        continue
                if levels is None:
                    levels = tuple((self.slots[p], core._stage17_int(g.refine))
                                   for p, g in outfit.items() if g.name)
                effect = self.parse(calls, self.slots[part], core._character_build_grade_index(part, gear.grade), levels)
                if effect is not None:
                    yield key, calls, effect
