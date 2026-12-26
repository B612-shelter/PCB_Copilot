# -*- coding: utf-8 -*-
"""原理图连线重建：把器件引脚与导线按坐标对接，还原引脚-网络关系。

可被 gen_report.py 复用（collect 返回结构化数据）。
用法: python review_conn.py [工程名]
"""
import os, sys, json, collections, math

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from parse_epru import load_segments, BASE

TOL = 0.6

POWER_NAME = {
    'Power-VCC': 'VCC', 'Power-VDD': 'VDD', 'Power-5V': '5V', 'Power-3V3': '3V3',
    'Power-3.3V': '3V3', 'Ground-GND': 'GND', 'Power-GND': 'GND', 'Ground-GNDA': 'GNDA',
}


def split_docs(segs):
    docs, cur = [], None
    for s in segs:
        if isinstance(s, dict) and 'docType' in s:
            cur = {'docType': s.get('docType'), 'uuid': s.get('uuid'), 'items': []}
            docs.append(cur)
        elif cur is not None:
            cur['items'].append(s)
    return docs


def pairs(items):
    out, pend = [], None
    for it in items:
        if not isinstance(it, dict) or 'docType' in it:
            continue
        if 'type' in it:
            pend = (it.get('type'), it.get('id'))
        elif pend is not None:
            out.append((pend, it))
            pend = None
    return out


class DSU:
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[ra] = rb


def pin_abs(cx, cy, px, py, rot, mirror):
    """符号内引脚坐标 -> 图纸绝对坐标。旋转约定已用实测器件验证。"""
    if mirror:
        px = -px
    r = int(round(float(rot or 0))) % 360
    if r == 0:
        dx, dy = px, py
    elif r == 90:
        dx, dy = -py, px
    elif r == 180:
        dx, dy = -px, -py
    else:
        dx, dy = py, -px
    return round(cx + dx, 3), round(cy + dy, 3)


def seg_dist(p, s):
    px, py = p
    x1, y1, x2, y2 = s[0], s[1], s[2], s[3]
    dx, dy = x2 - x1, y2 - y1
    if dx == 0 and dy == 0:
        return math.hypot(px - x1, py - y1)
    t = ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def build_symbols(docs):
    syms, docname = {}, {}
    for d in docs:
        if d['docType'] != 'SYMBOL':
            continue
        prs = pairs(d['items'])
        pin_list, attrs = [], collections.defaultdict(dict)
        symname = None
        for (t, o), dat in prs:
            if t == 'PIN':
                pin_list.append(dict(dat, id=o))
            elif t == 'ATTR':
                pid = dat.get('parentId')
                if pid:
                    attrs[pid][str(dat.get('key'))] = dat.get('value')
                elif str(dat.get('key')) == 'Symbol':
                    symname = dat.get('value')
            elif t == 'PART' and symname is None:
                symname = str(dat.get('title') or '').rsplit('.', 1)[0]
        docname[d['uuid']] = symname
        for p in pin_list:
            pid = p.get('partId')
            if not pid:
                continue
            ent = syms.setdefault(pid, {'name': symname or pid, 'pins': []})
            a = attrs.get(p['id'], {})
            pin = {'x': p.get('x'), 'y': p.get('y'), 'rot': p.get('rotation'),
                   'len': p.get('length'),
                   'name': a.get('Pin Name'), 'number': a.get('Pin Number'),
                   'type': a.get('Pin Type')}
            key = (pin['x'], pin['y'], pin['rot'])
            if not any((q['x'], q['y'], q['rot']) == key for q in ent['pins']):
                ent['pins'].append(pin)
    return syms, docname


