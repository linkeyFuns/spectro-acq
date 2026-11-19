# -*- coding: utf-8 -*-
"""P3：把 sp_gui.py 里 14 处进度清零收口成 _prog_reset()。

两种形态：
  成对（8 处，任务结束/中止）：pbar['value']=0 + lbl_prog.config(text='')
     两种书写顺序都见过 ⇒ 两条正则。
  落单（3 处，任务启动前）：只 pbar['value']=0（不清文本，progress 事件马上覆盖）
     ⇒ _prog_reset(clear_text=False)
"""
import io
import re

PATH = 'sp_gui.py'
with io.open(PATH, 'r', encoding='utf-8', newline='') as f:
    src = f.read()

before_pair = len(re.findall(r"self\.pbar\['value'\] = 0", src))

# 1) 成对：pbar 在前
src, n1 = re.subn(r"([ \t]*)self\.pbar\['value'\] = 0\n[ \t]*self\.lbl_prog\.config\(text=''\)\n",
                  r"\1self._prog_reset()\n", src)
# 2) 成对：lbl 在前
src, n2 = re.subn(r"([ \t]*)self\.lbl_prog\.config\(text=''\)\n[ \t]*self\.pbar\['value'\] = 0\n",
                  r"\1self._prog_reset()\n", src)
# 3) 落单的 pbar 清零（此时只剩任务启动前那 3 处）
src, n3 = re.subn(r"([ \t]*)self\.pbar\['value'\] = 0\n",
                  r"\1self._prog_reset(clear_text=False)\n", src)

with io.open(PATH, 'w', encoding='utf-8', newline='') as f:
    f.write(src)

print('pbar清零原文总数: %d' % before_pair)
print('成对(pbar在前): %d 处' % n1)
print('成对(lbl在前):  %d 处' % n2)
print('落单(clear_text=False): %d 处' % n3)
print('残留 pbar[value]=0: %d' % len(re.findall(r"self\.pbar\['value'\] = 0", src)))
print('残留 lbl_prog.config(text=空): %d'
      % len(re.findall(r"self\.lbl_prog\.config\(text=''\)", src)))
print('_prog_reset() 调用总数: %d' % len(re.findall(r"self\._prog_reset\(", src)))
