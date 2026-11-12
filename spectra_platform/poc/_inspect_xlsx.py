# -*- coding: utf-8 -*-
"""只读探查 xlsx 结构（标准库 zipfile + ElementTree，不装 openpyxl）。"""
import re
import sys
import zipfile
import xml.etree.ElementTree as ET

NS = {'m': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}


def col_index(ref):
    letters = re.match(r'[A-Z]+', ref).group(0)
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def main(path):
    z = zipfile.ZipFile(path)
    names = z.namelist()
    print('ZIP entries:', len(names))
    wb = ET.fromstring(z.read('xl/workbook.xml'))
    sheets = [(s.get('name'), s.get('sheetId'),
               s.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'))
              for s in wb.iter('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}sheet')]
    print('sheets:', sheets)
    shared = []
    if 'xl/sharedStrings.xml' in names:
        ss = ET.fromstring(z.read('xl/sharedStrings.xml'))
        for si in ss.findall('m:si', NS):
            shared.append(''.join(t.text or '' for t in si.iter(
                '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t')))
    print('shared strings:', len(shared))
    sheet_files = sorted(n for n in names if re.match(r'xl/worksheets/sheet\d+\.xml$', n))
    print('sheet files:', sheet_files)
    for sf in sheet_files[:3]:
        root = ET.fromstring(z.read(sf))
        rows = root.findall('.//m:row', NS)
        print('--- %s rows=%d' % (sf, len(rows)))
        for r in rows[:6]:
            vals = []
            for c in r.findall('m:c', NS):
                t = c.get('t')
                v = c.find('m:v', NS)
                if v is None:
                    isn = c.find('m:is', NS)
                    txt = ''.join(x.text or '' for x in isn.iter(
                        '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t')) if isn is not None else ''
                else:
                    txt = v.text
                    if t == 's':
                        txt = shared[int(txt)]
                vals.append('%s=%s' % (c.get('r'), txt))
            print('  ', ' | '.join(vals[:14]))
        if rows:
            last = rows[-1]
            print('  last row:', ' | '.join('%s=%s' % (
                c.get('r'), (c.find('m:v', NS).text if c.find('m:v', NS) is not None else ''))
                for c in last.findall('m:c', NS))[:300])


if __name__ == '__main__':
    main(sys.argv[1])
