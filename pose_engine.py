"""FitMirror 姿态分析引擎。

只依赖标准库的几何计算与动作状态机，MediaPipe / OpenCV 均为懒加载，
因此可以在没有摄像头和模型文件的环境下直接运行单元测试。
"""

from __future__ import annotations

import math
import os
import urllib.request
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

# MediaPipe Pose 关键点编号
L_SHOULDER, R_SHOULDER = 11, 12
L_ELBOW, R_ELBOW = 13, 14
L_WRIST, R_WRIST = 15, 16
L_HIP, R_HIP = 23, 24
L_KNEE, R_KNEE = 25, 26
L_ANKLE, R_ANKLE = 27, 28

MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/pose_landmarker/"
    "pose_landmarker_lite/float16/1/pose_landmarker_lite.task"
)
MODEL_NAME = "pose_landmarker_lite.task"


def _ascii_model_path(path: str) -> str:
    """MediaPipe Tasks 在 Windows 下打不开含非 ASCII 字符的路径，需复制到纯英文目录。"""
    if os.name != "nt" or path.isascii():
        return path
    import hashlib  # noqa: PLC0415
    import shutil  # noqa: PLC0415

    base = None
    for candidate in (os.environ.get("PUBLIC"), os.environ.get("ProgramData"), "C:/"):
        if candidate and candidate.isascii() and os.path.isdir(candidate):
            base = candidate
            break
    if base is None:
        return path
    digest = hashlib.sha256(os.path.abspath(path).encode("utf-8")).hexdigest()[:12]
    folder = os.path.join(base, "fitmirror_models", digest)
    cached = os.path.join(folder, os.path.basename(path))
    try:
        if not os.path.exists(cached) or os.path.getsize(cached) != os.path.getsize(path):
            os.makedirs(folder, exist_ok=True)
            shutil.copy2(path, cached)
        return cached
    except OSError:
        return path


Point = Tuple[float, float]
Landmarks = Sequence[Point]


def angle_at(a: Point, b: Point, c: Point, aspect: float = 1.0) -> float:
    """求三点在 b 处形成的夹角（角度制），aspect 用于校正画面宽高比。"""
    ax, ay = a[0] * aspect, a[1]
    bx, by = b[0] * aspect, b[1]
    cx, cy = c[0] * aspect, c[1]
    v1 = (ax - bx, ay - by)
    v2 = (cx - bx, cy - by)
    n1 = math.hypot(*v1)
    n2 = math.hypot(*v2)
    if n1 < 1e-6 or n2 < 1e-6:
        return 0.0
    cos_v = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)))
    return math.degrees(math.acos(cos_v))


def midpoint(a: Point, b: Point) -> Point:
    return ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)


def distance(a: Point, b: Point, aspect: float = 1.0) -> float:
    return math.hypot((a[0] - b[0]) * aspect, a[1] - b[1])


def visible(pts: Landmarks, indices: Iterable[int], threshold: float = 0.5) -> bool:
    """兼容两种输入：纯 (x, y) 元组，或带 visibility 属性的 MediaPipe landmark。"""
    for i in indices:
        if i >= len(pts):
            return False
        item = pts[i]
        if hasattr(item, "visibility"):
            if getattr(item, "visibility") < threshold:
                return False
        elif item[0] == 0.0 and item[1] == 0.0:
            # 无 visibility 字段时，(0, 0) 视为未填充的占位关键点
            return False
    return True


def to_xy(pts: Landmarks) -> List[Point]:
    return [(float(p.x), float(p.y)) if hasattr(p, "x") else (float(p[0]), float(p[1])) for p in pts]


@dataclass
class ExerciseConfig:
    key: str
    name: str
    mode: str  # "rep" 计数型 | "hold" 计时型
    description: str
    met: float  # 用于粗略估算热量消耗


