import json
import os
import re
import struct
import tempfile
import zlib

from ro_core import (stage17_calc_final_def_damage, stage17_calc_final_mdef_damage,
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


def build_report(host, title, lines, equipment_notes=None):
    """Capture one completed calculation; the renderer never recalculates values."""
    notes = equipment_notes or {}
    def text(widget):
        return str(widget.currentText() if hasattr(widget, 'currentText') else widget.text())
    def field(key):
        return text(host.input_fields[key]) if key in host.input_fields else ''
    stats = []
    for key in ('STR','AGI','VIT','INT','DEX','LUK','POW','STA','WIS','SPL','CON','CRT'):
        if key not in host.stat_bonus_labels:
            continue
        raw = host.stat_bonus_labels[key].text().strip()
        m = re.fullmatch(r'\s*(-?\d+)\s*\+\s*(-?\d+)(?:\s*\+\s*(-?\d+))?\s*=\s*(-?\d+)\s*', raw)
        if m:
            base, first, second, total = m.groups()
            stats.append((key, base, str(int(first) + int(second or 0)), total))
        else:
            stats.append((key, raw, '', ''))
    equipment = []
    for part, info in host.refine_inputs_ui.items():
        name = info['equip'].text().strip()
        if not name:
            continue
        refine = info['refine'].text().strip()
        grade = info['grade'].currentText().strip()
        heading = ('+' + refine + ' ' if refine and refine != '0' else '')
        heading += (grade + ' ' if grade and grade != 'N' else '') + name
        equipment.append((part, heading, ' / '.join(c.text().strip() for c in info['cards'] if c.text().strip()),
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
                   ('LUK', text(host.monster_luk_input))]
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
    for (name,unit), contributions in (getattr(host,'effect_dict_raw',{}) or {}).items():
        if unit != '%' or not any(w in name for w in ('傷害','增傷')):
            continue
        if (kind == 'magic' and '物理' in name) or (kind in ('physical','d_b') and '魔法' in name):
            continue
        if any(w in name for w in ('型怪','階級','對象','敵人的','屬性 的')):
            continue
        other.append((name,[f'{sum(e[0] for e in contributions):g}%'],False))
    if other:
        groups.append(('其他傷害詞條',['數值'],sorted(other)))
    return dict(title=title, character=f"JOB：{field('JOB')}　Base Lv.{field('BaseLv')} / Job Lv.{field('JobLv')}",
                skill=f'{host.skill_box.currentText()} Lv.{host.skill_LV_input.text()}', damage=damage, stats=stats,
                equipment=equipment, bonuses=bonus_rows, groups=groups,
                target_name=(getattr(host,'_monster_lookup_data',None) or {}).get('name') or '未指定怪物',
                target_info=' · '.join(text(getattr(host,n)) for n in ('race_box','size_box','element_box','class_box')) + '　屬性等級：'+host.element_lv_input.text(),
                target_left=target_left,target_right=target_right,
                special=' · '.join(w.text() for w in host.special_checkboxes.values() if w.isChecked()) or '無',
                buffs=' · '.join(n for n,w in host.skill_checkboxes.items() if w.isChecked()) or '無')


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

    def gradient_text(self,value,x,y,width,size=24,glow=False):
        font=self.font(size,True)
        while size>12 and QFontMetricsF(font).horizontalAdvance(str(value))>width:
            size-=1
            font=self.font(size,True)
        if not self.p:
            return
        path=QPainterPath()
        path.addText(QPointF(x,y+QFontMetricsF(font).ascent()),font,str(value))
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

    def equipment(self,x,y,w,equipment):
        cursor=y+47
        content_x=x+145
        for part,name,cards,note in equipment:
            start=cursor
            self.text(part,x+18,cursor,118,17,'#88caff',True)
            cursor+=self.wrapped(name,content_x,cursor,w-163,17,'#edf4ff',True)
            if cards:
                cursor+=self.wrapped(cards,content_x,cursor,w-163,16,'#bfccdd')
            if note:
                # QTextLayout does not turn plain newlines into visible gaps.
                # Put explicit spacing between parsed effects in the compact row.
                spaced_note = '　　'.join(line.strip() for line in str(note).splitlines() if line.strip())
                cursor += self.wrapped(spaced_note,content_x,cursor,w-163,16,'#b5ee73')
            cursor=max(start+31,cursor)+7
            self.line(x+16,cursor,w-32)
            if self.p:
                self.p.setPen(QPen(QColor('#2b4564'),1))
                self.p.drawLine(QPointF(content_x-12,start+2),QPointF(content_x-12,cursor-4))
            cursor+=5
        return cursor-y+6


def render_report(report):
    """Render the approved navy/ice-blue report directly from trusted data."""
    width=1200; margin=22; gap=14
    left_w=690; right_x=margin+left_w+gap; right_w=width-margin-right_x
    top_y=112; half=(width-2*margin-gap)/2
    measure=_ReportPainter()
    # All vertical sizes are measured before allocating the output image.
    damage=report['damage'] or [('傷害','目前無可顯示的傷害結果')]
    top_h=max(290,84+sum(104 if i==0 else 70 for i,_ in enumerate(damage)))
    special_h=measure.wrapped('敵方狀態：'+report['special'],0,0,half-40,17)
    info_h=measure.wrapped(report['target_info'],0,0,half-40,17)
    top_h=max(top_h,225+special_h+info_h)
    buff_y=top_y+top_h+gap
    buff_h=max(48,measure.wrapped(report['buffs'],0,0,width-240,17)+24)
    body_y=buff_y+buff_h+gap
    stats_h=244
    equipment_y=body_y+stats_h+gap
    equip_h=measure.equipment(margin,equipment_y,left_w,report['equipment'])
    groups=[('各項增傷素質',['數值'],[(k,[v],False) for k,v in report['bonuses']])]+report['groups']
    group_heights=[]
    for i,(_,headers,rows) in enumerate(groups):
        content=measure.table(0,0,right_w-24,headers,rows)
        group_heights.append((98 if i==0 else 40)+content+6)
    height=int(max(equipment_y+equip_h,body_y+sum(group_heights)+8*(len(groups)-1))+28)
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
        d.text(report['character'],690,14,width-712,16,align=Qt.AlignmentFlag.AlignRight)
        d.line(margin,54,width-2*margin)
        d.gradient_text(report['title'],margin+6,68,width-2*margin-12,27)
        d.card(margin,top_y,half,top_h,'技能傷害')
        d.text(report['skill'],margin+24,top_y+51,half-48,21,bold=True)
        cursor=top_y+91
        for i,(label,value) in enumerate(damage):
            d.text(label,margin+24,cursor,half-48,18,'#b6d5ef')
            d.gradient_text(value,margin+24,cursor+26,half-48,58 if i==0 else 36,True)
            cursor+=104 if i==0 else 70
            if i==0 and len(damage)>1:
                d.line(margin+24,cursor-5,half-48)
        tx=margin+half+gap
        d.card(tx,top_y,half,top_h,'敵方資訊')
        d.gradient_text(report['target_name'],tx+24,top_y+51,half-48,23)
        info_y=top_y+82
        actual_info=d.wrapped(report['target_info'],tx+24,info_y,half-48,17)
        def_y=info_y+actual_info+15
        d.line(tx+24,def_y-6,half-48)
        for col,rows in enumerate((report['target_left'],report['target_right'])):
            start=tx+24+col*(half-48)/2
            cell_w=(half-48)/2
            for row,(label,value) in enumerate(rows):
                d.text(label,start+col*12,def_y+row*29,cell_w*.38,18,'#bad1ec')
                d.text(value,start+cell_w*.36,def_y+row*29,cell_w*.64-8,16,align=Qt.AlignmentFlag.AlignRight)
        p.setPen(QPen(QColor('#365372'),1))
        p.drawLine(QPointF(tx+half/2,def_y+3),QPointF(tx+half/2,def_y+110))
        d.line(tx+24,def_y+122,half-48)
        d.wrapped('敵方狀態：'+report['special'],tx+24,def_y+131,half-48,17)
        d.card(margin,buff_y,width-2*margin,buff_h)
        d.gradient_text('▍角色 Buff',margin+15,buff_y+10,170,21)
        p.setPen(QPen(QColor('#365372'),1));p.drawLine(QPointF(margin+177,buff_y+10),QPointF(margin+177,buff_y+buff_h-10))
        d.wrapped(report['buffs'],margin+198,buff_y+13,width-2*margin-216,17)
        sw=(left_w-gap)/2
        for i,(label,keys) in enumerate((('基本素質',('STR','AGI','VIT','INT','DEX','LUK')),('特性素質',('POW','STA','WIS','SPL','CON','CRT')))):
            sx=margin+i*(sw+gap)
            d.card(sx,body_y,sw,stats_h,label)
            positions=(.04,.38,.49,.64,.75,.96)
            for value,pos in zip(('素質','基礎','','加成','','合計'),positions):
                d.text(value,sx+sw*pos-(32 if pos>.1 else 0),body_y+45,32 if pos>.1 else 50,15,'#b8cde7',align=Qt.AlignmentFlag.AlignRight if pos>.1 else Qt.AlignmentFlag.AlignLeft)
            for row,stat in enumerate([s for s in report['stats'] if s[0] in keys]):
                key,base,bonus,total=stat
                sy=body_y+73+row*26
                if row%2==0:p.fillRect(QRectF(sx+12,sy,sw-24,25),QColor(22,41,65,160))
                values=(key,base,'+' if not bonus.startswith('-') else '−',bonus.lstrip('-'),'=',total)
                for value,pos in zip(values,positions):
                    d.text(value,sx+sw*pos-(42 if pos>.1 else 0),sy,42 if pos>.1 else 50,17,align=Qt.AlignmentFlag.AlignRight if pos>.1 else Qt.AlignmentFlag.AlignLeft,height=25)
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
    finally:
        p.end()
    return image
