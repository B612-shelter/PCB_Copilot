# -*- coding: utf-8 -*-
"""生成连线审查 HTML 报告。"""
import os, sys, html, datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from review_conn import collect

OUT_DIR = 'E:/WorkBuddy_project/2026-09-12-12-06-18/output'
OUT = os.path.join(OUT_DIR, 'EDA连线审查报告.html')

PROJECTS = [
    ('工创赛', 'E:/LCEDA-Proonline-projects-backup/工创赛/工创赛_2026-09-10-21-03-17.zip'),
    ('移动稳压5V电源', 'E:/LCEDA-Proonline-projects-backup/移动稳压5V电源/移动稳压5V电源_2026-08-17-20-00-51.zip'),
]

PAGE_TITLE = {
    '9589d59c36fd4af1': '工创赛 - 供电页',
    '6ced83f4d1c73f30': '工创赛 - 基础页',
    '49bd540c0b087182': '移动稳压5V电源 - P1',
}


def esc(s):
    return html.escape(str('' if s is None else s))


def net_block(n):
    label = n['name'] or '(未命名 #%d)' % n['idx']
    cls = 'warn' if n['auto'] else 'ok'
    rows = ''.join(
        '<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td class="dim">(%s, %s)</td></tr>'
        % (esc(m['desig'] or '?'), esc(m['model']), esc(m['num']), esc(m['name']),
           esc(m['x']), esc(m['y']))
        for m in n['members'])
    return (
        '<div class="net">'
        '<div class="nethead"><span class="badge %s">%s</span>'
        '<span class="meta">%d 个引脚 · %d 段走线</span></div>'
        '<table><thead><tr><th>位号</th><th>器件</th><th>引脚号</th><th>引脚名</th>'
        '<th>坐标</th></tr></thead><tbody>%s</tbody></table></div>'
    ) % (cls, esc(label), len(n['members']), len(n['segs']), rows)


def lone_block(lone):
    if not lone:
        return ''
    bydev = {}
    for m in lone:
        bydev.setdefault('%s (%s)' % (m['desig'] or '?', m['model']), []).append(m)
    rows = ''
    for dev, lst in bydev.items():
        names = ', '.join('%s(%s)' % (m['num'], m['name']) for m in lst)
        rows += ('<tr><td>%s</td><td>%d</td><td class="mono">%s</td></tr>'
                 % (esc(dev), len(lst), esc(names)))
    return ('<div class="lone"><div class="nethead"><span class="badge bad">未连接</span>'
            '<span class="meta">共 %d 个引脚，分布在 %d 个器件</span></div>'
            '<table><thead><tr><th>器件</th><th>悬空脚数</th><th>引脚</th></tr></thead>'
            '<tbody>%s</tbody></table></div>') % (len(lone), len(bydev), rows)


