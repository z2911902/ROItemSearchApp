"""
增益技能／料理的排序與裝備限定效果。

USER_SkillTriggers.lua 只存技能對照及觸發條件，讀取時不執行 Lua，也不解析物品說明。
此處列出符合裝備條件的效果，實際勾選哪些技能、加多少能力，由 ro_core 統一計算。
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from rune_data import read_rune_tables
from skill_client_data import EXTRA_JOB_SKILLS, normalize_skill_code

SKILL_TRIGGER_FILENAME = "USER_SkillTriggers.lua"


@dataclass(frozen=True)
class BuffView:
    # 分隔線上、下兩組依序顯示。提示另存，換裝時可以只更新提示而不搬動勾選框。
    priority: tuple[str, ...] = ()
    others: tuple[str, ...] = ()
    hints: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Bonus:
    # 同一筆效果可能有多個觸發技能。保留所有可用的勾選名稱，避免每個技能各算一次。
    names: tuple[str, ...]
    equipment: str
    block: str
    seconds: int
    chance: int | None = None

    @property
    def source(self):
        text = f"{self.equipment}（{self.seconds} 秒）"
        if self.chance is not None:
            text += f" {self.chance}% 機率" if self.chance else " 機率觸發"
        return text

    def effect_source(self, skill):
        text = f"使用「{skill}」後，觸發「{self.equipment}」的被動效果，持續 {self.seconds} 秒"
        if self.chance is not None:
            text += f"（觸發機率 {self.chance}%）" if self.chance else "（觸發機率未公布）"
        return text


def _array(table):
    # read_rune_tables 將 Lua 陣列讀成從 1 開始的字典，依原表順序取值。
    return tuple(table.values()) if table else ()


def _meets_rule(rule, equipment, learned, jobs, weapon_type):
    """
    檢查單筆裝備條件，回傳搭配裝備的精煉值，供效果公式使用。
    未符合條件回傳 None。沒有搭配裝備或搭配裝備為 +0 時回傳 0，仍可觸發。
    """
    refine, grade = equipment[rule["Item"]]
    minimum = rule.get("Grade", 0)
    if grade < minimum or refine < rule.get("Refine", 0):
        return None
    # Requires 列出的裝備需全部穿戴，例如風妖靈戒還要搭配神秘徐風之耳語。
    if any(item not in equipment for item in _array(rule.get("Requires"))):
        return None
    if "Jobs" in rule and jobs.isdisjoint(rule["Jobs"].values()):
        return None
    if "PureJob" in rule and rule["PureJob"] not in jobs:
        return None
    if "WeaponTypes" in rule and weapon_type not in rule["WeaponTypes"].values():
        return None
    # 「習得指定技能達某等級」只看角色已學等級，裝備臨時賦予的技能不列入。
    for pair in _array(rule.get("Learned")):
        if learned.get(pair[1], 0) < pair[2]:
            return None
    partners = _array(rule.get("Partners"))
    if not partners:
        # 幻影套裝的兩件精煉總和以 Requires 指定的防具計算。
        partners = _array(rule.get("Requires")) if "Sum" in rule else ()
    if not partners:
        return 0
    # Partners 擇一即可。以邊界冠冕為例，兩件都要達指定階級，精煉值則看兩件合計。
    for partner in partners:
        if partner in equipment:
            level, rank = equipment[partner]
            if rank >= minimum and refine + level >= rule.get("Sum", 0):
                return level
    return None


class SkillBuffCatalog:
    """載入資料時建立職業、技能與裝備對照，換裝時只需重新檢查觸發條件。"""

    def __init__(self, directory, entries, jobs):
        # ro_core 也會匯入此模組，等建立對照表時再載入技能樹相關函式，避免循環匯入。
        from ro_core import (stage19_get_job_chain, stage19_load_skill_csv_maps,
                             stage19_parse_skill_treeview_text)

        directory = Path(directory)
        definitions = {}
        path = directory / SKILL_TRIGGER_FILENAME
        if path.is_file():
            read_rune_tables(path.read_text(encoding="utf-8-sig"), definitions)
        self.rules = _array(definitions.get("Triggers"))

        # ===== 職業技能樹 =====
        # 沿用技能樹的轉職順序及補充技能，讓終極初學者也能比對前置職業的技能。
        code_ids, labels, _ = stage19_load_skill_csv_maps(directory)
        tree_path = directory / "skilltreeview.lub"
        positions = stage19_parse_skill_treeview_text(
            tree_path.read_text(encoding="utf-8-sig")) if tree_path.is_file() else {}
        self.job_codes = {}
        self.jobs = {}
        self.special = {}
        for job_id, info in jobs.items():
            chain = stage19_get_job_chain(info.get("id_jobneme"), jobs)
            self.job_codes[job_id] = frozenset(
                normalize_skill_code(code) for stage in chain
                for code in (*positions.get(stage, {}), *EXTRA_JOB_SKILLS.get(stage, ())))
            self.jobs[job_id] = frozenset([job_id, *info.get("GetPureJob", [])])
            self.special[job_id] = info.get("id")

        # ===== 既有的增益技能／料理 =====
        # 顯示順序沿用 all_skill_entries。技能用英文代碼比對，料理不參與職業判斷。
        self.entries = tuple(entries)
        self.unnumbered = tuple(n for n, e in entries.items() if not e.get("buff"))
        self.fallback = {}
        bindings = definitions.get("Bindings", {})
        self.codes = {}
        by_code = {}
        for name, entry in entries.items():
            if entry.get("type") != "技能":
                continue
            codes = frozenset(_array(bindings.get(name)))
            if codes:
                self.codes[name] = codes
                for code in codes:
                    by_code.setdefault(code, []).append(name)
            else:
                # 「無死亡獎勵」等沒有技能樹代碼的項目，沿用原本的職業標記。
                tag = entry.get("id", [])
                self.fallback[name] = (tag,) if isinstance(tag, str) else tuple(tag)

        # ===== 裝備限定技能 =====
        # 先找原清單是否已有對應技能。不同裝備若觸發同一技能，仍共用同一個勾選框。
        self.dynamic = {}
        self.names = {}
        self.relevant = set()
        seen = set()
        for rule in self.rules:
            codes = _array(rule["Skills"])
            # 以來源物品、觸發技能和搭配物品辨識重複規則，避免載入後重複加成。
            identity = (rule["Item"], codes, _array(rule.get("Requires")),
                        _array(rule.get("Partners")))
            if identity in seen:
                raise ValueError(f"重複的技能觸發條件 {identity}")
            seen.add(identity)
            self.relevant.update((rule["Item"], *identity[2], *identity[3]))
            for code in codes:
                if code not in by_code:
                    name = labels.get(code, code).rstrip("(!！").strip()
                    if name in entries or name in self.dynamic:
                        name = f"{name} ({code})"
                    self.dynamic[name] = code
                    self.codes[name] = frozenset((code,))
                    by_code[code] = [name]
                self.names[code] = tuple(by_code[code])
        self.ids = {name: frozenset(code_ids[c] for c in codes if c in code_ids)
                    for name, codes in self.codes.items()}
        # 快取只屬於這次載入的資料，重新載入後不沿用舊規則的比對結果。
        self._resolve = lru_cache(maxsize=32)(self._match)

    def __getstate__(self):
        # 多核心配裝搜尋會序列化整份資料，快取包裝器只能留在原程序。
        state = vars(self).copy()
        state.pop("_resolve", None)
        return state

    def __setstate__(self, state):
        vars(self).update(state)
        self._resolve = lru_cache(maxsize=32)(self._match)

    def save(self, checked, state):
        # 既有 buff ID 由原存檔流程處理。新增技能存英文代碼，避免技能譯名變更後讀不回來。
        # 其餘沒有 buff ID 的原有項目，仍以 all_skill_entries 的名稱識別。
        codes = [code for name, code in self.dynamic.items() if name in checked]
        extras = [name for name in self.unnumbered if name in checked]
        if codes:
            state["skill_trigger_codes"] = codes
        if extras:
            state["unnumbered_buffs"] = extras

    def restore(self, state):
        # 舊存檔沒有這兩個欄位。對照目前的清單還原，已移除的項目直接略過。
        codes = state.get("skill_trigger_codes")
        extras = state.get("unnumbered_buffs")
        codes = codes if isinstance(codes, list) else []
        extras = extras if isinstance(extras, list) else []
        return ([name for name, code in self.dynamic.items() if code in codes]
                + [name for name in self.unnumbered if name in extras])

    def resolve(self, job, item_slots, grades, refines, learned, enabled, weapon_type, items):
        # 快取只收錄規則涉及的物品及其搭配裝備。排序後，相同配裝不受欄位讀取順序影響。
        # 已學技能要保留等級供門檻判斷，裝備額外提供的技能只影響排序。
        equipped = tuple(sorted(
            (item, int(refines.get(slot, 0)), int(grades.get(slot, 0)),
             items.get(item, {}).get("name", str(item)))
            for item, slot in item_slots.items() if item in self.relevant))
        return self._resolve(job, equipped, tuple(sorted(learned.items())),
                             frozenset(i for i, lv in enabled.items() if lv > 0), weapon_type)

    def _match(self, job, equipped, levels, enabled, weapon_type):
        learned = dict(levels)
        trained = {i for i, lv in levels if lv > 0}
        jobs = self.jobs.get(job, frozenset((job,)))
        codes = self.job_codes.get(job, ())
        equipment = {i: (r, g) for i, r, g, _ in equipped}
        labels = {i: label for i, _, _, label in equipped}

        # ===== 列出符合裝備條件的效果 =====
        # 尚未勾選時也要能看到可觸發的技能與提示，因此這一步不檢查勾選狀態。
        bonuses, hints = [], {}
        for rule in self.rules:
            item = rule["Item"]
            if item not in equipment:
                continue
            partner = _meets_rule(rule, equipment, learned, jobs, weapon_type)
            if partner is None:
                continue
            refine = equipment[item][0]
            names = tuple(dict.fromkeys(
                name for code in rule["Skills"].values() for name in self.names[code]))
            # 先代入本件及搭配裝備的精煉值，運算式留給原本的裝備效果解析器處理。
            block = "\n".join(rule["Effects"].values()).format(
                refine=refine, weapon=partner, above6=max(0, refine - 6))
            bonus = Bonus(names, labels[item], block, rule["Seconds"], rule.get("Chance"))
            hint = f"{bonus.source}\n{rule['Description']}"
            if "Chance" in rule:
                hint += "\n勾選模擬已觸發，不按機率折算。"
            if "FollowUp" in rule:
                hint += f"\n{rule['FollowUp']}（追加攻擊另計）"
            bonuses.append(bonus)
            for name in names:
                hints.setdefault(name, []).append(hint)

        # ===== 增益清單排序 =====
        # 依序為已學技能、裝備提供或可觸發的技能、本職含前置職業、職業特殊增益、其餘技能與料理。
        # 同時符合多項時只放入最前面的一組，各組內保留原清單的相對順序。
        groups = [[] for _ in range(5)]
        for name in (*self.entries, *self.dynamic):
            # 只隱藏失去裝備來源的專屬項目，其他職業的既有技能仍可勾選。
            if name in self.dynamic and name not in hints:
                continue
            ids = self.ids.get(name, ())
            if not trained.isdisjoint(ids):
                group = 0
            elif name in hints or not enabled.isdisjoint(ids):
                group = 1
            elif name in self.codes and not self.codes[name].isdisjoint(codes):
                group = 2
            elif self.special.get(job) in self.fallback.get(name, ()):
                group = 3
            else:
                group = 4
            groups[group].append(name)
        view = BuffView(tuple(name for group in groups[:4] for name in group),
                        tuple(groups[4]), tuple((k, "\n\n".join(v)) for k, v in hints.items()))
        return view, tuple(bonuses)
