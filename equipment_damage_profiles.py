"""Reference effects for the damage planner, independent of skill and target."""
import hashlib
import json
import re
import sqlite3

import ro_core as core
from equipment_damage_rules import limit_level


SLOTS = {**core.STAGE21_9_FUNCTION_MAPS["equip_sitetype"], 41: "服飾頭上", 42: "服飾頭中",
         43: "服飾頭下", 44: "服飾斗篷", 110: "投擲物品"}
STAT_CALL = re.compile(r"\bget\s*\(\s*(\d+)\s*\)")
STAT_VARIABLE = re.compile(r"\b(?:base_equip|base|job|equip|total|skill_focus)_[A-Z]+\b")
LEVEL_CALL = re.compile(r"Get(Refine|EquipGrade)Level\s*\(\s*(GetLocation|\d+)")
MEMBER_CALL = re.compile(r"Get(?:Location|ItemIDLocation|WeaponClass|EquipWeaponLv|EquipArmorLv)\s*\(")
JOB_CALL = re.compile(r"\b(?:get\s*\(\s*19\s*\)|(?:GetPureJob|CheckJobGroup2)\s*\(|job_idcore\b)")
PROFILE_VERSION = 3


def canonical(value):
    if isinstance(value, dict):
        return {repr(k): canonical(v) for k, v in value.items()}
    if isinstance(value, (set, frozenset)):
        return sorted(map(canonical, value), key=repr)
    if isinstance(value, (list, tuple)):
        return list(map(canonical, value))
    return value


class ProfileCache:
    """Only store raw parsed bonuses, never rankings, loadouts or character data."""
    def __init__(self, path):
        self.path = path
        self.db = None
        self.hits = 0

    def open(self, issue):
        self.issue = issue
        try:
            self.db = sqlite3.connect(self.path, timeout=1)
            self.db.execute("PRAGMA trusted_schema=OFF")
            self.db.execute("""CREATE TABLE IF NOT EXISTS damage_effects (
                id INTEGER PRIMARY KEY, revision BLOB NOT NULL, payload TEXT NOT NULL, checksum BLOB NOT NULL)""")
            return {i: (revision, payload, checksum) for i, revision, payload, checksum in
                    self.db.execute("SELECT id, revision, payload, checksum FROM damage_effects")}
        except sqlite3.Error as exc:
            self.fallback(exc)
            return {}

    def store(self, rows):
        if self.db is None or not rows:
            return
        try:
            with self.db:
                self.db.executemany("INSERT OR REPLACE INTO damage_effects VALUES (?,?,?,?)", rows)
        except sqlite3.Error as exc:
            self.fallback(exc)

    def fallback(self, exc):
        self.close()
        self.issue(f"無法使用本機快取，改用記憶體計算。{exc}")

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None


def combo_slots(data, members, owners):
    """Supply real member IDs to scripts that inspect the other equipped slots."""
    locations = {}
    equipment = {}
    candidates = []
    for item_id in members:
        kind, parts = core.iteminfo_restriction(data.parsed_items[item_id])
        slots = [slot for slot, part in SLOTS.items() if part in parts]
        if slots:
            candidates.append((len(slots), item_id, kind, slots))
    for _, item_id, kind, slots in sorted(candidates):
        if kind == "equipment":
            slot = next((s for s in slots if s not in equipment), slots[0])
            equipment[slot] = item_id
        else:
            slot = slots[0]
        locations[item_id] = slot
    # Match the core's weapon-first owner order for GetLocation().
    owner = min(owners & members, key=lambda i: (locations.get(i) != 4, i), default=None)
    return locations.get(owner, 4), equipment


