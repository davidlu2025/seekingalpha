/* ══════════════════════════════════════════════════════
   Investment Opinion Tracker v2 — Frontend
   ══════════════════════════════════════════════════════ */

// ── 全局状态 ─────────────────────────────────────────
const S = {
  hours: 24, source: "", sentiment: "", author: "",
  keyword: "", offset: 0, pageSize: 30,
  activeTab: "feed",
};
let sentChart = null, modalChart = null, ws = null, searchTimer = null;

// ══════════════════════════════════════════════════════
// 初始化
// ══════════════════════════════════════════════════════
document.addEventListener("DOMContentLoaded", () => {
  initSentimentChart();
  initFilters();
  initSearch();
  document.getElementById("hours-select").addEventListener("change", e => {
    S.hours = +e.target.value;
    loadAll();
  });
  loadAll();
  connectWS();
});

async function loadAll() {
  S.offset = 0;
  await Promise.all([loadStats(), loadOpinions(true), loadAuthors()]);
  if (S.activeTab === "stocks")  loadStocks();
  if (S.activeTab === "recs")    loadRecs();
  if (S.activeTab === "authors") loadAuthorProfiles();
}

// ══════════════════════════════════════════════════════
// Tabs
// ══════════════════════════════════════════════════════
function switchTab(name) {
  S.activeTab = name;
  document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
  document.querySelectorAll(".tab-panel").forEach(p => p.classList.add("hidden"));
  document.getElementById(`tab-${name}`).classList.add("active");
  document.getElementById(`panel-${name}`).classList.remove("hidden");

  if (name === "stocks")   loadStocks();
  if (name === "recs")     loadRecs();
  if (name === "authors")  loadAuthorProfiles();
  if (name === "settings") loadSettings();
}

// ══════════════════════════════════════════════════════
// 统计
// ══════════════════════════════════════════════════════
function initSentimentChart() {
  const ctx = document.getElementById("sentiment-chart").getContext("2d");
  sentChart = new Chart(ctx, {
    type: "doughnut",
    data: {
      labels: ["看多","看空","中性","未分析"],
      datasets:[{ data:[0,0,0,0],
        backgroundColor:["#22c55e","#ef4444","#eab308","#4b5563"],
        borderColor:["#14532d","#7f1d1d","#713f12","#1f2937"],
        borderWidth:1,
      }],
    },
    options: { cutout:"68%", plugins:{legend:{display:false}}, animation:{duration:400} },
  });
}

async function loadStats() {
  try {
    const d = await apiFetch(`/api/stats?hours=${S.hours}`);
    const total    = d.total || 0;
    const analyzed = d.analyzed || 0;
    const sent     = d.sentiment || {};
    const bull = sent["看多"]||0, bear=sent["看空"]||0, neu=sent["中性"]||0, none=sent["未分析"]||0;
    const src  = d.by_source||{};

    setText("stat-total",    total);
    setText("stat-analyzed", analyzed);
    setText("stat-bull",     bull);
    setText("stat-bear",     bear);
    setText("stat-bull-pct", total ? `${pct(bull,total)}%` : "—");
    setText("stat-bear-pct", total ? `${pct(bear,total)}%` : "—");
    setText("stat-period",   `近${S.hours}h`);
    sentChart.data.datasets[0].data = [bull,bear,neu,none];
    sentChart.update();

    renderHotStocks();
  } catch(e){ console.error("stats", e); }
}

// ══════════════════════════════════════════════════════
// 观点流
// ══════════════════════════════════════════════════════
async function loadOpinions(replace=false) {
  if(replace) S.offset = 0;
  const p = new URLSearchParams({
    hours:S.hours, limit:S.pageSize, offset:S.offset, with_analysis:true
  });
  if(S.source)    p.set("source",    S.source);
  if(S.sentiment) p.set("sentiment", S.sentiment);
  if(S.author)    p.set("author",    S.author);
  if(S.keyword)   p.set("keyword",   S.keyword);
  try {
    const d = await apiFetch(`/api/opinions?${p}`);
    const items = d.items||[];
    const feed = document.getElementById("feed");
    if(replace) feed.innerHTML = "";
    if(!items.length && replace) {
      feed.innerHTML = `<div class="py-20 text-center text-gray-600 text-sm">
        暂无数据 — 请配置 API 密钥后启动追踪<br>
        <span class="text-xs text-gray-700">追踪到的观点将实时显示在这里</span>
      </div>`;
      return;
    }
    items.forEach(op => feed.insertAdjacentHTML("beforeend", renderOpinionCard(op)));
    const moreBtn = document.getElementById("load-more-btn");
    moreBtn.classList.toggle("hidden", items.length < S.pageSize);
    setText("feed-count", `${(S.offset||0)+items.length} 条`);
  } catch(e){ console.error("opinions", e); }
}

function loadMore() { S.offset += S.pageSize; loadOpinions(false); }

function renderOpinionCard(op, isNew=false) {
  const sent = op.sentiment||"?";
  const sentCls = {"看多":"badge-bull","看空":"badge-bear","中性":"badge-neu"}[sent]||"badge-none";
  const sentEmoji = {"看多":"🟢","看空":"🔴","中性":"🟡"}[sent]||"⚪";
  const srcCls  = op.source==="twitter" ? "badge-tw" : "badge-tg";
  const srcIcon = op.source==="twitter" ? "𝕏" : "✈";
  const author  = esc(op.author_label||op.author||"?");
  const ts      = fmtTime(op.published_at);
  const text    = esc(op.content||"").replace(/\n/g,"<br>");
  const url     = op.url||"";
  const assets  = arr(op.assets);

  // 深度分析部分（如果有）
  const thesis    = op.investment_thesis;
  const reasoning = arr(op.reasoning_points||op.reasoning);
  const strategy  = op.strategy_type;
  const horizon   = op.time_horizon;
  const catalysts = arr(op.key_catalysts);
  const risks     = arr(op.risk_factors);

  const assetHtml = assets.map(a =>
    `<span class="asset-chip" onclick="openStockModal('${esc(a)}')">$${esc(a)}</span>`
  ).join(" ");

  const urlBtn = url
    ? `<a href="${url}" target="_blank" rel="noopener" class="text-xs text-gray-600 hover:text-blue-400 transition ml-1">↗</a>`
    : "";

  // 深度分析展开区
  let analysisHtml = "";
  if(thesis || reasoning.length) {
    const reasonHtml = reasoning.slice(0,4).map(r =>
      `<div class="logic-point">${esc(r)}</div>`
    ).join("");
    const catHtml = catalysts.slice(0,3).map(c =>
      `<span class="catalyst-tag">${esc(c)}</span>`
    ).join("");
    const riskHtml = risks.slice(0,3).map(r =>
      `<span class="risk-tag">${esc(r)}</span>`
    ).join("");
    const badges = [
      strategy ? `<span class="badge badge-strat">${esc(strategy)}</span>` : "",
      horizon  ? `<span class="badge badge-time">${esc(horizon)}</span>` : "",
    ].filter(Boolean).join("");

    analysisHtml = `
    <div class="analysis-section px-4 py-3 mt-2 space-y-2">
      ${thesis ? `<div class="text-xs font-semibold text-indigo-300 mb-1">💡 核心逻辑</div>
        <p class="text-xs text-gray-300 leading-relaxed">${esc(thesis)}</p>` : ""}
      ${reasoning.length ? `<div class="space-y-1 mt-2">${reasonHtml}</div>` : ""}
      ${(strategy||horizon) ? `<div class="flex flex-wrap gap-1.5 mt-2">${badges}</div>` : ""}
      ${catalysts.length ? `<div>
        <span class="text-xs text-emerald-600 mr-1">催化剂:</span>
        <span class="flex flex-wrap gap-1 inline-flex">${catHtml}</span>
      </div>` : ""}
      ${risks.length ? `<div>
        <span class="text-xs text-red-600 mr-1">风险:</span>
        <span class="flex flex-wrap gap-1 inline-flex">${riskHtml}</span>
      </div>` : ""}
    </div>`;
  }

  const newRing = isNew ? "ring-1 ring-blue-500/40" : "";
  return `
  <div class="opinion-card px-4 py-3.5 transition hover:bg-white/[.02] ${newRing}">
    <div class="flex items-start justify-between gap-2 mb-1.5">
      <div class="flex flex-wrap items-center gap-1.5">
        <span class="badge ${srcCls}">${srcIcon} ${author}</span>
        <span class="badge ${sentCls}">${sentEmoji} ${sent}</span>
        ${assetHtml}
      </div>
      <span class="text-xs text-gray-600 flex-shrink-0">${ts}${urlBtn}</span>
    </div>
    <p class="text-sm text-gray-300 leading-relaxed line-clamp-5">${text}</p>
    ${analysisHtml}
  </div>`;
}

