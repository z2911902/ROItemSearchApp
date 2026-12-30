"""Loadout data and slot checks for the damage score planner."""
from dataclasses import dataclass, field, replace
import re

import ro_core as core


ACCESSORIES = {"飾品左", "飾品右"}
HEAD = {"頭上", "頭中", "頭下"}
COSTUME_HEAD = {"服飾" + p for p in HEAD}
COSTUME_HOLES = {"服飾頭上": (0,), "服飾頭中": (1,), "服飾頭下": (2,), "服飾斗篷": (0, 1)}
LEFT, RIGHT = "左手(盾牌)", "右手(武器)"
AMMO = "投擲物品"
FIREARMS = {"來福槍", "左輪手槍", "霰彈槍", "散彈槍", "格林機關槍", "格林機槍", "榴彈發射器",
            "榴彈槍", "手槍", "步槍", "機關槍", "리볼버", "라이플", "샷건", "개틀링건", "그레네이드런처", "권총"}
DUAL_WIELD = {4254, 4304, 4305}
# The desktop job dictionary contains selectable jobs, plus IDs for their ancestors.
ANCESTORS = {
    1: "劍士", 2: "魔法師", 3: "弓箭手", 4: "服事", 5: "商人", 6: "盜賊",
    7: "騎士", 8: "祭司", 9: "巫師", 10: "鐵匠", 11: "獵人", 12: "刺客",
    14: "十字軍", 15: "武道家", 16: "賢者", 17: "流氓", 18: "鍊金術師",
    19: "吟遊詩人", 20: "舞孃", 24: "神槍手", 25: "忍者", 4046: "跆拳少年",
    4047: "拳聖", 4049: "悟靈士", 4054: "盧恩騎士", 4055: "咒術士",
    4056: "遊俠", 4057: "大主教", 4058: "機械工匠", 4059: "十字斬首者",
    4066: "皇家禁衛隊", 4067: "妖術師", 4068: "宮廷樂師", 4069: "浪跡舞者",
    4070: "修羅", 4071: "基因學者", 4072: "魅影追蹤者",
}


def is_shadow(part, info=None):
    return part.startswith("影子") or (info or {}).get("type") == "影子"


def no_levels(part, info=None):
    return part in ("頭中", "頭下", AMMO) or part.startswith("服飾") or (info or {}).get("type") == "服飾"


def limit_level(part, level, info=None):
    if no_levels(part, info):
        return 0, "N"
    if is_shadow(part, info):
        return min(10, max(0, level[0])), "N"
    return level


@dataclass(frozen=True)
class Scope:
    body: bool = True
    holes: tuple = (True,) * 4
    enchants: bool = True


@dataclass(frozen=True)
class Gear:
    name: str
    cards: tuple
    note: str
    refine: str
    grade: str
    lines: tuple = field(default=(), compare=False)

    @classmethod
    def read(cls, values, part, lines=()):
        return cls(values.get(part + "_equip", ""),
                   tuple(values.get(f"{part}_card{n}", "") for n in range(1, 5)),
                   values.get(part + "_note", ""), str(values.get(part, "")),
                   str(values.get(part + "_階級", "N")), tuple(lines or ()))

    def fields(self, part):
        return {part + "_equip": self.name, part + "_note": self.note,
                part: self.refine, part + "_階級": self.grade,
                **{f"{part}_card{j}": name for j, name in enumerate(self.cards, 1)}}

    def default_level(self, part):
        level = core._stage17_int(self.refine), self.grade if self.grade not in ("", "0") else "N"
        return limit_level(part, (14, "A") if level == (0, "N") else level)

    def at_level(self, level):
        return replace(self, refine=str(level[0]), grade=level[1])

    @property
    def occupied(self):
        return bool(self.name or any(self.cards) or self.note or self.refine not in ("", "0")
                    or self.grade not in ("", "0", "N"))


