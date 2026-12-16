"""Build skill trees from decompiled client tables, without executing Lua."""
from pathlib import Path
import re

from rune_data import read_rune_tables


SKILL_CODE_ALIASES = {"BA_FROSTJOKER": "BA_FROSTJOKE"}
# These quest skills are absent from some client layout pages.
EXTRA_JOB_SKILLS = {
    "Merchant": ("ALL_BUYING_STORE", "MC_CARTDECORATE"),
    "Supernovice": ("ALL_BUYING_STORE", "MC_CARTDECORATE"),
}


def normalize_skill_code(code):
    return SKILL_CODE_ALIASES.get(code, code)


def read_client_table(text, table_name):
    if text.startswith("\x1bLua"):
        raise ValueError(f"{table_name} 必須先解編譯成 Lua 文字")
    # Preserve symbolic IDs; no numeric skillid/jobid dependency is necessary.
    namespace = {"true": True, "false": False, "nil": None}
    for prefix in ("SKID", "JOBID"):
        namespace[prefix] = {name: name for name in re.findall(rf'\b{prefix}\.(\w+)', text)}
    text = re.sub(r'--\[\[.*?\]\]', '', text, flags=re.S)
    try:
        read_rune_tables(text, namespace)
        result = namespace[table_name]
    except (ValueError, KeyError, IndexError) as exc:
        raise ValueError(f"{table_name} 解析失敗：{exc}") from exc
    if not isinstance(result, dict) or not result:
        raise ValueError(f"{table_name} 沒有有效資料")
    return result


def parse_skill_info(text):
    return {normalize_skill_code(code): row for code, row in
            read_client_table(text, "SKILL_INFO_LIST").items()}


def parse_skill_descriptions(text):
    result = {}
    for code, row in read_client_table(text, "SKILL_DESCRIPT").items():
        if isinstance(row, dict):
            lines = [row[key] for key in sorted(k for k in row if isinstance(k, int))]
            # Client colour control sequences have no meaning in Qt tooltips.
            result[normalize_skill_code(code)] = re.sub(
                r'\^[0-9a-fA-F]{6}', '', '\n'.join(str(line) for line in lines))
    return result


def build_client_skill_trees(info, positions, job_dict, *, job_key=None):
    """Return the existing tree structure with job-specific prerequisites resolved."""
    chains = {job: [job] for job in positions}
    for entry in job_dict.values():
        job = entry.get("id_jobneme")
        if job:
            chains[job] = [name for name in str(entry.get("id_jobneme_OL") or '').split('/') if name] + [job]
    result = {}
    for job, chain in chains.items():
        if job_key is not None and job != job_key:
            continue
        rows = {}
        for stage in chain:
            codes = list(positions.get(stage, {})) + list(EXTRA_JOB_SKILLS.get(stage, ()))
            for raw_code in codes:
                code = normalize_skill_code(raw_code)
                source = info.get(code)
                if not source:
                    raise ValueError(f"{stage} 的技能 {code} 不在 SkillInfoList.lub")
                maximum = source.get("MaxLv")
                if not isinstance(maximum, int) or maximum < 1:
                    raise ValueError(f"{stage} 的技能 {code} 缺少有效 MaxLv")
                requirements = source.get("_NeedSkillList", {})
                overrides = source.get("NeedSkillList", {})
                # An override is a replacement, including an explicitly empty table.
                for ancestor in reversed(chain[:chain.index(stage) + 1]):
                    override_key = "JT_" + ancestor.upper()
                    if override_key in overrides:
                        requirements = overrides[override_key]
                        break
                quest = source.get("Type") in ("Quest", "Soul") or code in EXTRA_JOB_SKILLS.get(stage, ())
                rows[code] = {
                    "Name": code, "MaxLevel": maximum, "QuestSkill": quest,
                    "Requires": [
                        {"Name": normalize_skill_code(value[1]), "Level": value.get(2, 1)}
                        for value in requirements.values() if isinstance(value, dict) and 1 in value
                    ],
                }
        result[job] = {"inherit": {}, "tree": list(rows.values())}
    return result


def load_client_skill_sources(data_dir, job_dict, parse_positions, *, job_key=None):
    folder = Path(data_dir)
    positions = parse_positions((folder / "skilltreeview.lub").read_text(encoding="utf-8-sig"))
    info = parse_skill_info((folder / "SkillInfoList.lub").read_text(encoding="utf-8-sig"))
    return build_client_skill_trees(info, positions, job_dict, job_key=job_key), positions
