(() => {
  const state = {
    topic: "all",
    bookmarkedOnly: false,
    sentiment: "all",
    source: "all",
    q: "",
    articles: [],
    lastDigest: null,
    emailStatus: null,
  };

  const TOPIC_LABELS = {
    ai: "人工智能",
    cybersecurity: "网络安全 / 密码学",
    crypto: "比特币 / 区块链",
    chips: "芯片 / 半导体",
    tech: "中国科技",
    carney_economy: "卡尼·经济财政",
    carney_policy: "卡尼·新政外交",
  };

  const SENTIMENT_LABELS = {
    positive: "积极",
    neutral: "中性",
    negative: "警示",
  };

  const els = {
    providerPill: document.getElementById("providerPill"),
    providerLabel: document.getElementById("providerLabel"),
    fetchNowBtn: document.getElementById("fetchNowBtn"),
    analyzeInput: document.getElementById("analyzeInput"),
    analyzeForce: document.getElementById("analyzeForce"),
    analyzeBtn: document.getElementById("analyzeBtn"),
    analyzeFeedback: document.getElementById("analyzeFeedback"),
    statTotal: document.getElementById("statTotal"),
    statSentiment: document.getElementById("statSentiment"),
    statEmail: document.getElementById("statEmail"),
    statKeyFp: document.getElementById("statKeyFp"),
    topicTabs: document.getElementById("topicTabs"),
    searchInput: document.getElementById("searchInput"),
    sentimentFilter: document.getElementById("sentimentFilter"),
    sourceFilter: document.getElementById("sourceFilter"),
    keywordFetchInput: document.getElementById("keywordFetchInput"),
    keywordFetchBtn: document.getElementById("keywordFetchBtn"),
    statusBanner: document.getElementById("statusBanner"),
    articlesContainer: document.getElementById("articlesContainer"),
    // Email modal
    emailModal: document.getElementById("emailModal"),
    openEmailBtn: document.getElementById("openEmailBtn"),
    closeEmailBtn: document.getElementById("closeEmailBtn"),
    closeEmailBackdrop: document.getElementById("closeEmailBackdrop"),
    smtpStatusBox: document.getElementById("smtpStatusBox"),
    emailToInput: document.getElementById("emailToInput"),
    emailLimitInput: document.getElementById("emailLimitInput"),
    previewEmailBtn: document.getElementById("previewEmailBtn"),
    sendEmailBtn: document.getElementById("sendEmailBtn"),
    fetchAndSendEmailBtn: document.getElementById("fetchAndSendEmailBtn"),
    emailFeedback: document.getElementById("emailFeedback"),
    emailPreviewFrame: document.getElementById("emailPreviewFrame"),
    // RSA digest modal
    digestModal: document.getElementById("digestModal"),
    openDigestBtn: document.getElementById("openDigestBtn"),
    closeDigestBtn: document.getElementById("closeDigestBtn"),
    closeDigestBackdrop: document.getElementById("closeDigestBackdrop"),
    generateDigestBtn: document.getElementById("generateDigestBtn"),
    verifyDigestBtn: document.getElementById("verifyDigestBtn"),
    copyDigestBtn: document.getElementById("copyDigestBtn"),
    verifyResult: document.getElementById("verifyResult"),
    digestOutput: document.getElementById("digestOutput"),
  };

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatTime(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleString("zh-CN", {
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function showBanner(msg, type = "") {
    els.statusBanner.textContent = msg;
    els.statusBanner.className = `banner ${type}`;
    els.statusBanner.classList.remove("hidden");
  }

  function hideBanner() {
    els.statusBanner.classList.add("hidden");
  }

  function showFeedback(el, msg, type = "ok") {
    el.textContent = msg;
    el.className = `feedback ${type}`;
    el.classList.remove("hidden");
  }

  function updateProviderBadge(ai) {
    if (!ai) return;
    const isLlm = ai.provider !== "offline";
    els.providerPill.classList.toggle("llm", isLlm);
    els.providerLabel.textContent = isLlm
      ? `AI: ${ai.provider} (${ai.model})`
      : "离线中文摘要引擎";
  }

  function updateEmailStatusBox(emailInfo) {
    state.emailStatus = emailInfo;
    if (!emailInfo) return;
    if (emailInfo.default_to) {
      els.statEmail.textContent = emailInfo.default_to;
      if (!els.emailToInput.value) els.emailToInput.value = emailInfo.default_to;
    }
    if (emailInfo.configured) {
      showFeedback(
        els.smtpStatusBox,
        `已就绪：将通过 ${emailInfo.smtp_host} (${emailInfo.smtp_user}) 发送中文简报。`,
        "ok"
      );
    } else {
      showFeedback(
        els.smtpStatusBox,
        "尚未配置 Gmail 应用专用密码：请复制 .env.example 为 .env，并填写 SMTP_APP_PASSWORD（16位 Gmail 应用密码）。预览功能现在即可使用。",
        "err"
      );
    }
  }

  function updateStats(stats) {
    if (!stats) return;
    els.statTotal.textContent = stats.total_articles ?? 0;
    const s = stats.sentiments || {};
    els.statSentiment.textContent = `${s.positive || 0} / ${s.neutral || 0} / ${s.negative || 0}`;
  }

  function renderArticles() {
    if (!state.articles.length) {
      els.articlesContainer.innerHTML = `
        <div class="empty-state">
          <h3>暂无符合条件的资讯</h3>
          <p class="muted">点击右上角 <strong>⚡ 抓取最新资讯</strong> 即可实时获取中国科技、AI、网络安全与区块链新闻。</p>
        </div>
      `;
      return;
    }

    els.articlesContainer.innerHTML = state.articles
      .map((a) => {
        const scores = a.sentiment_scores || { positive: 0.33, neutral: 0.34, negative: 0.33 };
        const pPct = Math.round((scores.positive || 0) * 100);
        const nPct = Math.round((scores.neutral || 0) * 100);
        const gPct = Math.max(0, 100 - pPct - nPct);

        const isWebLink = /^https?:\/\//i.test(a.url || "");
        const titleHtml = isWebLink
          ? `<a href="${escapeHtml(a.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(a.title_zh)}</a>`
          : escapeHtml(a.title_zh);

        const keyPoints = (Array.isArray(a.key_points) ? a.key_points : []).filter(
          (kp) => kp && kp !== a.summary_zh
        );
        const keyPointsHtml = keyPoints.length
          ? `<ul class="key-points">${keyPoints
              .slice(0, 3)
              .map((kp) => `<li>${escapeHtml(kp)}</li>`)
              .join("")}</ul>`
          : "";

        const tagsHtml = (a.topics || [])
          .map((t) => `<span class="topic-tag">${escapeHtml(TOPIC_LABELS[t] || t)}</span>`)
          .join("");

        const sentZh = SENTIMENT_LABELS[a.sentiment] || "中性";

        return `
          <article class="article-card" data-id="${a.id}">
            <div class="card-meta">
              <span class="source-badge">${escapeHtml(a.source_name)}</span>
              <span>${escapeHtml(formatTime(a.published_at || a.fetched_at))} · v${a.version || 1}</span>
            </div>

            <h3 class="card-title">${titleHtml}</h3>

            <div class="tldr-box">
              <span class="tldr-label">TL-DR · ${escapeHtml(a.ai_provider || "offline")}</span>
              <div class="tldr-zh">${escapeHtml(a.summary_zh)}</div>
            </div>

            ${keyPointsHtml}

            <div class="sentiment-row">
              <div class="sentiment-header">
                <span class="sent-pill ${escapeHtml(a.sentiment)}">${escapeHtml(sentZh)}</span>
                <span>积极 ${pPct}% · 中性 ${nPct}% · 警示 ${gPct}%</span>
              </div>
              <div class="sentiment-bar" title="积极 / 中性 / 警示">
                <div class="seg-pos" style="width:${pPct}%"></div>
                <div class="seg-neu" style="width:${nPct}%"></div>
                <div class="seg-neg" style="width:${gPct}%"></div>
              </div>
            </div>

            <div class="tags-row">
              ${tagsHtml}
              <span class="hash-tag mono" title="SHA-256 内容指纹">SHA256:${escapeHtml((a.content_hash || "").slice(0, 10))}</span>
            </div>

            <div class="card-footer">
              <div class="card-actions">
                <button class="icon-btn bookmark-btn ${a.bookmarked ? "active" : ""}" data-action="bookmark" data-id="${a.id}" title="收藏">
                  ${a.bookmarked ? "★ 已收藏" : "☆ 收藏"}
                </button>
                <button class="icon-btn" data-action="reanalyze" data-id="${a.id}" title="重新生成中文摘要">
                  ↻ 重新摘要
                </button>
                <button class="icon-btn" data-action="delete" data-id="${a.id}" title="删除">
                  🗑
                </button>
              </div>
              ${
                isWebLink
                  ? `<a class="btn btn-ghost btn-sm" href="${escapeHtml(a.url)}" target="_blank" rel="noopener noreferrer">原文 ↗</a>`
                  : ""
              }
            </div>
          </article>
        `;
      })
      .join("");
  }

  async function loadHealth() {
    try {
      const res = await fetch("/api/health");
      const data = await res.json();
      updateProviderBadge(data.ai);
      updateEmailStatusBox(data.email);
      updateStats(data.stats);
      if (data.rsa_key_fingerprint) {
        els.statKeyFp.textContent = data.rsa_key_fingerprint;
      }
    } catch (err) {
      showBanner(`状态检查失败：${err.message}`, "err");
    }
  }

  async function loadArticles() {
    const params = new URLSearchParams();
    if (state.bookmarkedOnly) {
      params.set("bookmarked", "true");
    } else if (state.topic && state.topic !== "all") {
      params.set("topic", state.topic);
    }
    if (state.sentiment !== "all") params.set("sentiment", state.sentiment);
    if (state.source !== "all") params.set("source", state.source);
    if (state.q.trim()) params.set("q", state.q.trim());

    try {
      const res = await fetch(`/api/articles?${params.toString()}`);
      const data = await res.json();
      state.articles = data.articles || [];
      updateStats(data.stats);
      updateProviderBadge(data.ai);
      renderArticles();
    } catch (err) {
      showBanner(`加载新闻失败：${err.message}`, "err");
    }
  }

  async function triggerFetch(customKeyword = "") {
    const btn = customKeyword ? els.keywordFetchBtn : els.fetchNowBtn;
    const origLabel = btn.textContent;
    btn.disabled = true;
    btn.textContent = "抓取中...";
    showBanner(
      customKeyword
        ? `正在实时抓取中文关键词“${customKeyword}”相关新闻...`
        : "正在从量子位、36氪、IT之家、Solidot、InfoQ、开源中国、钛媒体与 Google News 中文抓取最新资讯..."
    );

    try {
      const payload = {
        topic: state.bookmarkedOnly ? "all" : state.topic,
        keyword: customKeyword || undefined,
        limit_per_feed: 5,
        max_total: 18,
      };
      const res = await fetch("/api/fetch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || "抓取失败");
      }
      showBanner(
        `抓取完成：共获取 ${data.total_fetched} 条（新增 ${data.new_added} 条），成功 ${data.sources_ok} 个源` +
          (data.sources_failed ? `（${data.sources_failed} 个源超时或不可用）。` : "。"),
        "ok"
      );
      await loadArticles();
    } catch (err) {
      showBanner(`抓取出错：${err.message}`, "err");
    } finally {
      btn.disabled = false;
      btn.textContent = origLabel;
    }
  }

  async function analyzeCustom() {
    const input = els.analyzeInput.value.trim();
    if (!input) {
      showFeedback(els.analyzeFeedback, "请先粘贴新闻链接或中文正文。", "err");
      return;
    }
    els.analyzeBtn.disabled = true;
    els.analyzeBtn.textContent = "分析中...";
    els.analyzeFeedback.classList.add("hidden");

    try {
      const res = await fetch("/api/analyze", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          input_data: input,
          force: els.analyzeForce.checked,
        }),
      });
      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || "分析失败");
      }
      const sentZh = SENTIMENT_LABELS[data.article.sentiment] || "中性";
      showFeedback(
        els.analyzeFeedback,
        data.cached
          ? `已加载缓存摘要 (v${data.article.version})。勾选“强制重新生成新版本”可重新分析。`
          : `已生成中文摘要 (v${data.article.version}) · 引擎：${data.article.ai_provider} · 情绪：${sentZh}。`,
        "ok"
      );
      els.analyzeInput.value = "";
      await loadArticles();
    } catch (err) {
      showFeedback(els.analyzeFeedback, err.message, "err");
    } finally {
      els.analyzeBtn.disabled = false;
      els.analyzeBtn.textContent = "生成中文摘要";
    }
  }

  // Filter events
  els.topicTabs.addEventListener("click", (e) => {
    const tab = e.target.closest(".tab");
    if (!tab) return;
    els.topicTabs.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
    tab.classList.add("active");
    const chosen = tab.dataset.topic;
    state.bookmarkedOnly = chosen === "bookmarked";
    state.topic = state.bookmarkedOnly ? "all" : chosen;
    hideBanner();
    loadArticles();
  });

  let searchTimer = null;
  els.searchInput.addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.q = els.searchInput.value;
      loadArticles();
    }, 250);
  });

  els.sentimentFilter.addEventListener("change", () => {
    state.sentiment = els.sentimentFilter.value;
    loadArticles();
  });

  els.sourceFilter.addEventListener("change", () => {
    state.source = els.sourceFilter.value;
    loadArticles();
  });

  els.fetchNowBtn.addEventListener("click", () => triggerFetch(""));
  els.keywordFetchBtn.addEventListener("click", () => {
    const kw = els.keywordFetchInput.value.trim();
    if (kw) triggerFetch(kw);
  });
  els.keywordFetchInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      const kw = els.keywordFetchInput.value.trim();
      if (kw) triggerFetch(kw);
    }
  });

  els.analyzeBtn.addEventListener("click", analyzeCustom);

  els.articlesContainer.addEventListener("click", async (e) => {
    const btn = e.target.closest("button[data-action]");
    if (!btn) return;
    const id = btn.dataset.id;
    const action = btn.dataset.action;

    if (action === "bookmark") {
      await fetch(`/api/articles/${id}/bookmark`, { method: "POST" });
      await loadArticles();
    } else if (action === "reanalyze") {
      const orig = btn.textContent;
      btn.disabled = true;
      btn.textContent = "...";
      try {
        await fetch(`/api/articles/${id}/reanalyze`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ scrape_full: true }),
        });
        await loadArticles();
      } finally {
        btn.disabled = false;
        btn.textContent = orig;
      }
    } else if (action === "delete") {
      await fetch(`/api/articles/${id}`, { method: "DELETE" });
      await loadArticles();
    }
  });

  // Email Digest Modal
  function closeEmailModal() {
    els.emailModal.classList.add("hidden");
  }

  els.openEmailBtn.addEventListener("click", () => {
    els.emailModal.classList.remove("hidden");
    els.emailFeedback.classList.add("hidden");
    loadHealth();
  });
  els.closeEmailBtn.addEventListener("click", closeEmailModal);
  els.closeEmailBackdrop.addEventListener("click", closeEmailModal);

  els.previewEmailBtn.addEventListener("click", async () => {
    els.previewEmailBtn.disabled = true;
    els.emailFeedback.classList.add("hidden");
    try {
      const res = await fetch("/api/email/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          topic: state.topic,
          bookmarked_only: state.bookmarkedOnly,
          limit: Number(els.emailLimitInput.value) || 10,
        }),
      });
      const data = await res.json();
      if (!res.ok || !data.success) throw new Error(data.error || "预览失败");
      els.emailPreviewFrame.srcdoc = data.html_body;
      els.emailPreviewFrame.classList.remove("hidden");
      showFeedback(els.emailFeedback, `邮件主题：${data.subject}`, "ok");
    } catch (err) {
      showFeedback(els.emailFeedback, err.message, "err");
    } finally {
      els.previewEmailBtn.disabled = false;
    }
  });

  async function sendEmailDigest(fetchFirst) {
    const btn = fetchFirst ? els.fetchAndSendEmailBtn : els.sendEmailBtn;
    const orig = btn.textContent;
    btn.disabled = true;
    btn.textContent = fetchFirst ? "抓取并发送中..." : "发送中...";
    els.emailFeedback.classList.add("hidden");

    try {
      const res = await fetch("/api/email/send", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          to_email: els.emailToInput.value.trim(),
          topic: state.topic,
          bookmarked_only: state.bookmarkedOnly,
          limit: Number(els.emailLimitInput.value) || 10,
          fetch_first: fetchFirst,
        }),
      });
      const data = await res.json();
      if (!res.ok || !data.success) throw new Error(data.error || "发送失败");
      showFeedback(
        els.emailFeedback,
        `发送成功！已将 ${data.count} 条中文科技简报发送至 ${data.to}（主题：${data.subject}）。`,
        "ok"
      );
      if (fetchFirst) await loadArticles();
    } catch (err) {
      showFeedback(els.emailFeedback, err.message, "err");
    } finally {
      btn.disabled = false;
      btn.textContent = orig;
    }
  }

  els.sendEmailBtn.addEventListener("click", () => sendEmailDigest(false));
  els.fetchAndSendEmailBtn.addEventListener("click", async () => {
    const btn = els.fetchAndSendEmailBtn;
    const orig = btn.textContent;
    btn.disabled = true;
    btn.textContent = "抓取并发送 7 封专刊中...";
    els.emailFeedback.classList.add("hidden");

    try {
      const res = await fetch("/api/email/send-daily", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          to_email: els.emailToInput.value.trim(),
          per_edition: Math.min(Math.max(Number(els.emailLimitInput.value) || 5, 1), 10),
          fetch_first: true,
        }),
      });
      const data = await res.json();
      if (!res.ok || !data.success) throw new Error(data.error || "批量发送失败");
      showFeedback(
        els.emailFeedback,
        `已成功发送 ${data.editions_sent}/${data.total_editions} 封主题专刊（共 ${data.total_articles} 篇文章）至 ${data.to}！`,
        "ok"
      );
      await loadArticles();
    } catch (err) {
      showFeedback(els.emailFeedback, err.message, "err");
    } finally {
      btn.disabled = false;
      btn.textContent = orig;
    }
  });

  // RSA Digest Modal
  function closeDigestModal() {
    els.digestModal.classList.add("hidden");
  }

  els.openDigestBtn.addEventListener("click", () => {
    els.digestModal.classList.remove("hidden");
    els.verifyResult.classList.add("hidden");
  });
  els.closeDigestBtn.addEventListener("click", closeDigestModal);
  els.closeDigestBackdrop.addEventListener("click", closeDigestModal);

  els.generateDigestBtn.addEventListener("click", async () => {
    els.generateDigestBtn.disabled = true;
    els.verifyResult.classList.add("hidden");
    try {
      const res = await fetch("/api/digest/sign", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          topic: state.topic,
          bookmarked_only: state.bookmarkedOnly,
          limit: 10,
        }),
      });
      const data = await res.json();
      state.lastDigest = data;
      els.digestOutput.textContent = JSON.stringify(data, null, 2);
      els.verifyDigestBtn.disabled = false;
      els.copyDigestBtn.disabled = false;
    } catch (err) {
      showFeedback(els.verifyResult, err.message, "err");
    } finally {
      els.generateDigestBtn.disabled = false;
    }
  });

  els.verifyDigestBtn.addEventListener("click", async () => {
    if (!state.lastDigest) return;
    const res = await fetch("/api/digest/verify", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        digest: state.lastDigest.digest,
        signature_b64: state.lastDigest.signature_b64,
        public_key_pem: state.lastDigest.public_key_pem,
      }),
    });
    const data = await res.json();
    showFeedback(els.verifyResult, data.message, data.valid ? "ok" : "err");
  });

  els.copyDigestBtn.addEventListener("click", async () => {
    if (!state.lastDigest) return;
    await navigator.clipboard.writeText(JSON.stringify(state.lastDigest, null, 2));
    showFeedback(els.verifyResult, "已复制带 RSA 签名的 JSON 简报。", "ok");
  });

  // Init
  loadHealth();
  loadArticles();
})();
