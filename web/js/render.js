import { safeUrl } from './api.js';

export function element(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined) el.textContent = text;
  return el;
}

function sourceLink(url, label) {
  const href = safeUrl(url);
  if (!href) return null;
  const link = element('a', 'source-link', label);
  link.href = href; link.target = '_blank'; link.rel = 'noopener noreferrer';
  return link;
}

function sampleNote(result) {
  if (result.demo) return '交互示例 · 1 篇面经的 2 道 PRD 摘录，参考性有限';
  const count = result.sampleCount ?? result.posts.length;
  const time = result.dateRange ? `${result.dateRange.start} 至 ${result.dateRange.end}` : '时间范围未披露';
  return `基于 ${count} 篇帖子 · ${time}${result.limitedEvidence ? ' · 样本较少，参考性有限' : ''}`;
}

export function renderSummary(container, result, query, handlers) {
  container.replaceChildren();
  container.classList.remove('wide');
  const heading = element('h1', '', result.title || query);
  heading.tabIndex = -1;
  container.append(heading, element('p', 'eyebrow', '系统 · 面经总结'));
  for (const message of result.relaxations || []) container.append(element('p', 'relax-note', message));
  let number = 0;
  for (const claim of result.claims) {
    const p = element('p', 'conclusion', claim.text);
    for (const citation of claim.citations) {
      number++;
      const post = result.posts.find(p => p.id === citation.postId);
      const question = post.events.flatMap(event => event.questions).find(q => q.qid === citation.qid);
      const cite = element('button', 'citation', `〔${number}〕`);
      cite.type = 'button';
      cite.setAttribute('aria-label', `查看出处，${post.title}，第 ${question.no || citation.qid} 题`);
      cite.title = `${post.title} · 第 ${question.no || citation.qid} 题`;
      cite.addEventListener('click', () => handlers.citation(citation));
      p.append(cite);
    }
    container.append(p);
  }
  if (!result.claims.length) container.append(element('p', 'conclusion', '总结尚未生成，可以先阅读帖子原文。'));
  container.append(element('p', 'sample-note', sampleNote(result)));
  if (result.omittedClaims) container.append(element('p', 'sample-note', '部分总结未通过出处校验，已省略。'));
  if (result.analysis) {
    const details = element('details', 'analysis');
    details.open = /为什么|合理|分析|初学|如何|怎么理解/.test(query);
    details.append(element('summary', '', 'AI 的分析'), element('p', 'system-label', '系统 · AI 分析'), element('p', '', result.analysis));
    container.append(details);
  }
  if (result.refinements?.length) {
    const suggestions = element('div', 'refinements');
    for (const item of result.refinements) {
      const button = element('button', '', typeof item === 'string' ? item : item.label);
      button.addEventListener('click', () => handlers.refine(typeof item === 'string' ? item : item.query));
      suggestions.append(button);
    }
    container.append(suggestions);
  }
  return heading;
}

const fieldNames = { company: '公司', role: '岗位', round: '轮次', duration: '时长', outcome: '结果', background: '候选人背景' };
const fieldText = value => typeof value === 'string' ? value : value?.text || '未披露';

