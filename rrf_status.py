"""Replay target status intervals, in absolute replay seconds."""
from collections import defaultdict
from bisect import bisect_left, bisect_right
from math import sqrt
from struct import unpack_from


BODY = {1: "石化", 2: "冰凍", 3: "暈眩", 4: "睡眠", 6: "石化中", 7: "燃燒", 8: "白色監獄"}
HEALTH = ("中毒", "詛咒", "沉默", "混亂", "黑暗", "天使之障壁", "出血", "劇毒", "恐懼")
LEX_AETERNA = 22
RELIEVE_DAMAGE = 1166
INSIGNIAS = (2465, 2466, 2467, 2468)
FIELD_SECONDS = 60

# ZC_SKILL_ENTRY effect IDs (not cast skill IDs). A zero radius is one tile.
# Effect ID -> (skill ID if unambiguous, color).
GROUND_EFFECTS = {
    126: (12, "#FF56CA"),
    127: (18, "#FC552F"),
    131: (70, "#FFCD44"),
    133: (25, "#23C9BD"),
    134: (None, "#8463EB"),
    141: (87, "#65CDFF"),
    142: (92, "#967349"),
    154: (285, "#F27D18"),
    155: (286, "#2A8DEB"),
    156: (287, "#21AF79"),
    157: (288, "#C78932"),
    224: (2450, "#77A921"),
    241: (2465, "#F92829"),
    242: (2466, "#245CFF"),
    243: (2467, "#00BC81"),
    244: (2468, "#FFA714"),
    259: (774, "#EE335F"),
    267: (5217, "#8B53DC"),
    268: (775, "#9FBE40"),
    269: (5221, "#AD6431"),
    270: (5218, "#B5612D"),
    271: (5222, "#DA4E96"),
    273: (5229, "#FA7221"),
    275: (5267, "#E6B91E"),
    282: (5370, "#8354EE"),
    283: (5371, "#8F35BB"),
    284: (5372, "#C51748"),
    297: (5486, "#0096B8"),
    298: (None, "#FF9A00"),
    299: (5487, "#177BEC"),
}


# 研究備註：RagnarokReplay_0001.rrf 的效果 134，僅供後續驗證，以下觀察不參與辨識。
# 未辨識的 960 筆中，120 筆是初始快照（無半徑）；其餘 840 筆的存續時間中位數如下：
#   半徑 0：807 筆，244 ms，接近地面衝擊（770）的 277 ms。
#   半徑 3： 33 筆，690 ms，接近隕石雨（769）的 727 ms。
# 其中 838 筆來自 10 個缺少同來源 0x0117 的 ID，可能與視野外施法有關，尚未證實。
# 另 2 筆在 86.151 秒有同來源、同毫秒的 769 施法封包，但中心相差 1 格。
# 後續可跨副本驗證座標容差、地板排列與本場約 12 秒的攻擊週期，勿單憑半徑判定。
#
# 134 is shared. Index observed layouts by unit radius, with the expected
# cast skill and maximum tile offset from the cast center. Negative display
# keys distinguish inferred skills from unsigned wire effect IDs.
_SHARED_LAYOUTS = {
    (134, 0): ((770, 2),),
    (134, 1): ((89, 4),),
    (134, 3): ((769, 0),),
    (298, 0): ((5485, 0), (5486, 0)),
}
_SHARED_STYLES = {
    -770: (134, "#D79553"),
    -769: (134, "#FF6348"),
    -89: (134, "#65BFFF"),
    -5485: (298, "#FF9A00"),
    -5486: (298, "#0096B8"),
}


def skill_label(skill, skill_names):
    return (skill_names.get(skill) or "").strip() or f"技能 ID {skill}"


def ground_effect_style(effect, skill_names):
    if effect <= -65536:
        raw, skill = divmod(-effect, 65536)
        return skill_label(skill, skill_names), ground_effect_style(raw, skill_names)[1]
    if effect in _SHARED_STYLES:
        return skill_label(-effect, skill_names), _SHARED_STYLES[effect][1]
    colors = ("#657DEE", "#B758CB", "#209BA8", "#BB8124")
    skill, color = GROUND_EFFECTS.get(effect, (None, colors[effect % len(colors)]))
    if skill is None:
        return f"未辨識地板效果 {effect}", color
    return skill_label(skill, skill_names), color


