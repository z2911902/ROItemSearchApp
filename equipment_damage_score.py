"""Desktop damage-bonus planner. Only the effect engine scores the final loadouts."""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass, replace
from heapq import nlargest
from itertools import chain, combinations, product
from math import prod, sqrt
import os
from pathlib import Path
from time import monotonic

import ro_core as core
from equipment_damage_profiles import DamageFactors, ProfileCache, reference_effects
from equipment_damage_triggers import TriggerIndex
from equipment_damage_progress import SearchForecast
from equipment_damage_rules import (AMMO, COSTUME_HEAD, COSTUME_HOLES, HEAD, LEFT, RIGHT, Gear, Scope,
                                    SlotRules, limit_level, no_levels)


def worker_limit():
    """Use the count available to this process on Python 3.13 and newer."""
    return max(1, getattr(os, "process_cpu_count", os.cpu_count)() or 1)


def process_limit():
    """Leave two logical CPUs free within the Windows process pool limit."""
    available = max(1, worker_limit() - 2)
    return min(61, available) if os.name == "nt" else available


def damage_score(factors):
    """One point per applicable percentage point, including penalties."""
    return sum(factors)


def capped_factors(values):
    """Keep raw contributions until we know the entire combination."""
    return (*values[:-2], *core.stage17_cap_penetration(*values[-2:]))


@dataclass(frozen=True)
class DamageTarget:
    center: int
    tolerance: int

    def __post_init__(self):
        if min(self.center, self.tolerance) < 0:
            raise ValueError("目標傷害和容許誤差不可為負數。")

    def contains(self, damage):
        return damage is not None and abs(damage - self.center) <= self.tolerance

    @property
    def upper(self):
        return self.center + self.tolerance

    def __str__(self):
        return f"{max(0, self.center - self.tolerance):,}～{self.upper:,}"


class DamageFit:
    """Online least squares for pruning only. Final admission always uses verified hits."""
    def __init__(self):
        self.count = 0
        self.x = self.y = self.xx = self.xy = 0.

    def add(self, plan):
        if plan.damage_max is None:
            return
        self.count += 1
        dx = plan.score - self.x
        self.x += dx / self.count
        self.y += (plan.damage_max - self.y) / self.count
        self.xx += dx * (plan.score - self.x)
        self.xy += dx * (plan.damage_max - self.y)

    def predict(self, score):
        if self.xx > 0 and self.xy > 0:
            return self.y + (score - self.x) * self.xy / self.xx


def damage_groups(plans, limit):
    """Keep all alternatives for selected maxima, even after the last group opens."""
    groups = {}
    unscored = []
    for plan in plans:
        if plan.damage_max is None:
            if len(unscored) < limit:
                unscored.append([plan])
        elif plan.damage_max in groups or len(groups) < limit:
            groups.setdefault(plan.damage_max, []).append(plan)
    # Preserve the score-only workflow when the skill has no damage formula.
    return list(groups.values()) or unscored


@dataclass(frozen=True)
class TimingGoal:
    title: str
    skill: str
    fields: tuple
    required: float
    preference: str = ""

    @property
    def fixed(self):
        return "fixed_cast_flat_seconds" in self.fields

    def remaining(self, delta, fixed_percent=0):
        value = self.required + delta
        if self.fixed:
            # Same order as Stage24: subtract seconds, then apply one percentage.
            value *= max(0., 1 + fixed_percent / 100)
        return max(0., round(value, 9))


@dataclass(frozen=True)
class SearchLimits:
    cooldown: bool = False
    post_delay: bool = False
    variable_cast: bool = False
    extra_skill_id: int | None = None
    extra_level: int = 1
    fixed_cast: bool = False
    post_delay_target: float = 100
    variable_cast_target: float = 100
    defense_min: float | None = None
    resistance_min: float | None = None

    @property
    def penetration_goals(self):
        return tuple((index, title, minimum) for index, title, minimum in (
            (0, "破防", self.defense_min), (1, "無視抗性", self.resistance_min))
            if minimum is not None)

    def __post_init__(self):
        if not all(0 <= value <= 100 for value in (self.post_delay_target, self.variable_cast_target)):
            raise ValueError("共延與變詠的減少目標須介於 0% 至 100%。")
        if self.defense_min is not None and not 0 <= self.defense_min <= 100:
            raise ValueError("破防門檻須介於 0% 至 100%。")
        if self.resistance_min is not None and not 0 <= self.resistance_min <= 50:
            raise ValueError("無視抗性門檻須介於 0% 至 50%。")

    def resolve(self, runtime, build, factors):
        goals = []

        def add_skill(row, level, cooldown, fixed=False):
            name = row.get("Name")
            if not name or level < 1:
                raise ValueError("請選擇有時間資料的技能，並設定有效的技能等級。")
            timing = core.calculate_stage23_skill_timing(
                data_dir=runtime.data_dir, skill_row=row, skill_level=level,
                effect_dict={}, total_dex=0, total_int=0)
            if not timing["available"]:
                raise ValueError(f"無法確認【{name}】的技能時間。{timing['message']}")
            if cooldown:
                goal = TimingGoal(f"【{name}】Lv.{level} 冷卻", name,
                                  ("skill_cooldown_flat_seconds",), timing["raw"]["cooldown_seconds"])
                if goal not in goals:
                    goals.append(goal)
            if fixed:
                goals.append(TimingGoal(f"【{name}】Lv.{level} 固定詠唱", name,
                                        ("fixed_cast_flat_seconds", "skill_fixed_cast_flat_seconds"),
                                        timing["raw"]["fixed_cast_seconds"]))

        if self.cooldown or self.fixed_cast:
            add_skill(factors.skill_row, core._stage17_int(build.combat_state.get("skill_level"), 1),
                      self.cooldown, self.fixed_cast)
        if self.post_delay:
            goals.append(TimingGoal("技能後延遲（共延）", "", ("global_post_delay_percent",),
                                    self.post_delay_target, "共延"))
        if self.variable_cast:
            name = factors.skill or ""
            fields = ("variable_cast_percent",) + (("skill_variable_cast_percent",) if name else ())
            goals.append(TimingGoal(f"【{name}】變動詠唱" if name else "變動詠唱", name, fields,
                                    self.variable_cast_target, "變詠"))
        if self.extra_skill_id is not None:
            try:
                row = core.stage17_get_skill_row(runtime.data_dir, self.extra_skill_id)
            except OSError as exc:
                raise ValueError("無法讀取指定技能資料。") from exc
            add_skill(row or {}, self.extra_level, cooldown=True)
        return tuple(goals)


# Keep existing callers that only configure skill timing compatible.
TimingLimits = SearchLimits


@dataclass
class EnchantPackage:
    """A compact Cartesian product per route. Each row is one complete loadout."""
    part: str
    gear: Gear
    routes: tuple
    base: tuple
    stones: dict
    bonuses: tuple
    best: tuple = ()

    @property
    def base_score(self):
        return damage_score(capped_factors(self.base))

    @property
    def count(self):
        return sum(prod(len(names) for _, names in route) for route in self.routes)

    def calculate(self, choice):
        totals = list(self.base)
        names = {name for _, name in choice}
        for _, name in choice:
            for j, value in enumerate(self.stones[name]):
                totals[j] += value
        members = damage_score(capped_factors(totals))
        for required, factors in self.bonuses:
            if required <= names:
                for j, value in enumerate(factors):
                    totals[j] += value
        result = capped_factors(totals)
        return result, damage_score(result) - members

    def page(self, offset, limit=200):
        # Mixed-radix indexing avoids expanding preceding pages in the GUI.
        for route in self.routes:
            count = prod(len(names) for _, names in route)
            if offset >= count:
                offset -= count
                continue
            for index in range(offset, count):
                choice = []
                for j, names in reversed(route):
                    index, k = divmod(index, len(names))
                    choice.append((j, names[k]))
                choice = tuple(reversed(choice))
                yield choice, *self.calculate(choice)
                limit -= 1
                if not limit:
                    return
            offset = 0


@dataclass(frozen=True)
class PartScore:
    body: float = 0
    cards: float = 0
    enchants: float = 0
    notes: float = 0

    @property
    def total(self):
        return self.body + self.cards + self.enchants + self.notes