export function renderPost(container, result, postId, targetQid, handlers) {
  container.replaceChildren();
  const back = element('button', 'back-link', '返回总结');
  back.addEventListener('click', handlers.back);
  container.append(back);
  const post = result.posts.find(p => p.id === postId) || result.posts[0];
  const heading = element('h1', '', post.title || '面经原文'); heading.tabIndex = -1;
  container.append(heading);
  const metadata = post.metadata || {};
  container.append(element('p', 'eyebrow', `系统概括 · ${['round', 'duration', 'outcome'].map(key => fieldText(metadata[key])).join(' · ')}`));
  if (result.posts.length > 1) {
    const label = element('label', 'post-picker', '选择帖子 ');
    const select = element('select');
    for (const p of result.posts) { const option = element('option', '', p.title); option.value = p.id; select.append(option); }
    select.value = post.id;
    select.addEventListener('change', () => handlers.select(select.value));
    label.append(select); container.append(label);
  }
  const details = element('details'); details.append(element('summary', '', '背景与来源'));
  const dl = element('dl', 'metadata');
  for (const [key, name] of Object.entries(fieldNames)) {
    const value = metadata[key];
    const provenance = value?.from ? `（${value.from}）` : value ? '（来源未披露）' : '';
    dl.append(element('dt', '', name), element('dd', '', fieldText(value) + provenance));
  }
  details.append(dl); container.append(details);
  if (Array.isArray(post.sections) && post.sections.length) {
    const target = renderSections(container, post, targetQid);
    const foot = element('div', 'post-foot');
    const source = sourceLink(post.sourceUrl, '查看小红书原帖');
    if (source) foot.append(source);
    container.append(foot);
    return { heading, target };
  }
  container.classList.remove('wide');
  let target;
  for (const event of post.events) {
    if (post.events.length > 1) container.append(element('h2', 'event-title', event.round || '面试记录'));
    for (const question of event.questions) {
      const block = element('div', 'question'); block.dataset.qid = question.qid; block.tabIndex = -1;
      const text = element(question.qid === targetQid || question.hit ? 'mark' : 'span', '', question.text);
      block.append(text);
      if (question.qid === targetQid) { target = block; block.classList.add('focused'); }
      if (question.ocr || question.followUp) {
        const tools = element('span', 'question-tools');
        if (question.ocr) {
          tools.append(document.createTextNode('OCR 识别原文 · '));
          const link = sourceLink(question.ocr.imageUrl, '查看原图'); if (link) tools.append(link);
        }
        if (question.followUp) {
          const relation = element('details');
          relation.append(element('summary', '', '追问关系'), element('span', '', `系统标注 · ${question.followUp.relation} · 承接 ${question.followUp.target}`));
          tools.append(relation);
        }
        block.append(tools);
      }
      container.append(block);
    }
  }
  const foot = element('div', 'post-foot');
  if (post.excerpt) foot.append(element('span', 'sample-note', '示例摘录'));
  const source = sourceLink(post.sourceUrl, '查看小红书原帖');
  if (source) foot.append(source);
  container.append(foot);
  return { heading, target };
}


// 按出处分区展示逐字原文：正文一区、每张图一区（左图右文）。文字只用 textContent 插入，不做任何改写。
function renderSections(container, post, targetQid) {
  container.classList.add('wide');
  const qinfo = new Map();
  for (const event of post.events) for (const q of event.questions) qinfo.set(q.qid, q);
  const nav = element('nav', 'section-nav');
  nav.setAttribute('aria-label', '原文分区');
  const hitCount = post.sections.map(sec => sec.lines.filter(l => l.hit).length);
  post.sections.forEach((sec, i) => {
    const a = element('a', hitCount[i] ? 'has-hit' : '', sec.label + (hitCount[i] ? ` · 命中 ${hitCount[i]}` : ''));
    a.href = `#sec-${i}`;
    a.addEventListener('click', event => {
      event.preventDefault();
      document.getElementById(`sec-${i}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
    nav.append(a);
  });
  container.append(nav);
  let target;
  post.sections.forEach((sec, i) => {
    const section = element('section', `source-section ${sec.kind}`);
    section.id = `sec-${i}`;
    const head = element('h2', 'section-title', sec.label);
    head.append(element('span', 'section-kind', sec.kind === 'image' ? 'OCR 识别原文 · 与原图对照' : '帖子正文 · 逐字原文'));
    section.append(head);
    const textCol = element('div', 'source-lines');
    if (!sec.lines.length) textCol.append(element('p', 'source-empty', '这张图没有识别出文字，请直接看原图。'));
    for (const line of sec.lines) {
      if (line.event) textCol.append(element('p', 'event-marker', `系统 · ${line.event}`));
      const row = element('div', 'source-line');
      row.dataset.line = String(line.n);
      if (line.qids.length) { row.dataset.qids = line.qids.join(' '); row.classList.add('in-question'); }
      if (line.meta) row.classList.add('meta');
      const text = element(line.hit || line.qids.includes(targetQid) ? 'mark' : 'span', '', line.text);
      row.append(text);
      const follow = line.qids.map(id => qinfo.get(id)?.followUp).find(Boolean);
      if (follow) row.title = `系统标注 · 追问 ${follow.target}（${follow.relation}）`;
      if (!target && targetQid && line.qids.includes(targetQid)) { target = row; row.tabIndex = -1; row.classList.add('focused'); }
      textCol.append(row);
    }
    if (sec.kind === 'image') {
      const pair = element('div', 'image-pair');
      const fig = element('figure', 'source-figure');
      const href = safeUrl(sec.imageUrl);
      if (href) {
        const link = element('a'); link.href = href; link.target = '_blank'; link.rel = 'noopener noreferrer';
        const img = element('img'); img.src = href; img.alt = `${post.title} · ${sec.label} 原图`; img.loading = 'lazy';
        link.append(img); fig.append(link);
        fig.append(element('figcaption', '', '点击查看大图'));
      }
      pair.append(fig, textCol); section.append(pair);
    } else section.append(textCol);
    container.append(section);
  });
  return target;
}
