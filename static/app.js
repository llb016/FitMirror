const $ = (id) => document.getElementById(id);
const PHASE_TEXT = {
  ready: '准备', up: '撑起/站直', down: '下放/下蹲',
  closed: '并拢', open: '打开', holding: '保持中', warning: '姿势提醒',
  broken: '已中断',
};

let state = null;
let lastSpoken = '';
let lastReached = false;
let currentTab = null;
let seeking = false;
let lastEndedNotified = false;

const fmt = (sec) => {
  const s = Math.max(0, Math.floor(sec || 0));
  return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
};

async function post(payload) {
  const res = await fetch('/api/control', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || '操作失败');
  state = data;
  render();
  return data;
}

async function uploadVideo(file) {
  if (!file) return;
  toast(`正在上传并解析 ${file.name}…`);
  const form = new FormData();
  form.append('file', file);
  const res = await fetch('/api/upload', { method: 'POST', body: form });
  const data = await res.json();
  if (!res.ok) { toast(data.error || '上传失败'); return; }
  state = data;
  lastReached = false;
  render();
  toast(`已载入 ${data.video_name}，点击「开始训练」分析真实姿态`, true);
}

async function loadReports() {
  const [reportRes, historyRes] = await Promise.all([
    fetch('/api/report'), fetch('/api/history'),
  ]);
  const report = await reportRes.json();
  const { history } = await historyRes.json();
  renderReport(report, history);
  return { report, history };
}

function toast(text, good = false) {
  const el = $('toast');
  el.textContent = text;
  el.classList.toggle('good', good);
  el.classList.remove('hidden');
  clearTimeout(toast._timer);
  toast._timer = setTimeout(() => el.classList.add('hidden'), 3400);
}

function speak(text) {
  if (!$('voice-toggle').checked || !text || text === lastSpoken) return;
  lastSpoken = text;
  if ('speechSynthesis' in window) {
    window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text);
    u.lang = 'zh-CN';
    u.rate = 1.1;
    window.speechSynthesis.speak(u);
  }
}

function renderExercises() {
  const grid = $('exercise-grid');
  grid.innerHTML = '';
  Object.entries(state.exercises).forEach(([key, ex]) => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'exercise-btn' + (key === state.exercise ? ' active' : '');
    btn.innerHTML = `<strong>${ex.name}</strong><span>${ex.mode === 'rep' ? '次数计数' : '时长保持'}</span>`;
    btn.onclick = async () => {
      await post({ action: 'set_exercise', exercise: key });
      $('target-input').value = state.target;
      lastReached = false;
      render();
    };
    grid.appendChild(btn);
  });
  $('exercise-desc').textContent = state.exercises[state.exercise].description;
}

function renderRecordings() {
  const box = $('recordings-list');
  const items = state.recordings || [];
  const sig = items.map((r) => r.name + r.size_mb).join('|');
  if (renderRecordings._sig === sig) return;
  renderRecordings._sig = sig;
  if (!items.length) { box.classList.add('hidden'); return; }
  box.classList.remove('hidden');
  box.innerHTML = '<div style="color:var(--muted);margin-bottom:4px">已录制的演示视频</div>';
  items.slice(0, 5).forEach((r) => {
    const a = document.createElement('a');
    a.href = r.url;
    a.innerHTML = `<span>${r.name}</span><span>${r.size_mb} MB ↓</span>`;
    box.appendChild(a);
  });
}

