-- 手動對照 TWRO 物品說明、裝備與套裝、常駐技能及 USER_AttackTriggers。僅列限時差額。
-- Bindings 以既有增益名稱連結 Skill Code，不以同名技能或職業前綴猜測。
-- 左側名稱對應 all_skill_entries.py 的項目，右側代碼對應 skillneme.csv 及職業技能樹。
-- 同一技能已有勾選框時，在下方 Triggers 補上裝備效果即可，不必再新增一份技能資料。
Bindings = {
    ["怒爆"] = {"SM_MAGNUM"},
    ["天龍光環"] = {"DK_DRAGONIC_AURA"},
    ["集中攻擊"] = {"LK_CONCENTRATION"},
    ["靈氣劍"] = {"LK_AURABLADE"},
    ["盾咒LV3"] = {"LG_SHIELDSPELL"},
    ["靈感"] = {"LG_INSPIRATION"},
    ["抗性聖盾"] = {"IG_HOLY_SHIELD"},
    ["末日審判"] = {"IG_GRAND_JUDGEMENT"},
    ["攻擊架式"] = {"IG_ATTACK_STANCE"},
    ["防禦架式"] = {"IG_GUARD_STANCE"},
    ["神威祈福"] = {"PR_IMPOSITIO"},
    ["慈悲術"] = {"AB_CLEMENTIA"},
    ["天使之賜福"] = {"AL_BLESSING"},
    ["純白百合花"] = {"AB_CANTO"},
    ["加速術"] = {"AL_INCAGI"},
    ["天使之障壁"] = {"AL_ANGELUS"},
    ["神聖權能"] = {"CD_COMPETENTIA"},
    ["全心奉獻"] = {"CD_RELIGIO"},
    ["祝福讚歌"] = {"CD_BENEDICTUM"},
    ["神聖防護"] = {"CD_ARGUTUS_TELUM"},
    ["光耀天命"] = {"CD_ARGUTUS_VITA"},
    ["爆裂聖光"] = {"CD_PRESENS_ACIES"},
    ["贖罪"] = {"AB_EXPIATIO"},
    ["點穴-球"] = {"SR_GENTLETOUCH_ENERGYGAIN"},
    ["點穴-反"] = {"SR_GENTLETOUCH_CHANGE"},
    ["點穴-活"] = {"SR_GENTLETOUCH_REVITALIZE"},
    ["堅毅信念"] = {"IQ_POWERFUL_FAITH"},
    ["堅定信念"] = {"IQ_FIRM_FAITH"},
    ["真誠信念"] = {"IQ_SINCERE_FAITH"},
    ["焰魔散彈"] = {"IQ_MASSIVE_F_BLASTER"},
    ["致命塗毒"] = {"ASC_EDP"},
    ["強效毒液"] = {"SHC_POTENT_VENOM"},
    ["魅影強化"] = {"SHC_SHADOW_EXCEED"},
    ["偽裝強化"] = {"GC_CLOAKINGEXCEED"},
    ["劇毒武器"] = {"GC_POISONINGWEAPON"},
    ["劇毒武器:熱病"] = {"GC_POISONINGWEAPON"},
    ["劇毒武器:狂笑"] = {"GC_POISONINGWEAPON"},
    ["五行符"] = {"SOA_TALISMAN_OF_FIVE_ELEMENTS"},
    ["武士符"] = {"SOA_TALISMAN_OF_WARRIOR"},
    ["隼鷹靈魂"] = {"SP_SOULFALCON"},
    ["法師符"] = {"SOA_TALISMAN_OF_MAGICIAN"},
    ["精靈靈魂"] = {"SP_SOULFAIRY"},
    ["天地神靈"] = {"SOA_SOUL_OF_HEAVEN_AND_EARTH"},
    ["四方五行的保佑"] = {"SOA_CIRCLE_OF_DIRECTIONS_AND_ELEMENTALS"},
    ["心神凝聚"] = {"AC_CONCENTRATION"},
    ["狙殺瞄準"] = {"SN_SIGHT"},
    ["精英狙擊"] = {"RA_UNLIMIT"},
    ["憤怒暴風"] = {"WH_CALAMITYGALE"},
    ["布萊奇之詩"] = {"BA_POEMBRAGI"},
    ["朝風車突擊"] = {"MI_RUSH_WINDMILL"},
    ["伊登的蘋果"] = {"BA_APPLEIDUN"},
    ["女神之吻"] = {"DC_FORTUNEKISS"},
    ["月光小夜曲"] = {"WA_MOONLIT_SERENADE"},
    ["搖擺舞"] = {"WA_SWING_DANCE"},
    ["神秘交響曲"] = {"TR_MYSTIC_SYMPHONY"},
    ["戰鼓震天"] = {"BD_DRUMBATTLEFIELD"},
    ["豐年頌"] = {"WM_FRIGG_SONG"},
    ["雷拉多露水"] = {"WM_LERADS_DEW"},
    ["無限哼唱聲"] = {"WM_UNLIMITED_HUMMING_VOICE"},
    ["與狼共舞"] = {"WM_DANCE_WITH_WUG"},
    ["普隆德拉進行曲"] = {"TR_PRON_MARCH"},
    ["暮色小夜曲"] = {"TR_JAWAII_SERENADE"},
    ["追跡狀態"] = {"ABC_UNLUCKY_RUSH", "ABC_CHASING_BREAK", "ABC_CHASING_SHOT", "ABC_CHAIN_REACTION_SHOT"},
    ["靠近狀態"] = {"ABC_ABYSS_SQUARE"},
    ["深淵殺手"] = {"ABC_ABYSS_SLAYER"},
    ["自動魅影念咒"] = {"SC_AUTOSHADOWSPELL"},
    ["魔力拳"] = {"SO_SPELLFIST"},
    ["精靈控制Lv.1"] = {"SO_EL_CONTROL"},
    ["召喚元素:阿爾多雷 火"] = {"EM_SUMMON_ELEMENTAL_ARDOR"},
    ["召喚元素:迪盧比奧 水"] = {"EM_SUMMON_ELEMENTAL_DILUVIO"},
    ["召喚元素:普羅賽拉 風"] = {"EM_SUMMON_ELEMENTAL_PROCELLA"},
    ["召喚元素:泰雷莫圖斯 地"] = {"EM_SUMMON_ELEMENTAL_TERREMOTUS"},
    ["召喚元素:普羅賽拉 毒"] = {"EM_SUMMON_ELEMENTAL_SERPENS"},
    ["火屬性領域"] = {"SA_VOLCANO"},
    ["水屬性領域"] = {"SA_DELUGE"},
    ["風屬性領域"] = {"SA_VIOLENTGALE"},
    ["火之紋章LV3"] = {"SO_FIRE_INSIGNIA"},
    ["風之紋章LV3"] = {"SO_WIND_INSIGNIA"},
    ["水之紋章LV3"] = {"SO_WATER_INSIGNIA"},
    ["地之紋章LV3"] = {"SO_EARTH_INSIGNIA"},
    ["咒力賦予"] = {"EM_SPELL_ENCHANTING"},
    ["打擊強化"] = {"SO_STRIKING"},
    ["大聲吶喊"] = {"MC_LOUD"},
    ["手推車加速"] = {"GN_CARTBOOST"},
    ["研究報告"] = {"BO_RESEARCHREPORT"},
    ["凶砍"] = {"BS_OVERTHRUST"},
    ["凶砍(隊友)"] = {"BS_OVERTHRUST"},
    ["凶砍最大值"] = {"WS_OVERTHRUSTMAX"},
    ["速度激發"] = {"BS_ADRENALINE"},
    ["無視體型攻擊"] = {"BS_WEAPONPERFECT"},
    ["武器值最大化"] = {"BS_MAXIMIZE"},
    ["戰斧踏滅狀態"] = {"MT_AXE_STOMP"},
    ["騎乘魔導機甲"] = {"NC_MADOLICENCE"},
    ["終極念力"] = {"WL_TELEKINESIS_INTENSE"},
    ["魔力增幅"] = {"HW_MAGICPOWER"},
    ["魔力巔峰Lv1(水晶波爆)"] = {"AG_CLIMAX"},
    ["魔力巔峰Lv3"] = {"AG_CLIMAX"},
    ["魔力巔峰Lv4(毀滅颶風)"] = {"AG_CLIMAX"},
    ["魔法省悟"] = {"WL_RECOGNIZEDSPELL"},
    ["突破極限"] = {"HN_BREAKINGLIMIT"},
    ["突破規矩"] = {"HN_RULEBREAK"},
    ["征服危機"] = {"HN_OVERCOMING_CRISIS"},
    ["念"] = {"NJ_NEN"},
    ["火符:炎天"] = {"KO_KAHU_ENTEN"},
    ["冰符:吹雪"] = {"KO_HYOUHU_HUBUKI"},
    ["風符:青嵐"] = {"KO_KAZEHU_SEIRAN"},
    ["地符:剛塊"] = {"KO_DOHU_KOUKAI"},
    ["十六夜"] = {"KO_IZAYOI"},
    ["變形的上弦月"] = {"OB_ZANGETSU"},
    ["影子武士"] = {"KG_KAGEMUSYA"},
    ["四色符"] = {"SS_FOUR_CHARM"},
    ["十字創傷狀態"] = {"KO_JYUMONJIKIRI"},
    ["噩夢狀態"] = {"SS_KAGEAKUMU", "SS_HITOUAKUMU", "SS_ANKOKURYUUAKUMU"},
    ["暗器狀態"] = {"SS_FUUMAKOUCHIKU"},
    ["王牌出手"] = {"NW_HIDDEN_CARD"},
    ["專注瞄準"] = {"NW_INTENSIVE_AIM"},
    ["格林狂熱"] = {"GS_GATLINGFEVER"},
    ["瘋狂凱斯樂"] = {"GS_MADNESSCANCEL"},
    ["白金祭壇"] = {"RL_P_ALTER"},
    ["蝦群"] = {"SU_BUNCHOFSHRIMP"},
    ["捲甲蟲暴衝"] = {"SU_ARCLOUSEDASH"},
    ["喵喵/喵喵不休"] = {"SU_CHATTERING"},
    ["急速交流"] = {"SH_TEMPORARY_COMMUNION"},
    ["神龜沙雕節"] = {"SH_SANDY_FESTIVAL_OF_KI_SUL"},
    ["神龜海洋慶典"] = {"SH_MARINE_FESTIVAL_OF_KI_SUL"},
    ["玄鹿五色角"] = {"SH_COLORS_OF_HYUN_ROK"},
    ["靈物祝福"] = {"SH_BLESSING_OF_MYSTICAL_CREATURES"},
    ["溫暖的風"] = {"TK_SEVENWIND"},
    ["太陽英姿"] = {"SJ_SUNSTANCE"},
    ["月亮英姿"] = {"SJ_LUNARSTANCE"},
    ["星星英姿"] = {"SJ_STARSTANCE"},
    ["宇宙英姿"] = {"SJ_UNIVERSESTANCE"},
    ["太陽光輝"] = {"SJ_LIGHTOFSUN"},
    ["月亮光輝"] = {"SJ_LIGHTOFMOON"},
    ["星星光輝"] = {"SJ_LIGHTOFSTAR"},
    ["天氣正午"] = {"SKE_RISING_SUN"},
    ["天氣午夜"] = {"SKE_RISING_MOON"},
    ["天機合一"] = {"SKE_RISING_SUN", "SKE_RISING_MOON"},
    ["太陽和月亮和星星的融合"] = {"SG_FUSION"},
    ["太陽和月亮和星星的奇蹟/憎惡"] = {"SG_HATE"},
}

