# 离线预览与启动体检

> 一句话：没有 API Key、不想连 QQ，也能先打开控制台看界面；启动前一条命令做完全身检查。

## 功能是什么

离线预览与体检是上手/排错的两个入口：`run.py --mock-llm --no-scheduler` 用本地 mock 模型启动服务，不消耗 token、不连接 QQ；`run.py --check` 检查 `.env`、`config.json`、DeepSeek 上游、OneBot 连通性。另有 `--send`、`--moment` 两个手动测试入口和全量测试脚本。

## 能做什么

- **启动体检**：`python run.py --check` 检查配置/DeepSeek/OneBot，缺什么报什么。
- **离线 mock**：`python run.py --mock-llm --no-scheduler`（可加 `--port 8765`）启动本地控制台，不连真实 QQ、不调真实模型。
- **手动测试**：`python run.py --send "在吗"` 让机器人给主人发一条测试 QQ 消息；`python run.py --moment` 发一条测试空间动态。
- **全量回归**：`python tools/run_all_tests.py` 跑 247 项测试，使用临时目录，不连真实 QQ/DeepSeek。
- **编译自检**：`python -m compileall -q deepseek_qq tests tools`。

## 怎么用

首次上手推荐顺序：

1. 复制配置：`cp .env.example .env`、`cp config.example.json config.json`（`persona.json` 已自带默认人格）。
2. 先体检：`python run.py --check`。
3. 不填 Key 先看界面：`python run.py --mock-llm --no-scheduler`，打开 `http://127.0.0.1:8765/`。
4. 配好真实参数后再 `python run.py` 正式启动；用 `--send` 测通 QQ 收发。

## 相关文件

- `run.py`、`deepseek_qq/server.py`、`deepseek_qq/config.py`
- `tools/run_all_tests.py`、`.github/workflows/tests.yml`

## 默认状态与注意

mock 模式只用于预览/调试，不会产生真实聊天记忆；正式运行必须去掉 `--mock-llm` 与 `--no-scheduler`。`--send` 会真的用机器人账号发 QQ 消息，测试前确认发给的是自己的号。
