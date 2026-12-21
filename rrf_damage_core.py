"""Shared Qt-free replay packet decoders used by desktop and Web."""
from bisect import bisect_left, bisect_right

PENDING_SOURCE_FILTER = -1


def matches_replay_source(row, source_filter=None, include_zero=False):
    if not include_zero and int(row.get('damage', 0) or 0) <= 0:
        return False
    pending = row.get('source_status') in ('candidate', 'unresolved')
    if source_filter == PENDING_SOURCE_FILTER:
        return pending
    if source_filter is not None:
        return row.get('sid', row.get('source')) == source_filter
    return not pending


class ReplaySourceIndex:
    """Index unit lifetimes and retain uncertain owner candidates for replay inspection."""

    def __init__(self, snapshot):
        self.units = {}
        self.actors = set()
        self.casts = {}
        active = {}
        session = snapshot.chunks_for(3)
        if len(session) > 1 and len(session[1].data) >= 4:
            self.actors.add(int.from_bytes(session[1].data[:4], 'little'))
        for chunk in snapshot.chunks_for(7):
            for member in split_groupinfo_members([f'{byte:02X}' for byte in chunk.data]):
                if len(member) > 72 and member[:2] == ['FB', '00']:
                    self.actors.add(decode_group_member(member)['sid'])
        for chunk in getattr(snapshot, 'chunks', []):
            self._add_unit(chunk.data, 0, active, initial=True)
            if chunk.container_type == 15 and chunk.chunk_id in (214, 217):
                self._add_actor(chunk.data)
        for packet in sorted(snapshot.packets, key=lambda packet: (packet.time_ms, packet.index)):
            data = packet.data
            time = packet.time_ms
            self._add_actor(data)
            if self._add_unit(data, time, active):
                continue
            if packet.header == 0x0120 and len(data) == 6:
                unit = int.from_bytes(data[2:6], 'little')
                record = active.pop(unit, None)
                if record is not None:
                    record['end'] = time
            elif packet.header in (0x0091, 0x0092, 0x0AC7):
                for record in active.values():
                    record['end'] = time
                active.clear()
            elif packet.header == 0x0117 and len(data) >= 18:
                skill = int.from_bytes(data[2:4], 'little')
                owner = int.from_bytes(data[4:8], 'little')
                self.casts.setdefault(skill, []).append((time, packet.index, owner))
        self.actors.discard(0)
        self.unit_times = {unit: [record['start'] for record in records] for unit, records in self.units.items()}

    def _add_actor(self, data):
        header = int.from_bytes(data[:2], 'little')
        if header in (0x09FD, 0x09FE, 0x09FF) and len(data) >= 13:
            self.actors.add(int.from_bytes(data[5:9], 'little'))

    def _add_unit(self, data, time, active, initial=False):
        header = int.from_bytes(data[:2], 'little')
        sizes = {0x011F: 16, 0x01C9: 97, 0x08C7: 20, 0x099F: 23, 0x09CA: 23, 0x0BC8: 27}
        if header not in sizes or len(data) != sizes[header]:
            return False
        offset = 2 if header in (0x011F, 0x01C9) else 4
        if offset == 4 and int.from_bytes(data[2:4], 'little') != len(data):
            return False
        unit = int.from_bytes(data[offset:offset + 4], 'little')
        owner = int.from_bytes(data[offset + 4:offset + 8], 'little')
        if not unit or not owner or unit == owner:
            return False
        previous = active.get(unit)
        if previous is not None:
            previous['end'] = time
        record = {'start': time, 'end': None, 'owner': owner, 'initial': initial}
        self.units.setdefault(unit, []).append(record)
        active[unit] = record
        return True

    def _cast_candidates(self, skill, time, index, window_ms, direction):
        casts = self.casts.get(skill, ())
        # Without a packet index, equal timestamps are eligible on either side.
        split = (time, index) if index is not None else (time + 1,)
        if direction != 'before':
            stop = bisect_left(casts, split)
            if stop and (window_ms is None or time - casts[stop - 1][0] <= window_ms):
                start = bisect_left(casts, (casts[stop - 1][0],))
                return sorted({owner for _, _, owner in casts[start:stop]})
        if direction != 'after':
            start = bisect_left(casts, split if index is not None else (time,))
            if start < len(casts) and (window_ms is None or casts[start][0] - time <= window_ms):
                stop = bisect_left(casts, (casts[start][0] + 1,))
                return sorted({owner for _, _, owner in casts[start:stop]})
        return []

    def resolve(self, source, skill, time, *, index=None, window_ms=None, direction='after'):
        result = {'source': source, 'raw_source': source, 'source_status': 'unresolved',
                  'source_method': 'unresolved', 'source_candidates': []}
        records = self.units.get(source, [])
        position = bisect_right(self.unit_times.get(source, []), time) - 1
        if position >= 0:
            record = records[position]
            if record['end'] is None or time < record['end']:
                first = bisect_left(self.unit_times[source], record['start'])
                owners = sorted({candidate['owner'] for candidate in records[first:position + 1]})
                if len(owners) > 1:
                    result.update(source_status='candidate', source_method='ambiguous_unit', source_candidates=owners)
                    return result
                result.update(source=record['owner'], source_status='confirmed',
                              source_method='initial_unit' if record['initial'] else 'unit')
                return result
        if source in self.actors:
            result.update(source_status='confirmed', source_method='actor')
            return result
        if position >= 0:
            result.update(source_status='candidate', source_method='retired_unit',
                          source_candidates=[records[position]['owner']])
        elif records:
            result.update(source_status='candidate', source_method='future_unit',
                          source_candidates=sorted({record['owner'] for record in records if record['start'] == records[0]['start']}))
        else:
            candidates = self._cast_candidates(skill, time, index, window_ms, direction)
            if candidates:
                result.update(source_status='candidate', source_method='cast_time',
                              source_candidates=candidates)
        return result


