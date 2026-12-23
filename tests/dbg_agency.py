# -*- coding: utf-8 -*-
import sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from deepseek_qq.memory import Store
from deepseek_qq.life_agency import LifeAgency
tmp = Path(tempfile.mkdtemp(prefix='dbg-'))
st = Store(tmp / 'agency_topic')
b = LifeAgency(st)
for i, title in enumerate(("把老林那条线和结局弄明白","老林最后到底怎么收","把小说结局弄明白")):
    r = b.add("curiosity", title, priority=0.6+i*0.05)
    print('ADD', i, r.get('id'), r.get('status'), r.get('last_result'), len(b.items()))
print('ACTIVE', [(x.get('title'), x.get('status'), x.get('last_result')) for x in b.active()])
print('ALL', [(x.get('title'), x.get('status')) for x in b.items()])
b2 = LifeAgency(st)
print('B2', [(x.get('title'), x.get('status'), x.get('last_result')) for x in b2.items()])
