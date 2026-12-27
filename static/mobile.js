/* FitMirror 手机端 App 逻辑 */
const $ = (id) => document.getElementById(id);
let S = {};
let seeking = false;
let toastTimer = null;
let phoneStream = null;
let phoneSending = false;
let lastSpoken = '';
const fmt = (sec) => {
  const s = Math.max(0, Math.floor(sec || 0));
  return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
};

function toast(msg) {
  const el = $('m-toast');
  el.textContent = msg;
  el.classList.remove('hidden');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add('hidden'), 2600);
}
async function post(payload, timeout = 30000) {
  const res = await fetch('/api/control', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload), signal: AbortSignal.timeout(timeout),
  });
  const data = await res.json();
  if (data.error) throw new Error(data.error);
  return data;
}

function renderExercises() {
  const box = $('ex-scroll');
  const keys = Object.keys(S.exercises || {});
  if (box.children.length === keys.length && box.dataset.ex === S.exercise) return;
  box.dataset.ex = S.exercise;
  box.innerHTML = '';
  keys.forEach((k) => {
    const ex = S.exercises[k];
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'ex-chip' + (k === S.exercise ? ' active' : '');
    b.textContent = ex.name;
    b.onclick = async () => {
      try { S = await post({ action: 'set_exercise', exercise: k }); render(); } catch (e) { toast(e.message); }
    };
    box.appendChild(b);
  });
}

function render() {
  if (!S.exercises) return;
  const m = S.metrics || {};
  const mode = (S.exercises[S.exercise] || {}).mode;
  renderExercises();

  $('conn-badge').textContent = S.detector_error ? '姿态引擎异常' : '● 已连接电脑端';
  $('m-phase').textContent = S.running ? (m.phase || '检测中') : '待开始';
  $('m-angle').textContent = `角度 ${m.angle != null ? Math.round(m.angle) : '--'}°`;
  $('m-feedback').textContent = m.feedback || '';
  $('live-label').textContent = S.running ? (S.source === 'phone' && !S.phone_connected ? '等待手机画面' : '实时检测中') : '待机';
  $('live-dot').className = S.running ? 'on' : '';

  const cur = mode === 'hold' ? (m.hold_seconds || 0) : (m.reps || 0);
  const pct = Math.min(100, (cur / (S.target || 20)) * 100);
  $('m-progress-fill').style.width = `${pct}%`;
  $('m-progress-text').textContent = mode === 'hold'
    ? `${Math.floor(cur)}s / ${S.target}s` : `${m.reps || 0} / ${S.target}`;

  $('m-reps').textContent = m.reps || 0;
  $('m-good').textContent = m.good_reps || 0;
  $('m-score').textContent = Math.round(m.form_score ?? 100);
  $('m-time').textContent = `${Math.floor(S.elapsed || 0)}s`;
  $('m-kcal').textContent = (m.calories || 0).toFixed(1);

  const start = $('m-start');
  start.textContent = S.running ? '暂停' : '开始训练';
  start.classList.toggle('running', !!S.running);

  const cues = m.cues && m.cues.length ? m.cues : [m.feedback || '开始训练后显示实时姿态建议'];
  $('m-cues').innerHTML = cues.map((c) => `<li>${c}</li>`).join('');

  if ($('m-voice').checked && S.running && cues[0] && cues[0] !== lastSpoken && 'speechSynthesis' in window) {
    lastSpoken = cues[0];
    const u = new SpeechSynthesisUtterance(cues[0]);
    u.lang = 'zh-CN'; u.rate = 1.1;
    speechSynthesis.speak(u);
  }

  // 输入源高亮
  document.querySelectorAll('#source-strip button').forEach((b) => {
    b.classList.toggle('active', b.dataset.source === S.source);
  });
  $('video-panel').classList.toggle('hidden', S.source !== 'video');
  $('phone-panel').classList.toggle('hidden', S.source !== 'phone');
  $('video-filename').textContent = S.video_name || '';
  $('m-cur').textContent = fmt(S.video_pos);
  $('m-total').textContent = fmt(S.video_duration);
  if (!seeking && S.video_duration) $('m-seek').value = S.video_pos;
  $('m-record-status').textContent = S.recording ? '● 录制中' : '';

  // 设置同步
  if (document.activeElement !== $('m-target')) $('m-target').value = S.target;
  $('m-skeleton').checked = !!S.show_skeleton;
  $('m-mirror').checked = !!S.mirror;
  $('m-loop').checked = !!S.video_loop;

  // 阻塞提示（摄像头/模型不可用）
  const hint = $('m-hint');
  const issue = S.detector_error || (S.source === 'camera' && S.camera_error) || (S.source === 'video' && S.video_error);
  if (issue) {
    hint.classList.remove('hidden');
    $('hint-title').textContent = S.detector_error ? '姿态模型未就绪' : '输入源不可用';
    $('hint-text').textContent = issue;
  } else {
    hint.classList.add('hidden');
  }
}

