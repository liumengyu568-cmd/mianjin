(() => {
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const STATUS = { scraped: "已抓取", ocr_done: "已 OCR", canonical: "规范原文", chunked: "已切块", validated: "已校验",
    consolidated: "已整理", indexed: "已入库", archived: "已归档", review: "待人工", error: "出错" };
  const api = async (url, opt) => {
    const r = await fetch(url, opt);
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || `HTTP ${r.status}`);
    return d;
  };
  const post = (url, body) => api(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

  // tabs
  const showTab = (name) => {
    document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === name));
    document.querySelectorAll(".pane").forEach((p) => (p.hidden = p.id !== "pane-" + name));
    if (name === "results") loadPosts();
  };
  document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => showTab(t.dataset.tab)));

  // stats + config
  let cfg = null;
  function renderStats(status) {
    const total = Object.values(status).reduce((a, b) => a + b, 0);
    const cells = [["全部", total], ...Object.keys(STATUS).filter((k) => status[k]).map((k) => [STATUS[k], status[k]])];
    $("#stats").innerHTML = cells.map(([k, v]) => `<div class="stat"><b>${v}</b><span>${k}</span></div>`).join("") +
      `<div class="stat"><b>${cfg && cfg.llm_configured ? "✓" : "✗"}</b><span>LLM key</span></div>`;
  }
  async function loadConfig() {
    cfg = await api("/api/admin/config");
    pool = cfg.keywords;
    renderTransfer();
    $("#scrapeHint").textContent = `每篇间隔 ${cfg.delay_seconds.join("–")} 秒；登录态保存在 ${cfg.profile_dir}`;
    if (!cfg.llm_configured) {
      document.querySelector('input[name=mode][value=rule]').checked = true;
      $("#buildHint").textContent = "未配置 LLM_API_KEY，已默认选「纯规则切块」";
    }
    renderStats(cfg.status);
    const sel = $("#fStatus");
    if (!sel.options.length || sel.options.length < 2)
      sel.innerHTML = `<option value="">全部状态</option>` + Object.entries(STATUS).map(([k, v]) => `<option value="${k}">${v}</option>`).join("");
  }

  // 归库任务轮询（抓取改由队列负责）
  let polling = null, seen = 0, jobId = null;
  async function poll() {
    const j = await api(`/api/admin/job?since=${seen}`).catch(() => null);
    if (!j) { clearInterval(polling); polling = null; return; }
    if (j.id !== jobId) { jobId = j.id; seen = 0; $("#log").textContent = ""; return; }
    if (j.logs.length) {
      const el = $("#log");
      el.textContent += j.logs.join("\n") + "\n";
      el.scrollTop = el.scrollHeight;
      seen = j.n_logs;
    }
    $("#jobState").textContent = j.running ? `归库进行中… ${j.elapsed}s` : (j.error ? "归库失败" : `归库完成，用时 ${j.elapsed}s`);
    $("#btnBuild").disabled = j.running;
    if (!j.running) {
      clearInterval(polling); polling = null;
      if (j.result && j.result.status) renderStats(j.result.status);
      if (j.result) renderBuild(j.result);
    }
  }
  function startPolling() { if (!polling) polling = setInterval(poll, 1000); poll(); }

  // ① 关键词穿梭框 + 抓取队列
  let pool = [];            // [{keyword, scraped, queued, last_run, found, new}]
  let left = [];            // 左栏关键词
  let batch = false;        // true = 左栏是已入队的一批（显示实时状态）
  let finished = false;     // 这一批全部结束 → 左栏置灰
  let tasks = [];           // 队列任务
  const selL = new Set(), selR = new Set();
  const TASK = { queued: "排队中", running: "抓取中", done: "完成", failed: "失败", cancelled: "已取消" };
  const lastTask = (k) => [...tasks].reverse().find((t) => t.keyword === k);
  const isActive = (k) => tasks.some((t) => t.keyword === k && (t.status === "queued" || t.status === "running"));

  function startDraft() { if (batch) { batch = false; finished = false; left = []; selL.clear(); } }
  function moveToLeft(keys) {
    startDraft();
    keys.forEach((k) => { if (!left.includes(k) && !isActive(k)) left.push(k); });
    selR.clear(); renderTransfer();
  }
  function moveToRight(keys) {
    if (batch) return;
    left = left.filter((k) => !keys.includes(k));
    selL.clear(); renderTransfer();
  }
  function renderTransfer() {
    if (batch) finished = left.length > 0 && left.every((k) => { const t = lastTask(k); return t && !["queued", "running"].includes(t.status); });
    $("#leftCol").classList.toggle("finished", finished);
    $("#leftCol").querySelector(".tf-head strong").textContent = batch ? "本批抓取" : "待入队";
    $("#leftList").innerHTML = left.length ? left.map((k) => {
      let st = "";
      if (batch) {
        const t = lastTask(k);
        st = !t ? "" : t.status === "done" ? `✓ 搜到 ${t.found} · 新增 ${t.new}` : TASK[t.status] + (t.new ? ` · 已新增 ${t.new}` : "");
      }
      return `<li data-k="${esc(k)}" class="${selL.has(k) ? "sel" : ""}">${esc(k)}${st ? `<span class="state">${st}</span>` : ""}</li>`;
    }).join("") : `<li class="tf-empty">从右侧选择未抓取的关键词 ◀</li>`;
    const right = pool.filter((p) => batch || !left.includes(p.keyword));
    const queued = right.filter((p) => isActive(p.keyword));
    const todo = right.filter((p) => !p.scraped && !isActive(p.keyword));
    const done = right.filter((p) => p.scraped && !isActive(p.keyword));
    $("#rightList").innerHTML = [
      ...todo.map((p) => `<li data-k="${esc(p.keyword)}" class="${selR.has(p.keyword) ? "sel" : ""}" title="${esc(p.ai_reason || "")}">${esc(p.keyword)}${p.ai ? '<span class="tag ai">AI</span><button class="redo dismiss" type="button" title="不要这个词">×</button>' : ""}</li>`),
      ...queued.map((p) => `<li class="queued" data-k="${esc(p.keyword)}">${esc(p.keyword)}<span class="tag">${TASK[lastTask(p.keyword).status]}</span></li>`),
      ...done.map((p) => `<li class="done" data-k="${esc(p.keyword)}">${esc(p.keyword)}${p.low ? '<span class="tag low">低产出</span>' : ""}<span class="meta">${esc(p.last_run || "")} · 新增 ${p.new}${p.rate != null ? " · 有效率 " + Math.round(p.rate * 100) + "%" : ""}</span><button class="redo" type="button">重抓</button></li>`),
    ].join("") || `<li class="tf-empty">关键词池为空</li>`;
    $("#leftCount").textContent = batch ? "" : `${left.length} 个`;
    $("#rightCount").textContent = `未抓取 ${todo.length} · 排队 ${queued.length} · 已抓取 ${done.length}`;
    $("#btnScrape").disabled = batch || !left.length;
    $("#btnScrape").textContent = batch ? (finished ? "本批已完成，从右侧选新关键词" : "本批已入队，进度见下方队列") : `加入抓取队列（${left.length} 个关键词）`;
  }
  $("#leftList").addEventListener("click", (e) => {
    const li = e.target.closest("li[data-k]"); if (!li || batch) return;
    const k = li.dataset.k; selL.has(k) ? selL.delete(k) : selL.add(k); li.classList.toggle("sel", selL.has(k));
  });
  $("#leftList").addEventListener("dblclick", (e) => {
    const li = e.target.closest("li[data-k]"); if (li) moveToRight([li.dataset.k]);
  });
  $("#rightList").addEventListener("click", (e) => {
    const li = e.target.closest("li[data-k]"); if (!li) return;
    if (e.target.classList.contains("dismiss")) {
      post("/api/admin/keywords/dismiss", { keyword: li.dataset.k }).then(loadConfig); return;
    }
    if (e.target.classList.contains("redo")) { moveToLeft([li.dataset.k]); return; }
    if (li.classList.contains("done") || li.classList.contains("queued")) return;
    const k = li.dataset.k; selR.has(k) ? selR.delete(k) : selR.add(k); li.classList.toggle("sel", selR.has(k));
  });
  $("#rightList").addEventListener("dblclick", (e) => {
    const li = e.target.closest("li[data-k]");
    if (li && !li.classList.contains("done") && !li.classList.contains("queued")) moveToLeft([li.dataset.k]);
  });
  $("#btnToLeft").addEventListener("click", () => moveToLeft([...selR]));
  $("#btnToRight").addEventListener("click", () => moveToRight([...selL]));
  $("#btnClearLeft").addEventListener("click", () => { batch = false; finished = false; left = []; selL.clear(); renderTransfer(); });
  $("#btnAllToLeft").addEventListener("click", () =>
    moveToLeft(pool.filter((p) => !p.scraped && !isActive(p.keyword) && !left.includes(p.keyword)).map((p) => p.keyword)));
  $("#newKw").addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    const k = e.target.value.trim(); if (!k) return;
    if (!pool.some((p) => p.keyword === k)) pool.push({ keyword: k, scraped: false });
    e.target.value = ""; renderTransfer();
  });

  $("#btnScrape").addEventListener("click", async () => {
    if (batch || !left.length) return;
    try {
      const r = await post("/api/admin/queue/enqueue", { keywords: left });
      batch = true; selL.clear();
      applyQueue(r);
      $("#scrapeHint").textContent = `已加入队列 ${r.added} 个关键词`;
    } catch (e) { $("#scrapeHint").textContent = "入队失败：" + e.message; }
  });

  // 队列面板
  let qseen = 0, qSettingsLoaded = false, doneSig = "", taskSig = null;
  const QSTATE = { idle: "空闲", running: "运行中", waiting: "等待下一轮", paused: "已暂停",
    cooldown: "验证码冷却中", off_hours: "非活跃时段", daily_cap: "今日额度已满" };
  function applyQueue(q) {
    tasks = q.tasks;
    const st = q.state;
    $("#qState").textContent = QSTATE[st] || st;
    $("#qState").className = "qstate " + st;
    const pending = tasks.filter((t) => t.status === "queued").length;
    $("#qDetail").textContent = st === "running" ? `正在抓「${q.current || "…"}」，排队 ${pending}`
      : st === "waiting" ? `下一轮 ${q.next_round_at}，排队 ${pending}`
      : st === "paused" ? (q.settings.pause_reason || "") + `（排队 ${pending}）`
      : st === "cooldown" ? `${q.cooldown_until} 前不开新一轮，排队 ${pending}`
      : st === "off_hours" ? `只在 ${q.active_hours[0]}:00–${q.active_hours[1]}:00 运行，${q.next_round_at} 继续，排队 ${pending}`
      : st === "daily_cap" ? `今日已点开 ${q.clicks_today}/${q.daily_cap}，明天继续，排队 ${pending}` : `排队 ${pending}`;
    $("#btnCooldown").hidden = !q.cooldown_until;
    $("#pfToday").textContent = `今日已点开 ${q.clicks_today} / ${q.daily_cap}`;
    $("#btnPause").textContent = q.settings.paused ? "继续" : "暂停";
    if (!qSettingsLoaded) {
      const s = q.settings; qSettingsLoaded = true;
      $("#qRound").value = s.round_limit; $("#qPerKw").value = s.per_keyword; $("#qInterval").value = s.interval_minutes;
      $("#qShow").checked = !s.headless; $("#qOcr").checked = s.ocr; $("#qBuild").checked = s.auto_build; $("#qMode").value = s.build_mode;
    }
    $("#taskRows").innerHTML = [...tasks].reverse().map((t) => `
      <tr><td>${t.id}</td><td>${esc(t.keyword)}</td><td><span class="badge ${t.status}">${TASK[t.status]}</span></td>
      <td>${t.found || ""}</td><td>${t.new || ""}</td><td>${t.rounds || ""}</td><td>${esc(t.created_at || "")}</td><td>${esc(t.finished_at || "")}</td>
      <td class="hint">${esc(t.note)}</td>
      <td>${t.status === "queued" ? `<button class="act" data-id="${t.id}" data-a="cancel">取消</button>`
        : ["failed", "cancelled", "done"].includes(t.status) ? `<button class="act" data-id="${t.id}" data-a="retry">${t.status === "done" ? "再抓一次" : "重试"}</button>` : ""}</td></tr>`).join("")
      || `<tr><td colspan="10" class="hint">队列为空。上方选好关键词后点「加入抓取队列」。</td></tr>`;
    if (q.logs && q.logs.length) {
      const el = $("#qLog"); el.textContent += q.logs.join("\n") + "\n"; el.scrollTop = el.scrollHeight;
    }
    if (q.n_logs !== undefined && q.logs) qseen = q.n_logs;
    const sig = tasks.filter((t) => t.status === "done").map((t) => t.id + ":" + t.new).join(",");
    if (sig !== doneSig) { const first = doneSig === ""; doneSig = sig; if (!first) loadConfig(); }
    // 只在任务状态变化时重绘穿梭框，避免轮询打断用户的点选 / 双击
    const tsig = tasks.map((t) => `${t.id}:${t.status}:${t.new}`).join(",");
    if (tsig !== taskSig) { taskSig = tsig; renderTransfer(); }
  }
  async function pollQueue() {
    const q = await api(`/api/admin/queue?since=${qseen}`).catch(() => null);
    if (q) applyQueue(q);
  }
  const qAction = async (path) => { try { applyQueue(await post("/api/admin/queue/" + path, {})); } catch (e) { $("#qDetail").textContent = e.message; } };
  $("#btnPause").addEventListener("click", () => qAction($("#btnPause").textContent === "继续" ? "resume" : "pause"));
  $("#btnRunNow").addEventListener("click", () => qAction("run-now"));
  $("#btnClearDone").addEventListener("click", () => qAction("clear"));
  $("#btnCooldown").addEventListener("click", () => qAction("clear-cooldown"));
  $("#btnSuggest").addEventListener("click", async () => {
    const b = $("#btnSuggest"); b.disabled = true; b.textContent = "出词中…";
    try { const r = await post("/api/admin/keywords/suggest", { n: 10 }); await loadConfig();
      $("#scrapeHint").textContent = `AI 新增 ${r.added.length} 个搜索词（标「AI」，悬停看理由）`; }
    catch (e) { $("#scrapeHint").textContent = "出词失败：" + e.message; }
    finally { b.disabled = false; b.textContent = "AI 出词"; }
  });
  const pct = (v) => (v == null ? "—" : Math.round(v * 100) + "%");
  async function loadPrefilter() {
    const r = await api("/api/admin/prefilter").catch(() => null);
    if (!r) return;
    const q = r.quality;
    $("#pfStats").innerHTML = [["卡片", q.cards], ["预筛跳过", q.skipped], ["点开", q.clicked],
      ["精确率", pct(q.precision) + (q.precision_n ? ` (${q.precision_n})` : "")],
      ["漏检率", pct(q.miss_rate) + (q.audit_n ? ` (${q.audit_n})` : "")],
      ["DeepSeek", r.llm ? "已接入" : "未配置"]].map(([k, v]) => `<div class="stat"><b>${v}</b><span>${k}</span></div>`).join("");
    $("#pfRows").innerHTML = r.yields.map((y) => `<tr><td>${esc(y.keyword)}${y.low ? ' <span class="badge failed">低产出</span>' : ""}</td>
      <td>${y.cards || 0}</td><td>${y.skipped || 0}</td><td>${y.clicked || 0}</td><td>${y.valid || 0}</td>
      <td>${y.invalid || 0}</td><td>${y.pending || 0}</td><td>${pct(y.rate)}</td></tr>`).join("")
      || '<tr><td colspan="8" class="hint">还没有预筛记录。新的抓取轮会自动记录每张卡片的判断。</td></tr>';
  }
  $("#taskRows").addEventListener("click", (e) => {
    const b = e.target.closest("button.act"); if (b) qAction(`tasks/${b.dataset.id}/${b.dataset.a}`);
  });
  const saveSettings = () => post("/api/admin/queue/settings", {
    round_limit: +$("#qRound").value, per_keyword: +$("#qPerKw").value, interval_minutes: +$("#qInterval").value,
    headless: !$("#qShow").checked, ocr: $("#qOcr").checked, auto_build: $("#qBuild").checked, build_mode: $("#qMode").value,
  }).then(() => ($("#qDetail").textContent = "设置已保存")).catch((e) => ($("#qDetail").textContent = e.message));
  ["#qRound", "#qPerKw", "#qInterval", "#qShow", "#qOcr", "#qBuild", "#qMode"].forEach((id) => $(id).addEventListener("change", saveSettings));

  // ② results
  async function loadPosts() {
    const qs = new URLSearchParams();
    if ($("#fStatus").value) qs.set("status", $("#fStatus").value);
    if ($("#fQ").value.trim()) qs.set("q", $("#fQ").value.trim());
    const rows = await api("/api/admin/posts?" + qs);
    $("#resultCount").textContent = `${rows.length} 篇`;
    $("#postRows").innerHTML = rows.map((p) => `
      <tr data-id="${esc(p.post_id)}" title="${esc(p.error)}">
        <td>${esc(p.title || "（无标题）")}</td><td>${esc(p.keyword)}</td><td>${esc(p.publish_time || "—")}</td>
        <td>${esc(p.crawl_time || "—")}</td><td>${p.n_images}</td>
        <td><span class="badge ${esc(p.status)}">${STATUS[p.status] || p.status}</span></td><td>${p.n_events || ""}</td>
      </tr>`).join("") || `<tr><td colspan="7" class="hint">还没有数据，先去「发起抓取」</td></tr>`;
    document.querySelectorAll("#postRows tr[data-id]").forEach((tr) => tr.addEventListener("click", () => {
      document.querySelectorAll("#postRows tr").forEach((x) => x.classList.remove("sel"));
      tr.classList.add("sel"); showDetail(tr.dataset.id);
    }));
  }
  $("#btnRefresh").addEventListener("click", loadPosts);
  $("#fStatus").addEventListener("change", loadPosts);
  $("#fQ").addEventListener("keydown", (e) => e.key === "Enter" && loadPosts());

  async function showDetail(id) {
    const d = await api(`/api/admin/posts/${encodeURIComponent(id)}`);
    const ocrByImg = {};
    d.ocr.forEach((l) => (ocrByImg[l.img_idx] = ocrByImg[l.img_idx] || []).push(l));
    const ocrText = Object.entries(ocrByImg).map(([i, ls]) =>
      `<div class="hint">图 ${+i + 1}</div>` + ls.map((l) => `<div><span class="ln">${l.line_no}</span>${esc(l.text)} <span class="hint">${l.conf}</span></div>`).join("")).join("") || '<span class="hint">无 OCR 结果</span>';
    const canon = d.canonical ? d.canonical.map((r) =>
      `<div><span class="ln">L${r.line}</span><span class="src">${r.src === "ocr" ? "图" + (r.img_idx + 1) : r.src === "title" ? "标题" : "正文"}</span>${esc(r.text)}</div>`).join("")
      : '<span class="hint">尚未生成（归库后可见）</span>';
    $("#detail").hidden = false;
    $("#detail").innerHTML = `
      <div class="row between"><strong>${esc(d.title)}</strong><span>${d.status === "review" ? '<button class="primary" id="btnApprove" type="button">人工通过并入库</button> ' : ""}<a href="${esc(d.url)}" target="_blank" rel="noopener" class="hint">原帖 ↗</a></span></div>
      <div class="kv" style="margin-top:10px">
        <span>post_id</span><span>${esc(d.post_id)}</span>
        <span>状态</span><span>${STATUS[d.status] || d.status}${d.error ? "（" + esc(d.error) + "）" : ""}</span>
        <span>关键词</span><span>${esc(d.keyword)}</span>
        <span>发布时间</span><span>${esc(d.publish_time || "—")}</span>
        <span>互动</span><span>赞 ${d.likes} · 藏 ${d.collects} · 评 ${d.comments}</span>
        <span>话题</span><span>${d.tags.map((t) => "#" + esc(t)).join(" ") || "—"}</span>
        <span>切块</span><span>${d.n_events} 场面试 · ${d.n_questions} 道题</span>
      </div>
      <div class="detail-grid">
        <div><h4>正文（原样）</h4><div class="textbox">${esc(d.body) || '<span class="hint">无正文</span>'}</div></div>
        <div><h4>图片（灰色 = 判定为头像/图标，未 OCR）</h4><div class="thumbs">${d.images.map((i) =>
          `<img src="${i.url}" class="${i.skipped ? "skipped" : ""}" title="${i.w}×${i.h}" data-full="${i.url}">`).join("") || '<span class="hint">无图片</span>'}</div></div>
        <div><h4>OCR 行（行号 · 置信度）</h4><div class="textbox">${ocrText}</div></div>
        <div><h4>规范原文（带出处）</h4><div class="textbox">${canon}</div></div>
      </div>`;
    const ap = $("#btnApprove");
    if (ap) ap.addEventListener("click", async () => {
      ap.disabled = true;
      try { await post("/api/admin/approve", { post_ids: [d.post_id] }); seen = 0; jobId = null; startPolling();
        setTimeout(() => { loadPosts(); showDetail(d.post_id); }, 2500); }
      catch (e) { ap.disabled = false; ap.textContent = "失败：" + e.message; }
    });
    $("#detail").querySelectorAll(".thumbs img").forEach((im) => im.addEventListener("click", () => {
      $("#modalBody").innerHTML = `<img src="${im.dataset.full}" alt="原图">`; $("#modal").showModal();
    }));
    $("#detail").scrollIntoView({ behavior: "smooth", block: "start" });
  }

  // ③ build
  $("#btnBuild").addEventListener("click", async () => {
    try {
      const mode = document.querySelector("input[name=mode]:checked").value;
      const lim = $("#bLimit").value ? +$("#bLimit").value : null;
      await post("/api/admin/build", { mode, limit: lim, rebuild_from: $("#rebuild").value || null });
      $("#buildResult").innerHTML = ""; seen = 0; jobId = null; startPolling();
    } catch (e) { $("#buildHint").textContent = "无法开始：" + e.message; }
  });
  const STAGE = { ocr: "OCR", canonical: "规范原文", chunk: "切块", validate: "校验", consolidate: "整理", index: "索引" };
  function renderBuild(r) {
    const rows = Object.entries(r.stages).map(([k, v]) => `<tr><td>${STAGE[k] || k}</td><td>${v.ok}</td><td>${v.diverted}</td><td>${v.error}</td></tr>`).join("");
    const t = r.chunk_tokens || {};
    $("#buildResult").innerHTML = `
      <table class="tbl result-tbl"><thead><tr><th>阶段</th><th>成功</th><th>转出（归档/待人工）</th><th>出错</th></tr></thead><tbody>${rows}</tbody></table>
      <p class="hint">切块 token：${t.n || 0} 篇缓存，平均输入 ${Math.round(t.avg_prompt || 0)} / 输出 ${Math.round(t.avg_completion || 0)}。出错或待人工的帖子可在「查看抓取结果」按状态筛选查看原因。</p>`;
  }

  loadConfig().then(() => { startPolling(); pollQueue(); setInterval(pollQueue, 2000); loadPrefilter(); setInterval(loadPrefilter, 30000); })
    .catch((e) => ($("#jobState").textContent = "加载失败：" + e.message));
})();
