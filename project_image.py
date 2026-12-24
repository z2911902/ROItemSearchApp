from datetime import datetime
import json
import math
import os
import re
import struct
import tempfile
import zlib

from ro_core import (stage24_extract_skill_timing_modifiers, stage17_calc_final_def_damage, stage17_calc_final_mdef_damage,
                     stage17_calc_final_res_damage)

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QImage, QLinearGradient,
                           QPainter, QPainterPath, QPen, QRadialGradient, QTextLayout, QTextOption)

_SIGNATURE = b'\x89PNG\r\n\x1a\n'
_KEY = b'ROItemSearchProject'


def _chunk(kind, data):
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)


def read_project(path):
    if not str(path).lower().endswith('.png'):
        with open(path, encoding='utf-8-sig') as source:
            return json.load(source)
    with open(path, 'rb') as source:
        if source.read(8) != _SIGNATURE:
            raise ValueError('不是有效的 PNG 圖片')
        while True:
            header = source.read(8)
            if len(header) != 8:
                raise ValueError('PNG 資料不完整')
            length, kind = struct.unpack('>I4s', header)
            if length > 64 * 1024 * 1024:
                raise ValueError('PNG 資料區塊過大')
            data = source.read(length)
            crc = source.read(4)
            if len(data) != length or len(crc) != 4 or struct.unpack('>I', crc)[0] != zlib.crc32(kind + data) & 0xffffffff:
                raise ValueError('PNG 資料損毀')
            if kind == b'iTXt' and data.startswith(_KEY + b'\0'):
                parts = data.split(b'\0', 5)
                if len(parts) != 6 or parts[1] != b'':
                    raise ValueError('不支援的專案圖片格式')
                envelope = json.loads(parts[5].decode('utf-8'))
                if envelope.get('version') != 1 or not isinstance(envelope.get('project'), dict):
                    raise ValueError('不支援的專案圖片版本')
                return envelope['project']
            if kind == b'IEND':
                raise ValueError('圖片沒有內嵌專案資料')


