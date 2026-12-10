# -*- coding: utf-8 -*-
"""行尾符守卫：确认工作区文件的行尾风格没有被脚本意外改写。

为什么需要它（2026-10-08 实际踩到）
-----------------------------------
本仓库的行尾风格**不统一**且是历史形成的：

    .bat / py32/spectro_console.py / tools/build_dist.py   → CRLF
    其余 .py / .md                                          → LF

用 Python 脚本批量改代码时，如果写文件时用了 `newline='\\n'`（或走了二进制
解码再以 LF 写回），被改的文件会**整份**从 CRLF 变成 LF。这不影响运行
（Python 两种都吃），但 `git diff` 会把 723 行的文件报成"改了 1425 行"，
真实改动被淹没、`git blame` 也废掉。当天就是这样把
`py32/spectro_console.py` 与 `tools/build_dist.py` 判成"全文重写"的。

用法（在项目根目录）
--------------------
    py32\\python.exe tools\\check_eol.py

退出码 0 = 全部与 HEAD 一致；1 = 有文件被改写（会列出文件名）。
新增文件（HEAD 里没有的）只打印不判定。

盲区（2026-10-09 补）
--------------------
老版本的判据只看 "CRLF 与纯 LF 谁多"，**完全无视落单 CR**。于是 `\r\r\n`
（双 CR —— 编辑工具把 `\r\n` 读成两个字符、写回时又多带一个 CR）会被统计成
(crlf=N, lf=0, cr=N)：与正常 CRLF 的 (N,0,0) 在主判据上**一模一样**，一路判 OK。
2026-10-09 发现 `tools\build_dist.py` 的**每一行**都是 `\r\r\n`，而它此前一直是
"OK"。现在补两条判据：双 CR 变多、落单 CR 变多。

⚠️ 这是**开发机**上的维护工具，不进发布包、也不进 SELFTEST
（现场没有 git 仓库，跑不了）。
"""
import argparse
import subprocess
import sys

# 关心的文件：容易被脚本改到的源码与文档
FILES = [
    'py32/sp_worker.py',
    'py32/spectro_console.py',
    'py32/sp_wavelength_cal.py',
    'py32/sp_bins.py',
    'py32/spectro_daemon.py',
    'py32/sp_paths.py',
    'py32/sp_hv.py',
    'sp_gui.py',
    'sp_style.py',
    'sp_optics.py',
    'sp_config.py',
    'sp_log.py',
    'sp_baseline.py',
    'tools/build_dist.py',
    'tools/scan_dry_run.py',
    'tools/check_gui_style.py',
    'tools/check_curve_text.py',
    'tools/log_verify.py',
    'SELFTEST.bat',
    'README.md',
    'VERSION',
]


def _auto_crlf_docs():
    """自动发现 `docs/contract/` 下**本来就是 CRLF** 的 md。

    ★ 2026-11-10 补：上面是硬编码清单，漏了 docs/contract ——
      `仪器软硬件规格总表.md` 被脚本按 LF 重写，整文件 536 行"假改动"，
      而 check_eol 一声不吭（它根本没看这个文件）。
      这里只收 HEAD 里是**纯 CRLF** 的，不碰本来就是 LF 的文档，
      所以输出不会变长，也不用维护第二份名单。
    """
    try:
        # ★ core.quotepath=false：默认会把中文路径输出成 "docs/contract/\346\211\213..."，
        #   带引号+八进制转义 ⇒ 后面 git show HEAD:<path> 一个都找不到（静默返回空）。
        r = subprocess.run(['git', '-c', 'core.quotepath=false',
                            'ls-files', 'docs/contract/*.md'],
                           capture_output=True)
        names = r.stdout.decode('utf-8', 'replace').splitlines()
    except Exception:                            # noqa: BLE001
        return []
    out = []
    for n in names:
        hb = head_bytes(n)
        if not hb:
            continue
        crlf, lf, _cr, _cc = stats(hb)
        if crlf > 0 and lf == 0:
            out.append(n)
    return out



def stats(b):
    """→ (CRLF 个数, 纯 LF 个数, 落单 CR 个数, \\r\\r\\n 双 CR 个数)"""
    crlf = b.count(b'\r\n')
    return (crlf, b.count(b'\n') - crlf, b.count(b'\r') - crlf,
            b.count(b'\r\r\n'))