async function loadReport() {
  try {
    const r = await fetch('/api/report').then((x) => x.json());
    $('m-summary').innerHTML = [
      ['训练次数', r.total_sessions], ['累计次数', r.total_reps],
      ['平板支撑(秒)', r.total_hold_seconds], ['平均评分', r.avg_form_score],
    ].map(([label, val]) => `<div class="sum-card"><strong>${val}</strong><span>${label}</span></div>`).join('');
    $('m-history').innerHTML = (r.recent || []).length
      ? r.recent.map((h) => `<div class="hist-item">
          <div><b>${h.exercise_name}</b><small>${h.created_at} · ${h.reps} 次${h.hold_seconds ? ` / ${h.hold_seconds}s` : ''}</small></div>
          <div class="hist-score"><strong>${Math.round(h.form_score)}</strong><span>评分</span></div>
        </div>`).join('')
      : '<div class="empty">暂无训练记录<br>完成一次训练后点击「保存」</div>';
  } catch (_) { /* 忽略短暂断连 */ }
}

async function uploadVideo(file) {
  if (!file) return;
  const fd = new FormData();
  fd.append('file', file);
  toast('正在载入视频…');
  try {
    const res = await fetch('/api/upload', { method: 'POST', body: fd });
    const d = await res.json();
    if (!res.ok || d.error) throw new Error(d.error || '上传失败');
    S = d; render();
    toast(`已载入 ${S.video_name}，点击「开始训练」分析`);
  } catch (e) { toast(e.message); }
}

async function stopPhoneCamera() {
  if (phoneStream) {
    phoneStream.getTracks().forEach((t) => t.stop());
    phoneStream = null;
  }
}

async function startPhoneCamera() {
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    toast('需 HTTPS 才能调用实时摄像头，请点上方「切换到 HTTPS」或用「拍/选视频」');
    return;
  }
  try {
    stopPhoneCamera();
    phoneStream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: 'user', width: { ideal: 640 }, height: { ideal: 480 } }, audio: false,
    });
    const video = document.createElement('video');
    video.srcObject = phoneStream;
    video.muted = true; video.playsInline = true;
    await video.play();
    const canvas = document.createElement('canvas');
    canvas.width = video.videoWidth || 640;
    canvas.height = video.videoHeight || 480;
    const ctx = canvas.getContext('2d');
    toast('手机摄像头已接入，点「开始训练」');
    const pump = async () => {
      if (!phoneStream || S.source !== 'phone') { stopPhoneCamera(); return; }
      if (!phoneSending) {
        phoneSending = true;
        try {
          ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
          const jpg = canvas.toDataURL('image/jpeg', 0.6);
          await fetch('/api/phone_frame', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ image: jpg }), signal: AbortSignal.timeout(4000),
          });
        } catch (_) { /* 单帧失败忽略 */ }
        phoneSending = false;
      }
      setTimeout(pump, 140);
    };
    pump();
  } catch (e) { toast('无法开启摄像头：' + e.message); }
}