def build():
    parts = []
    head = '''<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>立创EDA 原理图连线审查报告</title>
<style>
:root{--ink:#1f2933;--dim:#6b7785;--line:#dde3ec;--bg:#f7f9fc;--acc:#1f4e79;}
*{box-sizing:border-box}
body{margin:0;padding:36px 28px 72px;background:var(--bg);color:var(--ink);
 font:14px/1.7 "Microsoft YaHei","Segoe UI",sans-serif;}
.wrap{max-width:1180px;margin:0 auto}
h1{font-size:26px;margin:0 0 6px;color:var(--acc);letter-spacing:.5px}
.sub{color:var(--dim);font-size:13px;margin-bottom:26px}
h2{font-size:19px;margin:38px 0 12px;padding-left:11px;border-left:4px solid var(--acc);color:var(--acc)}
h3{font-size:15px;margin:22px 0 8px;color:#2c3e50}
.card{background:#fff;border:1px solid var(--line);border-radius:10px;padding:18px 20px;margin:14px 0;
 box-shadow:0 1px 3px rgba(31,78,121,.05)}
.meta{color:var(--dim);font-size:12.5px}
.net{border:1px solid var(--line);border-radius:8px;padding:12px 14px;margin:10px 0;background:#fcfdff}
.lone{border:1px solid #f0c9c4;border-radius:8px;padding:12px 14px;margin:10px 0;background:#fff8f7}
.nethead{display:flex;align-items:center;gap:10px;margin-bottom:8px}
.badge{display:inline-block;padding:2px 10px;border-radius:11px;font-size:12.5px;font-weight:600}
.badge.ok{background:#e3f2e6;color:#22693a}
.badge.warn{background:#fdf0dc;color:#8a5a12}
.badge.bad{background:#fdecec;color:#a52a1e}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{border:1px solid var(--line);padding:5px 9px;text-align:left;vertical-align:top}
th{background:#f1f5fa;font-weight:600;color:#33475b}
td.mono{font-family:Consolas,monospace;font-size:12.5px}
td.dim{color:var(--dim);font-family:Consolas,monospace;font-size:12.5px}
ul{margin:8px 0 8px 20px;padding:0}
li{margin:5px 0}
.tag{display:inline-block;padding:1px 7px;border-radius:4px;font-size:12px;background:#eef2f8;color:#3c5570;margin-right:6px}
.hl{background:#fff3cd;padding:0 3px;border-radius:3px}
code{background:#eef2f8;padding:1px 5px;border-radius:4px;font-family:Consolas,monospace;font-size:12.5px}
.foot{margin-top:44px;padding-top:16px;border-top:1px solid var(--line);color:var(--dim);font-size:12.5px}
</style></head><body><div class="wrap">
<h1>立创EDA 原理图连线审查报告</h1>
<div class="sub">数据来源：立创EDA专业版自动备份档 · 生成时间 __TIME__</div>
'''
    parts.append(head.replace('__TIME__', datetime.datetime.now().strftime('%Y-%m-%d %H:%M')))

    parts.append('''<div class="card">
<h3>这份报告是怎么来的</h3>
<p>立创EDA专业版的工程文件（<code>.epru</code>）本质是一份带坐标的文档流：每个器件记录了
<b>型号、位置、旋转、镜像</b>，每段走线记录了<b>起点和终点坐标</b>，每个器件符号里又定义了
<b>引脚在符号坐标系中的位置</b>。把三者对上，就能算出「哪个引脚落在哪段走线上」，
进而还原出完整的网络表——也就是你在图纸上连的那些线。</p>
<ul>
<li>器件引脚绝对坐标 = 符号内引脚坐标 → 按器件旋转/镜像变换 → 加上器件位置</li>
<li>走线按端点合并（端点重合即电气连通；十字交叉但没有连接点的不算连通）</li>
<li>引脚坐标落在某段走线上（容差 0.6 图纸单位）即判定为连接到该网络</li>
<li>网络名来自图纸上的网络标签和电源/地符号；显示为 <code>(未命名)</code> 表示没起名</li>
</ul>
<p class="meta">所有坐标均为原始图纸坐标，可直接与软件中的对象位置核对。</p>
</div>''')

    # 数据来源
    parts.append('<h2>数据来源与时效</h2><div class="card"><table>'
                 '<thead><tr><th>工程</th><th>备份文件</th></tr></thead><tbody>')
    for name, path in PROJECTS:
        parts.append('<tr><td>%s</td><td class="mono">%s</td></tr>' % (esc(name), esc(path)))
    parts.append('</tbody></table>'
                 '<p class="meta" style="margin-top:10px">注意：这是软件的自动备份档，'
                 '不是当前云端版本。若之后又改过图纸，本报告结论可能已过时。</p></div>')

    data = {}
    for name, _ in PROJECTS:
        data[name] = collect(name)

    # 各工程详情
    for name, _ in PROJECTS:
        pages = data[name]
        total_nets = sum(len(p['nets']) for p in pages.values())
        total_lone = sum(len(p['lone']) for p in pages.values())
        parts.append('<h2>%s</h2>' % esc(name))
        parts.append('<div class="card"><span class="meta">原理图页数 %d · '
                     '有连线的网络 %d 个 · 未连接引脚 %d 个</span></div>'
                     % (len(pages), total_nets, total_lone))
        for uuid, pg in pages.items():
            title = PAGE_TITLE.get(uuid, '页面 %s' % uuid[:8])
            parts.append('<h3>%s <span class="meta">（器件 %d 个 · 走线段 %d 条）</span></h3>'
                         % (esc(title), pg['ncomp'], pg['nline']))
            if not pg['nets']:
                parts.append('<div class="card meta">这一页没有任何两个以上引脚连成网络。</div>')
            for n in pg['nets']:
                parts.append(net_block(n))
            parts.append(lone_block(pg['lone']))

    # 解读
    parts.append('''
<h2>审查结论</h2>

<h3>工创赛</h3>
<div class="card">
<p><b>供电页</b></p>
<ul>
<li>四节 18650 电池座（U4~U7）：正极全部连到同一个网络，负极全部连到另一个网络
（<code>BUS[0:5]</code>），属于<span class="hl">四节并联</span>接法。</li>
<li>接线端子 U8 的 1 脚与保险丝 F1 的 1 脚同网（<code>BUS0</code>）；另一侧连电池正极。</li>
<li><b>TPS565201（U3）的 6 个引脚全部悬空</b>——输入、输出、反馈、使能、自举一个都没接，
这一页的降压电路实际上还没开始画。</li>
<li>并联电池要注意：多节 18650 直接并联，必须电压接近、容量一致，否则会互相充放电；
实际产品还要加保护板和均衡，这份图纸里都没有体现。</li>
</ul>
<p style="margin-top:14px"><b>基础页</b></p>
<ul>
<li>STM32F407VET6 只连了 PC14 / PC15 到 32.768kHz 晶振（U2），其余 <b>34 个引脚全部悬空</b>，
包括 PA0~PA15、PB0~PB15 整组 GPIO。</li>
<li>8MHz 晶振 X1 的 OSC1 / OSC2 各自孤立，<b>没有连到 MCU 的 OSC_IN / OSC_OUT</b>。</li>
<li>去耦电容 C3~C8（100nF）：每个电容只有一端接在 VCC 或 GND 网络上，<b>另一端全部悬空</b>。
电容只有两端都接好才起作用，现在等于没接。</li>
<li>C1 / C2（2.2uF）：一端接地、另一端悬空，同样是半截连接。</li>
<li>C9（1uF）：一端 VCC、一端 GND，这一颗是<b>接对的</b>。</li>
</ul>
</div>

<h3>移动稳压5V电源</h3>
<div class="card">
<p>整个工程只有 13 个器件、37 段走线，其中只有 4 个网络真的连上了：</p>
<table><thead><tr><th>网络</th><th>连到的引脚</th></tr></thead><tbody>
<tr><td>(未命名#1)</td><td>TPS565201 的 VFB + EN，R1(10k) 一端，L1(2.2uH) 一端</td></tr>
<tr><td>(未命名#2)</td><td>TPS565201 的 GND，R1(10k) 另一端</td></tr>
<tr><td>(未命名#3)</td><td>TPS565201 的 SW，R2(33.2k) 一端</td></tr>
<tr><td>(未命名#4)</td><td>TPS565201 的 VBST，R2(33.2k) 另一端</td></tr>
</tbody></table>
<p style="margin-top:12px">按 TPS565201 的典型应用电路逐脚核对，这几处<b>对不上</b>：</p>
<ul>
<li><span class="tag">自举</span>VBST 与 SW 之间应该是<b>自举电容</b>（约 100nF），
数据里这两点之间接的是一颗 <b>33.2k 电阻（R2）</b>。</li>
<li><span class="tag">开关</span>SW 应该接<b>电感</b>，数据里 SW 接的是电阻 R2；而电感 L1 的一端
落在反馈网络里。</li>
<li><span class="tag">反馈</span>FB 应该接<b>分压电阻的中点</b>。数据里 FB 与 EN、电感输出端连在一起，
看不到上分压电阻，这样反馈会直接采到输出，输出电压会掉到基准电压附近。</li>
<li><span class="tag">使能</span>EN 与 FB 同网，正常应接输入电压或使能控制信号。</li>
<li><span class="tag">输入</span>VIN 完全悬空——没有接任何电源。</li>
</ul>
<p style="margin-top:12px"><b>其余器件都没接线：</b>STM32F103C8T6 全部 48 个引脚、MCP4725 全部 6 个引脚、
USB 接口全部 5 个引脚、电池座 4 个引脚、CN1/CN2 接线端子、输出电容 C1/C2（10uF）、电感 L1 的另一端。</p>
<p class="meta" style="margin-top:12px">上面每一条都是从坐标数据直接读出来的，坐标已在各网络的表格里列出，
可以和软件里的实际位置逐条比对。</p>
</div>

<h2>怎么自己判断连线对不对</h2>
<div class="card">
<ul>
<li><b>第一原则：对着数据手册的典型应用电路逐脚核对。</b>芯片手册里都有一张「Typical Application」，
每个外围器件接在哪两个脚之间、取值多少，图上都标了。把你这张图的连线一条条对上去，
不同就是错。TPS565201 的手册就是最好的对照表。</li>
<li><b>EDA 的连接规则：只有端点和端点重合才算连上。</b>两条线十字交叉、但没有连接点（实心圆点）的，
电气上没关系。这是新手最容易误判的地方——看起来"碰上了"，其实没连。</li>
<li><b>电源和地是全局的。</b>VCC、GND 这类符号不用画线相连，同名即连通。</li>
<li><b>网络名不要留空。</b>文件名显示 <code>$1N23</code> 这种自动名字，说明这条网络没起名字。
起个好名字（比如 <code>SW_NODE</code>、<code>FB_DIV</code>）能让检查效率翻倍。</li>
<li><b>电容必须两端都接。</b>去耦电容一端接电源引脚、一端接地，缺一个脚就等于没装。</li>
<li><b>画完一页就通读一遍网络。</b>在软件的「网络」面板里点每条网络，看它应该连的引脚是不是都在里面。</li>
</ul>
</div>
''')

    parts.append('<div class="foot">本报告由脚本从工程文件的原始坐标重建生成，未修改任何工程内容。</div>')
    parts.append('</div></body></html>')

    os.makedirs(OUT_DIR, exist_ok=True)
    with open(OUT, 'w', encoding='utf-8') as f:
        f.write(''.join(parts))
    print('written:', OUT)


if __name__ == '__main__':
    build()
