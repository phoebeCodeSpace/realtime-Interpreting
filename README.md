# 同传 Interpreting

自研左右分栏同传界面：

- **左栏**：系统/会议声音的实时原文 + 译文（WhisperLiveKit）
- **右栏**：Ollama 按时间窗生成的阶段总结

系统/会议音频优先通过 **ScreenCaptureKit** 采集（macOS，无需改系统输出）。  
BlackHole 多输出仍可作为备选（新装驱动通常需要重启 Mac）。

![同传界面预览](docs/screenshot.png)

## 架构

```
Zoom / Teams / 浏览器
        ↓ 系统输出切到「BlackHole + 扬声器」多输出
   BlackHole 2ch
        ↓ sounddevice PCM 16k mono
 WhisperLiveKit（识别 + NLLB 翻译）
        ↓ WebSocket
  Web UI：左逐字稿 / 右阶段总结 ← Ollama
```

## 前置依赖

### 1. BlackHole（系统音频）

```bash
brew install blackhole-2ch
```

然后配置多输出，保证「能听到」且「软件能采到」：

1. 打开 **音频 MIDI 设置**（Audio MIDI Setup）
2. 左下角 `+` → **创建多输出设备**
3. 勾选你的扬声器/耳机 **和** `BlackHole 2ch`
4. 系统声音输出切换到这个多输出设备
5. 开会/播放英文时，左栏应能收到音频

可选：用环境变量指定设备名（默认匹配 `BlackHole`）：

```bash
export INTERP_DEVICE_NAME="BlackHole"
```

若暂时没装 BlackHole，服务会回退到本机第一个输入设备（通常是麦克风），便于冒烟测试。正式同传请务必配置 BlackHole 多输出。

### 2. FFmpeg

```bash
brew install ffmpeg
```

### 3. Ollama（阶段总结）

```bash
ollama serve   # 若未常驻
ollama pull qwen2.5:3b   # 或 qwen2.5:7b / 其它已安装模型
```

界面里可改模型名；未启动 Ollama 时左栏同传仍可用，右栏会提示错误。

### 4. Python / Node

- Python **3.11–3.13**（WhisperLiveKit 不支持 3.14；`scripts/dev.sh` 会优先用 `python3.12`）
- Node.js ≥ 20

## 启动

```bash
chmod +x scripts/dev.sh
./scripts/dev.sh
```

或分别启动：

```bash
# 后端
cd apps/server
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
uvicorn app.main:app --host 127.0.0.1 --port 18787

# 前端
cd apps/web
npm install
npm run dev
```

打开：<http://127.0.0.1:5173>

## 环境变量（可选）

| 变量 | 默认 | 说明 |
|---|---|---|
| `INTERP_WHISPER_MODEL` | `base` | Whisper 模型 |
| `INTERP_SOURCE_LANGUAGE` | `en` | 源语言 |
| `INTERP_TARGET_LANGUAGE` | `zh` | 翻译目标 |
| `INTERP_DEVICE_NAME` | `BlackHole` | 输入设备名子串 |
| `INTERP_OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | Ollama 地址 |
| `INTERP_OLLAMA_MODEL` | `qwen2.5:3b` | 总结模型 |
| `INTERP_SUMMARY_INTERVAL_SEC` | `60` | 总结间隔 |

## API

- `GET /health` — ASR / Ollama / 音频设备状态
- `POST /session/start` — 开始采集与同传
- `POST /session/stop` — 停止
- `GET /glossary` / `POST /glossary` / `DELETE /glossary/{id}` — 术语库（原文→译文；识别热词 + 翻译统一）
- `WS /ws` — `transcript` / `summary` / `status` 事件流

默认后端端口为 **18787**（避免与本机其他 8787 服务冲突）。

## 验收清单

1. 多输出设备生效，浏览器播放英文有声音
2. 点「开始同传」后左栏出现原文与译文
3. 约 1 分钟后右栏出现阶段总结
4. 停止后再开始可正常工作
5. 关掉 Ollama 时左栏仍可用，右栏报错明确

## 已知限制（首期）

- 仅 macOS + BlackHole；ScreenCaptureKit 无驱动方案未做
- 语言方向在引擎首次加载后较难热切换；换方向建议重启后端
- 不做麦克风双轨、TTS 口译回放
