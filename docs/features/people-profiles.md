# 人物档案与社交图谱

> 一句话：她会记住群友/好友是谁、和你什么关系、最近在忙什么，下一次聊天不装陌生人。

## 功能是什么

人物档案与社交图谱把聊天中的身份线索沉淀成「人」的档案：昵称、称呼、关系、偏好、近期状态、共同经历和群内角色。它既服务于私聊里的关系感，也服务于群聊里的接梗、称呼和边界判断。默认只记录公开聊天中出现的信息，不读取通讯录或外部隐私数据。

## 能做什么

- **自动学习**：从私聊/群聊中逐步提炼人物画像、关系、偏好、近期事件（`bot.people_learning`、`bot.social`）。
- **按人隔离**：档案保存在 `data/memory_people/<QQ>/`，群档案在 `data/memory_groups/<群号>/`。
- **关系判断**：结合亲密度、互动频率、保护级别影响称呼、语气、主动消息与记忆召回。
- **关心提醒**：`bot.people_care` 可配置多日未出现后的关心；默认关闭对外主动，开启前先确认隐私边界。
- **主人档案**：`bot.owner_profiles` 给每位主人单独设置名字、称呼、关系、权重与是否保护记忆。
- **查看入口**：控制台「记忆 / 档案」页、`/profile`、群聊里的群档案。

## 怎么用

一般无需手动维护。需要调整时：

1. 在 `config.json` 设置 `bot.owners` 与 `bot.owner_profiles`，让系统知道谁是谁。
2. 控制台查看/修正人物档案，或私聊 `/profile`。
3. 不想自动学习群友档案时，把 `bot.people_learning` 设为 `false`；不想主动关心时保持 `bot.people_care.enabled` 为 `false`。

```jsonc
{
  "bot": {
    "people_learning": true,
    "people_care": {"enabled": false, "absent_days": "auto"},
    "owner_profiles": {
      "100010001": {"name": "阿明", "call": "爸爸", "relation": "主人", "protect": true}
    }
  }
}
```

## 关键配置

| 配置键 | 作用 |
| --- | --- |
| `bot.people_learning` | 是否从聊天自动学习人物档案 |
| `bot.people_learn_per_day` | 每日学习次数上限 |
| `bot.people_care` | 多日未出现关心（默认注意对外边界） |
| `bot.owner_profiles` | 多主人称呼/关系/保护设置 |
| `bot.social` | 社交观察、提取与人物记忆预算 |

## 相关文件

- `deepseek_qq/people.py`、`social_graph.py`、`social_read.py`
- `deepseek_qq/memory_parts/`
- 数据：`data/memory_people/`、`data/memory_groups/`

## 默认状态与注意

人物档案属于运行时隐私数据，不会上传 GitHub。对外群聊发言默认经过隐私打码；开启 `people_care` 前请确认不会主动打扰陌生人。