EXERCISES: Dict[str, ExerciseConfig] = {
    "squat": ExerciseConfig(
        "squat", "深蹲", "rep",
        "双脚与肩同宽，下蹲至大腿接近水平，膝盖对准脚尖，背部挺直。", 3.5,
    ),
    "pushup": ExerciseConfig(
        "pushup", "俯卧撑", "rep",
        "双手略宽于肩，屈肘下放至胸部接近地面，核心收紧使身体成一条直线。", 3.8,
    ),
    "jumping_jack": ExerciseConfig(
        "jumping_jack", "开合跳", "rep",
        "双脚开合跳跃的同时双臂上举过头，落地时膝盖微屈缓冲。", 5.0,
    ),
    "plank": ExerciseConfig(
        "plank", "平板支撑", "hold",
        "前臂撑地，肘部位于肩正下方，肩-髋-踝成一条直线，不塌腰不撅臀。", 2.8,
    ),
}


@dataclass
class FrameMetrics:
    exercise: str
    mode: str
    reps: int = 0
    good_reps: int = 0
    phase: str = "ready"
    angle: Optional[float] = None
    form_score: float = 100.0
    cues: List[str] = field(default_factory=list)
    hold_seconds: float = 0.0
    best_hold_seconds: float = 0.0
    calories: float = 0.0
    feedback: str = "请站到画面中央，让全身进入取景框"
    has_person: bool = False
    rep_quality: float = 1.0


class BaseAnalyzer:
    """动作分析器基类：每个实例维护一次训练的连续状态。"""

    config: ExerciseConfig

    def __init__(self) -> None:
        self.reps = 0
        self.good_reps = 0
        self.phase = "ready"
        self.form_score = 100.0
        self.hold_seconds = 0.0
        self.best_hold_seconds = 0.0
        self.elapsed = 0.0
        self._scores: List[float] = []
        self._rep_score = 1.0
        self._last_cues: List[str] = []

    def reset(self) -> None:
        self.__init__()

    def _update_score(self, quality: float) -> None:
        self._scores.append(max(0.0, min(1.0, quality)))
        self.form_score = round(sum(self._scores) / len(self._scores) * 100, 1)
        self._rep_score = min(self._rep_score, max(0.0, min(1.0, quality)))

    def _finish_rep(self) -> None:
        self.reps += 1
        if self._rep_score >= 0.7:
            self.good_reps += 1
        self._rep_score = 1.0

    def _result(self, **kwargs) -> FrameMetrics:
        return FrameMetrics(
            exercise=self.config.key,
            mode=self.config.mode,
            reps=self.reps,
            good_reps=self.good_reps,
            phase=self.phase,
            form_score=self.form_score,
            cues=list(self._last_cues),
            hold_seconds=round(self.hold_seconds, 1),
            best_hold_seconds=round(self.best_hold_seconds, 1),
            calories=self._estimate_calories(),
            **kwargs,
        )

    def _estimate_calories(self) -> float:
        # 粗略 MET 估算：kcal ≈ MET × 体重(kg) × 小时，默认体重 60kg
        minutes = self.elapsed / 60.0
        return round(self.config.met * 60.0 * minutes, 1)

    def analyze(self, pts: Landmarks, dt: float, aspect: float = 1.0) -> FrameMetrics:
        raise NotImplementedError