function bindEvents() {
  document.querySelectorAll('.tab').forEach((t) => {
    t.onclick = () => {
      document.querySelectorAll('.tab').forEach((x) => x.classList.remove('active'));
      document.querySelectorAll('.page').forEach((x) => x.classList.remove('active'));
      t.classList.add('active');
      $('page-' + t.dataset.tab).classList.add('active');
      if (t.dataset.tab === 'report') loadReport();
    };
  });

  $('m-start').onclick = async () => {
    try {
      if (S.source === 'phone' && !phoneStream && S.running === false) await startPhoneCamera();
      S = await post({ action: S.running ? 'pause' : 'start' });
      render();
    } catch (e) { toast(e.message); }
  };
  $('m-reset').onclick = async () => { try { S = await post({ action: 'reset' }); render(); toast('已重置'); } catch (e) { toast(e.message); } };
  $('m-finish').onclick = async () => {
    try {
      const r = await post({ action: 'finish' });
      S = r; render(); loadReport();
      toast(r.saved ? '训练记录已保存' : (r.reason || '暂无有效训练数据'));
    } catch (e) { toast(e.message); }
  };

  document.querySelectorAll('#source-strip button').forEach((b) => {
    b.onclick = async () => {
      try {
        if (b.dataset.source !== 'phone') stopPhoneCamera();
        S = await post({ action: 'set_source', source: b.dataset.source });
        render();
        if (b.dataset.source === 'phone') {
          if (window.isSecureContext) await startPhoneCamera();
          else toast('请点上方切换到 HTTPS 开启手机实时摄像头，或用「拍/选视频」');
        } else if (b.dataset.source === 'video') {
          toast('点击下方按钮拍摄或选择动作视频');
        }
      } catch (e) { toast(e.message); }
    };
  });

  $('m-pick').onclick = () => $('m-file').click();
  $('m-file').onchange = (e) => { uploadVideo(e.target.files[0]); e.target.value = ''; };
  $('hint-upload').onclick = async () => {
    try { S = await post({ action: 'set_source', source: 'video' }); render(); } catch (_) {}
    $('m-file').click();
  };
  $('hint-retry').onclick = async () => {
    try { S = await post({ action: 'retry_camera' }); render(); } catch (e) { toast(e.message); }
  };
  $('m-phone-start').onclick = startPhoneCamera;
  $('m-seek').addEventListener('pointerdown', () => { seeking = true; });
  $('m-seek').addEventListener('change', async (e) => {
    seeking = false;
    try { S = await post({ action: 'video_seek', seconds: parseFloat(e.target.value) }); render(); } catch (err) { toast(err.message); }
  });
  $('m-record').onclick = async () => {
    try {
      S = await post({ action: S.recording ? 'record_stop' : 'record_start' });
      render();
      toast(S.recording ? '已开始录制带骨架视频' : '录制完成，已保存到电脑端');
    } catch (e) { toast(e.message); }
  };

  const setTarget = async (v) => {
    try { S = await post({ action: 'set_target', target: v }); render(); } catch (e) { toast(e.message); }
  };
  $('m-target-minus').onclick = () => setTarget((parseInt($('m-target').value, 10) || 20) - 1);
  $('m-target-plus').onclick = () => setTarget((parseInt($('m-target').value, 10) || 20) + 1);
  $('m-target').onchange = (e) => setTarget(parseInt(e.target.value, 10) || 20);
  $('m-skeleton').onchange = (e) => post({ action: 'toggle_skeleton', value: e.target.checked });
  $('m-mirror').onchange = (e) => post({ action: 'toggle_mirror', value: e.target.checked });
  $('m-loop').onchange = (e) => post({ action: 'video_loop', value: e.target.checked });

  $('m-export').onclick = async () => {
    const { history } = await fetch('/api/history').then((r) => r.json());
    if (!history.length) { toast('暂无可导出的记录'); return; }
    const rows = [['时间', '动作', '次数', '标准次数', '保持秒数', '姿态评分', '估算千卡', '时长秒']];
    history.forEach((r) => rows.push([r.created_at, r.exercise_name, r.reps, r.good_reps,
      r.hold_seconds, r.form_score, r.calories, r.duration_sec]));
    const csv = '\uFEFF' + rows.map((r) => r.join(',')).join('\n');
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }));
    a.download = 'FitMirror_训练记录.csv'; a.click();
    URL.revokeObjectURL(a.href);
  };
  $('m-clear').onclick = async () => {
    if (!confirm('确定清空全部训练记录吗？')) return;
    await fetch('/api/history', { method: 'DELETE' });
    loadReport(); toast('记录已清空');
  };

  const refreshNet = async () => {
    try {
      const n = await fetch('/api/network').then((r) => r.json());
      $('m-url').textContent = `${n.mobile_url}   （端口 ${n.port}）`;
    } catch (_) { $('m-url').textContent = '无法获取连接地址'; }
  };
  $('m-refresh-net').onclick = refreshNet;
  refreshNet();

  $('m-help').onclick = () => $('m-guide').classList.remove('hidden');
  $('m-guide-close').onclick = () => $('m-guide').classList.add('hidden');
}

async function checkSecure() {
  if (window.isSecureContext) return;
  try {
    const net = await fetch('/api/network').then((r) => r.json());
    if (!net.secure_mobile_url) return;
    const link = $('secure-link');
    if (link) {
      link.href = net.secure_mobile_url.replace(/\/\/[^/]+/, `//${location.hostname}:${net.https_port}`);
      $('secure-banner').classList.remove('hidden');
    }
  } catch (_) { /* 忽略 */ }
}

let lastFeedReset = 0;
function resetFeed(force = false) {
  const img = $('feed');
  if (!img) return;
  const now = Date.now();
  if (!force && now - lastFeedReset < 1500) return;
  lastFeedReset = now;
  img.src = `/video_feed?t=${now}`;
}

async function init() {
  bindEvents();
  checkSecure();
  const feed = $('feed');
  if (feed) { feed.onerror = () => resetFeed(); resetFeed(true); }
  try {
    S = await fetch('/api/state').then((r) => r.json());
    render();
    await loadReport();
  } catch (_) { toast('无法连接电脑端服务，请确认 FitMirror 已启动'); }
  setInterval(async () => {
    try {
      S = await fetch('/api/state').then((r) => r.json());
      render();
      if (S.feed_idle_sec > 6) resetFeed();
    } catch (_) { /* 短暂断连忽略 */ }
  }, 400);
  setInterval(loadReport, 6000);

  if ('serviceWorker' in navigator && window.isSecureContext) {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
  }
}
init();