class SlotRules:
    def __init__(self, runtime, values, original):
        self.data = data = runtime.data
        self.data_dir = runtime.data_dir
        self.enchant_tables = {}
        self.enchant_ids = set()
        self.enchant_targets = None
        self.route_cache = {}
        self.original = original
        self.two_handed = {}
        self.ammo_types = {}
        self.level = core._stage17_int(values.get("BaseLv"))
        job = core._character_build_resolve_job_id(values.get("JOB"), data.job_dict)
        self.job_id = job
        ids = [job, *data.job_dict.get(job, {}).get("GetPureJob", [])]
        self.job_names = {data.job_dict.get(i, {}).get("name") for i in ids}
        self.job_names.update(ANCESTORS.get(i) for i in ids)
        self.job_names.discard("")
        left = original.get(LEFT)
        self.dual = bool(core._stage17_int(job) in DUAL_WIELD and left and left.name
                         and RIGHT in core.iteminfo_restriction(self.item(left.name))[1]
                         and not self.blocks_left(left))

    def item(self, name):
        ids = self.data.item_name_index.get(name)
        return self.data.parsed_items[ids[0]] if ids else {}

    def job_allowed(self, item):
        desc = item.get("description") or ()
        text = re.sub(r"\^[0-9a-fA-F]{6}", "", desc if isinstance(desc, str) else "\n".join(desc))
        minimum = re.search(r"要求等級\s*[:：]\s*(\d+)", text)
        if minimum and self.level < int(minimum[1]):
            return False
        jobs = re.search(r"(?:^|\s)裝備\s*[:：]\s*([^\n]+)", text)
        if not jobs or re.search("全職業|所有職業|無限制|全系列|不限", jobs[1]):
            return True
        return any(re.sub(r"[\s。]+|系列|系$|職業$|^進階", "", token) in self.job_names
                   for token in re.split(r"[/、,，或]", jobs[1]))

    def blocks_left(self, gear):
        if not gear or not gear.name:
            return False
        if gear.name not in self.two_handed:
            self.two_handed[gear.name] = any(
                core.stage21_blocks_left_hand(self.data.parsed_items[i], self.data.equipment_data.get(i, ""))
                for i in self.data.item_name_index.get(gear.name, ()))
        return self.two_handed[gear.name]

    def ammo_type(self, gear):
        """Match weapon and ammunition by metadata or the series field, never by name."""
        if not gear or not gear.name:
            return None
        if gear.name not in self.ammo_types:
            kind = None
            for i in self.data.item_name_index.get(gear.name, ()):
                weapon = core.stage21_extract_equipment_meta(self.data.equipment_data.get(i, ""))["weapon_type"]
                if weapon is not None:
                    kind = "箭" if weapon == 11 else "子彈" if weapon in range(17, 22) else None
                    break
            else:
                desc = self.item(gear.name).get("description") or ()
                text = re.sub(r"\^[0-9a-fA-F]{6}", "", desc if isinstance(desc, str) else "\n".join(desc))
                match = re.search(r"(?:^|\s)(?:系列|계열)\s*[:：︰]?\s*(\S+)", text)
                series = match[1] if match else ""
                if series in ("弓", "활", "箭矢", "箭", "화살"):
                    kind = "箭"
                elif series in FIREARMS or series in ("子彈", "彈藥", "탄환", "총알"):
                    kind = "子彈"
            self.ammo_types[gear.name] = kind
        return self.ammo_types[gear.name]

    def ammo_allowed(self, outfit):
        ammo = outfit.get(AMMO)
        if not ammo or not ammo.name:
            return True
        weapon = outfit.get(RIGHT)
        original = self.original.get(RIGHT)
        if ammo == self.original.get(AMMO) and (weapon and weapon.name) == (original and original.name):
            return True
        kind = self.ammo_type(weapon)
        return bool(kind and kind == self.ammo_type(ammo))

    def compatible(self, outfit):
        if not self.ammo_allowed(outfit):
            return False
        left = outfit.get(LEFT)
        if self.blocks_left(left):
            return False
        if left and left.occupied and self.blocks_left(outfit.get(RIGHT)):
            return False
        for group in (HEAD, COSTUME_HEAD):
            for part in group.intersection(outfit):
                occupied = group.intersection(core.iteminfo_restriction(self.item(outfit[part].name))[1])
                if any(outfit[p].name for p in (occupied - {part}).intersection(outfit)):
                    return False
        return True

    @staticmethod
    def costume_stone(part, j, item):
        return bool(item and j in COSTUME_HOLES.get(part, ())
                    and core.iteminfo_restriction(item)[0] != "equipment"
                    and not core.iteminfo_search_slot_error(item, part, f"卡片{j + 1}"))

    @staticmethod
    def card_allowed(part, body, card):
        kind, allowed = core.iteminfo_restriction(card)
        if not body or kind != "card" or core.iteminfo_card_target_part(part, body) not in allowed:
            return False
        if part in ACCESSORIES and not core.iteminfo_restriction(body)[1].issubset(allowed):
            return False
        return not core.iteminfo_search_slot_error(card, part, "卡片", equipped_item=body)

    def load_enchants(self, stop=lambda: False):
        """Resolve each shared EnchantList table once per search, including untyped stones."""
        if self.enchant_targets is not None:
            return
        items = self.data.parsed_items
        self.enchant_targets = {}
        routes = core.build_stage13_enchant_runtime(self.data_dir, items)["routes"]
        for item_id, tables in routes.items():
            if stop():
                return
            if item_id not in items:
                continue
            for table in tables:
                if table in self.enchant_tables:
                    continue
                info = core.get_stage13_enchant_item(self.data_dir, items, item_id, table)
                slots = {s["slot_id"]: s["entries"] for s in info["slots"]}
                order = dict.fromkeys([*info["slot_order"], *slots])
                self.enchant_tables[table] = [(j, slots[j]) for j in order if j in slots and 0 <= j < 4]
                for entries in slots.values():
                    for entry in entries:
                        self.enchant_ids.update(self.data.item_name_index.get(entry["output_name"], ()))
            self.enchant_targets[item_id] = tables

    def enchant_routes(self, gear, *, guaranteed=False, original=None):
        """Each route is an ordered sequence of (zero-based slot, reachable names)."""
        if self.enchant_targets is None:
            try:
                self.load_enchants()
            except OSError:
                return ()
        ids = self.data.item_name_index.get(gear.name)
        if not ids or ids[0] not in self.enchant_targets:
            return ()
        n = int(self.item(gear.name).get("slot", 0))
        grade = core._character_build_grade_index("", gear.grade)
        worn = original.cards if guaranteed and original and gear.name == original.name else ()
        routes = []
        for table in self.enchant_targets[ids[0]]:
            key = table, grade, n, guaranteed, worn
            if key not in self.route_cache:
                route = []
                for j, entries in self.enchant_tables[table]:
                    if j < n:
                        continue
                    grades = {e["grade"] for e in entries if "grade" in e}
                    entries = [e for e in entries if e.get("rate_percent", 100) > 0
                               and (grade not in grades or e.get("grade", grade) == grade)]
                    names = {}
                    if guaranteed:
                        # A stone already on this exact piece needs no roll.
                        if worn and worn[j] and any(e["output_name"] == worn[j] for e in entries):
                            names[worn[j]] = None
                        rolls = [e for e in entries if e.get("type") == "enchant"]
                        certain_roll = (len({e["output_name"] for e in rolls}) == 1
                                        and sum(e.get("rate_percent", 0) for e in rolls) >= 100)
                        entries = [e for e in entries if (e.get("type") == "enchant" and certain_roll)
                                   or (e.get("type") in ("perfect", "upgrade", "perfect_upgrade")
                                       and e.get("rate_percent", 100) >= 100)]
                    # Upgrades must have a reachable starting stone in this same slot.
                    while True:
                        size = len(names)
                        for entry in entries:
                            if entry.get("from_name") and entry["from_name"] not in names:
                                continue
                            name = entry["output_name"]
                            if name in self.data.item_name_index:
                                names[name] = None
                        if len(names) == size:
                            break
                    route.append((j, tuple(names)))
                self.route_cache[key] = tuple(route)
            routes.append(self.route_cache[key])
        return routes

    def existing_enchants(self, gear, n, *, guaranteed=False, original=None):
        for route in self.enchant_routes(gear, guaranteed=guaranteed, original=original):
            outputs = dict(route)
            if any(name and name not in outputs.get(j, ()) for j, name in enumerate(gear.cards[n:], n)):
                continue
            filled = [bool(gear.cards[j]) for j, _ in route]
            if filled == sorted(filled, reverse=True):
                return True
        return False

    def valid(self, part, gear):
        original = self.original[part]
        # Random effects belong to the original item, even when only a card changes.
        if gear.name != original.name and (gear.note.strip() or gear.lines):
            return False
        if gear.name == original.name and gear.note != original.note:
            return False
        if part in COSTUME_HOLES:
            if gear.name != original.name:
                body = self.item(gear.name)
                if (not body or not self.job_allowed(body)
                        or core.iteminfo_search_slot_error(body, part)):
                    return False
            for j, name in enumerate(gear.cards):
                if j not in COSTUME_HOLES[part]:
                    if name != original.cards[j]:
                        return False
                elif name and not self.costume_stone(part, j, self.item(name)):
                    return False
            return True
        if not gear.name:
            return not any(gear.cards)
        body = self.item(gear.name)
        if not body or core.iteminfo_search_slot_error(body, part):
            return False
        if part == LEFT:
            for i in self.data.item_name_index[gear.name]:
                native = core.iteminfo_restriction(self.data.parsed_items[i])[1]
                meta = core.stage21_extract_equipment_meta(self.data.equipment_data.get(i, ""))
                if RIGHT in native or meta["equip_type"] in ("Mweapon", "Rweapon"):
                    if not self.dual or self.blocks_left(gear):
                        return False
                elif LEFT not in native:
                    return False
        if gear.name != original.name and not self.job_allowed(body):
            return False
        n = int(body.get("slot", 0))
        if any(name and not self.card_allowed(part, body, self.item(name)) for name in gear.cards[:n]):
            return False
        if any(gear.cards[n:]):
            unchanged = gear.name == original.name and gear.cards[n:] == original.cards[n:]
            needs_route = not unchanged or part in ACCESSORIES
            for name in gear.cards[n:]:
                if name:
                    stone = self.item(name)
                    if not stone or core.iteminfo_slot_error(stone, part, "卡片", equipped_item=body):
                        return False
                    # Some enchant stones are tagged as cards. Only a verified route
                    # can authorize such an entry beyond the actual card count.
                    needs_route |= core.iteminfo_restriction(stone)[0] == "card"
            if needs_route and not self.existing_enchants(gear, n):
                return False
        return True
