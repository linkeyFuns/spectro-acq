# -*- coding: utf-8 -*-
"""本机命令通道的协议常量（唯一来源）。

★ 为什么单独成模块：`127.0.0.1:47653` 原先在 daemon / sp_client / sp_daemon_stop /
  GUI / scan_guard / aux1_test 里各写一份；改端口或加协议字段要逐个找。

★ PROTO 是**事件字段契约**的版本号：
  · 只增字段、不改语义 ⇒ 不升版本（老客户端忽略新字段即可）；
  · 删除 / 改名 / 语义变化 ⇒ +1。
  客户端发现 daemon 的 proto 与自己的不同，只告警、不拒绝连接 ——
  现场先能连上比严格匹配更重要。

★ 依赖：零（纯常量）。
"""
HOST: str = '127.0.0.1'
PORT: int = 47653
PROTO: int = 1

# 任务状态契约（★ 2026-12-15 B 阶段）：
#   requested（客户端已提交）→ accepted（后端受理入队）→ running（正在执行）
#       ↕ paused（暂停中，恢复回到 running）
#   终态：completed（正常结束）/ failed（异常或业务未达标）/
#         aborted（中止：已采数据保留）/ terminated（终止：本次数据作废）/
#         rejected（请求未受理：queue_full 队满 / duplicate 重复合并）
# 事件：{'t': 'task_state', 'state': ..., 'task_id': .., 'cmd': .., 'req_id': ..}
#   task_id 在受理时分配，与 cmd_end.rid 同一个号。
TASK_STATES = ('requested', 'accepted', 'running', 'paused',
               'completed', 'failed', 'aborted', 'terminated', 'rejected')