function render() {
  if (!state) return;
  const exName = state.exercises[state.exercise].name;
  const m = state.metrics;
  const isHold = state.exercises[state.exercise].mode === 'hold';
  const isVideo = state.source === 'video';

  $('stage-title').textContent = `${exName}训练`;
  if (currentTab !== state.exercise) {
    currentTab = state.exercise;
    renderExercises();
  }

  const modePill = $('mode-pill');
  if (isVideo) {
    modePill.textContent = `真实视频分析${state.video_name ? ' · ' + state.video_name.slice(0, 18) : ' · 待上传'}`;
    modePill.className = 'pill demo';
  } else if (state.source === 'synthetic') {
    modePill.textContent = '模拟关键点模式';
    modePill.className = 'pill demo';
  } else {
    modePill.textContent = state.detector_error ? '模型未就绪'
      : state.detector_backend ? `实时检测 · ${state.detector_backend}` : '准备中';
    modePill.className = 'pill' + (state.detector_error ? ' error' : '');
  }

  // 输入源切换面板
  document.querySelectorAll('.source-tab').forEach((b) => {
    b.classList.toggle('active', b.dataset.source === state.source || (state.source === 'synthetic' && b.dataset.source === 'camera'));
  });
  $('camera-panel').classList.toggle('hidden', isVideo);
  $('video-panel').classList.toggle('hidden', !isVideo);

  $('phase-badge').textContent = PHASE_TEXT[m.phase] || m.phase;
  $('phase-badge').className = 'badge' + (m.cues && m.cues.length && m.form_score < 70 ? ' warn' : '');
  $('angle-badge').textContent = m.angle === null ? '角度 --°' : `角度 ${Math.round(m.angle)}°`;

  $('live-dot').classList.toggle('on', state.running);
  $('live-label').textContent = state.running
    ? (isVideo ? '视频逐帧分析中' : '正在检测')
    : (state.video_ended ? '视频播放完毕' : '已暂停 / 待开始');
  const fb = $('feedback-bar');
  fb.textContent = m.feedback || '保持动作规范';
  fb.className = 'feedback-bar' + (m.has_person ? (m.form_score >= 75 ? ' good' : ' warn') : '');

  const hint = $('blocking-hint');
  let hintTitle = '', hintText = '';
  if (isVideo && !state.video_name) {
    hintTitle = '上传一段真实动作视频';
    hintText = '点击「选择视频文件」或直接把 MP4 / MOV 拖到右侧上传区。Demo 模式会对视频逐帧运行 MediaPipe Pose，真实计数与纠错，不依赖摄像头。';
  } else if (state.detector_error) {
    hintTitle = '姿态模型未就绪';
    hintText = state.detector_error;
  } else if (state.camera_error && state.source === 'camera') {
    hintTitle = '摄像头不可用';
    hintText = state.camera_error;
  }
  if (hintTitle) {
    hint.classList.remove('hidden');
    $('blocking-title').textContent = hintTitle;
    $('blocking-text').textContent = hintText;
    $('hint-upload-btn').classList.toggle('hidden', !isVideo);
    $('switch-camera-btn').classList.toggle('hidden', isVideo);
    $('retry-btn').classList.toggle('hidden', isVideo);
  } else {
    hint.classList.add('hidden');
  }

  const current = isHold ? Math.round(m.hold_seconds) : m.reps;
  $('progress-text').textContent = `${current} / ${state.target}${isHold ? ' 秒' : ' 次'}`;
  $('progress-fill').style.width = `${Math.min(100, current / state.target * 100)}%`;

  $('m-reps').textContent = isHold ? `${m.hold_seconds}s` : m.reps;
  $('m-reps-label').textContent = isHold ? '累计标准时长' : '完成次数';
  $('m-good').textContent = isHold ? `${m.best_hold_seconds}s` : m.good_reps;
  $('m-score').textContent = m.form_score;
  $('m-time').textContent = `${Math.floor(state.elapsed)}s`;
  $('m-kcal').textContent = m.calories.toFixed(1);

  const cues = $('cues-list');
  cues.innerHTML = '';
  (m.cues && m.cues.length ? m.cues : ['开始训练后将在此显示实时姿态建议'])
    .forEach((c) => { const li = document.createElement('li'); li.textContent = c; cues.appendChild(li); });

  const startBtn = $('start-btn');
  startBtn.textContent = state.running ? (isVideo ? '暂停播放' : '暂停训练')
    : (m.reps > 0 || m.hold_seconds > 0 ? '继续训练' : '开始训练');
  startBtn.classList.toggle('paused', state.running);
  $('target-input').value = state.target;
  $('camera-select').value = String(state.camera);
  $('skeleton-toggle').checked = state.show_skeleton;
  $('mirror-toggle').checked = state.mirror;

  if (isVideo) {
    $('video-filename').textContent = state.video_name || '拖入或点击上传动作视频';
    $('video-current').textContent = fmt(state.video_pos);
    $('video-total').textContent = fmt(state.video_duration);
    $('video-seek').max = String(Math.max(1, state.video_duration || 1));
    if (!seeking) $('video-seek').value = String(state.video_pos || 0);
    $('loop-toggle').checked = state.video_loop;
    $('speed-select').value = String(state.playback_speed);
    $('record-btn').textContent = state.recording ? '■ 停止录制' : '● 录制带骨架视频';
    $('record-btn').classList.toggle('primary', state.recording);
    $('record-status').textContent = state.recording ? '录制中…' : '';
    renderRecordings();
    if (state.video_ended && !lastEndedNotified) {
      lastEndedNotified = true;
      toast('视频已播放完毕，可点击「重置」重播或勾选循环播放');
    }
    if (!state.video_ended) lastEndedNotified = false;
  }

  if (state.running && m.has_person) speak(m.cues && m.cues[0]);
  if (state.target_reached && !lastReached && state.running) {
    lastReached = true;
    toast(`恭喜！已完成 ${exName} 目标 🎉`, true);
    speak(`恭喜，已完成${exName}目标`);
  }
  if (!state.target_reached) lastReached = false;
}

