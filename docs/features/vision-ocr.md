# 识图与 OCR

> 一句话：能看懂你发的截图、照片和表情包，也能把图片里的文字读出来。

## 功能是什么

识图与 OCR 模块负责把图片变成文字理解：支持 QQ 聊天图片、空间配图、B 站视频帧等多种来源，通过视觉模型描述画面，并对截图/文档类图片做 OCR 文字提取。它和 QQ 空间、视频理解、B 站学习共用同一套视觉能力。

## 能做什么

- **聊天图片理解**：收到图片、表情包、截图时自动读取内容并参与对话。
- **OCR 文字识别**：对截图、扫描图、文档图片识别文字；`ocr_max_side` 可提高清晰度。
- **空间配图理解**：`qzone.recognize_images` 可识别好友动态/自己动态的图片。
- **视频帧/联系表**：视频理解模块把抽帧图交给视觉模型。
- **B 站画面理解**：`bili_feed.vision` 支持把视频抽帧拼图后总结画面。
- **图片尺寸控制**：`bot.vision.max_side` 默认 1024，`ocr_max_side` 默认 1400；`aesthetic` 负责颜值/质量打分（可选）。

## 怎么用

默认开启，直接发图即可。想省 token 可调低分辨率或关闭：

```jsonc
{
  "bot": {
    "vision": {"enabled": true, "max_side": 1024, "ocr_max_side": 1400},
    "qzone": {"recognize_images": true},
    "aesthetic": {"enabled": true}
  }
}
```

## 关键配置

| 配置键 | 作用 |
| --- | --- |
| `bot.vision.enabled` | 识图/OCR 总开关 |
| `bot.vision.max_side` | 普通图片缩放上限 |
| `bot.vision.ocr_max_side` | OCR 图片缩放上限 |
| `bot.qzone.recognize_images` | 空间图片是否识别 |
| `bot.aesthetic` | 图片质量/审美评分（可选） |

## 相关文件

- `deepseek_qq/vision*.py`、`media_parts/`、`ocr*.py`（若存在）
- `deepseek_qq/qzone*.py`、`bili_feed.py`

## 默认状态与注意

示例配置默认开启识图和 OCR。识图依赖上游视觉模型能力，若你使用纯文本模型则图片理解不可用；包含敏感信息的截图请注意不要发给不可信上游。
