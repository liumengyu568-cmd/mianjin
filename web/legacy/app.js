(() => {
  const $ = (s) => document.querySelector(s);
  const toaster = $("#toaster"), statusEl = $("#status"), form = $("#searchForm");
  const paneS = $("#pane-summary"), paneP = $("#pane-posts"), results = $("#results");
  let labels = {}, lastReq = null;

  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const setState = (st, text) => { toaster.setAttribute("class", "toaster " + st); if (text !== undefined) statusEl.textContent = text; };

  function switchTab(name) {
    document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === name));
    paneS.hidden = name !== "summary"; paneP.hidden = name !== "posts";
  }
  document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => !t.disabled && switchTab(t.dataset.tab)));

  function jumpTo(qid) {
    switchTab("posts");
    const el = document.getElementById("q-" + qid);
    if (!el) return;
    el.scrollIntoView({ behavior: "smooth", block: "center" });
    el.classList.add("flash"); setTimeout(() => el.classList.remove("flash"), 1600);
  }

  function renderPosts(posts) {
    $("#postCount").textContent = posts.length ? `(${posts.length})` : "";
    if (!posts.length) { paneP.innerHTML = `<div class="empty-msg">暂无相关面经</div>`; return; }
    const qno = {};
    posts.forEach((p) => p.events.forEach((e) => e.questions.forEach((q) => (qno[q.qid] = q.original_no))));
    paneP.innerHTML = posts.map((p) => `
      <article class="card post" id="post-${esc(p.post_id)}">
        <h3>${esc(p.title)}</h3>
        <div class="meta">${esc(p.publish_time || "时间未知")} · 命中 ${p.n_hits} 题 · <a href="${esc(p.url)}" target="_blank" rel="noopener">原帖链接</a></div>
        ${p.events.map((e) => `
          <div class="sys">${esc(e.summary_text)}</div>
          ${e.questions.map((q) => {
            const fu = q.follow_up_of ? (q.follow_up_of === "简历项目" ? "追问自：简历项目" : `追问自：第 ${esc(qno[q.follow_up_of] || "?")} 题`) : "";
            const fuCls = q.relation === "原文明确" ? "explicit" : "analysed";
            const img = q.source && q.source.type === "ocr" ? `<button class="img-btn" data-post="${esc(p.post_id)}" data-img="${q.source.img_idx}">看原图</button>` : "";
            return `<div class="q ${q.hit ? "hit" : ""} ${q.is_meta ? "meta-q" : ""} ${q.follow_up_of ? "indent" : ""}" id="q-${esc(q.qid)}">${esc(q.text)}${img}${fu ? `<span class="fu ${fuCls}">${fu}（${esc(q.relation)}）</span>` : ""}</div>`;
          }).join("")}`).join("")}
      </article>`).join("");
    paneP.querySelectorAll(".img-btn").forEach((b) => b.addEventListener("click", () => {
      $("#modalBody").innerHTML = `<img src="/api/image/${encodeURIComponent(b.dataset.post)}/${b.dataset.img}" alt="原图">`;
      $("#modal").showModal();
    }));
  }

  function renderAnswer(ans, refineActions) {
    if (!ans) { paneS.innerHTML = `<div class="empty-msg">暂无相关面经</div>`; return; }
    const blocks = ans.blocks.map((b) => `
      <div class="card block ${b.kind === "AI分析" ? "ai" : ""}">
        <span class="kind">${esc(b.kind)}</span>
        <p>${esc(b.text)}</p>
        <div>${b.citations.map((c) => `<span class="cite" data-qid="${esc(c.qid)}">[${esc(labels[c.qid] || c.qid)}]</span>`).join("")}</div>
      </div>`).join("");
    const refine = (refineActions || []).length
      ? `<div class="card"><div class="note">查询有点宽，想细化一下？</div><div class="refine">${refineActions.map((a, i) => `<button data-i="${i}">${esc(a.label)}</button>`).join("")}</div></div>` : "";
    paneS.innerHTML = `<div class="note">${esc(ans.sample_note)}</div>${blocks || '<div class="empty-msg">没有能通过出处校验的结论，请直接看帖子原文</div>'}${refine}`;
    paneS.querySelectorAll(".cite").forEach((c) => c.addEventListener("click", () => jumpTo(c.dataset.qid)));
    paneS.querySelectorAll(".refine button").forEach((b) => b.addEventListener("click", () => {
      const a = refineActions[+b.dataset.i];
      search({ ...lastReq, filters: { ...(lastReq.filters || {}), ...a.filters } });
    }));
  }

  async function search(req) {
    lastReq = req;
    $("#goBtn").disabled = true;
    results.hidden = false; paneS.innerHTML = ""; paneP.innerHTML = ""; $("#relax").hidden = true;
    document.querySelector('.tab[data-tab="posts"]').disabled = true; switchTab("summary");
    setState("baking", "烘烤中…");
    try {
      const resp = await fetch("/api/search", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(req) });
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const reader = resp.body.getReader(); const dec = new TextDecoder(); let buf = "";
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let idx;
        while ((idx = buf.search(/\r?\n\r?\n/)) >= 0) {
          const chunk = buf.slice(0, idx); buf = buf.slice(idx).replace(/^\r?\n\r?\n/, "");
          let ev = "message", data = "";
          chunk.split(/\r?\n/).forEach((l) => { if (l.startsWith("event:")) ev = l.slice(6).trim(); else if (l.startsWith("data:")) data += l.slice(5).trim(); });
          if (data) handle(ev, JSON.parse(data));
        }
      }
    } catch (e) {
      handle("error", { message: e.message });
    } finally { $("#goBtn").disabled = false; }
  }

  function handle(ev, d) {
    if (ev === "baking") setState("baking", `烘烤中 · ${d.step}`);
    else if (ev === "posts_ready") {
      renderPosts(d.posts);
      document.querySelector('.tab[data-tab="posts"]').disabled = false;
      if (d.relax_log && d.relax_log.length) { $("#relax").hidden = false; $("#relax").textContent = d.relax_log.join("；"); }
    } else if (ev === "done") {
      labels = d.labels || {};
      if (d.empty) { setState("empty", "暂无相关面经，换个说法试试？"); renderAnswer(null); switchTab("summary"); return; }
      setState("popped", "叮！吐司烤好了");
      renderAnswer(d.answer, d.refine_actions);
    } else if (ev === "error") {
      setState("burnt", "烤焦了：" + d.message);
      paneS.innerHTML = `<div class="card"><p>${esc(d.message)}</p><div class="refine"><button id="retry">重试</button></div></div>`;
      $("#retry").addEventListener("click", () => search(lastReq));
    }
  }

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    search({ query: $("#q").value.trim(), time_range: $("#timeRange").value });
  });
  $("#jam").addEventListener("click", () => {
    $("#modalBody").innerHTML = `<h3>来点果酱 🍓</h3><p>这里将接入已有的竞对追踪机器人，为面经主题补充行业动态。接口确认后上线。</p>`;
    $("#modal").showModal();
  });
})();