@dataclass(frozen=True)
class Plan:
    changes: dict
    factors: tuple
    combos: tuple
    warnings: tuple
    timing: tuple = ()
    gaps: tuple = ()
    fixed_percent: float = 0
    eligible: bool = True
    combo_score: float = 0
    damage_min: int | None = None
    damage_max: int | None = None
    damage_error: str = ""
    enchant_scores: tuple = ()
    notes: tuple = ()
    magic_stats: tuple = ()
    part_scores: tuple = ()
    magic_base: float = 0
    trait_attack: float = 0
    triggers: tuple = ()
    steady_max: int | None = None
    steady_min: int | None = None
    selected_scores: tuple = ()
    penetration: tuple = ()

    @property
    def mean_score(self):
        return sum(n for _, n in self.selected_scores) / len(self.selected_scores) if self.selected_scores else 0.

    @property
    def score_spread(self):
        if len(self.selected_scores) < 2:
            return 0.
        mean = self.mean_score
        return sqrt(sum((n - mean) ** 2 for _, n in self.selected_scores) / len(self.selected_scores))

    @property
    def score(self):
        return damage_score(self.factors)

    @property
    def member_score(self):
        return self.score - self.combo_score


@dataclass(frozen=True)
class LiveComparison:
    stage: str
    plan: Plan
    baseline: Plan
    previous: Plan
    changed: tuple
    count: int
    verified: int
    trial: bool = False
    pending_parts: tuple = ()


