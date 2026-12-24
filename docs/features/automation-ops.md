# 后台自动化与运维

> 一句话：主动消息、记忆整理、日记、反思、健康监控、磁盘保护、Token 预算和自适应参数，全部在后台按表运行。

## 功能是什么

后台自动化由 `scheduler` 调度的一组 tick 组成：记忆整理、群记忆、日记、反思、主动消息、空间动态、健康检查、临时清理、Token 守护等。运维模块负责让机器人「长时间跑不崩、出事能告诉你、磁盘不爆、Token 不烧穿」。

## 能做什么

- **调度器**：`bot.scheduler.workers`、慢任务比例；统一管理周期任务，控制台「调度」页可看。
- **健康监控 `health_watch`**：检测余额/Key 失效、链路连续失败、磁盘空间不足、状态存不上，同类问题按 `repeat_hours` 去重后通知主人。
- **磁盘与临时文件**：`disk_guard` 保护最低磁盘空间；`tmp_cleanup` 定期清理过期临时文件（按天数/最大文件数）。
- **Token 预算与守护**：`token_budget` 设每日总量、最大提示词长度、软告警；`token_guard` 限制窗口内 token、调用次数与同目的频率，触发冷却。
- **自适应配置 `adaptive`**：`"auto"` 值在运行时由 `adaptive.py` 计算；`overrides` 可把某项固定（如每天动态 3 条）。
- **安全错误兜底 `safe_errors`**：统一错误分级，不把堆栈/密钥直接吐给用户。
- **子系统体检**：`/体检`、`/系统状态` 或控制台「体检」页查看所有子系统状态。
- **成本告警**：`cost_alert` 在费用异常时提示主人。

## 怎么用

默认自动运行。需要调整时改 `config.json`：

```jsonc
{
  "bot": {
    "health_watch": {"enabled": true, "stale_minutes": 30, "disk_min_gb": 2.0},
    "token_budget": {"daily_total": 0, "daily_soft_alert": 3000000},
    "token_guard": {"enabled": false},
    "tmp_cleanup": {"enabled": true},
    "adaptive": {"enabled": true, "mode": "live"}
  }
}
```

1. 用 `python run.py --check` 先体检配置/模型/OneBot。
2. 启动后看控制台「体检 / 调度 / 错误」页。
3. 生产环境建议开启 `token_guard`，把 `daily_total` 设为预算上限。

## 相关文件

- `deepseek_qq/scheduler.py`、`ticks/`、`ticks_table.py`
- `deepseek_qq/health_watch.py`、`disk_guard.py`、`tmp_clean.py`、`adaptive.py`、`subsystems.py`
- `tools/run_all_tests.py`

## 默认状态与注意

示例默认开启健康监控、自适应、临时清理等；`token_guard.enabled` 示例为 `false`，建议按自己的 API 预算打开。不要随意把 `--no-scheduler` 用在正式机器人上，否则主动消息/日记/记忆整理都不会跑。
