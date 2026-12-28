"""Self-contained dark mobile-first Progressive Web App (PWA) served by KamuRadar REST API."""

from __future__ import annotations

import json

from kamuradar import __version__


PWA_ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#0f172a"/>
      <stop offset="100%" stop-color="#1e293b"/>
    </linearGradient>
    <linearGradient id="ring" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#10b981"/>
      <stop offset="100%" stop-color="#38bdf8"/>
    </linearGradient>
  </defs>
  <rect width="128" height="128" rx="28" fill="url(#bg)"/>
  <circle cx="64" cy="64" r="42" fill="none" stroke="url(#ring)" stroke-width="6" opacity="0.9"/>
  <circle cx="64" cy="64" r="26" fill="none" stroke="#38bdf8" stroke-width="4" opacity="0.55"/>
  <path d="M64 64 L94 40" stroke="#10b981" stroke-width="6" stroke-linecap="round"/>
  <circle cx="64" cy="64" r="8" fill="#10b981"/>
</svg>
"""

PWA_MANIFEST_JSON = json.dumps(
    {
        "name": "KamuRadar — Kamu İlan Takip",
        "short_name": "KamuRadar",
        "description": "Türkiye kamu alım ilanları, kesin uygunluk kontrolü ve evrak takibi",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#0b1120",
        "theme_color": "#0f172a",
        "icons": [
            {
                "src": "/icon.svg",
                "sizes": "any",
                "type": "image/svg+xml",
                "purpose": "any maskable",
            }
        ],
    },
    ensure_ascii=False,
    indent=2,
)

PWA_SW_JS = f"""const CACHE_NAME = 'kamuradar-pwa-v{__version__}';
const SHELL = ['/', '/manifest.json', '/icon.svg'];

self.addEventListener('install', (event) => {{
  event.waitUntil(caches.open(CACHE_NAME).then((c) => c.addAll(SHELL)).catch(() => {{}}));
  self.skipWaiting();
}});

self.addEventListener('activate', (event) => {{
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
}});