class DamageSearch:
    """Search legal loadouts using the shared game core and additive scores."""
    WIDTH = 8
    FINALISTS = 40

    def __init__(self, runtime, build, context, parts, levels, lines, mode="auto", cache=None,
                 limits=SearchLimits(), attack_triggers=None, workers=1, strategy="smart",
                 trigger_mode="current", trigger_rows=None, guaranteed_enchants=False, multicore=False,
                 damage_target=None):
        self.damage_target = damage_target
        self.fit = DamageFit()
        self.base_power = None
        self.multicore = multicore
        self.guaranteed_enchants = guaranteed_enchants
        if trigger_mode not in ("off", "current", "all"):
            raise ValueError("不支援的觸發模式")
        self.trigger_mode, self.trigger_rows = trigger_mode, trigger_rows
        self.strategy = strategy
        self.shortlist, self.rounds = {"fast": (8, 2), "smart": (50, 3), "deep": (100, 5)}[strategy]
        self.context, self.parts = context, parts
        self.head_conflicts = {}
        for group in (HEAD, COSTUME_HEAD):
            selected = {p for p in group.intersection(parts) if parts[p].body}
            for part in selected:
                if len(selected) > 1:
                    self.head_conflicts[part] = selected - {part}
        self.workers = max(1, min(process_limit() if multicore else worker_limit(), int(workers)))
        self.batch_width = 1
        self.worker_update = None
        self.executor = None
        self.preview = None
        self._previous = None
        self._next_trial = self._next_candidate = 0.
        self._focus = None
        self.attack_triggers = dict(attack_triggers or {})
        self.items = runtime.data.parsed_items
        self.index = defaultdict(list)
        for i, item in self.items.items():
            self.index[item["name"]].append(i)
        data = replace(runtime.data, item_name_index=self.index)
        self.runtime = replace(runtime, data=data)
        self.cache = cache or ProfileCache(Path(runtime.data_dir) / "equipment_damage_profiles.sqlite3")
        self.saved_gear = {p: Gear.read(build.values, p, lines.get(p)) for p in context["refine_parts"]}
        # Normalize even locked slots. Other items and sets can read their levels.
        values = build.values.copy()
        for p, info in context["refine_parts"].items():
            if no_levels(p, info):
                values[p], values[p + "_階級"] = "0", "N"
        self.project = replace(build, values=values)
        self.original = {p: Gear.read(values, p, lines.get(p)) for p in context["refine_parts"]}
        self.rules = SlotRules(self.runtime, build.values, self.original)
        self.base = self.original.copy()
        self.levels = {}
        for p, info in context["refine_parts"].items():
            if info.get("type", "裝備") not in ("裝備", "影子", "服飾"):
                continue
            gear = self.original[p]
            editable = p in parts and parts[p].body
            level = levels.get(p, gear.default_level(p)) if editable or not gear.name else (
                core._stage17_int(gear.refine), gear.grade)
            self.levels[p] = limit_level(p, level, info)
            if editable and gear.name:
                self.base[p] = gear.at_level(self.levels[p])
        self.mode = mode
        self.limits = limits
        self.penetration_goals = limits.penetration_goals
        self.priority = None
        self.count = 0
        self.cancelled = False
        self.baseline = None
        self.best = []
        self.issues = []
        self.combo_members = {}
        self.combo_owners = defaultdict(set)
        self.set_groups = []
        self.joined_groups = []
        self.catalog_breakdown = {}
        self.job_blocks = set()
        self.member_combos = defaultdict(set)
        self.candidates = defaultdict(list)
        self.vectors = {}
        self.note_estimates = {}
        self.fixed_percentages = {}
        self.catalog = []
        self.packages = {}
        self.allowed_stones = {}
        self.bodies_by_part = {}
        self.placements = defaultdict(list)
        self.socket_bodies = defaultdict(dict)
        self.card_pools = {}
        self.stone_slots = defaultdict(list)
        self.enchant_carriers = defaultdict(list)
        self.enchant_pools = {}
        self._gear_ids = {}
        self._verified = {}
        self.forecast = None

    def issue(self, message):
        if len(self.issues) < 6 and message not in self.issues:
            self.issues.append(message)

    def prepare_context(self):
        self.factors = DamageFactors(self.runtime, self.project, self.mode)
        magic = self.factors.magic
        self.defense = core._stage17_int(self.project.values.get("mdef" if magic else "def"))
        self.resistance = core._stage17_int(self.project.values.get("mres" if magic else "res"))
        self.def_multiplier = core.stage17_calc_final_mdef_damage if magic else core.stage17_calc_final_def_damage
        self.labels, self.attack = self.factors.labels, self.factors.attack
        self.stat_labels = ("INT", "DEX", "SPL", "CON", "MATK") if self.factors.magic else ()
        self.goals = self.limits.resolve(self.runtime, self.project, self.factors)
        # Skills that move DEF into flat damage reduction still have a real
        # gear penetration total, but that total is worth no damage points.
        self.track_defense = self.factors.bypass_def and self.limits.defense_min is not None
        self.stat_start = len(self.labels) + len(self.goals) + int(self.track_defense)
        self.timing_skills = {goal.skill for goal in self.goals}
        self.required = tuple(i for i, goal in enumerate(self.goals) if not goal.preference)
        self.required += tuple(range(len(self.goals), len(self.goals) + len(self.penetration_goals)))
        self.preferred = tuple(i for i, goal in enumerate(self.goals) if goal.preference)
        self.triggers = TriggerIndex(self, self.trigger_rows)

    def prepare_scores(self):
        blocks = self.runtime.data.equipment_data
        ids = self.items.keys() & blocks.keys()
        for i in sorted(ids):
            if self.stop():
                return
            for combo in core.extract_combi_ids(blocks[i]):
                self.combo_owners[combo].add(i)
                if combo in self.combo_members:
                    continue
                members = core.extract_combo_items(blocks.get(combo, ""))
                if members and members.issubset(self.items):
                    self.combo_members[combo] = members
                    for member in members:
                        self.member_combos[member].add(combo)

        self.progress(0, "讀取附魔洞位與升階資料")
        try:
            self.rules.load_enchants(self.stop)
        except OSError as exc:
            self.issue(f"無法讀取附魔資料，略過新附魔。{exc}")
        # Some items only appear in a set and have no individual script.
        stone_fields = [(p, j) for p, scope in self.parts.items()
                        for j in COSTUME_HOLES.get(p, ()) if scope.holes[j]]
        enchant_targets = self.rules.enchant_targets or {}
        for i in sorted(ids.union(self.member_combos, enchant_targets, self.triggers.ids)):
            kind, targets = core.iteminfo_restriction(self.items[i])
            if i not in ids and i in enchant_targets and kind == "equipment":
                self.catalog.append((0, "裝備", i, self.items[i]["name"], (0.,) * len(self.labels)))
            for part in targets:
                self.candidates[part, kind].append(i)
            if kind != "equipment":
                for part, j in stone_fields:
                    if self.rules.costume_stone(part, j, self.items[i]):
                        self.stone_slots[i].append((part, j))
                        self.candidates[part, j].append(self.items[i]["name"])
        for i, totals in reference_effects(self.runtime, self.context, self.levels, self.cache,
                                           self.stop, self.progress, self.issue,
                                           self.combo_members, self.combo_owners, self.project, self.job_blocks):
            if self.preview and monotonic() >= self._next_candidate and i in self.items:
                self.progress(0, f"解析裝備效果　{self.items[i]['name']}")
                self._next_candidate = monotonic() + .25
            effects = {(label, unit): [(value, "")] for label, unit, value in totals}
            factors = self.factors(effects)
            modifiers, fixed_percent = self.estimate_modifiers(effects)
            if fixed_percent:
                self.fixed_percentages[i] = fixed_percent
            vector = factors + modifiers + self.magic_stats(effects)
            self.vectors[i] = tuple((j, n) for j, n in enumerate(vector) if n)
            if i in self.combo_members:
                # The raw vector is only the incremental bonus. Expand the set
                # after every member has been parsed, regardless of file order.
                continue
            if i in self.items:
                category = core.iteminfo_restriction(self.items[i])[0]
                if i in self.stone_slots:
                    kind = "服飾石"
                elif i in self.rules.enchant_ids or category == "enchant":
                    kind = "附魔"
                elif category in ("equipment", "card"):
                    kind = "裝備" if category == "equipment" else "卡片"
                else:
                    continue
                name = self.items[i]["name"]
            else:
                continue
            effective = capped_factors(factors)
            self.catalog.append((damage_score(effective), kind, i, name, effective))
        if self.stop():
            return
        self.progress(0, "加總套裝成員與搭配後的生效加成")
        for combo, members in self.combo_members.items():
            if self.stop():
                return
            active = self.active_combos(members)
            if combo not in active:
                continue
            totals = [0.] * len(self.labels)
            self.add_damage(totals, members)
            member_score = damage_score(capped_factors(totals))
            self.add_damage(totals, active)
            totals = capped_factors(totals)
            total = damage_score(totals)
            self.catalog_breakdown[combo] = member_score, total - member_score
            if self.job_blocks.intersection(members) or self.job_blocks.intersection(active):
                self.job_blocks.add(combo)
            self.catalog.append((total, "套裝", combo, self.combo_name(combo), tuple(totals)))
        self.catalog.sort(key=lambda row: (-row[0], row[2]))

    def add_damage(self, totals, ids):
        for i in ids:
            for j, value in self.vectors.get(i, ()):
                if j < len(totals):
                    totals[j] += value

    def active_combos(self, present):
        # A set may be declared on multiple members or contain a smaller set.
        # The core executes each matching ID once if an owner is equipped.
        return {c for i in present for c in self.member_combos.get(i, ())
                if self.combo_members[c] <= present and not self.combo_owners[c].isdisjoint(present)}

    def combo_name(self, i):
        ids = self.combo_members.get(i) or core.extract_combo_items(self.runtime.data.equipment_data.get(i, ""))
        return " ＋ ".join(self.items.get(j, {}).get("name", str(j)) for j in sorted(ids))

    def valid(self, part, gear):
        scope = self.parts.get(part)
        if gear.name != self.original[part].name and not (scope and scope.body):
            return False
        # A shared headpiece would prevent another selected slot from getting
        # its own replacement. Reject it before pruning the other candidates.
        if part in self.head_conflicts and gear.name and gear.name != self.original[part].name:
            positions = core.iteminfo_restriction(self.rules.item(gear.name))[1]
            if self.head_conflicts[part].intersection(positions):
                return False
        if scope and part not in COSTUME_HOLES and gear.name:
            original = self.original[part]
            n = int(self.rules.item(gear.name).get("slot", 0))
            for j, name in enumerate(gear.cards[n:], n):
                if name and (not scope.enchants or not scope.holes[j]):
                    if gear.name != original.name or name != original.cards[j]:
                        return False
            if self.guaranteed_enchants and any(gear.cards[n:]) and (
                    gear.name != original.name or gear.cards[n:] != original.cards[n:]):
                if not self.rules.existing_enchants(gear, n, guaranteed=True, original=original):
                    return False
        return self.rules.valid(part, gear)

    def replaced(self, part, gear):
        """A level change or clearing an old socket alone is not a replacement."""
        old, scope = self.original[part], self.parts[part]
        if scope.body:
            return bool(gear.name and gear.name != old.name)
        return any(allowed and name and name != old.cards[j]
                   for j, (allowed, name) in enumerate(zip(scope.holes, gear.cards)))

    def missing_parts(self, changes):
        """Each selected slot needs its own replacement, subject to weapon rules."""
        weapon = changes.get(RIGHT, self.original.get(RIGHT))
        missing = set()
        for part, scope in self.parts.items():
            if not scope.body and not any(scope.holes):
                continue
            if part == AMMO and not self.rules.ammo_type(weapon):
                continue
            if part == LEFT and scope.body and RIGHT in self.parts and self.rules.blocks_left(weapon):
                continue
            if part in changes and self.replaced(part, changes[part]):
                continue
            missing.add(part)
        return missing

    def bodies(self, part, scope):
        base = self.base[part]
        for i in self.index.get(base.name, ()):
            yield i, base
        if not scope.body:
            return
        ids = self.candidates[part, "equipment"]
        if part == LEFT and self.rules.dual:
            ids = chain(ids, self.candidates[RIGHT, "equipment"])
        # Locked card slots stay fixed. A body-specific enchant cannot be transferred.
        n = int(self.rules.item(base.name).get("slot", 0))
        cards = tuple(c if j < n and not scope.holes[j] else "" for j, c in enumerate(base.cards))
        if part in COSTUME_HOLES:
            cards = base.cards
        for i in ids:
            if self.stop():
                return
            name = self.items[i]["name"]
            if name != base.name:
                yield i, Gear(name, cards, "", "", "N").at_level(self.levels[part])

    def cards_for(self, part, gear):
        body = self.rules.item(gear.name)
        key = part, core.iteminfo_restriction(body)[1]
        if key not in self.card_pools:
            target = core.iteminfo_card_target_part(part, body)
            self.card_pools[key] = tuple(self.items[i]["name"] for i in self.candidates[target, "card"]
                                         if self.rules.card_allowed(part, body, self.items[i]))
        return self.card_pools[key]

    def prepare_choices(self):
        # Process ammo last even when the user selects it before the weapon.
        for part in sorted(self.parts, key=lambda p: p == AMMO):
            scope = self.parts[part]
            if self.stop():
                return
            if part == AMMO:
                weapons = self.bodies_by_part.get(RIGHT, ())
                allowed = {self.rules.ammo_type(w) for w in (*weapons, self.base.get(RIGHT))} - {None}
                if not allowed:
                    self.bodies_by_part[part] = ()
                    continue
            self.progress(0, f"檢查部位與卡槽　{part}")
            bodies = {}
            for i, gear in self.bodies(part, scope):
                if part == AMMO and self.rules.ammo_type(gear) not in allowed:
                    continue
                if not self.valid(part, gear):
                    continue
                bodies[gear.name] = gear
                self.placements[i].append((part, gear))
            self.bodies_by_part[part] = tuple(bodies.values())
            if part not in COSTUME_HOLES and scope.enchants and any(scope.holes):
                for gear in bodies.values():
                    for route in self.complete_routes(part, gear, scope):
                        for j, names in route:
                            if not scope.holes[j]:
                                if not gear.cards[j]:
                                    break
                                continue
                            for name in names:
                                for i in self.index[name]:
                                    if i in self.member_combos or i in self.triggers.ids:
                                        self.enchant_carriers[i].append((part, gear, route, j))
            # An all-card set can be the only source of damage. Keep a legal
            # carrier even when a zero-score body would lose to an empty slot.
            if part not in COSTUME_HOLES and scope.body and any(scope.holes):
                for gear in bodies.values():
                    body = self.rules.item(gear.name)
                    if not int(body.get("slot", 0)):
                        continue
                    key = core.iteminfo_restriction(body)[1]
                    old = self.socket_bodies[part].get(key)
                    if old is None or int(body["slot"]) > int(self.rules.item(old.name)["slot"]):
                        self.socket_bodies[part][key] = gear
        self.prepare_packages()
        self.prepare_sets()

    def complete_routes(self, part, gear, scope):
        """Stop at a locked empty slot. Never mix outputs of different tables."""
        body = self.rules.item(gear.name)
        n = int(body.get("slot", 0))
        for route in self.rules.enchant_routes(gear, guaranteed=self.guaranteed_enchants, original=self.original[part]):
            slots = []
            for j, names in route:
                key = (part, core.iteminfo_restriction(body)[1], names)
                if key not in self.allowed_stones:
                    self.allowed_stones[key] = tuple(stone for stone in names if not core.iteminfo_slot_error(
                        self.rules.item(stone), part, "卡片", equipped_item=body))
                names = self.allowed_stones[key]
                if not names:
                    break
                if not scope.holes[j]:
                    if not gear.cards[j]:
                        break
                    if gear.cards[j] not in names:
                        slots = []
                        break
                    names = (gear.cards[j],)
                slots.append((j, names))
            if slots and all(not name or j in dict(slots) for j, name in enumerate(gear.cards[n:], n)):
                yield tuple(slots)

    def prepare_packages(self):
        if not any(scope.enchants for scope in self.parts.values()):
            return
        self.progress(0, "計算裝備搭配完整附魔的參考分數")
        stone_factors = {}
        def factors(ids):
            totals = [0.] * len(self.labels)
            self.add_damage(totals, ids)
            return tuple(totals)

        for row, (_, category, i, name, _) in enumerate(self.catalog):
            if self.stop():
                return
            if category != "裝備" or i not in (self.rules.enchant_targets or {}):
                continue
            targets = core.iteminfo_restriction(self.items[i])[1]
            candidates = [p for p in self.levels if p in targets and p not in COSTUME_HOLES]
            if not candidates:
                continue
            part = min(candidates, key=lambda p: (self.original[p].name != name, p not in self.parts))
            scope = self.parts.get(part, Scope())
            if not scope.enchants:
                continue
            gear = next((g for p, g in self.placements.get(i, ()) if p == part), None)
            if gear is None:
                gear = self.base[part] if self.base[part].name == name else Gear(
                    name, ("",) * 4, "", "0", "N").at_level(self.levels[part])
            routes = tuple(dict.fromkeys(self.complete_routes(part, gear, scope)))
            if not routes:
                continue
            n = int(self.items[i].get("slot", 0))
            base_ids = {i}
            totals = list(factors([i]))
            for card in gear.cards[:n]:
                if card:
                    base_ids.update(self.index[card])
                    self.add_damage(totals, self.index[card])
            if gear.note and part in self.note_estimates:
                for j, value in self.note_estimates[part][0]:
                    if j < len(totals):
                        totals[j] += value
            stones = {}
            possible = base_ids.copy()
            for route in routes:
                for _, names in route:
                    for stone in names:
                        if stone not in stone_factors:
                            stone_factors[stone] = factors(self.index[stone])
                        stones[stone] = stone_factors[stone]
                        possible.update(self.index[stone])
            bonuses = tuple((frozenset(self.items[k]["name"] for k in self.combo_members[c] - base_ids),
                             factors([c])) for c in sorted(self.active_combos(possible)))
            package = EnchantPackage(part, gear, routes, tuple(totals), stones, bonuses)
            # Keep distinct penetration tradeoffs because other slots may
            # already reach a cap. Set members must remain independently selectable.
            special = {stone for required, _ in bonuses for stone in required}
            best_key = None
            for route in routes:
                pools = []
                for j, names in route:
                    normal = [stone for stone in names if stone not in special]
                    choices = [stone for stone in names if stone in special]
                    if normal:
                        by_penetration = {}
                        for stone in self.enchant_choices(tuple(normal), catalog=True):
                            by_penetration.setdefault(stones[stone][-2:], stone)
                        choices.extend(by_penetration.values())
                    pools.append([(j, stone) for stone in choices])
                for choice in product(*pools):
                    if self.stop():
                        return
                    values, _ = package.calculate(choice)
                    score = damage_score(values)
                    if best_key is None or score > best_key:
                        best_key = score
                        package.best = choice
                        self.catalog[row] = (score, category, i, name, values)
            self.packages[i] = package
        self.catalog.sort(key=lambda row: (-row[0], row[2]))

    def prepare_sets(self):
        """Try overlapping bonuses together even when neither wins in isolation."""
        available = set(self.placements) | set(self.stone_slots) | set(self.enchant_carriers)
        available.update(i for gear in self.base.values() for i in self.ids_for(gear))
        for part, scope in self.parts.items():
            if part not in COSTUME_HOLES and any(scope.holes):
                available.update(self.candidates[part, "card"])
                if part == LEFT and self.rules.dual:
                    available.update(self.candidates[RIGHT, "card"])
        groups = chain(self.combo_members.values(), sorted(self.triggers.sets, key=sorted))
        self.set_groups = list(dict.fromkeys(frozenset(m) for m in groups if m <= available))
        by_member = defaultdict(list)
        seen = set(self.set_groups)
        for group in self.set_groups:
            if self.stop():
                return
            for member in sorted(group):
                for other in by_member[member]:
                    joined = group | other
                    if joined not in seen:
                        self.joined_groups.append(joined)
                        seen.add(joined)
                by_member[member].append(group)

    def ids_for(self, gear):
        key = (gear.name, gear.cards)
        if key not in self._gear_ids:
            self._gear_ids[key] = tuple(i for n in (gear.name, *gear.cards) if n for i in self.index.get(n, ()))
        return self._gear_ids[key]

    def timing_changes(self, effects):
        if not self.goals:
            return (), 0
        modifiers = {name: core.stage24_extract_skill_timing_modifiers(effects, name)
                     for name in self.timing_skills}
        fixed = modifiers[self.factors.skill]["fixed_cast_percent"] if self.limits.fixed_cast else 0
        return tuple(sum(modifiers[g.skill][field] for field in g.fields) for g in self.goals), fixed

    def estimate_modifiers(self, effects):
        values, fixed = self.timing_changes(effects)
        if self.track_defense:
            # The enchant filter treats reductions as negative modifiers.
            values += (-self.factors.raw_penetration(effects)[0],)
        return values, fixed

    def effective_penetration(self, defense, resistance):
        # Mirror Stage 17's skill override without awarding extra gear points.
        return core.stage17_cap_penetration(defense, 50 if self.factors.bypass_res else resistance)

    def gaps(self, changes, fixed_percent, penetration):
        # Keep one percentage point equally valuable for both user targets.
        gaps = tuple(g.remaining(delta, fixed_percent) / (100 if g.preference else (g.required or 1))
                     for g, delta in zip(self.goals, changes))
        if self.penetration_goals:
            gaps += tuple(max(0., round(minimum - penetration[i], 9)) / (minimum or 1)
                          for i, _, minimum in self.penetration_goals)
        return gaps

    def rank(self, score, gaps, focus=None):
        # Hard requirements take precedence over preferred reductions.
        return (-(gaps[focus] if focus in self.required else 0),
                -sum(gaps[i] for i in self.required),
                -(gaps[focus] if focus in self.preferred else 0),
                -round(sum(gaps[i] for i in self.preferred), 9), score)

    def magic_stats(self, effects):
        return tuple(core._stage17_sum_effect(effects, name) for name in self.stat_labels)

    def plan_rank(self, plan, focus=None):
        # Required goals come first. A calculated zero is still a valid result.
        balance = -round(plan.score_spread, 9)
        damage = (plan.damage_max is not None, plan.damage_max or 0, plan.damage_min or 0,
                  balance if plan.damage_max is not None else 0, plan.score)
        if self.damage_target:
            hit = self.damage_target.contains(plan.damage_max)
            # Rank valid groups by verified maximum before soft timing and balance.
            # Outside the interval, guide intermediate outfits toward the nearest edge.
            distance = abs(plan.damage_max - self.damage_target.center) if plan.damage_max is not None else float("inf")
            rank = self.rank((balance if hit else -distance, damage), plan.gaps, focus)
            return (*rank[:2], hit, plan.damage_max if hit else 0, *rank[2:]), plan.magic_stats, -len(plan.changes)
        return self.rank(damage, plan.gaps, focus), plan.magic_stats, -len(plan.changes)

    @property
    def dynamic(self):
        return self.strategy != "fast" and self.baseline is not None and self.baseline.damage_max is not None

    def projected_power(self, factors, stats):
        """Approximate the full outfit's damage for pruning only, never for display."""
        base = self.baseline
        # Anchor non-gear contributions in the original skill calculation.
        trait = base.trait_attack + factors[1] - base.factors[1]
        power = 1.
        if stats:
            intelligence, dex, spl, con, matk = (x - y for x, y in zip(stats, base.magic_stats))
            power = max(1., base.magic_base + 1.5 * intelligence + dex / 5 + spl * 5 + matk)
            trait += spl / 3 + con / 5
        power *= max(0., 100 + trait)
        for value in (factors[0], *factors[2:-2]):
            power *= max(0., 1 + value / 100)
        return (power * self.def_multiplier(self.defense, factors[-2])
                * core.stage17_calc_final_res_damage(self.resistance, factors[-1]))

    def estimate(self, loadout, *, raw_score=False):
        size = len(self.labels)
        totals = [0.] * (self.stat_start + len(self.stat_labels))
        ids = [i for gear in loadout.values() for i in self.ids_for(gear)]
        combos = self.active_combos(set(ids))
        fixed = None
        # A retained note belongs to its slot, not to every copy of the item.
        for part, (vector, percent) in self.note_estimates.items():
            if loadout[part].note == self.original[part].note:
                for j, n in vector:
                    totals[j] += n
                if percent:
                    fixed = percent if fixed is None else min(fixed, percent)
        for i in chain(ids, combos):
            if i in self.fixed_percentages:
                value = self.fixed_percentages[i]
                fixed = value if fixed is None else min(fixed, value)
            for j, n in self.vectors.get(i, ()):
                totals[j] += n
        for _, _, (vector, percent) in self.triggers.resolve(loadout):
            for j, n in vector:
                totals[j] += n
            if percent:
                fixed = percent if fixed is None else min(fixed, percent)
        factors = capped_factors(totals[:size])
        penetration = factors[-2:]
        if self.penetration_goals:
            defense = -totals[self.stat_start - 1] if self.track_defense else factors[-2]
            penetration = self.effective_penetration(defense, factors[-1])
        gaps = self.gaps(totals[size:size + len(self.goals)], fixed or 0, penetration)
        stats = tuple(totals[self.stat_start:])
        score = damage_score(factors)
        if raw_score:
            return score
        if self.damage_target:
            upper = self.damage_target.upper
            predicted = self.fit.predict(score)
            # Retain the independent whole-build projection for nonlinear effects.
            projected = None
            if self.baseline.damage_max and self.base_power:
                projected = self.baseline.damage_max * self.projected_power(factors, stats) / self.base_power
            distances = [abs(n - upper) for n in (predicted, projected) if n is not None]
            if distances:
                score = (-min(distances), -sum(distances), score, projected or 0)
            else:
                score = (0, 0, score, 0)
        elif self.dynamic:
            score = (self.projected_power(factors, stats), score)
        return self.rank(score, gaps, self.priority) + stats

    def top(self, candidates, count):
        seen = set()
        diversify = count >= self.FINALISTS and self.baseline and self.baseline.damage_max is not None
        representatives = {}
        def ranked():
            for loadout in candidates:
                if self.stop():
                    return
                if not self.rules.ammo_allowed(loadout):
                    ammo = loadout[AMMO]
                    scope = self.parts.get(AMMO)
                    if not scope or not scope.body or any(ammo.cards):
                        continue
                    loadout = {**loadout, AMMO: Gear("", ("",) * 4, "", "0", "N")}
                key = tuple(loadout.values())
                if key in seen or not self.rules.compatible(loadout):
                    continue
                seen.add(key)
                self.count += 1
                if self.preview and monotonic() >= self._next_candidate:
                    if self._focus:
                        gear = loadout[self._focus]
                        names = " ／ ".join(filter(None, (gear.name, *gear.cards)))
                        title = f"{self._focus}　{names or '空'}"
                    else:
                        title = "、".join(g.name for p, g in loadout.items()
                                         if g.name and g != self.original[p]) or "目前配置"
                    self.progress(self.count, f"篩選中　{title}")
                    self._next_candidate = monotonic() + .2
                rank = self.estimate(loadout)
                if diversify or self.damage_target:
                    representatives.setdefault(rank, loadout)
                yield rank, loadout
        best = nlargest(count, ranked(), key=lambda pair: pair[0])
        if diversify and len(best) == count and len({r for r, _ in best}) < min(self.FINALISTS, len(representatives)):
            # Reserve room for distinct estimates, filling the remaining slots
            # with ties. Only verified maxima determine the final tree.
            distinct = nlargest(self.FINALISTS, representatives)
            winners = [(rank, representatives[rank]) for rank in distinct]
            chosen = {id(outfit) for _, outfit in winners}
            others = [pair for pair in best if id(pair[1]) not in chosen]
            best = sorted(winners + others[:count - len(winners)], key=lambda pair: pair[0], reverse=True)
        if self.damage_target and count >= 5 and len(representatives) > count:
            # Keep strong carriers in the first few positions that will receive
            # cards. A bare item's projected damage can be far off the target.
            power = nlargest(max(1, count // 5), representatives,
                             key=lambda r: (*r[:4], r[4][3], r[4][2], *r[5:]))
            trials = [representatives[r] for r in power]
            included = {id(o) for o in trials}
            closest = [o for _, o in best if id(o) not in included]
            return [*closest[:2], *trials, *closest[2:]][:count]
        return [outfit for _, outfit in best]

    def set_choices(self, loadout, groups=None):
        """Try complete sets together, even when none of the members score alone."""
        worn = {i for gear in loadout.values() for i in self.ids_for(gear)}
        for members in self.set_groups if groups is None else groups:
            if self.stop():
                return
            if members <= worn:
                continue
            missing = sorted(members - worn, key=lambda i: (i not in self.placements, i))
            yield from self.place_members(loadout, members, missing, set())

    def place_members(self, outfit, members, missing, used):
        if self.stop():
            return
        if not missing:
            # Changing a body can displace an originally worn set card. Try
            # reinserting it in an allowed hole on the new body.
            lost = members - {i for gear in outfit.values() for i in self.ids_for(gear)}
            if not lost:
                yield self.complete_set_enchants(outfit)
            elif all(i not in self.placements for i in lost):
                yield from self.place_members(outfit, members, sorted(lost), used)
            return
        i, *rest = missing
        for part, gear in self.placements.get(i, ()):
            if part not in used:
                yield from self.place_members({**outfit, part: gear}, members, rest, used | {part})
        card = self.items[i]
        for part, carrier, route, j in self.enchant_carriers.get(i, ()):
            if self.stop():
                return
            if (part, j) in used:
                continue
            gear = outfit[part]
            if gear.name != carrier.name:
                if part in used or any((part, k) in used for k in range(4)):
                    continue
                gear = carrier
            # Complete earlier slots on this route, including zero-point prerequisites.
            for k, names in route:
                if k == j:
                    gear = self.insert(gear, j, card["name"])
                    if self.valid(part, gear):
                        yield from self.place_members({**outfit, part: gear}, members, rest, used | {part, (part, j)})
                    break
                if not gear.cards[k]:
                    if not names or not self.parts[part].holes[k]:
                        break
                    gear = self.insert(gear, k, self.enchant_choices(names)[0])
        for part, j in self.stone_slots.get(i, ()):
            if (part, j) not in used:
                gear = self.insert(outfit[part], j, card["name"])
                yield from self.place_members({**outfit, part: gear}, members, rest, used | {(part, j)})
        if core.iteminfo_restriction(card)[0] != "card":
            return
        for part, scope in self.parts.items():
            if part in COSTUME_HOLES:
                continue
            gear = outfit[part]
            choices = [gear]
            if part not in used and not any((part, j) in used for j in range(4)):
                choices.extend(self.socket_bodies[part].values())
            for carrier in choices:
                body = self.rules.item(carrier.name)
                if not self.rules.card_allowed(part, body, card):
                    continue
                for j in range(min(4, int(body.get("slot", 0)))):
                    if not scope.holes[j] or (part, j) in used:
                        continue
                    updated = self.insert(carrier, j, card["name"])
                    yield from self.place_members({**outfit, part: updated}, members, rest, used | {(part, j)})

    @staticmethod
    def insert(gear, j, name):
        return replace(gear, cards=gear.cards[:j] + (name,) + gear.cards[j+1:])

    def complete_set_enchants(self, outfit):
        # A set may force a particular stone. Keep it and fill the other holes
        # on that same route before comparing the set with other outfits.
        updated = outfit.copy()
        for part, scope in self.parts.items():
            gear = outfit[part]
            if gear == self.original[part] or not gear.name or not scope.enchants or part in COSTUME_HOLES:
                continue
            options = []
            for route in self.complete_routes(part, gear, scope):
                candidate = gear
                for j, names in route:
                    if gear.cards[j] and gear.cards[j] not in names:
                        break
                    if not gear.cards[j]:
                        candidate = self.insert(candidate, j, self.enchant_choices(names)[0])
                else:
                    options.append(candidate)
            if options:
                updated[part] = max(options, key=lambda g: self.estimate({**updated, part: g}))
        return updated

    def enchant_choices(self, names, *, catalog=False):
        """Keep each useful stat alternative until the skill formula can compare it."""
        if self.damage_target and not catalog:
            # A weaker enchant may be the only one below the upper bound.
            return names
        if names not in self.enchant_pools:
            frontier = {}
            for name in names:
                totals = [0.] * (self.stat_start + len(self.stat_labels))
                self.add_damage(totals, self.index[name])
                bonuses = totals[:len(self.labels)-2]
                if not self.dynamic:
                    bonuses = (damage_score(bonuses),)
                key = (*bonuses, *totals[len(self.labels)-2:len(self.labels)],
                       *(-v for v in totals[len(self.labels):self.stat_start]),
                       -min((self.fixed_percentages.get(i, 0) for i in self.index[name]), default=0),
                       *totals[self.stat_start:])
                if any(all(a >= b for a, b in zip(old, key)) for old in frontier):
                    continue
                frontier = {old: value for old, value in frontier.items()
                            if not all(a >= b for a, b in zip(key, old))}
                frontier[key] = name
            # A weaker permanent enchant can still unlock a proc on this route.
            kept = [frontier[k] for k in sorted(frontier, reverse=True)]
            kept.extend(n for n in names if n in self.triggers.entries and n not in kept)
            self.enchant_pools[names] = tuple(kept)
        return self.enchant_pools[names]

    def enchanted(self, outfit, part, gear, scope):
        """Score each body with its own legal enchants before shortlisting bodies."""
        if not scope.enchants or not any(scope.holes) or part in COSTUME_HOLES:
            yield gear
            return
        found = False
        ids = self.index.get(gear.name)
        package = self.packages.get(ids[0]) if ids else None
        if package and package.part == part and package.gear == gear:
            full = gear
            for j, name in package.best:
                full = self.insert(full, j, name)
            if self.valid(part, full):
                found = True
                yield full
        for route in self.complete_routes(part, gear, scope):
            pool = [gear]
            for j, names in route:
                if self.stop():
                    return
                if not scope.holes[j]:
                    continue
                options = self.enchant_choices(names)
                if gear.cards[j] in names and gear.cards[j] not in options:
                    options = (*options, gear.cards[j])
                candidates = [self.insert(g, j, name) for g in pool for name in options]
                if len(candidates) > self.WIDTH:
                    shortlist = self.top(({**outfit, part: g} for g in candidates), self.WIDTH)
                    pool = [trial[part] for trial in shortlist]
                else:
                    pool = candidates
            for candidate in pool:
                if self.valid(part, candidate):
                    found = True
                    yield candidate
        if not found:
            yield gear

    def improve_part(self, outfit, part, two_handed=None):
        scope = self.parts[part]
        yield outfit
        candidates = self.bodies_by_part[part]
        # Costume stone fields are independent of the body's physical socket count.
        groups = defaultdict(list)
        for gear in chain((outfit[part],), candidates):
            if scope.body and gear.name == self.original[part].name:
                continue
            if part == AMMO and self.rules.ammo_type(gear) != self.rules.ammo_type(outfit.get(RIGHT)):
                continue
            if part == RIGHT and two_handed is not None and self.rules.blocks_left(gear) != two_handed:
                continue
            if part in COSTUME_HOLES:
                for j in COSTUME_HOLES[part]:
                    if scope.holes[j] and gear.cards[j] and not self.rules.costume_stone(
                            part, j, self.rules.item(gear.cards[j])):
                        gear = self.insert(gear, j, "")
            elif not gear.name:
                continue
            if not self.valid(part, gear):
                continue
            body = self.rules.item(gear.name)
            n = min(4, int(body.get("slot", 0)))
            positions = COSTUME_HOLES.get(part, tuple(range(n)))
            group = groups[positions, core.iteminfo_restriction(body)[1]]
            for variant in self.enchanted(outfit, part, gear, scope):
                group.append({**outfit, part: variant})
        for (positions, _), group in groups.items():
            pool = self.top(group, self.shortlist)
            yield from pool
            for j in positions:
                if not scope.holes[j] or not pool or self.stop():
                    continue
                names = self.candidates[part, j] if part in COSTUME_HOLES else self.cards_for(part, pool[0][part])
                trials = ({**trial, part: self.insert(trial[part], j, name)}
                          for trial in pool[:self.WIDTH if self.strategy != "deep" else 20]
                          for name in chain(("",), names))
                pool = self.top(chain(pool, trials), self.shortlist)
                yield from pool

    def plan_build(self, changes):
        values = self.project.values.copy()
        for part, gear in changes.items():
            values.update(gear.fields(part))
        return replace(self.project, values=values)

    def score_breakdown(self, outfit, effects):
        # Core labels repeated copies by part and name. Group their holes so
        # the combined contribution is only shown once.
        by_source = defaultdict(lambda: defaultdict(list))
        for key, entries in effects.items():
            for value, source in entries:
                by_source[source][key].append((value, source))

        parts, enchants = [], []
        penetration = (0, 0)

        def contribution(factors):
            nonlocal penetration
            if not factors:
                return 0
            previous = sum(core.stage17_cap_penetration(*penetration))
            penetration = tuple(a + b for a, b in zip(penetration, factors[-2:]))
            return sum(factors[:-2]) + sum(core.stage17_cap_penetration(*penetration)) - previous

        for part in self.levels:
            gear = outfit[part]
            if not (gear.name or any(gear.cards) or gear.note.strip()):
                continue
            body = by_source.get(f"{part}：{gear.name}")
            body_score = contribution(self.factors(body)) if body else 0
            note = by_source.get(f"{part}：詞條")
            note_factors = self.factors(note) if note else ()
            if note and outfit is self.original:
                modifiers, fixed = self.estimate_modifiers(note)
                vector = note_factors + modifiers + self.magic_stats(note)
                self.note_estimates[part] = (tuple((j, n) for j, n in enumerate(vector) if n), fixed)
            n = int(self.rules.item(gear.name).get("slot", 0))
            holes = defaultdict(list)
            for j, name in enumerate(gear.cards, 1):
                if name:
                    holes[name].append(j)
            card_score = enchant_score = 0
            for name, positions in holes.items():
                values = by_source.get(f"{part}：{name}", {})
                score = contribution(self.factors(values)) if values else 0
                if part not in COSTUME_HOLES and positions[0] <= n:
                    card_score += score
                else:
                    enchant_score += score
                    stats = tuple((label, v) for label, v in zip(self.stat_labels, self.magic_stats(values)) if v)
                    enchants.append((part, tuple(positions), name, score, stats))
            parts.append((part, PartScore(body_score, card_score, enchant_score, contribution(note_factors))))
        # The core groups each set under 套裝：[member]、[member]. Split its
        # effective bonus once across participating slots, including fixed ones,
        # then use only the selected slots when measuring the spread.
        scores = {part: value.total for part, value in parts if part in self.parts}
        for source, entries in by_source.items():
            if not source.startswith("套裝：["):
                continue
            members = set(source[len("套裝：["):-1].split("]、["))
            owners = [part for part, gear in outfit.items()
                      if not members.isdisjoint((gear.name, *gear.cards))]
            if owners:
                share = contribution(self.factors(entries)) / len(owners)
                for part in owners:
                    if part in scores:
                        scores[part] += share
        return tuple(parts), tuple(enchants), tuple(scores.items())

    def evaluate_plan(self, outfit, *, include_damage=False):
        changes = {p: g for p, g in outfit.items() if g != self.original[p]}
        build = self.plan_build(changes)
        selected = {key: calls for key, calls, _ in self.triggers.resolve(outfit)}
        if include_damage and not self.damage_unavailable():
            try:
                calculation = self.calculate_build(build, selected)
            except (ArithmeticError, KeyError, IndexError, OSError, TypeError, ValueError) as exc:
                # Keep a score-only result if the skill calculation failed.
                return replace(self.evaluate_plan(outfit), damage_error=str(exc))
            plan = self.score_effects(outfit, changes, selected, calculation.effect_result)
            return self.damage_from_result(plan, calculation)
        values = build.values
        request = core.character_build_to_equipment_request(
            build, data=self.runtime.data, **self.context)
        if selected:
            core.apply_attack_trigger_selection(request.slots, selected)
        context = core.CalculationContext(variables={
            "target_" + k: core._stage17_int(values.get(k), int(k == "size"))
            for k in ("element", "race", "size", "class")})
        context.include_job_bonus = self.project.combat_state.get("include_job_bonus", True)
        result = core.calculate_equipment_effects(
            request, self.runtime.data, context=context,
            dependencies=core.fork_core_dependencies(self.runtime.core.dependencies))
        plan = self.score_effects(outfit, changes, selected, result)
        return self.with_damage(plan) if include_damage else plan

    def score_effects(self, outfit, changes, selected, result):
        # Keep skill conditions available to item scripts, but never score buffs.
        prefixes = tuple(p + "：" for p in self.levels) + ("套裝：",)
        effects = {key: [(n, src) for n, src in entries if src.startswith(prefixes)]
                   for key, entries in result.legacy_effect_dict.items()}
        # Break down the score from this exact loadout. Reference catalog totals
        # already include members and must never be added to a verified result.
        factors = capped_factors(self.factors(effects))
        limit_effects = effects
        if selected and (self.goals or self.penetration_goals):
            limit_effects = {key: [(n, src) for n, src in entries if src.startswith((*prefixes, "觸發能力："))]
                             for key, entries in result.legacy_effect_dict.items()}
        timing, fixed_percent = self.timing_changes(limit_effects)
        penetration = factors[-2:]
        if self.penetration_goals:
            penetration = self.effective_penetration(*self.factors.raw_penetration(limit_effects))
        gaps = self.gaps(timing, fixed_percent, penetration)
        parts, enchants, selected_scores = self.score_breakdown(outfit, effects)
        combo_score = damage_score(factors) - sum(value.total for _, value in parts) if result.triggered_combo_ids else 0
        return Plan(changes, factors, tuple(result.triggered_combo_ids), tuple(result.warnings),
                    timing, gaps, fixed_percent, eligible=not any(gaps[i] for i in self.required),
                    combo_score=combo_score, part_scores=parts, enchant_scores=enchants, selected_scores=selected_scores,
                    magic_stats=self.magic_stats(effects), triggers=tuple(selected), penetration=penetration)

    def damage_unavailable(self):
        row = self.factors.skill_row
        if not row:
            return "請在主畫面選擇可計算傷害的技能。"
        if not (row.get("Calculation") or row.get("Special_Calculation")
                or self.project.combat_state.get("formula_override")):
            return "所選技能沒有傷害公式。"

    def calculate_build(self, build, selected):
        return core.calculate_character_build(
            build, runtime=self.runtime, **self.context, record_debug=False,
            attack_triggers=selected,
            runtime_overrides={"special": {"total_srl": core._stage17_int(build.values.get(LEFT))}})

    def with_damage(self, plan):
        if error := self.damage_unavailable():
            return replace(plan, damage_error=error)
        build = self.plan_build(plan.changes)
        selected = {}
        if plan.triggers:
            selected = {key: calls for key, calls, _ in self.triggers.resolve({**self.original, **plan.changes})}
        try:
            result = self.calculate_build(build, selected)
        except (ArithmeticError, KeyError, IndexError, OSError, TypeError, ValueError) as exc:
            return replace(plan, damage_error=str(exc))
        return self.damage_from_result(plan, result)

    def damage_from_result(self, plan, result):
        damage = result.damage_result
        plan = replace(plan, notes=tuple((p, note) for p, note in result.equipment_notes.items() if note))
        if damage is None:
            return replace(plan, damage_error=" ".join(result.warnings) or "無法計算此技能的傷害。")
        base = damage.data.get("base", {})
        return replace(plan, damage_min=damage.total_damage_min, damage_max=damage.total_damage,
                       steady_min=None if plan.triggers else damage.total_damage_min,
                       steady_max=None if plan.triggers else damage.total_damage,
                       magic_base=base.get("magic_max", 0),
                       trait_attack=base.get("total_smatk" if self.factors.magic else "total_patk", plan.factors[1]),
                       warnings=tuple(dict.fromkeys((*plan.warnings, *result.warnings))))

    def with_steady(self, plan):
        if not plan.triggers or plan.damage_max is None:
            return plan
        steady = self.with_damage(replace(plan, triggers=(), damage_max=None, damage_min=None))
        return replace(plan, steady_min=steady.damage_min, steady_max=steady.damage_max,
                       magic_base=steady.magic_base, trait_attack=steady.trait_attack)

    def ordered_results(self, function, inputs, *, skip_invalid=False):
        # Only independent core calls run concurrently. The search thread owns
        # SQLite, all mutable indexes, ranking, and publication to Qt.
        start = 0
        while start < len(inputs):
            if self.stop():
                return
            batch = inputs[start:start + self.batch_width]
            start += len(batch)
            try:
                tasks = [self.executor.submit(function, arg) for arg in batch] if self.executor else [None] * len(batch)
            except (BrokenProcessPool, OSError) as exc:
                self.fallback_pool(exc)
                tasks = [None] * len(batch)
            for arg, task in zip(batch, tasks):
                if self.stop():
                    return
                try:
                    try:
                        result = task.result() if task else function(arg)
                    except BrokenProcessPool as exc:
                        if not isinstance(self.executor, ThreadPoolExecutor):
                            self.fallback_pool(exc)
                        result = function(arg)
                except (ValueError, ArithmeticError, KeyError) as exc:
                    if not skip_invalid:
                        raise
                    self.issue(f"略過無法驗算的組合：{exc}")
                    continue
                yield arg, result
            # Carry the ramp across slots and rounds. Cached candidates never
            # enter this loop, so they cannot advance the concurrency limit.
            if self.batch_width < self.workers and not self.stop():
                self.batch_width += 1
                if self.worker_update:
                    self.worker_update(self.batch_width)

    def fallback_pool(self, error):
        if not self.multicore:
            raise error
        if not isinstance(self.executor, ThreadPoolExecutor):
            if self.executor:
                self.executor.shutdown(wait=True, cancel_futures=True)
            self.executor = ThreadPoolExecutor(max_workers=self.workers, thread_name_prefix="damage-plan")
            self.multicore = False
            if self.worker_update:
                self.worker_update(self.batch_width)
            self.issue(f"多核心程序無法使用，改用背景執行緒。{error}")

    def publish(self, actual, stage, *, trial=False):
        if not self.preview or self.stop():
            return
        previous = self._previous or self.baseline
        changed = tuple(p for p, gear in self.original.items()
                        if previous.changes.get(p, gear) != actual.changes.get(p, gear))
        if not self.stop():
            missing = self.missing_parts(actual.changes)
            self.preview(LiveComparison(stage, actual, self.baseline, previous, changed,
                                        self.count, self.verified_count, trial,
                                        tuple(p for p in self.parts if p in missing)))
        if not trial:
            self._previous = actual
        self._next_trial = monotonic() + .5

    def evaluate_candidate(self, outfit):
        return self.evaluate_plan(outfit, include_damage=True)

    def verify(self, outfits, stage, key_step):
        pending = {}
        for outfit in outfits:
            if self.stop():
                return []
            key = tuple(outfit.values())
            if key not in self._verified and all(self.valid(p, outfit[p]) for p in self.parts):
                pending[key] = outfit
        if self.forecast:
            self.forecast.screening_done(key_step, self.count, len(pending))
        for outfit, plan in self.ordered_results(self.evaluate_candidate, list(pending.values()), skip_invalid=True):
            self._verified[tuple(outfit.values())] = plan
            if self.damage_target:
                self.fit.add(plan)
            if self.preview and monotonic() >= self._next_trial:
                self.publish(plan, stage, trial=True)
        if self.forecast:
            self.forecast.verified_batch(len(pending))
        plans = [self._verified[key] for outfit in outfits if (key := tuple(outfit.values())) in self._verified]
        return sorted(plans, key=lambda p: self.plan_rank(p, self.priority), reverse=True)

    @property
    def verified_count(self):
        return len(self._verified)

    @property
    def hand_counts(self):
        return Counter(self.hand_label(plan) for plan in self._verified.values())

    def hand_routes(self):
        """Keep one-handed candidates alive until the shield and its cards are scored."""
        if RIGHT not in self.parts or LEFT not in self.parts or not self.parts[RIGHT].body:
            yield None, self.base
            return
        weapons = self.bodies_by_part[RIGHT]
        if not weapons:
            yield None, self.base
            return
        left = self.base[LEFT]
        scope = self.parts[LEFT]
        can_clear = (scope.body
                     and not any(card and not allowed for card, allowed in zip(left.cards, scope.holes)))
        for two_handed in (False, True):
            if self.stop():
                return
            self.priority = None
            seed = self.base
            if two_handed and left.occupied:
                if not can_clear:
                    continue
                seed = {**seed, LEFT: Gear("", ("",) * 4, "", "0", "N")}
            if self.rules.blocks_left(seed[RIGHT]) == two_handed:
                yield two_handed, seed
                continue
            # When switching away from a two-hander, shield-only sets need
            # a compatible weapon before they can enter the first shortlist.
            starts = self.top(({**seed, RIGHT: variant} for gear in weapons
                               if self.rules.blocks_left(gear) == two_handed
                               for variant in self.enchanted(seed, RIGHT, gear, self.parts[RIGHT])), 1)
            if starts:
                yield two_handed, starts[0]

    def hand_label(self, plan):
        right = plan.changes.get(RIGHT, self.original.get(RIGHT))
        left = plan.changes.get(LEFT, self.original.get(LEFT))
        if not right or not right.name:
            return "無武器"
        if self.rules.blocks_left(right):
            return "雙手武器"
        if not left or not left.name:
            return "單手武器"
        if RIGHT in core.iteminfo_restriction(self.rules.item(left.name))[1]:
            return "雙持武器"
        return "單手＋盾牌"

    def choose_step(self, current, choices, stage, key_step):
        # The incumbent may have fallen below the estimate cutoff. Reuse its
        # verified result even when no new candidate survives this step.
        if self.rules.compatible(current) and current not in choices:
            choices.append(current)
        plans = self.verify(choices, stage, key_step)
        if not plans:
            return current
        # On a timing retry verify() prioritizes the missing reduction so a
        # subsequent slot can restore the other one. Final ranking is global.
        # Retain progress across slots even if an earlier, partial outfit hit
        # the target exactly. verify() already sorted equal coverage by damage.
        winner = min(plans, key=lambda p: len(self.missing_parts(p.changes)))
        self.publish(winner, stage)
        return {**self.original, **winner.changes}

    def paired_choices(self, current, alternatives):
        for a, b in combinations(alternatives, 2):
            for first, second in product(alternatives[a], alternatives[b]):
                if self.stop():
                    return
                if first != current[a] and second != current[b]:
                    yield {**current, a: first, b: second}

    def balanced_choices(self, current):
        """Move several slots together when changing just one would miss the target."""
        plan = self._verified.get(tuple(current.values()))
        if not plan or self.missing_parts(plan.changes) or len(plan.selected_scores) < 2:
            return
        pools = {part: {} for part, _ in plan.selected_scores}
        # Use measured contributions of complete items (including sockets).
        # Stay on this weapon route and retain locked slots.
        for other in self._verified.values():
            if self.stop():
                return
            for part, score in other.selected_scores:
                gear = other.changes.get(part)
                if part not in pools or not gear or not self.replaced(part, gear):
                    continue
                if part == RIGHT and (self.rules.blocks_left(gear) != self.rules.blocks_left(current[part])
                                      or self.rules.ammo_type(gear) != self.rules.ammo_type(current[part])):
                    continue
                pools[part].setdefault(gear, score)
        means = [plan.mean_score]
        if self.fit.xx > 0 and self.fit.xy > 0 and plan.damage_max is not None:
            adjustment = (self.damage_target.upper - plan.damage_max) * self.fit.xx / self.fit.xy
            means.append(plan.mean_score + adjustment / len(pools))
        for mean in means:
            # Start close to the mean, then try adjacent scores to recover
            # damage or cooldown requirements lost by moving several slots.
            choices = {p: sorted(pool, key=lambda g: abs(pool[g] - mean))[:4]
                       for p, pool in pools.items() if pool}
            seed = {**current, **{p: gears[0] for p, gears in choices.items()}}
            yield seed
            for part, gears in choices.items():
                for gear in gears[1:]:
                    yield {**seed, part: gear}

    def search_route(self, two_handed, current):
        self.priority = None
        current = self.complete_set_enchants(current)
        def matches(gear):
            return two_handed is None or self.rules.blocks_left(gear) == two_handed

        title = {None: "", True: "雙手武器　", False: "單手武器與副手　"}[two_handed]
        for turn in range(self.rounds):
            if self.stop():
                return
            previous = current
            alternatives = {}
            self.priority = None
            if turn and len(self.required) + len(self.preferred) > 1:
                # A slot may be the only source for one reduction. Give the
                # largest remaining gap first choice of slots on the retry.
                closest = max((plan for plan in self._verified.values()
                               if matches(plan.changes.get(RIGHT, self.original.get(RIGHT)))),
                              key=self.plan_rank, default=None)
                if closest and any(closest.gaps):
                    group = self.preferred if closest.eligible else self.required
                    self.priority = max(group, key=closest.gaps.__getitem__)
            # Build an outfit first, then compare overlapping sets against
            # the complete outfit so extra members don't crowd out the
            # initial single-set shortlist simply by filling more slots.
            groups = self.set_groups
            if turn:
                groups = chain(self.set_groups, self.joined_groups)
            self._focus = None
            stage = title + (f"第 {turn+1} 輪　比較整身與跨套裝搭配" if turn else "第 1 輪　比較完整套裝")
            self.progress(self.count, stage)
            sets = self.top((trial for trial in chain([current], self.set_choices(current, groups))
                             if matches(trial.get(RIGHT))), max(self.FINALISTS, self.shortlist))
            current = self.choose_step(current, sets, stage, (two_handed, turn, "sets"))
            for part in sorted(self.parts, key=lambda p: p == AMMO):
                if self.stop():
                    return
                if two_handed and part == LEFT:
                    continue
                if part == AMMO and not self.rules.ammo_type(current.get(RIGHT)):
                    if self.forecast:
                        self.forecast.skip(two_handed, turn, part)
                    continue
                self._focus = part
                stage = f"{title}第 {turn+1} 輪　{part}與插槽"
                self.progress(self.count, stage)
                trials = (o for o in self.improve_part(current, part, two_handed)
                          if self.replaced(part, o[part]))
                choices = self.top(trials, self.shortlist)
                current = self.choose_step(current, choices, stage, (two_handed, turn, part))
                if self.strategy == "deep":
                    alternatives[part] = list(dict.fromkeys(o[part] for o in choices if o[part] != current[part]))[:5]
            if self.strategy == "deep" and len(alternatives) > 1 and not self.stop():
                self._focus = None
                stage = f"{title}第 {turn+1} 輪　雙部位換裝"
                self.progress(self.count, stage)
                pairs = self.top(self.paired_choices(current, alternatives), self.shortlist)
                current = self.choose_step(current, pairs, stage, (two_handed, turn, "pairs"))
            elif self.forecast and self.strategy == "deep":
                self.forecast.skip(two_handed, turn, "pairs")
            if turn and previous == current:
                if self.forecast:
                    self.forecast.skip(two_handed, turn + 1)
                break
        self._focus = None
        if self.damage_target and len(self.parts) > 1 and not self.stop():
            stage = title + "比較勾選部位分數較平均的搭配"
            self.progress(self.count, stage)
            choices = self.top(self.balanced_choices(current), self.shortlist)
            if choices:
                self.choose_step(current, choices, stage, (two_handed, self.rounds, "balance"))

    def calibrate_damage(self):
        stage = "抽樣驗算裝備分數與傷害上限"
        self.progress(self.count, stage)
        self.fit.add(self.baseline)
        self.base_power = self.projected_power(self.baseline.factors, self.baseline.magic_stats)
        samples = {}
        for part, bodies in self.bodies_by_part.items():
            for gear in bodies:
                if self.stop():
                    return
                outfit = {**self.base, part: gear}
                if self.rules.compatible(outfit):
                    self.count += 1
                    samples.setdefault(self.estimate(outfit, raw_score=True), outfit)
        scores = sorted(samples)
        if scores:
            # Include both ends and evenly spaced ranks, without enumerating combinations.
            indices = sorted({round(i * (len(scores) - 1) / 8) for i in range(9)})
            self.verify([samples[scores[i]] for i in indices], stage, None)

    def run(self, stop=lambda: False, progress=lambda *_: None, preview=None, forecast=None, worker_update=None,
            pool_factory=None):
        self.stop, self.progress, self.preview = stop, progress, preview
        self.batch_width, self.worker_update = 1, worker_update
        try:
            if stop():
                return
            if worker_update:
                worker_update(1)
            self.progress(0, "試算搜尋前整身傷害")
            self.prepare_context()
            self.baseline = self.with_steady(self.evaluate_candidate(self.original))
            if self.damage_target and (error := self.damage_unavailable()):
                raise ValueError("傷害區間需要可驗算傷害的技能。" + error)
            self._verified[tuple(self.original.values())] = self.baseline
            self.publish(self.baseline, "搜尋前配置")
            if stop():
                return
            self.progress(0, "讀取裝備效果")
            self.prepare_scores()
            if stop():
                return
            self.prepare_choices()
            if stop():
                return
            if self.workers > 1 and self.multicore and pool_factory:
                try:
                    self.executor = pool_factory()
                except (OSError, BrokenProcessPool) as exc:
                    self.fallback_pool(exc)
            elif self.workers > 1:
                self.executor = ThreadPoolExecutor(max_workers=self.workers, thread_name_prefix="damage-plan")
            if self.damage_target:
                self.calibrate_damage()
                if stop():
                    return
            routes = list(self.hand_routes())
            if forecast and not stop():
                self.progress(self.count, "估算各部位的比對組數")
                self.forecast = SearchForecast(self, routes, forecast)
            for two_handed, current in routes:
                self.search_route(two_handed, current)
            complete = [p for p in self._verified.values() if p.changes and not self.missing_parts(p.changes)]
            if not complete and not stop():
                missing = set(self.parts)
                for plan in self._verified.values():
                    missing.intersection_update(self.missing_parts(plan.changes))
                if missing:
                    self.issue("未找到可替換的部位：" + "、".join(p for p in self.parts if p in missing) + "。")
            ranked = sorted((p for p in complete if p.eligible
                             and (not self.damage_target or self.damage_target.contains(p.damage_max))),
                            key=self.plan_rank, reverse=True)
            self.best = list(chain.from_iterable(damage_groups(ranked, self.FINALISTS)))
            if stop():
                return
            if any(p.triggers for p in self.best):
                self.progress(self.count, "驗算入榜方案的常駐傷害")
                if self.forecast:
                    self.forecast.report(sum(bool(p.triggers) for p in self.best))
                self.best = [p for _, p in self.ordered_results(self.with_steady, self.best)]
                if stop():
                    return
            selected = self.best[0] if self.best else self.baseline
            if forecast:
                forecast(self.count, 0.)
            self.publish(selected, "搜尋完成")
        finally:
            if self.executor:
                self.executor.shutdown(wait=True, cancel_futures=True)
                self.executor = None
            self.cancelled = stop()
            self.cache.close()
