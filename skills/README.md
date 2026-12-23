# 能力卡（Skill）

一个能力 = 一个目录里有 `skill.json`。她现在是 91 个硬编码模块，想给她加"记得哪些 UP 主在等更新"
就得动主代码；能力卡把这件事变成**新建目录 → 跑自检 → 挂载/卸载**，她的自我改造终于能只碰 `skills/`。

代码在 `deepseek_qq/skillkit.py`，测试在 `tests/test_skillkit.py`。

## 目录长这样

```
skills/
├── README.md              ← 这份规范
├── bili-follow/
│   └── skill.json         ← 追更
├── promise-keeper/
│   └── skill.json         ← 约定与纪念日
└── diary-habit/
    └── skill.json         ← 写日记
```

- 目录名 = 卡 id（`selftest` 会检查两者一致）；
- 以 `_` 或 `.` 开头的目录会被跳过（放草稿/模板用）；
- 一个目录只读 `skill.json`，别的东西（素材、示例）放同目录随你，但加载器不解析。

## skill.json 字段（全部 9 个必填）

```json
{
  "id": "bili-follow",
  "name": "B站追更",
  "desc": "她记得哪些 UP 主在等更新",
  "version": 1,
  "enabled": true,
  "modes": ["chat", "group"],
  "when": {"keywords": ["追更", "更新了", "UP主", "B站"], "min_hits": 1},
  "prompt": "【追更】……（会被拼进她的提示词）",
  "tools": ["bili_notes"],
  "config": {}
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | str | 只允许 `[a-z0-9-]`，小写单词用短横线连，1~48 字，首尾不能是短横线；**必须等于目录名** |
| `name` | str | 面板上显示的名字，2~12 字最好 |
| `desc` | str | 一句话：这张卡让她"记得/会做"什么 |
| `version` | int ≥ 1 | 卡片版本，改 prompt 就 +1（面板可查） |
| `enabled` | bool | 开关。`false` = 留着但永不命中（卸载不改文件） |
| `modes` | list[str] | 哪些场景参与：`chat`（私聊）/ `group`（群聊）/ `proxy`、`guest`（代聊）/ `proactive`（她主动找你）/ `reflect`（整理记忆）；`private` 和 `proactive` 会归到 `chat` |
| `when.keywords` | list[str] | 触发词，至少 1 个；大小写、空格都不敏感（`UP 主` 也命中 `UP主`） |
| `when.min_hits` | int ≥ 1 | 要命中几个关键词才算触发；1 = 任一命中 |
| `prompt` | str | 拼进她提示词的那段，**第二人称「你……」**，40~300 字最稳（装配时超预算会截断） |
| `tools` | list[str] | 这张卡指望哪些工具/能力在背后（`bili_notes`、`memory_hub`、`journal`…），纯声明，面板会显示 |
| `config` | object | 这张卡自己的参数（阈值、频率…），形状由卡自己定 |

`when.keywords` / `when.min_hits` 必须写在 `when` 里（老格式在顶层写 `keywords` 也能读，`create()` 会写回新格式）。

## 匹配规则（`SkillKit.match`）

只有**同时**满足下面所有的卡才参与：

1. `enabled` 为 true；
2. `modes` 里有当前 mode（`private`/`proactive` 会归到 `chat`，`group` 完全独立）；
3. 关键词命中数 ≥ `when.min_hits`（**关键词是入场券**，没命中就是没命中，`assemble` 返回 `""`）。

过了闸之后打分排序：

- 每命中一个关键词 **+1**；
- mode 命中 **+0.5**（过闸的本来就都命中，用来压过"只是词碰巧对上"的弱卡）；
- 分数降序，同分按 `id` 升序（稳定，同一句话每次拼出来的提示词一模一样，缓存才命中）。

`limit` 默认 2：一次最多挂两张卡，挂太多她会把不相干的能力都往这轮话里塞。

## 装配（`SkillKit.assemble`）

```python
from pathlib import Path
from deepseek_qq.skillkit import SkillKit

kit = SkillKit(Path(__file__).resolve().parent.parent / "skills")
block = kit.assemble("那个 UP 主更新了没", mode="group", limit=2, max_chars=600)
```

- 每个命中的卡出一段（就是它的 `prompt`），段间空一行；
- 总长封顶 `max_chars`（默认 600），超了从后往前截断并补 `…`；
- 一个都没命中返回 `""`，**不会有空段落、不会有多余换行**；
- 接进她的人设：`build_system_prompt(..., extra=block)`（`extra` 会被塞进提示词尾部）。

## 自检（`SkillKit.selftest`）

```python
kit.selftest()           # 全部卡
kit.selftest("diary-habit")
# -> {"ok": True, "checks": [{"skill": ..., "check": ..., "ok": True, "detail": ""}, ...], "skills": 3}
```

每张卡查这些（任一不过 `ok=False`）：

- 能读出来（json 坏 / 顶层不是对象 / `id` 非法 / `id` 重名 → 直接标 `broken`）；
- `id` 合法、且等于目录名；
- `name` / `desc` / `prompt` 非空，`prompt` 长度 20~800；
- `modes` 是字符串列表、至少一个、且都在认识的 mode 里；
- `keywords` 是字符串列表、至少一个；`min_hits` 是正整数且不超过关键词个数；
- `tools` 是字符串列表、`version` 是正整数、`enabled` 是布尔、`when` 是对象。

面板上"跑自检"就是它；她的自我改造流程固定成：新建卡 → `selftest(sid)` → `set_enabled(sid, True)`。

## 新增一张卡（照这个来）

1. 新建 `skills/<小写-id>/skill.json`，字段照上面 9 个填；
2. `prompt` 用「你……」第二人称写，**全正向措辞**——她的提示词里"不许/不要/别"这类禁令她
   会理解歪（会以为你在指责她），所以要写"你记得…""你顺手说一句…"；
3. 触发词给她真会听到的说法，别写没人说的书面词；
4. 跑 `python -X utf8 tests\test_skillkit.py`，再 `kit.selftest("<id>")` 确认 `ok`；
5. 面板上打开开关（等价于 `skill.json` 里 `enabled: true`）。

## 谁读它

| 谁 | 怎么用 |
| --- | --- |
| `persona.build_system_prompt()` | `extra=kit.assemble(query, mode)`，每轮按这句话现拼 |
| 面板（`server.py`） | `kit.index()` 列表 + `kit.set_enabled()` 开关 + `kit.selftest()` 体检 + `kit.reload()` 刷新 |
| 她的自我改造 | `kit.create(sid, spec)` 写卡 → `selftest` → `set_enabled` |

面板改完 `skill.json` 之后要**显式调 `reload()`**：加载器只在 `__init__` 和 `reload()` 时扫盘，
不会每句话去 stat 一次磁盘（那是浪费，也不利于提示词缓存）。