def source_attribution_text(result):
    labels = {'actor': '單位 ID', 'unit': '技能實體 ID', 'initial_unit': '初始技能實體 ID',
              'retired_unit': '已移除實體的歷史建立者', 'future_unit': '後續建立紀錄的建立者',
              'cast_time': '施放時間候選', 'ambiguous_unit': '同時存在不同建立者', 'unresolved': '尚無來源對應'}
    label = labels.get(result.get('source_method'), '尚無來源對應')
    candidates = result.get('source_candidates', [])
    if candidates:
        label += ' · 待確認候選 ' + ', '.join(map(str, candidates))
    return f"原始來源 ID {result.get('raw_source', result.get('source', 0))} · {label}"

def format_motion_parameter(value):
    """Display the -1 motion sentinel as zero while retaining raw packet data."""
    if value == -1:
        return "0"
    if isinstance(value, (int, float)) and value < 0:
        return f"原始值 {value}"
    return str(value)


def resolve_ground_skill_source(history, skill_id, source_id, time, *, index=None,
                                window_ms=None, direction="after"):
    """Match a skill event to a nearby ground cast using the selected direction."""
    if source_id >= 100000:
        return source_id
    window_sec = None if window_ms is None else max(0, int(window_ms or 0)) / 1000.0
    def eligible(cast):
        delta = cast['time'] - time
        valid = delta <= 0 if direction == "after" else (delta >= 0 if direction == "before" else True)
        if index is not None and cast.get('index') is not None and abs(delta) < 1e-9:
            if direction == "after":
                valid = cast['index'] < index
            elif direction == "before":
                valid = cast['index'] > index
        return valid and (window_sec is None or abs(delta) <= window_sec)
    candidates = [cast for cast in history.get(skill_id, []) if eligible(cast)]
    if candidates:
        if direction == "before":
            return min(candidates, key=lambda cast: (cast['time'], cast.get('index', 0)))['sid']
        return min(candidates, key=lambda cast: (abs(cast['time'] - time), -cast.get('index', 0)))['sid']
    return source_id

def le_int(bs):
    if not bs:
        return 0
    return int("".join(reversed(bs)), 16)


def le_sint(bs):
    """Little-endian signed integer. Empty input returns 0."""
    if not bs:
        return 0
    raw = bytes(int(x, 16) for x in bs)
    return int.from_bytes(raw, byteorder="little", signed=True)


def _u8(h, off, default=0):
    return int(h[off], 16) if len(h) > off else default


def _u16(h, off, default=0):
    return le_int(h[off:off + 2]) if len(h) >= off + 2 else default


def _i16(h, off, default=0):
    return le_sint(h[off:off + 2]) if len(h) >= off + 2 else default