-- ===== 使用技能後的裝備效果 =====
-- 新增前先比對 EquipmentProperties.lua 的單件、套裝效果及 USER_AttackTriggers.lua 的攻擊觸發。
-- Effects 只填使用技能後額外增加的部分，沿用原有裝備效果指令。Description 與 FollowUp 用於顯示提示。
--
-- Item 為來源物品 ID，Skills 填觸發技能的英文代碼。Seconds 為持續秒數，供提示及效果來源顯示。
-- Refine 看來源物品的最低精煉值，Sum 看兩件精煉總和，Grade 為最低階級（4 代表 A 階）。
-- 指定 Partners 時，來源物品及選中的搭配物品都必須符合 Grade。
-- Jobs 限定職業，PureJob 比對職業系別，WeaponTypes 比對右手武器種類。
-- Learned 每組依序填技能 ID 及最低已學等級，多組時須全部符合。
-- 每筆規則只套用一次。Skills 任一可觸發，Requires 全部需要，Partners 擇一。
-- {weapon} 為搭配武器精煉，{refine} 為本件精煉，{above6} 為超過 +6 的精煉次數。
-- Chance = 0 代表未公告機率。勾選表示效果已觸發，不計算期望值。
Triggers = {
    -- 附魔與階級解鎖
    -- 超級初學者石(頭下)  iteminfo_new.lua L331233
    { Item = 312405, Skills = {"NV_HELPANGEL"}, Seconds = 300,
      Effects = {"AddSkillMDamage(10, 15)"},
      Description = "全屬性魔法傷害 +15%" },
    -- 上古白金盾-LT  iteminfo_new.lua L366249
    { Item = 460133, Skills = {"SA_MAGICROD"}, Seconds = 30, Grade = 4,
      Effects = {"Magicimmune(1)"},
      Description = "魔法免疫" },
    -- 超初與終初
    -- 邊界符文冠冕(終極初學者)  iteminfo_new.lua L401170
    { Item = 400991, Skills = {"HN_RULEBREAK"}, Seconds = 150, Partners = {550177}, Grade = 4, Sum = 24,
      Effects = {"AddDamage_SKID(1, 5227, 7 * {weapon})", "AddDamage_SKID(1, 5216, 7 * {weapon})"},
      FollowUp = "雷鳴術風暴追加龍捲風暴，新霜凍術追加冰晶飛瀑 Lv.5",
      Description = "武器每精煉 +1，龍捲風暴、冰晶飛瀑各 +7%" },
    -- 戰魂(超級初學者)Lv.2  iteminfo_new.lua L161188
    { Item = 300065, Skills = {"GN_CARTBOOST"}, Seconds = 60, Requires = {400039},
      Effects = {"AddExtParam(1, 41, 30)"},
      Description = "額外 ATK +30" },
    -- 戰魂(超級初學者)Lv.3  iteminfo_new.lua L182659
    { Item = 300066, Skills = {"GN_CARTBOOST"}, Seconds = 120, Requires = {400039},
      Effects = {"AddExtParam(1, 41, 50)"},
      Description = "額外 ATK +50" },
    -- 指定技能增傷
    -- 旋律鋼琴之翼  iteminfo_new.lua L355333
    { Item = 480604, Skills = {"BD_DRUMBATTLEFIELD"}, Seconds = 60, Refine = 13,
      Effects = {"AddExtParam(1, 242, 25)",
                 "AddExtParam(1, 243, 25)",
                 "AddDamage_SKID(1, 5356, 30)",
                 "AddDamage_SKID(1, 5353, 30)",
                 "AddDamage_SKID(1, 5354, 30)"},
      Description = "金屬狂怒、玫瑰箭矢各 +30%，P.ATK、S.MATK 各 +25" },
    -- 奧丁恩惠盾牌  iteminfo_new.lua L350284
    { Item = 460112, Skills = {"CR_GRANDCROSS"}, Seconds = 30, Refine = 13,
      Effects = {"AddDamage_SKID(1, 5267, 20)", "AddDamage_SKID(1, 2321, 35)"},
      Description = "聖十字雨 +20%、創世之光 +35%" },
    -- 奧丁恩惠盾牌-LT  iteminfo_new.lua L350310
    { Item = 460113, Skills = {"CR_GRANDCROSS"}, Seconds = 30, Refine = 13,
      Effects = {"AddDamage_SKID(1, 5267, 30)", "AddDamage_SKID(1, 2321, 50)"},
      Description = "聖十字雨 +30%、創世之光 +50%" },
    -- 無盡晶片-Max  iteminfo_new.lua L186460
    { Item = 490264, Skills = {"MT_D_MACHINE"}, Seconds = 120, Requires = {490218}, PureJob = 5,
      Effects = {"AddDamage_SKID(1, 2261, 30)", "AddDamage_SKID(1, 5295, 30)"},
      Description = "加農砲、戰斧踏滅各 +30%" },
    -- 無盡晶片-EX  iteminfo_new.lua L310456
    { Item = 490572, Skills = {"MT_D_MACHINE"}, Seconds = 120, Requires = {490492}, PureJob = 5,
      Effects = {"AddDamage_SKID(1, 2261, 30)",
                 "AddDamage_SKID(1, 5295, 30)",
                 "AddDamage_SKID(1, 6002, 20)",
                 "AddDamage_SKID(1, 6004, 20)"},
      Description = "加農砲、戰斧踏滅各 +30%，閃光衝擊波、強力粉碎各 +20%" },
    -- 戰魂頭盔(拳皇)  iteminfo_new.lua L177688
    { Item = 400041, Skills = {"SJ_PROMINENCEKICK"}, Seconds = 10, Refine = 11,
      Effects = {"AddDamage_SKID(1, 2592, 30)"},
      Description = "太陽爆炸 +30%" },
    -- 戰魂頭盔(獵靈士)  iteminfo_new.lua L181244
    { Item = 400042, Skills = {"SL_SMA"}, Seconds = 10, Refine = 11,
      Effects = {"AddDamage_SKID(1, 2602, 30)", "AddDamage_SKID(1, 2604, 30)"},
      Description = "艾斯帕、艾斯核各 +30%" },
    -- 羅斯特機關槍  iteminfo_new.lua L77371
    { Item = 830001, Skills = {"RL_FIRE_RAIN"}, Seconds = 10, Refine = 11,
      Effects = {"AddDamage_SKID(1, 2565, 15)"},
      Description = "圓桌舞蹈 +15%" },
    -- 羅斯特榴彈槍  iteminfo_new.lua L132168
    { Item = 840000, Skills = {"RL_C_MARKER"}, Seconds = 10, Refine = 11,
      Effects = {"AddDamage_SKID(1, 2566, 25)"},
      Description = "魔獸擺尾 +25%" },
    -- 羅斯特來福槍  iteminfo_new.lua L132218
    { Item = 810000, Skills = {"RL_C_MARKER"}, Seconds = 10, Refine = 11,
      Effects = {"AddDamage_SKID(1, 2571, 25)"},
      Description = "天神憤怒 +25%" },
    -- 羅斯特霰彈槍  iteminfo_new.lua L132193
    { Item = 820000, Skills = {"RL_SLUGSHOT"}, Seconds = 10, Refine = 11,
      Effects = {"AddDamage_SKID(1, 2557, 25)"},
      Description = "粉碎風暴 +25%" },
    -- 屬性、體型與攻擊能力
    -- 蜂后寶石后冠  iteminfo_new.lua L356548
    { Item = 400936, Skills = {"PF_MEMORIZE"}, Seconds = 10, Jobs = {4067, 4074, 4261},
      Effects = {"AddSkillMDamage(10, 15)"},
      Description = "全屬性魔法傷害 +15%" },
    -- 風妖靈戒  iteminfo_new.lua L179265
    { Item = 490168, Skills = {"SO_SUMMON_VENTUS"}, Seconds = 120, Requires = {18980},
      Effects = {"AddSkillMDamage(4, 20)", "SubSkillDelay(2454, 400)"},
      Description = "風屬性魔法傷害 +20%，聖槍刺擊冷卻 −0.4 秒" },
    -- 冰封環戒  iteminfo_new.lua L24486
    { Item = 32278, Skills = {"SO_SUMMON_AQUA"}, Seconds = 60, Requires = {4318}, WeaponTypes = {10, 15, 23},
      Effects = {"AddSkillMDamage(1, 30)"},
      Description = "水屬性魔法傷害 +30%" },
    -- 遊俠石(披肩)  iteminfo_new.lua L190645
    { Item = 29431, Skills = {"SN_WINDWALK"}, Seconds = 60, Requires = {29430},
      Effects = {"AddRangeAttackDamage(1, 5)"},
      Description = "遠距離物理傷害 +5%" },
    -- 元靈繼承者  iteminfo_new.lua L181099
    { Item = 400084, Skills = {"KO_IZAYOI"}, Seconds = 40, Jobs = {4212, 4305}, Refine = 11,
      Effects = {"AddExtParam(1, 200, 100)"},
      Description = "MATK +100" },
    -- 元靈繼承者-LT  iteminfo_new.lua L283038
    { Item = 400548, Skills = {"KO_IZAYOI"}, Seconds = 40, Refine = 12,
      Effects = {"AddExtParam(1, 200, 150)"},
      Description = "MATK +150" },
    -- 狄安娜外套  iteminfo_new.lua L138348
    { Item = 15430, Skills = {"SU_SV_ROOTTWIST"}, Seconds = 3, Refine = 12,
      Effects = {"AddExtParam(1, 200, 100)"},
      Description = "MATK +100" },
    -- 元素外袍  iteminfo_new.lua L144805
    { Item = 15177, Skills = {"PF_DOUBLECASTING"}, Seconds = 60, Requires = {28608, 20820},
      Effects = {"AddExtParam(1, 200, 50)"},
      Description = "MATK +50" },
    -- 萬物與靈魂的真諦  iteminfo_new.lua L181014
    { Item = 400083, Skills = {"SJ_LIGHTOFSTAR"}, Seconds = 20, Jobs = {4239, 4302}, Refine = 11,
      Effects = {"AddDamage_CRI(1, 20)"},
      Description = "暴擊傷害 +20%" },
    -- 影子鐵匠鎧甲  iteminfo_new.lua L213881
    { Item = 24271, Skills = {"BS_WEAPONPERFECT"}, Seconds = 50,
      Effects = {"AddDamage_Size(1, 0, 5 + {above6})",
                 "AddDamage_Size(1, 1, 5 + {above6})",
                 "AddDamage_Size(1, 2, 5 + {above6})",
                 "AddMDamage_Size(1, 0, 5 + {above6})",
                 "AddMDamage_Size(1, 1, 5 + {above6})",
                 "AddMDamage_Size(1, 2, 5 + {above6})"},
      Description = "全體型傷害 +5%，超過 +6 每 +1 再 +1%（台服門檻待驗證）" },
    -- 鬥氣纏身  iteminfo_new.lua L117117
    { Item = 480149, Skills = {"MO_EXPLOSIONSPIRITS"}, Seconds = 10, Requires = {4430},
      Effects = {"AddExtParam(1, 41, 150)"},
      Description = "ATK +150" },
    -- 鬥氣纏身-LT  iteminfo_new.lua L310805
    { Item = 480454, Skills = {"MO_EXPLOSIONSPIRITS"}, Seconds = 10, Requires = {4430},
      Effects = {"AddExtParam(1, 41, 200)"},
      Description = "ATK +200" },
    -- 增強型鬥氣纏身  iteminfo_new.lua L383332
    { Item = 480869, Skills = {"MO_EXPLOSIONSPIRITS"}, Seconds = 10, Requires = {4430},
      Effects = {"AddExtParam(1, 41, 200)"},
      Description = "ATK +200" },
    -- 魔鬼交易霰彈槍  iteminfo_new.lua L88189
    { Item = 28256, Skills = {"RL_P_ALTER"}, Seconds = 90, Refine = 9,
      Effects = {"AddExtParam(1, 41, 50)", "AddRangeAttackDamage(1, 10)"},
      Description = "ATK +50、遠距離物理傷害 +10%" },
    -- 地獄黑光格林機槍  iteminfo_new.lua L197882
    { Item = 28258, Skills = {"RL_P_ALTER"}, Seconds = 90, Refine = 9,
      Effects = {"AddExtParam(1, 41, 50)", "AddRangeAttackDamage(1, 10)"},
      Description = "ATK +50、遠距離物理傷害 +10%" },
    -- 神話魔鬼交易霰彈槍  iteminfo_new.lua L129271
    { Item = 820001, Skills = {"RL_P_ALTER"}, Seconds = 90, Refine = 9,
      Effects = {"AddExtParam(1, 41, 50)", "AddRangeAttackDamage(1, 10)"},
      Description = "ATK +50、遠距離物理傷害 +10%" },
    -- 神話地獄黑光格林機槍  iteminfo_new.lua L125522
    { Item = 830002, Skills = {"RL_P_ALTER"}, Seconds = 90, Refine = 9,
      Effects = {"AddExtParam(1, 41, 50)", "AddRangeAttackDamage(1, 15)"},
      Description = "ATK +50、遠距離物理傷害 +15%" },
    -- 紅玫瑰左輪手槍  iteminfo_new.lua L43649
    { Item = 32302, Skills = {"RL_HEAT_BARREL"}, Seconds = 60, Refine = 11,
      Effects = {"AddExtParam(1, 52, 200)", "AddRangeAttackDamage(1, 15)"},
      Description = "CRI +20、遠距離物理傷害 +15%" },
    -- 神話紅玫瑰左輪手槍  iteminfo_new.lua L125548
    { Item = 800002, Skills = {"RL_HEAT_BARREL"}, Seconds = 60, Refine = 9,
      Effects = {"AddRangeAttackDamage(1, 20)"},
      Description = "遠距離物理傷害 +20%" },
    -- 生命循環戰靴(夜行使)  iteminfo_new.lua L366902
    { Item = 470392, Skills = {"NW_HIDDEN_CARD"}, Seconds = 60, Requires = {490484},
      Effects = {"AddExtParam(1, 238, 25)"},
      Description = "CON +25" },
    -- 戰魂附魔與職業頭盔
    -- 戰魂(皇家禁衛軍)Lv.2  iteminfo_new.lua L58684
    { Item = 300026, Skills = {"LG_EARTHDRIVE"}, Seconds = 60, Partners = {400031},
      Effects = {"AddDamage_SKID(1, 2310, 20)"},
      Description = "重壓盾擊 +20%" },
    -- 戰魂(皇家禁衛軍)Lv.3  iteminfo_new.lua L183135
    { Item = 300027, Skills = {"LG_EARTHDRIVE"}, Seconds = 60, Partners = {400031},
      Effects = {"AddDamage_SKID(1, 2310, 60)"},
      Description = "重壓盾擊 +60%" },
    -- 戰魂(妖術師)Lv.2  iteminfo_new.lua L59322
    { Item = 300044, Skills = {"SO_STRIKING"}, Seconds = 60, Partners = {400029},
      Effects = {"AddDamage_SKID(1, 14, 30)", "AddDamage_SKID(1, 19, 30)", "AddDamage_SKID(1, 20, 30)"},
      Description = "火箭術、冰箭術、雷擊術 +30%" },
    -- 戰魂(妖術師)Lv.3  iteminfo_new.lua L59360
    { Item = 300045, Skills = {"SO_STRIKING"}, Seconds = 60, Partners = {400029},
      Effects = {"AddDamage_SKID(1, 14, 60)", "AddDamage_SKID(1, 19, 60)", "AddDamage_SKID(1, 20, 60)"},
      Description = "火箭術、冰箭術、雷擊術 +60%" },
    -- 戰魂(叛亂者)Lv.1  iteminfo_new.lua L60172
    { Item = 300058, Skills = {"RL_S_STORM"}, Seconds = 5, Partners = {400037},
      Effects = {"AddDamage_SKID(1, 2554, 20)"},
      Description = "強制驅逐 +20%" },
    -- 戰魂(叛亂者)Lv.2  iteminfo_new.lua L161148
    { Item = 300059, Skills = {"RL_S_STORM"}, Seconds = 7, Partners = {400037},
      Effects = {"AddDamage_SKID(1, 2554, 40)"},
      Description = "強制驅逐 +40%" },
    -- 戰魂(叛亂者)Lv.3  iteminfo_new.lua L182788
    { Item = 300060, Skills = {"RL_S_STORM"}, Seconds = 10, Partners = {400037},
      Effects = {"AddDamage_SKID(1, 2554, 60)"},
      Description = "強制驅逐 +60%" },
    -- 戰魂(盧恩騎士)Lv.1  iteminfo_new.lua L58409
    { Item = 300022, Skills = {"KN_TWOHANDQUICKEN"}, Seconds = 60, Partners = {400030},
      Effects = {"AddDamage_Size(1, 0, 5)", "AddDamage_Size(1, 1, 5)", "AddDamage_Size(1, 2, 5)"},
      Description = "對全體型物傷 +5%" },
    -- 戰魂(盧恩騎士)Lv.2  iteminfo_new.lua L183153
    { Item = 300023, Skills = {"KN_TWOHANDQUICKEN"}, Seconds = 60, Partners = {400030},
      Effects = {"AddDamage_Size(1, 0, 7)", "AddDamage_Size(1, 1, 7)", "AddDamage_Size(1, 2, 7)"},
      Description = "對全體型物傷 +7%" },
    -- 戰魂(盧恩騎士)Lv.3  iteminfo_new.lua L58563
    { Item = 300024, Skills = {"KN_TWOHANDQUICKEN"}, Seconds = 60, Partners = {400030},
      Effects = {"AddExtParam(1, 41, 40)", "AddDamage_Size(1, 0, 15)", "AddDamage_Size(1, 1, 15)", "AddDamage_Size(1, 2, 15)"},
      Description = "對全體型物傷 +15%、ATK +40" },
    -- 戰魂(基因學者)Lv.1  iteminfo_new.lua L58865
    { Item = 300031, Skills = {"GN_CARTBOOST"}, Seconds = 60, Partners = {400025},
      Effects = {"AddDamage_Size(1, 0, 5)", "AddDamage_Size(1, 1, 5)", "AddDamage_Size(1, 2, 5)"},
      Description = "對全體型物傷 +5%" },
    -- 戰魂(基因學者)Lv.2  iteminfo_new.lua L158910
    { Item = 300032, Skills = {"GN_CARTBOOST"}, Seconds = 60, Partners = {400025},
      Effects = {"AddDamage_Size(1, 0, 7)", "AddDamage_Size(1, 1, 7)", "AddDamage_Size(1, 2, 7)"},
      Description = "對全體型物傷 +7%" },
    -- 戰魂(基因學者)Lv.3  iteminfo_new.lua L58940
    { Item = 300033, Skills = {"GN_CARTBOOST"}, Seconds = 60, Partners = {400025},
      Effects = {"AddExtParam(1, 41, 40)", "AddDamage_Size(1, 0, 15)", "AddDamage_Size(1, 1, 15)", "AddDamage_Size(1, 2, 15)"},
      Description = "對全體型物傷 +15%、ATK +40" },
    -- 戰魂(十字斬首者)Lv.1  iteminfo_new.lua L58995
    { Item = 300034, Skills = {"ASC_EDP"}, Seconds = 60, Partners = {400026},
      Effects = {"AddExtParam(1, 41, 20)"},
      Description = "ATK +20" },
    -- 戰魂(十字斬首者)Lv.2  iteminfo_new.lua L59005
    { Item = 300035, Skills = {"ASC_EDP"}, Seconds = 60, Partners = {400026},
      Effects = {"AddExtParam(1, 41, 30)"},
      Description = "ATK +30" },
    -- 戰魂(十字斬首者)Lv.3  iteminfo_new.lua L59043
    { Item = 300036, Skills = {"ASC_EDP"}, Seconds = 60, Partners = {400026},
      Effects = {"AddExtParam(1, 41, 50)", "AddExtParam(1, 52, 100)"},
      Description = "ATK +50、CRI +10" },
    -- 戰魂(遊俠)Lv.1  iteminfo_new.lua L182844
    { Item = 300052, Skills = {"RA_FEARBREEZE"}, Seconds = 60, Partners = {400034},
      Effects = {"AddRangeAttackDamage(1, 2)"},
      Description = "遠距離物傷 +2%" },
    -- 戰魂(遊俠)Lv.2  iteminfo_new.lua L182826
    { Item = 300053, Skills = {"RA_FEARBREEZE"}, Seconds = 60, Partners = {400034},
      Effects = {"AddRangeAttackDamage(1, 4)"},
      Description = "遠距離物傷 +4%" },
    -- 戰魂(遊俠)Lv.3  iteminfo_new.lua L59933
    { Item = 300054, Skills = {"RA_FEARBREEZE"}, Seconds = 60, Partners = {400034},
      Effects = {"AddRangeAttackDamage(1, 7)"},
      Description = "遠距離物傷 +7%" },
    -- 戰魂(日/月影忍者)Lv.1  iteminfo_new.lua L182768
    { Item = 300061, Skills = {"KG_KAGEMUSYA"}, Seconds = 60, Partners = {400038},
      Effects = {"AddDamage_CRI(1, 5)"},
      Description = "暴擊傷害 +5%" },
    -- 戰魂(日/月影忍者)Lv.2  iteminfo_new.lua L182746
    { Item = 300062, Skills = {"KG_KAGEMUSYA"}, Seconds = 60, Partners = {400038},
      Effects = {"AddDamage_CRI(1, 10)"},
      Description = "暴擊傷害 +10%" },
    -- 戰魂(日/月影忍者)Lv.3  iteminfo_new.lua L161166
    { Item = 300063, Skills = {"KG_KAGEMUSYA"}, Seconds = 60, Partners = {400038},
      Effects = {"AddDamage_CRI(1, 30)"},
      Description = "暴擊傷害 +30%" },
    -- 戰魂(機械工匠)Lv.1  iteminfo_new.lua L58792
    { Item = 300028, Skills = {"BS_ADRENALINE"}, Seconds = 60, Partners = {400024},
      Effects = {"AddExtParam(1, 52, 50)"},
      Description = "CRI +5" },
    -- 戰魂(機械工匠)Lv.2  iteminfo_new.lua L58819
    { Item = 300029, Skills = {"BS_ADRENALINE"}, Seconds = 60, Partners = {400024},
      Effects = {"AddExtParam(1, 52, 100)"},
      Description = "CRI +10" },
    -- 戰魂(機械工匠)Lv.3  iteminfo_new.lua L58837
    { Item = 300030, Skills = {"BS_ADRENALINE"}, Seconds = 60, Partners = {400024},
      Effects = {"AddExtParam(1, 52, 200)", "AddDamage_CRI(1, 10)"},
      Description = "CRI +20、暴擊傷害 +10%" },
    -- 戰魂(魅影追蹤者)Lv.1  iteminfo_new.lua L161083
    { Item = 300037, Skills = {"SC_AUTOSHADOWSPELL"}, Seconds = 60, Partners = {400027},
      Effects = {"AddExtParam(1, 52, 50)"},
      Description = "CRI +5" },
    -- 戰魂(魅影追蹤者)Lv.2  iteminfo_new.lua L59179
    { Item = 300038, Skills = {"SC_AUTOSHADOWSPELL"}, Seconds = 60, Partners = {400027},
      Effects = {"AddExtParam(1, 52, 100)"},
      Description = "CRI +10" },
    -- 戰魂(魅影追蹤者)Lv.3  iteminfo_new.lua L59244
    { Item = 300039, Skills = {"SC_AUTOSHADOWSPELL"}, Seconds = 60, Partners = {400027},
      Effects = {"AddExtParam(1, 52, 200)", "AddExtParam(1, 200, 30)"},
      Description = "CRI +20、MATK +30" },
    -- 戰魂(浪姬舞者&宮廷樂師)Lv.2  iteminfo_new.lua L60078
    { Item = 300056, Skills = {"MI_RUSH_WINDMILL", "WA_MOONLIT_SERENADE"}, Seconds = 60, Partners = {400035, 400036},
      Effects = {"SetIgnoreDefClass_Percent(0, 25)"},
      Description = "忽略一般階級物防 25%" },
    -- 戰魂(浪姬舞者&宮廷樂師)Lv.3  iteminfo_new.lua L60126
    { Item = 300057, Skills = {"MI_RUSH_WINDMILL", "WA_MOONLIT_SERENADE"}, Seconds = 60, Partners = {400035, 400036},
      Effects = {"SetIgnoreDefClass_Percent(0, 50)"},
      Description = "忽略一般階級物防 50%" },
    -- 邊界符文冠冕的其他職業
    -- 邊界符文冠冕(深淵追跡者)  iteminfo_new.lua L400782
    { Item = 400980, Skills = {"ABC_ABYSS_SLAYER"}, Seconds = 150, Partners = {510192}, Grade = 4, Sum = 24, Learned = {{6515, 5}},
      Effects = {"AddDamage_SKID(1, 6515, 3 * {weapon})", "AddDamage_SKID(1, 6522, 3 * {weapon})", "AddDamage_SKID(1, 5321, 3 * {weapon})"},
      FollowUp = "一般近距離普攻有 8% 機率追加深淵之焰 Lv.5",
      Description = "武器每 +1，深淵之焰、深淵墳場各 +3%" },
    -- 邊界符文冠冕(元素支配者)  iteminfo_new.lua L400852
    { Item = 400982, Skills = {"SO_SPELLFIST"}, Seconds = 150, Partners = {540110}, Grade = 4, Sum = 24, Learned = {{13, 10}},
      Effects = {"AddSkillDelay(13, 2000)", "AddDamage_SKID(1, 13, 75 * {weapon})", "AddDamage_SKID(1, 5220, 7 * {weapon})"},
      FollowUp = "聖靈召喚有 60% 機率追加靈魂連擊 Lv.5",
      Description = "武器每 +1，聖靈召喚 +75%、靈魂連擊 +7%。聖靈召喚冷卻 +2 秒" },
    -- 邊界符文冠冕(樞機主教)  iteminfo_new.lua L400887
    { Item = 400983, Skills = {"CD_REPARATIO"}, Seconds = 60, Partners = {550176}, Grade = 4, Sum = 24, Learned = {{2040, 10}},
      Effects = {"AddDamage_SKID(1, 2040, 35 * {weapon})"},
      FollowUp = "神聖花雨追加謳歌 Lv.10",
      Description = "武器每 +1，謳歌 +35%" },
    -- 邊界符文冠冕(天籟頌者&樂之舞靈)  iteminfo_new.lua L400993
    { Item = 400986, Skills = {"TR_MYSTIC_SYMPHONY"}, Seconds = 150, Partners = {580087, 570087}, Grade = 4, Sum = 24,
      Effects = {"SubSkillDelay(2418, 1500)",
                 "AddDamage_SKID(1, 5353, 20)",
                 "AddDamage_SKID(1, 5354, 20)",
                 "AddDamage_SKID(1, 2418, 150 + 75 * {weapon})",
                 "AddDamage_HIT(1, 2 * {weapon})",
                 "AddRangeAttackDamage(1, 8 * {weapon})"},
      Description = "玫瑰箭矢 +20%、大暴雨 +150% 且冷卻 −1.5 秒。武器每 +1 再加命中物傷 2%、遠距離物傷 8%、大暴雨 75%" },
    -- 邊界符文冠冕(疾風忍者&流浪忍者)  iteminfo_new.lua L401028
    { Item = 400987, Skills = {"SS_HITOUAKUMU"}, Seconds = 90, Partners = {650058}, Grade = 4, Sum = 24, Learned = {{5484, 10}},
      Effects = {"AddDamage_SKID(1, 5484, 25)",
                 "AddDamage_SKID(1, 3009, 125 + 85 * {weapon})",
                 "SubSkillDelay(3009, 2500)",
                 "AddDamage_HIT(1, 2 * {weapon})",
                 "AddRangeAttackDamage(1, 8 * {weapon})"},
      FollowUp = "風魔飛鏢之飛舞追加構築 Lv.10",
      Description = "構築 +25%、飛舞 +125% 且冷卻 −2.5 秒。武器每 +1 再加命中物傷 2%、遠距離物傷 8%、飛舞 85%" },
    -- 邊界符文冠冕(生命締造者)  iteminfo_new.lua L400713
    { Item = 400978, Skills = {"BO_RESEARCHREPORT"}, Seconds = 150, Partners = {590107}, Grade = 4, Sum = 24, Learned = {{6005, 5}},
      Effects = {"AddDamage_HIT(1, 2 * {weapon})", "AddMeleeAttackDamage(1, 8 * {weapon})"},
      FollowUp = "星塵炸裂追加爆炸炸藥 Lv.5",
      Description = "武器每 +1，命中物傷 +2%、近距離物傷 +8%" },
    -- 邊界符文冠冕(聖裁者)  iteminfo_new.lua L400923
    { Item = 400984, Skills = {"IQ_MASSIVE_F_BLASTER"}, Seconds = 15, Partners = {560081}, Grade = 4, Sum = 24,
      Effects = {"SubSkillDelay(5244, 200)",
                 "SubSkillDelay(6519, 300)",
                 "AddExtParam(1, 52, 20 * {weapon})",
                 "AddExtParam(1, 253, {weapon})",
                 "AddRangeAttackDamage(1, 5 * {weapon})"},
      Description = "武器每 +1，CRI +2、C.Rate +1、遠距離物傷 +5%。爆破衝擊冷卻 −0.2 秒、烈焰爆彈 −0.3 秒" },
    -- 邊界符文冠冕(風鷹狩獵者)  iteminfo_new.lua L400958
    { Item = 400985, Skills = {"WH_WILD_WALK"}, Seconds = 30, Partners = {700119}, Grade = 4, Sum = 24,
      Effects = {"SubSkillDelay(5330, 150)",
                 "AddExtParam(1, 52, 30 * {weapon})",
                 "AddExtParam(1, 253, {weapon})",
                 "AddDamage_CRI(1, 4 * {weapon})"},
      Description = "武器每 +1，CRI +3、C.Rate +1、暴擊傷害 +4%。毀滅風暴冷卻 −0.15 秒" },
    -- 邊界符文冠冕(夜行使)  iteminfo_new.lua L401063
    { Item = 400988, Skills = {"NW_HIDDEN_CARD"}, Seconds = 150, Partners = {810049}, Grade = 4, Sum = 24, Learned = {{5500, 4}},
      Effects = {"AddExtParam(1, 52, 250)",
                 "AddExtParam(1, 253, 15)",
                 "AddIgnore_RES_RacePercent(0, 15)",
                 "AddIgnore_RES_RacePercent(1, 15)",
                 "AddIgnore_RES_RacePercent(2, 15)",
                 "AddIgnore_RES_RacePercent(3, 15)",
                 "AddIgnore_RES_RacePercent(4, 15)",
                 "AddIgnore_RES_RacePercent(5, 15)",
                 "AddIgnore_RES_RacePercent(6, 15)",
                 "AddIgnore_RES_RacePercent(7, 15)",
                 "AddIgnore_RES_RacePercent(8, 15)",
                 "AddIgnore_RES_RacePercent(9, 15)"},
      Description = "CRI +25、C.Rate +15、忽略非玩家種族物理抵抗力 15%" },
    -- 邊界符文冠冕(天帝)  iteminfo_new.lua L401098
    { Item = 400989, Skills = {"SKE_ENCHANTING_SKY"}, Seconds = 150, Partners = {540111}, Grade = 4, Sum = 24, Learned = {{5502, 5}, {5467, 5}},
      Effects = {"AddExtParam(1, 52, 150)", "AddExtParam(1, 253, 10)"},
      FollowUp = "天晨一陽追加天氣神陽與天陽 Lv.5",
      Description = "CRI +15、C.Rate +10" },
    -- 需另判斷觸發機率
    -- 機械鋁合金改造靴  iteminfo_new.lua L108719
    { Item = 470120, Skills = {"NC_ARMSCANNON", "GN_CARTCANNON"}, Seconds = 10, Requires = {32259}, Chance = 3,
      Effects = {"AddRangeAttackDamage(1, 30)"},
      Description = "遠距離物傷 +30%" },
    -- 機械鋁合金改造靴  iteminfo_new.lua L108719
    { Item = 470120, Skills = {"NC_AXETORNADO", "GN_CART_TORNADO"}, Seconds = 10, Requires = {28429}, Chance = 3,
      Effects = {"AddMeleeAttackDamage(1, 30)"},
      Description = "近距離物傷 +30%" },
    -- 幻影聖光之戟  iteminfo_new.lua L115226
    { Item = 630006, Skills = {"LG_OVERBRAND"}, Seconds = 10, Requires = {450145}, Sum = 22, Chance = 0,
      Effects = {"AddExtParam(1, 41, 50)", "RaceAddDamage(5, 50)", "RaceAddDamage(6, 50)"},
      Description = "ATK +50，對魚貝型與惡魔型物傷 +50%" },
    -- 幻影黃金勒克斯手槍  iteminfo_new.lua L158634
    { Item = 32301, Skills = {"RL_FIREDANCE"}, Seconds = 10, Requires = {19344}, Sum = 22, Chance = 0,
      Effects = {"AddExtParam(1, 41, 100)", "AddRangeAttackDamage(1, 15)"},
      Description = "ATK +100、遠距離物傷 +15%" },
    -- 幻影屠殺者格林機槍  iteminfo_new.lua L158711
    { Item = 28254, Skills = {"RL_R_TRIP"}, Seconds = 10, Requires = {22190}, Sum = 22, Chance = 0,
      Effects = {"AddExtParam(1, 41, 50)", "RaceAddDamage(2, 50)", "RaceAddDamage(6, 50)"},
      Description = "ATK +50，對動物型與惡魔型物傷 +50%" },
    -- 影子盜賊耳環  iteminfo_new.lua L241231
    { Item = 28391, Skills = {"TF_THROWSTONE"}, Seconds = 5, Chance = 20,
      Effects = {"AddExtParam(1, 41, 30 + 10 * {refine})", "AddExtParam(1, 50, 30 + 10 * {refine})"},
      Description = "ATK、FLEE 各 +30，精煉每 +1 各再 +10" },
    -- 影子弓箭手耳環  iteminfo_new.lua L242376
    { Item = 28392, Skills = {"AC_DOUBLE"}, Seconds = 5, Chance = 20,
      Effects = {"AddExtParam(1, 41, 30 + 10 * {refine})", "AddExtParam(1, 49, 30 + 10 * {refine})"},
      Description = "ATK、HIT 各 +30，精煉每 +1 各再 +10" },
}
