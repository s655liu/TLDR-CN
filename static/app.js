(() => {
  const state = {
    topic: "all",
    bookmarkedOnly: false,
    source: "all",
    q: "",
    articles: [],
    subscribers: [],
    subscribersStatus: null,
    aiConfig: null,
    maxArticles: 60,
    emailStatus: null,
  };

  let articlesAbortCtrl = null;

  const TOPIC_LABELS = {
    ai: "人工智能",
    cybersecurity: "网络安全 / 密码学",
    crypto: "比特币 / 区块链",
    chips: "芯片 / 半导体",
    tech: "中国科技",
    carney_economy: "卡尼·经济财政",
    carney_policy: "卡尼·新政外交",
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
    statBookmarked: document.getElementById("statBookmarked"),
    statEmail: document.getElementById("statEmail"),
    statSubscribersCard: document.getElementById("statSubscribersCard"),
    topicTabs: document.getElementById("topicTabs"),
    searchInput: document.getElementById("searchInput"),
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
    // Subscribers modal
    subscribersModal: document.getElementById("subscribersModal"),
    openSubscribersBtn: document.getElementById("openSubscribersBtn"),
    closeSubscribersBtn: document.getElementById("closeSubscribersBtn"),
    closeSubscribersBackdrop: document.getElementById("closeSubscribersBackdrop"),
    subscribersBackendBadge: document.getElementById("subscribersBackendBadge"),
    subscribersStatusBox: document.getElementById("subscribersStatusBox"),
    subscriberForm: document.getElementById("subscriberForm"),
    subEmailInput: document.getElementById("subEmailInput"),
    subNameInput: document.getElementById("subNameInput"),
    subEditionsGrid: document.getElementById("subEditionsGrid"),
    saveSubscriberBtn: document.getElementById("saveSubscriberBtn"),
    resetSubscriberBtn: document.getElementById("resetSubscriberBtn"),
    subscribersFeedback: document.getElementById("subscribersFeedback"),
    subscribersCountLabel: document.getElementById("subscribersCountLabel"),
    subscribersList: document.getElementById("subscribersList"),
    // AI model switcher modal
    aiModal: document.getElementById("aiModal"),
    closeAiBtn: document.getElementById("closeAiBtn"),
    closeAiBackdrop: document.getElementById("closeAiBackdrop"),
    aiConfigForm: document.getElementById("aiConfigForm"),
    aiProviderSelect: document.getElementById("aiProviderSelect"),
    aiModelFieldGroup: document.getElementById("aiModelFieldGroup"),
    aiModelInput: document.getElementById("aiModelInput"),
    aiPresetRow: document.getElementById("aiPresetRow"),
    saveAiConfigBtn: document.getElementById("saveAiConfigBtn"),
    resetAiConfigBtn: document.getElementById("resetAiConfigBtn"),
    aiConfigFeedback: document.getElementById("aiConfigFeedback"),
  };

  async function apiJson(url, options = {}) {
    const headers = {
      "X-Requested-With": "TL-DR-CN",
      ...(options.body ? { "Content-Type": "application/json" } : {}),
      ...(options.headers || {}),
    };
    const res = await fetch(url, { ...options, headers });
    let data = {};
    try {
      data = await res.json();
    } catch {
      data = {};
    }
    if (!res.ok || data.success === false) {
      throw new Error(data.error || `请求失败 (${res.status})`);
    }
    return data;
  }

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

  function backendLabel(backend) {
    if (backend === "neon") return "Neon Postgres";
    if (backend === "supabase") return "Supabase";
    return "本地 SQLite";
  }

  function updateEmailStatusBox(emailInfo, subStatus) {
    state.emailStatus = emailInfo;
    if (subStatus) state.subscribersStatus = subStatus;
    const subInfo = state.subscribersStatus;

    if (subInfo && !subInfo.error && subInfo.active_count > 0) {
      els.statEmail.textContent = `${subInfo.active_count} 位活跃 (${backendLabel(subInfo.backend)})`;
    } else if (emailInfo && emailInfo.default_to) {
      els.statEmail.textContent = emailInfo.default_to;
    } else if (subInfo && subInfo.error) {
      els.statEmail.textContent = "订阅库连接异常";
    } else {
      els.statEmail.textContent = "0 位订阅者";
    }

    if (!emailInfo) return;
    const targetNote =
      subInfo && subInfo.active_count > 0
        ? `当前留空收件邮箱将发送给 ${subInfo.active_count} 位活跃订阅者（${backendLabel(subInfo.backend)}）。`
        : emailInfo.default_to
          ? `当前订阅库暂无活跃用户，留空时将回退发送至 ${emailInfo.default_to}。`
          : "当前尚未添加订阅者，请先点击顶部“订阅管理”添加邮箱，或在下方填写测试邮箱。";

    if (emailInfo.configured) {
      showFeedback(
        els.smtpStatusBox,
        `已就绪：将通过 ${emailInfo.smtp_host} (${emailInfo.smtp_user}) 发送中文简报。${targetNote}`,
        "ok"
      );
    } else {
      showFeedback(
        els.smtpStatusBox,
        `尚未配置 Gmail 应用专用密码：请复制 .env.example 为 .env，并填写 SMTP_USER 与 SMTP_APP_PASSWORD。${targetNote}`,
        "err"
      );
    }
  }

  function updateStats(stats) {
    if (!stats) return;
    els.statTotal.textContent = stats.total_articles ?? 0;
    if (els.statBookmarked) {
      els.statBookmarked.textContent = stats.bookmarked ?? 0;
    }
  }

  function renderArticles() {
    if (!state.articles.length) {
      els.articlesContainer.innerHTML = `
        <div class="empty-state">
          <h3>暂无符合条件的资讯</h3>
          <p class="muted">点击右上角 <strong>抓取最新资讯</strong> 即可实时获取中国科技、AI、网络安全、区块链与马克·卡尼新政新闻。</p>
        </div>
      `;
      return;
    }

    els.articlesContainer.innerHTML = state.articles
      .map((a) => {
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

            <div class="tags-row">
              ${tagsHtml}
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
                  删除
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
      const data = await apiJson("/api/health");
      if (data.max_articles) state.maxArticles = data.max_articles;
      if (data.ai_config) state.aiConfig = data.ai_config;
      updateProviderBadge(data.ai);
      updateEmailStatusBox(data.email, data.subscribers);
      updateStats(data.stats);
    } catch (err) {
      showBanner(`状态检查失败：${err.message}`, "err");
    }
  }

  async function loadArticles() {
    if (articlesAbortCtrl) {
      articlesAbortCtrl.abort();
    }
    articlesAbortCtrl = new AbortController();

    const params = new URLSearchParams();
    params.set("limit", String(state.maxArticles || 60));
    if (state.bookmarkedOnly) {
      params.set("bookmarked", "true");
    } else if (state.topic && state.topic !== "all") {
      params.set("topic", state.topic);
    }
    if (state.source !== "all") params.set("source", state.source);
    if (state.q.trim()) params.set("q", state.q.trim());

    try {
      const data = await apiJson(`/api/articles?${params.toString()}`, {
        signal: articlesAbortCtrl.signal,
      });
      state.articles = data.articles || [];
      updateStats(data.stats);
      updateProviderBadge(data.ai);
      renderArticles();
    } catch (err) {
      if (err.name === "AbortError") return;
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
        : "正在从量子位、36氪、IT之家、Solidot、InfoQ、开源中国、钛媒体与 Google News 抓取最新资讯..."
    );

    try {
      const payload = {
        topic: state.bookmarkedOnly ? "all" : state.topic,
        keyword: customKeyword || undefined,
        limit_per_feed: 5,
        max_total: 18,
      };
      const data = await apiJson("/api/fetch", {
        method: "POST",
        body: JSON.stringify(payload),
      });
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
      const data = await apiJson("/api/analyze", {
        method: "POST",
        body: JSON.stringify({
          input_data: input,
          force: els.analyzeForce.checked,
        }),
      });
      showFeedback(
        els.analyzeFeedback,
        data.cached
          ? `已加载缓存摘要 (v${data.article.version})。勾选“强制重新生成新版本”可重新分析。`
          : `已生成中文摘要 (v${data.article.version}) · 引擎：${data.article.ai_provider}。`,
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
    if (!btn || btn.disabled) return;
    const id = btn.dataset.id;
    const action = btn.dataset.action;

    if (action === "bookmark") {
      btn.disabled = true;
      try {
        await apiJson(`/api/articles/${id}/bookmark`, { method: "POST" });
        await loadArticles();
      } catch (err) {
        showBanner(`更新收藏状态失败：${err.message}`, "err");
      } finally {
        btn.disabled = false;
      }
    } else if (action === "reanalyze") {
      const orig = btn.textContent;
      btn.disabled = true;
      btn.textContent = "分析中...";
      try {
        await apiJson(`/api/articles/${id}/reanalyze`, {
          method: "POST",
          body: JSON.stringify({ scrape_full: true }),
        });
        await loadArticles();
      } catch (err) {
        showBanner(`重新生成摘要失败：${err.message}`, "err");
      } finally {
        btn.disabled = false;
        btn.textContent = orig;
      }
    } else if (action === "delete") {
      // Two-click confirmation to prevent accidental permanent deletion
      if (btn.dataset.armed !== "true") {
        btn.dataset.armed = "true";
        btn.textContent = "确认删除?";
        btn.classList.add("danger-confirm");
        setTimeout(() => {
          if (btn.isConnected && btn.dataset.armed === "true") {
            btn.dataset.armed = "false";
            btn.textContent = "删除";
            btn.classList.remove("danger-confirm");
          }
        }, 3000);
        return;
      }
      btn.disabled = true;
      btn.textContent = "删除中...";
      try {
        await apiJson(`/api/articles/${id}`, { method: "DELETE" });
        await loadArticles();
      } catch (err) {
        showBanner(`删除文章失败：${err.message}`, "err");
        btn.disabled = false;
        btn.dataset.armed = "false";
        btn.textContent = "删除";
        btn.classList.remove("danger-confirm");
      }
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
      const data = await apiJson("/api/email/preview", {
        method: "POST",
        body: JSON.stringify({
          topic: state.topic,
          bookmarked_only: state.bookmarkedOnly,
          limit: Math.min(Math.max(Number(els.emailLimitInput.value) || 10, 1), 30),
        }),
      });
      els.emailPreviewFrame.srcdoc = data.html_body;
      els.emailPreviewFrame.classList.remove("hidden");
      showFeedback(els.emailFeedback, `邮件主题：${data.subject}`, "ok");
    } catch (err) {
      showFeedback(els.emailFeedback, err.message, "err");
    } finally {
      els.previewEmailBtn.disabled = false;
    }
  });

  els.sendEmailBtn.addEventListener("click", async () => {
    const btn = els.sendEmailBtn;
    const orig = btn.textContent;
    btn.disabled = true;
    btn.textContent = "发送中...";
    els.emailFeedback.classList.add("hidden");

    try {
      const data = await apiJson("/api/email/send", {
        method: "POST",
        body: JSON.stringify({
          to_email: els.emailToInput.value.trim(),
          topic: state.topic,
          bookmarked_only: state.bookmarkedOnly,
          limit: Math.min(Math.max(Number(els.emailLimitInput.value) || 10, 1), 30),
          fetch_first: false,
        }),
      });
      const recipsText =
        data.recipients_count && data.recipients_count > 1
          ? `${data.recipients_count} 位订阅者`
          : data.to;
      showFeedback(
        els.emailFeedback,
        `发送成功！已将 ${data.count} 条中文简报发送至 ${recipsText}（主题：${data.subject}）。`,
        "ok"
      );
    } catch (err) {
      showFeedback(els.emailFeedback, err.message, "err");
    } finally {
      btn.disabled = false;
      btn.textContent = orig;
    }
  });

  els.fetchAndSendEmailBtn.addEventListener("click", async () => {
    const btn = els.fetchAndSendEmailBtn;
    const orig = btn.textContent;
    const rawLimit = Number(els.emailLimitInput.value) || 5;
    const perEdition = Math.min(Math.max(rawLimit, 1), 10);
    const clampedNote = rawLimit > 10 ? "（7 封专刊模式已自动限制为每封 10 篇）" : "";

    btn.disabled = true;
    btn.textContent = "抓取并发送 7 封专刊中...";
    els.emailFeedback.classList.add("hidden");

    try {
      const data = await apiJson("/api/email/send-daily", {
        method: "POST",
        body: JSON.stringify({
          to_email: els.emailToInput.value.trim(),
          per_edition: perEdition,
          fetch_first: true,
        }),
      });
      const failNote = data.deliveries_failed ? `，失败 ${data.deliveries_failed} 封` : "";
      const targetSummary =
        data.recipients_count && data.recipients_count > 1
          ? `${data.recipients_count} 位订阅者（共投递 ${data.deliveries_sent} 封）`
          : data.to;
      showFeedback(
        els.emailFeedback,
        `已发送 ${data.editions_sent}/${data.total_editions} 个主题专刊${failNote}（共 ${data.total_articles} 篇文章）至 ${targetSummary}${clampedNote}`,
        data.editions_failed || data.deliveries_failed ? "err" : "ok"
      );
      await loadArticles();
    } catch (err) {
      showFeedback(els.emailFeedback, err.message, "err");
    } finally {
      btn.disabled = false;
      btn.textContent = orig;
    }
  });

  // Subscribers Modal (Supabase / SQLite)
  function closeSubscribersModal() {
    els.subscribersModal.classList.add("hidden");
  }

  function getSelectedEditionCheckboxes() {
    return Array.from(els.subEditionsGrid.querySelectorAll('input[name="subEdition"]:checked')).map(
      (el) => el.value
    );
  }

  function setSelectedEditionCheckboxes(editions) {
    const set = new Set(editions || []);
    els.subEditionsGrid.querySelectorAll('input[name="subEdition"]').forEach((el) => {
      el.checked = set.has(el.value);
    });
  }

  function resetSubscriberForm() {
    els.subEmailInput.value = "";
    els.subNameInput.value = "";
    els.subEditionsGrid.querySelectorAll('input[name="subEdition"]').forEach((el) => {
      el.checked = true;
    });
    els.saveSubscriberBtn.textContent = "保存订阅";
  }

  function renderSubscribersList() {
    const subs = state.subscribers || [];
    const activeCount = subs.filter((s) => s.active).length;
    els.subscribersCountLabel.textContent = `${activeCount} 位活跃 / 共 ${subs.length} 位`;

    if (!subs.length) {
      els.subscribersList.innerHTML =
        '<p class="muted">暂无订阅者。在上方输入邮箱并选择专刊即可添加，GitHub Actions 每日发送时会自动读取。</p>';
      return;
    }

    els.subscribersList.innerHTML = subs
      .map((s) => {
        const chips = (s.editions || [])
          .map((t) => `<span class="topic-tag">${escapeHtml(TOPIC_LABELS[t] || t)}</span>`)
          .join("");
        const statusCls = s.active ? "positive" : "neutral";
        const statusLabel = s.active ? "活跃" : "已暂停";
        const namePart = s.name ? `<span class="sub-name">${escapeHtml(s.name)}</span>` : "";

        return `
          <div class="sub-item ${s.active ? "" : "sub-item-paused"}" data-id="${escapeHtml(s.id)}">
            <div class="sub-item-main">
              <div class="sub-item-head">
                <strong class="sub-email">${escapeHtml(s.email)}</strong>
                ${namePart}
                <span class="sent-pill ${statusCls}">${statusLabel}</span>
              </div>
              <div class="tags-row">${chips}</div>
            </div>
            <div class="sub-item-actions">
              <button type="button" class="icon-btn" data-sub-action="edit" data-id="${escapeHtml(s.id)}">编辑</button>
              <button type="button" class="icon-btn" data-sub-action="toggle" data-id="${escapeHtml(s.id)}" data-active="${s.active ? "1" : "0"}">
                ${s.active ? "暂停" : "启用"}
              </button>
              <button type="button" class="icon-btn" data-sub-action="delete" data-id="${escapeHtml(s.id)}">移除</button>
            </div>
          </div>
        `;
      })
      .join("");
  }

  async function loadSubscribers() {
    els.subscribersList.innerHTML = '<p class="muted">正在加载订阅列表...</p>';
    try {
      const data = await apiJson("/api/subscribers");
      state.subscribers = data.subscribers || [];
      const isRemote = data.backend === "neon" || data.backend === "supabase";
      const label = backendLabel(data.backend);
      els.subscribersBackendBadge.textContent = label;
      els.subscribersBackendBadge.classList.toggle("supabase", isRemote);
      showFeedback(
        els.subscribersStatusBox,
        isRemote
          ? `已连接 ${label} 订阅表：在此添加或修改的邮箱会实时同步给 GitHub Actions 每日定时发送。`
          : "当前为本地 SQLite 回退模式：若要让 GitHub Actions 每日自动读取此订阅列表，请在 .env 和 GitHub Secrets 中配置 Neon DATABASE_URL。",
        isRemote ? "ok" : "err"
      );
      renderSubscribersList();
      updateEmailStatusBox(state.emailStatus, {
        backend: data.backend,
        remote_configured: data.remote_configured,
        neon_configured: data.neon_configured,
        supabase_configured: data.supabase_configured,
        active_count: data.active_count,
        total_count: data.total_count,
        error: null,
      });
    } catch (err) {
      els.subscribersBackendBadge.textContent = "连接异常";
      els.subscribersBackendBadge.classList.remove("supabase");
      showFeedback(els.subscribersStatusBox, `读取订阅列表失败：${err.message}`, "err");
      els.subscribersList.innerHTML = '<p class="muted">无法加载订阅列表，请检查数据库配置。</p>';
    }
  }

  function openSubscribersModal() {
    els.subscribersModal.classList.remove("hidden");
    els.subscribersFeedback.classList.add("hidden");
    loadSubscribers();
  }

  els.openSubscribersBtn.addEventListener("click", openSubscribersModal);
  els.statSubscribersCard.addEventListener("click", openSubscribersModal);
  els.statSubscribersCard.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      openSubscribersModal();
    }
  });
  els.closeSubscribersBtn.addEventListener("click", closeSubscribersModal);
  els.closeSubscribersBackdrop.addEventListener("click", closeSubscribersModal);
  els.resetSubscriberBtn.addEventListener("click", () => {
    resetSubscriberForm();
    els.subscribersFeedback.classList.add("hidden");
  });

  els.subscribersModal.addEventListener("click", (e) => {
    const presetBtn = e.target.closest("button[data-preset]");
    if (!presetBtn) return;
    const preset = presetBtn.dataset.preset;
    els.subEditionsGrid.querySelectorAll('input[name="subEdition"]').forEach((el) => {
      if (preset === "all") el.checked = true;
      else el.checked = el.dataset.group === preset;
    });
  });

  els.subscriberForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const email = els.subEmailInput.value.trim();
    const name = els.subNameInput.value.trim();
    const editions = getSelectedEditionCheckboxes();

    if (!email) {
      showFeedback(els.subscribersFeedback, "请输入订阅邮箱地址。", "err");
      return;
    }
    if (!editions.length) {
      showFeedback(els.subscribersFeedback, "请至少勾选 1 个订阅专刊。", "err");
      return;
    }

    const orig = els.saveSubscriberBtn.textContent;
    els.saveSubscriberBtn.disabled = true;
    els.saveSubscriberBtn.textContent = "保存中...";
    els.subscribersFeedback.classList.add("hidden");

    try {
      const data = await apiJson("/api/subscribers", {
        method: "POST",
        body: JSON.stringify({ email, name, editions, active: true }),
      });
      showFeedback(
        els.subscribersFeedback,
        data.created
          ? `已新增订阅者 ${data.subscriber.email}（${data.subscriber.editions.length} 刊）。`
          : `已更新订阅者 ${data.subscriber.email} 的专刊设置（${data.subscriber.editions.length} 刊）。`,
        "ok"
      );
      resetSubscriberForm();
      await loadSubscribers();
    } catch (err) {
      showFeedback(els.subscribersFeedback, err.message, "err");
    } finally {
      els.saveSubscriberBtn.disabled = false;
      els.saveSubscriberBtn.textContent = orig;
    }
  });

  els.subscribersList.addEventListener("click", async (e) => {
    const btn = e.target.closest("button[data-sub-action]");
    if (!btn || btn.disabled) return;
    const id = btn.dataset.id;
    const action = btn.dataset.subAction;

    if (action === "edit") {
      const target = state.subscribers.find((s) => s.id === id);
      if (!target) return;
      els.subEmailInput.value = target.email;
      els.subNameInput.value = target.name || "";
      setSelectedEditionCheckboxes(target.editions);
      els.saveSubscriberBtn.textContent = "更新订阅";
      els.subEmailInput.focus();
      showFeedback(els.subscribersFeedback, `正在编辑 ${target.email}，修改勾选后点击“更新订阅”。`, "ok");
      return;
    }

    if (action === "toggle") {
      const nextActive = btn.dataset.active !== "1";
      btn.disabled = true;
      try {
        await apiJson(`/api/subscribers/${encodeURIComponent(id)}`, {
          method: "PATCH",
          body: JSON.stringify({ active: nextActive }),
        });
        showFeedback(els.subscribersFeedback, nextActive ? "已重新启用该订阅者。" : "已暂停该订阅者。", "ok");
        await loadSubscribers();
      } catch (err) {
        showFeedback(els.subscribersFeedback, err.message, "err");
        btn.disabled = false;
      }
      return;
    }

    if (action === "delete") {
      if (btn.dataset.armed !== "true") {
        btn.dataset.armed = "true";
        btn.textContent = "确认移除?";
        btn.classList.add("danger-confirm");
        setTimeout(() => {
          if (btn.isConnected && btn.dataset.armed === "true") {
            btn.dataset.armed = "false";
            btn.textContent = "移除";
            btn.classList.remove("danger-confirm");
          }
        }, 3000);
        return;
      }
      btn.disabled = true;
      btn.textContent = "移除中...";
      try {
        await apiJson(`/api/subscribers/${encodeURIComponent(id)}`, { method: "DELETE" });
        showFeedback(els.subscribersFeedback, "已移除该订阅者。", "ok");
        await loadSubscribers();
      } catch (err) {
        showFeedback(els.subscribersFeedback, err.message, "err");
        btn.disabled = false;
        btn.dataset.armed = "false";
        btn.textContent = "移除";
        btn.classList.remove("danger-confirm");
      }
    }
  });

  // AI Model Switcher Modal
  function closeAiModal() {
    els.aiModal.classList.add("hidden");
  }

  function renderAiPresets(providerId) {
    const cfg = state.aiConfig;
    if (!cfg || !Array.isArray(cfg.providers)) return;

    const effectiveId = providerId === "auto" ? cfg.active?.provider : providerId;
    const providerMeta = cfg.providers.find((p) => p.id === providerId);
    const presetSource = cfg.providers.find((p) => p.id === effectiveId) || providerMeta;
    const isOffline = providerId === "offline" || (providerId === "auto" && effectiveId === "offline");

    els.aiModelFieldGroup.classList.toggle("hidden", isOffline);
    if (isOffline) {
      els.aiPresetRow.classList.add("hidden");
      els.aiPresetRow.innerHTML = "";
      return;
    }

    const presets = (presetSource && presetSource.presets) || [];
    if (!presets.length) {
      els.aiPresetRow.classList.add("hidden");
      els.aiPresetRow.innerHTML = "";
      return;
    }

    els.aiPresetRow.classList.remove("hidden");
    els.aiPresetRow.innerHTML =
      '<span class="field-label-inline">常用模型：</span>' +
      presets
        .map(
          (m) =>
            `<button type="button" class="btn btn-ghost btn-sm ai-preset-chip" data-model="${escapeHtml(m)}">${escapeHtml(m)}</button>`
        )
        .join("");
  }

  function populateAiModal(cfg) {
    state.aiConfig = cfg;
    const providers = cfg.providers || [];
    els.aiProviderSelect.innerHTML = providers
      .map((p) => {
        const suffix = p.configured ? "" : "（未配置 Key）";
        const disabledAttr = p.configured ? "" : "disabled";
        return `<option value="${escapeHtml(p.id)}" ${disabledAttr}>${escapeHtml(p.label + suffix)}</option>`;
      })
      .join("");

    const selectedProvider = cfg.override?.provider || cfg.active?.provider || "auto";
    els.aiProviderSelect.value = selectedProvider;
    els.aiModelInput.value =
      cfg.override?.model || (selectedProvider === "offline" ? "" : cfg.active?.model || "");
    renderAiPresets(selectedProvider);
  }

  async function openAiModal() {
    els.aiModal.classList.remove("hidden");
    els.aiConfigFeedback.classList.add("hidden");
    try {
      const cfg = await apiJson("/api/ai/config");
      populateAiModal(cfg);
    } catch (err) {
      showFeedback(els.aiConfigFeedback, `读取 AI 配置失败：${err.message}`, "err");
    }
  }

  els.providerPill.addEventListener("click", openAiModal);
  els.closeAiBtn.addEventListener("click", closeAiModal);
  els.closeAiBackdrop.addEventListener("click", closeAiModal);

  els.aiProviderSelect.addEventListener("change", () => {
    const providerId = els.aiProviderSelect.value;
    const meta = (state.aiConfig?.providers || []).find((p) => p.id === providerId);
    if (providerId === "offline") {
      els.aiModelInput.value = "";
    } else if (meta && meta.default_model) {
      els.aiModelInput.value = meta.default_model;
    } else {
      els.aiModelInput.value = "";
    }
    renderAiPresets(providerId);
  });

  els.aiPresetRow.addEventListener("click", (e) => {
    const chip = e.target.closest("button[data-model]");
    if (!chip) return;
    els.aiModelInput.value = chip.dataset.model;
    els.aiModelInput.focus();
  });

  els.aiConfigForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const provider = els.aiProviderSelect.value;
    const model = els.aiModelInput.value.trim();

    els.saveAiConfigBtn.disabled = true;
    els.saveAiConfigBtn.textContent = "应用中...";
    els.aiConfigFeedback.classList.add("hidden");
    try {
      const cfg = await apiJson("/api/ai/config", {
        method: "POST",
        body: JSON.stringify({ provider, model }),
      });
      populateAiModal(cfg);
      updateProviderBadge(cfg.active);
      showFeedback(
        els.aiConfigFeedback,
        `已切换为 ${cfg.active.provider} (${cfg.active.model})。`,
        "ok"
      );
    } catch (err) {
      showFeedback(els.aiConfigFeedback, err.message, "err");
    } finally {
      els.saveAiConfigBtn.disabled = false;
      els.saveAiConfigBtn.textContent = "应用模型";
    }
  });

  els.resetAiConfigBtn.addEventListener("click", async () => {
    els.resetAiConfigBtn.disabled = true;
    els.aiConfigFeedback.classList.add("hidden");
    try {
      const cfg = await apiJson("/api/ai/config", {
        method: "POST",
        body: JSON.stringify({ reset: true }),
      });
      populateAiModal(cfg);
      updateProviderBadge(cfg.active);
      showFeedback(
        els.aiConfigFeedback,
        `已恢复 .env 默认配置：${cfg.active.provider} (${cfg.active.model})。`,
        "ok"
      );
    } catch (err) {
      showFeedback(els.aiConfigFeedback, err.message, "err");
    } finally {
      els.resetAiConfigBtn.disabled = false;
    }
  });

  // Escape key dismisses active modal
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (!els.emailModal.classList.contains("hidden")) closeEmailModal();
    if (!els.subscribersModal.classList.contains("hidden")) closeSubscribersModal();
    if (!els.aiModal.classList.contains("hidden")) closeAiModal();
  });

  // Init
  loadHealth();
  loadArticles();
})();