def head_bytes(path):
    r = subprocess.run(['git', 'show', 'HEAD:' + path], capture_output=True)
    return None if r.returncode != 0 else r.stdout


def _want_crlf(p):
    """HEAD 里这个文件是 CRLF 风格吗（LF 文件返回 False）。"""
    hb = head_bytes(p)
    if hb is None:
        return False
    c, l, _cr, _cc = stats(hb)
    return c > l



# ★ 2026-11-10：把「HEAD 里本来就是 CRLF」的契约文档一并纳入检查
FILES = FILES + _auto_crlf_docs()

def _fix(p, want_crlf):
    """把文件行尾改回 HEAD 的风格（二进制 replace，不碰其余字节）。

    ★ 2026-10-20 加 `--fix`：这个坑在同一天踩了 5 次 —— 用
      `io.open(encoding=...)` + `newline=''` 写 CRLF 文件，会把它悄悄变成 LF，
      而 check_eol 只是**报告**，每次都要我手写一段二进制 replace。
      现在一条命令搞定；双 CR 也一并收敛（replace 顺序：先 \r\r\n → \r\n）。
    """
    with open(p, 'rb') as f:
        b = f.read()
    b = b.replace(b'\r\r\n', b'\r\n')
    if want_crlf:
        b = b.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
    else:
        b = b.replace(b'\r\n', b'\n')
    with open(p, 'wb') as f:
        f.write(b)


def main(argv=None):
    ap = argparse.ArgumentParser(description='行尾风格守卫（对照 HEAD）')
    ap.add_argument('--fix', action='store_true',
                    help='自动把行尾改回 HEAD 的风格（二进制 replace）')
    args = ap.parse_args(argv)
    bad = []
    print('%-30s %-20s %-20s %s'
          % ('文件', 'HEAD(crlf/lf/cr)', '工作区(crlf/lf/cr)', '判定'))
    print('-' * 96)
    for p in FILES:
        try:
            with open(p, 'rb') as f:
                cur = f.read()
        except OSError:
            print('%-30s %s' % (p, '(工作区不存在，跳过)'))
            continue
        hb = head_bytes(p)
        cs = stats(cur)
        if hb is None:
            verdict, hs = '(HEAD 无此文件，新增)', '-'
        else:
            h_crlf, h_lf, h_cr, h_crcrlf = stats(hb)
            c_crlf, c_lf, c_cr, c_crcrlf = stats(cur)
            hs = '%d/%d/%d' % (h_crlf, h_lf, h_cr)
            if h_crlf > h_lf and c_crlf < c_lf:
                verdict = '★ CRLF 被改写成 LF'
                bad.append(p)
            elif h_lf > h_crlf and c_lf < c_crlf:
                verdict = '★ LF 被改写成 CRLF'
                bad.append(p)
            elif c_crcrlf > h_crcrlf:
                verdict = '★ 出现 \\r\\r\\n（双 CR，编辑工具读坏）'
                bad.append(p)
            elif c_cr > h_cr:
                verdict = '★ 落单 CR 增多'
                bad.append(p)
            else:
                verdict = 'OK'
        print('%-30s %-20s %-20s %s'
              % (p, hs, '%d/%d/%d' % cs[:3], verdict))

    print()
    if bad:
        print('✗ %d 个文件的行尾风格与 HEAD 不一致：' % len(bad))
        for p in bad:
            print('    ' + p)
        print()
        if args.fix:
            for p in bad:
                _fix(p, _want_crlf(p))
                print('  已按 HEAD 风格修复：%s' % p)
            print()
            print('✅ 已自动修复；建议再跑一次确认。')
            return 0
        print('修复：python tools/check_eol.py --fix')
        print('      （或手工：把文件内容按 HEAD 风格重写一遍，二进制读写，不碰其余字节）')
        print('      · 双 CR（\\r\\r\\n）：  b.replace(b"\\r\\r\\n", b"\\r\\n")')
        print('      · 落单 CR：先确认是不是错误（正常文本行尾只有 CRLF 或 LF）')
        return 1
    print('✅ 全部文件的换行风格与 HEAD 一致。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
