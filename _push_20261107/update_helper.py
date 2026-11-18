# -*- coding: utf-8 -*-
"""工控机更新助手（目标机侧执行）。

纪律：不碰仪器、不启动服务/界面、不改高压。检测到光谱程序仍在运行就拒绝更新。
流程：核对新包凭据 → 旧目录整体改名留档 → 新包同卷移入 → 从留档恢复配置与数据
      → CHECK_ENV / SELFTEST → 写报告。任何一步失败都尽量回滚到旧目录。
"""
import argparse
import datetime
import os
import shutil
import subprocess
import sys

CONFIG_FILES = ['光学条件.json', '暗本底基线.json', '暗本底扫描基线.csv',
                'gui_prefs.json']
DATA_DIRS = ['现场验证_SR430快照', '日志']
EXTRA_FILES = ['操作日志.md']
BUSY_MARKERS = ('spectro_daemon.py', 'sp_gui.py', 'spectro_console.py')


def read_text(path):
    try:
        with open(path, 'r', encoding='utf-8-sig') as f:
            return f.read()
    except (OSError, UnicodeError):
        return ''


def running_spectro():
    """返回仍在运行的光谱进程命令行（找不到查询工具时返回 None = 未知）。"""
    cmds = [
        ['wmic', 'process', 'where',
         "name='python.exe' or name='pythonw.exe'",
         'get', 'ProcessId,CommandLine', '/format:csv'],
        ['powershell', '-NoProfile', '-Command',
         "Get-CimInstance Win32_Process -Filter \"name='python.exe' or "
         "name='pythonw.exe'\" | Select-Object ProcessId,CommandLine | "
         "ConvertTo-Csv -NoTypeInformation"],
    ]
    for cmd in cmds:
        try:
            raw = subprocess.check_output(cmd, stderr=subprocess.STDOUT,
                                          timeout=90)
        except Exception:
            continue
        txt = None
        for enc in ('utf-8', 'gbk', 'utf-16'):
            try:
                txt = raw.decode(enc)
                break
            except (UnicodeDecodeError, LookupError):
                continue
        if txt is None:
            txt = raw.decode('utf-8', 'replace')
        hits = [ln.strip()[:240] for ln in txt.splitlines()
                if any(m in ln.lower() for m in BUSY_MARKERS)]
        return hits
    return None


def run_bat(target, name, timeout=3000):
    cmd = [os.environ.get('ComSpec', 'cmd.exe'), '/c', name]
    p = subprocess.run(cmd, cwd=target, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       timeout=timeout)
    raw = p.stdout or b''
    txt = None
    for enc in ('utf-8', 'gbk'):
        try:
            txt = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if txt is None:
        txt = raw.decode('utf-8', 'replace')
    return p.returncode, txt


