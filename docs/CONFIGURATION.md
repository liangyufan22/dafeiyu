# 配置说明

配置分两层：

1. **`.env`**：密钥、账号等敏感信息（优先级更高，环境变量 > config.json）。
2. **`config.json`**：行为配置。可从 `config.example.json` 复制后修改。

仓库自带默认 `persona.json`（大肥鱼人格）；需要重置时可从 `persona.example.json` 复制。

## 环境变量

| 变量 | 对应配置 | 说明 |
| --- | --- | --- |
| `DEEPSEEK_API_KEY` | `deepseek.api_key` | DeepSeek / 兼容上游的 API Key |
| `DEEPSEEK_BASE_URL` | `deepseek.base_url` | 上游地址，默认 `https://api.deepseek.com` |
| `DEEPSEEK_MODEL` | `deepseek.model` | 模型名 |
| `QQBOT_API_BASE` | `onebot.api_base` | NapCat HTTP 地址，默认 `http://127.0.0.1:3000` |
| `QQBOT_ACCESS_TOKEN` | `onebot.access_token` | OneBot HTTP Token |
| `QQBOT_WEBHOOK_SECRET` | `onebot.webhook_secret` | OneBot 上报校验 Secret |
| `QQBOT_SELF_ID` | `onebot.self_id` | 机器人自己的 QQ 号 |
| `QQBOT_OWNER_QQ` | `bot.owner_qq` | 主主人 QQ |
| `QQBOT_OWNER_NAME` | `bot.owner_name` | 主人名字/称呼来源 |
| `QQBOT_HOST` / `QQBOT_PORT` | `bot.host` / `bot.port` | 控制台监听地址，默认 `127.0.0.1:8765` |
| `QQBOT_DASHBOARD_TOKEN` | `bot.dashboard_token` | 控制台访问口令（建议必填） |
| `QQBOT_WEATHER_LAT` / `QQBOT_WEATHER_LON` | — | 天气快照坐标（可选） |

## 常用配置项

### DeepSeek

```jsonc
{
  "deepseek": {
    "api_key": "",                     // 建议放 .env
    "base_url": "https://api.deepseek.com",
    "model": "deepseek-chat",
    "fallback_models": [],             // 失败时按顺序降级
    "temperature": 1.05,
    "max_tokens": 500,
    "timeout": 90
  }
}
```

### 主人与多主人

```jsonc
{
  "bot": {
    "owner_qq": 100010001,
    "owner_name": "主人",
    "owners": [100010001, 100020002],
    "owner_profiles": {
      "100010001": {"name": "阿明", "call": "爸爸", "relation": "主人", "weight": 1.0, "protect": true, "pronoun": "他"},
      "100020002": {"name": "小夏", "call": "姐姐", "relation": "第二个主人，权限和主号一样", "weight": 0.6, "protect": false, "pronoun": "她"}
    }
  }
}
```

- `owner_qq` 是主号（主动消息、主记忆库默认指TA）；`owners` 列出所有主人；`owner_profiles` 可逐人覆盖名字/称呼/权重/是否保护记忆。
- 只留一个主人时，把 `owners` 改成只含一个 QQ 即可。

### 主动消息与 QQ 动态

```jsonc
{
  "bot": {
    "proactive": {
      "enabled": true,
      "to": "primary",          // primary=只找主号；all=所有主人（仍不会找外人）
      "per_owner": true,
      "max_per_day": 10
    },
    "proactive_all_owners": false,
    "moments": {
      "enabled": true,
      "daily_at": "21:30",
      "max_per_day": "auto"     // 可用 bot.adaptive.overrides 固定，如 3 条/天
    },
    "friend_daily": {"enabled": false},
    "friend_initiative": {"enabled": false},
    "group_social": {"enabled": false},
    "group_turn": {"enabled": false},
    "other_chat": {"followup_enabled": false},
    "people_care": {"enabled": false}
  }
}
```

> 如果只想让机器人被动回复、不主动找任何人，把 `proactive.enabled`、`moments.enabled` 设为 `false`，并保持上述社交主动开关为 `false`。

### 隐私与打码

```jsonc
{
  "bot": {
    "privacy": {
      "enabled": true,
      "terms": ["你的真实姓名", "你的昵称", "100010001"],
      "secret_action": "refuse",
      "owner_action": "deflect"
    }
  }
}
```

`terms` 里的词在对外发言时会被替换/拦截；手机号、邮箱、身份证号由规则兜底。

### 自我改造（高风险，建议默认关闭）

```jsonc
{
  "bot": {
    "self_edit": {"enabled": false, "auto_apply": false},
    "self_dev": {
      "enabled": false,
      "allow_code": false,
      "allow_persona": false,
      "unrestricted": false,
      "auto_restart": false,
      "max_steps": 20,
      "budget_seconds": 300,
      "keep_backups": 40
    }
  }
}
```

只有在你理解风险并做好备份/版本控制时才开启；开启后她可以读写项目代码、跑测试并请求重启。

### 电脑能力分层

```jsonc
{
  "bot": {
    "pc": {
      "enabled": true,
      "allow_l1": true,        // L1：只读/低风险
      "allow_l2": false,       // L2：写文件等
      "allow_l3": false,       // L3：桌面操作
      "allow_l4": false,       // L4：命令/系统写（完全托管）
      "require_owner_auth": true
    }
  }
}
```

### 自适应配置

部分配置值可以写 `"auto"`，运行时由 `deepseek_qq/adaptive.py` 根据状态投影成具体数值；
`bot.adaptive.overrides` 可以把某个键固定成指定值，例如：

```jsonc
{"bot": {"adaptive": {"overrides": {"bot.moments.max_per_day": 3}}}}
```

## 人格文件

`persona.json` 控制角色设定：`identity`、`traits`、`speech`、`values`、`boundaries`、`backstory`、`interests`、`location`、`hometown`、`life`、`education` 等。
`persona.example.json` 是默认大肥鱼人格的同内容模板（身份/学校/城市/家庭均为虚构占位），按需修改。

## 测试与自检

```bash
python run.py --check          # 配置 / DeepSeek / OneBot 体检
python tools/run_all_tests.py  # 全量回归
```