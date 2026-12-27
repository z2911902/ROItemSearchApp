"""使用專案內的 TWRO 資料驗證增益清單與觸發效果，不需啟動桌面介面或連線下載。"""
from dataclasses import replace
from pathlib import Path
import unittest

import ro_core as core


class SkillBuffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        runtime = core.build_production_core_runtime(Path(__file__).resolve().parents[1] / "data")
        cls.data = runtime.data
        cls.catalog = cls.data.skill_buffs
        cls.deps = runtime.core.dependencies

    def slot(self, item, slot, grade=4, cards=(), note=""):
        def name(key):
            return self.data.parsed_items[key]["name"] if key else ""
        return core.EquipmentSlotInput("技能" if slot == 0 else f"slot{slot}", slot,
                                       name(item), grade, list(map(name, cards)), note)

    def calculate(self, slots=(), checked=(), job=4307, refines=None, data=None):
        request = core.EquipmentEffectRequest(
            slots=list(slots), enabled_skill_names=list(checked), get_values={19: job},
            refine_inputs=refines or {s.slot_id: 12 for s in slots},
            ignore_slot_restrictions=True)
        return core.calculate_equipment_effects(
            request, data or self.data, context=core.CalculationContext(),
            dependencies=core.fork_core_dependencies(self.deps))

    def test_job_tree_grants_and_stable_order(self):
        # 終極初學者尚未點技能時，前置職業技能及無死亡獎勵仍要排在前面。
        initial = self.calculate().buff_view
        self.assertEqual(initial.priority[:2], ("怒爆", "神威祈福"))
        self.assertIn("無死亡獎勵", initial.priority)
        self.assertIn("突破規矩", initial.priority)
        self.assertNotIn("救援天使", initial.priority + initial.others)
        self.assertEqual(set(initial.priority + initial.others), set(self.data.skill_entries))
        self.assertNotIn("怒爆", self.calculate(job=4261).buff_view.priority)
        skill = self.slot(0, 0, note="EnableSkill(45, 5)")
        head = self.slot(400039, 10, cards=[300066])
        self.assertEqual(self.calculate([head, skill]).buff_view.priority[:2],
                         ("心神凝聚", "手推車加速"))
        self.assertNotIn("手推車加速", self.calculate([skill]).buff_view.priority)
        self.assertNotIn("手推車加速", self.calculate(
            [replace(skill, note="EnableSkill(387, 1)")]).buff_view.priority)

    def test_enchant_and_passive_do_not_stack_twice(self):
        # 頭下石的限時增傷由勾選決定，搭配披肩的常駐 MHP 不應跟著開關。
        lower = self.slot(0, 16, cards=[312405])
        cape = self.slot(0, 17, cards=[312402])
        key = ("全屬性 的魔法傷害", "%")
        off = self.calculate([lower, cape])
        self.assertNotIn(key, off.legacy_effect_dict)
        self.assertIn(2000003708, off.triggered_combo_ids)
        on = self.calculate([lower, cape], ["救援天使"])
        self.assertEqual([x for x, _ in on.legacy_effect_dict[key]], [15])
        self.assertEqual([v for v, _ in off.legacy_effect_dict[("MHP%", "%")]], [15])
        self.assertEqual(on.legacy_effect_dict[("MHP%", "%")], off.legacy_effect_dict[("MHP%", "%")])
        removed = self.calculate([cape], ["救援天使"])
        self.assertNotIn(key, removed.legacy_effect_dict)
        self.assertNotIn("救援天使", removed.buff_view.priority)

    def test_same_checkbox_equipment_deltas_only(self):
        slots = [self.slot(400991, 10), self.slot(550177, 4)]
        selected = ["突破規矩"]
        key = ("技能【龍捲風暴】傷害(裝備段)", "%")
        off = self.calculate(slots)
        self.assertIn(2000005198, off.triggered_combo_ids)
        self.assertNotIn(key, off.legacy_effect_dict)
        on = self.calculate(slots, selected)
        self.assertEqual(on.buff_view.priority.count("突破規矩"), 1)
        self.assertEqual([v for v, _ in on.legacy_effect_dict[key]], [84])
        self.assertEqual(self.calculate(slots, selected).legacy_effect_dict, on.legacy_effect_dict)
        self.assertEqual(self.calculate(slots).legacy_effect_dict, off.legacy_effect_dict)
        # 同樣合計 +24，改變武器精煉值時，增傷要從 12 × 7% 變成 13 × 7%。
        shifted = self.calculate(slots, selected, refines={10: 11, 4: 13})
        self.assertEqual([v for v, _ in shifted.legacy_effect_dict[key]], [91])
        # 總和不足或任一件未達 A 階，只取消裝備加成，原本的「突破規矩」仍在。
        for failed in (self.calculate(slots, selected, refines={10: 11, 4: 12}),
                       self.calculate([slots[0], replace(slots[1], grade=3)], selected),
                       self.calculate([replace(slots[0], grade=3), slots[1]], selected)):
            self.assertNotIn(key, failed.legacy_effect_dict)
            self.assertIn("突破規矩", failed.buff_view.priority)
            self.assertNotIn("突破規矩", dict(failed.buff_view.hints))

    def test_magic_rod_requires_grade_and_immunity_is_boolean(self):
        shield = self.slot(460133, 3)
        key = ("不受魔法效果影響", "")
        self.assertNotIn(key, self.calculate([shield]).legacy_effect_dict)
        self.assertNotIn("魔法懲罰", self.calculate([replace(shield, grade=3)]).buff_view.priority)
        self.assertIn(key, self.calculate([shield], ["魔法懲罰"]).legacy_effect_dict)
        shield.cards.append(self.data.parsed_items[4128]["name"])
        for checked in ([], ["魔法懲罰"]):
            self.assertEqual(len(self.calculate([shield], checked).legacy_effect_dict[key]), 1)

    def test_project_roundtrip_and_legacy_buffs(self):
        state = {}
        self.catalog.save({"突破規矩", "救援天使", "王牌出手"}, state)
        self.assertEqual(state["skill_trigger_codes"], ["NV_HELPANGEL"])
        build = core.CharacterBuild.from_dict({"buff": "1384"}).with_combat_state(state)
        request = core.character_build_to_equipment_request(build.to_dict(), data=self.data)
        self.assertCountEqual(request.enabled_skill_names, ["突破規矩", "救援天使", "王牌出手"])
        self.assertEqual(self.catalog.restore({}), [])

    def test_every_rule_matches_only_eligible_equipment_and_parses(self):
        # 逐筆建立符合條件的配裝，再逐件移除，確認不會遺漏必要的搭配物品。
        self.assertEqual(len(self.catalog.rules), 83)
        self.assertFalse(self.catalog.relevant.difference(self.data.parsed_items))
        for rule in self.catalog.rules:
            with self.subTest(item=rule["Item"], skills=list(rule["Skills"].values())):
                ids = [rule["Item"], *rule.get("Requires", {}).values()]
                if "Partners" in rule:
                    ids.append(rule["Partners"][1])
                gear = {item: index for index, item in enumerate(ids, 1)}
                ranks = dict.fromkeys(gear.values(), 4)
                levels = {pair[1]: pair[2] for pair in rule.get("Learned", {}).values()}
                job = rule.get("Jobs", {}).get(1, 4253 if "PureJob" in rule else 4307)
                def lookup():
                    return self.catalog.resolve(
                        job, gear, ranks, dict.fromkeys(gear.values(), 13),
                        levels, levels, 10, self.data.parsed_items)[1]
                found = lookup()
                self.assertEqual(len(found), 1)
                bonus = found[0]
                lines = core._parse_effect_block_for_equipment_calc(
                    bonus.block, core.EquipmentEffectRequest(), self.data, grade=0,
                    current_location_slot=None, context=core.CalculationContext(),
                    dependencies=core.fork_core_dependencies(self.deps))
                self.assertEqual(len(lines), len(rule["Effects"]), lines)
                self.assertFalse(any("無法" in line or "技能ID" in line for line in lines), lines)
                if levels:
                    key = next(iter(levels))
                    levels[key] -= 1
                    self.assertFalse(lookup())
                    levels[key] += 1
                for item in ids:
                    index = gear.pop(item)
                    self.assertFalse(lookup())
                    gear[item] = index

    def test_equipment_grants_do_not_force_the_trigger(self):
        head = self.slot(400039, 10, cards=[300066])
        off = self.calculate([head])
        self.assertIn("手推車加速", off.buff_view.priority)
        baseline = self.calculate([head], data=replace(self.data, skill_buffs=None))
        self.assertEqual(off.legacy_effect_dict, baseline.legacy_effect_dict)
        on = self.calculate([head], ["手推車加速"])
        key = ("ATK", "")
        self.assertEqual(sum(v for v, _ in on.legacy_effect_dict[key])
                         - sum(v for v, _ in off.legacy_effect_dict[key]), 50)
        self.assertEqual(self.calculate([head]).legacy_effect_dict, off.legacy_effect_dict)

    def test_existing_attack_trigger_and_skill_bonus_are_independent(self):
        # 同一把武器有攻擊觸發與施放技能兩個來源，降精煉只應移除未達門檻的那一筆。
        gun = self.slot(32302, 4)
        path = Path(__file__).resolve().parents[1] / "data" / core.ATTACK_TRIGGER_FILENAME
        rows = core.read_attack_triggers(path.read_text(encoding="utf-8-sig"))
        gun.attack_triggers = [(gun.equip_name, rows[32302][0][1])]
        key = ("遠距離物理傷害", "%")
        self.assertEqual([v for v, _ in self.calculate([gun]).legacy_effect_dict[key]], [10])
        both = self.calculate([gun], ["加速子彈"])
        self.assertEqual([v for v, _ in both.legacy_effect_dict[key]], [10, 15])
        lower = self.calculate([gun], ["加速子彈"], refines={4: 10})
        self.assertEqual([v for v, _ in lower.legacy_effect_dict[key]], [10])
        self.assertNotIn("加速子彈", lower.buff_view.priority)

    def test_job_and_weapon_restrictions(self):
        hat = self.slot(400936, 10)
        self.assertNotIn("速讀術", self.calculate([hat]).buff_view.priority)
        self.assertIn("速讀術", self.calculate([hat], job=4261).buff_view.priority)
        ring = self.slot(32278, 8, cards=[4318])
        self.assertNotIn("召喚水精靈阿奎亞", self.calculate([ring]).buff_view.priority)
        self.assertIn("召喚水精靈阿奎亞", self.calculate([ring, self.slot(550177, 4)]).buff_view.priority)

    def test_one_rule_two_triggers(self):
        slots = [self.slot(470120, 6), self.slot(32259, 7)]
        # 加農砲與手推車加農砲都能觸發同一筆效果，同時勾選時不可算兩次。
        single = self.calculate(slots, ["加農砲"])
        both = self.calculate(slots, ["加農砲", "手推車加農砲"])
        self.assertIn("3%", dict(both.buff_view.hints)["加農砲"])
        self.assertEqual(single.legacy_effect_dict, both.legacy_effect_dict)


if __name__ == "__main__":
    unittest.main()
