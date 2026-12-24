# 人格系统

> 一句话：用一张 34 字段的人格卡，决定「大肥鱼」是谁、怎么说话、在意什么。

## 功能是什么

人格系统是机器人的身份底座。它不只是一段 system prompt，而是一份结构化人格文件 `persona.json`：包含身份、性格、说话风格、口头禅、禁语、价值观、底线、背景故事、与主人的关系、称呼、默认心情、喜好和记忆碎片等。每次回复前，人格会被装配进提示词；控制台、命令和人格稳定机制共用同一份人格数据。

## 能做什么

- **34 字段人格卡**：`name`、`real_name`、`identity`、`age`、`gender`、`birthday`、`traits`、`speech`、`values`、`boundaries`、`backstory`、`relationship`、`attitude`、`nickname_for_user`、`mood`、`hometown`、`location`、`family`、`people`、`school`、`education`、`life`、`quirks`、`reading`、`hobbies`、`interests`、`hobby_details`、`love_details`、`memory_fragments`、`whale_identity`、`ai_identity` 等。
- **默认开箱即用**：仓库自带原创「大肥鱼」人格 `persona.json`，无需配置即可启动；`persona.example.json` 是同内容模板，用于重置或对比。
- **可视化编辑**：本地控制台「人格」页可以查看和修改字段；也可以直接编辑 `persona.json` 后重启。
- **查看人格**：在 QQ 里发送 `/whoami` 可看当前人格/自我介绍。
- **风格与底线**：`speech` 控制口头禅、禁语、示例句与说话节奏 `rhythm`；`boundaries` 写清绝不做什么；`relationship` / `attitude` 决定她对不同人的距离感。
- **稳定不漂移**：配合自主性内核的身份章节、关系偏好和说话护栏，聊久了也不会变成另一只鱼。

## 怎么用

1. **最简单**：启动后打开 `http://127.0.0.1:8765/`，进入「人格」页修改并保存。
2. **改文件**：编辑 `persona.json` 中少数几个字段即可，例如 `identity`、`speech.style`、`speech.rhythm`、`nickname_for_user`。
3. **重置回默认**：`cp persona.example.json persona.json`（Windows：`Copy-Item persona.example.json persona.json`），然后重启。
4. **确认生效**：私聊发送 `/whoami`，或在控制台「试聊」里看回复风格。

## 关键配置

| 配置键 | 作用 |
| --- | --- |
| `bot.persona_file` | 人格文件路径，默认 `persona.json` |
| `bot.owner_name` | 主人默认称呼来源 |
| `bot.owner_profiles` | 多主人分别设置名字、称呼、关系、权重、是否保护记忆 |

## 相关文件

- `persona.json`：默认大肥鱼人格，开箱即用
- `persona.example.json`：默认人格模板/重置备份
- `deepseek_qq/persona.py`、`attitudes.py`、`behavior.py`、`language.py`、`voice_guard.py`
- `web/index.html`：控制台人格面板

## 默认状态与注意

默认启用，无需要额外开关。示例中的学校、城市、家庭等信息都是虚构占位，改成自己的设定后请勿把私人信息提交到公开仓库。