class SquatAnalyzer(BaseAnalyzer):
    config = EXERCISES["squat"]
    UP_ANGLE, DOWN_ANGLE = 155.0, 112.0

    def analyze(self, pts: Landmarks, dt: float, aspect: float = 1.0) -> FrameMetrics:
        self.elapsed += dt
        if not visible(pts, (L_HIP, L_KNEE, L_ANKLE, R_HIP, R_KNEE, R_ANKLE, L_SHOULDER, R_SHOULDER)):
            self._last_cues = ["未检测到下肢关键点，请后退一点让全身入镜"]
            return self._result(feedback="未检测到完整身体", has_person=False)

        left = angle_at(pts[L_HIP], pts[L_KNEE], pts[L_ANKLE], aspect)
        right = angle_at(pts[R_HIP], pts[R_KNEE], pts[R_ANKLE], aspect)
        knee_angle = (left + right) / 2.0
        shoulder = midpoint(pts[L_SHOULDER], pts[R_SHOULDER])
        hip = midpoint(pts[L_HIP], pts[R_HIP])
        # 躯干与竖直方向夹角
        trunk = math.degrees(math.atan2(abs(shoulder[0] - hip[0]), max(1e-6, abs(shoulder[1] - hip[1]))))

        cues: List[str] = []
        quality = 1.0
        if trunk > 35:
            cues.append("躯干前倾过多，挺直背部")
            quality -= 0.25
        # 膝盖内扣：膝关节相对髋-踝连线向内偏移
        for hip_i, knee_i, ankle_i, side in ((L_HIP, L_KNEE, L_ANKLE, -1), (R_HIP, R_KNEE, R_ANKLE, 1)):
            h, k, a = pts[hip_i], pts[knee_i], pts[ankle_i]
            expected_x = h[0] + (a[0] - h[0]) * 0.5
            deviation = (k[0] - expected_x) * side * aspect
            if deviation < -0.035:
                cues.append("膝盖内扣，注意对准脚尖方向")
                quality -= 0.3
                break

        if self.phase in ("ready", "up") and knee_angle > self.UP_ANGLE:
            self.phase = "up"
        elif knee_angle < self.DOWN_ANGLE:
            if self.phase == "up":
                self.phase = "down"
                if quality < 0.75:
                    cues.append("下蹲时保持背部挺直、膝盖对齐")
            elif self.phase == "ready":
                self.phase = "down"
        elif self.phase == "down" and knee_angle > self.UP_ANGLE:
            self.phase = "up"
            self._finish_rep()
            cues.append("动作标准，完成一次深蹲" if self._rep_score >= 0.7 else "起立完成，下次注意姿势纠正")

        if self.phase == "down" and knee_angle > 128:
            cues.append("下蹲深度不足，尽量让大腿接近水平")
            quality -= 0.2

        if not cues:
            cues.append("下蹲到位" if self.phase == "down" else "准备下蹲，保持核心稳定")

        self._update_score(quality)
        self._last_cues = list(dict.fromkeys(cues))
        return self._result(
            angle=round(knee_angle, 1),
            has_person=True,
            feedback=self._last_cues[0],
            rep_quality=quality,
        )


class PushupAnalyzer(BaseAnalyzer):
    config = EXERCISES["pushup"]
    UP_ANGLE, DOWN_ANGLE = 152.0, 102.0

    def analyze(self, pts: Landmarks, dt: float, aspect: float = 1.0) -> FrameMetrics:
        self.elapsed += dt
        need = (L_SHOULDER, L_ELBOW, L_WRIST, R_SHOULDER, R_ELBOW, R_WRIST, L_HIP, R_HIP, L_ANKLE, R_ANKLE)
        if not visible(pts, need):
            self._last_cues = ["未检测到完整身体，俯卧撑请让镜头侧后方覆盖全身"]
            return self._result(feedback="未检测到完整身体", has_person=False)

        left = angle_at(pts[L_SHOULDER], pts[L_ELBOW], pts[L_WRIST], aspect)
        right = angle_at(pts[R_SHOULDER], pts[R_ELBOW], pts[R_WRIST], aspect)
        elbow_angle = (left + right) / 2.0
        shoulder = midpoint(pts[L_SHOULDER], pts[R_SHOULDER])
        hip = midpoint(pts[L_HIP], pts[R_HIP])
        ankle = midpoint(pts[L_ANKLE], pts[R_ANKLE])
        body_line = angle_at(shoulder, hip, ankle, aspect)

        cues: List[str] = []
        quality = 1.0
        if body_line < 155:
            cues.append("核心放松，收紧腹部让肩-髋-踝成一条直线")
            quality -= 0.35

        if self.phase in ("ready", "up") and elbow_angle > self.UP_ANGLE:
            self.phase = "up"
        elif elbow_angle < self.DOWN_ANGLE:
            self.phase = "down"
        elif self.phase == "down" and elbow_angle > self.UP_ANGLE:
            self.phase = "up"
            self._finish_rep()
            cues.append("推起完成，保持身体平直" if self._rep_score >= 0.7 else "完成一次，下次注意身体平直")

        if self.phase == "down" and elbow_angle > 125:
            cues.append("下放深度不足，尽量让大臂与地面平行")
            quality -= 0.2
        if not cues:
            cues.append("撑起姿势保持住" if self.phase == "up" else "缓慢下放，控制节奏")

        self._update_score(quality)
        self._last_cues = list(dict.fromkeys(cues))
        return self._result(
            angle=round(elbow_angle, 1),
            has_person=True,
            feedback=self._last_cues[0],
            rep_quality=quality,
        )


