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
    if (!$("#kw").value) $("#kw").value = cfg.keywords.join("\n");
    $("#limit").value = Math.min(20, cfg.per_run_limit);
    $("#perKw").value = cfg.per_keyword;
    $("#scrapeHint").textContent = `每篇间隔 ${cfg.delay_seconds.join("–")} 秒；登录态保存在 ${cfg.profile_dir}`;
    if (!cfg.llm_configured) {
      document.querySelector('input[name=mode][value=rule]').checked = true;
      $("#buildHint").textContent = "未配置 LLM_API_KEY，已默认选「纯规则切块」";
    }
    renderStats(cfg.status);
    const sel = $("#fStatus");
    sel.innerHTML = `<option value="">全部状态</option>` + Object.entries(STATUS).map(([k, v]) => `<option value="${k}">${v}</option>`).join("");
  }

  // job polling
  let polling = null, seen = 0, jobId = null;
  function setBusy(b) { $("#btnScrape").disabled = b; $("#btnBuild").disabled = b; }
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
    const kind = j.kind === "scrape" ? "抓取" : "归库";
    $("#jobState").textContent = j.running ? `${kind}进行中… ${j.elapsed}s` : (j.error ? `${kind}失败` : `${kind}完成，用时 ${j.elapsed}s`);
    setBusy(j.running);
    if (!j.running) {
      clearInterval(polling); polling = null;
      if (j.result && j.result.status) renderStats(j.result.status);
      if (j.kind === "build" && j.result) renderBuild(j.result);
      if (j.kind === "scrape" && j.result) loadPosts();
    }
  }
  function startPolling() { if (!polling) polling = setInterval(poll, 1000); poll(); }

  // ① scrape
  $("#btnScrape").addEventListener("click", async () => {
    try {
      const keywords = $("#kw").value.split("\n").map((s) => s.trim()).filter(Boolean);
      await post("/api/admin/scrape", { keywords, limit: +$("#limit").value, per_keyword: +$("#perKw").value,
        headless: !$("#showBrowser").checked, ocr: $("#doOcr").checked });
      seen = 0; jobId = null; startPolling();
    } catch (e) { $("#jobState").textContent = "无法开始：" + e.message; }
  });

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
      <div class="row between"><strong>${esc(d.title)}</strong><a href="${esc(d.url)}" target="_blank" rel="noopener" class="hint">原帖 ↗</a></div>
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

  loadConfig().then(startPolling).catch((e) => ($("#jobState").textContent = "加载失败：" + e.message));
})();