def ground_effect_description(effect, skill_names):
    name = ground_effect_style(effect, skill_names)[0]
    if effect <= -65536:
        raw, skill = divmod(-effect, 65536)
        if (skill_names.get(skill) or "").strip():
            name += f"（技能 ID {skill}）"
        return f"{name}　地板效果 {raw}"
    if effect in _SHARED_STYLES:
        if (skill_names.get(-effect) or "").strip():
            name += f"（技能 ID {-effect}）"
        return f"{name}　地板效果 {_SHARED_STYLES[effect][0]}"
    skill = GROUND_EFFECTS.get(effect, (None,))[0]
    if skill and (skill_names.get(skill) or "").strip():
        return f"{name}（技能 ID {skill}）"
    return name


def _ground_cast_groups(entries, ms, index, window_ms, direction):
    """Direction describes the ground unit relative to the cast. Break ties by packet order."""
    split = bisect_left(entries, (ms, index))
    groups = []
    if direction != "before":
        start = bisect_left(entries, (ms - window_ms,))
        groups.append(entries[start:split][::-1])
    if direction != "after":
        stop = bisect_left(entries, (ms + window_ms + 1,))
        groups.append(entries[split:stop])
    return groups


def _match_ground_cast(entries, ms, index, x, y, window_ms=20, direction="both"):
    groups = _ground_cast_groups(entries, ms, index, window_ms, direction)
    for group in groups:
        exact = [c for c in group if c[3:] == (x, y)]
        if exact:
            if abs(exact[0][1] - index) == 1 or len({c[2] for c in exact}) == 1:
                return exact[0], True
            return None, False
    # Some casts report the caster's position. Never learn a mapping from time alone.
    for group in groups:
        if group:
            return (group[0], False) if len(group) == 1 else (None, False)
    return None, False


