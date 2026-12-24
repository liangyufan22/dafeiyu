# 本地文件与 Office 文档

> 一句话：能读你给的文件，也能处理 Word、Excel、PPT、PDF 这些日常办公文档。

## 功能是什么

文件与 Office 模块让机器人在授权范围内读取本地文本文件，并处理常见 Office/PDF 文档：提取内容、总结、改写、做表格或生成文档。核心只依赖标准库，完整格式支持需安装 `requirements.txt` 里的可选依赖。所有文件读取都受路径/权限/字数上限约束。

## 能做什么

- **读本地文件**：`bot.files.read`（默认开启）与 `max_chars: 4000` 限制读取长度；支持常见文本/代码/日志文件。
- **Office 文档**：Word、Excel、PPT、PDF 的读取、总结与生成；`bot.office.enabled` 默认开启。
- **作用域控制**：`bot.office.group_scope = "owner"` 表示群里只有主人能用；`daily_limit: 20` 限制每天处理次数。
- **文件整理（可选）**：开启电脑操作 L2 后可做文件写入/整理计划；默认只读 L1。
- **产出物保存**：生成的文档保存在本地工作目录/`data/`，不会上传到公开仓库。
- **相关能力卡**：`quality-gate`（交付前自查）、`content-plan`（内容规划）等可配合文档写作。

## 怎么用

1. 安装可选依赖：`pip install -r requirements.txt`。
2. 把文件发给机器人，或告诉它文件路径（需开启对应文件读取权限）。
3. 说清要做什么，例如「总结这个 PDF」「把这份 Excel 按月份汇总」「把这段改成 Word 文档」。
4. 不需要时关闭：`bot.files.read = false` 或 `bot.office.enabled = false`。

```jsonc
{
  "bot": {
    "files": {"read": true, "max_chars": 4000},
    "office": {"enabled": true, "group_scope": "owner", "daily_limit": 20}
  }
}
```

## 关键配置

| 配置键 | 作用 |
| --- | --- |
| `bot.files.read` | 是否允许读取本地文件 |
| `bot.files.max_chars` | 单次读取最大字符数 |
| `bot.office.enabled` | Office/PDF 处理开关 |
| `bot.office.group_scope` | 群聊中谁可以用（默认 `owner`） |
| `bot.office.daily_limit` | 每日处理次数上限 |

## 相关文件

- `deepseek_qq/office*.py`、`tools/` 下文档处理脚本
- `requirements.txt`（openpyxl、python-docx、python-pptx、pypdf 等可选依赖）

## 默认状态与注意

默认允许读文件且开启 Office，但只开 L1 只读权限，不能改系统文件。不要把包含密钥、身份证、银行卡的文件发给不可信的上游模型；敏感文档建议本地处理并关闭云端 API。
