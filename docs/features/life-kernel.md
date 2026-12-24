# 自主性内核（Life Kernel v5+）

> 一句话：让她不只是「收到消息才回复」，而是有挂念、有反思、有「接下来想做什么」。

## 功能是什么

自主性内核是 v5+ 的行为骨架：把每轮消息、工具结果、主动动作和反思记录成事件流，把当下最重要的感知/情绪/目标压进全局工作区，再通过意图板、反思和身份章节形成持续的内在状态。它决定「她为什么此刻想开口」，也是主动消息和后台任务的上游。

## 能做什么

- **事件流**：消息、工具结果、主动动作、反思都会写入事件，方便回放与上下文恢复。
- **全局工作区**：把当前重要的人、事、情绪、目标压成少量槽位，喂给提示词，避免上下文越长越乱。
- **意图板（挂念）**：记录「挂念 / 接下来想做的事」，支持去重合并、状态流转（`proposed → active → waiting → done/dropped/expired`）、冷却和按人隔离。
- **结构化反思**：把经历沉淀成信念、教训、未决问题；`/concerns`、`/挂念` 可查看她在意但还没解决的事。
- **身份章节**：稳定身份 + 关系偏好 + 长期目标，减少聊久了的人格漂移。
- **行动额度**：`autonomy_v5` 限制每小时/每日自主行动次数；`life_kernel.permissions` 精确控制能不能搜索、学习、发消息、写动态、改代码、操作电脑等。

## 怎么用

默认开启并自动工作，不需要手动触发。可观测入口：

- 控制台「概览 / 状态 / 调度」页查看意图板、事件和反思。
- 私聊 `/concerns` 或 `/挂念` 看她当前挂念的事。
- 想调低主动程度：降低 `bot.autonomy_v5.max_actions_per_day`，或关闭 `bot.life_kernel.capability_prompt` / `context_inject`。

```jsonc
{
  "bot": {
    "life_kernel": {"enabled": true, "context_inject": true, "agency_takeover": true},
    "autonomy_v5": {"enabled": true, "max_actions_per_hour": 6, "max_actions_per_day": 40}
  }
}
```

## 关键配置

| 配置键 | 作用 |
| --- | --- |
| `bot.life_kernel.enabled` | 总开关 |
| `bot.life_kernel.agency_takeover` | 让意图板接管旧的自主动作接口 |
| `bot.life_kernel.permissions` | 搜索、学习、消息、空间、自我改造、电脑等权限位 |
| `bot.autonomy_v5` | 上下文注入、群聊旁听、能力提示、行动额度 |
| `bot.mind` | 念头/主动思考间隔与每日上限 |

## 相关文件

- `deepseek_qq/life_kernel.py`、`life_agency.py`、`life_workspace.py`、`life_events.py`、`life_reflect.py`、`life_identity.py`、`self_agency.py`
- `deepseek_qq/mind_parts/`

## 默认状态与注意

默认开启 `life_kernel` 与 `autonomy_v5`，但高风险权限（自我改造、对外群社交、电脑动作等）在示例配置里是关闭的。意图板是「挂念」，不等于无限打扰；真正的发送仍受主动消息的安静时段和每日上限约束。