class GroundSkillTimeline:
    """Replay the visible ground units by ID, independently of damage filtering."""

    def __init__(self, snapshot=None, map_events=(), match_window_ms=20, match_direction="both",
                 shared_window_ms=100):
        self.events = []
        self.active = {}
        self.cursor = 0
        self.cells = {}
        self.learned_skills = {}
        self._cast_evidence = defaultdict(lambda: defaultdict(set))
        self.match_window_ms = max(0, int(match_window_ms or 0))
        self.shared_window_ms = max(0, int(shared_window_ms or 0))
        self.match_direction = match_direction if match_direction in ("before", "after", "both") else "both"
        if snapshot is None:
            self.times = []
            return
        for event in map_events:
            if (event["kind"] == "map_change" and event["time"] > 0
                    and not event.get("map_change_source", "").startswith("packet")):
                self.events.append((round(event["time"] * 1000), None, None))
        # 錄影前已存在的地板單位存於容器 17 的 0x011F 快照。
        # 必須先於第 0 毫秒的即時封包套用，後續可用同一 UID 正常移除。
        for chunk in snapshot.chunks:
            if chunk.data[:2] in (b"\x1f\x01", b"\xc8\x0b"):
                self._add_entry(0, chunk.data)
        # Ground entries can precede the cast notification in the same batch.
        changes = sorted(e[0] for e in self.events)
        casts = defaultdict(list)
        segment = 0
        for index, packet in enumerate(snapshot.packets):
            if packet.header in (0x0091, 0x0092, 0x0AC7):
                segment += 1
            elif packet.header == 0x0117 and len(packet.data) >= 18:
                skill, owner, _, x, y = unpack_from("<HIhhh", packet.data, 2)
                if owner and skill:
                    ms = packet.time_ms
                    key = segment, bisect_right(changes, ms), owner
                    casts[key].append((ms, index, skill, x, y))
                    if -skill in _SHARED_STYLES:
                        casts[(*key, skill)].append((ms, index, x, y))
        for entries in casts.values():
            entries.sort()
        segment = 0
        for index, packet in enumerate(snapshot.packets):
            op, data, ms = packet.header, packet.data, packet.time_ms
            if op in (0x011F, 0x0BC8):
                self._add_entry(ms, data, casts, (segment, bisect_right(changes, ms)), index)
            elif op == 0x0120 and len(data) == 6:
                self.events.append((ms, unpack_from("<I", data, 2)[0], None))
            elif op == 0x0B30 and len(data) >= 8 and len(data) % 4 == 0 and unpack_from("<H", data, 2)[0] == len(data):
                for offset in range(4, len(data), 4):
                    self.events.append((ms, unpack_from("<I", data, offset)[0], None))
            elif op in (0x0091, 0x0092, 0x0AC7):
                segment += 1
                self.events.append((ms, None, None))
        # Count distinct casts, not individual tiles. Never propagate shared or conflicting IDs.
        for effect, evidence in self._cast_evidence.items():
            if len(evidence) == 1:
                skill, indices = next(iter(evidence.items()))
                known = GROUND_EFFECTS.get(effect, (None,))[0]
                if len(indices) >= 2 and known in (None, skill):
                    self.learned_skills[effect] = skill
        self._cast_evidence.clear()
        for i, (ms, uid, field) in enumerate(self.events):
            if field and field[0] > 0:
                raw = field[0]
                skill = self.learned_skills.get(raw) or GROUND_EFFECTS.get(raw, (None,))[0]
                if skill:
                    key = -((raw << 16) | skill)
                    self.events[i] = (ms, uid, (key, *field[1:]))
        self.events.sort(key=lambda e: e[0])
        self.times = [e[0] for e in self.events]

    def _add_entry(self, ms, data, casts=None, segment=(), index=0):
        if len(data) == 16 and data[:2] == b"\x1f\x01":
            uid, x, y, effect, visible = unpack_from("<I4xHHBB", data, 2)
            # 舊格式只記錄單位所在格，沒有半徑。領域每格有獨立 UID。
            radius = 1 if effect in (241, 242, 243, 244) else 0
        elif len(data) == 27 and data[:4] == b"\xc8\x0b\x1b\x00":
            uid, owner, x, y, effect, radius, visible = unpack_from("<II4xHHIBB", data, 4)
            layouts = _SHARED_LAYOUTS.get((effect, radius))
            if visible and casts and layouts:
                matches = []
                for skill, offset in layouts:
                    candidates = casts.get((*segment, owner, skill), ())
                    groups = _ground_cast_groups(candidates, ms, index, self.shared_window_ms,
                                                 self.match_direction)
                    if any(max(abs(cx - x), abs(cy - y)) <= offset
                           for group in groups for _, _, cx, cy in group):
                        matches.append(skill)
                if len(matches) == 1:
                    effect = -matches[0]
            elif (visible and casts and effect and effect not in (134, 298)
                  and uid and max(x, y) <= 1023 and radius <= 15):
                cast, exact = _match_ground_cast(
                    casts.get((*segment, owner), ()), ms, index, x, y,
                    self.match_window_ms, self.match_direction
                )
                if cast:
                    skill = cast[2]
                    known = GROUND_EFFECTS.get(effect, (None,))[0]
                    if exact:
                        self._cast_evidence[effect][skill].add(cast[1])
                    if exact or not known or known == skill:
                        effect = -((effect << 16) | skill)
        else:
            return
        if not uid or x > 1023 or y > 1023 or radius > 15:
            return
        # 未收錄名稱的效果仍有有效座標與範圍，保留原始編號供小地圖顯示。
        field = (effect, x, y, radius) if visible and effect else None
        self.events.append((ms, uid, field))

    def at(self, sec):
        stop = bisect_right(self.times, sec * 1000 + 1e-6)
        if stop == self.cursor:
            return self.cells
        if stop < self.cursor:
            self.active.clear()
            self.cursor = 0
        for _, uid, field in self.events[self.cursor:stop]:
            if uid is None:
                self.active.clear()
            elif field is None:
                self.active.pop(uid, None)
            else:
                self.active[uid] = field
        self.cursor = stop
        tiles = defaultdict(set)
        for effect, x, y, radius in self.active.values():
            for tx in range(x - radius, x + radius + 1):
                for ty in range(y - radius, y + radius + 1):
                    tiles[tx, ty].add(effect)
        self.cells = {cell: tuple(sorted(effects)) for cell, effects in tiles.items()}
        return self.cells