def reference_effects(runtime, context, levels, cache, stop, progress, issue, combo_members, combo_owners,
                      build, job_blocks):
    """Yield (ID, effect totals). Reparse only blocks whose inputs changed."""
    data = runtime.data
    deps = runtime.core.dependencies
    # Use the same base stats as the full calculation. get(35) reads pure INT,
    # whereas total_INT may also include job and equipment stat bonuses.
    request = core.character_build_to_equipment_request(build, data=data, **context)
    request = core.normalize_weapon_slots(request, data)
    initial = core.CalculationContext()
    initial.include_job_bonus = build.combat_state.get("include_job_bonus", True)
    core.precompute_base_equipment_stats(request, data, context=initial, dependencies=deps)
    reference, variables = request.get_values, initial.variables
    lineage = initial.pure_jobs
    job_revision = repr((reference.get(19), lineage, variables["job_idcore"])).encode()
    slot_levels = {i: limit_level(p, (14, "A")) for i, p in SLOTS.items()}
    for p, level in levels.items():
        slot_levels[context["refine_parts"][p]["slot"]] = level
    refines = {i: level[0] for i, level in slot_levels.items()}
    grades = {i: core._character_build_grade_index(SLOTS.get(i, ""), level[1], context.get("grade_index_maps"))
              for i, level in slot_levels.items()}
    shared = (PROFILE_VERSION, core.RO_CORE_VERSION, deps.values,
              data.unit_map, data.size_map, data.effect_map)
    digest = hashlib.sha256(json.dumps(canonical(shared), sort_keys=True, default=str).encode())
    old = cache.open(issue)
    pending = []
    total = len(data.equipment_data)
    for pos, (i, block) in enumerate(data.equipment_data.items()):
        if stop():
            return
        if pos % 512 == 0:
            progress(0, f"解析裝備效果 {pos:,} / {total:,}　已沿用 {cache.hits:,} 筆")
        parts = core.iteminfo_restriction(data.parsed_items.get(i, {}))[1]
        slot = next((j for j, part in SLOTS.items() if part in parts), 4)
        key = digest.copy()
        key.update(block.encode())
        # Cache only by the character inputs actually read by this script.
        for gid in STAT_CALL.findall(block):
            key.update(f"|get({gid})={reference.get(int(gid), 0)}".encode())
        for name in STAT_VARIABLE.findall(block):
            key.update(f"|{name}={variables.get(name, 0)}".encode())
        if JOB_CALL.search(block):
            job_blocks.add(i)
            key.update(job_revision)
        equipment = {}
        if i in combo_members and MEMBER_CALL.search(block):
            slot, equipment = combo_slots(data, combo_members[i], combo_owners[i])
            key.update(b"|combo-slots")
            for location, item_id in equipment.items():
                key.update(f"|{location}:{item_id}:".encode())
                key.update(data.equipment_data.get(item_id, "").encode())
            key.update(repr(data.stat_name_sets).encode())
        key.update(f"|slot={slot}".encode())
        for getter, target in LEVEL_CALL.findall(block):
            j = slot if target == "GetLocation" else int(target)
            value = (grades if getter == "EquipGrade" else refines).get(j, 0)
            key.update(f"|{getter}:{j}:{value}".encode())
        revision = key.digest()
        saved = old.get(i)
        if saved and saved[0] == revision and isinstance(saved[1], str) and (
                hashlib.sha256(saved[1].encode()).digest() == saved[2]):
            try:
                totals = json.loads(saved[1])
            except ValueError:
                pass
            else:
                cache.hits += 1
                yield i, totals
                continue
        try:
            ctx = core.CalculationContext(slot_grades=grades.copy(), slot_item_id_map={slot: i},
                                          variables=variables.copy(), pure_jobs=lineage)
            if equipment:
                request = core.EquipmentEffectRequest(slots=[
                    core.EquipmentSlotInput(SLOTS[j], j, data.parsed_items[item_id]["name"], grades[j])
                    for j, item_id in equipment.items()])
                core._prepare_equipment_context(request, data, ctx)
                ctx.slot_grades.update(grades)
            lines = core.parse_lua_effects_with_variables(
                block, refines.copy(), reference.copy(), ctx.slot_grades, data.unit_map, data.size_map,
                data.effect_map, hide_unrecognized=True, current_location_slot=slot, context=ctx,
                dependencies=core.fork_core_dependencies(deps))
            totals = []
            for (label, unit), entries in core.add_effect_lines({}, lines, "").items():
                value = None
                for n, _ in entries:
                    value = core._combine_effect_value(label, unit, value, n)
                if value is not None:
                    totals.append((label, unit, value))
            payload = json.dumps(totals, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        except (ArithmeticError, KeyError, IndexError, TypeError, ValueError) as exc:
            issue(f"物品 {i} 無法解析參考效果。{exc}")
            yield i, ()
            continue
        pending.append((i, revision, payload, hashlib.sha256(payload.encode()).digest()))
        if len(pending) >= 512:
            cache.store(pending)
            pending.clear()
        yield i, totals
    cache.store(pending)


class DamageFactors:
    """Use the same categories for reference scores and verified loadouts."""
    def __init__(self, runtime, build, mode):
        values = build.values
        state = build.combat_state
        skill_id = state.get("skill_id") or core._character_build_find_skill_id(
            values.get("skill_name"), runtime.data.skill_map)
        try:
            row = (core.stage17_get_skill_row(runtime.data_dir, skill_id) or {}) if skill_id else {}
        except OSError:
            row = {}
        self.skill_row = row
        self.skill = row.get("Name") or values.get("skill_name")
        self.magic = row.get("attack_type") == "magic" if mode == "auto" else mode == "magic"
        self.bypass_def = not self.magic and core._stage17_int(row.get("half_bypass_def")) == 1
        self.bypass_res = not self.magic and core._stage17_int(row.get("half_bypass_res")) == 1
        ranged = core._stage17_int(row.get("Rangedamage")) == 1 if mode == "auto" else mode == "ranged"
        self.critical = not self.magic and core._stage17_number(row.get("Critical_hit"), 0) > 0
        manual = None if state.get("attack_element_auto") else state.get("attack_element")
        self.element = core._stage17_int(row.get("element") if manual is None else manual)
        self.attack = "魔法" if self.magic else ("遠距離物理" if ranged else "近距離物理")
        # Full size/class bonuses normally expand to one row per target in Lua.
        # Selecting just the matching row counts the bonus once. Also accept
        # explicit universal labels in custom data that hasn't been expanded.
        damage_type = "魔法" if self.magic else "物理"
        self.universal_labels = {
            "size": (f"對 全體型 敵人的{damage_type}傷害",),
            "class": (f"對 全階級 階級的{damage_type}傷害", f"對 全階級 的{damage_type}傷害"),
        }
        self.targets = (
            ("Race", core._stage17_int(values.get("race")), 9999),
            ("size", core._stage17_int(values.get("size"), 1), None),
            ("class", core._stage17_int(values.get("class")), None),
            ("element", core._stage17_int(values.get("element")), 10),
        )
        maps = core.CORE_STATIC_DEPENDENCY_VALUES
        target_labels = tuple(f"{label}（{maps[key.lower() + '_map'].get(index, index)}）"
                              for label, (key, index, _) in zip(("種族", "體型", "階級", "目標屬性"), self.targets))
        attack_label = f"魔法屬性（{maps['element_map'].get(self.element, self.element)}）" if self.magic else self.attack
        self.labels = (("MATK%", "S.MATK") if self.magic else ("ATK%", "P.ATK")) + (
            *target_labels, attack_label, "技能（裝備段）", "技能（技能段）")
        if self.critical:
            self.labels += ("爆擊傷害", "C.RATE")
        self.labels += ("破防（MDEF）", "無視抗性（MRES）") if self.magic else (
            "破防（DEF）", "無視抗性（RES）")

    def raw_penetration(self, effects):
        return core.stage17_raw_penetration(effects, self.targets[0][1], self.targets[2][1], magic=self.magic)

    def __call__(self, effects):
        def bonus(category, index, universal=None):
            key = ("MD_" if self.magic else "D_") + category
            value = core._stage17_effect_multiplier(effects, key, index)
            if universal is not None and core._stage17_int(index) != universal:
                value += core._stage17_effect_multiplier(effects, key, universal)
            for label in self.universal_labels.get(category, ()):
                value += core._stage17_sum_effect(effects, label, "%")
            return value

        def stat(label):
            return sum(core._stage17_sum_effect(effects, label, unit) for unit in ("", "%"))

        factors = (stat(self.labels[0]), stat(self.labels[1]),
                   *(bonus(*target) for target in self.targets),
                   bonus("Damage", self.element, 10) if self.magic else stat(self.attack + "傷害"),
                   core._stage17_sum_skill_effect(effects, self.skill, "傷害(裝備段)") if self.skill else 0,
                   core._stage17_sum_skill_effect(effects, self.skill, "傷害(技能段)") if self.skill else 0)
        if self.critical:
            factors += (stat("爆擊傷害"), stat("C.RATE"))
        defense, resistance = self.raw_penetration(effects)
        return factors + (0 if self.bypass_def else defense, 0 if self.bypass_res else resistance)