def save_project(path, project, report):
    image = render_report(report)
    directory = os.path.dirname(os.path.abspath(path))
    fd, temp = tempfile.mkstemp(prefix='.roproject_', suffix='.png', dir=directory)
    os.close(fd)
    try:
        if not image.save(temp, 'PNG'):
            raise ValueError('無法產生 PNG 圖片')
        with open(temp, 'rb') as stream:
            png = stream.read()
        payload = json.dumps({'version': 1, 'project': project}, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        metadata = _KEY + b'\0\0\0\0\0' + payload
        with open(temp, 'wb') as stream:
            # PNG requires IHDR to be the first chunk.
            ihdr_end = 8 + 12 + struct.unpack('>I', png[8:12])[0]
            stream.write(png[:ihdr_end] + _chunk(b'iTXt', metadata) + png[ihdr_end:])
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def _bonus_key(label):
    key = re.sub(r'[\s%％]', '', label).replace('暴', '爆')
    return {'物理命中傷害':'命中','物理命中':'命中','命中增傷':'命中','命中傷害':'命中',
            '爆擊傷害':'爆傷','近距離物理傷害':'近傷','遠距離物理傷害':'遠傷'}.get(key, key)


def _combat_details(host, stats):
    effects = getattr(host, 'effect_dict_raw', {}) or {}
    mods = stage24_extract_skill_timing_modifiers(effects, host.skill_box.currentText())
    totals = {key: float(total) for key, *_, total in stats}
    stat = math.sqrt(max(0, totals.get('DEX', 0) + totals.get('INT', 0)/2)/265)
    equip = mods['variable_cast_percent']
    skill = mods['skill_variable_cast_percent']
    equip_left = max(0, 100 + equip + skill)
    stat_left = max(0, 1-stat)
    remaining = equip_left * stat_left
    equip_label = '裝備（含技能）' if skill else '裝備'
    formula = f'總變詠 {remaining:.2f}% = {equip_label} {equip_left:.2f}% × 素質 {stat_left*100:.2f}%'
    reduction = 100 - remaining
    def speed(name, unit):
        return sum(value for prefix in ('', '(2轉以下)') for value, _ in effects.get((prefix+name, unit), []))
    speed_rows = [('總變詠減少', f'{reduction:.2f}%'), ('裝備變詠', f'{equip:+g}%'),
                  ('素質變詠減少', f'{stat*100:.2f}%'), ('技能專屬變詠', f'{skill:+g}%'),
                  ('技能後延遲', f"{mods['global_post_delay_percent']:+g}%"),
                  ('攻速', f"{-speed('攻擊後延遲','%'):+g}%　ASPD {speed('ASPD',''):+g}")]
    combat = host.collect_character_calculation_runtime() if hasattr(host, 'collect_character_calculation_runtime') else {}
    multiplier = float(combat.get('damage_multiplier_percent', 100))
    tower = float(combat.get('betelgeuse_reduction_percent', 0))
    stars, souls = combat.get('betelgeuse_def', 0), combat.get('betelgeuse_soul', 0)
    defense = []
    if multiplier != 100 or tower or stars or souls:
        defense = [f'目標承傷倍率 {multiplier:g}%　星座塔 {stars} 星　亡魂 {souls} 顆',
                   f'星座塔減傷 {tower:g}%　最終減傷 {100-multiplier*(1-tower/100):.2f}%']
    triggers = getattr(getattr(host, 'last_core_effect_result', None), 'trigger_effects', [])
    return defense, speed_rows, triggers, formula


def build_report(host, title, lines, equipment_notes=None, *, app_version="未知版本", region="未知地區"):
    """Capture one completed calculation; the renderer never recalculates values."""
    notes = equipment_notes or {}
    def text(widget):
        return str(widget.currentText() if hasattr(widget, 'currentText') else widget.text())
    def field(key):
        return text(host.input_fields[key]) if key in host.input_fields else ''
    stats = []
    breakdown = getattr(host, '_project_image_stat_breakdown', {}) or {}
    for key in ('STR','AGI','VIT','INT','DEX','LUK','POW','STA','WIS','SPL','CON','CRT'):
        if key not in host.stat_bonus_labels:
            continue
        if key in breakdown:
            values = breakdown[key]
            stats.append((key, str(values['base']), str(values['job']), str(values['equip']), str(values['total'])))
            continue
        raw = host.stat_bonus_labels[key].text().strip()
        match = re.fullmatch(r'\s*(-?\d+)\s*\+\s*(-?\d+)\s*\+\s*(-?\d+)\s*=\s*(-?\d+)\s*', raw)
        if not match:
            raise ValueError(f'{key} 的職業與裝備加成尚未計算完成')
        stats.append((key, *match.groups()))
    equipment = []
    for part, info in host.refine_inputs_ui.items():
        if part == '技能':
            continue
        name = info['equip'].text().strip()
        if not name:
            continue
        refine = info['refine'].text().strip()
        grade = info['grade'].currentText().strip()
        heading = ('+' + refine + ' ' if refine and refine != '0' else '')
        heading += (grade + ' ' if grade and grade != 'N' else '') + name
        equipment.append((part, heading, [c.text().strip() for c in info['cards'] if c.text().strip()],
                          notes.get(part, info['note'].toPlainText().strip() if 'note' in info else '')))
    bonus_rows, damage = [], []
    in_bonus = False
    for raw in lines:
        line = str(raw).strip()
        if '以下各增傷數值' in line:
            in_bonus = True
        elif in_bonus:
            if line and set(line) <= {'='}:
                in_bonus = False
            elif re.search(r'[:：]\s*[+-]?[\d,]+(?:\.\d+)?\s*%?\s*$', line):
                bonus_rows.append(tuple(x.strip() for x in re.split(r'[:：]', line, maxsplit=1)))
        elif re.search(r'(?:傷害|傷害\(COMBO\)|打擊次數)\s*[:：]', line):
            parts = re.split(r'[:：]', line, maxsplit=1)
            if len(parts) == 2:
                value = re.sub(r'([\d,]+)\s*~\s*\1(?=\s|$)', r'\1', parts[1].strip())
                damage.append((parts[0].strip(), value))
    hits = [re.fullmatch(r'第\s*(\d+)\s*/\s*(\d+)\s*次傷害', label) for label, _ in damage]
    matched = [(m, value) for m, (_, value) in zip(hits, damage) if m]
    if matched and len(matched) == int(matched[0][0].group(2)) and len({v for _, v in matched}) == 1:
        damage = [row for row, match in zip(damage, hits) if not match]
        damage.append(('每段傷害', f'{matched[0][1]} × {len(matched)}'))
    damage.sort(key=lambda row: 0 if row[0] == '總傷害' else (1 if '總傷害' in row[0] else 2))
    def original_reduction(widget, calculator):
        raw = text(widget)
        number = float(raw.replace(',', '').strip() or 0)
        percent = (1 - calculator(number, 0)) * 100
        return raw + f'（減傷 {percent:.2f}%）'
    target_left = [('前 DEF', text(host.defc_input)), ('前 MDEF', text(host.mdefc_input)),
                   ('RES', original_reduction(host.res_input, stage17_calc_final_res_damage)),
                   ('LUK', text(host.monster_luk_input) + f'（扣除 CRI {float(text(host.monster_luk_input).strip() or 0)*0.2:g}）')]
    target_right = [('後 DEF', original_reduction(host.def_input, stage17_calc_final_def_damage)),
                    ('後 MDEF', original_reduction(host.mdef_input, stage17_calc_final_mdef_damage)),
                    ('MRES', original_reduction(host.mres_input, stage17_calc_final_res_damage))]
    core = getattr(host, 'last_core_damage_result', None)
    payload = core.to_dict() if hasattr(core, 'to_dict') else (core if isinstance(core, dict) else {})
    kind = str((payload.get('skill') or {}).get('attack_type') or '')
    columns = [('MD','魔法')] if kind == 'magic' else ([('D','物理')] if kind in ('physical','d_b') else [('D','物理'),('MD','魔法')])
    attrs = (getattr(host, 'damage_effect_profile', None) or {}).get('legacy_attributes', {})
    groups = []
    categories = [
        ('種族','Race',list(zip(('無形','不死','動物','植物','昆蟲','魚貝','惡魔','人形','天使','龍族','全種族'),list(range(10))+[9999])),host.race_box.currentData(),9999),
        ('敵方屬性','element',list(zip(('無','水','地','火','風','毒','聖','暗','念','不死','全屬性'),range(11))),host.element_box.currentData(),10),
        ('體型','size',list(zip(('小型','中型','大型'),range(3))),host.size_box.currentData(),None),
        ('階級','class',[('一般',0),('首領',1)],host.class_box.currentData(),None),
        ('攻擊屬性','Damage',list(zip(('無','水','地','火','風','毒','聖','暗','念','不死','全屬性'),range(11))),host.attack_element_box.currentData(),10)]
    for label, prefix, entries, selected, universal in categories:
        rows = [(name, [f"{attrs.get(k+'_'+prefix+'_'+str(i),0):g}%" for k,_ in columns], i == selected or i == universal) for name,i in entries]
        groups.append((label,[v for _,v in columns],rows))
    other = []
    shown = {_bonus_key(label) for label, _ in bonus_rows}
    defense, speed_rows, triggers, formula = _combat_details(host, stats)
    for (name,unit), contributions in (getattr(host,'effect_dict_raw',{}) or {}).items():
        if _bonus_key(name) in shown or unit != '%' or not any(w in name for w in ('傷害','增傷')):
            continue
        if (kind == 'magic' and '物理' in name) or (kind in ('physical','d_b') and '魔法' in name):
            continue
        if any(w in name for w in ('型怪','階級','對象','敵人的','屬性 的')):
            continue
        other.append((name,[f'{sum(e[0] for e in contributions):g}%'],False))
    if other:
        groups.append(('其他傷害詞條',['數值'],sorted(other)))
    timing = host.rotation_skill_timing(host.skill_box.currentData(), int(host.skill_LV_input.text() or 1)) if hasattr(host, 'rotation_skill_timing') else {}
    aspd = getattr(getattr(host, 'cast_bar', None), '_aspd_value', None)
    timing_rows = [(label, f"{timing[key]/1000:g} 秒" if timing.get('available') and key in timing else '—') for label,key in [('詠唱','cast_ms'),('冷卻','cooldown_ms'),('共延','gcd_ms')]]
    timing_rows.append(('ASPD', f"ASPD {aspd:.2f}" if isinstance(aspd, (int, float)) else '—'))
    return dict(title=title, source=f"App {app_version} ｜ {region} ｜ {datetime.now().astimezone().strftime('%Y-%m-%d')}", timing=timing_rows, character=f"JOB：{field('JOB')}　Base Lv.{field('BaseLv')} / Job Lv.{field('JobLv')}",
                skill=f'{host.skill_box.currentText()} Lv.{host.skill_LV_input.text()}', damage=damage, stats=stats,
                equipment=equipment, bonuses=bonus_rows, groups=groups,
                defense=defense, speed_rows=speed_rows, triggers=triggers, cast_formula=formula,
                target_name=(getattr(host,'_monster_lookup_data',None) or {}).get('name') or '未指定怪物',
                target_info=' · '.join(text(getattr(host,n)) for n in ('race_box','size_box','element_box','class_box')) + '　屬性等級：'+host.element_lv_input.text(),
                target_left=target_left,target_right=target_right,
                special=' · '.join(w.text() for w in host.special_checkboxes.values() if w.isChecked()) or '無',
                buffs=' · '.join(n for n,w in host.skill_checkboxes.items() if w.isChecked()) or '無',
                buff_items=[n for n,w in host.skill_checkboxes.items() if w.isChecked()] or ['無'])


class _ReportPainter:
    """Fixed design metrics with measured wrapping; no CSS/Qt table compromises."""
    def __init__(self, painter=None):
        self.p = painter

    @staticmethod
    def font(size=18, bold=False):
        font = QFont('Microsoft JhengHei')
        font.setPixelSize(size)
        font.setBold(bold)
        return font

    def text(self, value, x, y, width, size=18, color='#e2edf9', bold=False,
             align=Qt.AlignmentFlag.AlignLeft, height=None):
        if self.p:
            font = self.font(size,bold)
            metrics = QFontMetricsF(font)
            value = str(value)
            cell_height = size+8 if height is None else height
            bounds = metrics.tightBoundingRect(value)
            baseline = y + cell_height/2 - bounds.center().y()
            left = x+width-metrics.horizontalAdvance(value) if align & Qt.AlignmentFlag.AlignRight else x
            self.p.save()
            self.p.setClipRect(QRectF(x,y,width,cell_height), Qt.ClipOperation.IntersectClip)
            self.p.setFont(font)
            self.p.setPen(QColor(color))
            self.p.drawText(QPointF(left,baseline),value)
            self.p.restore()

    def wrapped(self, value, x, y, width, size=17, color='#d3e1f1', bold=False, leading=4, box_height=None):
        layout = QTextLayout(str(value),self.font(size,bold))
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)
        layout.beginLayout()
        height = 0
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(width)
            line.setPosition(QPointF(0,height))
            height += max(size+leading,line.height())
        layout.endLayout()
        if self.p:
            self.p.setPen(QColor(color))
            layout.draw(self.p,QPointF(x,y + ((box_height-height)/2 if box_height is not None else 0)))
        return height

    def line(self,x,y,width):
        if self.p:
            self.p.setPen(QPen(QColor('#2b4564'),0.8))
            self.p.drawLine(QPointF(x,y),QPointF(x+width,y))

    def gradient_text(self,value,x,y,width,size=24,glow=False,height=None,align=Qt.AlignmentFlag.AlignLeft):
        font=self.font(size,True)
        while size>12 and QFontMetricsF(font).horizontalAdvance(str(value))>width:
            size-=1
            font=self.font(size,True)
        if not self.p:
            return
        path=QPainterPath()
        path.addText(QPointF(x,y+QFontMetricsF(font).ascent()),font,str(value))
        bounds=path.boundingRect()
        if glow or height is not None:
            cell_height = size+8 if height is None else height
            path.translate(0, y+cell_height/2-bounds.center().y())
            bounds=path.boundingRect()
        if align & Qt.AlignmentFlag.AlignHCenter:
            path.translate(x+(width-bounds.width())/2-bounds.left(), 0)
            bounds=path.boundingRect()
        elif align & Qt.AlignmentFlag.AlignRight:
            path.translate(x+width-bounds.right(), 0)
            bounds=path.boundingRect()
        if glow:
            for stroke,alpha in ((10,8),(7,12),(3,24)):
                self.p.setPen(QPen(QColor(20,155,255,alpha),stroke))
                self.p.drawPath(path)
        gradient=QLinearGradient(bounds.topLeft(),bounds.bottomLeft())
        gradient.setColorAt(0,QColor('#effaff'))
        gradient.setColorAt(.45,QColor('#b8e5ff' if glow else '#e0efff'))
        gradient.setColorAt(1,QColor('#56adf4' if glow else '#a5cdec'))
        self.p.fillPath(path,QBrush(gradient))
        return bounds

    def card(self,x,y,w,h,title=None,small=False):
        if not self.p:
            return
        p=self.p
        rect=QRectF(x,y,w,h)
        clip=QPainterPath();clip.addRoundedRect(rect,10,10)
        p.save();p.setClipPath(clip)
        fill=QLinearGradient(x,y,x+w,y+h)
        fill.setColorAt(0,QColor('#10233d'));fill.setColorAt(.45,QColor('#09172a'));fill.setColorAt(1,QColor('#060f1e'))
        p.fillRect(rect,fill)
        if title:
            head_h=36 if small else 42
            head=QLinearGradient(x,y,x+w,y+head_h)
            head.setColorAt(0,QColor('#285388'));head.setColorAt(.45,QColor('#18375f'));head.setColorAt(1,QColor('#0d203b'))
            p.fillRect(QRectF(x,y,w,head_h),head)
            bar=QLinearGradient(x,y,x,y+head_h)
            bar.setColorAt(0,QColor('#62d0ff'));bar.setColorAt(1,QColor('#178ce9'))
            p.fillRect(QRectF(x+18,y+8,6,head_h-16),bar)
            self.gradient_text(title,x+34,y+(4 if small else 6),w-48,23 if small else 25)
        p.restore()
        p.setPen(QPen(QColor('#376bab'),1));p.drawPath(clip)

    def table(self,x,y,w,headers,rows):
        """Rows contain a label, one or more numeric cells, and an active flag."""
        cursor=y
        for index,(label,values,active) in enumerate(rows):
            label_width=w*(.68 if len(values)==1 else .48)
            rh=max(23,self.wrapped(label,0,0,label_width-12,17,leading=0)+1) if not self.p else None
            # Measuring uses an unbound painter to avoid drawing twice.
            if rh is None:
                rh=max(23,_ReportPainter().wrapped(label,0,0,label_width-12,17,leading=0)+1)
            if self.p:
                if active:
                    gradient=QLinearGradient(x,cursor,x+w,cursor)
                    gradient.setColorAt(0,QColor('#12463c'));gradient.setColorAt(1,QColor('#102c30'))
                    self.p.fillRect(QRectF(x,cursor,w,rh),gradient)
                elif index%2==0:
                    self.p.fillRect(QRectF(x,cursor,w,rh),QColor(24,43,66,145))
            color='#89e2ad' if active else '#e3edf8'
            self.wrapped(label,x+6,cursor,label_width-12,17,color,leading=0,box_height=rh)
            cell=(w-label_width)/max(1,len(values))
            for i,value in enumerate(values):
                self.text(value,x+label_width+cell*i,cursor,cell-7,18,color,align=Qt.AlignmentFlag.AlignRight,height=rh)
            self.line(x,cursor+rh,w)
            cursor+=rh
        return cursor-y

    def pills(self, items, x, y, width, size=17):
        cursor_x, cursor_y = x, y
        metrics = QFontMetricsF(self.font(size, True))
        for item in items:
            pill_width = min(width, max(66, metrics.horizontalAdvance(item)+24))
            if cursor_x > x and cursor_x+pill_width > x+width:
                cursor_x, cursor_y = x, cursor_y+40
            self.card(cursor_x,cursor_y,pill_width,32)
            self.gradient_text(item,cursor_x+6,cursor_y+4,pill_width-12,size,True,height=24,align=Qt.AlignmentFlag.AlignHCenter)
            cursor_x += pill_width+8
        return cursor_y-y+32

    def item_lines(self, items, width, separator='　　', size=16):
        metrics = QFontMetricsF(self.font(size))
        lines, current = [], ''
        for item in items:
            item = str(item).strip()
            if not item:
                continue
            candidate = current + separator + item if current else item
            if current and metrics.horizontalAdvance(candidate) > width:
                lines.append(current)
                current = item
            else:
                current = candidate
        if current:
            lines.append(current)
        return lines

    def effect_lines(self, note, width, size=16):
        return self.item_lines(re.split(r'\r?\n|　{2,}', str(note)), width, size=size)

    def trigger_rows(self, details, x, y, width):
        groups = {}
        for detail in details or ['無']:
            label, sep, effects = detail.partition('】　')
            groups.setdefault(label+'】' if sep else '', []).extend(
                re.split(r'\r?\n|　{2,}', effects if sep else detail))
        metrics = QFontMetricsF(self.font(17))
        cursor = y
        for index, (label, effects) in enumerate(groups.items()):
            if index:
                self.line(x, cursor+4, width)
                cursor += 9
            indent = math.ceil(metrics.horizontalAdvance(label+'　')) if label else 0
            if label:
                self.wrapped(label,x,cursor,indent,17,'#b5ee73')
            for line in self.item_lines(effects,width-indent-1,size=17):
                cursor += self.wrapped(line,x+indent,cursor,width-indent,17,'#b5ee73')
        return cursor-y

    def equipment(self,x,y,w,equipment):
        cursor=y+47
        content_x=x+145
        for part,name,cards,note in equipment:
            start=cursor
            self.text(part,x+18,cursor,118,17,'#88caff',True)
            cursor+=self.wrapped(name,content_x,cursor,w-163,17,'#edf4ff',True)
            if cards:
                items = cards if isinstance(cards, (list, tuple)) else cards.split(' / ')
                for card_line in self.item_lines(items, w-163, separator=' / '):
                    cursor += self.wrapped(card_line,content_x,cursor,w-163,16,'#bfccdd')
            if note:
                for effect_line in self.effect_lines(note, w-163):
                    cursor += self.wrapped(effect_line,content_x,cursor,w-163,16,'#b5ee73')
            cursor=max(start+31,cursor)+7
            self.line(x+16,cursor,w-32)
            if self.p:
                self.p.setPen(QPen(QColor('#2b4564'),1))
                self.p.drawLine(QPointF(content_x-12,start+2),QPointF(content_x-12,cursor-4))
            cursor+=5
        return cursor-y+6