class JumpingJackAnalyzer(BaseAnalyzer):
    config = EXERCISES["jumping_jack"]

    def analyze(self, pts: Landmarks, dt: float, aspect: float = 1.0) -> FrameMetrics:
        self.elapsed += dt
        need = (L_SHOULDER, R_SHOULDER, L_WRIST, R_WRIST, L_HIP, R_HIP, L_ANKLE, R_ANKLE)
        if not visible(pts, need):
            self._last_cues = ["未检测到完整身体，请退后一步"]
            return self._result(feedback="未检测到完整身体", has_person=False)

        shoulder_mid = midpoint(pts[L_SHOULDER], pts[R_SHOULDER])
        hip_mid = midpoint(pts[L_HIP], pts[R_HIP])
        hip_width = max(0.03, distance(pts[L_HIP], pts[R_HIP], aspect))
        ankle_width = distance(pts[L_ANKLE], pts[R_ANKLE], aspect)
        arms_up = (pts[L_WRIST][1] < shoulder_mid[1] - 0.05) and (pts[R_WRIST][1] < shoulder_mid[1] - 0.05)
        legs_open = ankle_width > hip_width * 1.45

        cues: List[str] = []
        quality = 1.0
        is_open = arms_up and legs_open
        if arms_up and not legs_open:
            cues.append("双臂已举起，双脚再向两侧打开")
            quality -= 0.3
        if legs_open and not arms_up:
            cues.append("双脚已打开，双臂要举过头顶")
            quality -= 0.3

        if is_open and self.phase in ("ready", "closed"):
            self.phase = "open"
        elif not is_open and self.phase == "open":
            self.phase = "closed"
            self._finish_rep()
            cues.append("开合到位" if self._rep_score >= 0.7 else "完成一次，注意手脚同步打开")

        if not cues:
            cues.append("手脚同时打开跳跃" if self.phase != "open" else "并拢落地，膝盖微屈缓冲")

        arm_angle = (angle_at(pts[L_HIP], pts[L_SHOULDER], pts[L_WRIST], aspect)
                     + angle_at(pts[R_HIP], pts[R_SHOULDER], pts[R_WRIST], aspect)) / 2.0
        self._update_score(quality)
        self._last_cues = list(dict.fromkeys(cues))
        return self._result(
            angle=round(arm_angle, 1),
            has_person=True,
            feedback=self._last_cues[0],
            rep_quality=quality,
        )


class PlankAnalyzer(BaseAnalyzer):
    config = EXERCISES["plank"]
    BAD_GRACE = 1.5

    def __init__(self) -> None:
        super().__init__()
        self._bad_time = 0.0

    def reset(self) -> None:
        super().reset()
        self._bad_time = 0.0

    def analyze(self, pts: Landmarks, dt: float, aspect: float = 1.0) -> FrameMetrics:
        self.elapsed += dt
        need = (L_SHOULDER, R_SHOULDER, L_HIP, R_HIP, L_ANKLE, R_ANKLE)
        if not visible(pts, need):
            self._last_cues = ["未检测到身体，请调整机位使全身入镜"]
            return self._result(feedback="未检测到完整身体", has_person=False)

        shoulder = midpoint(pts[L_SHOULDER], pts[R_SHOULDER])
        hip = midpoint(pts[L_HIP], pts[R_HIP])
        ankle = midpoint(pts[L_ANKLE], pts[R_ANKLE])
        body_line = angle_at(shoulder, hip, ankle, aspect)
        # 髋部相对肩-踝中点的竖直偏移：正面视角下塌腰/撅臀的主要判据
        sag_dev = hip[1] - (shoulder[1] + ankle[1]) / 2.0
        span_x = (ankle[0] - shoulder[0]) * aspect
        span_y = ankle[1] - shoulder[1]
        span = math.hypot(span_x, span_y)
        perp_dev = (
            abs((hip[0] - shoulder[0]) * aspect * span_y - (hip[1] - shoulder[1]) * span_x) / span
            if span > 1e-4 else 0.0
        )
        quality = min(
            max(0.0, min(1.0, (body_line - 140.0) / 35.0)),
            max(0.0, 1.0 - abs(sag_dev) / 0.05),
            max(0.0, 1.0 - perp_dev / 0.045),
        )
        cues: List[str] = []

        if quality < 0.75:
            if sag_dev > 0.012:
                cues.append("臀部下沉，收紧腹部抬高髋部")
            elif sag_dev < -0.012:
                cues.append("臀部过高，放平身体保持直线")
            else:
                cues.append("身体未成一条直线，收紧核心")
        else:
            cues.append("核心稳定，保持均匀呼吸")

        if quality >= 0.7:
            self._bad_time = 0.0
            self.phase = "holding"
            self.hold_seconds += dt
            self.best_hold_seconds = max(self.best_hold_seconds, self.hold_seconds)
        else:
            self._bad_time += dt
            self.phase = "warning"
            if self._bad_time >= self.BAD_GRACE:
                self.hold_seconds = 0.0
                self.phase = "broken"
                cues.append("姿势中断，计时已重置，请重新撑稳")

        self._update_score(quality)
        self._last_cues = list(dict.fromkeys(cues))
        return self._result(
            angle=round(body_line, 1),
            has_person=True,
            feedback=self._last_cues[0],
            rep_quality=quality,
        )