self.addEventListener('fetch', (event) => {{
  const url = new URL(event.request.url);
  if (url.pathname.startsWith('/api/')) {{
    event.respondWith(fetch(event.request));
    return;
  }}
  event.respondWith(
    fetch(event.request).catch(() => caches.match(event.request))
  );
}});
"""

PWA_INDEX_HTML = f"""<!doctype html>
<html lang="tr">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
  <meta name="theme-color" content="#0f172a" />
  <meta name="apple-mobile-web-app-capable" content="yes" />
  <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent" />
  <link rel="manifest" href="/manifest.json" />
  <link rel="icon" type="image/svg+xml" href="/icon.svg" />
  <title>KamuRadar Mobil • v{__version__}</title>
  <style>
    :root {{
      --bg: #0b1120;
      --surface: #111827;
      --card: #1e293b;
      --border: #334155;
      --text: #f1f5f9;
      --muted: #94a3b8;
      --emerald: #10b981;
      --sky: #38bdf8;
      --amber: #f59e0b;
      --red: #ef4444;
      --radius: 14px;
    }}
    * {{ box-sizing: border-box; -webkit-tap-highlight-color: transparent; }}
    body {{
      margin: 0; background: var(--bg); color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
      line-height: 1.45; padding-bottom: 48px;
    }}
    .wrap {{ max-width: 780px; margin: 0 auto; padding: 14px; }}
    header {{
      display: flex; align-items: center; justify-content: space-between; gap: 10px;
      background: var(--surface); border: 1px solid var(--border);
      border-radius: var(--radius); padding: 12px 14px; position: sticky; top: 8px; z-index: 20;
      backdrop-filter: blur(8px);
    }}
    .brand {{ display: flex; align-items: center; gap: 10px; }}
    .brand img {{ width: 32px; height: 32px; border-radius: 8px; }}
    .brand h1 {{ margin: 0; font-size: 17px; letter-spacing: 0.2px; }}
    .brand small {{ color: var(--muted); font-size: 12px; display: block; }}
    .btn {{
      border: 1px solid var(--border); background: var(--card); color: var(--text);
      padding: 8px 12px; border-radius: 10px; font-weight: 600; font-size: 13px;
      cursor: pointer; transition: opacity .15s;
    }}
    .btn:active {{ opacity: .75; }}
    .btn-primary {{ background: #2563eb; border-color: #3b82f6; color: #fff; }}
    .btn-emerald {{ background: #059669; border-color: #10b981; color: #fff; }}
    .btn-amber {{ background: #b45309; border-color: #f59e0b; color: #fff; }}
    .btn-danger {{ background: #991b1b; border-color: #ef4444; color: #fff; }}
    .stats {{
      display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin: 12px 0;
    }}
    .stat {{
      background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
      padding: 10px 8px; text-align: center;
    }}
    .stat b {{ display: block; font-size: 20px; }}
    .stat span {{ font-size: 11px; color: var(--muted); }}
    .stat.ok b {{ color: var(--emerald); }}
    .stat.warn b {{ color: var(--amber); }}
    .stat.sky b {{ color: var(--sky); }}
    .alert-box {{
      background: #422006; border: 1px solid #d97706; border-radius: 12px;
      padding: 10px 12px; margin-bottom: 12px; font-size: 13px;
    }}
    .alert-box h3 {{ margin: 0 0 6px 0; font-size: 14px; color: #fcd34d; display: flex; justify-content: space-between; align-items: center; }}
    .alert-item {{ padding: 6px 0; border-top: 1px solid rgba(251, 191, 36, 0.25); }}
    .alert-item a {{ color: #fde68a; text-decoration: none; font-weight: 600; }}
    .search-row {{ display: flex; gap: 8px; margin-bottom: 10px; }}
    input[type="search"], input[type="text"], input[type="password"] {{
      width: 100%; background: var(--surface); color: var(--text);
      border: 1px solid var(--border); border-radius: 10px; padding: 10px 12px;
      font-size: 14px; outline: none;
    }}
    input:focus {{ border-color: var(--sky); }}
    .chips {{ display: flex; gap: 6px; overflow-x: auto; padding-bottom: 8px; margin-bottom: 8px; }}
    .chip {{
      white-space: nowrap; border: 1px solid var(--border); background: var(--surface);
      color: var(--muted); padding: 7px 12px; border-radius: 999px; font-size: 13px;
      font-weight: 600; cursor: pointer;
    }}
    .chip.active {{ background: #1d4ed8; border-color: #3b82f6; color: #fff; }}
    .job-card {{
      background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius);
      padding: 13px; margin-bottom: 10px; cursor: pointer;
    }}
    .job-card:hover {{ border-color: #475569; }}
    .job-top {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 6px; }}
    .pill {{
      display: inline-block; padding: 3px 9px; border-radius: 999px; font-size: 11px; font-weight: 700;
    }}
    .pill-ok {{ background: #064e3b; color: #6ee7b7; border: 1px solid #059669; }}
    .pill-no {{ background: #3f1d2b; color: #fda4af; border: 1px solid #be123c; }}
    .pill-warn {{ background: #422006; color: #fcd34d; border: 1px solid #d97706; }}
    .pill-muted {{ background: #1e293b; color: #cbd5e1; border: 1px solid #334155; }}
    .job-inst {{ color: var(--sky); font-size: 12px; font-weight: 600; margin-bottom: 2px; }}
    .job-title {{ font-size: 15px; font-weight: 700; margin: 0 0 8px 0; }}
    .badges {{ display: flex; flex-wrap: wrap; gap: 5px; margin-top: 6px; }}
    .badge {{
      font-size: 11px; padding: 2px 8px; border-radius: 6px;
      background: #0f172a; border: 1px solid #334155; color: #cbd5e1;
    }}
    .badge.good {{ border-color: #059669; color: #6ee7b7; }}
    .badge.caution {{ border-color: #d97706; color: #fcd34d; }}
    .meta {{ font-size: 12px; color: var(--muted); display: flex; justify-content: space-between; margin-top: 8px; }}
    /* Modal Drawer */
    .modal-bg {{
      position: fixed; inset: 0; background: rgba(2, 6, 23, 0.78);
      display: none; align-items: flex-end; justify-content: center; z-index: 50;
    }}
    .modal-bg.open {{ display: flex; }}
    .modal {{
      background: var(--surface); border-top: 1px solid var(--border);
      border-radius: 18px 18px 0 0; width: 100%; max-width: 780px;
      max-height: 90vh; overflow-y: auto; padding: 16px;
    }}
    .modal-head {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; }}
    .checks-grid {{ display: grid; grid-template-columns: repeat(2, 1fr); gap: 6px; margin: 10px 0; }}
    .check-row {{
      background: #0f172a; border: 1px solid var(--border); border-radius: 8px;
      padding: 6px 8px; font-size: 12px; display: flex; justify-content: space-between;
    }}
    .check-row.pass {{ border-color: #065f46; color: #6ee7b7; }}
    .check-row.fail {{ border-color: #991b1b; color: #fca5a5; }}
    .actions {{ display: flex; flex-wrap: wrap; gap: 8px; margin: 12px 0; }}
    .doc-item {{ display: flex; align-items: center; gap: 8px; padding: 6px 0; font-size: 13px; border-bottom: 1px solid #1e293b; }}
    .chat-box {{ background: #0f172a; border: 1px solid var(--border); border-radius: 10px; padding: 10px; margin-top: 12px; }}
    .chat-ans {{ margin-top: 8px; font-size: 13px; white-space: pre-wrap; color: #e2e8f0; }}
    .auth-box {{
      background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius);
      padding: 20px; margin: 28px auto; max-width: 420px; text-align: center;
    }}
    .toast {{
      position: fixed; bottom: 16px; left: 50%; transform: translateX(-50%);
      background: #1e293b; border: 1px solid var(--sky); color: #fff;
      padding: 10px 16px; border-radius: 999px; font-size: 13px; font-weight: 600;
      display: none; z-index: 80;
    }}
    @media (max-width: 480px) {{
      .stats {{ grid-template-columns: repeat(2, 1fr); }}
      .checks-grid {{ grid-template-columns: 1fr; }}
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <div class="brand">
        <img src="/icon.svg" alt="KamuRadar" />
        <div>
          <h1>KamuRadar Mobil</h1>
          <small id="hdrStatus">v{__version__} • Yerel Ağ Bağlantısı</small>
        </div>
      </div>
      <div style="display:flex;gap:6px;">
        <button class="btn btn-primary" id="scanBtn" onclick="triggerScan()">Şimdi Tara</button>
      </div>
    </header>

    <div id="authPanel" class="auth-box" style="display:none;">
      <h2 style="margin-top:0;">Erişim Token'ı Gerekli</h2>
      <p style="color:var(--muted);font-size:13px;">KamuRadar Ayarlar → Mobil API bölümünde tanımlı Bearer Token'ı girin.</p>
      <input type="password" id="tokenInput" placeholder="Bearer Token" />
      <button class="btn btn-primary" style="width:100%;margin-top:10px;" onclick="saveToken()">Bağlan</button>
    </div>

    <main id="appMain">
      <div class="stats">
        <div class="stat"><b id="stTotal">-</b><span>Aktif İlan</span></div>
        <div class="stat ok"><b id="stUygun">-</b><span>Başvurabilirsin</span></div>
        <div class="stat sky"><b id="stFav">-</b><span>Favori</span></div>
        <div class="stat warn"><b id="stFollow">-</b><span>Takip Uyarısı</span></div>
      </div>

      <div id="followupsBox" class="alert-box" style="display:none;">
        <h3>
          <span>Takip Ettiğin İlanlarda Yeni Duyuru!</span>
          <button class="btn" style="padding:4px 8px;font-size:11px;" onclick="markFollowupsSeen()">Okundu</button>
        </h3>
        <div id="followupsList"></div>
      </div>

      <div class="search-row">
        <input type="search" id="searchInput" placeholder="Kurum, pozisyon veya şehir ara..." oninput="debouncedLoad()" />
      </div>

      <div class="chips" id="filterChips">
        <button class="chip active" data-filter="all" onclick="setFilter('all', this)">Tümü</button>
        <button class="chip" data-filter="uygun" onclick="setFilter('uygun', this)">Başvurabilirsin</button>
        <button class="chip" data-filter="favori" onclick="setFilter('favori', this)">Favoriler</button>
        <button class="chip" data-filter="basvuruldu" onclick="setFilter('basvuruldu', this)">Başvurduklarım</button>
        <button class="chip" data-filter="kontrol_et" onclick="setFilter('kontrol_et', this)">Metin Eksik</button>
      </div>

      <div id="jobsList"></div>
    </main>
  </div>

  <div class="modal-bg" id="detailModal" onclick="if(event.target===this)closeModal()">
    <div class="modal" id="detailContent"></div>
  </div>
  <div class="toast" id="toast"></div>

  <script>
    const CHECK_LABELS = {{
      education_ok: 'Eğitim Düzeyi',
      department_ok: 'Bölüm / Nitelik',
      kpss_ok: 'KPSS Puanı',
      age_ok: 'Yaş Şartı',
      yds_ales_ok: 'YDS / ALES',
      special_conditions_ok: 'Özel Şartlar',
      city_ok: 'Şehir Tercihi'
    }};
    let currentFilter = 'all';
    let searchTimer = null;
    let currentJob = null;

    if ('serviceWorker' in navigator) {{
      navigator.serviceWorker.register('/sw.js').catch(() => {{}});
    }}

    function getToken() {{ return localStorage.getItem('kamuradar_token') || ''; }}
    function saveToken() {{
      localStorage.setItem('kamuradar_token', document.getElementById('tokenInput').value.trim());
      document.getElementById('authPanel').style.display = 'none';
      document.getElementById('appMain').style.display = 'block';
      refreshAll();
    }}

    function showToast(msg) {{
      const t = document.getElementById('toast');
      t.textContent = msg;
      t.style.display = 'block';
      setTimeout(() => t.style.display = 'none', 3200);
    }}

    async function apiFetch(url, opts = {{}}) {{
      const headers = Object.assign({{'Content-Type': 'application/json'}}, opts.headers || {{}});
      const tok = getToken();
      if (tok) headers['Authorization'] = 'Bearer ' + tok;
      const r = await fetch(url, Object.assign({{}}, opts, {{headers}}));
      if (r.status === 401) {{
        document.getElementById('authPanel').style.display = 'block';
        document.getElementById('appMain').style.display = 'none';
        throw new Error('AUTH_REQUIRED');
      }}
      return r.json();
    }}

    function esc(s) {{
      return String(s || '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
    }}

    function verdictBadge(v) {{
      if (v === 'uygun') return '<span class="pill pill-ok">Başvurabilirsin</span>';
      if (v === 'uygun_degil') return '<span class="pill pill-no">Uygun Değil</span>';
      if (v === 'kontrol_et') return '<span class="pill pill-warn">Metin Eksik</span>';
      return '<span class="pill pill-muted">Bekliyor</span>';
    }}

    function renderSummaryBadges(ana) {{
      if (!ana) return '';
      const out = [];
      if (ana.interview_status === 'yok') out.push('<span class="badge good">Mülakatsız</span>');
      else if (ana.interview_status === 'var') out.push('<span class="badge caution">Mülakatlı</span>');
      if (ana.quota_count) out.push('<span class="badge">' + esc(ana.quota_count) + '</span>');
      if (ana.salary_or_contract) out.push('<span class="badge">' + esc(ana.salary_or_contract) + '</span>');
      if (ana.application_channel) out.push('<span class="badge">' + esc(ana.application_channel) + '</span>');
      return out.length ? '<div class="badges">' + out.join('') + '</div>' : '';
    }}

    async function refreshAll() {{
      try {{
        const [stats, fups] = await Promise.all([
          apiFetch('/api/stats'),
          apiFetch('/api/followups?unseen_only=true')
        ]);
        document.getElementById('stTotal').textContent = stats.total ?? 0;
        document.getElementById('stUygun').textContent = stats.uygun ?? 0;
        document.getElementById('stFav').textContent = stats.favori ?? 0;
        document.getElementById('stFollow').textContent = stats.unseen_followups ?? 0;
        document.getElementById('hdrStatus').textContent = 'Bağlı • ' + (stats.uygun ?? 0) + ' başvurabilir ilan';

        const box = document.getElementById('followupsBox');
        if (fups.items && fups.items.length > 0) {{
          box.style.display = 'block';
          document.getElementById('followupsList').innerHTML = fups.items.slice(0, 5).map(f => `
            <div class="alert-item">
              <a href="${{esc(f.url)}}" target="_blank" rel="noopener">[${{esc(f.alert_type_label)}}] ${{esc(f.title)}}</a>
              <div style="color:#fde68a;opacity:.8;font-size:11px;">İlgili ilan: ${{esc(f.job_institution)}} — ${{esc(f.job_title)}}</div>
            </div>
          `).join('');
        }} else {{
          box.style.display = 'none';
        }}
        await loadJobs();
      }} catch (e) {{
        if (e.message !== 'AUTH_REQUIRED') showToast('Bağlantı hatası: ' + e.message);
      }}
    }}

    async function markFollowupsSeen() {{
      await apiFetch('/api/followups/seen', {{method: 'POST', body: '{{}}'}});
      refreshAll();
    }}

    function setFilter(f, btn) {{
      currentFilter = f;
      document.querySelectorAll('#filterChips .chip').forEach(c => c.classList.remove('active'));
      btn.classList.add('active');
      loadJobs();
    }}

    function debouncedLoad() {{
      clearTimeout(searchTimer);
      searchTimer = setTimeout(loadJobs, 220);
    }}

    async function loadJobs() {{
      const q = document.getElementById('searchInput').value.trim();
      const params = new URLSearchParams({{limit: '120'}});
      if (q) params.set('search', q);
      if (currentFilter === 'uygun' || currentFilter === 'kontrol_et') params.set('verdict', currentFilter);
      if (currentFilter === 'favori' || currentFilter === 'basvuruldu') {{
        params.set('status', currentFilter);
        if (currentFilter === 'basvuruldu') params.set('active_only', 'false');
      }}
      const data = await apiFetch('/api/jobs?' + params.toString());
      const list = document.getElementById('jobsList');
      if (!data.items || !data.items.length) {{
        list.innerHTML = '<div style="text-align:center;color:var(--muted);padding:32px;">Bu filtreye uyan aktif ilan bulunamadı.</div>';
        return;
      }}
      list.innerHTML = data.items.map(item => {{
        const j = item.job, a = item.analysis || {{}};
        return `
          <div class="job-card" onclick="openJob(${{j.id}})">
            <div class="job-top">
              ${{verdictBadge(a.verdict)}}
              <span style="font-size:12px;color:var(--muted);">${{esc(j.deadline || j.deadline_iso || 'Tarih metinde')}}</span>
            </div>
            <div class="job-inst">${{esc(j.institution || j.source)}}</div>
            <div class="job-title">${{esc(j.title)}}</div>
            ${{renderSummaryBadges(a)}}
            <div class="meta">
              <span>${{esc(j.city || 'Türkiye Geneli')}}</span>
              <span>${{j.user_status === 'favori' ? '★ Favori' : j.user_status === 'basvuruldu' ? '✓ Başvuruldu' : esc(j.source)}}</span>
            </div>
          </div>`;
      }}).join('');
    }}

    async function openJob(jobId) {{
      const data = await apiFetch('/api/jobs/' + jobId);
      currentJob = data;
      const j = data.job, a = data.analysis || {{}};
      const checks = a.checks || {{}};
      const checkHtml = Object.keys(CHECK_LABELS).filter(k => k in checks).map(k => `
        <div class="check-row ${{checks[k] ? 'pass' : 'fail'}}">
          <span>${{CHECK_LABELS[k]}}</span><b>${{checks[k] ? '✓ Uygun' : '✗ Engel'}}</b>
        </div>
      `).join('');

      const checklist = j.checklist || [];
      const docsHtml = checklist.length ? checklist.map((c, idx) => `
        <label class="doc-item">
          <input type="checkbox" ${{c.done ? 'checked' : ''}} onchange="toggleDoc(${{j.id}}, ${{idx}}, this.checked)" />
          <span style="${{c.done ? 'text-decoration:line-through;color:var(--muted);' : ''}}">${{esc(c.text)}}</span>
        </label>
      `).join('') : '<div style="font-size:12px;color:var(--muted);">Bu ilan için otomatik çıkarılan evrak yok.</div>';

      document.getElementById('detailContent').innerHTML = `
        <div class="modal-head">
          <div>
            <div style="margin-bottom:6px;">${{verdictBadge(a.verdict)}}</div>
            <div class="job-inst">${{esc(j.institution)}}</div>
            <h2 style="margin:2px 0 6px 0;font-size:17px;">${{esc(j.title)}}</h2>
          </div>
          <button class="btn" onclick="closeModal()">✕</button>
        </div>
        ${{renderSummaryBadges(a)}}
        <p style="font-size:13px;color:#cbd5e1;margin:10px 0;">${{esc(a.summary || j.summary || '')}}</p>
        ${{a.evidence_quote ? `<blockquote style="margin:8px 0;padding:8px 10px;border-left:3px solid var(--emerald);background:#0f172a;font-size:12px;color:#a7f3d0;">"${{esc(a.evidence_quote)}}"</blockquote>` : ''}}
        ${{checkHtml ? `<div class="checks-grid">${{checkHtml}}</div>` : ''}}
        <div class="actions">
          <a class="btn btn-primary" href="${{esc(j.url)}}" target="_blank" rel="noopener" style="text-decoration:none;">Resmi İlanı Aç</a>
          <button class="btn btn-amber" onclick="setStatus(${{j.id}}, 'favori')">★ Favori</button>
          <button class="btn btn-emerald" onclick="setStatus(${{j.id}}, 'basvuruldu')">✓ Başvurdum</button>
          <button class="btn btn-danger" onclick="setStatus(${{j.id}}, 'gizli')">Gizle</button>
        </div>
        <h3 style="font-size:14px;margin:12px 0 6px 0;">Evrak Hazırlık Listesi</h3>
        <div>${{docsHtml}}</div>
        <div class="chat-box">
          <b style="font-size:13px;">İlana Sor (Yerel Ollama AI)</b>
          <div style="display:flex;gap:6px;margin-top:8px;">
            <input type="text" id="askInput" placeholder="Ör: Mülakat var mı? Hangi belgeler gerekli?" />
            <button class="btn btn-primary" onclick="askAi(${{j.id}})">Sor</button>
          </div>
          <div id="askAnswer" class="chat-ans"></div>
        </div>
      `;
      document.getElementById('detailModal').classList.add('open');
    }}

    function closeModal() {{ document.getElementById('detailModal').classList.remove('open'); }}

    async function setStatus(jobId, status) {{
      await apiFetch('/api/jobs/' + jobId, {{method: 'PATCH', body: JSON.stringify({{user_status: status}})}});
      showToast('Durum güncellendi: ' + status);
      if (status === 'gizli') closeModal();
      refreshAll();
    }}

    async function toggleDoc(jobId, idx, checked) {{
      if (!currentJob) return;
      const list = currentJob.job.checklist || [];
      if (list[idx]) list[idx].done = checked;
      await apiFetch('/api/jobs/' + jobId, {{method: 'PATCH', body: JSON.stringify({{checklist: list}})}});
      showToast('Evrak listesi kaydedildi');
    }}

    async function askAi(jobId) {{
      const inp = document.getElementById('askInput');
      const q = inp.value.trim();
      if (!q) return;
      const ans = document.getElementById('askAnswer');
      ans.textContent = 'Ollama yanıtlıyor...';
      try {{
        const res = await apiFetch('/api/jobs/' + jobId + '/ask', {{method: 'POST', body: JSON.stringify({{question: q}})}});
        ans.textContent = res.answer || res.error || 'Yanıt alınamadı.';
      }} catch (e) {{
        ans.textContent = 'Hata: ' + e.message;
      }}
    }}

    async function triggerScan() {{
      const btn = document.getElementById('scanBtn');
      btn.disabled = true;
      btn.textContent = 'Taranıyor...';
      try {{
        const res = await apiFetch('/api/scan', {{method: 'POST', body: JSON.stringify({{notify: true, limit: 30}})}});
        showToast('Tarama bitti: ' + (res.total_new || 0) + ' yeni, ' + (res.eligible_count || 0) + ' başvurabilir');
        refreshAll();
      }} catch (e) {{
        showToast('Tarama hatası: ' + e.message);
      }} finally {{
        btn.disabled = false;
        btn.textContent = 'Şimdi Tara';
      }}
    }}

    refreshAll();
  </script>
</body>
</html>
"""