def render_report(report):
    """Render the approved navy/ice-blue report directly from trusted data."""
    width=1320; margin=22; gap=14
    left_w=810; right_x=margin+left_w+gap; right_w=width-margin-right_x
    top_y=112; half=(width-2*margin-gap)/2
    measure=_ReportPainter()
    # All vertical sizes are measured before allocating the output image.
    damage=report['damage'] or [('傷害','目前無可顯示的傷害結果')]
    damage_bottom=91+sum(108 if i==0 else 82 for i,_ in enumerate(damage))
    top_h=max(290,damage_bottom+16)
    special_items=report['special'].split(' · ')
    state_height=50+measure.pills(special_items,0,0,half-80)
    info_h=measure.wrapped(report['target_info'],0,0,half-40,17)
    defense_h = len(report['defense'])*25
    speed_h=174
    top_h=max(top_h,100+info_h+15+135+defense_h+state_height+16+gap+speed_h)
    enemy_h=top_h-gap-speed_h
    buff_y=top_y+top_h+gap
    buff_items = report.get('buff_items', report['buffs'].split(' · '))
    buff_lines = measure.item_lines(buff_items, width-2*margin-216, separator=' · ', size=17)
    buff_h=max(48,sum(measure.wrapped(item,0,0,width-2*margin-216,17) for item in buff_lines)+24)
    trigger_y = buff_y+buff_h
    buff_h += max(48, measure.trigger_rows(report['triggers'],0,0,width-2*margin-216)+24)
    body_y=buff_y+buff_h+gap
    stats_h=244
    equipment_y=body_y+stats_h+gap
    equip_h=measure.equipment(margin,equipment_y,left_w,report['equipment'])
    groups=[('各項增傷素質',['數值'],[(k,[v],False) for k,v in report['bonuses']])]+report['groups']
    group_heights=[]
    for i,(_,headers,rows) in enumerate(groups):
        content=measure.table(0,0,right_w-24,headers,rows)
        group_heights.append((98 if i==0 else 40)+content+6)
    height=int(max(equipment_y+equip_h,body_y+sum(group_heights)+8*(len(groups)-1))+64)
    if height>30000:
        raise ValueError('圖片內容過長，無法儲存')
    image=QImage(width,height,QImage.Format.Format_RGB32)
    if image.isNull():
        raise ValueError('無法建立專案圖片')
    p=QPainter(image)
    try:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.fillRect(image.rect(),QColor('#050e20'))
        # Broad, restrained corner illumination rather than a uniform colour block.
        for cx,cy,radius in ((180,0,650),(width,height,850)):
            light=QRadialGradient(cx,cy,radius)
            light.setColorAt(0,QColor(25,67,112,100));light.setColorAt(1,QColor(5,14,32,0))
            p.fillRect(image.rect(),light)
        d=_ReportPainter(p)
        d.gradient_text('RO ITEM SEARCH APP  |  角色傷害報告',margin+8,14,650,25)
        d.gradient_text(report.get('source', ''),710,14,width-732,15,height=30,align=Qt.AlignmentFlag.AlignRight)
        d.line(margin,54,width-2*margin)
        title_width=min(730,QFontMetricsF(d.font(27,True)).horizontalAdvance(report['title'])+12)
        d.gradient_text(report['title'],margin+6,68,title_width,27)
        d.gradient_text(report['character'],margin+6+title_width+16,68,width-margin*2-title_width-28,17,height=35,align=Qt.AlignmentFlag.AlignRight)
        d.card(margin,top_y,half,top_h,'技能傷害')
        name_width = 198
        d.gradient_text(report['skill'],margin+24,top_y+51,name_width,25,height=34)
        timing = report.get('timing', [])
        bubble_w = (half-48-name_width-12-18)/4
        for index,(label,value) in enumerate(timing):
            bx = margin+24+name_width+12+index*(bubble_w+6)
            by = top_y+53
            d.card(bx,by,bubble_w,30)
            compact_value = value.removeprefix('ASPD ').replace(' ', '')
            d.gradient_text(f"{label}{compact_value}",bx+4,by+4,bubble_w-8,13,True,height=22,align=Qt.AlignmentFlag.AlignHCenter)
        cursor=top_y+91
        for i,(label,value) in enumerate(damage):
            segment=bool(re.search(r'第.*次傷害',label))
            d.text(label,margin+24,cursor,half-48,16 if segment else 18,'#b6d5ef',height=26)
            d.gradient_text(value,margin+24,cursor+26,half-48,58 if i==0 else (30 if segment else 36),True,height=74 if i==0 else 48)
            cursor+=108 if i==0 else 82
            if i==0 and len(damage)>1:
                d.line(margin+24,cursor-5,half-48)
        tx=margin+half+gap
        d.card(tx,top_y,half,enemy_h,'敵方資訊')
        d.gradient_text(report['target_name'],tx+24,top_y+51,half-48,32,True,height=42)
        info_y=top_y+100
        actual_info=info_h
        d.gradient_text(report['target_info'],tx+24,info_y,half-48,17,True,height=info_h)
        def_y=info_y+actual_info+15
        d.line(tx+24,def_y-6,half-48)
        for col,rows in enumerate((report['target_left'],report['target_right'])):
            start=tx+24+col*(half-48)/2
            cell_w=(half-48)/2
            for row,(label,value) in enumerate(rows):
                d.gradient_text(label,start+col*12,def_y+row*29,cell_w*.38,18,True,height=29)
                d.gradient_text(value,start+cell_w*.36,def_y+row*29,cell_w*.64-8,16,True,height=29,align=Qt.AlignmentFlag.AlignRight)
        p.setPen(QPen(QColor('#365372'),1))
        p.drawLine(QPointF(tx+half/2,def_y+3),QPointF(tx+half/2,def_y+110))
        d.line(tx+24,def_y+122,half-48)
        for index, detail in enumerate(report['defense']):
            d.gradient_text(detail,tx+24,def_y+130+index*25,half-48,17,True,height=25)
        state_y=def_y+135+defense_h
        d.card(tx+24,state_y,half-48,state_height,'敵方狀態',True)
        d.pills(special_items,tx+40,state_y+40,half-80)
        speed_y=top_y+enemy_h+gap
        d.card(tx,speed_y,half,speed_h,'詠唱與攻速')
        d.gradient_text(report['cast_formula'],tx+24,speed_y+42,half-48,19,True,height=36)
        d.line(tx+24,speed_y+78,half-48)
        for idx,(label,value) in enumerate(report['speed_rows']):
            x=tx+24+(idx%2)*(half-16)/2
            y=speed_y+80+(idx//2)*29
            d.text(label,x,y,120,16,'#b6d5ef',height=29)
            d.gradient_text(value,x+112,y,half-48-(half-16)/2-112,16,True,height=29,align=Qt.AlignmentFlag.AlignRight)
        d.card(margin,buff_y,width-2*margin,buff_h)
        d.gradient_text('▍角色 Buff',margin+15,buff_y+10,170,21)
        p.setPen(QPen(QColor('#365372'),1));p.drawLine(QPointF(margin+177,buff_y+10),QPointF(margin+177,buff_y+buff_h-10))
        buff_cursor = buff_y+13
        for buff_line in buff_lines:
            buff_cursor += d.wrapped(buff_line,margin+198,buff_cursor,width-2*margin-216,17)
        d.line(margin+14,trigger_y,width-2*margin-28)
        d.gradient_text('▍觸發能力',margin+15,trigger_y+10,170,21)
        d.trigger_rows(report['triggers'],margin+198,trigger_y+13,width-2*margin-216)
        sw=(left_w-gap)/2
        for i,(label,keys) in enumerate((('基本素質',('STR','AGI','VIT','INT','DEX','LUK')),('特性素質',('POW','STA','WIS','SPL','CON','CRT')))):
            sx=margin+i*(sw+gap)
            d.card(sx,body_y,sw,stats_h,label)
            number_edges=[sw*.31,sw*.53,sw*.75,sw*.97]
            for value,edge in zip(('基礎','職業','裝備','合計'),number_edges):
                d.text(value,sx+edge-38,body_y+45,38,15,'#b8cde7',align=Qt.AlignmentFlag.AlignRight)
            d.text('素質',sx+14,body_y+45,60,15,'#b8cde7')
            for row,stat in enumerate([s for s in report['stats'] if s[0] in keys]):
                key,base,job,equip,total=stat
                sy=body_y+73+row*26
                if row%2==0:p.fillRect(QRectF(sx+12,sy,sw-24,25),QColor(22,41,65,160))
                d.text(key,sx+14,sy,60,17,height=25)
                for value,edge in zip((base,job.lstrip('-'),equip.lstrip('-'),total),number_edges):
                    d.text(value,sx+edge-44,sy,44,17,align=Qt.AlignmentFlag.AlignRight,height=25)
                for index,symbol in enumerate(('−' if job.startswith('-') else '+','−' if equip.startswith('-') else '+','=')):
                    center=(number_edges[index]+number_edges[index+1])/2
                    glyph_width=QFontMetricsF(d.font(17)).horizontalAdvance(symbol)
                    d.text(symbol,sx+center-glyph_width/2,sy,glyph_width+1,17,height=25)
        d.card(margin,equipment_y,left_w,equip_h,'詳細裝備')
        d.equipment(margin,equipment_y,left_w,report['equipment'])
        cursor=body_y
        for index,((title,headers,rows),gh) in enumerate(zip(groups,group_heights)):
            d.card(right_x,cursor,right_w,gh,title,index>0)
            row_y=cursor+(46 if index==0 else 38)
            if index==0:
                d.text('項目',right_x+12,row_y,right_w-70,15,'#a7c6e7')
                d.text('數值',right_x+12,row_y,right_w-24,15,'#a7c6e7',align=Qt.AlignmentFlag.AlignRight)
                row_y+=22
            elif headers:
                # Column name is displayed in the category heading to keep rows compact.
                d.text(' / '.join(headers),right_x+right_w*.60,cursor+3,right_w*.36,15,'#cde3fb',align=Qt.AlignmentFlag.AlignRight)
            d.table(right_x+12,row_y,right_w-24,headers,rows)
            if index == 0:
                d.text('綠色：本次敵方／技能攻擊屬性適用項目',
                       right_x+12,cursor+gh-29,right_w-24,15,'#89e2ad',height=23)
            cursor+=gh+8
        d.text('此圖片專案檔功能源自 蘭格的ROCalculator ，已跟原作者取得使用權利。',margin,height-34,width-2*margin,13,'#a7bdd5',align=Qt.AlignmentFlag.AlignRight,height=22)
    finally:
        p.end()
    return image
