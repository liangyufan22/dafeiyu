# 多主人与权限

> 一句话：可以同时认好几位主人，各自有称呼、记忆和亲密度，但主动消息不会乱发给外人。

## 功能是什么

多主人系统让一只机器人服务多个明确授权的主人：主号 `owner_qq` 是默认主主人，`owners` 列出全部主人，`owner_profiles` 为每位主人单独配置名字、称呼、关系、权重、是否保护记忆与代词。每位主人拥有独立的记忆空间与主动消息额度。

## 能做什么

- **主人名单**：`bot.owner_qq` 主号 + `bot.owners` 数组；支持至少两个示例主人。
- **独立称呼与关系**：`owner_profiles` 可覆盖 `name`、`call`（她怎么叫你）、`relation`、`weight`（关系权重）、`protect`（记忆是否保护）、`pronoun`。
- **独立记忆**：其他主人记忆在 `data/memory_owners/<QQ>/`，互不串库。
- **主动消息策略**：`proactive.to` 默认 `primary`（只找主号）；设为 `all` 时每位主人单独生成、各自带自己的记忆，不会群发同一句；`per_owner: true` 按主人分别计数。
- **权限边界**：管理命令默认只认主人；`require_owner_auth` 控制电脑等高危操作是否必须主人确认。
- **称呼注入**：回复与提示词会自动带对应主人的称呼与关系。

## 怎么用

编辑 `config.json`：

```jsonc
{
  "bot": {
    "owner_qq": 100010001,
    "owner_name": "阿明",
    "owners": [100010001, 100020002],
    "owner_profiles": {
      "100010001": {"name": "阿明", "call": "爸爸", "relation": "主人", "weight": 1.0, "protect": true, "pronoun": "他"},
      "100020002": {"name": "小夏", "call": "姐姐", "relation": "第二个主人", "weight": 0.6, "protect": false, "pronoun": "她"}
    },
    "proactive": {"enabled": true, "to": "primary", "per_owner": true}
  }
}
```

上面的 QQ 号是占位示例，请换成真实 QQ 并只填写你信任的人。只留一个主人时，把 `owners` 改成只含主号即可。

## 相关文件

- `deepseek_qq/config.py`、`brain.py`、`memory*.py`、`mind_parts/proactive.py`
- `data/memory/`、`data/memory_owners/`

## 默认状态与注意

示例只有主号会收到主动消息；想让所有主人都收到，把 `proactive.to` 改成 `"all"`（仍只会发给 `owners` 内的人，不会找外人）。不要把陌生人加进 `owners`；第二个主人的权限与主号相同，请谨慎授权。