def collect(proj):
    """返回 {page_uuid: {ncomp, nline, nets, lone}}"""
    p = os.path.join(BASE, proj, proj + '.epru')
    segs = load_segments(p)
    docs = split_docs(segs)
    syms, docname = build_symbols(docs)
    pages = {}

    for d in docs:
        if d['docType'] != 'SCH_PAGE':
            continue
        prs = pairs(d['items'])
        comps, lines = {}, []
        netattr = collections.defaultdict(str)
        for (t, o), dat in prs:
            if t == 'COMPONENT':
                comps[o] = dat
            elif t == 'LINE':
                lines.append((dat.get('startX'), dat.get('startY'),
                              dat.get('endX'), dat.get('endY'), dat.get('lineGroup')))
            elif t == 'ATTR' and str(dat.get('key')) in ('NET', 'Global Net Name') and dat.get('value'):
                netattr[dat.get('parentId')] = dat.get('value')
        info = collections.defaultdict(dict)
        for (t, o), dat in prs:
            if t == 'ATTR' and dat.get('parentId') in comps:
                info[dat['parentId']][str(dat.get('key'))] = dat.get('value')

        dsu = DSU()
        for i, s in enumerate(lines):
            dsu.union(('seg', i), ('pt', round(s[0], 2), round(s[1], 2)))
            dsu.union(('seg', i), ('pt', round(s[2], 2), round(s[3], 2)))

        pin_nodes = []
        for cid, c in comps.items():
            part = c.get('partId')
            if part not in syms or not syms[part]['pins']:
                continue
            symuuid = info.get(cid, {}).get('Symbol')
            if not symuuid:
                continue
            model = docname.get(symuuid) or syms[part]['name']
            desig = info.get(cid, {}).get('Designator')
            cx, cy = c.get('x', 0), c.get('y', 0)
            rot, mir = c.get('rotation', 0), c.get('isMirror', False)
            for pn in syms[part]['pins']:
                ax, ay = pin_abs(cx, cy, pn['x'], pn['y'], rot, mir)
                node = ('pin', cid, pn['number'], pn['name'], ax, ay)
                pin_nodes.append((node, (ax, ay), desig, model, pn))
                for i, s in enumerate(lines):
                    if seg_dist((ax, ay), s) < TOL:
                        dsu.union(node, ('seg', i))

        groups = collections.defaultdict(list)
        for node, pt, desig, model, pn in pin_nodes:
            groups[dsu.find(node)].append((desig, model, pn, pt))

        seg_root = {i: dsu.find(('seg', i)) for i in range(len(lines))}
        names = collections.defaultdict(set)
        for i, s in enumerate(lines):
            if s[4] in netattr:
                names[seg_root[i]].add(netattr[s[4]])
        for node, pt, desig, model, pn in pin_nodes:
            if model in POWER_NAME:
                names[dsu.find(node)].add(POWER_NAME[model])

        rows = []
        for root, members in groups.items():
            segidx = [i for i in range(len(lines)) if seg_root.get(i) == root]
            rows.append({'nm': '/'.join(sorted(names.get(root, []))),
                         'root': str(root), 'm': members, 's': segidx})
        rows.sort(key=lambda r: (r['nm'] == '', -len(r['m'])))

        nets, lone, wid = [], [], 0
        for r in rows:
            if len(r['m']) < 2 and not r['s']:
                for desig, model, pn, pt in r['m']:
                    lone.append({'desig': desig, 'model': model,
                                 'num': pn['number'], 'name': pn['name'],
                                 'type': pn['type'], 'x': pt[0], 'y': pt[1]})
                continue
            wid += 1
            nets.append({
                'name': r['nm'], 'auto': (r['nm'] == ''), 'idx': wid,
                'members': [{'desig': d_, 'model': m_, 'num': p['number'],
                             'name': p['name'], 'x': pt[0], 'y': pt[1]}
                            for d_, m_, p, pt in r['m']],
                'segs': [[s[0], s[1], s[2], s[3]] for s in
                         [lines[i] for i in r['s']]],
            })
        pages[d['uuid']] = {'ncomp': len(comps), 'nline': len(lines),
                            'nets': nets, 'lone': lone}
    return pages


def render(proj, pages):
    print('#' * 74)
    print('#', proj)
    for uuid, pg in pages.items():
        print('=' * 74)
        print('PAGE %s   器件=%d 走线段=%d' % (uuid, pg['ncomp'], pg['nline']))
        for n in pg['nets']:
            label = n['name'] or '(未命名#%d)' % n['idx']
            print('  [网络] %-18s 引脚%d 走线%d' % (label, len(n['members']), len(n['segs'])))
            for m in n['members']:
                print('         %-5s %-24s pin=%-4s %s' % (
                    m['desig'] or '?', m['model'], m['num'], m['name']))
        bydev = collections.OrderedDict()
        for m in sorted(pg['lone'], key=lambda m: (str(m['desig']), str(m['num']))):
            bydev.setdefault('%s (%s)' % (m['desig'] or '?', m['model']), []).append(m)
        print('  [未连接引脚] 共 %d 个，分布在 %d 个器件:' % (len(pg['lone']), len(bydev)))
        for dev, lst in bydev.items():
            print('         %-34s %d 个: %s' % (
                dev, len(lst),
                ', '.join('%s(%s)' % (m['num'], m['name']) for m in lst[:12])
                + (' ...' if len(lst) > 12 else '')))


if __name__ == '__main__':
    for proj in (sys.argv[1:] or ['工创赛']):
        render(proj, collect(proj))