// ══════════════════════════════════════════════════════
// AI 综合建议
// ══════════════════════════════════════════════════════
async function loadRecs() {
  const panel = document.getElementById("recs-panel");
  try {
    const rec = await apiFetch("/api/recommendations/latest");
    if(rec.status === "no_data") {
      panel.innerHTML = `<div class="bg-gray-900 border border-gray-800 rounded-xl p-8 text-center text-gray-500 text-sm">
        尚未生成建议 — 点击「重新生成」开始<br>
        <span class="text-xs text-gray-600 mt-1 block">需启用 AI 分析 (config.yaml → ai_analysis.enabled: true)</span>
      </div>`;
      return;
    }
    renderRecs(rec, panel);
  } catch(e) {
    panel.innerHTML = `<div class="text-xs text-red-400 p-4">加载失败: ${e.message}</div>`;
  }
}

async function generateRecs() {
  const btn = document.getElementById("gen-rec-btn");
  btn.disabled = true;
  btn.innerHTML = `<span class="inline-block animate-spin">⟳</span> 生成中…`;
  try {
    await apiFetch(`/api/recommendations/generate?hours=${S.hours}`, "POST");
    // 轮询等待结果
    for(let i=0; i<20; i++) {
      await sleep(3000);
      const rec = await apiFetch("/api/recommendations/latest");
      if(rec && !rec.status) {
        renderRecs(rec, document.getElementById("recs-panel"));
        break;
      }
    }
  } catch(e){ console.error("gen recs", e); }
  btn.disabled = false;
  btn.innerHTML = `<span>⚡</span><span>重新生成</span>`;
}

function renderRecs(rec, container) {
  const ts = fmtTime(rec.generated_at);
  const topBull = arr(rec.top_bullish);
  const topBear = arr(rec.top_bearish);
  const themes  = arr(rec.key_themes);
  const risks   = arr(rec.risk_warnings);
  const steps   = arr(rec.next_steps);

  container.innerHTML = `
  <div class="space-y-4 fade-in">

    <!-- 生成时间 -->
    <div class="text-xs text-gray-600 text-right">生成于 ${ts}，基于 ${rec.opinion_count||"?"}条观点</div>

    <!-- 市场环境 + 共识 -->
    <div class="rec-section">
      <div class="text-xs font-semibold text-gray-400 uppercase tracking-wide mb-2">🌍 市场环境</div>
      <p class="text-sm text-gray-300 leading-relaxed">${esc(rec.market_context||"")}</p>
      ${rec.consensus_view ? `
      <div class="mt-3 pt-3 border-t border-white/5">
        <div class="text-xs font-semibold text-gray-400 mb-1">📊 分析师共识</div>
        <p class="text-sm text-gray-300">${esc(rec.consensus_view)}</p>
      </div>` : ""}
      ${rec.dominant_strategy ? `
      <div class="mt-2">
        <span class="text-xs text-gray-500">主流策略：</span>
        <span class="badge badge-strat ml-1">${esc(rec.dominant_strategy)}</span>
      </div>` : ""}
    </div>

    <!-- 主题 -->
    ${themes.length ? `<div class="rec-section">
      <div class="text-xs font-semibold text-gray-400 uppercase tracking-wide mb-2">🔥 当前热点主题</div>
      <div class="flex flex-wrap gap-2">
        ${themes.map((t,i)=>`<span class="text-xs px-2.5 py-1 rounded-full" style="background:rgba(99,102,241,.${15+i*3});border:1px solid rgba(99,102,241,.3);color:#a5b4fc">${esc(t)}</span>`).join("")}
      </div>
    </div>` : ""}

    <!-- 看多 + 看空标的 -->
    <div class="grid grid-cols-2 gap-3">
      ${topBull.length ? `<div class="rec-section">
        <div class="text-xs font-semibold text-green-600 mb-2">🟢 看多标的</div>
        <div class="space-y-2">
          ${topBull.map(t => `<div class="bullish-ticker">
            <div class="flex items-center justify-between mb-1">
              <span class="asset-chip cursor-pointer" onclick="openStockModal('${esc(t.ticker||"")}')">${esc(t.ticker||"?")}</span>
              <span class="text-xs text-gray-500">${t.mention_count||"?"}次提及</span>
            </div>
            <div class="text-xs text-gray-400 space-y-0.5">
              ${arr(t.reasons).slice(0,2).map(r=>`<div class="logic-point">${esc(r)}</div>`).join("")}
            </div>
            ${t.risk?`<div class="text-xs text-red-400/70 mt-1">⚠ ${esc(t.risk)}</div>`:""}
          </div>`).join("")}
        </div>
      </div>` : `<div></div>`}

      ${topBear.length ? `<div class="rec-section">
        <div class="text-xs font-semibold text-red-500 mb-2">🔴 看空标的</div>
        <div class="space-y-2">
          ${topBear.map(t => `<div class="bearish-ticker">
            <div class="flex items-center justify-between mb-1">
              <span class="asset-chip">${esc(t.ticker||"?")}</span>
              <span class="text-xs text-gray-500">${t.mention_count||"?"}次提及</span>
            </div>
            <div class="text-xs text-gray-400 space-y-0.5">
              ${arr(t.reasons).slice(0,2).map(r=>`<div class="logic-point">${esc(r)}</div>`).join("")}
            </div>
          </div>`).join("")}
        </div>
      </div>` : `<div></div>`}
    </div>

    <!-- 风险提示 -->
    ${risks.length ? `<div class="rec-section">
      <div class="text-xs font-semibold text-orange-500 uppercase tracking-wide mb-2">⚠️ 风险提示</div>
      <ul class="space-y-1.5">
        ${risks.map(r=>`<li class="flex items-start gap-2 text-xs text-gray-400">
          <span class="text-orange-500 mt-0.5 flex-shrink-0">▸</span>${esc(r)}
        </li>`).join("")}
      </ul>
    </div>` : ""}

    <!-- 下一步建议 -->
    ${steps.length ? `<div>
      <div class="text-xs font-semibold text-blue-400 uppercase tracking-wide mb-2">🎯 下一步行动建议</div>
      <div class="space-y-2">
        ${steps.map((s,i)=>`<div class="next-step-card flex gap-3 items-start">
          <span class="text-blue-400 font-bold text-sm flex-shrink-0 mt-0.5">${i+1}</span>
          <div>
            <div class="text-sm font-medium text-white">${esc(s.action||s)}</div>
            ${s.rationale?`<div class="text-xs text-gray-400 mt-0.5">${esc(s.rationale)}</div>`:""}
            ${s.timeframe?`<div class="text-xs text-blue-400/70 mt-0.5">⏱ ${esc(s.timeframe)}</div>`:""}
          </div>
        </div>`).join("")}
      </div>
    </div>` : ""}

    <!-- 综合报告全文 -->
    ${rec.summary ? `<div class="rec-section">
      <div class="text-xs font-semibold text-gray-400 uppercase tracking-wide mb-2">📋 综合分析报告</div>
      <p class="text-sm text-gray-300 leading-relaxed whitespace-pre-wrap">${esc(rec.summary)}</p>
    </div>` : ""}

  </div>`;
}

// ══════════════════════════════════════════════════════
// 股票表现
// ══════════════════════════════════════════════════════
async function loadStocks() {
  const panel = document.getElementById("stocks-panel");
  try {
    const summary = await apiFetch(`/api/stocks/summary?hours=${S.hours}`);
    if(!summary.length) {
      panel.innerHTML = `<div class="bg-gray-900 border border-gray-800 rounded-xl p-8 text-center text-gray-500 text-sm">
        暂无股票提及数据<br><span class="text-xs text-gray-600">启用 AI 分析后，系统将自动从观点中提取股票代码并追踪价格</span>
      </div>`;
      return;
    }
    panel.innerHTML = `
    <div class="bg-gray-900 border border-gray-800 rounded-xl overflow-hidden">
      <div class="px-4 py-3 border-b border-gray-800 flex items-center justify-between">
        <span class="text-sm font-medium text-gray-300">被提及股票表现追踪</span>
        <span class="text-xs text-gray-500">自提及以来涨跌幅（需价格数据）</span>
      </div>
      <table class="w-full text-xs">
        <thead>
          <tr class="border-b border-gray-800 text-gray-500">
            <th class="px-4 py-2 text-left">标的</th>
            <th class="px-4 py-2 text-right">提及次数</th>
            <th class="px-4 py-2 text-right">看多/看空</th>
            <th class="px-4 py-2 text-right">最新价</th>
            <th class="px-4 py-2 text-right">自提及涨跌</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-gray-800/60">
          ${summary.map(s => {
            const perf = s.avg_perf != null ? s.avg_perf : null;
            const perfCls = perf == null ? "perf-neu" : perf > 0 ? "perf-pos" : "perf-neg";
            const perfStr = perf == null ? "—" : `${perf>0?"+":""}${perf.toFixed(1)}%`;
            return `<tr class="hover:bg-white/[.02] cursor-pointer" onclick="openStockModal('${esc(s.ticker)}')">
              <td class="px-4 py-2.5">
                <span class="asset-chip">${esc(s.ticker)}</span>
              </td>
              <td class="px-4 py-2.5 text-right text-gray-300">${s.mention_count}</td>
              <td class="px-4 py-2.5 text-right">
                <span class="text-green-400">${s.bull_count||0}↑</span>
                <span class="text-gray-600 mx-1">/</span>
                <span class="text-red-400">${s.bear_count||0}↓</span>
              </td>
              <td class="px-4 py-2.5 text-right text-gray-300">${s.latest_price?`$${s.latest_price.toFixed(2)}`:"—"}</td>
              <td class="px-4 py-2.5 text-right ${perfCls}">${perfStr}</td>
            </tr>`;
          }).join("")}
        </tbody>
      </table>
    </div>`;
    renderHotStocks(summary);
  } catch(e){ console.error("stocks", e); }
}