function renderReport(report, history) {
  $('report-summary').innerHTML = `
    <div class="summary-item"><strong>${report.total_sessions}</strong><span>训练次数</span></div>
    <div class="summary-item"><strong>${report.total_reps}</strong><span>累计次数</span></div>
    <div class="summary-item"><strong>${Math.round(report.total_hold_seconds)}s</strong><span>累计保持</span></div>
    <div class="summary-item"><strong>${report.avg_form_score}</strong><span>平均评分</span></div>`;
  const body = $('history-body');
  body.innerHTML = '';
  if (!history.length) {
    body.innerHTML = '<tr><td colspan="5" class="empty">暂无训练记录，完成一次训练后点击「结束并保存」</td></tr>';
    return;
  }
  history.forEach((r) => {
    const rate = r.reps > 0 ? `${Math.round(r.good_reps / r.reps * 100)}%` : '—';
    const tr = document.createElement('tr');
    tr.innerHTML = `<td>${r.created_at.slice(5)}</td><td>${r.exercise_name}</td>
      <td>${r.reps > 0 ? r.reps + ' 次' : r.hold_seconds + 's'}</td>
      <td>${rate}</td><td>${r.form_score}</td>`;
    body.appendChild(tr);
  });
}

function bindEvents() {
  $('start-btn').onclick = async () => {
    if (!state) return;
    try { await post({ action: state.running ? 'pause' : 'start' }); } catch (e) { toast(e.message); }
  };
  $('reset-btn').onclick = () => { lastReached = false; post({ action: 'reset' }); };
  $('finish-btn').onclick = async () => {
    const data = await post({ action: 'finish' });
    if (data.saved === false) toast(data.reason);
    else { toast('训练已保存', true); loadReports(); }
  };
  $('target-input').onchange = async (e) => {
    await post({ action: 'set_target', target: Math.max(1, Math.min(200, parseInt(e.target.value, 10) || 20)) });
  };
  $('target-minus').onclick = () => post({ action: 'set_target', target: state.target - 1 });
  $('target-plus').onclick = () => post({ action: 'set_target', target: state.target + 1 });
  $('camera-select').onchange = (e) => post({ action: 'set_camera', camera: parseInt(e.target.value, 10) });
  $('switch-camera-btn').onclick = () => post({ action: 'set_camera', camera: (state.camera + 1) % 3 });
  $('retry-btn').onclick = () => post({ action: 'retry_camera' });
  $('skeleton-toggle').onchange = (e) => post({ action: 'toggle_skeleton', value: e.target.checked });
  $('mirror-toggle').onchange = (e) => post({ action: 'toggle_mirror', value: e.target.checked });

  // 输入源切换
  document.querySelectorAll('.source-tab').forEach((btn) => {
    btn.onclick = async () => {
      const src = btn.dataset.source;
      if (state.source === src) return;
      try {
        await post({ action: 'set_source', source: src });
        toast(src === 'video' ? '视频演示模式：上传或拖入动作视频即可真实分析' : '已切换到摄像头实时检测');
      } catch (e) { toast(e.message); }
    };
  });

  // 视频上传（点击 / 拖放 / 提示层按钮）
  const fileInput = $('video-file');
  const dropzone = $('dropzone');
  dropzone.onclick = () => fileInput.click();
  $('hint-upload-btn').onclick = () => fileInput.click();
  fileInput.onchange = (e) => uploadVideo(e.target.files[0]);
  ['dragenter', 'dragover'].forEach((evt) => dropzone.addEventListener(evt, (e) => {
    e.preventDefault(); dropzone.classList.add('dragover');
  }));
  ['dragleave', 'drop'].forEach((evt) => dropzone.addEventListener(evt, (e) => {
    e.preventDefault(); dropzone.classList.remove('dragover');
  }));
  dropzone.addEventListener('drop', (e) => uploadVideo(e.dataTransfer.files[0]));
  document.getElementById('video-wrap').addEventListener('dragover', (e) => e.preventDefault());
  document.getElementById('video-wrap').addEventListener('drop', (e) => {
    e.preventDefault();
    if (e.dataTransfer.files[0]) uploadVideo(e.dataTransfer.files[0]);
  });

  $('video-seek').addEventListener('pointerdown', () => { seeking = true; });
  $('video-seek').addEventListener('change', async (e) => {
    seeking = false;
    try { await post({ action: 'video_seek', seconds: parseFloat(e.target.value) }); } catch (err) { toast(err.message); }
  });
  $('loop-toggle').onchange = (e) => post({ action: 'video_loop', value: e.target.checked });
  $('speed-select').onchange = (e) => post({ action: 'playback_speed', value: parseFloat(e.target.value) });
  $('record-btn').onclick = async () => {
    try {
      const res = await post({ action: state.recording ? 'record_stop' : 'record_start' });
      toast(state.recording ? '已开始录制带骨架的演示视频（含中文提示条）' : `录制完成：${(state.recordings[0] || {}).name || '已保存'}`, true);
      if (!res.recording) renderRecordings();
    } catch (e) { toast(e.message); }
  };

  const loadPhonePair = async () => {
    try {
      const net = await fetch('/api/network').then((r) => r.json());
      $('phone-url').textContent = net.mobile_url;
      $('phone-http-url').textContent = net.http_mobile_url || net.mobile_url;
      $('phone-https-note').classList.toggle('hidden', !net.https_available);
      $('phone-http-note').classList.toggle('hidden', !net.https_available);
      $('phone-qr').innerHTML = net.qr
        ? `<img src="${net.qr}" alt="手机端连接二维码">`
        : '<span>无法生成二维码，请直接输入下方地址</span>';
    } catch (_) {
      $('phone-url').textContent = '获取地址失败';
    }
  };
  $('phone-btn').onclick = () => {
    $('phone-modal').classList.remove('hidden');
    loadPhonePair();
  };
  $('close-phone').onclick = () => $('phone-modal').classList.add('hidden');
  $('refresh-phone').onclick = loadPhonePair;
  $('shutdown-btn').onclick = async () => {
    if (!confirm('确定退出 FitMirror 吗？退出后手机端也将无法连接。')) return;
    try { await fetch('/api/shutdown', { method: 'POST' }); } catch (_) {}
    document.body.innerHTML = '<div style="display:grid;place-items:center;height:100vh;color:#69788f;font-size:16px">FitMirror 已退出，可关闭此窗口</div>';
  };

  $('guide-btn').onclick = () => $('guide-modal').classList.remove('hidden');
  $('close-guide').onclick = () => $('guide-modal').classList.add('hidden');
  $('got-it-btn').onclick = () => $('guide-modal').classList.add('hidden');
  $('demo-btn').onclick = async () => {
    await post({ action: 'set_source', source: 'video' });
    $('guide-modal').classList.add('hidden');
    toast('已切换为视频演示模式，上传真实动作视频即可逐帧分析');
  };

  $('export-btn').onclick = async () => {
    const { history } = await loadReports();
    if (!history.length) { toast('暂无可导出的记录'); return; }
    const rows = [['时间', '动作', '输入源', '视频文件', '次数', '标准次数', '保持秒数', '姿态评分', '估算千卡', '时长秒']];
    history.forEach((r) => rows.push([
      r.created_at, r.exercise_name, r.source || 'camera', r.video_name || '',
      r.reps, r.good_reps, r.hold_seconds, r.form_score, r.calories, r.duration_sec,
    ]));
    const csv = '\uFEFF' + rows.map((r) => r.join(',')).join('\n');
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }));
    a.download = 'FitMirror_训练记录.csv';
    a.click();
    URL.revokeObjectURL(a.href);
  };
  $('clear-btn').onclick = async () => {
    if (!confirm('确定清空全部训练记录吗？')) return;
    await fetch('/api/history', { method: 'DELETE' });
    loadReports();
    toast('记录已清空');
  };

  document.addEventListener('keydown', (e) => {
    if (['INPUT', 'SELECT', 'TEXTAREA'].includes(document.activeElement.tagName)) return;
    if (e.code === 'Space') { e.preventDefault(); $('start-btn').click(); }
    if (e.key === 'r' || e.key === 'R') $('reset-btn').click();
  });
}

let lastFeedReset = 0;
function resetFeed(id = 'feed', force = false) {
  const img = $(id);
  if (!img) return;
  const now = Date.now();
  if (!force && now - lastFeedReset < 1500) return;
  lastFeedReset = now;
  img.src = `/video_feed?t=${now}`;
}

async function init() {
  bindEvents();
  const feed = $('feed');
  if (feed) {
    feed.onerror = () => resetFeed('feed');
    resetFeed('feed', true);
  }
  try {
    const res = await fetch('/api/state');
    state = await res.json();
    render();
    await loadReports();
  } catch (e) {
    toast('无法连接后端服务，请确认 FitMirror 已启动');
  }
  setInterval(async () => {
    try {
      const res = await fetch('/api/state');
      state = await res.json();
      render();
      if (state.feed_idle_sec > 6) resetFeed('feed');
    } catch (_) { /* 轮询期间短暂断连忽略 */ }
  }, 400);
  setInterval(loadReports, 5000);
}

init();
