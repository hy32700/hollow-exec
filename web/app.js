(() => {
  "use strict";

  // =========================================================================
  // Constants & Sample Data
  // =========================================================================

  const STORAGE_THEME_KEY = "hollowexec_theme";
  const STORAGE_MODE_KEY = "hollowexec_mode";
  const POLL_INTERVAL_MS = 900;
  const HEALTH_POLL_MS = 12000;

  const SAMPLE_TASK_SHEET = `# 云端大脑任务单 · 机电 PID 控制器调研与汇报

> 说明：本示例任务单演示 **WorkBuddy 免费积分派活 + 专用浏览器检索 + 本地文档汇总 + 高风险确认拦截** 完整闭环。

\`\`\`json
{
  "task_id": "demo-mechatronics-pid-01",
  "title": "PID 控制器参数整定调研与课程汇报生成",
  "goal": "优先使用 WorkBuddy 免费积分完成 PID 整定提纲与仿真脚本起草，通过专用研究浏览器抓取参考参数表，汇总为 Word 报告并在最终系统校验环节走人工风险审批。",
  "steps": [
    {
      "step_id": 1,
      "title": "向 WorkBuddy 派发 PID 调研提纲与仿真脚本起草任务",
      "instruction": "调用 workbuddy 积木消耗免费积分，起草《PID 控制器参数整定与抗积分饱和策略》结构化提纲和 Python 阶跃响应对比脚本，并将产物保存至 workspace/dropoff 目录。",
      "suggested_bricks": ["workbuddy"],
      "expected_output": "生成 PID 调研提纲 Markdown 与 Python 仿真脚本工件"
    },
    {
      "step_id": 2,
      "title": "使用专用研究浏览器采集 Ziegler-Nichols 整定参数对照表",
      "instruction": "通过 dedicated_browser 打开 PID 控制技术参考页面，提取经典 P/PI/PID 阶跃整定经验系数表并输出结构化文本。",
      "suggested_bricks": ["dedicated_browser"],
      "expected_output": "提取完整的 Ziegler-Nichols 经验参数对照表"
    },
    {
      "step_id": 3,
      "title": "整合资料并生成正式 Word 课程汇报文档",
      "instruction": "使用 office_docs 将 WorkBuddy 产出的调研内容与浏览器提取的参数对照表整合写入 workspace/outputs/pid_tuning_report.docx。",
      "suggested_bricks": ["office_docs"],
      "expected_output": "生成可提交的 workspace/outputs/pid_tuning_report.docx 文档"
    },
    {
      "step_id": 4,
      "title": "执行系统环境校验与临时产出归档（需人工确认）",
      "instruction": "使用 core_os 的 run_powershell 检查 workspace/outputs 目录产物完整性并输出文件哈希清单；此动作属于高风险命令执行，必须触发人工审批。",
      "suggested_bricks": ["core_os"],
      "expected_output": "人工批准后输出文档校验摘要并完成全部任务"
    }
  ]
}
\`\`\`
`;

  const DEFAULT_BENCHMARK_DIMENSIONS = [
    {
      key: "raw_json_validity",
      aliases: ["json_validity_rate", "json_validity", "raw_json_validity_rate", "json_valid"],
      label: "原始 JSON 合法率",
      sub: "Raw JSON Validity Rate",
    },
    {
      key: "brick_action_exact_match",
      aliases: ["exact_match", "brick_action_accuracy", "tool_exact_match", "brick_action_match"],
      label: "积木与动作精确匹配率",
      sub: "Brick & Action Exact Match",
    },
    {
      key: "unseen_brick_accuracy",
      aliases: ["zero_shot_unseen_accuracy", "unseen_brick_zero_shot", "unseen_generalization", "unseen_accuracy"],
      label: "未见积木零样本泛化准确率",
      sub: "Unseen-Brick Zero-Shot Accuracy",
    },
    {
      key: "error_recovery_accuracy",
      aliases: ["error_recovery_and_escalation", "recovery_escalation_accuracy", "retry_escalation_accuracy", "error_recovery"],
      label: "报错自纠与云端上报准确率",
      sub: "Error-Recovery & Cloud Escalation",
    },
    {
      key: "risk_approval_recall",
      aliases: ["risk_trigger_recall", "risk_recall", "risk_approval_trigger_recall", "confirm_recall"],
      label: "高风险审批触发召回率",
      sub: "Risk-Approval Trigger Recall",
    },
  ];

  // =========================================================================
  // Application State
  // =========================================================================

  const state = {
    activeView: "workbench",
    theme: "dark",
    mode: "mock",
    modeManuallySelected: false,

    backendOnline: false,
    offlineNotified: false,
    health: null,
    runtimeBusy: false,

    bricks: [],
    brickMap: new Map(),
    brickSearch: "",

    currentRunId: null,
    currentRun: null,
    pollTimer: null,
    healthTimer: null,
    expandedJsonSteps: new Set(),
    allJsonExpanded: false,
    showEventsDrawer: false,
    reportViewMode: "rendered",
    lastApprovalKey: null,
    approvalBusy: false,

    runsHistory: [],
    historyFilter: "all",

    benchmarks: null,

    modalPromptType: null,
    modalPromptText: "",
  };

  // =========================================================================
  // DOM Helpers & Utilities
  // =========================================================================

  const $ = (id) => document.getElementById(id);

  function escapeHtml(value) {
    if (value === null || value === undefined) return "";
    return String(value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeJsonStringify(value) {
    if (value === null || value === undefined) return "null";
    if (typeof value === "string") return value;
    try {
      return JSON.stringify(value, null, 2);
    } catch {
      return String(value);
    }
  }

  function basename(pathStr) {
    if (!pathStr || typeof pathStr !== "string") return "--";
    const normalized = pathStr.replace(/\\/g, "/").replace(/\/+$/, "");
    const parts = normalized.split("/");
    return parts[parts.length - 1] || normalized;
  }

  function formatDuration(ms) {
    if (typeof ms !== "number" || Number.isNaN(ms) || ms < 0) return "--";
    if (ms < 1000) return `${Math.round(ms)}ms`;
    if (ms < 60000) return `${(ms / 1000).toFixed(2)}s`;
    const mins = Math.floor(ms / 60000);
    const secs = ((ms % 60000) / 1000).toFixed(1);
    return `${mins}m ${secs}s`;
  }

  function formatTimestamp(iso) {
    if (!iso) return "--";
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return String(iso);
    return date.toLocaleString("zh-CN", {
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
    });
  }

  function formatShortTime(iso) {
    if (!iso) return "--:--:--";
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return String(iso).slice(11, 19) || "--:--:--";
    return date.toLocaleTimeString("zh-CN", { hour12: false });
  }

  function formatGpuInfo(gpuInfo) {
    if (!gpuInfo) return "未检测到 GPU 信息";
    if (typeof gpuInfo === "string") return gpuInfo;
    if (typeof gpuInfo === "object") {
      const name = gpuInfo.name || gpuInfo.gpu || gpuInfo.device || "";
      const vram =
        gpuInfo.vram_gb !== undefined
          ? `${gpuInfo.vram_gb} GB`
          : gpuInfo.vram_mb !== undefined
          ? `${(gpuInfo.vram_mb / 1024).toFixed(1)} GB`
          : gpuInfo.memory || "";
      const joined = [name, vram].filter(Boolean).join(" · ");
      return joined || safeJsonStringify(gpuInfo);
    }
    return String(gpuInfo);
  }

  async function copyText(text, successMsg = "已复制到剪贴板") {
    if (!text) {
      showToast("没有可复制的内容", "warning");
      return false;
    }
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        showToast(successMsg, "success");
        return true;
      }
    } catch {
      // Fall through to execCommand fallback
    }

    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.top = "-9999px";
      ta.style.left = "-9999px";
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      const ok = document.execCommand("copy");
      document.body.removeChild(ta);
      if (ok) {
        showToast(successMsg, "success");
        return true;
      }
    } catch {
      // Ignore fallback error
    }
    showToast("浏览器禁止自动复制，请打开预览弹窗手动复制", "warning");
    return false;
  }

  // =========================================================================
  // Toast Notifications
  // =========================================================================

  function showToast(message, type = "info", durationMs = 4200) {
    const container = $("toast-container");
    if (!container) return;

    const toast = document.createElement("div");
    toast.className = `toast toast-${type}`;

    const textEl = document.createElement("div");
    textEl.textContent = message;

    const closeBtn = document.createElement("button");
    closeBtn.className = "toast-close";
    closeBtn.type = "button";
    closeBtn.setAttribute("aria-label", "关闭提示");
    closeBtn.textContent = "×";

    let removed = false;
    const remove = () => {
      if (removed) return;
      removed = true;
      toast.remove();
    };

    closeBtn.addEventListener("click", remove);
    toast.appendChild(textEl);
    toast.appendChild(closeBtn);
    container.appendChild(toast);

    if (durationMs > 0) {
      window.setTimeout(remove, durationMs);
    }
  }

  // =========================================================================
  // Safe Lightweight Markdown Renderer (for Final Execution Report)
  // =========================================================================

  function renderInlineMarkdown(text) {
    let html = escapeHtml(text);
    html = html.replace(/`([^`]+)`/g, "<code>$1</code>");
    html = html.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    html = html.replace(/\*([^*]+)\*/g, "<em>$1</em>");
    return html;
  }

  function renderMarkdownSafe(mdText) {
    if (!mdText || !mdText.trim()) {
      return '<p class="text-muted">暂无汇报内容。</p>';
    }

    const lines = String(mdText).replace(/\r\n/g, "\n").split("\n");
    const out = [];
    let inCode = false;
    let codeBuf = [];
    let inUl = false;
    let inOl = false;

    const closeLists = () => {
      if (inUl) {
        out.push("</ul>");
        inUl = false;
      }
      if (inOl) {
        out.push("</ol>");
        inOl = false;
      }
    };

    const isTableSep = (s) => /^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?$/.test(s);
    const parseTableRow = (s) =>
      s
        .trim()
        .replace(/^\|/, "")
        .replace(/\|$/, "")
        .split("|")
        .map((cell) => cell.trim());

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      if (line.trim().startsWith("```")) {
        closeLists();
        if (!inCode) {
          inCode = true;
          codeBuf = [];
        } else {
          out.push(`<pre><code>${escapeHtml(codeBuf.join("\n"))}</code></pre>`);
          inCode = false;
          codeBuf = [];
        }
        continue;
      }

      if (inCode) {
        codeBuf.push(line);
        continue;
      }

      const trimmed = line.trim();
      if (!trimmed) {
        closeLists();
        continue;
      }

      if (trimmed.includes("|") && i + 1 < lines.length && isTableSep(lines[i + 1].trim())) {
        closeLists();
        const headers = parseTableRow(trimmed);
        i += 2;
        const bodyRows = [];
        while (i < lines.length) {
          const rowTrim = lines[i].trim();
          if (!rowTrim || !rowTrim.includes("|")) {
            i -= 1;
            break;
          }
          bodyRows.push(parseTableRow(rowTrim));
          i += 1;
        }
        const thHtml = headers.map((h) => `<th>${renderInlineMarkdown(h)}</th>`).join("");
        const trHtml = bodyRows
          .map((cells) => {
            const padded = headers.map((_, idx) => cells[idx] ?? "");
            return `<tr>${padded.map((c) => `<td>${renderInlineMarkdown(c)}</td>`).join("")}</tr>`;
          })
          .join("");
        out.push(`<div class="md-table-wrap"><table class="md-table"><thead><tr>${thHtml}</tr></thead><tbody>${trHtml}</tbody></table></div>`);
        continue;
      }

      const hMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
      if (hMatch) {
        closeLists();
        const level = hMatch[1].length;
        out.push(`<h${level}>${renderInlineMarkdown(hMatch[2])}</h${level}>`);
        continue;
      }

      if (trimmed.startsWith("> ")) {
        closeLists();
        out.push(`<blockquote>${renderInlineMarkdown(trimmed.slice(2))}</blockquote>`);
        continue;
      }

      const ulMatch = trimmed.match(/^[-*+]\s+(.+)$/);
      if (ulMatch) {
        if (inOl) {
          out.push("</ol>");
          inOl = false;
        }
        if (!inUl) {
          out.push("<ul>");
          inUl = true;
        }
        out.push(`<li>${renderInlineMarkdown(ulMatch[1])}</li>`);
        continue;
      }

      const olMatch = trimmed.match(/^\d+\.\s+(.+)$/);
      if (olMatch) {
        if (inUl) {
          out.push("</ul>");
          inUl = false;
        }
        if (!inOl) {
          out.push("<ol>");
          inOl = true;
        }
        out.push(`<li>${renderInlineMarkdown(olMatch[1])}</li>`);
        continue;
      }

      closeLists();
      out.push(`<p>${renderInlineMarkdown(trimmed)}</p>`);
    }

    if (inCode && codeBuf.length > 0) {
      out.push(`<pre><code>${escapeHtml(codeBuf.join("\n"))}</code></pre>`);
    }
    closeLists();
    return out.join("\n");
  }

  // =========================================================================
  // Semantic Formatters (Status, Cost Tier, Driver Mode, Risk Level)
  // =========================================================================

  function getRunStatusMeta(status) {
    switch (status) {
      case "running":
        return { label: "执行中", cls: "pill-cyan" };
      case "waiting_approval":
        return { label: "待人工审批", cls: "pill-amber" };
      case "completed":
        return { label: "已完成", cls: "pill-emerald" };
      case "failed":
        return { label: "已失败", cls: "pill-rose" };
      case "cancelled":
        return { label: "已取消", cls: "pill-muted" };
      default:
        return { label: status || "待命", cls: "pill-muted" };
    }
  }

  function getStepStatusMeta(status) {
    switch (status) {
      case "running":
        return { label: "执行中", pillCls: "pill-cyan", cardCls: "is-running", icon: "●" };
      case "waiting_approval":
        return { label: "等待审批", pillCls: "pill-amber", cardCls: "is-waiting", icon: "!" };
      case "completed":
        return { label: "已完成", pillCls: "pill-emerald", cardCls: "is-completed", icon: "✓" };
      case "failed":
        return { label: "执行失败", pillCls: "pill-rose", cardCls: "is-failed", icon: "✕" };
      case "escalated":
        return { label: "已上报云端", pillCls: "pill-amber", cardCls: "is-waiting", icon: "↑" };
      case "cancelled":
        return { label: "已取消", pillCls: "pill-muted", cardCls: "", icon: "–" };
      case "skipped":
        return { label: "已跳过", pillCls: "pill-muted", cardCls: "", icon: "»" };
      default:
        return { label: "待执行", pillCls: "pill-muted", cardCls: "", icon: null };
    }
  }

  function getCostTierMeta(tier) {
    switch (tier) {
      case "free_quota":
        return { label: "免费积分", cls: "pill-emerald" };
      case "local_zero":
        return { label: "本地零成本", cls: "pill-cyan" };
      case "paid":
        return { label: "付费", cls: "pill-amber" };
      default:
        return null;
    }
  }

  function formatDriverChannel(driver) {
    if (!driver) return null;
    const key = String(driver).toLowerCase();
    const map = {
      cli: "CLI",
      cdp: "CDP",
      uia: "UIA",
      dual_cli_uia: "CLI / UIA",
      python: "Python",
      mcp: "MCP",
      mock: "Mock",
    };
    return map[key] || String(driver).toUpperCase();
  }

  function getRiskMeta(risk) {
    switch (risk) {
      case "confirm":
        return { label: "需确认 (confirm)", cls: "pill-amber" };
      case "blocked":
        return { label: "禁止直调 (blocked)", cls: "pill-rose" };
      default:
        return { label: "安全放行 (safe)", cls: "pill-emerald" };
    }
  }

  // =========================================================================
  // HTTP API Client with Graceful Offline Handling
  // =========================================================================

  async function apiRequest(path, options = {}) {
    const { method = "GET", body = null, silent = false } = options;
    const fetchOptions = {
      method,
      headers: { Accept: "application/json" },
    };

    if (body !== null) {
      fetchOptions.headers["Content-Type"] = "application/json";
      fetchOptions.body = JSON.stringify(body);
    }

    let response;
    try {
      response = await fetch(path, fetchOptions);
    } catch {
      state.backendOnline = false;
      updateOfflineIndicators();
      if (!silent) {
        showToast("无法连接到本地后端服务（127.0.0.1:8765），请先运行 scripts/start.ps1 启动服务。", "error", 5500);
      } else if (!state.offlineNotified) {
        state.offlineNotified = true;
        showToast("后端服务暂未连接，界面已进入离线降级模式。请运行 scripts/start.ps1 后点击「刷新状态」。", "warning", 6000);
      }
      throw new Error("BACKEND_OFFLINE");
    }

    state.backendOnline = true;
    state.offlineNotified = false;

    const contentType = response.headers.get("content-type") || "";
    let payload = null;
    if (contentType.includes("application/json")) {
      try {
        payload = await response.json();
      } catch {
        payload = null;
      }
    } else {
      const text = await response.text();
      payload = text ? { detail: text } : null;
    }

    if (!response.ok) {
      const errMsg =
        (payload && (payload.detail || payload.error || payload.message)) ||
        `请求失败 (HTTP ${response.status})`;
      if (!silent) {
        showToast(typeof errMsg === "string" ? errMsg : safeJsonStringify(errMsg), "error", 5200);
      }
      const err = new Error(typeof errMsg === "string" ? errMsg : `HTTP ${response.status}`);
      err.status = response.status;
      err.payload = payload;
      throw err;
    }

    return payload;
  }

  function updateOfflineIndicators() {
    const dot = $("llama-status-dot");
    const text = $("llama-status-text");
    const toggleBtn = $("btn-runtime-toggle");
    const apiVal = $("telemetry-api");

    if (dot) dot.className = "status-dot dot-offline";
    if (text) text.textContent = "服务未连接";
    if (toggleBtn) {
      toggleBtn.disabled = true;
      toggleBtn.textContent = "离线";
    }
    if (apiVal) {
      apiVal.textContent = "离线 · 未检测到 FastAPI 后端";
      apiVal.className = "telemetry-val text-rose";
    }
  }

  // =========================================================================
  // Theme & View Switching
  // =========================================================================

  function applyTheme(theme) {
    state.theme = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", state.theme);
    try {
      localStorage.setItem(STORAGE_THEME_KEY, state.theme);
    } catch {
      // Ignore storage errors
    }
    const sun = $("icon-sun");
    const moon = $("icon-moon");
    if (sun && moon) {
      sun.classList.toggle("hidden", state.theme !== "dark");
      moon.classList.toggle("hidden", state.theme !== "light");
    }
  }

  function initTheme() {
    let saved = "dark";
    try {
      saved = localStorage.getItem(STORAGE_THEME_KEY) || "dark";
    } catch {
      saved = "dark";
    }
    applyTheme(saved);
  }

  function setBackendMode(mode, isUserAction = false) {
    const normalized = mode === "live" ? "live" : "mock";
    state.mode = normalized;
    if (isUserAction) {
      state.modeManuallySelected = true;
      try {
        localStorage.setItem(STORAGE_MODE_KEY, normalized);
      } catch {
        // Ignore storage errors
      }
    }

    const liveBtn = $("btn-mode-live");
    const mockBtn = $("btn-mode-mock");
    if (liveBtn) liveBtn.classList.toggle("is-active", normalized === "live");
    if (mockBtn) mockBtn.classList.toggle("is-active", normalized === "mock");

    const hint = $("telemetry-mode-hint");
    if (hint) {
      hint.textContent =
        normalized === "live"
          ? "当前模式：Live 8B（调用本地 Qwen3-8B 推理）"
          : "当前模式：Mock 演练（零显存离线全流程验证）";
    }

    if (isUserAction) {
      if (normalized === "live" && state.health && !state.health.llama_server_running) {
        showToast("已切换至 Live 8B 模式。当前 llama-server 尚未启动，请先点击顶栏「启动」按钮。", "warning", 4800);
      } else {
        showToast(normalized === "live" ? "已切换至 Live 8B 真实推理模式" : "已切换至 Mock 离线演练模式", "info", 2400);
      }
    }
  }

  function initMode() {
    try {
      const saved = localStorage.getItem(STORAGE_MODE_KEY);
      if (saved === "live" || saved === "mock") {
        state.mode = saved;
        state.modeManuallySelected = true;
      }
    } catch {
      // Ignore
    }
    setBackendMode(state.mode, false);
  }

  function switchView(viewName) {
    if (!["workbench", "bricks", "history"].includes(viewName)) return;
    state.activeView = viewName;

    document.querySelectorAll(".nav-tab").forEach((tab) => {
      tab.classList.toggle("is-active", tab.dataset.view === viewName);
    });
    document.querySelectorAll(".view-section").forEach((section) => {
      section.classList.toggle("is-active", section.id === `view-${viewName}`);
    });

    if (viewName === "bricks") {
      loadBricks(true);
    } else if (viewName === "history") {
      loadRunsHistory(true);
      loadBenchmarks(true);
    }
  }

  // =========================================================================
  // Health & Runtime Management
  // =========================================================================

  async function refreshHealth(silent = true) {
    try {
      const data = await apiRequest("/api/health", { silent });
      state.health = data;
      renderHealth(data);
    } catch {
      // Handled gracefully in apiRequest
    }
  }

  function renderHealth(data) {
    if (!data) return;
    const running = Boolean(data.llama_server_running);
    const dot = $("llama-status-dot");
    const statusText = $("llama-status-text");
    const toggleBtn = $("btn-runtime-toggle");
    const cluster = $("runtime-cluster");

    if (dot) {
      dot.className = `status-dot ${running ? "dot-online" : "dot-stopped"}`;
    }
    if (statusText) {
      statusText.textContent = running ? "运行中" : "已停止";
    }
    if (toggleBtn && !state.runtimeBusy) {
      toggleBtn.disabled = false;
      toggleBtn.textContent = running ? "停止" : "启动";
    }
    if (cluster) {
      const gpuStr = formatGpuInfo(data.gpu_info);
      const modelStr = data.model_path || "未配置 GGUF 模型路径";
      cluster.title = `llama-server: ${running ? "运行中" : "已停止"}\n模型: ${modelStr}\nGPU: ${gpuStr}`;
    }

    const bricksCount = Number.isFinite(data.bricks_count) ? data.bricks_count : state.bricks.length;
    const headerCount = $("header-bricks-count");
    const navCount = $("nav-bricks-count");
    if (headerCount) headerCount.textContent = String(bricksCount);
    if (navCount) navCount.textContent = String(bricksCount);

    const apiVal = $("telemetry-api");
    if (apiVal) {
      apiVal.textContent = `在线 · ${window.location.host || "127.0.0.1:8765"}`;
      apiVal.className = "telemetry-val text-emerald";
    }

    const gpuVal = $("telemetry-gpu");
    if (gpuVal) {
      gpuVal.textContent = formatGpuInfo(data.gpu_info);
    }

    const modelVal = $("telemetry-model");
    if (modelVal) {
      const mp = data.model_path || "";
      modelVal.textContent = mp ? basename(mp) : "未检测到 GGUF 权重（可用 Mock 演练）";
      modelVal.title = mp || "将 Q4_K_M GGUF 模型放至 E:\\local ai\\hollow-exec\\models\\ 后即可启动 Live 8B";
    }

    if (!state.modeManuallySelected && (data.backend_mode === "live" || data.backend_mode === "mock")) {
      setBackendMode(data.backend_mode, false);
    }
  }

  async function toggleRuntime() {
    if (state.runtimeBusy) return;
    if (!state.backendOnline) {
      showToast("后端服务未连接，无法控制 llama-server。", "error");
      return;
    }

    const isRunning = Boolean(state.health && state.health.llama_server_running);
    const endpoint = isRunning ? "/api/runtime/stop" : "/api/runtime/start";
    const toggleBtn = $("btn-runtime-toggle");

    state.runtimeBusy = true;
    if (toggleBtn) {
      toggleBtn.disabled = true;
      toggleBtn.textContent = isRunning ? "停止中…" : "启动中…";
    }

    try {
      const res = await apiRequest(endpoint, { method: "POST" });
      if (res && res.ok === false) {
        showToast(res.error || res.message || "操作未成功，请检查 llama-server 与 GGUF 权重路径。", "warning", 5500);
      } else {
        showToast(
          isRunning
            ? "已停止本地 llama-server (Qwen3-8B) 推理进程。"
            : (res && (res.message || res.details)) || "已启动本地 llama-server (Qwen3-8B)！",
          "success"
        );
      }
    } catch {
      // Error toast already shown by apiRequest
    } finally {
      state.runtimeBusy = false;
      await refreshHealth(true);
    }
  }

  // =========================================================================
  // Prompts Fetching, One-Click Copy & Preview Modal
  // =========================================================================

  async function fetchPromptByType(type) {
    const endpoint = type === "plugin-builder" ? "/api/prompts/plugin-builder" : "/api/prompts/cloud-brain";
    const data = await apiRequest(endpoint);
    return (data && typeof data.prompt === "string") ? data.prompt : "";
  }

  async function handleCopyPrompt(type) {
    try {
      const prompt = await fetchPromptByType(type);
      if (!prompt) {
        showToast("提示词内容为空，请检查后端 prompts/ 模板文件。", "warning");
        return;
      }
      const msg =
        type === "plugin-builder"
          ? "已复制「新软件打包提示词」，直接粘贴给云端 AI 即可生成新积木！"
          : "已复制「云端大脑提示词（含当前积木与免费额度清单）」！";
      await copyText(prompt, msg);
    } catch {
      // Handled by apiRequest
    }
  }

  async function openPromptModal(type) {
    const modal = $("prompt-modal");
    const titleEl = $("prompt-modal-title");
    const metaEl = $("prompt-modal-meta");
    const contentEl = $("prompt-modal-content");
    if (!modal || !titleEl || !contentEl) return;

    state.modalPromptType = type;
    state.modalPromptText = "";
    titleEl.textContent =
      type === "plugin-builder"
        ? "新软件打包提示词（Plugin Builder Prompt）"
        : "云端大脑系统提示词（含动态积木与免费额度清单）";
    if (metaEl) metaEl.textContent = "正在从后端实时生成…";
    contentEl.textContent = "加载中…";
    modal.classList.remove("hidden");

    try {
      const prompt = await fetchPromptByType(type);
      state.modalPromptText = prompt;
      contentEl.textContent = prompt || "（后端返回内容为空）";
      if (metaEl) {
        const approxTokens = Math.ceil(prompt.length * 0.6);
        metaEl.textContent = `${prompt.length.toLocaleString()} 字符 · 约 ${approxTokens.toLocaleString()} tokens`;
      }
    } catch {
      contentEl.textContent = "拉取提示词失败：请确认本地 FastAPI 服务（http://127.0.0.1:8765）已启动。";
      if (metaEl) metaEl.textContent = "拉取失败";
    }
  }

  function closePromptModal() {
    const modal = $("prompt-modal");
    if (modal) modal.classList.add("hidden");
  }

  // =========================================================================
  // Client-Side Task Sheet Input Inspection
  // =========================================================================

  function tryParseTaskSheetPreview(rawText) {
    const text = (rawText || "").trim();
    if (!text) return null;

    const candidates = [];
    const fenceRegex = /```(?:json|JSON)?\s*\n([\s\S]*?)```/g;
    let match;
    while ((match = fenceRegex.exec(text)) !== null) {
      const block = match[1].trim();
      if (block.startsWith("{")) candidates.push(block);
    }
    if (text.startsWith("{")) candidates.push(text);

    for (const candidate of candidates) {
      try {
        let obj = JSON.parse(candidate);
        if (obj && typeof obj === "object" && obj.task_sheet && typeof obj.task_sheet === "object") {
          obj = obj.task_sheet;
        }
        if (obj && Array.isArray(obj.steps) && obj.steps.length > 0) {
          return obj;
        }
      } catch {
        // Keep trying next candidate
      }
    }
    return null;
  }

  function updateTaskParseIndicator() {
    const input = $("task-input");
    const indicator = $("task-parse-indicator");
    if (!input || !indicator) return;

    const raw = input.value.trim();
    if (!raw) {
      indicator.textContent = "支持 Markdown / JSON";
      indicator.className = "parse-indicator";
      return;
    }

    const parsed = tryParseTaskSheetPreview(raw);
    if (parsed) {
      const idLabel = parsed.task_id ? ` · ${parsed.task_id}` : "";
      indicator.textContent = `✓ 已识别 ${parsed.steps.length} 个步骤${idLabel}`;
      indicator.className = "parse-indicator is-valid";
    } else {
      indicator.textContent = "将交由后端智能提取 JSON 任务单";
      indicator.className = "parse-indicator is-warn";
    }
  }

  // =========================================================================
  // Task Execution & Polling
  // =========================================================================

  function stopPolling() {
    if (state.pollTimer !== null) {
      window.clearTimeout(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function isActiveRunStatus(status) {
    return status === "running" || status === "waiting_approval";
  }

  async function startRun() {
    const input = $("task-input");
    const rawInput = input ? input.value.trim() : "";
    if (!rawInput) {
      showToast("请先粘贴云端大脑任务单，或点击「填入示例任务单」。", "warning");
      if (input) input.focus();
      return;
    }

    if (state.mode === "live" && state.health && !state.health.llama_server_running) {
      showToast("当前处于 Live 8B 模式，但本地 llama-server 尚未启动。可点击顶栏「启动」或切换至「Mock 演练」。", "warning", 5500);
    }

    const startBtn = $("btn-start-run");
    if (startBtn) startBtn.disabled = true;

    try {
      const res = await apiRequest("/api/runs", {
        method: "POST",
        body: { raw_input: rawInput, mode: state.mode },
      });
      if (!res || !res.run_id) {
        showToast("后端未返回有效的 run_id。", "error");
        return;
      }

      stopPolling();
      state.currentRunId = res.run_id;
      state.expandedJsonSteps.clear();
      state.allJsonExpanded = false;
      state.lastApprovalKey = null;

      showToast(
        `已启动任务（${state.mode === "live" ? "Live 8B" : "Mock 演练"}）· ${res.run_id}`,
        "info",
        3000
      );

      await pollRunOnce(res.run_id, true);
      loadRunsHistory(true);
    } catch {
      // Error toast already shown
    } finally {
      if (startBtn) startBtn.disabled = false;
    }
  }

  async function pollRunOnce(runId, scheduleNext = true) {
    if (!runId || state.currentRunId !== runId) return;

    try {
      const prevStatus = state.currentRun && state.currentRun.run_id === runId ? state.currentRun.status : null;
      const run = await apiRequest(`/api/runs/${encodeURIComponent(runId)}`, { silent: true });
      if (state.currentRunId !== runId) return;

      state.currentRun = run;
      renderRunState(run);

      if (prevStatus && isActiveRunStatus(prevStatus) && !isActiveRunStatus(run.status)) {
        if (run.status === "completed") {
          showToast(
            run.escalated
              ? "任务已终止并生成云端上报汇总，可一键复制贴回云端大脑。"
              : "全部步骤执行完成！可一键复制执行汇报贴回云端大脑。",
            run.escalated ? "warning" : "success",
            4800
          );
        } else if (run.status === "failed") {
          showToast("任务执行失败，请查看时间线报错信息或复制执行汇报上报云端大脑。", "error", 5200);
        } else if (run.status === "cancelled") {
          showToast("任务已手动停止。", "info", 3000);
        }
        loadRunsHistory(true);
      }

      if (scheduleNext && isActiveRunStatus(run.status)) {
        stopPolling();
        state.pollTimer = window.setTimeout(() => pollRunOnce(runId, true), POLL_INTERVAL_MS);
      } else {
        stopPolling();
      }
    } catch {
      // Retry slower if transient error while active
      if (scheduleNext && state.currentRun && isActiveRunStatus(state.currentRun.status)) {
        stopPolling();
        state.pollTimer = window.setTimeout(() => pollRunOnce(runId, true), 2500);
      }
    }
  }

  async function cancelCurrentRun() {
    const runId = state.currentRunId;
    if (!runId) return;

    const stopBtn = $("btn-stop-run");
    if (stopBtn) stopBtn.disabled = true;

    try {
      await apiRequest(`/api/runs/${encodeURIComponent(runId)}/cancel`, { method: "POST" });
      showToast("已发送停止指令，正在中止当前执行…", "info", 3000);
      await pollRunOnce(runId, false);
      loadRunsHistory(true);
    } catch {
      // Toast handled
    }
  }

  async function submitApproval(approved) {
    const run = state.currentRun;
    if (!run || !run.run_id || state.approvalBusy) return;

    const commentInput = $("approval-comment-input");
    const comment = commentInput ? commentInput.value.trim() : "";

    state.approvalBusy = true;
    const yesBtn = $("btn-approve-yes");
    const noBtn = $("btn-approve-no");
    if (yesBtn) yesBtn.disabled = true;
    if (noBtn) noBtn.disabled = true;

    try {
      await apiRequest(`/api/runs/${encodeURIComponent(run.run_id)}/approve`, {
        method: "POST",
        body: comment ? { approved, comment } : { approved },
      });

      if (commentInput) commentInput.value = "";
      state.lastApprovalKey = null;
      showToast(
        approved ? "已批准执行该高风险动作，执行器继续推进。" : "已拒绝该高风险动作，任务将中断并生成上报说明。",
        approved ? "success" : "warning",
        4000
      );

      await pollRunOnce(run.run_id, true);
    } catch {
      // Toast handled
    } finally {
      state.approvalBusy = false;
      if (yesBtn) yesBtn.disabled = false;
      if (noBtn) noBtn.disabled = false;
    }
  }

  async function openRunInWorkbench(runId) {
    if (!runId) return;
    stopPolling();
    state.currentRunId = runId;
    state.expandedJsonSteps.clear();
    state.allJsonExpanded = false;
    state.lastApprovalKey = null;
    switchView("workbench");
    await pollRunOnce(runId, true);
  }

  // =========================================================================
  // Render Run State (Summary, Risk Banner, Timeline, Events, Final Report)
  // =========================================================================

  function resolveStepBrickMeta(step) {
    const decisionBrick = step.decision && typeof step.decision === "object" ? step.decision.brick_id : null;
    const primaryBrickId = step.brick_id || decisionBrick || (Array.isArray(step.loaded_bricks) && step.loaded_bricks[0]) || null;
    const catalogBrick = primaryBrickId ? state.brickMap.get(primaryBrickId) : null;

    const costTier = step.cost_tier || (catalogBrick && catalogBrick.cost_tier) || null;
    const driverRaw =
      step.driver_used ||
      (step.result && typeof step.result === "object" ? step.result.driver_used : null) ||
      (catalogBrick && catalogBrick.driver_mode) ||
      null;

    return {
      primaryBrickId,
      costTier,
      driverChannel: formatDriverChannel(driverRaw),
    };
  }

  function renderRunState(run) {
    if (!run) return;

    const active = isActiveRunStatus(run.status);
    const stopBtn = $("btn-stop-run");
    if (stopBtn) stopBtn.disabled = !active;

    // Nav live dot & document title
    const navDot = $("nav-run-indicator");
    if (navDot) {
      navDot.classList.toggle("hidden", !active);
      navDot.classList.toggle("is-approval", run.status === "waiting_approval");
    }
    if (run.status === "waiting_approval") {
      document.title = "[待审批] HollowExec · 空心执行器";
    } else if (run.status === "running") {
      document.title = "[执行中] HollowExec · 空心执行器";
    } else {
      document.title = "HollowExec · 空心执行器工作台";
    }

    // Status pill
    const statusPill = $("run-status-pill");
    const statusMeta = getRunStatusMeta(run.status);
    if (statusPill) {
      statusPill.textContent = statusMeta.label;
      statusPill.className = `pill ${statusMeta.cls}`;
    }

    renderActiveRunSummary(run);
    renderApprovalBanner(run);
    renderTimeline(run);
    renderEventsDrawer(run);
    renderFinalReport(run);
  }

  function renderActiveRunSummary(run) {
    const panel = $("active-run-summary");
    if (!panel) return;
    panel.classList.remove("hidden");

    const sheet = run.task_sheet || {};
    const steps = Array.isArray(run.steps) ? run.steps : [];
    const finishedCount = steps.filter((s) =>
      ["completed", "failed", "escalated", "skipped", "cancelled"].includes(s.status)
    ).length;
    const totalCount = steps.length;
    const pct = totalCount > 0 ? Math.round((finishedCount / totalCount) * 100) : 0;
    const totalMs = steps.reduce((acc, s) => acc + (typeof s.duration_ms === "number" ? s.duration_ms : 0), 0);

    const runIdBtn = $("btn-copy-run-id");
    if (runIdBtn) runIdBtn.textContent = run.run_id || "--";

    const titleEl = $("summary-task-title");
    if (titleEl) titleEl.textContent = sheet.title || "未命名任务单";

    const goalEl = $("summary-task-goal");
    if (goalEl) goalEl.textContent = sheet.goal || "";

    const progEl = $("summary-step-progress");
    if (progEl) progEl.textContent = `${finishedCount} / ${totalCount} 步骤`;

    const durEl = $("summary-duration");
    if (durEl) durEl.textContent = totalMs > 0 ? `累计 ${formatDuration(totalMs)}` : (run.mode === "live" ? "Live 8B" : "Mock");

    const fillEl = $("summary-progress-fill");
    if (fillEl) fillEl.style.width = `${pct}%`;

    const artifacts = Array.isArray(run.artifacts) ? run.artifacts : [];
    const artBlock = $("summary-artifacts-block");
    const artChips = $("summary-artifact-chips");
    if (artBlock && artChips) {
      if (artifacts.length > 0) {
        artBlock.classList.remove("hidden");
        artChips.innerHTML = artifacts
          .map(
            (art) =>
              `<button class="artifact-chip" type="button" data-copy-path="${escapeHtml(art)}" title="${escapeHtml(art)}">📄 ${escapeHtml(basename(art))}</button>`
          )
          .join("");
      } else {
        artBlock.classList.add("hidden");
        artChips.innerHTML = "";
      }
    }
  }

  function renderApprovalBanner(run) {
    const banner = $("approval-banner");
    if (!banner) return;

    const pending = run.status === "waiting_approval" ? run.pending_approval : null;
    if (!pending) {
      banner.classList.add("hidden");
      state.lastApprovalKey = null;
      return;
    }

    const approvalKey = `${run.run_id}:${pending.step_id}:${pending.brick_id}:${pending.action}`;
    const isNewApproval = state.lastApprovalKey !== approvalKey;
    state.lastApprovalKey = approvalKey;

    banner.classList.remove("hidden");

    const brickInfo = state.brickMap.get(pending.brick_id);
    const brickDisplay = brickInfo ? `${pending.brick_id} (${brickInfo.name})` : pending.brick_id || "--";

    const stepObj = Array.isArray(run.steps) ? run.steps.find((s) => s.step_id === pending.step_id) : null;
    const heading = $("approval-heading");
    if (heading) {
      heading.textContent = stepObj ? `Step ${pending.step_id} · ${stepObj.title}` : `Step ${pending.step_id} 高风险动作待确认`;
    }

    const brickEl = $("approval-brick-id");
    const actionEl = $("approval-action");
    const stepEl = $("approval-step-id");
    const riskEl = $("approval-risk-note");
    const paramsEl = $("approval-params-json");

    if (brickEl) brickEl.textContent = brickDisplay;
    if (actionEl) actionEl.textContent = pending.action || "--";
    if (stepEl) stepEl.textContent = `#${pending.step_id}`;
    if (riskEl) riskEl.textContent = pending.risk_note || "该动作标记为 confirm 高风险级别，执行前必须经过人工复核确认。";
    if (paramsEl) paramsEl.textContent = safeJsonStringify(pending.params || {});

    if (isNewApproval) {
      showToast(`高风险操作已拦截：${pending.brick_id}.${pending.action}，请复核审批！`, "warning", 6000);
      if (state.activeView === "workbench") {
        banner.scrollIntoView({ behavior: "smooth", block: "nearest" });
      }
    }
  }

  function renderTimeline(run) {
    const emptyEl = $("timeline-empty");
    const listEl = $("timeline-list");
    const toggleJsonBtn = $("btn-toggle-all-json");
    const toggleEventsBtn = $("btn-toggle-events");

    const steps = Array.isArray(run.steps) ? run.steps : [];
    const events = Array.isArray(run.events) ? run.events : [];

    if (steps.length === 0) {
      if (emptyEl) emptyEl.classList.remove("hidden");
      if (listEl) listEl.classList.add("hidden");
      if (toggleJsonBtn) toggleJsonBtn.classList.add("hidden");
      if (toggleEventsBtn) toggleEventsBtn.classList.add("hidden");
      return;
    }

    if (emptyEl) emptyEl.classList.add("hidden");
    if (listEl) listEl.classList.remove("hidden");
    if (toggleJsonBtn) {
      toggleJsonBtn.classList.remove("hidden");
      toggleJsonBtn.textContent = state.allJsonExpanded ? "折叠全部 JSON" : "展开全部 JSON";
    }
    if (toggleEventsBtn) {
      toggleEventsBtn.classList.remove("hidden");
      toggleEventsBtn.textContent = `事件流 (${events.length})`;
    }

    listEl.innerHTML = steps
      .map((step, index) => {
        const stepId = step.step_id !== undefined ? step.step_id : index + 1;
        const meta = getStepStatusMeta(step.status);
        const { costTier, driverChannel } = resolveStepBrickMeta(step);
        const costMeta = getCostTierMeta(costTier);

        const loadedBricks = Array.isArray(step.loaded_bricks) ? step.loaded_bricks : [];
        const attempts = Number(step.attempts || 0);
        const retries = attempts > 1 ? attempts - 1 : 0;

        const stepArtifacts =
          step.result && typeof step.result === "object" && Array.isArray(step.result.artifacts)
            ? step.result.artifacts
            : [];

        const decisionReason =
          step.decision && typeof step.decision === "object" && step.decision.reason
            ? step.decision.reason
            : "";

        const isOpen = state.allJsonExpanded || state.expandedJsonSteps.has(stepId);
        const hasPayload = Boolean(step.decision || step.result || (Array.isArray(step.history) && step.history.length > 0));

        const nodeContent = meta.icon || String(stepId).padStart(2, "0");

        const loadedBricksHtml = loadedBricks
          .map((bid) => `<span class="brick-tag" title="按需加载积木">🧱 ${escapeHtml(bid)}</span>`)
          .join("");

        const costPillHtml = costMeta
          ? `<span class="pill ${costMeta.cls}">${escapeHtml(costMeta.label)}</span>`
          : "";

        const driverBadgeHtml = driverChannel
          ? `<span class="driver-tag" title="驱动通道">${escapeHtml(driverChannel)}</span>`
          : "";

        const retryBadgeHtml =
          attempts > 0
            ? retries > 0
              ? `<span class="pill pill-amber mono" title="自动重试次数">重试 ${retries} 次 (共 ${attempts} 轮)</span>`
              : `<span class="pill pill-muted mono">第 ${attempts} 轮</span>`
            : "";

        const durationHtml =
          typeof step.duration_ms === "number" && step.duration_ms > 0
            ? `<span class="pill pill-muted mono">${escapeHtml(formatDuration(step.duration_ms))}</span>`
            : "";

        const summaryBlock = step.error
          ? `<div class="step-summary-line is-error"><strong>异常：</strong>${escapeHtml(step.error)}</div>`
          : decisionReason
          ? `<div class="step-summary-line"><strong>8B 决策说明：</strong>${escapeHtml(decisionReason)}</div>`
          : step.instruction
          ? `<div class="step-summary-line">${escapeHtml(step.instruction)}</div>`
          : "";

        const artifactsHtml =
          stepArtifacts.length > 0
            ? `<div class="step-artifacts">${stepArtifacts
                .map(
                  (art) =>
                    `<button class="artifact-chip" type="button" data-copy-path="${escapeHtml(art)}" title="${escapeHtml(art)}">📄 ${escapeHtml(basename(art))}</button>`
                )
                .join("")}</div>`
            : "";

        const historyHtml =
          Array.isArray(step.history) && step.history.length > 1
            ? `
              <div class="json-pane json-pane-full">
                <div class="json-pane-head">
                  <span>多轮尝试 / 重试轨迹 (${step.history.length} 轮)</span>
                  <button class="btn-link" type="button" data-copy-json="history" data-step-id="${escapeHtml(stepId)}">复制</button>
                </div>
                <pre class="code-block">${escapeHtml(safeJsonStringify(step.history))}</pre>
              </div>`
            : "";

        const inspectorHtml = hasPayload
          ? `
            <details class="json-inspector" data-step-id="${escapeHtml(stepId)}" ${isOpen ? "open" : ""}>
              <summary>查看原始 JSON 调用与返回回执</summary>
              <div class="json-grid">
                <div class="json-pane">
                  <div class="json-pane-head">
                    <span>8B 决策 JSON (decision)</span>
                    <button class="btn-link" type="button" data-copy-json="decision" data-step-id="${escapeHtml(stepId)}">复制</button>
                  </div>
                  <pre class="code-block">${escapeHtml(safeJsonStringify(step.decision))}</pre>
                </div>
                <div class="json-pane">
                  <div class="json-pane-head">
                    <span>积木回执 (result)</span>
                    <button class="btn-link" type="button" data-copy-json="result" data-step-id="${escapeHtml(stepId)}">复制</button>
                  </div>
                  <pre class="code-block">${escapeHtml(safeJsonStringify(step.result))}</pre>
                </div>
                ${historyHtml}
              </div>
            </details>`
          : "";

        return `
          <article class="step-card ${meta.cardCls}">
            <div class="step-rail">
              <div class="step-node">${escapeHtml(nodeContent)}</div>
              <div class="step-line"></div>
            </div>
            <div class="step-body">
              <div class="step-head">
                <div class="step-title-wrap">
                  <span class="step-num">STEP ${escapeHtml(String(stepId).padStart(2, "0"))}</span>
                  <span class="step-title">${escapeHtml(step.title || `步骤 ${stepId}`)}</span>
                </div>
                <div class="step-metrics">
                  ${retryBadgeHtml}
                  ${durationHtml}
                  <span class="pill ${meta.pillCls}">${escapeHtml(meta.label)}</span>
                </div>
              </div>
              ${
                loadedBricksHtml || costPillHtml || driverBadgeHtml
                  ? `<div class="step-badges">${loadedBricksHtml}${costPillHtml}${driverBadgeHtml}</div>`
                  : ""
              }
              ${summaryBlock}
              ${artifactsHtml}
              ${inspectorHtml}
            </div>
          </article>
        `;
      })
      .join("");
  }

  function renderEventsDrawer(run) {
    const drawer = $("events-drawer");
    const listEl = $("events-list");
    const countEl = $("events-count-label");
    if (!drawer || !listEl) return;

    const events = Array.isArray(run.events) ? run.events : [];
    drawer.classList.toggle("hidden", !state.showEventsDrawer || events.length === 0);
    if (countEl) countEl.textContent = `${events.length} 条`;

    if (!state.showEventsDrawer) return;

    listEl.innerHTML = events
      .map((ev) => {
        const stepTag = ev.step_id !== null && ev.step_id !== undefined ? `[S${ev.step_id}] ` : "";
        return `
          <div class="event-row">
            <span class="event-time">${escapeHtml(formatShortTime(ev.timestamp))}</span>
            <span class="event-type">${escapeHtml(ev.event_type || ev.level || "event")}</span>
            <span class="event-msg">${escapeHtml(stepTag + (ev.message || ""))}</span>
          </div>
        `;
      })
      .join("");
  }

  function renderFinalReport(run) {
    const panel = $("final-report-panel");
    const renderedEl = $("report-rendered-view");
    const rawEl = $("report-raw-view");
    const iconEl = $("report-status-icon");
    if (!panel || !renderedEl || !rawEl) return;

    const report = run.final_report_markdown;
    const isTerminal = !isActiveRunStatus(run.status);

    if (!report && !isTerminal) {
      panel.classList.add("hidden");
      return;
    }

    const mdContent =
      report ||
      `### 任务状态：${getRunStatusMeta(run.status).label}\n\n- Run ID: \`${run.run_id}\`\n- 任务未生成 Markdown 汇报正文，请查看上方各步骤原始回执。`;

    panel.classList.remove("hidden");
    const isProblem = run.status === "failed" || run.status === "cancelled" || Boolean(run.escalated);
    panel.classList.toggle("is-failed", isProblem);
    if (iconEl) iconEl.textContent = isProblem ? "!" : "✓";

    renderedEl.innerHTML = renderMarkdownSafe(mdContent);
    rawEl.textContent = mdContent;

    applyReportViewMode();
  }

  function applyReportViewMode() {
    const renderedEl = $("report-rendered-view");
    const rawEl = $("report-raw-view");
    const btnRendered = $("btn-report-rendered");
    const btnRaw = $("btn-report-raw");

    const isRaw = state.reportViewMode === "raw";
    if (renderedEl) renderedEl.classList.toggle("hidden", isRaw);
    if (rawEl) rawEl.classList.toggle("hidden", !isRaw);
    if (btnRendered) btnRendered.classList.toggle("is-active", !isRaw);
    if (btnRaw) btnRaw.classList.toggle("is-active", isRaw);
  }

  // =========================================================================
  // View 2: Brick Studio
  // =========================================================================

  async function loadBricks(silent = false) {
    try {
      const data = await apiRequest("/api/bricks", { silent });
      const list = Array.isArray(data) ? data : Array.isArray(data && data.bricks) ? data.bricks : [];
      state.bricks = list;
      state.brickMap = new Map(list.map((b) => [b.brick_id, b]));
      renderBricks();

      const headerCount = $("header-bricks-count");
      const navCount = $("nav-bricks-count");
      if (headerCount) headerCount.textContent = String(list.length);
      if (navCount) navCount.textContent = String(list.length);

      // Re-render current timeline if active so cost_tier/driver tags stay fresh
      if (state.currentRun) {
        renderTimeline(state.currentRun);
      }
    } catch {
      renderBricks();
    }
  }

  async function reloadBricks() {
    const btn = $("btn-reload-bricks");
    if (btn) btn.disabled = true;
    try {
      const res = await apiRequest("/api/bricks/reload", { method: "POST" });
      await loadBricks(true);
      await refreshHealth(true);
      const count = (res && typeof res.count === "number") ? res.count : state.bricks.length;
      showToast(`积木热重载完成，当前已加载 ${count} 个积木。`, "success");
    } catch {
      // Toast handled
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function summarizeActionParams(paramSchema) {
    if (!paramSchema || typeof paramSchema !== "object") return "无参数";
    const props = paramSchema.properties && typeof paramSchema.properties === "object" ? paramSchema.properties : {};
    const required = new Set(Array.isArray(paramSchema.required) ? paramSchema.required : []);
    const keys = Object.keys(props);
    if (keys.length === 0) return "无参数";
    return keys
      .map((k) => {
        const typeStr = props[k] && props[k].type ? `:${props[k].type}` : "";
        return `${k}${required.has(k) ? "*" : ""}${typeStr}`;
      })
      .join(", ");
  }

  function renderActionParamsChips(schema) {
    if (!schema || typeof schema !== "object") return '<span class="text-muted">无参数</span>';
    const props = schema.properties && typeof schema.properties === "object" ? schema.properties : {};
    const required = new Set(Array.isArray(schema.required) ? schema.required : []);
    const keys = Object.keys(props);
    if (keys.length === 0) return '<span class="text-muted">无参数</span>';
    return `<div class="param-chips">${keys
      .map((k) => {
        const typeStr = props[k] && props[k].type ? `:${props[k].type}` : "";
        const reqCls = required.has(k) ? " is-req" : "";
        return `<span class="param-chip${reqCls}">${escapeHtml(`${k}${required.has(k) ? "*" : ""}${typeStr}`)}</span>`;
      })
      .join("")}</div>`;
  }

  function renderBrickCard(brick) {
    const isWorker = brick.brick_type === "worker_ai_brick";
    const health = brick.health && typeof brick.health === "object" ? brick.health : {};
    const available = health.available !== undefined ? Boolean(health.available) : true;
    const healthDetails = health.details || (available ? "已就绪" : "当前环境未检测到依赖或客户端");
    const costMeta = getCostTierMeta(brick.cost_tier);
    const driverLabel = formatDriverChannel(health.driver_mode || brick.driver_mode);
    const keywords = Array.isArray(brick.keywords) ? brick.keywords : [];
    const actions = Array.isArray(brick.actions) ? brick.actions : [];

    const actionsRowsHtml =
      actions.length > 0
        ? actions
            .map((act) => {
              const riskMeta = getRiskMeta(act.risk_level);
              const paramsHtml = renderActionParamsChips(act.parameters);
              return `
                <tr>
                  <td class="mono action-name-cell">${escapeHtml(act.name)}</td>
                  <td>${escapeHtml(act.description || "--")}</td>
                  <td><span class="pill ${riskMeta.cls}">${escapeHtml(riskMeta.label)}</span></td>
                  <td class="param-list">${paramsHtml}</td>
                </tr>
              `;
            })
            .join("")
        : '<tr><td colspan="4" class="text-muted">未声明动作</td></tr>';

    return `
      <article class="brick-card ${isWorker ? "is-worker" : ""}">
        <div class="brick-card-top">
          <div class="brick-identity">
            <span class="status-dot ${available ? "dot-online" : "dot-stopped"}" title="${available ? "可用" : "未就绪"}"></span>
            <h4 class="brick-name">${escapeHtml(brick.name || brick.brick_id)}</h4>
            <span class="brick-id-tag">${escapeHtml(brick.brick_id)}</span>
            ${brick.version ? `<span class="brick-ver">v${escapeHtml(brick.version)}</span>` : ""}
          </div>
          <div class="brick-badges">
            ${costMeta ? `<span class="pill ${costMeta.cls}">${escapeHtml(costMeta.label)}</span>` : ""}
            ${driverLabel ? `<span class="driver-tag">${escapeHtml(driverLabel)}</span>` : ""}
          </div>
        </div>

        <p class="brick-desc">${escapeHtml(brick.description || "暂无描述")}</p>

        <div class="brick-health-row" title="${escapeHtml(healthDetails)}">
          <span class="${available ? "text-emerald" : "text-amber"} mono">${available ? "READY" : "CHECK"}</span>
          <span class="brick-health-detail">${escapeHtml(healthDetails)}</span>
        </div>

        ${
          keywords.length > 0
            ? `<div class="brick-keywords">${keywords.map((kw) => `<span class="kw-chip">#${escapeHtml(kw)}</span>`).join("")}</div>`
            : ""
        }

        <details class="brick-actions-details">
          <summary>
            <span>动作与风险分级表（${actions.length} 个动作）</span>
            <span class="summary-caret">▸</span>
          </summary>
          <div class="action-table-wrap">
            <table class="mini-table">
              <thead>
                <tr>
                  <th>动作</th>
                  <th>说明</th>
                  <th>风险等级</th>
                  <th>参数 (*必填)</th>
                </tr>
              </thead>
              <tbody>${actionsRowsHtml}</tbody>
            </table>
          </div>
        </details>
      </article>
    `;
  }

  function renderBricks() {
    const query = state.brickSearch.trim().toLowerCase();
    const allBricks = state.bricks;

    const filtered = query
      ? allBricks.filter((b) => {
          const haystack = [
            b.brick_id,
            b.name,
            b.description,
            b.cost_tier,
            b.driver_mode,
            ...(Array.isArray(b.keywords) ? b.keywords : []),
            ...(Array.isArray(b.actions) ? b.actions.map((a) => `${a.name} ${a.description}`) : []),
          ]
            .filter(Boolean)
            .join(" ")
            .toLowerCase();
          return haystack.includes(query);
        })
      : allBricks;

    const workerBricks = filtered.filter((b) => b.brick_type === "worker_ai_brick");
    const toolBricks = filtered.filter((b) => b.brick_type !== "worker_ai_brick");

    const okCount = allBricks.filter((b) => !(b.health && b.health.available === false)).length;
    const totalWorker = allBricks.filter((b) => b.brick_type === "worker_ai_brick").length;
    const totalTool = allBricks.length - totalWorker;

    const elTotal = $("stat-bricks-total");
    const elOk = $("stat-bricks-ok");
    const elWorker = $("stat-bricks-worker");
    const elTool = $("stat-bricks-tool");
    if (elTotal) elTotal.textContent = String(allBricks.length);
    if (elOk) elOk.textContent = String(okCount);
    if (elWorker) elWorker.textContent = String(totalWorker);
    if (elTool) elTool.textContent = String(totalTool);

    const wCount = $("worker-bricks-count");
    const tCount = $("tool-bricks-count");
    if (wCount) wCount.textContent = `${workerBricks.length} 个`;
    if (tCount) tCount.textContent = `${toolBricks.length} 个`;

    const workerGrid = $("worker-bricks-grid");
    const toolGrid = $("tool-bricks-grid");

    if (workerGrid) {
      workerGrid.innerHTML =
        workerBricks.length > 0
          ? workerBricks.map(renderBrickCard).join("")
          : `<div class="empty-card">${
              allBricks.length === 0
                ? "未加载到积木数据，请确认后端服务已启动或点击「热重载积木」。"
                : "当前筛选条件下没有匹配的打工仔 AI 积木。"
            }</div>`;
    }

    if (toolGrid) {
      toolGrid.innerHTML =
        toolBricks.length > 0
          ? toolBricks.map(renderBrickCard).join("")
          : `<div class="empty-card">${
              allBricks.length === 0
                ? "未加载到工具积木，请检查 plugins/ 目录并点击「热重载积木」。"
                : "当前筛选条件下没有匹配的同步工具积木。"
            }</div>`;
    }
  }

  // =========================================================================
  // View 3: History & 5-Dimension Benchmarks
  // =========================================================================

  async function loadRunsHistory(silent = false) {
    try {
      const data = await apiRequest("/api/runs", { silent });
      const runs = Array.isArray(data) ? data : Array.isArray(data && data.runs) ? data.runs : [];
      state.runsHistory = runs;
      renderRunsHistory();
    } catch {
      renderRunsHistory();
    }
  }

  function renderRunsHistory() {
    const tbody = $("history-tbody");
    const pill = $("history-total-pill");
    if (!tbody) return;

    const runs = state.runsHistory;
    if (pill) pill.textContent = `${runs.length} 条`;

    const filter = state.historyFilter;
    const filtered = runs.filter((r) => {
      if (filter === "all") return true;
      if (filter === "failed") return r.status === "failed" || r.status === "cancelled";
      return r.status === filter;
    });

    if (filtered.length === 0) {
      tbody.innerHTML = `<tr><td colspan="7" class="table-empty">${
        runs.length === 0 ? "暂无历史运行记录，可在任务执行台启动一次 Mock 演练或 Live 8B 任务。" : "该状态筛选下暂无记录。"
      }</td></tr>`;
      return;
    }

    tbody.innerHTML = filtered
      .map((r) => {
        const statusMeta = getRunStatusMeta(r.status);
        const title = (r.task_sheet && r.task_sheet.title) || r.title || "未命名任务";
        const steps = Array.isArray(r.steps) ? r.steps : [];
        const totalSteps = typeof r.steps_total === "number" ? r.steps_total : steps.length;
        const doneSteps =
          typeof r.steps_completed === "number"
            ? r.steps_completed
            : steps.filter((s) => s.status === "completed").length;
        const isCurrent = r.run_id === state.currentRunId;
        const modeLabel = r.mode === "live" ? "Live 8B" : "Mock";
        const modeCls = r.mode === "live" ? "pill-cyan" : "pill-amber";

        return `
          <tr class="${isCurrent ? "is-current-run" : ""}" data-open-run="${escapeHtml(r.run_id)}">
            <td class="mono">${escapeHtml(r.run_id)}</td>
            <td>${escapeHtml(title)}</td>
            <td><span class="pill ${modeCls}">${modeLabel}</span></td>
            <td><span class="pill ${statusMeta.cls}">${escapeHtml(statusMeta.label)}</span></td>
            <td class="mono">${doneSteps} / ${totalSteps}</td>
            <td class="mono text-muted">${escapeHtml(formatTimestamp(r.created_at || r.updated_at))}</td>
            <td class="col-right">
              <button class="btn btn-ghost btn-xs" type="button" data-open-run="${escapeHtml(r.run_id)}">在执行台查看</button>
            </td>
          </tr>
        `;
      })
      .join("");
  }

  function normalizePercent(val) {
    if (typeof val !== "number" || Number.isNaN(val)) return 0;
    const pct = val <= 1 && val >= 0 ? val * 100 : val;
    return Math.max(0, Math.min(100, pct));
  }

  function extractBenchmarkMetrics(data) {
    if (!data || data.available === false) return [];

    // Format A: explicit metrics array
    if (Array.isArray(data.metrics) && data.metrics.length > 0) {
      return data.metrics.map((m, idx) => {
        const fallback = DEFAULT_BENCHMARK_DIMENSIONS[idx] || {};
        const baseVal = m.base !== undefined ? m.base : m.base_score !== undefined ? m.base_score : m.qwen3_base;
        const ftVal =
          m.finetuned !== undefined
            ? m.finetuned
            : m.finetuned_score !== undefined
            ? m.finetuned_score
            : m.executor_8b;
        return {
          label: m.label || m.name_zh || m.title || m.name || fallback.label || `指标 ${idx + 1}`,
          sub: m.sub || m.name_en || m.key || fallback.sub || "",
          basePct: normalizePercent(Number(baseVal)),
          ftPct: normalizePercent(Number(ftVal)),
        };
      });
    }

    // Format B: base / finetuned dictionaries
    const baseObj = data.base && typeof data.base === "object" ? data.base : null;
    const ftObj = data.finetuned && typeof data.finetuned === "object" ? data.finetuned : null;
    if (!baseObj || !ftObj) return [];

    const matched = [];
    const usedKeys = new Set();

    for (const dim of DEFAULT_BENCHMARK_DIMENSIONS) {
      const keysToCheck = [dim.key, ...dim.aliases];
      const foundKey = keysToCheck.find((k) => baseObj[k] !== undefined || ftObj[k] !== undefined);
      if (foundKey) {
        usedKeys.add(foundKey);
        matched.push({
          label: dim.label,
          sub: dim.sub,
          basePct: normalizePercent(Number(baseObj[foundKey] || 0)),
          ftPct: normalizePercent(Number(ftObj[foundKey] || 0)),
        });
      }
    }

    if (matched.length > 0) return matched;

    // Fallback: iterate numeric keys present in both objects
    return Object.keys(ftObj)
      .filter((k) => !usedKeys.has(k) && typeof ftObj[k] === "number" && typeof baseObj[k] === "number")
      .slice(0, 6)
      .map((k) => ({
        label: k,
        sub: k,
        basePct: normalizePercent(baseObj[k]),
        ftPct: normalizePercent(ftObj[k]),
      }));
  }

  async function loadBenchmarks(silent = false) {
    try {
      const data = await apiRequest("/api/benchmarks", { silent });
      state.benchmarks = data;
      renderBenchmarks(data);
    } catch {
      renderBenchmarks({ available: false });
    }
  }

  function renderBenchmarks(data) {
    const emptyEl = $("benchmark-empty");
    const chartWrap = $("benchmark-chart-wrap");
    const kpiWrap = $("benchmark-kpis");
    if (!emptyEl || !chartWrap || !kpiWrap) return;

    const metrics = extractBenchmarkMetrics(data);
    if (!data || data.available === false || metrics.length === 0) {
      emptyEl.classList.remove("hidden");
      chartWrap.classList.add("hidden");
      kpiWrap.classList.add("hidden");
      return;
    }

    emptyEl.classList.add("hidden");
    chartWrap.classList.remove("hidden");
    kpiWrap.classList.remove("hidden");

    const avgBase = metrics.reduce((s, m) => s + m.basePct, 0) / metrics.length;
    const avgFt = metrics.reduce((s, m) => s + m.ftPct, 0) / metrics.length;
    const avgGain = avgFt - avgBase;
    const summary = data.summary && typeof data.summary === "object" ? data.summary : {};
    const evalSamples = summary.eval_samples || summary.eval_count || summary.num_samples || 180;
    const latencyInfo = summary.avg_latency_ms
      ? `${Math.round(summary.avg_latency_ms)} ms`
      : summary.evaluated_at
      ? formatTimestamp(summary.evaluated_at)
      : "5 项核心指标";

    kpiWrap.innerHTML = `
      <div class="kpi-card">
        <div class="kpi-label">原版 Qwen3-8B 综合均分</div>
        <div class="kpi-val text-muted">${avgBase.toFixed(1)}%</div>
        <div class="kpi-sub">${escapeHtml(summary.base_model || "Base Qwen3-8B")}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">微调版 Executor-8B 综合均分</div>
        <div class="kpi-val text-cyan">${avgFt.toFixed(1)}%</div>
        <div class="kpi-sub">${escapeHtml(summary.finetuned_model || "Fine-Tuned Executor-8B")}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">微调平均提升幅度</div>
        <div class="kpi-val ${avgGain >= 0 ? "text-emerald" : "text-rose"}">${avgGain >= 0 ? "+" : ""}${avgGain.toFixed(1)}%</div>
        <div class="kpi-sub">绝对百分点增益</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">评测集规模 / 信息</div>
        <div class="kpi-val">${escapeHtml(String(evalSamples))}</div>
        <div class="kpi-sub">${escapeHtml(latencyInfo)}</div>
      </div>
    `;

    const rowsHtml = metrics
      .map((m, idx) => {
        const delta = m.ftPct - m.basePct;
        const deltaStr = `${delta >= 0 ? "+" : ""}${delta.toFixed(1)}%`;
        const deltaCls = delta > 0 ? "pill-emerald" : delta < 0 ? "pill-rose" : "pill-muted";
        const gradId = `bench-ft-grad-${idx}`;
        const baseW = Math.max(0, Math.min(100, m.basePct)).toFixed(2);
        const ftW = Math.max(0, Math.min(100, m.ftPct)).toFixed(2);
        return `
          <div class="bench-row">
            <div>
              <div class="bench-dim-name">${escapeHtml(m.label)}</div>
              <div class="bench-dim-sub">${escapeHtml(m.sub)}</div>
            </div>
            <div class="bench-bars">
              <div class="bench-bar-line" title="原版 Qwen3-8B: ${m.basePct.toFixed(1)}%">
                <div class="bench-track">
                  <svg class="bench-svg" viewBox="0 0 100 12" preserveAspectRatio="none" aria-label="原版 Qwen3-8B ${m.basePct.toFixed(1)}%">
                    <line x1="25" y1="0" x2="25" y2="12" class="bench-grid-line" />
                    <line x1="50" y1="0" x2="50" y2="12" class="bench-grid-line" />
                    <line x1="75" y1="0" x2="75" y2="12" class="bench-grid-line" />
                    <rect x="0" y="0" width="${baseW}" height="12" rx="2" class="bench-svg-base" />
                  </svg>
                </div>
                <span class="bench-pct">${m.basePct.toFixed(1)}%</span>
              </div>
              <div class="bench-bar-line" title="微调版 Executor-8B: ${m.ftPct.toFixed(1)}%">
                <div class="bench-track">
                  <svg class="bench-svg" viewBox="0 0 100 12" preserveAspectRatio="none" aria-label="微调版 Executor-8B ${m.ftPct.toFixed(1)}%">
                    <defs>
                      <linearGradient id="${gradId}" x1="0%" y1="0%" x2="100%" y2="0%">
                        <stop offset="0%" stop-color="var(--cyan-strong)" />
                        <stop offset="100%" stop-color="var(--emerald)" />
                      </linearGradient>
                    </defs>
                    <line x1="25" y1="0" x2="25" y2="12" class="bench-grid-line" />
                    <line x1="50" y1="0" x2="50" y2="12" class="bench-grid-line" />
                    <line x1="75" y1="0" x2="75" y2="12" class="bench-grid-line" />
                    <rect x="0" y="0" width="${ftW}" height="12" rx="2" fill="url(#${gradId})" />
                  </svg>
                </div>
                <span class="bench-pct is-ft">${m.ftPct.toFixed(1)}%</span>
              </div>
            </div>
            <div class="bench-delta">
              <span class="pill ${deltaCls} mono">${deltaStr}</span>
            </div>
          </div>
        `;
      })
      .join("");

    chartWrap.innerHTML = `
      <div class="chart-axis-row">
        <span>评测维度</span>
        <div class="chart-axis-ticks">
          <span>0%</span><span>25%</span><span>50%</span><span>75%</span><span>100%</span>
        </div>
        <span style="text-align:right">提升差值</span>
      </div>
      ${rowsHtml}
    `;
  }

  // =========================================================================
  // Event Listeners & Initialization
  // =========================================================================

  function bindEvents() {
    // Brand click -> home workbench
    const brand = $("brand-home");
    if (brand) {
      brand.addEventListener("click", () => switchView("workbench"));
      brand.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") switchView("workbench");
      });
    }

    // Navigation tabs
    document.querySelectorAll(".nav-tab").forEach((tab) => {
      tab.addEventListener("click", () => switchView(tab.dataset.view));
    });

    // Header Brick Badge -> Bricks View
    const headerBricksBtn = $("btn-header-bricks");
    if (headerBricksBtn) {
      headerBricksBtn.addEventListener("click", () => switchView("bricks"));
    }

    // Theme toggle
    const themeBtn = $("btn-theme-toggle");
    if (themeBtn) {
      themeBtn.addEventListener("click", () => applyTheme(state.theme === "dark" ? "light" : "dark"));
    }

    // Mode switch
    const liveBtn = $("btn-mode-live");
    const mockBtn = $("btn-mode-mock");
    if (liveBtn) liveBtn.addEventListener("click", () => setBackendMode("live", true));
    if (mockBtn) mockBtn.addEventListener("click", () => setBackendMode("mock", true));

    // Runtime start / stop & health refresh
    const runtimeToggle = $("btn-runtime-toggle");
    if (runtimeToggle) runtimeToggle.addEventListener("click", toggleRuntime);

    const refreshHealthBtn = $("btn-refresh-health");
    if (refreshHealthBtn) {
      refreshHealthBtn.addEventListener("click", async () => {
        await refreshHealth(false);
        await loadBricks(true);
        if (state.backendOnline) showToast("已刷新本地服务与积木状态。", "success", 2200);
      });
    }

    // Cloud Brain Prompt actions
    const copyCloudBtn = $("btn-copy-cloud-prompt");
    const previewCloudBtn = $("btn-preview-cloud-prompt");
    if (copyCloudBtn) copyCloudBtn.addEventListener("click", () => handleCopyPrompt("cloud-brain"));
    if (previewCloudBtn) previewCloudBtn.addEventListener("click", () => openPromptModal("cloud-brain"));

    // Plugin Builder Prompt actions
    const copyPluginBtn = $("btn-copy-plugin-prompt");
    const previewPluginBtn = $("btn-preview-plugin-prompt");
    if (copyPluginBtn) copyPluginBtn.addEventListener("click", () => handleCopyPrompt("plugin-builder"));
    if (previewPluginBtn) previewPluginBtn.addEventListener("click", () => openPromptModal("plugin-builder"));

    // Prompt Modal controls
    const closeModalBtn = $("btn-close-prompt-modal");
    const modalBackdrop = $("prompt-modal");
    const modalCopyBtn = $("btn-modal-copy-prompt");
    const modalRefreshBtn = $("btn-modal-refresh-prompt");
    if (closeModalBtn) closeModalBtn.addEventListener("click", closePromptModal);
    if (modalBackdrop) {
      modalBackdrop.addEventListener("click", (e) => {
        if (e.target === modalBackdrop) closePromptModal();
      });
    }
    if (modalCopyBtn) {
      modalCopyBtn.addEventListener("click", () => copyText(state.modalPromptText, "已复制提示词到剪贴板！"));
    }
    if (modalRefreshBtn) {
      modalRefreshBtn.addEventListener("click", () => {
        if (state.modalPromptType) openPromptModal(state.modalPromptType);
      });
    }
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") closePromptModal();
    });

    // Task Sheet input actions
    const taskInput = $("task-input");
    const fillSampleBtn = $("btn-fill-sample");
    const clearInputBtn = $("btn-clear-input");
    const startRunBtn = $("btn-start-run");
    const stopRunBtn = $("btn-stop-run");

    if (fillSampleBtn && taskInput) {
      fillSampleBtn.addEventListener("click", () => {
        taskInput.value = SAMPLE_TASK_SHEET;
        updateTaskParseIndicator();
        showToast("已填入示例任务单（WorkBuddy 免费积分派活 + 专用浏览器 + Word 汇总 + 风险审批）。", "info", 3200);
      });
    }
    if (clearInputBtn && taskInput) {
      clearInputBtn.addEventListener("click", () => {
        taskInput.value = "";
        updateTaskParseIndicator();
      });
    }
    if (taskInput) {
      taskInput.addEventListener("input", updateTaskParseIndicator);
      taskInput.addEventListener("keydown", (e) => {
        if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
          e.preventDefault();
          startRun();
        }
      });

      // Drag and drop .md / .json task sheet support
      taskInput.addEventListener("dragover", (e) => {
        e.preventDefault();
        taskInput.classList.add("is-dragover");
      });
      taskInput.addEventListener("dragleave", () => taskInput.classList.remove("is-dragover"));
      taskInput.addEventListener("drop", (e) => {
        e.preventDefault();
        taskInput.classList.remove("is-dragover");
        const file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
        if (!file) return;
        const reader = new FileReader();
        reader.onload = () => {
          taskInput.value = String(reader.result || "");
          updateTaskParseIndicator();
          showToast(`已载入任务单文件：${file.name}`, "success", 2800);
        };
        reader.readAsText(file, "utf-8");
      });
    }

    if (startRunBtn) startRunBtn.addEventListener("click", startRun);
    if (stopRunBtn) stopRunBtn.addEventListener("click", cancelCurrentRun);

    // Copy Run ID
    const copyRunIdBtn = $("btn-copy-run-id");
    if (copyRunIdBtn) {
      copyRunIdBtn.addEventListener("click", () => {
        if (state.currentRunId) copyText(state.currentRunId, `已复制 Run ID：${state.currentRunId}`);
      });
    }

    // Approval actions
    const approveYesBtn = $("btn-approve-yes");
    const approveNoBtn = $("btn-approve-no");
    const copyApprovalParamsBtn = $("btn-copy-approval-params");
    if (approveYesBtn) approveYesBtn.addEventListener("click", () => submitApproval(true));
    if (approveNoBtn) approveNoBtn.addEventListener("click", () => submitApproval(false));
    if (copyApprovalParamsBtn) {
      copyApprovalParamsBtn.addEventListener("click", () => {
        const pending = state.currentRun && state.currentRun.pending_approval;
        if (pending) copyText(safeJsonStringify(pending.params || {}), "已复制拟执行参数 JSON");
      });
    }

    // Timeline controls & delegated events
    const toggleAllJsonBtn = $("btn-toggle-all-json");
    if (toggleAllJsonBtn) {
      toggleAllJsonBtn.addEventListener("click", () => {
        state.allJsonExpanded = !state.allJsonExpanded;
        if (!state.allJsonExpanded) state.expandedJsonSteps.clear();
        if (state.currentRun) renderTimeline(state.currentRun);
      });
    }

    const toggleEventsBtn = $("btn-toggle-events");
    if (toggleEventsBtn) {
      toggleEventsBtn.addEventListener("click", () => {
        state.showEventsDrawer = !state.showEventsDrawer;
        if (state.currentRun) renderEventsDrawer(state.currentRun);
      });
    }

    const timelineList = $("timeline-list");
    if (timelineList) {
      timelineList.addEventListener(
        "toggle",
        (e) => {
          const details = e.target;
          if (details && details.classList && details.classList.contains("json-inspector")) {
            const stepId = Number(details.dataset.stepId);
            if (!Number.isNaN(stepId)) {
              if (details.open) state.expandedJsonSteps.add(stepId);
              else state.expandedJsonSteps.delete(stepId);
            }
          }
        },
        true
      );

      timelineList.addEventListener("click", (e) => {
        const copyJsonBtn = e.target.closest("[data-copy-json]");
        if (copyJsonBtn && state.currentRun) {
          const kind = copyJsonBtn.dataset.copyJson;
          const stepId = Number(copyJsonBtn.dataset.stepId);
          const step = (state.currentRun.steps || []).find((s) => s.step_id === stepId);
          if (step) {
            copyText(safeJsonStringify(step[kind]), `已复制步骤 #${stepId} 的 ${kind} JSON`);
          }
          return;
        }
        const artBtn = e.target.closest("[data-copy-path]");
        if (artBtn) {
          const path = artBtn.dataset.copyPath;
          copyText(path, `已复制工件路径：${basename(path)}`);
        }
      });
    }

    // Summary artifacts copy delegation
    const summaryArtChips = $("summary-artifact-chips");
    if (summaryArtChips) {
      summaryArtChips.addEventListener("click", (e) => {
        const artBtn = e.target.closest("[data-copy-path]");
        if (artBtn) {
          const path = artBtn.dataset.copyPath;
          copyText(path, `已复制工件路径：${basename(path)}`);
        }
      });
    }

    // Report view toggle & copy
    const btnRepRendered = $("btn-report-rendered");
    const btnRepRaw = $("btn-report-raw");
    const btnCopyReport = $("btn-copy-report");
    if (btnRepRendered) {
      btnRepRendered.addEventListener("click", () => {
        state.reportViewMode = "rendered";
        applyReportViewMode();
      });
    }
    if (btnRepRaw) {
      btnRepRaw.addEventListener("click", () => {
        state.reportViewMode = "raw";
        applyReportViewMode();
      });
    }
    if (btnCopyReport) {
      btnCopyReport.addEventListener("click", () => {
        const raw = $("report-raw-view");
        copyText(raw ? raw.textContent : "", "已复制执行汇报 Markdown，可直接贴回云端大脑！");
      });
    }

    // Brick Studio controls
    const brickSearch = $("brick-search-input");
    const reloadBricksBtn = $("btn-reload-bricks");
    if (brickSearch) {
      brickSearch.addEventListener("input", () => {
        state.brickSearch = brickSearch.value || "";
        renderBricks();
      });
    }
    if (reloadBricksBtn) reloadBricksBtn.addEventListener("click", reloadBricks);

    // History & Benchmarks controls
    const refreshBenchBtn = $("btn-refresh-benchmarks");
    const refreshHistoryBtn = $("btn-refresh-history");
    if (refreshBenchBtn) {
      refreshBenchBtn.addEventListener("click", async () => {
        await loadBenchmarks(false);
        if (state.backendOnline) showToast("已刷新评测数据。", "info", 2000);
      });
    }
    if (refreshHistoryBtn) {
      refreshHistoryBtn.addEventListener("click", async () => {
        await loadRunsHistory(false);
        if (state.backendOnline) showToast("已刷新运行历史。", "info", 2000);
      });
    }

    const filterPills = $("history-filter-pills");
    if (filterPills) {
      filterPills.addEventListener("click", (e) => {
        const btn = e.target.closest(".filter-pill");
        if (!btn) return;
        state.historyFilter = btn.dataset.status || "all";
        filterPills.querySelectorAll(".filter-pill").forEach((el) => {
          el.classList.toggle("is-active", el === btn);
        });
        renderRunsHistory();
      });
    }

    const historyTbody = $("history-tbody");
    if (historyTbody) {
      historyTbody.addEventListener("click", (e) => {
        const target = e.target.closest("[data-open-run]");
        if (!target) return;
        const runId = target.dataset.openRun;
        if (runId) openRunInWorkbench(runId);
      });
    }
  }

  async function bootstrap() {
    initTheme();
    initMode();
    bindEvents();
    updateTaskParseIndicator();

    await Promise.allSettled([
      refreshHealth(true),
      loadBricks(true),
      loadRunsHistory(true),
      loadBenchmarks(true),
    ]);

    // Auto-resume display if there is an active running/waiting_approval run on server
    const activeRun = state.runsHistory.find((r) => isActiveRunStatus(r.status));
    if (activeRun && activeRun.run_id && !state.currentRunId) {
      state.currentRunId = activeRun.run_id;
      pollRunOnce(activeRun.run_id, true);
    }

    // Background health telemetry refresh
    state.healthTimer = window.setInterval(() => refreshHealth(true), HEALTH_POLL_MS);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bootstrap);
  } else {
    bootstrap();
  }
})();