def _u32(h, off, default=0):
    return le_int(h[off:off + 4]) if len(h) >= off + 4 else default


def _i32(h, off, default=0):
    return le_sint(h[off:off + 4]) if len(h) >= off + 4 else default


def _packet_meta(hex_bytes):
    packet_id = _u16(hex_bytes, 0)
    return {
        "packet_id": packet_id,
        "packet_id_hex": f"0x{packet_id:04X}",
        "packet_size": len(hex_bytes),
        "raw_hex": " ".join(hex_bytes),
    }


def _decode_pos_dir(data):
    """Decode Ragnarok 3-byte packed position/direction."""
    if len(data) < 3:
        return {"x": 0, "y": 0, "dir": 0, "raw": " ".join(data)}
    p0, p1, p2 = (int(x, 16) for x in data[:3])
    x = (p0 << 2) | (p1 >> 6)
    y = ((p1 & 0x3F) << 4) | (p2 >> 4)
    direction = p2 & 0x0F
    return {"x": x, "y": y, "dir": direction, "raw": " ".join(data[:3])}


def _decode_move_data(data):
    """Decode Ragnarok 6-byte packed from/to movement coordinates."""
    if len(data) < 6:
        return {
            "from_x": 0, "from_y": 0, "to_x": 0, "to_y": 0,
            "sub_x": 0, "sub_y": 0, "raw": " ".join(data),
        }
    p = [int(x, 16) for x in data[:6]]
    from_x = (p[0] << 2) | (p[1] >> 6)
    from_y = ((p[1] & 0x3F) << 4) | (p[2] >> 4)
    to_x = ((p[2] & 0x0F) << 6) | (p[3] >> 2)
    to_y = ((p[3] & 0x03) << 8) | p[4]
    return {
        "from_x": from_x,
        "from_y": from_y,
        "to_x": to_x,
        "to_y": to_y,
        "sub_x": (p[5] >> 4) & 0x0F,
        "sub_y": p[5] & 0x0F,
        "raw": " ".join(data[:6]),
    }


def decode_act3(hex_bytes):
    """完整解碼普通攻擊封包 0x02E1 / 0x08C8。"""
    parsed = _packet_meta(hex_bytes)
    parsed.update({
        "skill_id": 0,
        "skill_name": "普通攻擊",
        "sid": _u32(hex_bytes, 2),
        "source_aid": _u32(hex_bytes, 2),
        "did": _u32(hex_bytes, 6),
        "target_did": _u32(hex_bytes, 6),
        "start_time": _u32(hex_bytes, 10),
        "attack_mt": _i32(hex_bytes, 14),
        "attacked_mt": _i32(hex_bytes, 18),
        "damage": _i32(hex_bytes, 22),
        "level": 1,
    })
    # 舊 UI 相容鍵，數值取自封包的攻擊與受擊動作時間（毫秒）。
    parsed["skill_delay"] = parsed["attack_mt"]
    parsed["global_delay"] = parsed["attacked_mt"]

    if len(hex_bytes) >= 34:  # 0x08C8
        parsed.update({
            "layout": "0x08C8",
            "is_sp_damage": _u8(hex_bytes, 26),
            "hit_count": _i16(hex_bytes, 27),
            "attack_type": _u8(hex_bytes, 29),
            "action": _u8(hex_bytes, 29),
            "damage2": _i32(hex_bytes, 30),
            "left_damage": _i32(hex_bytes, 30),
        })
        consumed = 34
    elif len(hex_bytes) >= 33:  # 0x02E1
        parsed.update({
            "layout": "0x02E1",
            "is_sp_damage": 0,
            "hit_count": _i16(hex_bytes, 26),
            "attack_type": _u8(hex_bytes, 28),
            "action": _u8(hex_bytes, 28),
            "damage2": _i32(hex_bytes, 29),
            "left_damage": _i32(hex_bytes, 29),
        })
        consumed = 33
    else:
        parsed.update({
            "layout": "truncated",
            "is_sp_damage": 0,
            "hit_count": 1,
            "attack_type": 0,
            "action": 0,
            "damage2": 0,
            "left_damage": 0,
        })
        consumed = len(hex_bytes)

    if parsed["hit_count"] <= 0:
        parsed["hit_count"] = 1
    if len(hex_bytes) > consumed:
        parsed["unparsed_tail_hex"] = " ".join(hex_bytes[consumed:])
    return parsed