ANALYZERS = {
    "squat": SquatAnalyzer,
    "pushup": PushupAnalyzer,
    "jumping_jack": JumpingJackAnalyzer,
    "plank": PlankAnalyzer,
}


def create_analyzer(key: str) -> BaseAnalyzer:
    if key not in ANALYZERS:
        raise ValueError(f"未知动作: {key}")
    return ANALYZERS[key]()


class PoseDetector:
    """MediaPipe Pose 统一封装：优先新版 Tasks API，兼容旧版 solutions.Pose。"""

    def __init__(self, model_path: Optional[str] = None) -> None:
        self.backend = "none"
        self._landmarker = None
        self._legacy = None
        self._mp = None
        self._init(model_path)

    def _init(self, model_path: Optional[str]) -> None:
        import mediapipe as mp  # noqa: PLC0415

        self._mp = mp
        if hasattr(mp, "solutions") and hasattr(mp.solutions, "pose"):
            self._legacy = mp.solutions.pose.Pose(
                static_image_mode=False,
                model_complexity=1,
                min_detection_confidence=0.5,
                min_tracking_confidence=0.5,
            )
            self.backend = "solutions.Pose"
            return

        from mediapipe.tasks import python as mp_python  # noqa: PLC0415
        from mediapipe.tasks.python import vision  # noqa: PLC0415

        path = _ascii_model_path(model_path or self.ensure_model())
        options = vision.PoseLandmarkerOptions(
            base_options=mp_python.BaseOptions(model_asset_path=path),
            running_mode=vision.RunningMode.VIDEO,
            num_poses=1,
            min_pose_detection_confidence=0.5,
            min_pose_presence_confidence=0.5,
            min_tracking_confidence=0.5,
        )
        self._landmarker = vision.PoseLandmarker.create_from_options(options)
        self.backend = "tasks.PoseLandmarker"

    @staticmethod
    def ensure_model(target_dir: Optional[str] = None, timeout: int = 60) -> str:
        folder = target_dir or os.path.join(os.path.dirname(os.path.abspath(__file__)), "models")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, MODEL_NAME)
        if not os.path.exists(path) or os.path.getsize(path) < 100_000:
            print(f"[FitMirror] 首次运行，正在下载 MediaPipe 姿态模型 -> {path}", flush=True)
            urllib.request.urlretrieve(MODEL_URL, path)  # noqa: S310
        return path

    def detect(self, rgb_frame, timestamp_ms: int):
        """返回 33 个关键点（带 x/y/visibility）或 None。"""
        if self._legacy is not None:
            result = self._legacy.process(rgb_frame)
            return result.pose_landmarks.landmark if result.pose_landmarks else None
        if self._landmarker is not None:
            image = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=rgb_frame)
            result = self._landmarker.detect_for_video(image, int(timestamp_ms))
            return result.pose_landmarks[0] if result.pose_landmarks else None
        return None

    def close(self) -> None:
        if self._legacy is not None:
            self._legacy.close()
        if self._landmarker is not None:
            self._landmarker.close()