def _field_overlap(event, until, cx, cy):
    """Intersect the projected walk and subsequent stop with a 3×3 cell field."""
    start = event["time"]
    if event["kind"] != "move":
        if abs(event["x"] - cx) <= 1 and abs(event["y"] - cy) <= 1:
            return start, until
        return None

    x, y = event["from_x"], event["from_y"]
    dx, dy = event["to_x"] - x, event["to_y"] - y
    short, long = sorted((abs(dx), abs(dy)))
    duration = max(.05, (long + (sqrt(2) - 1) * short) * (event.get("speed") or 150) / 1000)
    # Use the minimap's next position correction only within this visible segment.
    dt = until - start
    if event.get("_next_pos_time") == until and .02 < dt <= duration * 1.25:
        dx, dy = event["_next_pos_x"] - x, event["_next_pos_y"] - y
        duration = dt
    enter, leave = start, until
    for pos, delta, center in ((x, dx, cx), (y, dy, cy)):
        if not delta:
            if abs(pos - center) > 1:
                return None
            continue
        lo, hi = sorted(((center - 1.5 - pos) / delta, (center + 1.5 - pos) / delta))
        if hi <= 0 or lo > 1:
            return None
        enter = max(enter, start + lo * duration)
        if hi < 1:
            leave = min(leave, start + hi * duration)
    return (enter, leave) if enter < leave else None


def monster_field_intervals(packets, events, skill_names):
    """Return observed visibility gaps and estimated field coverage by monster AID."""
    gaps = defaultdict(list)
    coverage = defaultdict(lambda: defaultdict(list))
    if not packets:
        return {}, {}
    end = packets[-1].time_ms / 1000
    changes = [e["time"] for e in events if e["kind"] == "map_change"]
    fields, starts, previous = [], [], {}
    for packet in packets:
        if packet.header != 0x0117 or len(packet.data) < 18:
            continue
        skill, caster, level, x, y = unpack_from("<HIhhh", packet.data, 2)
        if skill not in INSIGNIAS or not caster or not (1 <= level <= 3 and 0 <= x <= 1023 and 0 <= y <= 1023):
            continue
        start = packet.time_ms / 1000
        next_map = bisect_right(changes, start)
        stop = min(start + FIELD_SECONDS, changes[next_map] if next_map < len(changes) else end)
        key = caster, skill
        if key in previous:
            old = previous[key]
            old[1] = min(old[1], start)
        previous[key] = [start, stop, x, y, skill]
        starts.append(start)
        fields.append(previous[key])

    positions, hidden = {}, {}

    def close_segment(aid, now):
        if aid in hidden:
            start = hidden.pop(aid)
            if start < now:
                gaps[aid].append((start, now))
        event = positions.pop(aid, None)
        if not event or now <= event["time"]:
            return
        first = bisect_left(starts, event["time"] - FIELD_SECONDS)
        for start, stop, x, y, skill in fields[first:bisect_left(starts, now)]:
            if stop <= event["time"]:
                continue
            interval = _field_overlap(event, now, x, y)
            if interval:
                a, b = max(interval[0], start), min(interval[1], stop)
                if a < b:
                    coverage[aid][skill_label(skill, skill_names)].append((a, b))

    for event in events:
        kind, now, aid = event["kind"], event["time"], event.get("aid")
        if kind == "map_change":
            for actor in positions.keys() | hidden.keys():
                close_segment(actor, now)
        elif kind == "vanish":
            if aid in hidden and event["mode"] == 0:
                continue
            was_visible = aid in positions
            close_segment(aid, now)
            if was_visible and event["mode"] == 0:
                hidden[aid] = now
        elif kind in ("move", "spawn", "stand") or (kind == "stop" and aid in positions):
            close_segment(aid, now)
            if aid and (kind == "stop" or event.get("object_type") == 5):
                positions[aid] = event
    for actor in positions.keys() | hidden.keys():
        close_segment(actor, end)
    _merge_intervals(coverage)
    return dict(gaps), dict(coverage)


