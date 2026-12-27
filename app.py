"""FitMirror —— 基于 MediaPipe Pose 的姿态训练与动作计数助手（Python Flask 后端）。

启动：
  python app.py                    # 摄像头实时检测 → http://127.0.0.1:5000
  python app.py --demo             # 视频文件演示模式：上传真实视频逐帧分析
  python app.py --video a.mp4      # 直接载入本地视频文件
  python app.py --synthetic        # 纯模拟关键点模式（无摄像头/无视频时的流水线自检）
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import socket
import sys
import threading
import time
import uuid
from types import SimpleNamespace
from typing import Dict, List, Optional

from flask import Flask, Response, abort, jsonify, render_template, request, send_file, send_from_directory
from werkzeug.utils import secure_filename

from pose_engine import (
    EXERCISES,
    FrameMetrics,
    PoseDetector,
    create_analyzer,
    draw_overlay,
    synthesize_pose,
    to_xy,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
IS_FROZEN = bool(getattr(sys, "frozen", False) and getattr(sys, "_MEIPASS", None))
# 只读资源（模板 / 静态文件 / 内置模型）：打包后位于临时解包目录
RESOURCE_DIR = str(sys._MEIPASS) if IS_FROZEN else BASE_DIR  # type: ignore[attr-defined]
# 可写数据（训练记录 / 上传视频 / 录制导出）：打包后放在 exe 旁的 FitMirrorData
DATA_DIR = (
    os.environ.get("FITMIRROR_DATA_DIR")
    or (os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "FitMirrorData") if IS_FROZEN
        else os.path.join(BASE_DIR, "data"))
)
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")
RECORD_DIR = os.path.join(DATA_DIR, "recordings")
HISTORY_PATH = os.path.join(DATA_DIR, "sessions.json")
ALLOWED_EXT = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v"}
MAX_UPLOAD_BYTES = 300 * 1024 * 1024

app = Flask(
    __name__,
    template_folder=os.path.join(RESOURCE_DIR, "templates"),
    static_folder=os.path.join(RESOURCE_DIR, "static"),
)
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES


def _fmt_time(sec: float) -> str:
    sec = max(0, int(sec))
    return f"{sec // 60:02d}:{sec % 60:02d}"


def _draw_hud(frame, metrics: FrameMetrics, exercise_name: str):
    """在录制导出的画面上叠加中文信息条，使导出视频可独立用于课程演示。"""
    import cv2  # noqa: PLC0415

    h, w = frame.shape[:2]
    bar_h = max(70, int(h * 0.13))
    overlay = frame.copy()
    cv2.rectangle(overlay, (0, h - bar_h), (w, h), (14, 20, 32), -1)
    cv2.addWeighted(overlay, 0.78, frame, 0.22, 0, frame)
    text = (
        f"{exercise_name}   次数 {metrics.reps} / 标准 {metrics.good_reps}   "
        f"评分 {metrics.form_score:.0f}"
    )
    try:
        from PIL import Image, ImageDraw, ImageFont  # noqa: PLC0415

        pil = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        draw = ImageDraw.Draw(pil)
        font_path = "C:/Windows/Fonts/msyh.ttc"
        font = ImageFont.truetype(font_path, max(16, int(bar_h * 0.30))) if os.path.exists(font_path) else ImageFont.load_default()
        small = ImageFont.truetype(font_path, max(14, int(bar_h * 0.24))) if os.path.exists(font_path) else ImageFont.load_default()
        draw.text((18, h - bar_h + 8), text, fill=(255, 255, 255), font=font)
        cue = metrics.cues[0] if metrics.cues else metrics.feedback
        draw.text((18, h - bar_h + bar_h // 2 + 6), f"提示：{cue}", fill=(120, 230, 175), font=small)
        return cv2.cvtColor(__import__("numpy").array(pil), cv2.COLOR_RGB2BGR)
    except Exception:  # noqa: BLE001 - 字体或 Pillow 不可用时退回英文 HUD
        cv2.putText(frame, f"{exercise_name}  Reps {metrics.reps}  Score {metrics.form_score:.0f}",
                    (18, h - bar_h // 2), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
        return frame


class AppState:
    def __init__(
        self,
        camera_index: int = 0,
        source: str = "camera",
        video_path: Optional[str] = None,
        model_path: Optional[str] = None,
    ) -> None:
        self.lock = threading.RLock()
        self.source = source if source in ("camera", "video", "synthetic", "phone") else "camera"
        self.camera_index = camera_index
        self.model_path = model_path
        self.detector: Optional[PoseDetector] = None
        self.detector_error: Optional[str] = None
        self.cap = None
        self.camera_error: Optional[str] = None
        self.exercise = "squat"
        self.analyzer = create_analyzer(self.exercise)
        self.running = False
        self.target = 20
        self.show_skeleton = True
        self.mirror = True
        self.metrics = FrameMetrics(exercise=self.exercise, mode="rep", feedback="点击「开始训练」进入检测")
        self.session_start: Optional[float] = None
        self._last_frame_ts = time.perf_counter()
        self._last_feed_ts = 0.0
        self._demo_clock = 0.0
        self._detect_ts_ms = 0

        # 视频文件模式
        self.video_path: Optional[str] = None
        self.video_name: Optional[str] = None
        self.video_cap = None
        self.video_fps = 25.0
        self.video_duration = 0.0
        self.video_pos = 0.0
        self.video_loop = True
        self.playback_speed = 1.0
        self.video_error: Optional[str] = None
        self.video_ended = False
        self._last_frame = None

        # 手机摄像头推流（手机作为输入源，帧由 /api/phone_frame 提交）
        self.phone_frame = None
        self.phone_frame_ts = 0.0
        self.phone_error: Optional[str] = None

        # 录制导出
        self.recording = False
        self._writer = None
        self._record_path: Optional[str] = None

        if video_path:
            self.load_video(video_path)

    @property
    def demo(self) -> bool:
        return self.source != "camera"

    def ensure_detector(self) -> None:
        if self.detector is not None or self.detector_error is not None:
            return
        from pose_engine import MODEL_NAME, PoseDetector as _PD  # noqa: PLC0415
        model = self.model_path
        if model is None:
            bundled = os.path.join(RESOURCE_DIR, "models", MODEL_NAME)
            if os.path.isfile(bundled) and os.path.getsize(bundled) > 100_000:
                model = bundled
            else:
                model = _PD.ensure_model(os.path.join(DATA_DIR, "models"))
        try:
            self.detector = PoseDetector(model)
        except Exception as exc:  # noqa: BLE001 - 启动时应给出可读错误
            self.detector_error = (
                f"MediaPipe 初始化失败：{exc}。请确认已执行 pip install -r requirements.txt，"
                "并在联网环境下首次下载 pose_landmarker_lite.task 模型（或用 --model 指定本地模型）。"
            )

    def push_phone_frame(self, frame) -> None:
        """接收手机摄像头上传的一帧 BGR 图像。"""
        with self.lock:
            self.phone_frame = frame
            self.phone_frame_ts = time.monotonic()
            self.phone_error = None

    def _next_detect_ts(self, dt: float) -> int:
        self._detect_ts_ms += max(1, int(dt * 1000))
        return self._detect_ts_ms

    def ensure_camera(self):
        if self.source != "camera" or self.cap is not None:
            return self.cap
        import cv2  # noqa: PLC0415

        cap = cv2.VideoCapture(self.camera_index, cv2.CAP_DSHOW if os.name == "nt" else 0)
        if not cap.isOpened():
            cap.release()
            self.camera_error = (
                f"无法打开摄像头（索引 {self.camera_index}）。请检查是否被其他程序占用，"
                "或切换到「视频文件」模式上传录制好的动作视频。"
            )
            return None
        self.cap = cap
        self.camera_error = None
        return cap

    def release_idle_camera(self, idle_sec: float = 2.5) -> None:
        """无人观看画面且未开始训练时释放摄像头，避免后台常驻占用。"""
        with self.lock:
            if self.cap is None or self.running:
                return
            if time.monotonic() - self._last_feed_ts < idle_sec:
                return
            self.cap.release()
            self.cap = None
            self.camera_error = None

    def set_camera(self, index: int) -> None:
        with self.lock:
            self.close_video()
            if self.cap is not None:
                self.cap.release()
                self.cap = None
            self.source = "camera"
            self.camera_index = index
            self.camera_error = None
            self.analyzer.reset()
            self.running = False
            self.session_start = None
            self.ensure_camera()

    def close_video(self) -> None:
        if self.video_cap is not None:
            self.video_cap.release()
            self.video_cap = None

    def load_video(self, path: str) -> bool:
        import cv2  # noqa: PLC0415

        with self.lock:
            self.close_video()
            if self.cap is not None:
                self.cap.release()
                self.cap = None
            cap = cv2.VideoCapture(path)
            if not cap.isOpened():
                cap.release()
                self.video_path = None
                self.video_name = None
                self.video_duration = 0.0
                self.video_pos = 0.0
                self.video_error = "无法解析该视频文件，请换用 MP4（H.264）或 MOV 格式重试"
                return False
            fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
            frames = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
            self.video_cap = cap
            self.video_path = path
            self.video_name = os.path.basename(path)
            self.video_fps = max(1.0, min(120.0, float(fps)))
            self.video_duration = round(float(frames) / self.video_fps, 2) if frames > 0 else 0.0
            self.video_pos = 0.0
            self.video_error = None
            self.video_ended = False
            self.source = "video"
            self.running = False
            self.session_start = None
            self._last_frame = None
            self.analyzer.reset()
            self.ensure_detector()
            self.metrics = FrameMetrics(
                exercise=self.exercise, mode=EXERCISES[self.exercise].mode,
                feedback="视频已载入，点击「开始训练」逐帧分析真实姿态",
            )
            return True

    def seek_video(self, seconds: float) -> None:
        import cv2  # noqa: PLC0415

        with self.lock:
            if self.source != "video" or self.video_cap is None:
                return
            seconds = max(0.0, min(self.video_duration or 3600.0, float(seconds)))
            self.video_cap.set(cv2.CAP_PROP_POS_MSEC, seconds * 1000)
            self.video_pos = seconds
            self.video_ended = False
            self.analyzer.reset()
            self.metrics = FrameMetrics(
                exercise=self.exercise, mode=EXERCISES[self.exercise].mode,
                feedback=f"已跳转到 {_fmt_time(seconds)}，点击「开始训练」",
            )

    def set_exercise(self, key: str) -> None:
        with self.lock:
            if key not in EXERCISES:
                raise ValueError("未知动作")
            self.exercise = key
            self.analyzer = create_analyzer(key)
            self.running = False
            self.session_start = None
            self.metrics = FrameMetrics(
                exercise=key, mode=EXERCISES[key].mode, feedback="已切换动作，点击「开始训练」"
            )

    def start_recording(self, frame) -> None:
        import cv2  # noqa: PLC0415

        os.makedirs(RECORD_DIR, exist_ok=True)
        h, w = frame.shape[:2]
        # 保证宽高为偶数以兼容 mp4v 编码
        w -= w % 2
        h -= h % 2
        name = f"FitMirror_{time.strftime('%Y%m%d_%H%M%S')}.mp4"
        path = os.path.join(RECORD_DIR, name)
        fps = self.video_fps if self.source == "video" else 20.0
        writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
        if not writer.isOpened():
            self.video_error = "录制初始化失败：当前编码器不可用"
            self.recording = False
            return
        self._writer = writer
        self._record_path = path
        self.recording = True

    def stop_recording(self) -> Optional[str]:
        with self.lock:
            if self._writer is not None:
                self._writer.release()
                self._writer = None
            self.recording = False
            return self._record_path

    def control(self, payload: Dict):
        action = payload.get("action", "")
        with self.lock:
            if action == "start":
                self.ensure_detector()
                if self.source == "camera":
                    self.ensure_camera()
                elif self.source == "video" and self.video_cap is None:
                    return {**self.public_state(), "error": "请先上传视频文件"}
                self.video_ended = False
                self.running = True
                if self.session_start is None:
                    self.session_start = time.time()
            elif action == "pause":
                self.running = False
            elif action == "reset":
                self.analyzer.reset()
                self.running = False
                self.session_start = None
                self.video_ended = False
                if self.source == "video":
                    self.seek_video(0)
                self.metrics = FrameMetrics(
                    exercise=self.exercise, mode=EXERCISES[self.exercise].mode,
                    feedback="已重置，点击「开始训练」",
                )
            elif action == "set_exercise":
                self.set_exercise(str(payload.get("exercise", "squat")))
            elif action == "set_target":
                self.target = max(1, min(200, int(payload.get("target", 20))))
            elif action == "set_camera":
                self.set_camera(int(payload.get("camera", 0)))
            elif action == "retry_camera":
                if self.cap is not None:
                    self.cap.release()
                    self.cap = None
                self.camera_error = None
                self.ensure_camera()
            elif action == "set_demo":
                # 兼容旧前端：进入真实视频文件演示模式
                self.set_source("video")
            elif action == "set_source":
                self.set_source(str(payload.get("source", "video")))
            elif action == "video_seek":
                self.seek_video(float(payload.get("seconds", 0)))
            elif action == "video_loop":
                self.video_loop = bool(payload.get("value", True))
            elif action == "playback_speed":
                self.playback_speed = max(0.25, min(3.0, float(payload.get("value", 1.0))))
            elif action == "record_start":
                if self._last_frame is not None:
                    self.start_recording(self._last_frame)
                else:
                    return {**self.public_state(), "error": "画面尚未就绪，稍后再试"}
            elif action == "record_stop":
                self.stop_recording()
            elif action == "toggle_skeleton":
                self.show_skeleton = bool(payload.get("value", not self.show_skeleton))
            elif action == "toggle_mirror":
                self.mirror = bool(payload.get("value", not self.mirror))
            elif action == "finish":
                result = self.save_session()
                result.update(self.public_state())
                return result
            else:
                raise ValueError(f"未知指令: {action}")
            return self.public_state()

    def set_source(self, source: str) -> None:
        with self.lock:
            if source not in ("camera", "video", "synthetic", "phone"):
                raise ValueError("未知输入源")
            if self.cap is not None:
                self.cap.release()
                self.cap = None
            self.close_video()
            self.stop_recording()
            self.source = source
            self.running = False
            self.session_start = None
            self.video_ended = False
            self.video_error = None
            self.phone_frame = None
            self.phone_frame_ts = 0.0
            self.phone_error = None
            self._last_frame = None
            self.analyzer.reset()
            if source == "camera":
                self.ensure_camera()
            elif source == "video" and self.video_path and os.path.exists(self.video_path):
                self.load_video(self.video_path)
            feedback = {
                "video": "请上传动作视频",
                "phone": "已切换到手机摄像头，等待手机画面接入",
            }.get(source, "已切换输入源")
            self.metrics = FrameMetrics(
                exercise=self.exercise, mode=EXERCISES[self.exercise].mode, feedback=feedback,
            )

    def public_state(self) -> Dict:
        with self.lock:
            m = self.metrics
            target_reached = (
                m.reps >= self.target if EXERCISES[self.exercise].mode == "rep"
                else m.hold_seconds >= self.target
            )
            elapsed = (
                round(self.analyzer.elapsed, 1) if self.source != "camera"
                else round(time.time() - self.session_start, 1) if self.session_start else 0.0
            )
            return {
                "running": self.running,
                "demo": self.demo,
                "source": self.source,
                "camera": self.camera_index,
                "camera_error": self.camera_error,
                "video_name": self.video_name,
                "video_duration": self.video_duration,
                "video_pos": round(self.video_pos, 2),
                "video_loop": self.video_loop,
                "playback_speed": self.playback_speed,
                "video_error": self.video_error,
                "video_ended": self.video_ended,
                "phone_error": self.phone_error,
                "phone_connected": (time.monotonic() - self.phone_frame_ts) < 3.0,
                "feed_idle_sec": round(time.monotonic() - self._last_feed_ts, 1),
                "recording": self.recording,
                "recordings": list_recordings(),
                "detector_backend": self.detector.backend if self.detector else None,
                "detector_error": self.detector_error,
                "exercise": self.exercise,
                "target": self.target,
                "show_skeleton": self.show_skeleton,
                "mirror": self.mirror,
                "target_reached": target_reached,
                "metrics": {
                    "reps": m.reps,
                    "good_reps": m.good_reps,
                    "phase": m.phase,
                    "angle": m.angle,
                    "form_score": m.form_score,
                    "cues": m.cues,
                    "hold_seconds": m.hold_seconds,
                    "best_hold_seconds": m.best_hold_seconds,
                    "calories": m.calories,
                    "feedback": m.feedback,
                    "has_person": m.has_person,
                },
                "elapsed": elapsed,
                "exercises": {k: v.__dict__ for k, v in EXERCISES.items()},
            }

    def save_session(self) -> Dict:
        with self.lock:
            m = self.metrics
            if self.session_start is None or (m.reps == 0 and m.hold_seconds < 1):
                return {"saved": False, "reason": "本次尚无有效训练数据"}
            duration = round(self.analyzer.elapsed, 1) if self.source != "camera" else round(time.time() - self.session_start, 1)
            record = {
                "id": uuid.uuid4().hex[:10],
                "exercise": self.exercise,
                "exercise_name": EXERCISES[self.exercise].name,
                "source": self.source,
                "video_name": self.video_name if self.source == "video" else None,
                "reps": m.reps,
                "good_reps": m.good_reps,
                "hold_seconds": m.hold_seconds,
                "best_hold_seconds": m.best_hold_seconds,
                "form_score": m.form_score,
                "calories": m.calories,
                "duration_sec": duration,
                "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            history = load_history()
            history.append(record)
            os.makedirs(DATA_DIR, exist_ok=True)
            tmp = HISTORY_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(history[-200:], f, ensure_ascii=False, indent=2)
            os.replace(tmp, HISTORY_PATH)
            self.session_start = None
            return {"saved": True, "record": record}


def load_history() -> List[Dict]:
    if not os.path.exists(HISTORY_PATH):
        return []
    try:
        with open(HISTORY_PATH, encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def list_recordings() -> List[Dict]:
    if not os.path.isdir(RECORD_DIR):
        return []
    items = []
    for name in sorted(os.listdir(RECORD_DIR), reverse=True):
        if not name.endswith(".mp4"):
            continue
        path = os.path.join(RECORD_DIR, name)
        items.append({
            "name": name,
            "size_mb": round(os.path.getsize(path) / (1024 * 1024), 2),
            "url": f"/api/download/{name}",
        })
    return items[:20]


state: AppState


def _camera_watchdog():
    """后台定期检查并释放闲置摄像头（窗口关闭 / 停止训练后）。"""
    while True:
        time.sleep(1.0)
        cur = globals().get("state")
        if cur is not None:
            try:
                cur.release_idle_camera(2.5)
            except Exception:  # noqa: BLE001
                pass


threading.Thread(target=_camera_watchdog, daemon=True, name="FitMirrorCameraWatchdog").start()


def _analyze(frame, dt: float, landmarks, mirror: bool):
    """更新指标并绘制叠加画面；录制时额外写带中文 HUD 的帧。"""
    import cv2  # noqa: PLC0415

    if state.running:
        if landmarks is not None:
            state.metrics = state.analyzer.analyze(
                to_xy(landmarks), dt, frame.shape[1] / frame.shape[0]
            )
        else:
            state.metrics = FrameMetrics(
                exercise=state.exercise, mode=EXERCISES[state.exercise].mode,
                feedback="未检测到人体，请让人物完整入镜",
            )
    out = draw_overlay(frame, landmarks, state.metrics, state.show_skeleton, mirror)
    if state.recording:
        if state._writer is None:
            state.start_recording(out)
        if state._writer is not None:
            state._writer.write(_draw_hud(out.copy(), state.metrics, EXERCISES[state.exercise].name))
    return out


def generate_frame():
    import cv2  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    placeholder = np.full((480, 640, 3), 18, dtype=np.uint8)
    cv2.putText(placeholder, "Waiting for camera / video input", (60, 240),
                cv2.FONT_HERSHEY_SIMPLEX, 0.75, (220, 220, 220), 2)

    while True:
        state._last_feed_ts = time.monotonic()
        wall_ts = time.perf_counter()
        wall_dt = min(0.25, wall_ts - state._last_frame_ts)
        state._last_frame_ts = wall_ts
        sleep_time = 0.02

        if state.source == "phone":
            with state.lock:
                frame = state.phone_frame
                age = time.monotonic() - state.phone_frame_ts
            if frame is None or age > 3.0:
                frame = placeholder
                landmarks = None
            else:
                dt = min(0.25, max(0.03, age))
                landmarks = None
                if not state.detector_error:
                    state.ensure_detector()
                if state.detector is not None:
                    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                    landmarks = state.detector.detect(rgb, state._next_detect_ts(dt))
                frame = _analyze(frame, dt, landmarks, state.mirror)
                with state.lock:
                    state._last_frame = frame
                sleep_time = 0.03
        else:
          with state.lock:
            if state.source == "synthetic":
                state._demo_clock += wall_dt
                phase = state._demo_clock * 2.2
                frame = np.full((540, 960, 3), 24, dtype=np.uint8)
                landmarks = [
                    SimpleNamespace(x=p[0], y=p[1], visibility=0.99)
                    for p in synthesize_pose(phase, state.exercise)
                ]
                if state.running:
                    state.metrics = state.analyzer.analyze(
                        to_xy(landmarks), wall_dt, frame.shape[1] / frame.shape[0]
                    )
                frame = draw_overlay(frame, landmarks, state.metrics, True, state.mirror)
                state._last_frame = frame

            elif state.source == "video":
                cap = state.video_cap
                if cap is None:
                    frame = state._last_frame if state._last_frame is not None else placeholder
                elif not state.running:
                    frame = state._last_frame if state._last_frame is not None else placeholder
                else:
                    ok, frame = cap.read()
                    if not ok:
                        if state.video_loop:
                            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                            state.video_pos = 0.0
                            state.analyzer.reset()
                            state.video_ended = False
                            continue
                        state.running = False
                        state.video_ended = True
                        frame = state._last_frame if state._last_frame is not None else placeholder
                    else:
                        dt = (1.0 / state.video_fps) * state.playback_speed
                        state.video_pos = float(cap.get(cv2.CAP_PROP_POS_MSEC)) / 1000.0
                        landmarks = None
                        if not state.detector_error:
                            state.ensure_detector()
                        if state.detector is not None:
                            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                            landmarks = state.detector.detect(rgb, state._next_detect_ts(dt))
                        frame = _analyze(frame, dt, landmarks, state.mirror)
                        state._last_frame = frame
                        sleep_time = max(0.0, 1.0 / state.video_fps - 0.01)

            else:  # camera
                cap = state.ensure_camera()
                if cap is None:
                    frame = np.full((480, 640, 3), 18, dtype=np.uint8)
                    cv2.putText(frame, "Camera unavailable - see UI hint", (40, 240),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.8, (220, 220, 220), 2)
                else:
                    ok, frame = cap.read()
                    if not ok:
                        state.camera_error = "摄像头读取失败，请重新插拔或切换摄像头编号"
                        time.sleep(0.1)
                        continue
                    landmarks = None
                    if state.running and not state.detector_error:
                        state.ensure_detector()
                    if state.running and state.detector is not None:
                        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                        landmarks = state.detector.detect(rgb, state._next_detect_ts(wall_dt))
                    frame = _analyze(frame, wall_dt, landmarks, state.mirror)
                    state._last_frame = frame

        ok, jpg = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 78])
        if not ok:
            continue
        yield (b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpg.tobytes() + b"\r\n")
        time.sleep(min(0.05, sleep_time))


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/video_feed")
def video_feed():
    return Response(generate_frame(), mimetype="multipart/x-mixed-replace; boundary=frame")


def _lan_ips() -> List[str]:
    ips: List[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("8.8.8.8", 80))
        ip = probe.getsockname()[0]
        probe.close()
        if ip and not ip.startswith("127.") and ip not in ips:
            ips.insert(0, ip)
    except OSError:
        pass
    return ips


def _qr_data_uri(text: str) -> Optional[str]:
    try:
        import io  # noqa: PLC0415
        import qrcode  # noqa: PLC0415

        img = qrcode.make(text, box_size=6, border=2)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:  # noqa: BLE001 - 无 qrcode 时地址仍可用
        return None


@app.route("/m")
def mobile_index():
    return render_template("mobile.html")


@app.route("/manifest.webmanifest")
def pwa_manifest():
    return send_from_directory(os.path.join(RESOURCE_DIR, "static"), "manifest.webmanifest",
                               mimetype="application/manifest+json")


@app.route("/sw.js")
def pwa_sw():
    return send_from_directory(os.path.join(RESOURCE_DIR, "static"), "sw.js",
                               mimetype="application/javascript")


@app.route("/icon-<int:size>.png")
def pwa_icon(size: int):
    if size not in (192, 512):
        abort(404)
    return send_from_directory(os.path.join(RESOURCE_DIR, "static"), f"icon-{size}.png")


@app.route("/api/network")
def api_network():
    port = int(app.config.get("PORT") or (request.host.rsplit(":", 1)[-1] if ":" in request.host else 5000))
    https_port = app.config.get("HTTPS_PORT")
    ips = _lan_ips()
    hosts = ips or ["127.0.0.1"]
    http_urls = [f"http://{ip}:{port}/m" for ip in hosts]
    secure_urls = [f"https://{ip}:{https_port}/m" for ip in hosts] if https_port else []
    primary = (secure_urls or http_urls)[0]
    return jsonify({
        "ips": ips,
        "port": port,
        "https_port": https_port,
        "mobile_url": primary,
        "mobile_urls": secure_urls + http_urls,
        "http_mobile_url": http_urls[0],
        "secure_mobile_url": secure_urls[0] if secure_urls else None,
        "https_available": bool(secure_urls),
        "qr": _qr_data_uri(primary),
        "http_qr": _qr_data_uri(http_urls[0]),
    })


@app.route("/api/phone_frame", methods=["POST"])
def api_phone_frame():
    import cv2  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    payload = request.get_json(force=True, silent=True) or {}
    raw = str(payload.get("image", ""))
    if "," in raw:
        raw = raw.split(",", 1)[1]
    if not raw:
        return jsonify({"error": "缺少图像数据"}), 400
    try:
        data = base64.b64decode(raw)
    except Exception:  # noqa: BLE001
        return jsonify({"error": "图像编码无效"}), 400
    frame = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        return jsonify({"error": "无法解码图像"}), 400
    h, w = frame.shape[:2]
    if max(h, w) > 1280:
        scale = 1280.0 / max(h, w)
        frame = cv2.resize(frame, (int(w * scale), int(h * scale)))
    if state.source != "phone":
        state.set_source("phone")
    state.push_phone_frame(frame)
    return jsonify({"ok": True, "width": frame.shape[1], "height": frame.shape[0]})


@app.route("/api/shutdown", methods=["POST"])
def api_shutdown():
    """仅允许本机请求停止常驻服务（供桌面 App 退出按钮调用）。"""
    if request.remote_addr not in ("127.0.0.1", "::1"):
        abort(403)
    threading.Timer(0.3, lambda: os._exit(0)).start()
    return jsonify({"ok": True})


@app.route("/api/state")
def api_state():
    return jsonify(state.public_state())


@app.route("/api/camera_status")
def api_camera_status():
    with state.lock:
        cap = state.cap
        open_ = bool(cap is not None and cap.isOpened())
    return jsonify({
        "camera_open": open_,
        "source": state.source,
        "running": state.running,
        "feed_idle_sec": round(time.monotonic() - state._last_feed_ts, 1),
    })


@app.route("/api/control", methods=["POST"])
def api_control():
    try:
        result = state.control(request.get_json(force=True))
        return jsonify(result), (400 if result.get("error") else 200)
    except (ValueError, KeyError, TypeError) as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/upload", methods=["POST"])
def api_upload():
    file = request.files.get("file")
    if file is None or not file.filename:
        return jsonify({"error": "请选择视频文件"}), 400
    filename = secure_filename(file.filename)
    ext = os.path.splitext(filename)[1].lower()
    if ext not in ALLOWED_EXT:
        return jsonify({"error": f"不支持的格式 {ext}，请使用 MP4 / MOV / AVI / WEBM"}), 400
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    path = os.path.join(UPLOAD_DIR, f"{uuid.uuid4().hex[:12]}{ext}")
    file.save(path)
    if os.path.getsize(path) > MAX_UPLOAD_BYTES:
        os.remove(path)
        return jsonify({"error": "视频超过 300MB 上限"}), 400
    if not state.load_video(path):
        os.remove(path)
        return jsonify({"error": state.video_error or "视频解析失败"}), 400
    return jsonify(state.public_state())


@app.route("/api/recordings")
def api_recordings():
    return jsonify({"recordings": list_recordings()})


@app.route("/api/download/<name>")
def api_download(name):
    if not re.fullmatch(r"FitMirror_[0-9_]+\.mp4", name):
        abort(400)
    path = os.path.join(RECORD_DIR, name)
    if not os.path.isfile(path):
        abort(404)
    return send_file(path, as_attachment=True, download_name=name)


@app.route("/api/history", methods=["GET", "DELETE"])
def api_history():
    if request.method == "DELETE":
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(HISTORY_PATH, "w", encoding="utf-8") as f:
            json.dump([], f)
        return jsonify({"history": []})
    return jsonify({"history": list(reversed(load_history()))})


@app.route("/api/report")
def api_report():
    records = load_history()
    by_exercise: Dict[str, Dict] = {}
    for r in records:
        key = r.get("exercise", "unknown")
        agg = by_exercise.setdefault(key, {"name": r.get("exercise_name", key), "sessions": 0, "reps": 0, "hold_seconds": 0.0})
        agg["sessions"] += 1
        agg["reps"] += int(r.get("reps", 0))
        agg["hold_seconds"] += float(r.get("hold_seconds", 0))
    return jsonify({
        "total_sessions": len(records),
        "total_reps": sum(int(r.get("reps", 0)) for r in records),
        "total_hold_seconds": round(sum(float(r.get("hold_seconds", 0)) for r in records), 1),
        "avg_form_score": round(sum(float(r.get("form_score", 0)) for r in records) / len(records), 1) if records else 0,
        "by_exercise": by_exercise,
        "recent": list(reversed(records[-12:])),
    })


def main():
    global state
    parser = argparse.ArgumentParser(description="FitMirror 姿态训练助手")
    parser.add_argument("--host", default="0.0.0.0", help="监听地址，默认 0.0.0.0 以便手机连接")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--camera", type=int, default=0, help="摄像头索引，默认 0")
    parser.add_argument("--demo", action="store_true", help="视频文件演示模式：上传真实视频逐帧分析")
    parser.add_argument("--video", default=None, help="启动时直接载入本地视频文件路径")
    parser.add_argument("--synthetic", action="store_true", help="模拟关键点模式（无摄像头/视频时自检用）")
    parser.add_argument("--model", default=None, help="本地 pose_landmarker_lite.task 路径")
    parser.add_argument("--https-port", type=int, default=5001, help="手机摄像头 HTTPS 端口，0 表示关闭")
    args = parser.parse_args()

    if args.video:
        source, video_path = "video", args.video
    elif args.synthetic:
        source, video_path = "synthetic", None
    elif args.demo:
        source, video_path = "video", None
    else:
        source, video_path = "camera", None

    state = AppState(camera_index=args.camera, source=source, video_path=video_path, model_path=args.model)
    mode_label = {"camera": "摄像头实时检测", "video": "真实视频文件分析", "synthetic": "模拟关键点"}[source]
    app.config["PORT"] = args.port
    print(f"[FitMirror] 启动中：http://127.0.0.1:{args.port}  模式={mode_label}", flush=True)
    from werkzeug.serving import make_server  # noqa: PLC0415
    import certs  # noqa: PLC0415

    servers = [make_server(args.host, args.port, app, threaded=True)]
    labels = [f"HTTP {args.port}"]
    pair = certs.ensure_cert(_lan_ips()) if args.https_port else None
    if pair:
        try:
            servers.append(make_server(args.host, args.https_port, app, threaded=True, ssl_context=pair))
            app.config["HTTPS_PORT"] = args.https_port
            labels.append(f"HTTPS {args.https_port}")
        except Exception as exc:  # noqa: BLE001
            print(f"[FitMirror] HTTPS 启动失败（不影响 HTTP）：{exc}", flush=True)
    for label in labels:
        print(f"[FitMirror] 服务已启动：{label}", flush=True)
    for url in [(f"https://{ip}:{args.https_port}/m" if app.config.get("HTTPS_PORT") else f"http://{ip}:{args.port}/m") for ip in _lan_ips()]:
        print(f"[FitMirror] 手机端：{url}", flush=True)
    threads = [threading.Thread(target=srv.serve_forever, daemon=True) for srv in servers]
    for t in threads:
        t.start()
    try:
        for t in threads:
            t.join()
    except KeyboardInterrupt:
        for srv in servers:
            srv.shutdown()


if __name__ == "__main__":
    main()
