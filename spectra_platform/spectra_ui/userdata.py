# -*- coding: utf-8 -*-
"""用户数据目录与启动日志。

**为什么需要这一层**：桌面版是用 `pythonw.exe` 起的，它没有控制台。
在那种进程里 `sys.stdout` 是 `None`：

    print('x')            -> 静默通过，什么都不输出，也不报错
    sys.stdout.flush()    -> AttributeError: 'NoneType' object has no attribute 'flush'

后者会让程序在开窗之前就死掉，而用户看到的是"双击没反应"——任务管理器里
也看不到进程（已经退了）。所以凡是"要告诉用户的话"，都必须走 `_say()`
（在 `__main__.py` 里），而它兜底写到这里的日志文件。

目录按 Windows 惯例放 `%LOCALAPPDATA%\\SpectraPlatform`，**不写程序目录**：
装到 `Program Files` 之后那里没有写权限，而报错会是一句 PermissionError。
绿色包解压到用户目录时两者都能写，但不要依赖这一点。
"""
import os
import time

APP_NAME = 'SpectraPlatform'
LOG_NAME = 'launch.log'
LOG_MAX = 256 * 1024          # 超过就轮转为 .1，只留一份


def app_dir():
    """返回用户数据目录（不存在则创建）。"""
    base = os.environ.get('LOCALAPPDATA') or os.environ.get('APPDATA')
    if not base:
        base = os.path.join(os.path.expanduser('~'), '.local', 'share')
    path = os.path.join(base, APP_NAME)
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        pass
    return path


def log_path():
    return os.path.join(app_dir(), LOG_NAME)


def _rotate(path):
    try:
        if os.path.getsize(path) <= LOG_MAX:
            return
        old = path + '.1'
        if os.path.exists(old):
            os.remove(old)
        os.replace(path, old)
    except OSError:
        pass


def write_log(text):
    """追加一行到启动日志。**永不抛异常**——日志本身不该成为故障源。"""
    path = log_path()
    try:
        _rotate(path)
        with open(path, 'a', encoding='utf-8', newline='\n') as f:
            f.write('%s %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), text))
    except OSError:
        pass


def tail_log(lines=200):
    """读最后若干行（关于面板里展示用）。读不到就返回空列表。"""
    try:
        with open(log_path(), 'r', encoding='utf-8', errors='replace') as f:
            data = f.readlines()
    except OSError:
        return []
    return [ln.rstrip('\n') for ln in data[-lines:]]
