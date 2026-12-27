# FitMirror

基于 **Flask + MediaPipe Pose** 的双端 AI 姿态训练 App：Windows 桌面客户端 + Android 手机客户端，提供实时姿态识别、动作计数、骨架叠加、角度测量、动作纠正提示、训练记录与 CSV 导出。

## 双端 App 用法

### 电脑端（Windows）

双击 `FitMirror.exe` 即可打开独立原生窗口，内置本地服务与姿态模型，**无需 CMD、无需浏览器**。

- 后台服务常驻运行：**关闭桌面窗口不会中断手机端连接**
- 要彻底退出程序，点顶栏「手机连接」→「退出程序」
- 训练数据保存在 exe 同级的 `FitMirrorData/` 目录（不会因升级覆盖）
- 电脑端默认监听 HTTP `0.0.0.0:5000` + HTTPS `0.0.0.0:5001`，同时向局域网开放手机端入口
- 点顶栏「手机连接」显示二维码与手机访问地址（默认指向 HTTPS，以支持手机实时摄像头）
- HTTPS 使用本机自动生成的自签名证书（保存在 `FitMirrorData/cert/`，覆盖当前局域网 IP）。首次在手机打开会提示「您的连接不是私密连接」，点「高级 → 继续前往」信任即可启用摄像头；证书随局域网 IP 变化自动更新

源码启动（开发模式）：

```bash
pip install -r requirements.txt
python desktop.py            # 原生窗口 App
python app.py                # 仅本地服务 → http://127.0.0.1:5000
python app.py --demo         # 视频文件演示模式
python app.py --video a.mp4  # 直接载入本地视频
python app.py --synthetic    # 模拟关键点自检
```

### 手机端（Android / PWA）

- **方式一：安装到主屏（PWA）** — 手机与电脑连同一 Wi-Fi，扫描电脑端「手机连接」二维码打开 `/m`，浏览器菜单选「添加到主屏幕」，即可全屏像 App 一样使用。
- **方式二：Android APK** — 安装 GitHub Releases 中的 `FitMirror.apk`，打开后扫码或输入电脑地址连接；也可在本机执行：

```bash
cd mobile-app && npm install && npm run sync \
  && cd android && ./gradlew assembleDebug
```

手机端支持：手机实时摄像头推流（请用二维码的 `https://...:5001/m`，首次点「高级 → 继续前往」）、拍摄/选择相册视频上传分析、电脑摄像头实时训练、动作切换、开始/暂停/重置/保存、带骨架视频录制、实时指标与纠错提示、历史统计与 CSV 导出。若误开 `http://...:5000/m`，页面顶部会显示一键切换到 HTTPS 的入口（普通 HTTP 下浏览器禁止调用摄像头）。

### 重新打包桌面 exe

```bash
"D:/python/python.exe" -m PyInstaller --noconfirm --clean --onedir --windowed \
  --name FitMirror --icon static/app.ico \
  --add-data "models/pose_landmarker_lite.task;models" \
  --add-data "templates;templates" --add-data "static;static" \
  --collect-all mediapipe --collect-all cryptography \
  --hidden-import=certs \
  --hidden-import=webview.platforms.edgechromium --hidden-import=clr_loader --hidden-import=pythonnet \
  desktop.py
```

## 功能与动作

- 支持动作：深蹲、俯卧撑、开合跳（次数计数型），平板支撑（时长保持型）
- 输入源：电脑摄像头 / 视频文件上传 / 手机摄像头推流 / 模拟关键点自检
- 实时反馈：骨架绘制、关键角度、姿态评分、动作纠正建议、语音播报
- 视频演示：可录制带骨架与中文提示条的 MP4，用于课程演示
- 训练档案：历史记录、统计报表、导出 CSV

运行单元测试：

```bash
python -m unittest discover -s tests -v
```

## 关于姿态模型

仓库已包含 MediaPipe 官方模型 `models/pose_landmarker_lite.task`（约 5.7 MB），克隆后可直接运行。Windows 下 MediaPipe Tasks 无法读取含中文字符的路径，`pose_engine.py` 会自动把模型缓存到纯英文的 `%PUBLIC%\fitmirror_models\` 再加载。

若模型缺失，首次运行会自动从官方地址下载到数据目录 `models/`：

https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/1/pose_landmarker_lite.task

也可手动下载后放到 `models/` 目录，或通过 `--model <路径>` 指定。

## 项目结构

```
desktop.py              桌面 App 入口（pywebview 原生窗口 + 内置服务）
app.py                  Flask 后端、双端 API、手机帧接入、视频流
pose_engine.py          几何计算、动作状态机、MediaPipe 封装
templates/index.html    桌面端界面
templates/mobile.html   手机端 App 界面（PWA）
static/                 双端样式、脚本、PWA manifest / Service Worker / 图标
mobile-app/             Android APK 壳（Capacitor），CI 自动构建
.github/workflows/      Android APK 构建与发布
tests/test_exercises.py 动作状态机与几何计算单元测试
data/sessions.json      训练记录（初始为空）
```
