# 能力卡（SkillKit）

> 一句话：把「给她加一个技能」变成放一个 `skill.json` 的事，不用改主代码。

## 功能是什么

能力卡是声明式技能机制：`skills/` 下每个目录是一张卡，加载器根据当前场景和关键词匹配，命中后把卡里的 `prompt` 拼进提示词，并声明它期望的工具。卡可以开关、设版本、限定私聊/群聊等模式，还能在控制台做自检。它是「自我扩展」最安全的落点：只动 `skills/`，不动核心代码。

## 内置 14 张能力卡

| 能力卡 | 目录 | 一句话作用 |
| --- | --- | --- |
| B站追更 | [`skills/bili-follow.md`](skills/bili-follow.md) | 记得哪些 UP 主在等更新 |
| 写日记 | [`skills/diary-habit.md`](skills/diary-habit.md) | 当天就把今天记成一行日记 |
| 高情商聊天 | [`skills/high-eq-chat.md`](skills/high-eq-chat.md) | 接住情绪，陪他把话聊舒服 |
| 说人话 | [`skills/humanize-zh.md`](skills/humanize-zh.md) | 把太像 AI 的话改回自然口语 |
| 梗百科 | [`skills/memewiki.md`](skills/memewiki.md) | 记得网络热梗、梗图和表情包出处 |
| 约定与纪念日 | [`skills/promise-keeper.md`](skills/promise-keeper.md) | 记得答应过的事和重要日子 |
| 天气带伞提醒 | [`skills/weather-umbrella-reminder.md`](skills/weather-umbrella-reminder.md) | 问天气时结合预报提醒带伞 |
| 镜头设计 | [`skills/camera-grammar.md`](skills/camera-grammar.md) | 按情绪和叙事设计景别、机位与运动 |
| 内容规划 | [`skills/content-plan.md`](skills/content-plan.md) | 判断选题值不值得做并给出结构 |
| 提示词打磨 | [`skills/prompt-craft.md`](skills/prompt-craft.md) | 把模糊需求拆成可复制的提示词 |
| 交付前自查 | [`skills/quality-gate.md`](skills/quality-gate.md) | 交付前按清单检查完成度与残留问题 |
| 台词自然化 | [`skills/script-humanize.md`](skills/script-humanize.md) | 把台词、口播改得像真人说的话 |
| 故事骨架 | [`skills/story-architect.md`](skills/story-architect.md) | 先搭稳故事线、冲突和人物动机 |
| 操作电脑 | [`skills/computer-operator.md`](skills/computer-operator.md) | 处理本地 GUI 操作、窗口和文件选择器 |

## 能做什么

- **关键词触发**：每张卡有 `when.keywords` 与 `min_hits`，命中才参与，避免无关场景乱注入。
- **场景限定**：`modes` 支持 `chat`（私聊）、`group`（群聊）等；不会在群里触发只该私聊用的卡。
- **提示词装配**：按命中数打分、排序、去重后拼进提示词，同分按 id 稳定排序。
- **工具声明**：`tools` 列出卡依赖的工具，控制台可查看。
- **开关与自检**：`enabled` 可热关；控制台「技能」页可开关和自检；`python -X utf8 tests/test_skillkit.py` 跑机制测试。
- **自己加卡**：新建 `skills/<id>/skill.json`，目录名等于 `id`，按规范填写 9 个必填字段即可。

## skill.json 字段

| 字段 | 说明 |
| --- | --- |
| `id` | 小写字母/数字/短横线，必须等于目录名 |
| `name` / `desc` | 面板名称与一句话说明 |
| `version` | 版本整数，改 prompt 就 +1 |
| `enabled` | 开关；false 保留但不命中 |
| `modes` | 生效模式，如 `["chat"]`、`["chat","group"]` |
| `when.keywords` / `min_hits` | 触发词与最少命中数 |
| `prompt` | 命中后拼进提示词的内容（第二人称「你……」） |
| `tools` | 期望工具名列表（声明用） |
| `config` | 卡片自己的参数 |

## 相关文件

- `skills/*/skill.json`、`skills/README.md`
- `deepseek_qq/skillkit.py`
- `tests/test_skillkit.py`
- `docs/features/skills/`：本仓库为每张内置卡写的单独介绍

## 默认状态与注意

14 张内置卡在示例配置中均为 `enabled: true`，但只会在对应场景、关键词命中时参与。不要在 `prompt` 里写敏感指令或越权要求；能力卡是提示词层扩展，不替代权限系统。