async function renderHotStocks(summary=null) {
  const el = document.getElementById("hot-stocks");
  if(!summary) {
    try { summary = await apiFetch(`/api/stocks/summary?hours=${S.hours}`); }
    catch{ return; }
  }
  if(!summary.length) {
    el.innerHTML = `<div class="text-xs text-gray-600 py-2 text-center">暂无数据</div>`;
    return;
  }
  el.innerHTML = summary.slice(0,8).map(s => {
    const perf = s.avg_perf != null ? s.avg_perf : null;
    const perfCls = perf==null?"perf-neu":perf>0?"perf-pos":"perf-neg";
    const perfStr = perf==null?"":` ${perf>0?"+":""}${perf.toFixed(1)}%`;
    return `<div class="flex items-center justify-between py-0.5 cursor-pointer hover:bg-white/[.03] rounded px-1 -mx-1 transition"
        onclick="openStockModal('${esc(s.ticker)}')">
      <span class="asset-chip">${esc(s.ticker)}</span>
      <div class="flex items-center gap-2 text-xs">
        <span class="text-gray-500">${s.mention_count}次</span>
        <span class="${perfCls}">${perfStr}</span>
      </div>
    </div>`;
  }).join("");
}

// ══════════════════════════════════════════════════════
// 作者画像 / 选股策略
// ══════════════════════════════════════════════════════
async function loadAuthorProfiles() {
  const panel = document.getElementById("authors-panel");
  try {
    const profiles = await apiFetch("/api/authors/all/profiles");
    if(!profiles.length) {
      panel.innerHTML = `<div class="bg-gray-900 border border-gray-800 rounded-xl p-8 text-center text-gray-500 text-sm col-span-2">
        暂无作者画像数据<br>
        <span class="text-xs text-gray-600">启用 AI 分析并积累足够观点后，系统将自动生成每位分析师的投资风格画像</span>
      </div>`;
      return;
    }
    panel.innerHTML = profiles.map(p => renderAuthorCard(p)).join("");
  } catch(e){ console.error("profiles", e); }
}

function renderAuthorCard(p) {
  const bullPct = p.total_opinions ? Math.round(p.bullish_count/p.total_opinions*100) : 0;
  const bearPct = p.total_opinions ? Math.round(p.bearish_count/p.total_opinions*100) : 0;
  const sectors = arr(p.preferred_sectors).slice(0,4);
  const themes  = arr(p.key_themes).slice(0,5);
  const criteria= arr(p.stock_selection_criteria).slice(0,4);
  const calls   = arr(p.notable_calls).slice(0,3);

  return `<div class="author-card bg-gray-900 border border-gray-800 rounded-xl p-5">
    <div class="flex items-start justify-between mb-3">
      <div>
        <div class="font-semibold text-white">${esc(p.author_label||p.author)}</div>
        <div class="text-xs text-gray-500 mt-0.5">${p.total_opinions||0} 条观点</div>
      </div>
      ${p.strategy_type?`<span class="badge badge-strat">${esc(p.strategy_type)}</span>`:""}
    </div>

    ${p.strategy_summary?`<p class="text-xs text-gray-300 leading-relaxed mb-3">${esc(p.strategy_summary)}</p>`:""}

    <!-- 看多/空比例 -->
    <div class="mb-3">
      <div class="flex justify-between text-xs text-gray-500 mb-1">
        <span>看多 ${bullPct}%</span>
        <span>看空 ${bearPct}%</span>
      </div>
      <div class="h-1.5 bg-gray-800 rounded-full overflow-hidden flex">
        <div style="width:${bullPct}%" class="bg-green-500 rounded-l-full transition-all"></div>
        <div style="width:${bearPct}%" class="bg-red-500 rounded-r-full transition-all"></div>
      </div>
    </div>

    <!-- 持仓周期 -->
    ${p.typical_horizon?`<div class="text-xs text-gray-500 mb-2">⏱ 惯常持仓: <span class="text-yellow-400">${esc(p.typical_horizon)}</span></div>`:""}

    <!-- 偏好行业 -->
    ${sectors.length?`<div class="mb-2">
      <div class="text-xs text-gray-500 mb-1">行业偏好</div>
      <div class="flex flex-wrap gap-1">${sectors.map(s=>`<span class="badge badge-strat text-xs">${esc(s)}</span>`).join("")}</div>
    </div>`:""}

    <!-- 选股标准 -->
    ${criteria.length?`<div class="mb-2">
      <div class="text-xs text-gray-500 mb-1">选股标准</div>
      <div class="space-y-0.5">${criteria.map(c=>`<div class="logic-point">${esc(c)}</div>`).join("")}</div>
    </div>`:""}

    <!-- 长期主题 -->
    ${themes.length?`<div>
      <div class="text-xs text-gray-500 mb-1">关注主题</div>
      <div class="flex flex-wrap gap-1">${themes.map(t=>`<span class="text-xs px-2 py-0.5 rounded-full bg-indigo-500/10 border border-indigo-500/20 text-indigo-300">${esc(t)}</span>`).join("")}</div>
    </div>`:""}
  </div>`;
}

// ══════════════════════════════════════════════════════
// 作者侧边栏
// ══════════════════════════════════════════════════════
async function loadAuthors() {
  try {
    const authors = await apiFetch(`/api/authors?hours=${S.hours}`);
    const el = document.getElementById("author-list");
    el.innerHTML = `<button class="author-chip ${!S.author?"active":""}" onclick="setAuthor('',this)">全部</button>`;
    authors.slice(0,12).forEach(a => {
      const label = a.author_label||a.author;
      const btn = document.createElement("button");
      btn.className = `author-chip ${S.author===a.author?"active":""}`;
      btn.textContent = `${label} (${a.cnt})`;
      btn.onclick = () => setAuthor(a.author, btn);
      el.appendChild(btn);
    });
  } catch(e){}
}

function setAuthor(author, btn) {
  S.author = author;
  document.querySelectorAll(".author-chip").forEach(b=>b.classList.remove("active"));
  btn.classList.add("active");
  loadOpinions(true);
}

// ══════════════════════════════════════════════════════
// 股票弹窗
// ══════════════════════════════════════════════════════
async function openStockModal(ticker) {
  const modal = document.getElementById("stock-modal");
  modal.classList.remove("hidden");
  setText("modal-ticker", `$${ticker}`);
  setText("modal-name",    "加载中…");
  setText("modal-price",   "—");
  setText("modal-range",   "—");
  setText("modal-pe",      "—");

  try {
    const [info, hist, mentions] = await Promise.all([
      apiFetch(`/api/stocks/${ticker}/price`),
      apiFetch(`/api/stocks/${ticker}/history?period=1mo`),
      apiFetch(`/api/stocks/mentions?hours=168`),
    ]);

    setText("modal-name",  info.name||"");
    setText("modal-price", info.current_price ? `$${info.current_price.toFixed(2)} ${info.currency||""}` : "—");
    setText("modal-range", (info["52w_high"]&&info["52w_low"]) ? `$${info["52w_low"].toFixed(2)} – $${info["52w_high"].toFixed(2)}` : "—");
    setText("modal-pe",    info.pe_ratio ? info.pe_ratio.toFixed(1) : "—");

    // 历史价格图表
    if(hist && hist.dates) {
      if(modalChart) modalChart.destroy();
      const ctx = document.getElementById("modal-chart").getContext("2d");
      const firstPrice = hist.closes[0];
      const colors = hist.closes.map(v => v >= firstPrice ? "#22c55e" : "#ef4444");
      modalChart = new Chart(ctx, {
        type: "line",
        data: {
          labels: hist.dates,
          datasets:[{
            data: hist.closes,
            borderColor:"#6366f1", borderWidth:1.5,
            pointRadius:0, fill:true,
            backgroundColor:"rgba(99,102,241,.08)",
            tension:.3,
          }],
        },
        options:{
          responsive:true, plugins:{legend:{display:false},tooltip:{mode:"index",intersect:false}},
          scales:{
            x:{ticks:{maxTicksLimit:6,font:{size:10}},grid:{display:false}},
            y:{ticks:{font:{size:10}},grid:{color:"rgba(255,255,255,.05)"}},
          },
          animation:{duration:300},
        },
      });
    }

    // 提及列表
    const tickerMentions = (mentions||[]).filter(m => m.ticker===ticker.toUpperCase()).slice(0,8);
    const mentEl = document.getElementById("modal-mentions");
    if(tickerMentions.length) {
      mentEl.innerHTML = `<div class="text-xs text-gray-500 mb-2">分析师提及记录</div>` +
        tickerMentions.map(m => {
          const perf = m.performance_pct != null ? m.performance_pct : null;
          const perfStr = perf!=null ? `<span class="${perf>=0?"text-green-400":"text-red-400"}">${perf>=0?"+":""}${perf.toFixed(1)}%</span>` : "";
          return `<div class="flex items-center justify-between text-xs py-1.5 border-b border-gray-800/60">
            <div>
              <span class="text-gray-300">${esc(m.author_label||m.author)}</span>
              ${m.action?`<span class="badge badge-strat ml-1">${esc(m.action)}</span>`:""}
            </div>
            <div class="flex items-center gap-2 text-gray-500">
              ${perfStr}
              <span>${fmtTime(m.mention_date)}</span>
            </div>
          </div>`;
        }).join("");
    } else {
      mentEl.innerHTML = `<div class="text-xs text-gray-600 text-center py-2">暂无该标的提及记录</div>`;
    }
  } catch(e){ console.error("modal", e); }
}