def count_files(d):
    n = 0
    for _dp, _dn, fn in os.walk(d):
        n += len(fn)
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--pkg', required=True)
    ap.add_argument('--target', default=r'C:\SpectroConsole')
    ap.add_argument('--report', required=True)
    ap.add_argument('--expect-version', default='1.22.0-rc1')
    ap.add_argument('--expect-git', default='6a7988a')
    ap.add_argument('--archive-parent', default=None)
    ap.add_argument('--skip-busy-check', action='store_true')
    ap.add_argument('--skip-checks', action='store_true')
    ap.add_argument('--skip-selftest', action='store_true')
    a = ap.parse_args()

    lines = []
    ok = True
    archive = None
    target = os.path.abspath(a.target)
    pkg = os.path.abspath(a.pkg)

    def log(msg):
        lines.append(msg)
        print(msg)

    log('=== 光谱软件更新报告 ===')
    log('时间：%s' % datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
    log('目标：%s' % target)
    try:
        # ---- 1 新包凭据 ----
        bi = read_text(os.path.join(pkg, 'BUILD_INFO.txt'))
        if not bi:
            raise RuntimeError('新包里没有 BUILD_INFO.txt')
        if a.expect_version not in bi:
            raise RuntimeError('新包版本不符：期望 %s' % a.expect_version)
        if a.expect_git and a.expect_git not in bi:
            raise RuntimeError('新包提交不符：期望 %s' % a.expect_git)
        log('[1] 新包凭据 OK：%s / git %s' % (a.expect_version, a.expect_git))

        # ---- 2 运行检测 ----
        if a.skip_busy_check:
            log('[2] 跳过运行检测（演练模式）')
        else:
            hits = running_spectro()
            if hits is None:
                raise RuntimeError('无法查询进程列表（wmic/PowerShell 都失败）'
                                   '——为安全起见拒绝更新')
            if hits:
                raise RuntimeError('检测到光谱程序仍在运行，请先在现场停服务/'
                                   '关界面再更新：\n  ' + '\n  '.join(hits))
            log('[2] 没有光谱进程在运行，可以更新')

        # ---- 3 旧版信息 ----
        old_bi = read_text(os.path.join(target, 'BUILD_INFO.txt'))
        old_ver = ''
        for ln in old_bi.splitlines():
            if '版本号' in ln:
                old_ver = ln.strip()
                break
        log('[3] 旧版：%s' % (old_ver or '（无旧版/全新安装）'))

        # ---- 4 旧目录改名留档 ----
        stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
        parent = a.archive_parent or os.path.dirname(target)
        if os.path.exists(target):
            archive = os.path.join(
                parent, os.path.basename(target) + '_old_' + stamp)
            os.rename(target, archive)
            log('[4] 旧目录已留档：%s' % archive)
        else:
            log('[4] 目标不存在 → 全新安装')

        # ---- 5 新包移入（同卷移动保留 ACL）----
        try:
            shutil.move(pkg, target)
        except Exception:
            if archive and not os.path.exists(target):
                os.rename(archive, target)
                log('[5] 移入失败，已把旧目录改回原路径')
            raise
        log('[5] 新包已就位：%s（%d 个文件）' % (target, count_files(target)))

        # ---- 6 恢复配置与数据 ----
        restored = []
        if archive:
            for name in CONFIG_FILES + EXTRA_FILES:
                src = os.path.join(archive, name)
                if os.path.isfile(src):
                    shutil.copy2(src, os.path.join(target, name))
                    restored.append('%s（%d B）' % (name, os.path.getsize(src)))
            for d in DATA_DIRS:
                src = os.path.join(archive, d)
                if os.path.isdir(src):
                    dst = os.path.join(target, d)
                    shutil.copytree(src, dst, dirs_exist_ok=True)
                    restored.append('%s/（%d 个文件）' % (d, count_files(src)))
        log('[6] 已从留档恢复 %d 项：' % len(restored))
        for r in restored:
            log('    - ' + r)
        if not restored:
            log('    （无旧配置/数据可恢复）')

        # ---- 7 环境体检与自检 ----
        env_rc, env_txt = (0, '')
        st_rc, st_txt = (0, '')
        if a.skip_checks:
            log('[7] 跳过 CHECK_ENV / SELFTEST（演练模式）')
        else:
            env_rc, env_txt = run_bat(target, 'CHECK_ENV.bat')
            # 只认行首的状态标记；结尾提示句 "Fix every [MISSING]/[FAIL] above"
            # 含这两个词但不是状态行，按子串计数会误报 2 个失败。
            import re as _re
            bad_items = [ln.strip() for ln in env_txt.splitlines()
                         if _re.match(r'^\s*\[(FAIL|MISSING)\]', ln)]
            n_ok = env_txt.count('[OK]')
            n_bad = len(bad_items)
            log('[7] CHECK_ENV：rc=%d，[OK]×%d，真实 [FAIL]/[MISSING] 项×%d'
                % (env_rc, n_ok, n_bad))
            for ln in bad_items:
                log('    ! ' + ln)
            if n_bad:
                ok = False
            if not a.skip_selftest:
                st_rc, st_txt = run_bat(target, 'SELFTEST.bat')
                passed = 'ALL PASSED' in st_txt
                log('[8] SELFTEST：rc=%d，ALL PASSED=%s' % (st_rc, passed))
                bad_lines = [ln.strip() for ln in st_txt.splitlines()
                             if '[FAIL]' in ln or ln.strip().startswith('✗')]
                for ln in bad_lines[:40]:
                    log('    ! ' + ln)
                tail = [ln for ln in st_txt.splitlines() if ln.strip()][-15:]
                log('    ---- SELFTEST 末尾 ----')
                for ln in tail:
                    log('    ' + ln)
                if not passed or st_rc != 0:
                    ok = False
            else:
                log('[8] 跳过 SELFTEST')

        # ---- 8 结论 ----
        new_bi = read_text(os.path.join(target, 'BUILD_INFO.txt'))
        log('[9] 装后凭据：')
        for ln in new_bi.splitlines()[:8]:
            log('    ' + ln)
        log('=== 结论：%s ===' % ('更新成功' if ok else '更新完成但有检查未通过，见上'))
        if archive:
            log('回滚方法：停服务 → 把 %s 改名移走 → 把 %s 改回 %s'
                % (target, archive, target))
    except Exception as e:
        ok = False
        log('ERROR: %r' % (e,))
        import traceback
        log(traceback.format_exc())

    try:
        with open(a.report, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
    except OSError as e:
        print('报告写入失败：%r' % (e,))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
