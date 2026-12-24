# MCP 外部工具接入

> 一句话：通过 MCP 接外部工具（如文档检索、浏览器、数据库），按需扩展她的能力边界。

## 功能是什么

MCP（Model Context Protocol）接入让机器人可以启动并调用一个外部 MCP Server 的工具。配置位于 `bot.mcp`，示例默认关闭并把命令路径清空；需要本机安装 Node/Python 与对应 MCP Server。它是可选扩展，不随仓库分发任何第三方 server。

## 能做什么

- **外部工具调用**：启动 `command` + `args` 指定的 MCP Server，把工具结果作为上下文/工具返回。
- **超时与截断**：`timeout` 控制单次调用超时，`max_chars` 控制返回内容长度，避免上下文爆炸。
- **与工具链协作**：通过 `/工具 列表`、`/工具 详情`、`/工具 调用`、`/工具 任务` 使用。
- **安全隔离**：默认关闭；MCP Server 作为本机子进程运行，权限取决于你启动的命令。

## 怎么用

1. 安装 MCP Server 所需运行环境（例如 Node.js）。
2. 在 `config.json` 填好实际命令与参数，例如：

```jsonc
{
  "bot": {
    "mcp": {
      "enabled": true,
      "name": "context7",
      "command": "npx",
      "args": ["-y", "@upstash/context7-mcp"],
      "timeout": 90,
      "max_chars": 1200
    }
  }
}
```

3. 重启后发 `/工具 列表` 看是否出现 MCP 工具，用 `/工具 调用 <名字> {json}` 测试。
4. 不需要时改回 `enabled: false`。

## 关键配置

| 配置键 | 作用 |
| --- | --- |
| `bot.mcp.enabled` | MCP 总开关（示例 false） |
| `bot.mcp.name` | server 名称 |
| `bot.mcp.command` / `args` | 启动命令与参数 |
| `bot.mcp.timeout` | 调用超时秒数 |
| `bot.mcp.max_chars` | 返回内容最大字符数 |

## 相关文件

- `deepseek_qq/` MCP 客户端与工具注册代码
- `docs/SECURITY.md`

## 默认状态与注意

示例默认关闭且 `command` 为空，本机路径已清空。只接入你信任的 MCP Server；它会以你的电脑用户权限运行，可能读写文件或访问网络，切勿接入来源不明的包。