function closeStockModal() {
  document.getElementById("stock-modal").classList.add("hidden");
  if(modalChart){ modalChart.destroy(); modalChart=null; }
}
document.getElementById("stock-modal").addEventListener("click", e => {
  if(e.target === e.currentTarget) closeStockModal();
});

// ══════════════════════════════════════════════════════
// 筛选 & 搜索
// ══════════════════════════════════════════════════════
function initFilters() {
  document.querySelectorAll(".filter-btn").forEach(btn => {
    btn.addEventListener("click", () => {
      const ft = btn.dataset.filter;
      document.querySelectorAll(`[data-filter="${ft}"]`).forEach(b=>b.classList.remove("active"));
      btn.classList.add("active");
      S[ft] = btn.dataset.val;
      loadOpinions(true);
    });
  });
}

function initSearch() {
  document.getElementById("search-input").addEventListener("input", e => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => { S.keyword = e.target.value.trim(); loadOpinions(true); }, 400);
  });
}

// ══════════════════════════════════════════════════════
// WebSocket
// ══════════════════════════════════════════════════════
function connectWS() {
  const proto = location.protocol==="https:"?"wss":"ws";
  ws = new WebSocket(`${proto}://${location.host}/ws`);
  ws.onopen = ()  => document.getElementById("live-badge").classList.replace("hidden","flex");
  ws.onclose = () => {
    document.getElementById("live-badge").classList.replace("flex","hidden");
    setTimeout(connectWS, 5000);
  };
  ws.onmessage = e => {
    const msg = JSON.parse(e.data);
    if(msg.type==="new_opinion") {
      const feed = document.getElementById("feed");
      const empty = feed.querySelector(".py-20");
      if(empty) empty.remove();
      feed.insertAdjacentHTML("afterbegin", renderOpinionCard(msg.item, true));
      showToast(msg.item);
      loadStats();
    }
  };
  setInterval(() => { if(ws.readyState===1) ws.send("ping"); }, 25000);
}

// ══════════════════════════════════════════════════════
// Toast
// ══════════════════════════════════════════════════════
function showToast(op) {
  const c  = document.getElementById("toast-container");
  const sent = op.sentiment||"?";
  const emoji = {"看多":"🟢","看空":"🔴","中性":"🟡"}[sent]||"⚪";
  const author = esc(op.author_label||op.author||"?");
  const thesis = op.investment_thesis || (op.content||"").slice(0,60);
  const el = document.createElement("div");
  el.className = "toast pointer-events-auto bg-gray-800 border border-gray-700 rounded-xl px-4 py-3 text-sm max-w-xs shadow-2xl cursor-pointer";
  el.innerHTML = `
    <div class="font-medium text-gray-200">${emoji} ${author}</div>
    <div class="text-gray-400 text-xs mt-0.5 line-clamp-2">${esc(thesis)}</div>`;
  el.onclick = () => el.remove();
  c.appendChild(el);
  setTimeout(()=>el.remove(), 7000);
}

// ══════════════════════════════════════════════════════
// CSV 导出
// ══════════════════════════════════════════════════════
async function exportCSV() {
  const d = await apiFetch(`/api/opinions?hours=${S.hours}&limit=1000&offset=0&with_analysis=true`);
  const items = d.items||[];
  const headers = ["时间","来源","作者","情感","策略类型","持仓周期","核心逻辑","选股逻辑","催化剂","风险","资产","内容","链接"];
  const rows = items.map(op => [
    op.published_at, op.source, op.author_label||op.author,
    op.sentiment||"", op.strategy_type||"", op.time_horizon||"",
    op.investment_thesis||"",
    arr(op.reasoning_points||op.reasoning).join(" | "),
    arr(op.key_catalysts).join(" | "),
    arr(op.risk_factors).join(" | "),
    arr(op.assets).join(" "),
    (op.content||"").replace(/\n/g," "),
    op.url||"",
  ]);
  const csv = [headers,...rows].map(r=>r.map(v=>`"${String(v).replace(/"/g,'""')}"`).join(",")).join("\n");
  const a = Object.assign(document.createElement("a"),{
    href: URL.createObjectURL(new Blob(["﻿"+csv],{type:"text/csv;charset=utf-8;"})),
    download: `opinions_${new Date().toISOString().slice(0,10)}.csv`,
  });
  a.click();
}