def decode_groundskill(hex_bytes):
    """完整解碼 ZC_NOTIFY_GROUNDSKILL (0x0117, 18 bytes)."""
    parsed = _packet_meta(hex_bytes)
    parsed.update({
        "skill_id": _u16(hex_bytes, 2),
        "sid": _u32(hex_bytes, 4),       # AID / source id
        "aid": _u32(hex_bytes, 4),
        "level": _i16(hex_bytes, 8),
        "x": _i16(hex_bytes, 10),
        "y": _i16(hex_bytes, 12),
        "start_time": _u32(hex_bytes, 14),
    })
    if len(hex_bytes) > 18:
        parsed["unparsed_tail_hex"] = " ".join(hex_bytes[18:])
    return parsed


def _decode_actor_name(hex_bytes, start, size):
    """從 entry packet 的名稱欄位解 cp950，並在 NUL 結束。"""
    raw = bytes(int(b, 16) for b in hex_bytes[start:size])
    raw = raw.split(b"\x00", 1)[0]
    for enc in ("cp950", "big5", "utf-8"):
        try:
            return raw.decode(enc).strip()
        except UnicodeDecodeError:
            pass
    return raw.decode("cp950", errors="replace").strip()


def _decode_actor_entry11(hex_bytes, size, kind):
    """完整解碼目前程式使用的 2018+ actor entry layout。"""
    parsed = _packet_meta(hex_bytes)
    parsed["declared_size"] = size
    parsed.update({
        "object_type": _u8(hex_bytes, 4),
        "aid": _u32(hex_bytes, 5),
        "did": _u32(hex_bytes, 5),   # 舊程式把 AID 當作怪物識別 ID，保留相容名稱
        "gid": _u32(hex_bytes, 9),
        "speed": _i16(hex_bytes, 13),
        "body_state": _i16(hex_bytes, 15),
        "health_state": _i16(hex_bytes, 17),
        "effect_state": _i32(hex_bytes, 19),
        "job": _i16(hex_bytes, 23),
        "head": _u16(hex_bytes, 25),
        "weapon": _u32(hex_bytes, 27),
        "shield": _u32(hex_bytes, 31),
        "accessory": _u16(hex_bytes, 35),
    })

    if kind == "move":
        parsed.update({
            "move_start_time": _u32(hex_bytes, 37),
            "accessory2": _u16(hex_bytes, 41),
            "accessory3": _u16(hex_bytes, 43),
            "head_palette": _i16(hex_bytes, 45),
            "body_palette": _i16(hex_bytes, 47),
            "head_dir": _i16(hex_bytes, 49),
            "robe": _u16(hex_bytes, 51),
            "guild_id": _u32(hex_bytes, 53),
            "guild_emblem_ver": _i16(hex_bytes, 57),
            "honor": _i16(hex_bytes, 59),
            "virtue": _i32(hex_bytes, 61),
            "is_pk_mode": _u8(hex_bytes, 65),
            "sex": _u8(hex_bytes, 66),
        })
        movement = _decode_move_data(hex_bytes[67:73])
        parsed["move_data"] = movement
        parsed.update({
            "from_x": movement["from_x"], "from_y": movement["from_y"],
            "to_x": movement["to_x"], "to_y": movement["to_y"],
            "move_sub_x": movement["sub_x"], "move_sub_y": movement["sub_y"],
            "x_size": _u8(hex_bytes, 73),
            "y_size": _u8(hex_bytes, 74),
            "level": _i16(hex_bytes, 75),
            "font": _i16(hex_bytes, 77),
            "max_hp": _i32(hex_bytes, 79),
            "hp": _i32(hex_bytes, 83),
            "is_boss": _u8(hex_bytes, 87),
            "body": _u16(hex_bytes, 88),
        })
        name_start = 90
    else:
        parsed.update({
            "accessory2": _u16(hex_bytes, 37),
            "accessory3": _u16(hex_bytes, 39),
            "head_palette": _i16(hex_bytes, 41),
            "body_palette": _i16(hex_bytes, 43),
            "head_dir": _i16(hex_bytes, 45),
            "robe": _u16(hex_bytes, 47),
            "guild_id": _u32(hex_bytes, 49),
            "guild_emblem_ver": _i16(hex_bytes, 53),
            "honor": _i16(hex_bytes, 55),
            "virtue": _i32(hex_bytes, 57),
            "is_pk_mode": _u8(hex_bytes, 61),
            "sex": _u8(hex_bytes, 62),
        })
        pos = _decode_pos_dir(hex_bytes[63:66])
        parsed["pos_dir"] = pos
        parsed.update({
            "x": pos["x"], "y": pos["y"], "dir": pos["dir"],
            "x_size": _u8(hex_bytes, 66),
            "y_size": _u8(hex_bytes, 67),
        })
        if kind == "stand":
            parsed["state"] = _u8(hex_bytes, 68)
            parsed.update({
                "level": _i16(hex_bytes, 69),
                "font": _i16(hex_bytes, 71),
                "max_hp": _i32(hex_bytes, 73),
                "hp": _i32(hex_bytes, 77),
                "is_boss": _u8(hex_bytes, 81),
                "body": _u16(hex_bytes, 82),
            })
            name_start = 84
        else:  # new/spawn
            parsed.update({
                "level": _i16(hex_bytes, 68),
                "font": _i16(hex_bytes, 70),
                "max_hp": _i32(hex_bytes, 72),
                "hp": _i32(hex_bytes, 76),
                "is_boss": _u8(hex_bytes, 80),
                "body": _u16(hex_bytes, 81),
            })
            name_start = 83

    parsed["name"] = _decode_actor_name(hex_bytes, name_start, size)
    parsed["name_raw_hex"] = " ".join(hex_bytes[name_start:size])
    return parsed