def _hit_target(op, data):
    """Only positive HP damage can consume Lex. Use packet order even within one ms."""
    if op == 0x01DE and len(data) >= 33:
        if unpack_from("<i", data, 24)[0] > 0:
            return unpack_from("<I", data, 8)[0]
    elif op in (0x02E1, 0x08C8) and len(data) >= 33:
        if op == 0x08C8 and (len(data) < 34 or data[26]):
            return None
        offhand = 30 if op == 0x08C8 else 29
        if unpack_from("<i", data, 22)[0] > 0 or unpack_from("<i", data, offhand)[0] > 0:
            return unpack_from("<I", data, 6)[0]


def monster_hp_by_hit(packets):
    """Associate reported HP with a nearby hit on the same visible monster."""
    jobs, last, pending = {}, {}, {}
    result = defaultdict(list)
    sense = None
    offsets = {0x09FD: 79, 0x09FE: 72, 0x09FF: 73}

    def record(aid, now, hp, maximum, op):
        if hp == 0xFFFFFFFF:
            return
        if maximum in (None, 0, 0xFFFFFFFF) or maximum < hp:
            maximum = None
        sample = (now, hp, maximum, op)
        hit = last.get(aid)
        if hit and 0 <= now - hit.time_ms <= 2000:
            result[hit.index].append(sample)
        else:
            pending[aid] = sample

    for p in packets:
        op, d, now = p.header, p.data, p.time_ms
        if op in (0x0091, 0x0092, 0x0AC7):
            jobs.clear()
            last.clear()
            pending.clear()
            sense = None
        elif op == 0x0080 and len(d) >= 6:
            aid = unpack_from("<I", d, 2)[0]
            jobs.pop(aid, None)
            last.pop(aid, None)
            pending.pop(aid, None)
        elif op in offsets and len(d) >= offsets[op] + 8 and d[4] == 5:
            aid = unpack_from("<I", d, 5)[0]
            jobs[aid] = unpack_from("<H", d, 23)[0]
            maximum, hp = unpack_from("<II", d, offsets[op])
            record(aid, now, hp, maximum, op)
        elif op == 0x0A36 and len(d) == 7:
            # Monster HP bar: 20 steps, not an absolute HP reading.
            aid, steps = unpack_from("<IB", d, 2)
            if steps <= 20:
                record(aid, now, steps, 20, op)
        elif op in (0x0977, 0x080E) and len(d) == 14:
            aid, hp, maximum = unpack_from("<III", d, 2)
            if op == 0x0977 or aid in jobs:  # 080E 也會回報隊員 HP
                record(aid, now, hp, maximum, op)
        elif op == 0x07FB and len(d) >= 16 and unpack_from("<H", d, 14)[0] == 93:
            sense = (now, unpack_from("<I", d, 6)[0])
        elif op == 0x018C and len(d) == 29:
            job = unpack_from("<H", d, 2)[0]
            candidates = [a for a, j in jobs.items() if j == job]
            if sense and 0 <= now - sense[0] <= 1000 and sense[1] in candidates:
                candidates = [sense[1]]
            sense = None
            if len(candidates) == 1:
                record(candidates[0], now, unpack_from("<I", d, 8)[0], None, op)
        else:
            aid = _hit_target(op, d)
            if aid:
                last[aid] = p
                sample = pending.pop(aid, None)
                if sample and 0 <= now - sample[0] <= 2000:
                    result[p.index].append(sample)
    return dict(result)


def damage_reduction_label(value=None):
    return "減傷" if value is None else f"減傷 {value}%"


