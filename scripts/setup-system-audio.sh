#!/usr/bin/env bash
# Configure macOS system/meeting audio capture via BlackHole.
set -euo pipefail

echo "==> Checking BlackHole..."
if ! brew list blackhole-2ch >/dev/null 2>&1; then
  echo "Installing blackhole-2ch..."
  brew install blackhole-2ch
fi

echo "==> Restarting Core Audio so BlackHole appears in device list..."
sudo killall -9 coreaudiod || true
sleep 2

echo
echo "接下来请手动完成（只需一次）："
echo "1. 已为你打开「音频 MIDI 设置」"
echo "2. 左下角「+」→「创建多输出设备」"
echo "3. 勾选：你的扬声器/耳机  +  BlackHole 2ch"
echo "4. （可选）把多输出设备改名为「同传输出」"
echo "5. 打开「系统设置 → 声音 → 输出」，选择刚建的多输出设备"
echo "6. Zoom/Teams/浏览器保持用系统默认输出（不要单独指定别的设备）"
echo "7. 回到同传页面，点「停止」再「开始同传」"
echo
echo "验证：开会时你仍能听到声音，同时同传左栏应开始出字。"
echo

open -a "Audio MIDI Setup" || true
open "x-apple.systempreferences:com.apple.preference.sound" 2>/dev/null \
  || open "x-apple.systempreferences:com.apple.Sound-Settings.extension" 2>/dev/null \
  || true
