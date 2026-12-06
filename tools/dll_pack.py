# -*- coding: utf-8 -*-
"""Andor DLL 的打包/解包（构建流水线用；本文件不含任何 DLL 内容）。

为什么需要它
------------
公开仓库不能存放 ShamrockCIF.dll / atshamrock.dll（许可禁止再分发），
但 CI 要构建"私有完整包"必须拿到它们。走 GitHub Secret：

    两个 DLL 原始 265 KB → lzma 后 84 KB → base64 后 114 KB
    Secret 单条上限 48 KB ⇒ 必须切成 3 段，CI 里再拼回来。

本脚本只负责"格式"这一层，让 workflow 里不出现长串 -c 代码。

用法
----
本机生成（不写仓库，产出 dll.b64 与分段文件）：
    py32\\python.exe tools\\dll_pack.py pack --out dll.b64 --split 47000

CI 还原（dll.b64 是 3 段 Secret 拼接后的结果）：
    python tools\\dll_pack.py unpack dll.b64 "LAB_work\\LAB\\2011andorSR430积分"

两者都比"手写一长串 -c"更可靠：pack 会校验两个文件都在，
unpack 会校验解出的字节数与文件名，并打印 SHA256 便于对账。
"""
import argparse
import base64
import hashlib
import lzma
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DLL_SRC = os.path.join(BASE, 'LAB_work', 'LAB', '2011andorSR430积分')
DLL_NAMES = ['ShamrockCIF.dll', 'atshamrock.dll']


def _pack(names):
    """[4 字节长度][内容] 依次拼接后 lzma 压缩。"""
    buf = b''
    for n in names:
        p = os.path.join(DLL_SRC, n)
        if not os.path.isfile(p):
            raise SystemExit('[FAIL] 缺 DLL：%s' % p)
        data = open(p, 'rb').read()
        buf += len(data).to_bytes(4, 'little') + data
    return lzma.compress(buf, preset=9)


def _unpack(blob, dest):
    """还原两个 DLL；按长度前缀切分，不依赖文件系统顺序。"""
    raw = lzma.decompress(blob)
    os.makedirs(dest, exist_ok=True)
    off = 0
    written = []
    for n in DLL_NAMES:
        if off + 4 > len(raw):
            raise SystemExit('[FAIL] 数据不完整：读不到 %s 的长度前缀' % n)
        size = int.from_bytes(raw[off:off + 4], 'little')
        off += 4
        if off + size > len(raw):
            raise SystemExit('[FAIL] 数据不完整：%s 需要 %d B，只剩 %d B'
                             % (n, size, len(raw) - off))
        data = raw[off:off + size]
        off += size
        p = os.path.join(dest, n)
        open(p, 'wb').write(data)
        written.append((n, size, hashlib.sha256(data).hexdigest()[:16]))
    if off != len(raw):
        raise SystemExit('[FAIL] 尾部有多余字节：%d B' % (len(raw) - off))
    return written


def cmd_pack(args):
    blob = _pack(DLL_NAMES)
    b64 = base64.b64encode(blob).decode('ascii')
    with open(args.out, 'w', encoding='ascii', newline='\n') as f:
        f.write(b64)
    parts = [b64[i:i + args.split] for i in range(0, len(b64), args.split)]
    print('原始 %d B -> lzma %d B -> base64 %d B' % (sum(
        os.path.getsize(os.path.join(DLL_SRC, n)) for n in DLL_NAMES), len(blob), len(b64)))
    print('已写 %s；按 %d 字符切成 %d 段：' % (args.out, args.split, len(parts)))
    for i, part in enumerate(parts, 1):
        p = '%s.part%d' % (args.out, i)
        with open(p, 'w', encoding='ascii', newline='\n') as f:
            f.write(part)
        print('  %s  (%d 字符)' % (p, len(part)))
    if len(parts) > 1:
        print('\n下一步（每段单独设一次 Secret）：')
        for i in range(1, len(parts) + 1):
            print('  gh secret set ANDOR_DLL_%d < %s.part%d' % (i, args.out, i))
    return 0


def cmd_unpack(args):
    with open(args.b64, encoding='ascii') as f:
        b64 = f.read().strip()
    try:
        blob = base64.b64decode(b64, validate=True)
    except Exception as e:
        raise SystemExit('[FAIL] base64 解码失败（Secret 拼接可能缺段）：%s' % e)
    written = _unpack(blob, args.dest)
    print('已还原到 %s' % args.dest)
    for n, size, sha in written:
        print('  %-18s %7d B  sha256:%s…' % (n, size, sha))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description='Andor DLL 打包/解包（供 CI 注入 Secret）')
    sub = ap.add_subparsers(dest='cmd', required=True)

    p = sub.add_parser('pack', help='从 LAB_work 读两个 DLL，生成 base64（可分段）')
    p.add_argument('--out', default='dll.b64')
    p.add_argument('--split', type=int, default=30000,
                   help='每段字符数。上限取 30000 而不是 Secret 的 48 KB：'
                        'CI 里要把每段读进 Windows 环境变量（单项上限 32767）')
    p.set_defaults(func=cmd_pack)

    u = sub.add_parser('unpack', help='把 base64 还原成两个 DLL')
    u.add_argument('b64')
    u.add_argument('dest')
    u.set_defaults(func=cmd_unpack)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == '__main__':
    sys.exit(main())