def target_status_intervals(packets, metadata, *, markers=None, hit_states=None):
    """Keep option snapshots and timed EFSTs independent until their labels are merged."""
    active = defaultdict(dict)
    spans = defaultdict(lambda: defaultdict(list))

    def label_for(key):
        if key == RELIEVE_DAMAGE:
            return damage_reduction_label()
        if isinstance(key, str):
            return key
        return metadata.get(key, {}).get("name") or (
            "天使之怒" if key == LEX_AETERNA else f"狀態 ID {key}"
        )

    def mark(aid, key, now, kind):
        if markers is not None:
            current = active.get(aid, {}).get(key)
            row = markers.setdefault(aid, {}).setdefault(current[2] if current else label_for(key), [])
            row.append((now / 1000, kind))

    def finish(aid, key, now):
        start, deadline, label = active[aid].pop(key)
        end = min(now, deadline)
        if end > start:
            spans[aid][label].append((start / 1000, end / 1000))

    def clear(aid, now):
        for key in list(active.get(aid, ())):
            finish(aid, key, now)
        active.pop(aid, None)

    now = 0
    for packet in packets:
        op, data, now = packet.header, packet.data, packet.time_ms
        if op in (0x01DE, 0x02E1, 0x08C8):
            # Capture before consuming Lex. Multiple hits can share a millisecond.
            if hit_states is not None and len(data) >= 12:
                target = unpack_from("<I", data, 8 if op == 0x01DE else 6)[0]
                hit_states[packet.index] = tuple(sorted({
                    label for key, (_, deadline, label) in active.get(target, {}).items()
                    if now < deadline or (key == LEX_AETERNA and now == deadline)
                }))
            aid = _hit_target(op, data)
            lex = active.get(aid, {}).get(LEX_AETERNA)
            if lex:
                if now <= lex[1]:
                    mark(aid, LEX_AETERNA, now, "hit")
                finish(aid, LEX_AETERNA, now)
            continue
        if op in (0x0091, 0x0092, 0x0AC7):
            for aid in list(active):
                clear(aid, now)
            continue
        if op == 0x0080 and len(data) >= 7:
            clear(unpack_from("<I", data, 2)[0], now)
            continue

        if op == 0x0229 and len(data) >= 15:
            aid, body, health = unpack_from("<IHH", data, 2)
        elif op in (0x09FD, 0x09FE, 0x09FF) and len(data) >= 19 and data[4] == 5:
            aid = unpack_from("<I", data, 5)[0]
            body, health = unpack_from("<HH", data, 15)
        else:
            if op == 0x0984 and len(data) >= 28:
                aid, key, total, left = unpack_from("<IHII", data, 2)
                state = 1
            elif op in (0x0196, 0x043F, 0x0983) and len(data) >= 9:
                key, aid, state = unpack_from("<HIB", data, 2)
                if op == 0x0983 and len(data) >= 29:
                    total, left = unpack_from("<II", data, 9)
                elif op == 0x043F and len(data) >= 25:
                    total = left = unpack_from("<I", data, 9)[0]
                elif op == 0x0196:
                    total = left = 0
                else:
                    continue
            else:
                continue
            if not aid or state not in (0, 1):
                continue
            if not state:
                # Preserve end-only packets and immediate reapplications even if
                # the interval merger has no visible gap to paint.
                mark(aid, key, now, "end")
            previous = active[aid].get(key)
            if previous:
                # A repeated icon without a timer must not extend a timed effect.
                if state and op == 0x0196 and previous[1] > now:
                    continue
                finish(aid, key, now)
            if state:
                indefinite = (total, left) in ((0, 0), (9999, 9999)) or max(total, left) >= 0xFFFF0000
                label = label_for(key)
                if key == RELIEVE_DAMAGE and op != 0x0196:
                    offset = {0x043F: 13, 0x0983: 17, 0x0984: 16}[op]
                    label = damage_reduction_label(unpack_from("<i", data, offset)[0])
                active[aid][key] = (now, float("inf") if indefinite else now + left, label)
            continue

        options = {name for bit, name in enumerate(HEALTH) if health & (1 << bit)}
        if body in BODY:
            options.add(BODY[body])
        for key in list(active[aid]):
            if isinstance(key, str) and key not in options:
                finish(aid, key, now)
        for key in options:
            active[aid].setdefault(key, (now, float("inf"), key))

    for aid in list(active):
        clear(aid, now)
    _merge_intervals(spans)
    return dict(spans)


def _merge_intervals(spans):
    for rows in spans.values():
        for label, intervals in rows.items():
            merged = []
            for start, end in sorted(intervals):
                if merged and start <= merged[-1][1]:
                    merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
                else:
                    merged.append((start, end))
            rows[label] = merged