// ══════════════════════════════════════════════════════
// 工具函数
// ══════════════════════════════════════════════════════
async function apiFetch(url, method="GET") {
  const r = await fetch(url, {method});
  if(!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}
const sleep = ms => new Promise(r => setTimeout(r, ms));
const setText = (id,v) => { const e=document.getElementById(id); if(e) e.textContent=v; };
const esc  = s => String(s||"").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
const arr  = v => Array.isArray(v) ? v : (typeof v==="string" ? (()=>{try{return JSON.parse(v);}catch{return[];}})() : []);
const pct  = (n,t) => t ? Math.round(n/t*100) : 0;
const fmtTime = raw => {
  if(!raw) return "";
  try {
    const d = new Date(String(raw).includes("T")?raw:raw.replace(" ","T")+"Z");
    const diff = (Date.now()-d)/1000;
    if(diff<60)    return `${Math.round(diff)}秒前`;
    if(diff<3600)  return `${Math.round(diff/60)}分钟前`;
    if(diff<86400) return `${Math.round(diff/3600)}小时前`;
    return d.toLocaleDateString("zh-CN",{month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit"});
  } catch { return String(raw).slice(0,16); }
};

// ══════════════════════════════════════════════════════
// ⚙️  SETTINGS
// ══════════════════════════════════════════════════════

let _settings  = null;   // 缓存的设置数据
let _selProv   = "anthropic";  // 当前选中的提供商

// ── 加载 & 渲染设置 ───────────────────────────────────
async function loadSettings() {
  try {
    _settings = await apiFetch("/api/settings");
    renderProviderCards(_settings);
    renderAISection(_settings);
    renderTwitterSection(_settings);
    renderTelegramSection(_settings);
    checkTelegramStatus();   // 刷新 Telegram 追踪状态
  } catch(e){ console.error("settings", e); }
}

// ── AI 提供商卡片 ──────────────────────────────────────
function renderProviderCards(s) {
  const provs    = s.providers || {};
  const current  = s.ai_analysis?.provider || "anthropic";
  _selProv       = current;
  const container = document.getElementById("provider-cards");
  container.innerHTML = Object.entries(provs).map(([id, p]) => `
    <button onclick="selectProvider('${id}')" id="prov-btn-${id}"
      class="provider-card flex flex-col items-center gap-1 p-2.5 rounded-xl border text-xs transition
        ${id===current ? "border-blue-500 bg-blue-500/10 text-white" : "border-gray-700 bg-gray-800/60 text-gray-400 hover:border-gray-500"}">
      <span class="text-lg">${p.icon}</span>
      <span class="font-medium leading-tight text-center">${p.name.split(" ")[0]}</span>
    </button>
  `).join("");

  // 同步模型列表
  fillModelSelect(provs[current]?.models || []);
}

function selectProvider(id) {
  _selProv = id;
  document.querySelectorAll(".provider-card").forEach(b => {
    const isMe = b.id === `prov-btn-${id}`;
    b.className = b.className
      .replace(/border-blue-500 bg-blue-500\/10 text-white/g,"border-gray-700 bg-gray-800\/60 text-gray-400")
      .replace(/border-gray-700 bg-gray-800\/60 text-gray-400/g, isMe
        ? "border-blue-500 bg-blue-500/10 text-white"
        : "border-gray-700 bg-gray-800/60 text-gray-400");
  });
  const provs = _settings?.providers || {};
  fillModelSelect(provs[id]?.models || []);
  // 如果该 provider 已有 key，显示掩码
  const keyInput = document.getElementById("api-key-input");
  const savedTail = _settings?.ai_analysis?.api_keys?.[id] || "";
  keyInput.value = savedTail ? savedTail : "";
  keyInput.placeholder = provs[id]?.key_placeholder || "粘贴 API Key…";
  setText("key-test-result", "");
}

function fillModelSelect(models) {
  const sel = document.getElementById("model-select");
  const currentModel = _settings?.ai_analysis?.model || "";
  sel.innerHTML = models.map(m =>
    `<option value="${m.id}" ${m.id===currentModel?"selected":""}>${m.name} — ${m.desc}</option>`
  ).join("");
}

// ── AI 开关 & 保存 ────────────────────────────────────
function renderAISection(s) {
  const enabled = s.ai_analysis?.enabled || false;
  const toggle  = document.getElementById("ai-enabled-toggle");
  if(toggle) toggle.checked = enabled;
}

function onAIToggle(checked) {
  // 立即更新，不需要单独保存
  if(_settings) _settings.ai_analysis = _settings.ai_analysis || {};
  if(_settings) _settings.ai_analysis.enabled = checked;
}

async function testApiKey() {
  const btn    = document.getElementById("test-key-btn");
  const key    = document.getElementById("api-key-input").value.trim();
  const model  = document.getElementById("model-select").value;
  const result = document.getElementById("key-test-result");

  if(!key || key.includes("•")) {
    result.innerHTML = `<span class="text-yellow-400">请先输入有效的 API Key</span>`;
    return;
  }
  btn.disabled = true;
  btn.textContent = "测试中…";
  result.innerHTML = "";

  try {
    const r = await fetch("/api/settings/ai/test", {
      method: "POST",
      headers: {"Content-Type":"application/json"},
      body: JSON.stringify({provider: _selProv, model, api_key: key}),
    });
    const d = await r.json();
    if(d.ok) {
      result.innerHTML = `<span class="text-green-400">✅ 连接成功（${esc(d.response||"")}）</span>`;
    } else {
      result.innerHTML = `<span class="text-red-400">❌ ${esc(d.error||"失败")}</span>`;
    }
  } catch(e) {
    result.innerHTML = `<span class="text-red-400">❌ ${esc(e.message)}</span>`;
  }
  btn.disabled = false;
  btn.textContent = "测试";
}

async function saveAISettings() {
  const key     = document.getElementById("api-key-input").value.trim();
  const model   = document.getElementById("model-select").value;
  const enabled = document.getElementById("ai-enabled-toggle").checked;
  const res     = document.getElementById("ai-save-result");

  try {
    const r = await fetch("/api/settings/ai", {
      method: "POST",
      headers: {"Content-Type":"application/json"},
      body: JSON.stringify({provider: _selProv, model, api_key: key, enabled}),
    });
    const d = await r.json();
    if(d.ok) {
      res.innerHTML = `<span class="text-green-400">✅ 已保存。AI 分析: ${d.enabled?"已启用":"已禁用"}</span>`;
      await loadSettings();
    } else {
      res.innerHTML = `<span class="text-red-400">❌ 保存失败</span>`;
    }
  } catch(e) {
    res.innerHTML = `<span class="text-red-400">❌ ${esc(e.message)}</span>`;
  }
  setTimeout(() => { if(res) res.innerHTML = ""; }, 4000);
}

function toggleKeyVisibility() {
  const inp = document.getElementById("api-key-input");
  inp.type = inp.type === "password" ? "text" : "password";
}

// ── Twitter 账号管理 ──────────────────────────────────

function renderTwitterSection(s) {
  const tw     = s.twitter || {};
  const bearer = document.getElementById("tw-bearer");
  if(bearer && tw.bearer_token_tail) bearer.placeholder = `当前: ••••${tw.bearer_token_tail}`;

  const list = document.getElementById("twitter-accounts-list");
  const accs = tw.accounts || [];
  if(!accs.length) {
    list.innerHTML = `<p class="text-xs text-gray-600 py-2 text-center">暂无追踪账号</p>`;
    return;
  }
  list.innerHTML = accs.map(a => `
    <div class="flex items-center justify-between p-3 bg-gray-800/50 rounded-xl border border-gray-700/50">
      <div class="flex items-center gap-3">
        <span class="badge badge-tw">𝕏</span>
        <div>
          <div class="text-sm text-white font-medium">@${esc(a.username)}</div>
          <div class="text-xs text-gray-500">${esc(a.label||a.username)}</div>
        </div>
        ${(a.tags||[]).map(t=>`<span class="badge badge-none text-xs">${esc(t)}</span>`).join("")}
      </div>
      <button onclick="removeTwitterAccount('${esc(a.username)}')"
        class="text-gray-600 hover:text-red-400 transition text-xs px-2 py-1 rounded hover:bg-red-900/20">🗑 删除</button>
    </div>
  `).join("");
}

function showAddTwitter() { document.getElementById("add-twitter-form").classList.remove("hidden"); }
function hideAddTwitter() { document.getElementById("add-twitter-form").classList.add("hidden"); }

async function saveTwitterKey() {
  const val = document.getElementById("tw-bearer").value.trim();
  if(!val) return;
  await fetch("/api/settings/twitter/key", {
    method:"POST", headers:{"Content-Type":"application/json"},
    body: JSON.stringify({bearer_token: val}),
  });
  document.getElementById("tw-bearer-status").textContent = "✅ 已保存";
  setTimeout(()=>{ document.getElementById("tw-bearer-status").textContent=""; }, 3000);
}

async function addTwitterAccount() {
  const username = document.getElementById("tw-username").value.trim();
  const label    = document.getElementById("tw-label").value.trim();
  const tagsRaw  = document.getElementById("tw-tags").value.trim();
  const tags     = tagsRaw ? tagsRaw.split(",").map(t=>t.trim()).filter(Boolean) : [];

  if(!username) { alert("请填写用户名"); return; }
  try {
    await fetch("/api/settings/twitter/accounts", {
      method:"POST", headers:{"Content-Type":"application/json"},
      body: JSON.stringify({username, label, tags}),
    });
    ["tw-username","tw-label","tw-tags"].forEach(id => document.getElementById(id).value = "");
    hideAddTwitter();
    await loadSettings();
  } catch(e) { alert("添加失败: " + e.message); }
}

async function removeTwitterAccount(username) {
  if(!confirm(`确认删除 @${username}？`)) return;
  await fetch(`/api/settings/twitter/accounts/${username}`, {method:"DELETE"});
  await loadSettings();
}

// ── 数据管理 ──────────────────────────────────────────

async function clearAllData() {
  if (!confirm("确认清空所有观点数据和抓取历史记录？此操作不可恢复。")) return;
  const statusEl = document.getElementById("clear-data-status");
  if (statusEl) statusEl.innerHTML = `<span class="text-gray-400">清空中…</span>`;
  try {
    const r = await fetch("/api/data/clear", { method: "DELETE" });
    const d = await r.json();
    if (d.ok) {
      const del = d.deleted || {};
      if (statusEl) statusEl.innerHTML =
        `<span class="text-green-400">✅ 已清空：观点 ${del.opinions||0} 条，历史记录 ${del.fetch_history||0} 条</span>`;
      // 刷新主面板
      await loadAll();
    } else {
      if (statusEl) statusEl.innerHTML =
        `<span class="text-red-400">❌ ${esc(d.error||"失败")}</span>`;
    }
  } catch(e) {
    if (statusEl) statusEl.innerHTML =
      `<span class="text-red-400">❌ 网络错误：${esc(e.message)}</span>`;
  }
  setTimeout(() => { if(statusEl) statusEl.innerHTML = ""; }, 5000);
}

// ── Telegram 频道管理 ─────────────────────────────────

function renderTelegramSection(s) {
  const tg = s.telegram || {};
  // 填充已有凭证（只显示占位）
  if(tg.api_id) {
    const apiIdEl = document.getElementById("tg-api-id");
    if(apiIdEl && !apiIdEl.value) apiIdEl.placeholder = String(tg.api_id);
  }
  if(tg.api_hash_tail) {
    const hashEl = document.getElementById("tg-api-hash");
    if(hashEl && !hashEl.value) hashEl.placeholder = `••••${tg.api_hash_tail}`;
  }
  if(tg.phone_number) {
    const phoneEl = document.getElementById("tg-phone");
    if(phoneEl && !phoneEl.value) phoneEl.value = tg.phone_number;
  }

  const list = document.getElementById("telegram-channels-list");
  const chs  = tg.channels || [];
  if(!chs.length) {
    list.innerHTML = `<p class="text-xs text-gray-600 py-2 text-center">暂无追踪频道</p>`;
    setTimeout(() => _afterRenderTelegram(s), 0);
    return;
  }
  setTimeout(() => _afterRenderTelegram(s), 0);   // 初始化日期范围面板
  list.innerHTML = chs.map(ch => {
    const fu = ch.filter_users || [];
    return `
    <div class="p-3 bg-gray-800/50 rounded-xl border border-gray-700/50">
      <div class="flex items-center justify-between mb-2">
        <div class="flex items-center gap-3">
          <span class="badge badge-tg">✈</span>
          <div>
            <div class="text-sm text-white font-medium">${esc(ch.label||ch.username)}</div>
            <div class="text-xs text-gray-500">@${esc(ch.username)}</div>
          </div>
          ${(ch.tags||[]).map(t=>`<span class="badge badge-none text-xs">${esc(t)}</span>`).join("")}
        </div>
        <button onclick="removeTelegramChannel('${esc(ch.username)}')"
          class="text-gray-600 hover:text-red-400 transition text-xs px-2 py-1 rounded hover:bg-red-900/20">🗑</button>
      </div>

      <!-- 用户过滤器 -->
      <div class="flex items-center gap-2 flex-wrap">
        <span class="text-xs text-gray-500">追踪用户:</span>
        <div id="fu-chips-${esc(ch.username)}" class="flex flex-wrap gap-1">
          ${fu.length
            ? fu.map(u=>`<span class="inline-flex items-center gap-1 text-xs px-2 py-0.5 rounded-full bg-indigo-500/10 border border-indigo-500/20 text-indigo-300">
                ${esc(u)}
                <button onclick="removeFilterUser('${esc(ch.username)}','${esc(u)}')" class="hover:text-red-400 ml-0.5 leading-none">×</button>
              </span>`).join("")
            : `<span class="text-xs text-gray-600">全部（无过滤）</span>`
          }
        </div>
        <button onclick="showAddFilterUser('${esc(ch.username)}')"
          class="text-xs text-indigo-400 hover:text-indigo-300 border border-indigo-500/30 px-2 py-0.5 rounded-full transition">+ 添加用户</button>
      </div>

      <!-- 添加用户名输入框（默认隐藏） -->
      <div id="add-fu-form-${esc(ch.username)}" class="hidden mt-2 flex gap-2">
        <input id="fu-input-${esc(ch.username)}" type="text" placeholder="输入用户名或姓名"
          class="flex-1 bg-gray-800 border border-gray-600 text-xs rounded-lg px-2.5 py-1.5 text-gray-200 focus:outline-none focus:ring-1 focus:ring-indigo-500"/>
        <button onclick="addFilterUser('${esc(ch.username)}')"
          class="text-xs bg-indigo-600 hover:bg-indigo-500 text-white px-3 py-1.5 rounded-lg transition">添加</button>
        <button onclick="hideAddFilterUser('${esc(ch.username)}')"
          class="text-xs text-gray-500 hover:text-white transition">取消</button>
      </div>
    </div>`;
  }).join("");
}

function showAddTelegram() { document.getElementById("add-telegram-form").classList.remove("hidden"); }
function hideAddTelegram() { document.getElementById("add-telegram-form").classList.add("hidden"); }

// 渲染完频道列表后初始化日期范围面板
// （在 renderTelegramSection 末尾调用）
function _afterRenderTelegram(s) { renderTelegramFetchPanel(s); }

async function saveTelegramCreds() {
  const api_id      = document.getElementById("tg-api-id").value.trim();
  const api_hash    = document.getElementById("tg-api-hash").value.trim();
  const phone       = document.getElementById("tg-phone").value.trim();
  const statusEl    = document.getElementById("tg-creds-status");

  try {
    await fetch("/api/settings/telegram/credentials", {
      method:"POST", headers:{"Content-Type":"application/json"},
      body: JSON.stringify({api_id: api_id ? parseInt(api_id) : null, api_hash, phone_number: phone}),
    });
    statusEl.innerHTML = `<span class="text-green-400">✅ 凭证已保存</span>`;
    setTimeout(() => statusEl.innerHTML="", 3000);
  } catch(e) {
    statusEl.innerHTML = `<span class="text-red-400">❌ ${esc(e.message)}</span>`;
  }
}

async function addTelegramChannel() {
  const username     = document.getElementById("tg-ch-username").value.trim();
  const label        = document.getElementById("tg-ch-label").value.trim();
  const filterRaw    = document.getElementById("tg-ch-filter-users").value.trim();
  const tagsRaw      = document.getElementById("tg-ch-tags").value.trim();
  const filter_users = filterRaw ? filterRaw.split(",").map(s=>s.trim()).filter(Boolean) : [];
  const tags         = tagsRaw  ? tagsRaw.split(",").map(s=>s.trim()).filter(Boolean) : [];

  if(!username) { alert("请填写频道用户名"); return; }
  try {
    await fetch("/api/settings/telegram/channels", {
      method:"POST", headers:{"Content-Type":"application/json"},
      body: JSON.stringify({username, label, filter_users, tags}),
    });
    ["tg-ch-username","tg-ch-label","tg-ch-filter-users","tg-ch-tags"].forEach(id =>
      document.getElementById(id).value = "");
    hideAddTelegram();
    await loadSettings();
  } catch(e) { alert("添加失败: " + e.message); }
}

async function removeTelegramChannel(username) {
  if(!confirm(`确认删除频道 ${username}？`)) return;
  await fetch(`/api/settings/telegram/channels/${encodeURIComponent(username)}`, {method:"DELETE"});
  await loadSettings();
}

// ── 用户过滤管理 ──────────────────────────────────────

function showAddFilterUser(ch) {
  document.getElementById(`add-fu-form-${ch}`)?.classList.remove("hidden");
  document.getElementById(`fu-input-${ch}`)?.focus();
}
function hideAddFilterUser(ch) {
  document.getElementById(`add-fu-form-${ch}`)?.classList.add("hidden");
}

async function addFilterUser(channelUsername) {
  const input  = document.getElementById(`fu-input-${channelUsername}`);
  const newUser = input?.value.trim();
  if(!newUser) return;

  // 读取当前列表
  const tgChs  = _settings?.telegram?.channels || [];
  const ch     = tgChs.find(c => c.username === channelUsername);
  const current = ch?.filter_users || [];
  const updated = [...new Set([...current, newUser])];

  await fetch(`/api/settings/telegram/channels/${encodeURIComponent(channelUsername)}/filter`, {
    method:"PATCH", headers:{"Content-Type":"application/json"},
    body: JSON.stringify({filter_users: updated}),
  });
  if(input) input.value = "";
  hideAddFilterUser(channelUsername);
  await loadSettings();
}

async function removeFilterUser(channelUsername, user) {
  const tgChs  = _settings?.telegram?.channels || [];
  const ch     = tgChs.find(c => c.username === channelUsername);
  const updated = (ch?.filter_users || []).filter(u => u !== user);

  await fetch(`/api/settings/telegram/channels/${encodeURIComponent(channelUsername)}/filter`, {
    method:"PATCH", headers:{"Content-Type":"application/json"},
    body: JSON.stringify({filter_users: updated}),
  });
  await loadSettings();
}

// ══════════════════════════════════════════════════════
// Telegram 追踪控制
// ══════════════════════════════════════════════════════
let _tgPollTimer = null;
let _tgModalMode = "code"; // "code" | "2fa"

/** 更新状态栏 UI */
function updateTelegramStatusUI(status, errorMsg) {
  const dot   = document.getElementById("tg-status-dot");
  const text  = document.getElementById("tg-status-text");
  const start = document.getElementById("tg-start-btn");
  const stop  = document.getElementById("tg-stop-btn");
  if (!dot) return;

  const MAP = {
    stopped:      { cls:"bg-gray-500",                      label:"未启动",           showStart:true,  showStop:false },
    connecting:   { cls:"bg-yellow-400 animate-pulse",      label:"连接中…",          showStart:false, showStop:false },
    waiting_code: { cls:"bg-orange-400 animate-pulse",      label:"等待验证码…",       showStart:false, showStop:true  },
    waiting_2fa:  { cls:"bg-orange-400 animate-pulse",      label:"等待两步验证密码…", showStart:false, showStop:true  },
    running:      { cls:"bg-green-400",                     label:"追踪中 ✅",         showStart:false, showStop:true  },
    error:        { cls:"bg-red-500",                       label:`错误: ${errorMsg||""}`, showStart:true, showStop:false },
  };
  const st = MAP[status] || MAP.stopped;
  dot.className    = `w-2.5 h-2.5 rounded-full flex-shrink-0 ${st.cls}`;
  text.textContent = st.label;
  start.classList.toggle("hidden", !st.showStart);
  stop.classList.toggle("hidden",  !st.showStop);

  // 弹窗未打开时才弹（避免重复初始化清空输入框）
  const _modal = document.getElementById("tg-code-modal");
  const _modalOpen = _modal?.style.display === "flex";
  if (status === "waiting_code" && !_modalOpen) showTgCodeModal("code");
  if (status === "waiting_2fa"  && !_modalOpen) showTgCodeModal("2fa");
}

/** 轮询状态（仅在 connecting 期间，到达 waiting_code/running/stopped/error 后停止） */
function _startTgPoll() {
  _stopTgPoll();
  _tgPollTimer = setInterval(async () => {
    const st = await checkTelegramStatus();
    // waiting_code / waiting_2fa 时用户在手动输入，不再轮询（避免清空输入框）
    if (["stopped","running","error","waiting_code","waiting_2fa"].includes(st)) _stopTgPoll();
  }, 2000);
}
function _stopTgPoll() {
  if (_tgPollTimer) { clearInterval(_tgPollTimer); _tgPollTimer = null; }
}

/** 查询并刷新状态 */
async function checkTelegramStatus() {
  try {
    const d = await apiFetch("/api/telegram/status");
    updateTelegramStatusUI(d.status, d.error);
    return d.status;
  } catch(e) { return "stopped"; }
}

/** 启动追踪 */
async function startTelegram() {
  const startBtn = document.getElementById("tg-start-btn");
  if (startBtn) { startBtn.disabled = true; startBtn.textContent = "连接中…"; }
  try {
    const r = await apiFetch("/api/telegram/start", "POST");
    updateTelegramStatusUI(r.status || (r.ok ? "running" : "error"), r.error);
    if (!r.ok) {
      document.getElementById("tg-creds-status").innerHTML =
        `<span class="text-red-400">❌ ${esc(r.error||"启动失败")}</span>`;
      return;
    }
    if (["connecting","waiting_code","waiting_2fa"].includes(r.status)) _startTgPoll();
  } finally {
    if (startBtn) { startBtn.disabled = false; startBtn.textContent = "▶ 启动追踪"; }
  }
}

/** 停止追踪 */
async function stopTelegram() {
  _stopTgPoll();
  hideTgCodeModal();
  await apiFetch("/api/telegram/stop", "POST");
  updateTelegramStatusUI("stopped", "");
}

/** 显示验证码/两步验证弹窗 */
function showTgCodeModal(mode) {
  _tgModalMode = mode;
  const modal = document.getElementById("tg-code-modal");
  const title = document.getElementById("tg-modal-title");
  const desc  = document.getElementById("tg-modal-desc");
  const input = document.getElementById("tg-code-input");
  const errEl = document.getElementById("tg-modal-error");
  if (!modal) return;

  if (mode === "2fa") {
    title.textContent = "两步验证密码";
    desc.textContent  = "此账号开启了两步验证，请输入你的 Telegram 密码：";
    input.type        = "password";
    input.maxLength   = 64;
    input.placeholder = "密码";
    input.className   = input.className.replace("tracking-[.4em]","");
  } else {
    title.textContent = "输入 Telegram 验证码";
    desc.textContent  = "Telegram App 已收到验证码，请查看并填入：";
    input.type        = "text";
    input.maxLength   = 10;
    input.placeholder = "12345";
  }
  errEl.classList.add("hidden");
  input.value = "";
  modal.style.display = "flex";
  setTimeout(() => input.focus(), 100);
}

function hideTgCodeModal() {
  const modal = document.getElementById("tg-code-modal");
  if (modal) modal.style.display = "none";
}

// ══════════════════════════════════════════════════════
// Telegram 历史消息日期范围搜索
// ══════════════════════════════════════════════════════
let _fetchPollTimer = null;

/** 根据选中频道，刷新「只看此用户」多选复选框面板 */
function _refreshUserDropdown(chs) {
  const sel   = document.getElementById("tg-range-channel");
  const panel = document.getElementById("tg-range-user-panel");
  if (!sel || !panel) return;

  const chUsername = sel.value;
  const ch = chs.find(c => String(c.username) === String(chUsername));
  const fu = ch?.filter_users || [];

  if (!chUsername || !fu.length) {
    panel.innerHTML = `<div class="text-xs text-gray-500 italic py-0.5">全部用户（无追踪用户配置）</div>`;
    return;
  }

  // 构造多选复选框面板
  // 第一行：全选追踪用户 + 全部用户（不过滤）互斥控制
  panel.innerHTML = `
    <div class="space-y-0.5">
      <label class="flex items-center gap-2 text-xs cursor-pointer py-0.5 border-b border-gray-700/50 mb-1">
        <input type="checkbox" id="tg-user-check-none"
          onchange="_onUserCheckNone(this)"
          class="rounded border-gray-600 bg-gray-700 accent-gray-400"/>
        <span class="text-gray-400">全部用户（不过滤）</span>
      </label>
      <label class="flex items-center gap-2 text-xs cursor-pointer py-0.5 border-b border-gray-700/50 mb-1">
        <input type="checkbox" id="tg-user-check-all"
          onchange="_onUserCheckAll(this)"
          class="rounded border-gray-600 bg-gray-700 accent-indigo-500"/>
        <span class="text-indigo-300 font-medium">全选追踪用户</span>
      </label>
      ${fu.map(u => `
        <label class="flex items-center gap-2 text-xs cursor-pointer py-0.5 hover:text-white pl-1">
          <input type="checkbox" name="tg-user-filter" value="${esc(u)}"
            onchange="_syncSelectAll()"
            class="rounded border-gray-600 bg-gray-700 accent-indigo-500"/>
          <span class="text-gray-300">${esc(u)}</span>
        </label>
      `).join("")}
    </div>
  `;
}

/** 勾选"全部用户（不过滤）"时，取消所有个人复选框 */
function _onUserCheckNone(noneCb) {
  if (noneCb.checked) {
    document.querySelectorAll('input[name="tg-user-filter"]').forEach(cb => cb.checked = false);
    const allCb = document.getElementById("tg-user-check-all");
    if (allCb) { allCb.checked = false; allCb.indeterminate = false; }
  }
  checkFetchOverlap();
}

/** 勾选"全选追踪用户"时，全选或取消所有个人复选框 */
function _onUserCheckAll(allCb) {
  const cbs = [...document.querySelectorAll('input[name="tg-user-filter"]')];
  cbs.forEach(cb => cb.checked = allCb.checked);
  // 全选追踪用户意味着不是"全部用户（不过滤）"
  const noneCb = document.getElementById("tg-user-check-none");
  if (noneCb && allCb.checked) noneCb.checked = false;
  checkFetchOverlap();
}

/** 个人复选框变化时，同步"全选"和"不过滤"状态 */
function _syncSelectAll() {
  const cbs   = [...document.querySelectorAll('input[name="tg-user-filter"]')];
  const allCb = document.getElementById("tg-user-check-all");
  const noneCb = document.getElementById("tg-user-check-none");
  const checked = cbs.filter(cb => cb.checked).length;
  if (allCb) {
    allCb.checked      = checked === cbs.length && cbs.length > 0;
    allCb.indeterminate = checked > 0 && checked < cbs.length;
  }
  // 有任意个人复选框选中时，取消"不过滤"
  if (noneCb && checked > 0) noneCb.checked = false;
  checkFetchOverlap();
}

/** 获取当前选中的用户列表（空数组=不过滤） */
function _getSelectedUsers() {
  return [...document.querySelectorAll('input[name="tg-user-filter"]:checked')]
    .map(cb => cb.value);
}

/** 更新频道下拉 + 日期默认值 + 抓取历史 */
async function renderTelegramFetchPanel(s) {
  const sel     = document.getElementById("tg-range-channel");
  const fromEl  = document.getElementById("tg-range-from");
  const toEl    = document.getElementById("tg-range-to");
  if (!sel) return;

  const chs = s?.telegram?.channels || [];

  // 填充频道选项（保留当前选中值，若无则自动选第一个）
  const prevCh = sel.value || (chs.length ? String(chs[0].username) : "");
  sel.innerHTML = `<option value="">— 选择频道 —</option>` +
    chs.map(c => `<option value="${esc(c.username)}" ${String(c.username)===prevCh?"selected":""}>${esc(c.label||c.username)}</option>`).join("");
  if (prevCh) sel.value = prevCh;   // 确保浏览器实际选中

  // 初始化用户下拉（此时 sel.value 已有值）
  _refreshUserDropdown(chs);

  // 默认日期：结束=今天，开始=7天前
  if (toEl && !toEl.value) {
    const today = new Date();
    toEl.value   = today.toISOString().slice(0,10);
    const week   = new Date(today); week.setDate(week.getDate() - 7);
    fromEl.value = week.toISOString().slice(0,10);
  }

  // 加载历史记录
  await loadFetchHistory();

  // 选频道时：刷新用户下拉 + 检测重叠
  sel.onchange = () => { _refreshUserDropdown(chs); checkFetchOverlap(); };
  if (fromEl) fromEl.onchange = () => checkFetchOverlap();
  if (toEl)   toEl.onchange   = () => checkFetchOverlap();
}

/** 检测与历史记录是否重叠 */
async function checkFetchOverlap() {
  const channel   = document.getElementById("tg-range-channel")?.value;
  const dateFrom  = document.getElementById("tg-range-from")?.value;
  const dateTo    = document.getElementById("tg-range-to")?.value;
  const warnEl    = document.getElementById("tg-overlap-warn");
  if (!warnEl || !channel || !dateFrom || !dateTo) { warnEl?.classList.add("hidden"); return; }

  // 获取多选用户，拼成逗号字符串用于查重
  const filterUsers = _getSelectedUsers();
  const filterUser  = filterUsers.join(",");

  try {
    const params = new URLSearchParams({channel, date_from: dateFrom, date_to: dateTo, filter_user: filterUser});
    const overlaps = await apiFetch(`/api/telegram/fetch_overlap?${params}`);
    if (overlaps && overlaps.length) {
      warnEl.innerHTML = `⚠️ 此区间与 ${overlaps.length} 条历史记录重叠：` +
        overlaps.map(o => `<span class="font-mono">${o.date_from}~${o.date_to}</span>（${o.msg_count}条）`).join("、") +
        `，继续将补充新内容。`;
      warnEl.classList.remove("hidden");
    } else {
      warnEl.classList.add("hidden");
    }
  } catch(e) { warnEl.classList.add("hidden"); }
}

/** 加载并渲染抓取历史 */
async function loadFetchHistory(channel) {
  const histEl = document.getElementById("tg-fetch-history");
  if (!histEl) return;
  try {
    const ch = channel || document.getElementById("tg-range-channel")?.value || "";
    const params = ch ? `?channel=${encodeURIComponent(ch)}` : "";
    const rows = await apiFetch(`/api/telegram/fetch_history${params}`);
    if (!rows || !rows.length) {
      histEl.innerHTML = `<div class="text-xs text-gray-700 text-center py-2">暂无记录</div>`;
      return;
    }
    // 按频道分组显示
    const grouped = {};
    rows.forEach(r => {
      if (!grouped[r.channel]) grouped[r.channel] = [];
      grouped[r.channel].push(r);
    });
    histEl.innerHTML = Object.entries(grouped).map(([ch, items]) => `
      <div class="mb-1.5">
        <div class="text-xs text-gray-500 font-medium mb-0.5">${esc(ch)}</div>
        ${items.map(r => `
          <div class="flex items-center justify-between text-xs py-0.5 pl-2 border-l-2 border-indigo-800/50">
            <span class="text-gray-400 font-mono">${r.date_from} → ${r.date_to}
              ${r.filter_user ? `<span class="text-indigo-400 ml-1">@${esc(r.filter_user)}</span>` : ""}
            </span>
            <span class="text-gray-600 ml-2 whitespace-nowrap">${r.msg_count}条 · ${r.fetched_at?.slice(0,10)||""}</span>
          </div>`).join("")}
      </div>`).join("");
  } catch(e) {
    histEl.innerHTML = `<div class="text-xs text-red-400">加载失败</div>`;
  }
}

/** 发起历史抓取 */
async function fetchTelegramRange() {
  const channel     = document.getElementById("tg-range-channel")?.value;
  const dateFrom    = document.getElementById("tg-range-from")?.value;
  const dateTo      = document.getElementById("tg-range-to")?.value;
  const filterUsers = _getSelectedUsers();   // 多选用户列表（空数组=不过滤）
  const progEl      = document.getElementById("tg-fetch-progress");

  if (!channel)  { if(progEl) progEl.textContent = "❌ 请先选择频道"; return; }
  if (!dateFrom || !dateTo) { if(progEl) progEl.textContent = "❌ 请填写日期范围"; return; }
  if (dateFrom > dateTo) { if(progEl) progEl.textContent = "❌ 开始日期不能晚于结束日期"; return; }

  // 构建用户过滤描述，用于进度提示
  const userDesc = filterUsers.length
    ? `（过滤用户: ${filterUsers.join("、")}）`
    : "（全部用户）";
  if(progEl) progEl.textContent = `⏳ 提交抓取任务${userDesc}…`;

  try {
    const r = await fetch("/api/telegram/fetch_range", {
      method: "POST", headers: {"Content-Type":"application/json"},
      body: JSON.stringify({channel, date_from: dateFrom, date_to: dateTo, filter_users: filterUsers}),
    });
    const d = await r.json();
    if (!d.ok) { if(progEl) progEl.innerHTML = `❌ ${esc(d.error||"失败")}`; return; }
    if(progEl) progEl.textContent = `🔄 抓取中${userDesc}，请稍候…`;
    _startFetchPoll();
  } catch(e) {
    if(progEl) progEl.textContent = "❌ 网络错误：" + e.message;
  }
}

function _startFetchPoll() {
  if (_fetchPollTimer) clearInterval(_fetchPollTimer);
  _fetchPollTimer = setInterval(async () => {
    try {
      const st = await apiFetch("/api/telegram/fetch_status");
      const progEl = document.getElementById("tg-fetch-progress");
      if (st.running) {
        if(progEl) progEl.textContent =
          `🔄 已扫描 ${st.total_scanned||0} 条，命中 ${st.count||0} 条…`;
      } else {
        clearInterval(_fetchPollTimer); _fetchPollTimer = null;
        if (st.error) {
          if(progEl) progEl.innerHTML = `❌ ${esc(st.error)}`;
        } else {
          if(progEl) progEl.innerHTML =
            `✅ 完成！扫描 ${st.total_scanned||0} 条，新增 ${st.count||0} 条观点`;
          await loadFetchHistory();   // 刷新历史记录列表
          await loadAll();            // 刷新主面板数据
        }
      }
    } catch(e) { clearInterval(_fetchPollTimer); _fetchPollTimer = null; }
  }, 1500);
}

/** 显示弹窗内错误（用 style 而非 Tailwind class 避免 CDN 冲突） */
function _tgShowErr(msg) {
  const el = document.getElementById("tg-modal-error");
  if (!el) return;
  el.textContent    = msg;
  el.style.display  = "block";
  el.style.color    = "#f87171";
  el.style.fontSize = "0.75rem";
  el.style.marginBottom = "0.5rem";
}
function _tgHideErr() {
  const el = document.getElementById("tg-modal-error");
  if (el) el.style.display = "none";
}

/** 提交验证码或两步验证密码 */
async function submitTelegramCode() {
  const input = document.getElementById("tg-code-input");
  const btn   = document.getElementById("tg-modal-submit-btn");
  const code  = (input?.value || "").trim();

  // 输入为空时给明确提示，不静默退出
  if (!code) {
    _tgShowErr(_tgModalMode === "2fa" ? "请输入两步验证密码" : "请输入验证码（数字）");
    input?.focus();
    return;
  }

  if (btn) { btn.disabled = true; btn.textContent = "验证中…"; }
  _tgHideErr();

  try {
    const endpoint = _tgModalMode === "2fa" ? "/api/telegram/verify_2fa" : "/api/telegram/verify";
    const body     = _tgModalMode === "2fa" ? {password: code} : {code};

    let r;
    try {
      const resp = await fetch(endpoint, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(body),
      });
      // 非 JSON 响应（如服务器 500 HTML）时给友好提示
      const ct = resp.headers.get("content-type") || "";
      if (!ct.includes("application/json")) {
        r = {ok: false, error: `服务器错误 (HTTP ${resp.status})`};
      } else {
        r = await resp.json();
      }
    } catch (netErr) {
      r = {ok: false, error: "网络错误：" + netErr.message};
    }

    console.log("[TG verify]", r);   // 方便调试

    if (r.ok) {
      hideTgCodeModal();
      updateTelegramStatusUI(r.status, "");
      if (r.status === "running") {
        const st = document.getElementById("tg-creds-status");
        if (st) {
          st.innerHTML = `<span style="color:#4ade80">✅ Telegram 追踪已启动</span>`;
          setTimeout(() => { if(st) st.innerHTML = ""; }, 4000);
        }
      }
      if (r.status === "waiting_2fa") showTgCodeModal("2fa");
    } else {
      _tgShowErr(r.error || "验证失败，请检查验证码是否正确");
    }
  } catch (e) {
    console.error("[TG verify error]", e);
    _tgShowErr("出错：" + e.message);
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = "确认"; }
  }
}
