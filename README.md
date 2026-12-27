# FitMirror

基于 **Flask + MediaPipe Pose** 的实时姿态训练与动作计数助手：摄像头实时检测或上传动作视频逐帧分析，提供骨架叠加、角度测量、动作纠正提示、训练记录与 CSV 导出。

## 功能

- 支持动作：深蹲、俯卧撑、开合跳（次数计数型），平板支撑（时长保持型）
- 输入源：摄像头实时检测 / 真实视频文件上传分析 / 模拟关键点自检
- 实时反馈：骨架绘制、关键角度、姿态评分、动作纠正建议、语音播报
- 视频演示：可录制带骨架与中文提示条的 MP4，用于课程演示
- 训练档案：历史记录、统计报表、导出 CSV

## 快速开始

```bash
pip install -r requirements.txt
python app.py                 # 摄像头实时检测 → http://127.0.0.1:5000
python app.py --demo          # 视频文件演示模式（上传视频逐帧分析）
python app.py --video a.mp4   # 直接载入本地视频
python app.py --synthetic     # 模拟关键点模式（无摄像头/视频自检）
```

运行单元测试：

```bash
python -m unittest discover -s tests -v
```

## 关于姿态模型

仓库已包含 MediaPipe 官方模型 `models/pose_landmarker_lite.task`（约 5.7 MB），克隆后可直接运行。使用新版 Tasks API 且本地缺少模型时，`pose_engine.py` 也会在首次运行自动从官方地址下载到 `models/` 目录：

https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/1/pose_landmarker_lite.task

也可手动下载后放到 `models/` 目录，或通过 `--model <路径>` 指定。

## 项目结构

```
app.py                  Flask 后端、状态机、视频流与 API
pose_engine.py          几何计算、动作状态机、MediaPipe 封装
static/app.js           前端交互与轮询
static/style.css        界面样式
templates/index.html    页面模板
tests/test_exercises.py 动作状态机与几何计算单元测试
data/sessions.json      训练记录（初始为空）
```
