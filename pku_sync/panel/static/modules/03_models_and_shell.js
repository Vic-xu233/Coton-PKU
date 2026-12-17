  function ensureModelDraft(forceReset) {
    var data = (state.models && state.models.data) || {};
    if (!state.models) {
      state.models = { loading: false, loaded: false, saving: false, testing: "", testResult: null, error: "", data: null, draft: null };
    }
    if (!state.models.draft || forceReset) {
      state.models.draft = {
        openai_base_url: data.openai_base_url || "",
        openai_api_key: "",
        clear_openai_api_key: false,
        notes_model: data.notes_model || "deepseek-flash",
        refine_model: data.refine_model || "",
        notes_strategy: data.notes_strategy === "transcript" ? "transcript" : "topics",
        vision_enabled: data.vision_enabled !== false,
        vision_base_url: data.vision_base_url || "",
        vision_api_key: "",
        clear_vision_api_key: false,
        vision_model: data.vision_model || "qwen3-vl-plus",
        transcription_backend: data.transcription_backend || "dashscope",
        asr_base_url: data.asr_base_url || "",
        asr_api_key: "",
        clear_asr_api_key: false,
        asr_model: data.asr_model || "qwen-audio-3.1-asr-flash",
        dashscope_api_key: "",
        clear_dashscope_api_key: false,
        whisper_model: data.whisper_model || "small",
        whisper_device: data.whisper_device || "auto",
        whisper_compute_type: data.whisper_compute_type || "auto"
      };
    }
    return state.models.draft;
  }

  function captureModelFormToDraft() {
    var form = document.getElementById("models-config-form");
    if (!form) return ensureModelDraft(false);
    var draft = ensureModelDraft(false);
    function val(id) {
      var el = document.getElementById(id);
      return el ? String(el.value || "") : null;
    }
    function checked(id) {
      var el = document.getElementById(id);
      return el ? Boolean(el.checked) : null;
    }
    var map = {
      "model-openai-base-url": "openai_base_url",
      "model-openai-api-key": "openai_api_key",
      "model-notes-model": "notes_model",
      "model-refine-model": "refine_model",
      "model-notes-strategy": "notes_strategy",
      "model-vision-base-url": "vision_base_url",
      "model-vision-api-key": "vision_api_key",
      "model-vision-model": "vision_model",
      "model-asr-base-url": "asr_base_url",
      "model-asr-api-key": "asr_api_key",
      "model-asr-model": "asr_model",
      "model-dashscope-api-key": "dashscope_api_key",
      "model-whisper-model": "whisper_model",
      "model-whisper-device": "whisper_device",
      "model-whisper-compute-type": "whisper_compute_type"
    };
    Object.keys(map).forEach(function (id) {
      var v = val(id);
      if (v !== null) draft[map[id]] = v;
    });
    var visionOn = checked("model-vision-enabled");
    if (visionOn !== null) draft.vision_enabled = visionOn;
    return draft;
  }

  function modelReadinessInfo() {
    var data = (state.models && state.models.data) || null;
    if (!data) {
      return {
        loaded: false,
        llmConfigured: false,
        visionConfigured: false,
        asrConfigured: false,
        ready: false,
        notesModel: "尚未读取",
        asrLabel: "OpenAI 兼容"
      };
    }
    var backend = String(data.transcription_backend || "openai").toLowerCase();
    var resolvedAsrModel = (data.resolved && data.resolved.asr_model) || data.asr_model || "qwen3-asr-flash";
    var asrLabel = backend === "dashscope" ? ("百炼 " + resolvedAsrModel)
      : backend === "local" ? ("Whisper " + (data.whisper_model || "small"))
      : (data.asr_model || "OpenAI 兼容");
    return {
      loaded: true,
      llmConfigured: Boolean(data.llm_configured),
      visionConfigured: Boolean(data.vision_configured),
      asrConfigured: Boolean(data.asr_configured),
      ready: Boolean(data.llm_configured && data.asr_configured),
      notesModel: data.notes_model || "未设置",
      asrLabel: asrLabel
    };
  }

  function activeModelSummaryCard(location) {
    var info = modelReadinessInfo();
    var onModels = state.view === "models";
    var badgeText = !info.loaded && state.models && state.models.loading
      ? "检测中"
      : (info.ready ? "模型已就绪" : (info.llmConfigured ? "待配 ASR" : "待配置模型"));
    var badgeCls = info.ready ? "is-ready" : "is-pending";
    var extra = location === "mobile" ? ' mobile-quota-block' : '';
    return '<div class="account-card sidebar-quota-compact sidebar-models-card' + extra + (onModels ? ' is-membership-active' : '') + '" data-block="models-summary">' +
      '<button type="button" class="sidebar-quota-jump" data-action="open-models" aria-label="前往模型配置">' +
      '<div class="sidebar-quota-line">' +
      '<span class="nav-status-pill ' + badgeCls + '">' + esc(badgeText) + '</span>' +
      '<span class="sidebar-quota-arrow" aria-hidden="true">→</span>' +
      '</div>' +
      '<div class="sidebar-quota-meta"><span>对话：' + esc(info.notesModel) + '</span><span>语音：' + esc(info.asrLabel) + '</span></div>' +
      '</button></div>';
  }

  function modelTestResultBanner(target) {
    var res = state.models && state.models.testResult;
    if (!res || res.target !== target) return "";
    var cls = res.ok ? "model-test-result is-ok" : "model-test-result is-err";
    var prefix = res.ok ? "✓ 连接成功" : "⚠ 测试未通过";
    var latency = res.latency_ms ? (" · " + res.latency_ms + "ms") : "";
    return '<div class="' + cls + '" role="status" data-model-test-result="' + esc(target) + '">' +
      '<strong>' + esc(prefix + latency) + '</strong>' +
      '<span>' + esc(res.message || res.detail || "") + '</span>' +
      '</div>';
  }

  function modelSettingsScreen() {
    var copy = (COPY && COPY.models) || {};
    var data = (state.models && state.models.data) || {};
    var draft = ensureModelDraft(false);
    var presets = Array.isArray(data.presets) ? data.presets : [];
    var loading = Boolean(state.models && state.models.loading && !state.models.loaded);
    var saving = Boolean(state.models && state.models.saving);
    var testing = (state.models && state.models.testing) || "";
    var backend = String(draft.transcription_backend || "openai").toLowerCase();
    var presetButtons = presets.map(function (preset) {
      var active = String(draft.openai_base_url || "").trim().replace(/\/+$/, "") === String(preset.base_url || "").trim().replace(/\/+$/, "");
      return '<button type="button" class="btn btn-small model-preset-chip' + (active ? ' btn-primary' : ' btn-quiet') + '" data-action="apply-model-preset" data-preset="' + esc(preset.id) + '">' +
        esc(preset.label || preset.id) + '</button>';
    }).join("");

    var openaiKeyHint = draft.clear_openai_api_key
      ? "将在保存时清除已保存的 API Key"
      : (data.openai_api_key_set
          ? ("当前已配置：" + (data.openai_api_key_masked || "sk-***") + "（留空保持不变）")
          : "请输入 API Key（如 sk-...，Ollama 可留空）");
    var visionKeyHint = draft.clear_vision_api_key
      ? "将在保存时清除视觉模型 API Key"
      : (data.vision_api_key_set
          ? ("已单独配置：" + (data.vision_api_key_masked || "sk-***") + "（留空保持不变）")
          : "填入阿里云百炼 API Key（留空且下方已填百炼 Key 时将自动复用）");
    var asrKeyHint = draft.clear_asr_api_key
      ? "将在保存时清除 ASR API Key（改回复用主模型）"
      : (data.asr_api_key_set
          ? ("已单独配置：" + (data.asr_api_key_masked || "sk-***") + "（留空保持不变）")
          : "留空则复用上方对话大模型 API Key");
    var dsKeyHint = draft.clear_dashscope_api_key
      ? "将在保存时清除百炼 API Key"
      : (data.dashscope_api_key_set
          ? ("已配置：" + (data.dashscope_api_key_masked || "sk-***") + "（留空保持不变）")
          : "请输入阿里云百炼 API Key（sk-...，与上方视觉 OCR 可共用同一个 Key）");

    var asrBackendPanel = "";
    if (backend === "dashscope") {
      var dsModelValue = (draft.asr_model && draft.asr_model !== "whisper-1")
        ? String(draft.asr_model).trim()
        : "qwen-audio-3.1-asr-flash";
      var dsPresets = [
        { id: "qwen-audio-3.1-asr-flash", label: "qwen-audio-3.1-asr-flash（3.1 按 Token 计费，约 ¥0.08/h，推荐）" },
        { id: "qwen-audio-3.0-asr-flash", label: "qwen-audio-3.0-asr-flash（3.0 原生接口，带词级时间戳）" },
        { id: "qwen3-asr-flash", label: "qwen3-asr-flash（3.0 兼容接口，按秒计费 ¥0.79/h）" }
      ];
      var dsIsPreset = dsPresets.some(function (p) { return p.id === dsModelValue; });
      var dsOptions = dsPresets.map(function (p) {
        return '<option value="' + esc(p.id) + '"' + (dsModelValue === p.id ? ' selected' : '') + '>' + esc(p.label) + '</option>';
      }).join("") + (!dsIsPreset && dsModelValue
        ? '<option value="' + esc(dsModelValue) + '" selected>' + esc(dsModelValue) + '（自定义）</option>'
        : "");
      asrBackendPanel =
        '<div class="model-field-grid">' +
        '<div class="model-field">' +
        '<label class="field-label" for="model-dashscope-api-key">阿里云百炼 DashScope API Key</label>' +
        '<div class="model-secret-row">' +
        '<input id="model-dashscope-api-key" type="password" class="text-input" autocomplete="new-password" placeholder="' + esc(dsKeyHint) + '" value="' + esc(draft.dashscope_api_key) + '">' +
        (data.dashscope_api_key_set && !draft.clear_dashscope_api_key
          ? button("清除已存 Key", "clear-model-key", { small: true, quiet: true, attrs: { "data-key-field": "dashscope_api_key" } })
          : "") +
        '</div></div>' +
        '<div class="model-field">' +
        '<label class="field-label" for="model-asr-model">百炼语音识别模型（ASR_MODEL）</label>' +
        '<select id="model-asr-model" class="text-input">' + dsOptions + '</select>' +
        '</div>' +
        '<div class="model-field">' +
        '<label class="field-label" for="model-asr-base-url">百炼接口 Base URL（选填）</label>' +
        '<input id="model-asr-base-url" type="text" class="text-input" autocomplete="off" placeholder="留空默认使用阿里云百炼国内兼容地址" value="' + esc(draft.asr_base_url) + '">' +
        '</div>' +
        '</div>' +
        '<small class="form-note">支持 <code>qwen-audio-3.1-asr-flash</code>（自动走百炼原生接口并返回词级时间戳，按 Token 计费更省钱）及 <code>qwen3-asr-flash</code> 等版本；音频分段在内存中流式处理，不落盘保存。</small>';
    } else if (backend === "local") {
      var la = state.localAsr || { loading: false, loaded: false, inspection: null, job: null, installerOpen: false, mirror: "official", variant: "cuda", error: "" };
      var insp = la.inspection;
      var job = la.job;
      var jobRunning = Boolean(job && job.status === "running");
      var gpu = insp && insp.gpu ? insp.gpu : null;
      var fwReady = insp ? Boolean(insp.faster_whisper_installed) : Boolean(data.local_asr_available);
      var cudaReady = insp ? Boolean(insp.cuda_ready) : false;

      var localBadge = fwReady
        ? ('<span class="status-badge indexed">✓ 本机已安装 faster-whisper' + (cudaReady ? '（GPU CUDA 已就绪）' : '（CPU 模式）') + '</span>')
        : '<span class="status-badge urgent">未安装本机 faster-whisper（选装组件，可点击下方按钮自动检测显卡并一键安装）</span>';

      var gpuSummary = "";
      if (la.loading && !insp) {
        gpuSummary = '<p class="form-note">正在检测本机 NVIDIA 显卡与 CUDA 驱动版本…</p>';
      } else if (insp && insp.summary) {
        gpuSummary = '<p class="local-asr-summary">' + esc(insp.summary) + '</p>';
      } else if (la.error) {
        gpuSummary = '<p class="form-note" role="alert">' + esc(la.error) + '</p>';
      }

      if (insp && insp.managed_directory) {
        gpuSummary += '<p class="form-note">Coton 专用组件与模型目录 <code>' + esc(insp.managed_directory) + '</code></p>';
      }
      var installerBox = "";
      if (la.installerOpen && !jobRunning) {
        var canCuda = Boolean(gpu && gpu.has_nvidia_gpu && gpu.cuda12_supported);
        var curVariant = la.variant === "cpu" ? "cpu" : (canCuda ? "cuda" : "cpu");
        var curMirror = la.mirror || "official";
        var mirrorList = (insp && insp.mirrors) || [
          { id: "official", label: "官方默认源（PyPI + HuggingFace，适合已配置代理或海外网络）" },
          { id: "tuna", label: "国内清华镜像（TUNA PyPI + HF-Mirror，适合校园网直连）" },
          { id: "aliyun", label: "国内阿里云镜像（Aliyun PyPI + HF-Mirror）" }
        ];
        var mirrorOpts = mirrorList.map(function (m) {
          return '<option value="' + esc(m.id) + '"' + (curMirror === m.id ? ' selected' : '') + '>' + esc(m.label) + '</option>';
        }).join("");
        var gpuHint = canCuda
          ? ('检测到 ' + esc(gpu.gpu_name) + '（' + esc(gpu.vram_gb) + ' GB 显存，驱动支持 CUDA ' + esc(gpu.driver_cuda_version) + '），无需另装系统 CUDA Toolkit。')
          : (gpu && gpu.has_nvidia_gpu && gpu.driver_too_old
              ? ('检测到 ' + esc(gpu.gpu_name) + '，但驱动仅支持 CUDA ' + esc(gpu.driver_cuda_version) + '（需 ≥ 12.0），建议先升级显卡驱动或改选 CPU 版。')
              : '未检测到 NVIDIA 独立显卡，建议安装轻量 CPU 版，或切换上方「阿里云百炼 3.1 ASR」。');
        installerBox =
          '<div class="local-asr-installer" role="region" aria-label="安装本地 Whisper 与 CUDA 加速">' +
          '<p class="local-asr-installer-title">按需安装本地 Faster-Whisper（请选择版本与下载网络源）</p>' +
          '<p class="form-note">' + gpuHint + '</p>' +
          '<div class="model-field-grid">' +
          '<div class="model-field"><label class="field-label" for="local-asr-variant">安装版本</label>' +
          '<select id="local-asr-variant" class="text-input">' +
          '<option value="cuda"' + (curVariant === "cuda" ? ' selected' : '') + (canCuda ? '' : ' disabled') + '>CUDA 12 GPU 加速版（约 500 MB，含 cuBLAS/cuDNN 运行库）</option>' +
          '<option value="cpu"' + (curVariant === "cpu" ? ' selected' : '') + '>轻量 CPU 版（约 120 MB，无独显可用）</option>' +
          '</select></div>' +
          '<div class="model-field"><label class="field-label" for="local-asr-mirror">下载网络源（按你的网络环境选择）</label>' +
          '<select id="local-asr-mirror" class="text-input">' + mirrorOpts + '</select></div>' +
          '</div>' +
          '<div class="local-asr-installer-actions">' +
          button("确认下载并安装", "start-local-asr-install", { primary: true, small: true }) +
          button("取消", "close-local-asr-installer", { small: true, quiet: true }) +
          '</div></div>';
      }

      var jobPanel = "";
      if (job && job.status && job.status !== "idle") {
        var barPct = Math.max(0, Math.min(100, Number(job.percent) || 0));
        var jobCls = job.status === "error" ? "local-asr-job is-err" : (job.status === "done" ? "local-asr-job is-ok" : "local-asr-job");
        var logsMarkup = (job.logs && job.logs.length)
          ? '<details class="local-asr-logs"><summary>查看安装输出日志（最近 ' + job.logs.length + ' 行）</summary><pre>' + esc(job.logs.join("\n")) + '</pre></details>'
          : "";
        jobPanel =
          '<div class="' + jobCls + '" role="status">' +
          '<div class="local-asr-job-head"><strong>' + esc(job.stage || (jobRunning ? "正在安装…" : "")) + '</strong><span>' + esc(barPct) + '%</span></div>' +
          (jobRunning ? '<div class="local-asr-bar"><div class="local-asr-bar-fill" style="width:' + barPct + '%"></div></div>' : '') +
          '<p class="local-asr-job-msg">' + esc(job.message || "") + '</p>' +
          logsMarkup +
          '</div>';
      }

      var installBtnLabel = cudaReady
        ? "重新检测 / 切换版本"
        : (fwReady ? "检测显卡并安装 GPU CUDA 加速" : "检测显卡并一键安装本地 Whisper");
      if (insp && insp.managed_directory) {
        installBtnLabel = fwReady ? "重新安装本地 Whisper" : "安装本地 Whisper（CPU）";
      }
      var localActions =
        '<div class="local-asr-actions">' +
        button(la.loading ? "正在检测显卡…" : installBtnLabel, "open-local-asr-installer", { primary: !cudaReady, small: true, disabled: Boolean(jobRunning || la.loading) }) +
        (fwReady ? button("卸载本地 Whisper（释放空间）", "uninstall-local-asr", { small: true, quiet: true, disabled: Boolean(jobRunning) }) : "") +
        '</div>';

      var whisperModels = ["tiny", "base", "small", "medium", "large-v3"].map(function (m) {
        return '<option value="' + m + '"' + (draft.whisper_model === m ? ' selected' : '') + '>' + m + '</option>';
      }).join("");
      var whisperDevices = ["auto", "cpu", "cuda"].map(function (d) {
        return '<option value="' + d + '"' + (draft.whisper_device === d ? ' selected' : '') + '>' + d + '</option>';
      }).join("");
      var whisperCompute = ["auto", "int8", "float16", "float32"].map(function (c) {
        return '<option value="' + c + '"' + (draft.whisper_compute_type === c ? ' selected' : '') + '>' + c + '</option>';
      }).join("");
      asrBackendPanel =
        '<div class="local-asr-card">' +
        '<div class="model-local-status">' + localBadge + '</div>' +
        gpuSummary +
        localActions +
        installerBox +
        jobPanel +
        '</div>' +
        '<div class="model-field-grid model-field-grid-3">' +
        '<div class="model-field"><label class="field-label" for="model-whisper-model">Whisper 模型尺寸</label>' +
        '<select id="model-whisper-model" class="text-input">' + whisperModels + '</select></div>' +
        '<div class="model-field"><label class="field-label" for="model-whisper-device">计算设备</label>' +
        '<select id="model-whisper-device" class="text-input">' + whisperDevices + '</select></div>' +
        '<div class="model-field"><label class="field-label" for="model-whisper-compute-type">量化精度</label>' +
        '<select id="model-whisper-compute-type" class="text-input">' + whisperCompute + '</select></div>' +
        '</div>';
    } else {
      asrBackendPanel =
        '<div class="model-field-grid">' +
        '<div class="model-field"><label class="field-label" for="model-asr-base-url">ASR Base URL（选填）</label>' +
        '<input id="model-asr-base-url" type="text" class="text-input" autocomplete="off" placeholder="留空则默认沿用上方对话模型 Base URL" value="' + esc(draft.asr_base_url) + '"></div>' +
        '<div class="model-field"><label class="field-label" for="model-asr-api-key">ASR API Key（选填）</label>' +
        '<div class="model-secret-row">' +
        '<input id="model-asr-api-key" type="password" class="text-input" autocomplete="new-password" placeholder="' + esc(asrKeyHint) + '" value="' + esc(draft.asr_api_key) + '">' +
        (data.asr_api_key_set && !draft.clear_asr_api_key
          ? button("清除已存 Key", "clear-model-key", { small: true, quiet: true, attrs: { "data-key-field": "asr_api_key" } })
          : "") +
        '</div></div>' +
        '<div class="model-field"><label class="field-label" for="model-asr-model">语音转写模型名</label>' +
        '<input id="model-asr-model" type="text" class="text-input" autocomplete="off" placeholder="whisper-1" value="' + esc(draft.asr_model || "whisper-1") + '"></div>' +
        '</div>' +
        '<small class="form-note">支持任意 OpenAI Audio Transcriptions 兼容接口（提示：DeepSeek 官方暂无语音转写端点，可切换“阿里云百炼”或“本机 Faster-Whisper”，也可在此单独填写 OpenAI/Groq 等 ASR 接口）。</small>';
    }

    return breadcrumb([{ label: "我的课程", action: "open-dashboard" }, { label: "模型配置" }]) +
      '<div class="topline"><div><h1 class="page-title">' + esc(copy.title || "模型配置（BYOK）") + '</h1>' +
      '<p class="page-desc">' + esc(copy.subtitle || "保存后，API Key 会以明文写入本机 .env，方便下次使用。请勿分享该文件。") + '</p></div></div>' +
      '<div class="campus-trust-callout" data-byok-security-note>' +
      '<strong>使用云端模型前</strong> · ' +
      '<span>' + esc(copy.security_note || "测试前请核对接口地址。云端服务会收到所需的音频、图片或文字，并可能按用量计费。") + '</span>' +
      '</div>' +
      (loading ? '<section class="panel" role="status">正在读取当前本机 .env 模型配置…</section>' : '') +
      (state.models && state.models.error ? '<p class="form-note" role="alert">' + esc(state.models.error) + '</p>' : '') +
      '<form id="models-config-form" class="models-config-form" data-models-form>' +
      '<section class="panel model-config-section" data-model-llm-card>' +
      '<div class="model-section-head"><div><h2>1 · 对话大模型（课堂笔记 · 精细整理 · 导图自测 · AI 问答）</h2></div>' +
      '<span class="nav-status-pill ' + (data.llm_configured ? 'is-ready' : 'is-pending') + '">' + (data.llm_configured ? '✓ 已配置' : '待配置') + '</span></div>' +
      '<div class="model-field-grid">' +
      '<div class="model-field"><label class="field-label" for="model-openai-base-url">API Base URL（默认 DeepSeek，更换服务商可手动修改）</label>' +
      '<input id="model-openai-base-url" type="text" class="text-input" autocomplete="off" placeholder="默认已填 DeepSeek 地址，切换其他模型可手动修改" value="' + esc(draft.openai_base_url) + '"></div>' +
      '<div class="model-field"><label class="field-label" for="model-openai-api-key">API Key</label>' +
      '<div class="model-secret-row">' +
      '<input id="model-openai-api-key" type="password" class="text-input" autocomplete="new-password" placeholder="' + esc(openaiKeyHint) + '" value="' + esc(draft.openai_api_key) + '">' +
      (data.openai_api_key_set && !draft.clear_openai_api_key
        ? button("清除已存 Key", "clear-model-key", { small: true, quiet: true, attrs: { "data-key-field": "openai_api_key" } })
        : "") +
      '</div></div>' +
      '<div class="model-field"><label class="field-label" for="model-notes-model">主模型（NOTES_MODEL）</label>' +
      '<input id="model-notes-model" type="text" class="text-input" autocomplete="off" placeholder="deepseek-flash / deepseek-v4-pro / qwen-plus" value="' + esc(draft.notes_model) + '"></div>' +
      '<div class="model-field"><label class="field-label" for="model-refine-model">精细整理专用模型（选填，REFINE_MODEL）</label>' +
      '<input id="model-refine-model" type="text" class="text-input" autocomplete="off" placeholder="留空则默认复用主模型（可填推理强模型如 deepseek-v4-pro）" value="' + esc(draft.refine_model) + '"></div>' +
      '<div class="model-field"><label class="field-label" for="model-notes-strategy">默认笔记生成模式</label>' +
      '<select id="model-notes-strategy" class="text-input">' +
      '<option value="topics"' + (draft.notes_strategy === "topics" ? ' selected' : '') + '>按知识点模块精讲（推荐）</option>' +
      '<option value="transcript"' + (draft.notes_strategy === "transcript" ? ' selected' : '') + '>按课堂时间顺序逐段整理</option>' +
      '</select></div>' +
      '</div>' +
      '<div class="model-section-actions">' +
      button(testing === "llm" ? "正在测试对话模型…" : "测试对话模型连接", "test-model-connection", { small: true, quiet: true, disabled: Boolean(testing || saving), attrs: { "data-target": "llm" } }) +
      '</div>' +
      modelTestResultBanner("llm") +
      '</section>' +
      '<section class="panel model-config-section" data-model-vision-card>' +
      '<div class="model-section-head"><div><h2>2 · 黑板板书与课件视觉识别（VLM OCR）</h2></div>' +
      '<span class="nav-status-pill ' + (!draft.vision_enabled ? 'is-muted' : data.vision_configured ? 'is-ready' : 'is-pending') + '">' +
      (!draft.vision_enabled ? '已关闭' : data.vision_configured ? '✓ 可用' : '待配置') + '</span></div>' +
      '<label class="model-toggle-label"><input id="model-vision-enabled" type="checkbox"' + (draft.vision_enabled ? ' checked' : '') + '> <span>启用多模态视觉模型提取课堂黑板手写板书与数学公式（关闭则仅依赖语音转写 + PDF 课件文本）</span></label>' +
      '<div class="model-field-grid">' +
      '<div class="model-field"><label class="field-label" for="model-vision-base-url">视觉模型 Base URL（默认阿里云百炼，更换可手改）</label>' +
      '<input id="model-vision-base-url" type="text" class="text-input" autocomplete="off" placeholder="默认已填阿里云百炼地址，更换其他服务商可手动修改" value="' + esc(draft.vision_base_url) + '"></div>' +
      '<div class="model-field"><label class="field-label" for="model-vision-api-key">视觉模型 API Key（与下方百炼 ASR 可共用）</label>' +
      '<div class="model-secret-row">' +
      '<input id="model-vision-api-key" type="password" class="text-input" autocomplete="new-password" placeholder="' + esc(visionKeyHint) + '" value="' + esc(draft.vision_api_key) + '">' +
      (data.vision_api_key_set && !draft.clear_vision_api_key
        ? button("清除已存 Key", "clear-model-key", { small: true, quiet: true, attrs: { "data-key-field": "vision_api_key" } })
        : "") +
      '</div></div>' +
      '<div class="model-field"><label class="field-label" for="model-vision-model">视觉模型名称</label>' +
      '<input id="model-vision-model" type="text" class="text-input" autocomplete="off" placeholder="默认 qwen3-vl-plus（更换其他服务商可手动修改）" value="' + esc(draft.vision_model) + '"></div>' +
      '</div>' +
      '<div class="model-section-actions">' +
      button(testing === "vision" ? "正在测试视觉模型…" : "测试视觉模型连接", "test-model-connection", { small: true, quiet: true, disabled: Boolean(testing || saving || !draft.vision_enabled), attrs: { "data-target": "vision" } }) +
      '</div>' +
      modelTestResultBanner("vision") +
      '</section>' +
      '<section class="panel model-config-section" data-model-asr-card>' +
      '<div class="model-section-head"><div><h2>3 · 课堂回放语音转写（ASR）</h2></div>' +
      '<span class="nav-status-pill ' + (data.asr_configured ? 'is-ready' : 'is-pending') + '">' + (data.asr_configured ? '✓ 已配置' : '待配置') + '</span></div>' +
      '<div class="model-asr-tabs" role="tablist" aria-label="语音转写后端">' +
      button("阿里云百炼（推荐中文）", "select-asr-backend", { small: true, primary: backend === "dashscope", quiet: backend !== "dashscope", attrs: { "data-backend": "dashscope" } }) +
      button("本机 Faster-Whisper", "select-asr-backend", { small: true, primary: backend === "local", quiet: backend !== "local", attrs: { "data-backend": "local" } }) +
      button("OpenAI 兼容接口", "select-asr-backend", { small: true, primary: backend === "openai", quiet: backend !== "openai", attrs: { "data-backend": "openai" } }) +
      '</div>' +
      asrBackendPanel +
      '<div class="model-section-actions">' +
      button(testing === "asr" ? "正在检查转写后端…" : "测试语音转写配置", "test-model-connection", { small: true, quiet: true, disabled: Boolean(testing || saving), attrs: { "data-target": "asr" } }) +
      '</div>' +
      modelTestResultBanner("asr") +
      '</section>' +
      '<div class="model-save-bar">' +
      button(saving ? "正在写入 .env…" : "保存模型配置并应用", "save-model-settings", { primary: true, disabled: Boolean(saving) }) +
      '<span class="form-note">密钥以明文保存。留空会保留原值，删除时请先点「清除已存 Key」再保存。</span>' +
      '</div>' +
      '</form>';
  }

  function cachedCourseNotice(course) {
    if (!course.read_only) return '';
    return course.read_only_message || '这门课是上次缓存的本地目录；点击上方「更新课程目录」重新连接教学网。';
  }

  function desktopUpdateBanner() {
    var du = state.desktopUpdate;
    if (!du || !du.available || !du.latest_version) return "";
    var dl = du.download || { state: "idle" };
    var activeDownload = dl.state === "downloading" || dl.state === "verifying" || dl.state === "ready" || dl.state === "failed";
    if (!activeDownload && state.desktopUpdateDismissedVersion === du.latest_version) return "";

    var headline = "发现新版本 v" + du.latest_version + "（当前 v" + (du.current_version || "") + "）";
    var bodyHtml = "";
    var actionsHtml = "";

    if (dl.state === "downloading" || dl.state === "verifying") {
      var pct = Math.max(0, Math.min(100, Math.round(Number(dl.percent) || 0)));
      var detail = dl.state === "verifying"
        ? "正在校验 SHA-256 完整性…"
        : (dl.total_bytes
          ? "正在下载 " + (dl.asset_name || "新版安装包") + " · " + pct + "%（" + formatTransfer(dl.downloaded_bytes) + " / " + formatTransfer(dl.total_bytes) + "）"
          : "正在下载新版安装包… " + formatTransfer(dl.downloaded_bytes));
      bodyHtml =
        '<div class="desktop-update-progress">' +
        '<progress class="recording-progress-bar" aria-label="下载更新进度" value="' + pct + '" max="100"></progress>' +
        '<span>' + esc(detail) + '</span>' +
        '</div>';
      actionsHtml = button("前往发布页", "desktop-update-open-release", { small: true, quiet: true });
    } else if (dl.state === "ready") {
      var verifyText = dl.verified ? "（SHA-256 校验通过）" : "";
      bodyHtml =
        '<p class="desktop-update-desc is-ready">✓ 安装包已下载并自动打开' + esc(verifyText) +
        '：请将弹出窗口中的 <strong>Coton</strong> 拖入「应用程序」替换旧版，重新打开即可完成更新（课程、笔记与配置会完整保留）。</p>';
      actionsHtml =
        button("重新打开安装包", "desktop-update-open-dmg", { small: true, primary: true }) +
        button("前往发布页", "desktop-update-open-release", { small: true, quiet: true }) +
        button("收起提示", "desktop-update-dismiss", { small: true, quiet: true, attrs: { "data-version": du.latest_version } });
    } else {
      var notesLine = du.release_notes ? du.release_notes + " · " : "";
      bodyHtml =
        '<p class="desktop-update-desc">' +
        esc(notesLine + "更新不会影响你的课程、笔记、模型配置与账号数据。") +
        '</p>' +
        (dl.state === "failed" && dl.error
          ? '<p class="desktop-update-error" role="alert">' + esc(dl.error) + '</p>'
          : "");
      actionsHtml =
        (du.can_download_dmg
          ? button(dl.state === "failed" ? "重试一键下载" : "一键下载并打开安装包", "desktop-update-download", { small: true, primary: true })
          : button("前往下载新版", "desktop-update-open-release", { small: true, primary: true })) +
        (du.can_download_dmg ? button("前往发布页", "desktop-update-open-release", { small: true, quiet: true }) : "") +
        button("暂不提示", "desktop-update-dismiss", { small: true, quiet: true, attrs: { "data-version": du.latest_version } });
    }

    return (
      '<section class="desktop-update-banner" data-block="desktop-update" role="status" aria-live="polite">' +
      '<div class="desktop-update-head">' +
      '<span class="desktop-update-badge">有可用更新</span>' +
      '<strong>' + esc(headline) + '</strong>' +
      '</div>' +
      bodyHtml +
      '<div class="desktop-update-actions">' + actionsHtml + '</div>' +
      '</section>'
    );
  }

  function updateCard() {
    var copy = COPY.update;
    var du = state.desktopUpdate;
    var u = state.update;
    var currentVersion = (du && du.current_version) || (u && (u.current_version || u.version)) || "";
    if (!currentVersion) return "";

    if (du && du.repo) {
      var dl = du.download || { state: "idle" };
      var statusText = state.desktopUpdateChecking
        ? "正在检查更新…"
        : du.available && du.latest_version
          ? (dl.state === "downloading"
            ? "正在下载 v" + du.latest_version + " (" + Math.round(Number(dl.percent) || 0) + "%)"
            : dl.state === "verifying"
              ? "正在校验安装包…"
              : dl.state === "ready"
                ? "v" + du.latest_version + " 安装包已就绪"
                : "发现新版本 v" + du.latest_version)
          : du.status === "unavailable"
            ? "离线或暂无法连接 GitHub"
            : copy.up_to_date;
      var cardAction = du.available && du.latest_version
        ? (dl.state === "ready"
          ? button("打开安装包", "desktop-update-open-dmg", { small: true, primary: true })
          : dl.state === "downloading" || dl.state === "verifying"
            ? ""
            : du.can_download_dmg
              ? button("一键更新", "desktop-update-download", { small: true, primary: true })
              : button("前往更新", "desktop-update-open-release", { small: true, primary: true }))
        : button(state.desktopUpdateChecking ? "检查中…" : "检查更新", "desktop-update-check", {
            small: true,
            quiet: true,
            disabled: Boolean(state.desktopUpdateChecking)
          });
      return (
        '<div class="update-card' + (du.available ? " is-available" : "") + '" data-block="update">' +
        '<div class="update-card-row"><div class="account-name">' +
        esc(template(copy.version, { version: currentVersion })) +
        '</div>' + cardAction + '</div>' +
        '<p class="update-card-status">' + esc(statusText) + '</p>' +
        '</div>'
      );
    }

    var legacyStatus = u && u.status;
    var legacyAvailable = u && (u.available_version || u.latest_version);
    if (!legacyStatus || legacyStatus === "desktop_managed" || legacyStatus === "unavailable") {
      return (
        '<div class="update-card" data-block="update"><div class="account-name">' +
        esc(template(copy.version, { version: currentVersion })) +
        '</div><p class="update-card-status">' +
        esc(copy.desktop_managed) +
        "</p></div>"
      );
    }
    var isAvailable = legacyStatus === "available" || legacyStatus === "requested" || legacyStatus === "deferred";
    var status = isAvailable && legacyAvailable
      ? template(copy.available, { version: legacyAvailable })
      : copy.up_to_date;
    var action = isAvailable && legacyAvailable
      ? button(legacyStatus === "requested" ? copy.requested : legacyStatus === "deferred" ? copy.retry : copy.action, "request-update", {
          small: true,
          disabled: legacyStatus === "requested",
          attrs: { "data-version": legacyAvailable }
        })
      : "";
    return (
      '<div class="update-card" data-block="update"><div class="account-name">' +
      esc(template(copy.version, { version: currentVersion })) +
      '</div><p class="update-card-status">' +
      esc(status) +
      "</p>" +
      action +
      "</div>"
    );
  }

  function startDesktopUpdateDownload() {
    writeDismissedUpdateVersion("");
    return requestJson("/api/update/desktop/download", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}"
    }).then(function (result) {
      if (!result.ok) {
        var err = (result.body && result.body.detail) || "启动下载失败，请前往发布页手动下载。";
        showToast(err);
        return;
      }
      if (result.body) {
        state.desktopUpdate = result.body;
        render();
        scheduleDesktopUpdatePoll();
      }
      showToast("正在后台下载新版安装包，完成后将自动打开。");
    });
  }

  function openDesktopReleasePage() {
    return requestJson("/api/update/desktop/open-release", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}"
    }).then(function (result) {
      if (!result.ok) {
        showToast((result.body && result.body.detail) || "无法打开浏览器，请手动访问 GitHub Releases。");
        return;
      }
      showToast("已在浏览器中打开发布页。");
    });
  }

  function openDesktopDownloadedDmg() {
    return requestJson("/api/update/desktop/open-dmg", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}"
    }).then(function (result) {
      if (!result.ok) {
        showToast((result.body && result.body.detail) || "未找到安装包，请重新下载。");
        return;
      }
      showToast("已打开新版安装包，请将 Coton 拖入「应用程序」替换旧版。");
    });
  }

  function checkDesktopUpdateManual() {
    if (state.desktopUpdateChecking) return Promise.resolve();
    return loadDesktopUpdate(true).then(function (du) {
      if (du && du.available && du.latest_version) {
        writeDismissedUpdateVersion("");
        render();
        showToast("发现新版本 v" + du.latest_version + "，可点击「一键更新」下载。");
      } else if (du && du.status === "up_to_date") {
        render();
        showToast("当前已是最新版本 v" + du.current_version + "。");
      } else {
        render();
        showToast("暂无法连接到 GitHub 检查更新，请检查网络或代理后重试。");
      }
    });
  }

  function dismissDesktopUpdate(version) {
    if (version) writeDismissedUpdateVersion(version);
    render();
  }

  function requestUpdate(version) {
    return requestJson("/api/update/request", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ version: version })
    }).then(function (result) {
      if (!result.ok) return showToast(COPY.update.request_failed);
      var status = result.body && result.body.status;
      if (state.update) state.update.status = status;
      render();
      showToast(status === "deferred" ? COPY.update.deferred : COPY.update.requested);
    });
  }

  function supportCard() {
    return (
      '<div class="sidebar-support-card" data-block="tech-support">' +
      '<div class="sidebar-support-title">技术支持</div>' +
      '<p class="sidebar-support-text">如遇使用问题，可联系 <a href="mailto:coton2026@126.com">coton2026@126.com</a></p>' +
      '</div>'
    );
  }

  function shell(content) {
    var modelInfo = modelReadinessInfo();
    var modelPill = (!modelInfo.loaded && state.models && state.models.loading)
      ? ''
      : '<span class="nav-status-pill ' + (modelInfo.ready ? 'is-connected' : 'is-pending') + '">' +
        (modelInfo.ready ? '已配置' : '待配置') + '</span>';
    var campusPill = !state.campus.configured
      ? '<span class="nav-status-pill">未连接</span>'
      : state.campus.sessionExpired
        ? '<span class="nav-status-pill is-expired" title="教学网登录会话已过期，请重新扫码或登录">已过期</span>'
        : '<span class="nav-status-pill is-connected">已连接</span>';
    return (
      '<div class="app-shell"><aside class="sidebar" aria-label="' +
      esc(COPY.nav.label) +
      '">' +
      brand(false) +
      '<p class="side-kicker">' +
      esc(COPY.nav.kicker) +
      '</p><nav class="nav"><button type="button" class="' +
      (state.view === "dashboard" || state.view === "campus-course" ? "active" : "") +
      '" data-nav="dashboard" data-action="open-dashboard"' +
      (state.view === "dashboard" ? ' aria-current="page"' : "") +
      '><span class="nav-icon" aria-hidden="true">' +
      esc(GLYPH.home) +
      "</span>" +
      esc(COPY.nav.dashboard) +
      '</button><button type="button" class="btn btn-quiet' + (state.view === "models" ? " active" : "") + '" data-nav="models" data-action="open-models"' + (state.view === "models" ? ' aria-current="page"' : "") + '><span class="nav-icon" aria-hidden="true">◈</span><span>' + esc(COPY.nav.models || "模型配置") + '</span>' + modelPill + '</button>' +
      '<button type="button" class="btn btn-quiet' + (state.view === "mcp-hub" ? " active" : "") + '" data-nav="mcp-hub" data-action="open-mcp-hub"' + (state.view === "mcp-hub" ? ' aria-current="page"' : "") + '><span class="nav-icon" aria-hidden="true">✦</span><span>' + esc(COPY.nav.mcp_hub || "AI 接入 (MCP)") + '</span></button>' +
      '<button type="button" class="btn btn-quiet' + (state.view === "campus-account" ? " active" : "") + '" data-nav="campus-account" data-action="campus-account-settings"' + (state.view === "campus-account" ? ' aria-current="page"' : "") + '><span class="nav-icon" aria-hidden="true">⚙</span><span>' + esc(COPY.nav.campus_account || "教学网连接") + '</span>' + campusPill + '</button>' +
      '</nav><div class="sidebar-spacer"></div>' +
      activeModelSummaryCard("desktop") +
      updateCard() +
      supportCard() +
      '</aside><header class="mobile-topbar"><div class="mobile-topbar-left">' +
      '<button type="button" class="mobile-overview" data-nav="dashboard" data-action="open-dashboard" aria-label="' +
      esc(COPY.nav.dashboard) +
      '"' +
      (state.view === "dashboard" ? ' aria-current="page"' : "") +
      '><span aria-hidden="true">' +
      esc(GLYPH.home) +
      '</span><span>' +
      esc(COPY.nav.dashboard) +
      '</span></button>' +
      brand(true) +
      '</div><div class="mobile-connection">' +
      '</div><details class="mobile-account-menu" data-persistent-disclosure="mobile-account"><summary>工作台配置</summary><div class="mobile-account-content">' +
      '<div class="mobile-quick-nav">' +
      button(COPY.nav.models || "模型配置", "open-models", { small: true, quiet: true }) +
      button(COPY.nav.mcp_hub || "AI 接入 (MCP)", "open-mcp-hub", { small: true, quiet: true }) +
      button(COPY.nav.campus_account || "教学网连接", "campus-account-settings", { small: true, quiet: true }) +
      '</div>' +
      activeModelSummaryCard("mobile") + updateCard() + supportCard() +
      '</div></details></header>' +
      '<main class="main"><div class="main-inner">' +
      desktopUpdateBanner() +
      content +
      "</div></main></div>"
    );
  }

  /* -- dashboard --------------------------------------------------------- */

  function dashboardScreen() {
    return campusDashboardScreen();
  }

  /* -- course detail ----------------------------------------------------- */

  function breadcrumb(trail, extraHtml) {
    var parts = trail.map(function (item) {
      if (!item.action) return "<span>" + esc(item.label) + "</span>";
      var attrs = "";
      if (item.course) attrs = ' data-course="' + esc(item.course) + '"';
      return (
        '<button type="button" data-action="' +
        esc(item.action) +
        '"' +
        attrs +
        ">" +
        esc(item.label) +
        "</button>"
      );
    });
    return (
      '<div class="breadcrumb">' +
      parts.join('<span aria-hidden="true">/</span>') +
      (extraHtml || '') +
      "</div>"
    );
  }

  function formatTransfer(bytes) {
    if (!bytes) return "0 B";
    if (bytes < 1024) return Math.round(bytes) + " B";
    if (bytes < 1048576) return (bytes / 1024).toFixed(bytes >= 102400 ? 0 : 1) + " KB";
    return (bytes / 1048576).toFixed(bytes >= 104857600 ? 0 : 1) + " MB";
  }

  function termReviewUrl(courseId, recordingId) {
    return "/api/campus/courses/" + encodeURIComponent(courseId) + "/recordings/" +
      encodeURIComponent(recordingId) + "/term-review";
  }

  function openTermReview(recordingId) {
    var courseId = state.campus.courseId;
    var current = state.termReview;
    if (current.courseId === courseId && current.recordingId === recordingId) {
      state.termReview = { courseId: "", recordingId: "", status: "idle", target: null, transcriptSha256: "", videoAvailable: false, confirmed: false, error: "" };
      render();
      return;
    }
    var review = { courseId: courseId, recordingId: recordingId, status: "loading", target: null, transcriptSha256: "", videoAvailable: false, confirmed: false, error: "" };
    state.termReview = review;
    render();
    return requestJson(termReviewUrl(courseId, recordingId)).then(function (result) {
      if (state.termReview !== review || state.campus.courseId !== courseId) return;
      if (!result.ok || !result.body) {
        review.status = "error";
        review.error = (result.body && result.body.detail) || "暂时无法读取待核对片段，请稍后再试。";
      } else {
        review.status = result.body.status === "needs_review" && result.body.target ? "needs_review" : "none";
        review.target = result.body.target || null;
        review.transcriptSha256 = result.body.transcript_sha256 || "";
        review.videoAvailable = Boolean(result.body.video_available);
      }
      render();
    }).catch(function () {
      if (state.termReview !== review || state.campus.courseId !== courseId) return;
      review.status = "error";
      review.error = "暂时无法读取待核对片段，请稍后再试。";
      render();
    });
  }

  function submitTermReview() {
    var review = state.termReview;
    if (review.status !== "needs_review" || !review.confirmed || !review.target || !review.transcriptSha256) return;
    var lecture = (state.recordings.items || []).concat((state.campus.course && state.campus.course.lessons) || [])
      .find(function (item) { return item.id === review.recordingId; }) || {};
    var target = (lecture.transcript_review && lecture.transcript_review.target) || review.target || {};
    var candidateTerm = target.candidate_term || lecture.candidate_term || "RSA";
    review.status = "submitting";
    review.error = "";
    render();
    return requestJson(termReviewUrl(review.courseId, review.recordingId), {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ segment_index: review.target.segment_index,
        transcript_sha256: review.transcriptSha256, confirmed_spoken_term: candidateTerm, confirmed: true })
    }).then(function (result) {
      if (state.termReview !== review || state.campus.courseId !== review.courseId) return;
      if (!result.ok || !result.body || result.body.status !== "corrected") {
        review.status = "needs_review";
        review.error = (result.body && result.body.detail) || "修正没有保存，请重新核听后重试。";
        review.confirmed = false;
        render();
        return;
      }
      review.status = "corrected";
      review.confirmed = false;
      return loadCampusCourse(review.courseId);
    }).catch(function () {
      if (state.termReview !== review || state.campus.courseId !== review.courseId) return;
      review.status = "needs_review";
      review.confirmed = false;
      review.error = "修正没有保存，请稍后重试。";
      render();
    });
  }

  function formatAudioPosition(samples) {
    var seconds = Math.floor(Math.max(0, Number(samples) || 0) / 16000);
    var minutes = Math.floor(seconds / 60);
    return minutes + ":" + String(seconds % 60).padStart(2, "0");
  }

  function isNoteProgressUnit(unit) {
    return unit === "划分知识点" || unit === "整理知识点" || unit === "知识点分段" ||
      unit === "段" || unit === "章节" || unit === "笔记段" || unit === "整合笔记";
  }

  function taskUnitName(task) {
    var unit = task.progress_unit;
    if (unit === "bytes") return "未传输";
    if (unit === "segments") return "段录像";
    if (unit === "audio_extract") return "音频";
    if (unit === "audio_parts") return "段音频";
    if (unit === "划分知识点") return "个知识模块";
    if (unit === "整合笔记") return "步整合";
    if (isNoteProgressUnit(unit)) return "个知识点";
    if (unit === "courses") return "门课程";
    return "项";
  }

  function taskRemainingText(task, remaining) {
    if (task.progress_unit === "bytes") return formatTransfer(remaining);
    if (task.progress_unit === "audio_extract") return formatAudioPosition(remaining);
    return String(remaining);
  }

  function recordingTaskProgress(task) {
    var done = Math.max(0, Number(task.progress_done) || 0);
    var total = Math.max(0, Number(task.progress_total) || 0);
    var remaining = Math.max(0, Number(task.progress_remaining) || (total ? total - done : 0));
    var isNoteUnit = isNoteProgressUnit(task.progress_unit);
    var detail = task.progress_unit === "bytes"
      ? (total ? formatTransfer(done) + " / " + formatTransfer(total) : formatTransfer(task.bytes_done))
      : task.progress_unit === "segments" ? done + " / " + total + " 段录像"
      : task.progress_unit === "audio_extract" ? "已处理 " + formatAudioPosition(done) +
        (total ? " / " + formatAudioPosition(total) : "") + " 音频"
      : task.progress_unit === "audio_parts" ? done + " / " + total + " 段音频"
      : task.progress_unit === "整合笔记" ? "正在整合课堂笔记"
      : isNoteUnit ? "已完成 " + done + " / " + total + " 个知识点"
      : task.progress_unit === "courses" ? "已完成 " + done + " / " + total + " 门课程"
      : task.progress_unit === "items" ? "已完成 " + done + " / " + total + " 项"
      : task.progress_unit === "remux" ? "正在合成录像文件" : "请稍候";
    if (total && task.progress_unit !== "remux") {
      detail += " · 剩余 " + taskRemainingText(task, remaining) + " " + taskUnitName(task);
    }
    if (task.progress_unit === "audio_extract" && Number(task.bytes_done) > 0) {
      var bDone = Number(task.bytes_done) || 0;
      var bTotal = Number(task.bytes_total) || 0;
      var bRem = Math.max(0, bTotal - bDone);
      detail += " ｜ 已传输 " + formatTransfer(bDone) +
        (bTotal ? " / " + formatTransfer(bTotal) + " · 剩余 " + formatTransfer(bRem) : "");
    }
    if (task.speed_bps && (task.progress_unit === "bytes" || task.progress_unit === "segments" || task.progress_unit === "audio_extract")) {
      detail += " · " + formatTransfer(task.speed_bps) + "/秒";
    }
    // Keep the lecture bar determinate even while switching between stages.
    if (task.kind === "process" || task.kind === "refine") {
      var overall = task.state === "done" ? 100 :
        Math.max(0, Math.min(99, Math.round(Number(task.progress_percent) || 0)));
      var showDetail = task.progress_unit === "audio_extract" || task.progress_unit === "audio_parts";
      var summary = "总进度 " + overall + "%" + (showDetail ? " · " + detail : "");
      return '<div class="recording-progress"><progress class="recording-progress-bar" aria-label="总进度" ' +
        'value="' + overall + '" max="100"></progress><span>' + esc(summary) + '</span></div>';
    }
    var percent = total ? Math.min(100, Math.round(done / total * 100)) : 0;
    if (task.current_item) detail += " · " + task.current_item;
    return '<div class="recording-progress"><progress class="recording-progress-bar" aria-label="' + esc(campusReadError(task.stage)) + '进度" ' +
      (total ? 'value="' + esc(done) + '" max="' + esc(total) + '"' : '') + '></progress>' +
      '<span>' + esc(total ? percent + "% · " + detail : detail) + '</span></div>';
  }

  function slideVerifyPromptBanner() {
    var p = state.recordings && state.recordings.slideVerifyPrompt;
    if (!p || !p.token) return "";
    var rem = p.deadline_epoch
      ? Math.max(0, Math.ceil(p.deadline_epoch - Date.now() / 1000))
      : Math.max(0, Math.ceil(Number(p.remaining_seconds) || 0));
    var rec = p.recommended || null;
    var detail = '候选课件《' + esc(p.candidate_title || '未命名') + '》在课堂画面中仅命中 ' + esc(p.candidate_hits || 0) + ' 帧（未达视觉校验阈值）。';
    if (rec && rec.title) {
      detail += ' 本地 0 Token 扫描发现同课程《' + esc(rec.title) + '》命中 ' + esc(rec.matched_frames || 0) + ' 帧（' + esc(rec.matched_page_count || 0) + ' 页）。';
    }
    var actions = '';
    if (rec && rec.title) {
      actions += button('改用推荐课件（' + rec.title.slice(0, 22) + '）', 'slide-verify-decision', {
        small: true, primary: true,
        attrs: { 'data-token': p.token, 'data-decision': 'use_recommended' }
      });
    }
    actions += button('强制使用原课件（讲义）', 'slide-verify-decision', {
      small: true, quiet: true,
      attrs: { 'data-token': p.token, 'data-decision': 'force_original' }
    });
    actions += button('立即跳过并继续', 'slide-verify-decision', {
      small: true, quiet: true,
      attrs: { 'data-token': p.token, 'data-decision': 'skip' }
    });
    return '<div class="slide-verify-prompt-card" role="alertdialog" aria-live="assertive" data-slide-verify-prompt="' + esc(p.token) + '">' +
      '<div class="slide-verify-prompt-head">' +
      '<strong>⚠ 课件视觉校验疑似错配</strong>' +
      '<span class="slide-verify-countdown-pill">剩余 <b data-slide-verify-countdown>' + esc(rem) + '</b> 秒后自动跳过</span>' +
      '</div>' +
      '<p class="slide-verify-prompt-desc">' + detail + '</p>' +
      '<div class="slide-verify-prompt-actions">' + actions + '</div>' +
      '</div>';
  }

  function recordingTaskStatus() {
    var promptHtml = slideVerifyPromptBanner();
    var task = state.recordings.task;
    if (!task || task.state === "idle") return promptHtml;
    if (task.kind === 'sync' && task.state === 'done' && !task.error && !(task.warnings || []).length) return promptHtml;
    var activeCourseId = state.campus.courseId;
    if (state.recordings.taskCourseId && state.recordings.taskCourseId !== activeCourseId && task.kind === "process") return promptHtml;
    if (state.recordings.taskCourseId && state.recordings.taskCourseId !== activeCourseId &&
        task.kind === "sync" && state.view === "campus-course") return promptHtml;
    var activeStage = task.progress_unit === "audio_extract" ? "提取音轨" :
      task.progress_unit === "audio_parts" ? "音频流式转写" : (task.stage || "转写并生成笔记");
    var stepPrefix = task.stage_total
      ? "第 " + Math.max(1, Number(task.stage_index) || 1) + "/" + task.stage_total + " 步 · " : "";
    var message = task.state === "running" ? stepPrefix + "正在" + activeStage.replace(/^正在/, "").replace(/…+$/, "") + "…" :
      task.state === "done" || task.state === "partial" || task.state === "cancelled" ? task.stage : task.error || "处理未完成，请稍后重试。";
    if ((task.kind === "sync" || task.kind === "summary") && task.state === "done" && Number(task.summary_created) === 0 && Number(task.summary_existing) > 0)
      message = (task.kind === "sync" ? "课程目录更新完成；" : "") + "复用已有课程总结 " + task.summary_existing + " 页，本轮未生成新总结。";
    message = campusReadError(message);
    var progress = task.state === "running" ? recordingTaskProgress(task) : "";
    var warnings = (task.warnings || []).length
      ? '<small class="recording-warning">' + esc((task.warnings || []).slice(0, 2).map(campusReadError).join("；")) +
        ((task.warnings || []).length > 2 ? "…" : "") + '</small>' : "";
    var failure = task.state === "failed" && task.failure_id
      ? '<small class="recording-failure-id">故障编号：' + esc(task.failure_id) + '</small>'
      : "";
    var isModelFail = task.state === "failed" && /未配置|模型配置|API Key|api_key|openai_api_key|dashscope_api_key|faster-whisper|401|402/i.test(task.error || "");
    return promptHtml + '<div class="recording-task" role="status" aria-live="polite"><div class="recording-task-text">' + esc(message) +
      (isModelFail ? button("前往模型配置", "open-models", { small: true, primary: true }) : "") +
      (task.state === "running" && task.kind === "sync" ? button("取消目录更新", "recording-cancel-sync", { small: true, quiet: true }) : "") +
      (task.state === "done" && /^\/api\//.test(task.result_url || '') ? (task.kind === "download"
        ? '<a class="btn btn-small btn-quiet" href="' + esc(task.result_url) + '" download>保存录像到电脑</a>'
        : button(task.kind === "summary" ? "打开课程总结" : task.kind === "sync" ? "查看更新结果" : "查看笔记", "recording-open-result", { small: true, quiet: true, attrs: { "data-url": task.result_url } })) : "") +
      warnings + failure +
      '</div>' + progress + '</div>';
  }

  function backgroundSyncStatus() {
    var task = state.recordings.background;
    if (!task || task.state === "idle") return "";
    if (task.state === 'done' && !task.error && !(task.warnings || []).length &&
        !(task.course_results || []).some(function (row) { return row.error || (row.state && row.state !== 'done'); })) return '';
    var labels = { pending: "等待更新", running: "正在更新", done: "完成", confirmed: "已核对", not_read: "尚未读取", unconfirmed: "尚未核对", failed: "失败", partial: "部分完成", cancelled: "已取消", interrupted: "中断待恢复", unknown: "状态未确认" };
    var list = task.course_results || [];
    var doneCount = list.filter(function (r) { return r.state === "done"; }).length;
    var failedCount = list.filter(function (r) { return r.state && r.state !== "done" && r.state !== "pending" && r.state !== "running"; }).length;
    var rows = list.slice().sort(function (a, b) {
      return Number(a.state === "done") - Number(b.state === "done");
    }).map(function (row) {
      var course = state.campus.courses.find(function (item) { return item.id === row.course_id; });
      var rowDelta = formatDeltaSummary(row.delta);
      return '<li data-sync-course="' + esc(row.course_id) + '" data-sync-state="' + esc(row.state) + '"><strong>' + esc(row.title || course && course.title || row.course_id) + '</strong> · <span class="sync-state-tag">' + esc(labels[row.state] || "状态未确认") + '</span> ' +
        '<small> · 教学网：' + esc(labels[row.metadata_state] || "状态未确认") + '</small>' +
        (rowDelta ? '<small class="sync-delta-tag"> · ' + esc(rowDelta) + '</small>' : row.unchanged ? '<small> · 已是最新</small>' : '') +
        (row.summary_created ? '<small>本轮新建总结 ' + esc(row.summary_created) + ' 页</small>' : '') +
        (row.summary_existing ? '<small>复用已有总结 ' + esc(row.summary_existing) + ' 页</small>' : '') +
        (row.error ? '<p role="alert">' + esc(campusReadError(row.error)) + '</p>' : '') +
        (row.failure_id ? '<small class="recording-failure-id">故障编号：' + esc(row.failure_id) + '</small>' : '') + '</li>';
    }).join('');
    return '<section class="panel background-sync-banner" data-background-sync data-background-state="' + esc(task.state) + '" role="status" aria-live="polite">' +
      '<div class="background-sync-bar"><div class="background-sync-main"><span class="background-sync-badge">' +
      (task.state === "done" ? "✓ 已更新" : task.state === "running" ? "正在更新" : "后台更新") + '</span>' +
      '<p class="background-sync-stage" data-background-stage>' + esc(campusReadError(task.stage || labels[task.state])) + '</p>' +
      (list.length > 0 && task.state !== "running" ? '<span class="background-sync-counts">已完成 ' + doneCount + ' / ' + list.length + ' 门' + (failedCount ? ' · ' + failedCount + ' 门未完成' : '') + '</span>' : '') +
      '</div><div class="background-sync-actions">' +
      (task.state === "running" ? button("取消后台更新", "recording-cancel-background", { small: true, quiet: true, disabled: state.recordings.backgroundPending }) : '') +
      (['failed', 'partial', 'cancelled', 'interrupted'].indexOf(task.state) >= 0 ? button("恢复未完成课程", "recording-resume-background", { small: true, disabled: state.recordings.backgroundPending }) : '') +
      '</div></div>' + (task.state === "running" ? recordingTaskProgress(task) : '') +
      (task.error ? '<p role="alert" class="background-sync-error">' + esc(campusReadError(task.error)) + '</p>' : '') +
      (list.length ? '<details class="background-sync-details" data-sync-details data-persistent-disclosure="background-sync-details"><summary>' +
        (failedCount ? '查看未完成与各课明细 (' + failedCount + ' 门待处理 / 共 ' + list.length + ' 门)' : '查看各课更新明细 (' + list.length + ' 门)') +
        '</summary><ul class="background-sync-list">' + rows + '</ul></details>' : '') + '</section>';
  }

  function updateBackgroundSync(resume) {
    if (state.recordings.backgroundPending) return Promise.resolve();
    var epoch = accountQuotaEpoch;
    state.recordings.backgroundPending = true;
    render();
    return requestJson(resume ? "/api/recordings/sync" : "/api/recordings/cancel-sync", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(resume ? { scope: "background", resume: true } : { scope: "background" })
    }).then(function (result) {
      if (epoch !== accountQuotaEpoch) return;
      if (!result.ok || !result.body || result.body.scope !== "background") return recordingError(campusReadError(result.body && result.body.detail));
      state.recordings.background = result.body;
    }).catch(function () {
      if (epoch === accountQuotaEpoch) recordingError("后台更新结果未确认；已有内容保留，请读取任务状态后再恢复。");
    }).finally(function () {
      if (epoch !== accountQuotaEpoch) return;
      state.recordings.backgroundPending = false;
      render();
    });
  }

  function captureCredentialFields(ids) {
    var draft = { fields: {}, focus: null };
    ids.forEach(function (id) {
      var field = document.getElementById(id);
      if (!field) return;
      draft.fields[id] = field.value;
      if (document.activeElement === field) draft.focus = { id: id, start: field.selectionStart, end: field.selectionEnd };
    });
    return draft;
  }

  function restoreCredentialFields(draft) {
    if (!draft) return;
    Object.keys(draft.fields).forEach(function (id) {
      var field = document.getElementById(id);
      if (field) field.value = draft.fields[id];
    });
    if (draft.focus) {
      var field = document.getElementById(draft.focus.id);
      if (field) {
        field.focus({ preventScroll: true });
        if (draft.focus.start !== null) field.setSelectionRange(draft.focus.start, draft.focus.end);
      }
    }
  }
