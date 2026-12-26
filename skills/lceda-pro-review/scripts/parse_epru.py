# -*- coding: utf-8 -*-
"""解析立创EDA专业版 .epru 文档流，输出结构摘要。"""
import os, json, collections, sys

BASE = 'E:/WorkBuddy_project/2026-09-12-12-06-18/_eda_extract'


def load_segments(epru_path):
    with open(epru_path, encoding='utf-8', errors='replace') as f:
        txt = f.read()
    out = []
    bad = 0
    for line in txt.split('\n'):
        for s in line.split('||'):
            s = s.strip().rstrip('|').strip()
            if not s or not s.startswith('{'):
                continue
            try:
                out.append(json.loads(s))
            except Exception:
                bad += 1
    if bad:
        print('   [warn] unparsed segments:', bad)
    return out


def main():
    for proj in sorted(os.listdir(BASE)):
        p = os.path.join(BASE, proj, proj + '.epru')
        if not os.path.isfile(p):
            continue
        segs = load_segments(p)
        print('=' * 70)
        print('PROJECT:', proj, '| segments:', len(segs), '| size:', os.path.getsize(p))
        cnt = collections.Counter(s.get('type', '?') for s in segs)
        for t, c in cnt.most_common():
            print('   %-18s %6d' % (t, c))
        # 每类一个样例
        print('   --- samples ---')
        seen = set()
        for s in segs:
            t = s.get('type', '?')
            if t in seen:
                continue
            seen.add(t)
            txt = json.dumps(s, ensure_ascii=False)
            print('   [%s] %s' % (t, txt[:500]))


if __name__ == '__main__':
    main()