# 用于前端骨架叠加的连线定义
CONNECTIONS = [
    (L_SHOULDER, R_SHOULDER), (L_SHOULDER, L_ELBOW), (L_ELBOW, L_WRIST),
    (R_SHOULDER, R_ELBOW), (R_ELBOW, R_WRIST), (L_SHOULDER, L_HIP),
    (R_SHOULDER, R_HIP), (L_HIP, R_HIP), (L_HIP, L_KNEE),
    (L_KNEE, L_ANKLE), (R_HIP, R_KNEE), (R_KNEE, R_ANKLE),
]


def draw_overlay(frame, landmarks, metrics: FrameMetrics, show_skeleton: bool = True, mirror: bool = True):
    """在 BGR 帧上绘制骨架、角度与姿态提示。"""
    import cv2  # noqa: PLC0415

    h, w = frame.shape[:2]
    if landmarks is not None and show_skeleton:
        pts = [(int(p.x * w), int(p.y * h)) for p in landmarks]
        good = metrics.form_score >= 70
        line_color = (80, 200, 120) if good else (90, 140, 255)
        for a, b in CONNECTIONS:
            if a < len(pts) and b < len(pts):
                cv2.line(frame, pts[a], pts[b], line_color, 3, cv2.LINE_AA)
        for x, y in pts:
            cv2.circle(frame, (x, y), 4, (255, 255, 255), -1, cv2.LINE_AA)
        if metrics.angle is not None:
            cv2.putText(frame, f"角度 {metrics.angle:.0f} deg", (20, h - 24),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2, cv2.LINE_AA)
    if mirror:
        frame = cv2.flip(frame, 1)
    return frame


def synthesize_pose(phase: float, exercise: str = "squat") -> List[Point]:
    """生成演示用的模拟关键点（仅用于无摄像头预览与流水线自检）。"""
    s = (math.sin(phase) + 1.0) / 2.0  # 0..1
    if exercise in ("squat", "plank", "jumping_jack"):
        dy = 0.16 * s if exercise == "squat" else 0.0
        spread = 0.16 * s if exercise == "jumping_jack" else 0.0
        arm_y = 0.30 - 0.28 * s if exercise == "jumping_jack" else 0.40
        arm_x = 0.09 + 0.32 * s if exercise == "jumping_jack" else 0.10
        return [
            (0, 0), (0, 0), (0, 0), (0, 0), (0, 0), (0, 0), (0, 0), (0, 0),
            (0, 0), (0, 0), (0, 0),
            (0.42, 0.30 + dy), (0.58, 0.30 + dy),
            (0.42 - arm_x * 0.5, arm_y + dy * 0.5), (0.58 + arm_x * 0.5, arm_y + dy * 0.5),
            (0.42 - arm_x, arm_y + dy * 0.4), (0.58 + arm_x, arm_y + dy * 0.4),
            (0, 0), (0, 0), (0, 0), (0, 0), (0, 0), (0, 0),
            (0.44, 0.56 + dy), (0.56, 0.56 + dy),
            (0.44 - spread * 0.3 - 0.04 * (dy / 0.16), 0.74 + dy * 0.25),
            (0.56 + spread * 0.3 + 0.04 * (dy / 0.16), 0.74 + dy * 0.25),
            (0.44 - spread, 0.92), (0.56 + spread, 0.92),
        ] + [(0, 0)] * 4
    # pushup: 用俯视简化坐标模拟屈肘
    bend = 0.10 * s
    return [
        (0, 0), (0, 0), (0, 0), (0, 0), (0, 0), (0, 0), (0, 0), (0, 0),
        (0, 0), (0, 0), (0, 0),
        (0.42, 0.34), (0.58, 0.34),
        (0.36, 0.52 + bend), (0.64, 0.52 + bend),
        (0.36, 0.72), (0.64, 0.72),
        (0, 0), (0, 0), (0, 0), (0, 0), (0, 0), (0, 0),
        (0.44, 0.46), (0.56, 0.46),
        (0.44, 0.62), (0.56, 0.62),
        (0.44, 0.80), (0.56, 0.80),
    ] + [(0, 0)] * 4
