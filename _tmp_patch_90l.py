# -*- coding: utf-8 -*-
"""P0：把 scan_dry_run 90l 的文档路径改成"先新位置、后老位置"，CRLF 安全。"""
import io
import sys

P = 'tools/scan_dry_run.py'
OLD = (b"    _vp_path90 = os.path.join(_real_base, u'\xe6\x98\x8e\xe6\x97\xa5\xe9\xaa\x8c"
       b"\xe8\xaf\x81\xe8\xae\xa1\xe5\x88\x92_20261030.md')\r\n"
       b"    if not os.path.isfile(_vp_path90):\r\n")
NEW = (b"    # \xe2\x98\x85 2026-11-19\xef\xbc\x88P0 \xe5\xbd\x92\xe6\xa1\xa3\xef\xbc\x89\xef\xbc\x9a"
       b"\xe9\x98\x9f\xe5\x86\x85\xe8\xae\xa1\xe5\x88\x92\xe6\x96\x87\xe6\xa1\xa3\xe5\xb7\xb2"
       b"\xe7\xa7\xbb\xe5\x85\xa5 docs/reports/2026-10/\xef\xbc\x8c\r\n"
       b"    #   \xe5\x85\x88\xe6\x9f\xa5\xe6\x96\xb0\xe4\xbd\x8d\xe7\xbd\xae\xe3\x80\x81"
       b"\xe5\x86\x8d\xe9\x80\x80\xe5\x9b\x9e\xe6\xa0\xb9\xe7\x9b\xae\xe5\xbd\x95"
       b"\xef\xbc\x88\xe8\x80\x81\xe5\xbc\x80\xe5\x8f\x91\xe6\xa0\x91\xe4\xb8\x8e"
       b"\xe5\x8f\x91\xe5\xb8\x83\xe5\x8c\x85\xe9\x83\xbd\xe8\x83\xbd\xe8\xb7\x91\xef\xbc\x89\xe3\x80\x82\r\n"
       b"    _vp_path90 = None\r\n"
       b"    for _cand in (os.path.join(_real_base, u'docs', u'reports', u'2026-10',\r\n"
       b"                               u'\xe6\x98\x8e\xe6\x97\xa5\xe9\xaa\x8c\xe8\xaf\x81"
       b"\xe8\xae\xa1\xe5\x88\x92_20261030.md'),\r\n"
       b"                  os.path.join(_real_base, u'\xe6\x98\x8e\xe6\x97\xa5\xe9\xaa\x8c"
       b"\xe8\xaf\x81\xe8\xae\xa1\xe5\x88\x92_20261030.md')):\r\n"
       b"        if os.path.isfile(_cand):\r\n"
       b"            _vp_path90 = _cand\r\n"
       b"            break\r\n"
       b"    if _vp_path90 is None:\r\n")

data = io.open(P, 'rb').read()
n = data.count(OLD)
if n != 1:
    print('锚点命中 %d 次（应为 1），中止' % n)
    sys.exit(2)
out = data.replace(OLD, NEW, 1)
io.open(P, 'wb').write(out)
d2 = io.open(P, 'rb').read()
print('写回：CRLF=%d LF-only=%d' % (d2.count(b'\r\n'),
                                    d2.count(b'\n') - d2.count(b'\r\n')))