def decode_skill2(hex_bytes, skill_name_map, skill_display_map):
    """完整解碼 33-byte ZC_NOTIFY_SKILL2 / ZC_NOTIFY_SKILL layout。"""
    parsed = _packet_meta(hex_bytes)
    skill_id = _u16(hex_bytes, 2)
    display_id = skill_display_map.get(skill_id, skill_id)
    parsed.update({
        "skill_id": skill_id,
        "skill_name": skill_name_map.get(display_id, f"ID {display_id}"),
        "sid": _u32(hex_bytes, 4),
        "source_aid": _u32(hex_bytes, 4),
        "did": _u32(hex_bytes, 8),
        "target_did": _u32(hex_bytes, 8),
        "start_time": _u32(hex_bytes, 12),
        "attack_mt": _i32(hex_bytes, 16),
        "attacked_mt": _i32(hex_bytes, 20),
        "damage": _i32(hex_bytes, 24),
        "level": _i16(hex_bytes, 28),
        "hit_count": _i16(hex_bytes, 30),
        "action": _u8(hex_bytes, 32),
        "attack_type": _u8(hex_bytes, 32),
    })
    # 舊 UI 相容鍵，數值取自封包的攻擊與受擊動作時間（毫秒）。
    parsed["skill_delay"] = parsed["attack_mt"]
    parsed["global_delay"] = parsed["attacked_mt"]
    if len(hex_bytes) > 33:
        parsed["unparsed_tail_hex"] = " ".join(hex_bytes[33:])
    return parsed


def split_groupinfo_members(hex_bytes):
    members = []
    current = []

    for i in range(0, len(hex_bytes), 1):
        # FB 00 開始新一段資料
        if i + 1 < len(hex_bytes) and hex_bytes[i] == 'FB' and hex_bytes[i+1] == '00':
            # 若已有舊資料 → 儲存
            if current:
                members.append(current)
            current = []

        current.append(hex_bytes[i])

    if current:
        members.append(current)

    return members


def decode_group_member(member_hex):
    # SID (23~26 小端序)
    sid = le_int(member_hex[22:26])

    # 名字 (73~直到第一個 00/控制碼)
    name_bytes = []
    i = 72
    while i < len(member_hex):
        b = int(member_hex[i], 16)
        if b < 0x20:
            break
        name_bytes.append(b)
        i += 1

    raw = bytes(name_bytes)

    # 依序嘗試幾種常見編碼
    name = None
    for enc in ("big5", "cp950", "utf-8"):
        try:
            name = raw.decode(enc)
            break
        except Exception:
            continue

    # 全部失敗就用 big5 + replace，避免完全解不出名字
    if name is None:
        name = raw.decode("big5", errors="replace")

    #print(f"[GroupInfo] SID={sid}  Name={name}")
    return {
        "sid": sid,
        "name": name,
    }
