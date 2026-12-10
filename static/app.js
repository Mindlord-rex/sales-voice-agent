// Real-time Outbound LAP Voice Agent Client:
// WebSocket streaming + pipelined sentence TTS queue + 650ms fast endpointing + WAV recording.

const state = {
  callId: null,
  ws: null,
  active: false,
  isThinking: false,
  isAgentSpeaking: false,
  micEnabled: false,
  pttActive: false,
  profiles: [],
  timerInterval: null,
  callStartedAt: null,
  turnSentAt: 0,
  firstAudioMeasured: false,

  // Web Audio & Recording
  audioCtx: null,
  micStream: null,
  micSource: null,
  recordGain: null,
  recorderNode: null,
  recordedChunks: [],
  sampleRate: 48000,
  currentAgentSource: null,
  audioQueue: [],
  audioPlaying: false,
  turnStreamDone: true,

  // Browser Web Speech + Fast Endpointing
  recognition: null,
  interimBuffer: "",
  interimTimer: null,
  lastCommittedText: "",
  lastCommittedAt: 0,
  lastMicRms: 0,

  // Local faster-whisper VAD buffer
  whisperSpeechChunks: [],
  whisperSpeaking: false,
  whisperSilenceMs: 0,
  bargeInFrames: 0,
};

const el = (id) => document.getElementById(id);

function setVoiceHUD(mode, label) {
  const orb = el("voiceOrb");
  orb.className = "orb";
  if (mode === "listening") orb.classList.add("orb-listening");
  else if (mode === "speaking") orb.classList.add("orb-speaking");
  else if (mode === "thinking") orb.classList.add("orb-thinking");
  el("voiceStateText").textContent = label;
}

function setStatusBadge(disposition) {
  const badge = el("callStatusBadge");
  badge.textContent = disposition;
  badge.className = "badge";
  const map = {
    IDLE: "badge-idle",
    IN_PROGRESS: "badge-progress",
    QUALIFIED: "badge-qualified",
    DISQUALIFIED: "badge-disqualified",
    LOAN_TRANSFER: "badge-transfer",
    CALLBACK_SCHEDULED: "badge-callback",
    WRONG_PERSON: "badge-callback",
    OPTED_OUT: "badge-disqualified",
  };
  badge.classList.add(map[disposition] || "badge-idle");
}

function getHeaders() {
  const headers = { "Content-Type": "application/json" };
  const key = el("apiKeyInput").value.trim();
  if (key) headers["X-Gemini-API-Key"] = key;
  return headers;
}

async function loadDefaults() {
  const res = await fetch("/api/config/defaults");
  const data = await res.json();
  el("envKeyHint").textContent = data.has_env_api_key
    ? "(using .env key if blank)"
    : "(not set in .env — enter key here)";
  el("modelName").value = data.default_model || "gemini-3.1-flash-lite";

  state.profiles = data.sample_profiles || [];
  const select = el("profileSelect");
  select.innerHTML = "";
  state.profiles.forEach((p, idx) => {
    const opt = document.createElement("option");
    opt.value = String(idx);
    opt.textContent = `${p.customer_name} (${p.language_to_speak}, agent: ${p.agent_name})`;
    select.appendChild(opt);
  });
  const customOpt = document.createElement("option");
  customOpt.value = "custom";
  customOpt.textContent = "Custom configuration...";
  select.appendChild(customOpt);

  if (state.profiles.length > 0) applyProfile(0);
  await refreshSavedCalls();
}

function applyProfile(index) {
  const p = state.profiles[index];
  if (!p) return;
  el("customerName").value = p.customer_name;
  el("agentName").value = p.agent_name;
  el("agentGender").value = p.agent_gender;
  el("languageToSpeak").value = p.language_to_speak;
  el("ragContext").value = p.customer_note || "";
}

async function initAudioPipeline() {
  if (state.audioCtx) return;
  state.micStream = await navigator.mediaDevices.getUserMedia({
    audio: {
      echoCancellation: true,
      noiseSuppression: true,
      autoGainControl: true,
    },
  });

  state.audioCtx = new (window.AudioContext || window.webkitAudioContext)();
  state.sampleRate = state.audioCtx.sampleRate;
  state.micSource = state.audioCtx.createMediaStreamSource(state.micStream);
  state.recordGain = state.audioCtx.createGain();
  state.recordGain.gain.value = 1.0;

  state.recorderNode = state.audioCtx.createScriptProcessor(4096, 1, 1);
  state.micSource.connect(state.recordGain);
  state.recordGain.connect(state.recorderNode);

  const muteOut = state.audioCtx.createGain();
  muteOut.gain.value = 0.0;
  state.recorderNode.connect(muteOut);
  muteOut.connect(state.audioCtx.destination);

  const micTap = state.audioCtx.createScriptProcessor(2048, 1, 1);
  state.micSource.connect(micTap);
  micTap.connect(muteOut);

  state.recorderNode.onaudioprocess = (ev) => {
    if (!state.active) return;
    const ch = ev.inputBuffer.getChannelData(0);
    state.recordedChunks.push(new Float32Array(ch));
  };

  micTap.onaudioprocess = (ev) => {
    if (!state.active) return;
    const ch = ev.inputBuffer.getChannelData(0);
    let sum = 0;
    for (let i = 0; i < ch.length; i++) sum += ch[i] * ch[i];
    const rms = Math.sqrt(sum / ch.length);
    state.lastMicRms = rms;
    const pct = Math.min(100, Math.round(rms * 450));
    el("micMeterBar").style.width = `${pct}%`;

    if (state.isAgentSpeaking && (state.micEnabled || state.pttActive)) {
      if (rms > 0.045) {
        state.bargeInFrames += 1;
        if (state.bargeInFrames >= 3) {
          stopAgentSpeech();
          state.bargeInFrames = 0;
        }
      } else {
        state.bargeInFrames = 0;
      }
    }

    if (el("sttMode").value === "whisper" && !state.isThinking) {
      if (state.pttActive) {
        state.whisperSpeechChunks.push(new Float32Array(ch));
      } else if (state.micEnabled && !state.isAgentSpeaking) {
        if (rms > 0.025) {
          state.whisperSpeaking = true;
          state.whisperSilenceMs = 0;
          state.whisperSpeechChunks.push(new Float32Array(ch));
        } else if (state.whisperSpeaking) {
          state.whisperSpeechChunks.push(new Float32Array(ch));
          state.whisperSilenceMs += (ch.length / state.sampleRate) * 1000;
          const cutoff = Number(el("endpointMs").value) || 650;
          if (state.whisperSilenceMs >= cutoff) {
            state.whisperSpeaking = false;
            state.whisperSilenceMs = 0;
            flushWhisperBuffer();
          }
        }
      }
    }
  };
}

function encodeWavFromFloat32(chunks, sourceSampleRate, targetSampleRate = sourceSampleRate) {
  const totalLen = chunks.reduce((acc, c) => acc + c.length, 0);
  const merged = new Float32Array(totalLen);
  let offset = 0;
  for (const c of chunks) {
    merged.set(c, offset);
    offset += c.length;
  }

  let samples = merged;
  let outRate = sourceSampleRate;
  if (targetSampleRate !== sourceSampleRate) {
    const ratio = sourceSampleRate / targetSampleRate;
    const newLen = Math.floor(merged.length / ratio);
    samples = new Float32Array(newLen);
    for (let i = 0; i < newLen; i++) {
      samples[i] = merged[Math.floor(i * ratio)];
    }
    outRate = targetSampleRate;
  }

  const buffer = new ArrayBuffer(44 + samples.length * 2);
  const view = new DataView(buffer);
  const writeStr = (pos, str) => {
    for (let i = 0; i < str.length; i++) view.setUint8(pos + i, str.charCodeAt(i));
  };
  writeStr(0, "RIFF");
  view.setUint32(4, 36 + samples.length * 2, true);
  writeStr(8, "WAVE");
  writeStr(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, outRate, true);
  view.setUint32(28, outRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeStr(36, "data");
  view.setUint32(40, samples.length * 2, true);

  let idx = 44;
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(idx, s < 0 ? s * 0x8000 : s * 0x7fff, true);
    idx += 2;
  }
  return new Blob([view], { type: "audio/wav" });
}

async function flushWhisperBuffer() {
  if (state.whisperSpeechChunks.length === 0) return;
  const chunks = state.whisperSpeechChunks.splice(0, state.whisperSpeechChunks.length);
  const wavBlob = encodeWavFromFloat32(chunks, state.sampleRate, 16000);
  if (wavBlob.size < 3500) return;

  setVoiceHUD("thinking", "Transcribing with faster-whisper...");
  const form = new FormData();
  form.append("audio", wavBlob, "turn.wav");
  form.append("language_hint", el("languageToSpeak").value);

  try {
    const res = await fetch("/api/stt/transcribe", { method: "POST", body: form });
    const data = await res.json();
    const text = (data.text || "").trim();
    if (!text) {
      setVoiceHUD(state.micEnabled ? "listening" : "idle", state.micEnabled ? "Listening..." : "Ready");
      return;
    }
    handleRecognizedText(text);
  } catch (err) {
    console.error("Whisper STT failed:", err);
    setVoiceHUD("idle", "STT error — try typing or Web Speech");
  }
}

function setupWebSpeech() {
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRecognition) return null;
  const rec = new SpeechRecognition();
  rec.continuous = true;
  rec.interimResults = true;
  const lang = el("languageToSpeak").value;
  rec.lang = lang === "Hindi" ? "hi-IN" : "en-IN";

  const commitSpeech = (text) => {
    clearTimeout(state.interimTimer);
    state.interimTimer = null;
    state.interimBuffer = "";
    const cleaned = text.trim();
    if (!cleaned) return;
    // Deduplicate fast-committed interim vs late browser isFinal
    const now = Date.now();
    if (cleaned === state.lastCommittedText && now - state.lastCommittedAt < 3000) {
      return;
    }
    state.lastCommittedText = cleaned;
    state.lastCommittedAt = now;
    handleRecognizedText(cleaned);
  };

  rec.onresult = (event) => {
    let finalTxt = "";
    let interimTxt = "";
    for (let i = event.resultIndex; i < event.results.length; i++) {
      const t = event.results[i][0].transcript;
      if (event.results[i].isFinal) finalTxt += t + " ";
      else interimTxt += t;
    }

    if (interimTxt.trim()) {
      el("utteranceInput").value = interimTxt.trim();
      state.interimBuffer = interimTxt.trim();
      if (state.isAgentSpeaking) stopAgentSpeech();

      clearTimeout(state.interimTimer);
      const delay = Math.max(300, Number(el("endpointMs").value) || 650);
      state.interimTimer = setTimeout(() => {
        if (state.interimBuffer && !state.isThinking) {
          commitSpeech(state.interimBuffer);
        }
      }, delay);
    }

    if (finalTxt.trim()) {
      commitSpeech(finalTxt.trim());
    }
  };

  rec.onerror = (ev) => {
    if (ev.error !== "no-speech" && ev.error !== "aborted") {
      console.warn("Web Speech error:", ev.error);
    }
  };

  rec.onend = () => {
    if (state.active && state.micEnabled && el("sttMode").value === "webspeech") {
      try { rec.start(); } catch (_) {}
    }
  };
  return rec;
}

function handleRecognizedText(text) {
  if (!state.active || state.isThinking) return;
  if (el("editBeforeSend").checked) {
    el("utteranceInput").value = text;
    el("utteranceInput").focus();
    setVoiceHUD("idle", "Edit transcript below and click Send");
    return;
  }
  el("utteranceInput").value = "";
  sendCustomerTurn(text, text);
}

function stopAgentSpeech() {
  state.audioQueue = [];
  state.audioPlaying = false;
  if (state.currentAgentSource) {
    try { state.currentAgentSource.stop(); } catch (_) {}
    state.currentAgentSource = null;
  }
  if (window.speechSynthesis) window.speechSynthesis.cancel();
  state.isAgentSpeaking = false;
  el("interruptBtn").disabled = true;
}

function enqueueAudioItem(item) {
  if (!state.firstAudioMeasured && state.turnSentAt > 0) {
    const ms = Math.round(performance.now() - state.turnSentAt);
    el("latencyBadge").textContent = `First audio: ${ms} ms`;
    state.firstAudioMeasured = true;
  }
  state.audioQueue.push(item);
  if (!state.audioPlaying) {
    drainAudioQueue();
  }
}

async function drainAudioQueue() {
  if (state.audioPlaying) return;
  state.audioPlaying = true;
  state.isAgentSpeaking = true;
  el("interruptBtn").disabled = false;
  setVoiceHUD("speaking", "Agent speaking...");

  while (state.audioQueue.length > 0 && state.active) {
    const item = state.audioQueue.shift();
    if (item.kind === "mp3" && item.audioB64 && state.audioCtx) {
      try {
        const bin = atob(item.audioB64);
        const bytes = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
        const audioBuffer = await state.audioCtx.decodeAudioData(bytes.buffer.slice(0));
        await new Promise((resolve) => {
          const src = state.audioCtx.createBufferSource();
          src.buffer = audioBuffer;
          src.connect(state.audioCtx.destination);
          if (state.recordGain) src.connect(state.recordGain);
          state.currentAgentSource = src;
          src.onended = () => {
            if (state.currentAgentSource === src) state.currentAgentSource = null;
            resolve();
          };
          src.start();
        });
      } catch (err) {
        console.warn("Audio chunk decode failed, skipping:", err);
      }
    } else if (item.text && window.speechSynthesis) {
      await new Promise((resolve) => {
        const utt = new SpeechSynthesisUtterance(item.text);
        utt.lang = item.language === "Hindi" ? "hi-IN" : "en-IN";
        utt.rate = 1.06;
        utt.onend = resolve;
        utt.onerror = resolve;
        window.speechSynthesis.speak(utt);
      });
    }
  }

  state.audioPlaying = false;
  state.isAgentSpeaking = false;
  el("interruptBtn").disabled = true;
  if (state.active && !state.isThinking) {
    setVoiceHUD(state.micEnabled ? "listening" : "idle", state.micEnabled ? "Listening..." : "Your turn — speak or type");
  }
}

function appendStreamingPreviewBubble(text) {
  let preview = document.getElementById("streamingPreviewBubble");
  const box = el("transcriptContainer");
  if (!preview) {
    if (box.querySelector(".empty-state")) box.innerHTML = "";
    preview = document.createElement("div");
    preview.id = "streamingPreviewBubble";
    preview.className = "bubble bubble-agent";
    preview.innerHTML = `<div class="bubble-meta">Agent • Streaming...</div><div class="preview-body"></div>`;
    box.appendChild(preview);
  }
  const body = preview.querySelector(".preview-body");
  body.textContent = (body.textContent ? body.textContent + " " : "") + text;
  box.scrollTop = box.scrollHeight;
}

function renderTurns(turns) {
  const box = el("transcriptContainer");
  box.innerHTML = "";
  turns.forEach((t) => {
    const div = document.createElement("div");
    div.className = `bubble ${t.speaker === "agent" ? "bubble-agent" : "bubble-customer"}`;
    const meta = document.createElement("div");
    meta.className = "bubble-meta";
    meta.textContent = `${t.speaker === "agent" ? "Agent" : "Customer"} • Turn ${t.turn_index}${t.language ? ` • ${t.language}` : ""}`;
    div.appendChild(meta);

    const body = document.createElement("div");
    body.textContent = t.text;
    div.appendChild(body);

    if (t.state_diff && Object.keys(t.state_diff).length > 0) {
      const diff = document.createElement("div");
      diff.className = "bubble-diff";
      diff.textContent = "State update: " + JSON.stringify(t.state_diff);
      div.appendChild(diff);
    }
    box.appendChild(div);
  });
  box.scrollTop = box.scrollHeight;
}

function renderEligibility(callState) {
  setStatusBadge(callState.disposition);
  el("dispositionValue").textContent = callState.disposition;

  const reasonEl = el("disqualificationReason");
  if (callState.disqualification_reason) {
    reasonEl.textContent = callState.disqualification_reason;
    reasonEl.classList.remove("hidden");
  } else {
    reasonEl.classList.add("hidden");
  }

  const e = callState.eligibility;
  const rows = [
    ["1. Property Type", e.property_type, e.property_type === "agricultural" ? "val-bad" : e.property_type ? "val-ok" : "val-missing"],
    ["2. Ownership", e.ownership_status, e.ownership_status ? "val-ok" : "val-missing"],
    ["3. Original Docs", e.original_documents_available === null ? null : (e.original_documents_available ? "Available" : "Unavailable"), e.original_documents_available === false ? "val-bad" : e.original_documents_available ? "val-ok" : "val-missing"],
    ["4. Loan Amount", e.requested_loan_amount_lakhs !== null ? `₹${e.requested_loan_amount_lakhs} L` : null, e.requested_loan_amount_lakhs > 75 ? "val-warn" : e.requested_loan_amount_lakhs ? "val-ok" : "val-missing"],
    ["5. Occupation / Mode", e.occupation || e.income_mode ? `${e.occupation || "?"} / ${e.income_mode || "?"}` : null, e.income_mode === "cash" ? "val-bad" : (e.occupation && e.income_mode === "bank") ? "val-ok" : "val-warn"],
    ["6. Market Value", e.property_market_value_lakhs !== null ? `₹${e.property_market_value_lakhs} L` : null, e.property_market_value_lakhs ? "val-ok" : "val-missing"],
    ["7. Tenure", e.tenure_years !== null ? `${e.tenure_years} yrs` : null, (e.tenure_years !== null && (e.tenure_years < 3 || e.tenure_years > 15)) ? "val-bad" : e.tenure_years ? "val-ok" : "val-missing"],
  ];

  const list = el("eligibilityList");
  list.innerHTML = "";
  rows.forEach(([label, val, cls]) => {
    const item = document.createElement("div");
    item.className = "elig-item";
    item.innerHTML = `<span>${label}</span><span class="elig-val ${cls}">${val ?? "Pending"}</span>`;
    list.appendChild(item);
  });
}

function connectWebSocket(callId) {
  return new Promise((resolve, reject) => {
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${window.location.host}/ws/calls/${callId}`);
    ws.onopen = () => resolve(ws);
    ws.onerror = (err) => reject(err);
    ws.onmessage = (event) => {
      const msg = JSON.parse(event.data);
      if (msg.type === "audio_chunk") {
        appendStreamingPreviewBubble(msg.text);
        enqueueAudioItem({ kind: "mp3", audioB64: msg.audio_b64, text: msg.text, language: msg.language });
      } else if (msg.type === "speech_chunk") {
        appendStreamingPreviewBubble(msg.text);
        enqueueAudioItem({ kind: "browser", text: msg.text, language: msg.language });
      } else if (msg.type === "turn_complete") {
        state.isThinking = false;
        state.turnStreamDone = true;
        el("sendTurnBtn").disabled = !state.active;
        renderTurns(msg.turns);
        renderEligibility(msg.state);
        el("variablesDump").textContent = JSON.stringify(msg.variables, null, 2);

        if (!state.micEnabled && el("sttMode").value === "webspeech") {
          enableMic(true);
        }
        if (msg.state.should_end_call || msg.state.disposition !== "IN_PROGRESS") {
          setTimeout(() => endAndSaveCall(true), 400);
        }
      } else if (msg.type === "error") {
        state.isThinking = false;
        state.turnStreamDone = true;
        el("sendTurnBtn").disabled = !state.active;
        setVoiceHUD("idle", "Error — check API key or model");
        alert(msg.detail || "Call turn failed");
      }
    };
  });
}

async function startCall() {
  try {
    await initAudioPipeline();
    if (state.audioCtx.state === "suspended") await state.audioCtx.resume();
  } catch (err) {
    alert("Microphone permission is needed for voice recording & speaking: " + err.message);
    return;
  }

  state.recordedChunks = [];
  state.whisperSpeechChunks = [];
  setVoiceHUD("thinking", "Connecting outbound call...");

  const payload = {
    config: {
      company_name: el("companyName").value.trim() || "Aangan Capital",
      customer_name: el("customerName").value.trim() || "Rahul Sharma",
      agent_name: el("agentName").value.trim() || "Ananya",
      agent_gender: el("agentGender").value,
      language_to_speak: el("languageToSpeak").value,
      additional_context_from_rag: el("ragContext").value.trim(),
    },
    model_name: el("modelName").value.trim() || null,
  };

  const res = await fetch("/api/calls/create", {
    method: "POST",
    headers: getHeaders(),
    body: JSON.stringify(payload),
  });
  const data = await res.json();
  if (!res.ok) {
    setVoiceHUD("idle", "Failed to start call");
    alert(data.detail || "Failed to start call");
    return;
  }

  state.callId = data.call_id;
  state.ws = await connectWebSocket(state.callId);
  state.active = true;
  state.callStartedAt = Date.now();
  clearInterval(state.timerInterval);
  state.timerInterval = setInterval(() => {
    const s = Math.floor((Date.now() - state.callStartedAt) / 1000);
    el("callTimer").textContent = `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
  }, 1000);

  el("startCallBtn").disabled = true;
  el("endCallBtn").disabled = false;
  el("toggleMicBtn").disabled = false;
  el("pttBtn").disabled = false;
  el("silenceBtn").disabled = false;
  el("utteranceInput").disabled = false;
  el("sendTurnBtn").disabled = false;
  renderEligibility(data.state);

  // Stream opening greeting immediately over WebSocket
  state.isThinking = true;
  state.turnStreamDone = false;
  state.turnSentAt = performance.now();
  state.firstAudioMeasured = false;
  state.ws.send(
    JSON.stringify({
      type: "turn",
      customer_utterance: "[CALL_CONNECTED_GREET_CUSTOMER]",
      record_customer_turn: false,
      api_key: el("apiKeyInput").value.trim() || null,
      model_name: el("modelName").value.trim() || null,
      tts_mode: el("ttsMode").value,
    })
  );
}

function sendCustomerTurn(utterance, rawStt = null) {
  if (!state.active || !state.ws || state.isThinking) return;
  stopAgentSpeech();
  state.isThinking = true;
  state.turnStreamDone = false;
  state.turnSentAt = performance.now();
  state.firstAudioMeasured = false;
  el("sendTurnBtn").disabled = true;
  setVoiceHUD("thinking", "Responding...");

  // Optimistically render customer bubble right away for snappy UX
  const box = el("transcriptContainer");
  const div = document.createElement("div");
  div.className = "bubble bubble-customer";
  div.innerHTML = `<div class="bubble-meta">Customer • Live</div><div></div>`;
  div.querySelector("div:last-child").textContent = utterance;
  box.appendChild(div);
  box.scrollTop = box.scrollHeight;

  state.ws.send(
    JSON.stringify({
      type: "turn",
      customer_utterance: utterance,
      raw_stt_text: rawStt,
      record_customer_turn: true,
      api_key: el("apiKeyInput").value.trim() || null,
      model_name: el("modelName").value.trim() || null,
      tts_mode: el("ttsMode").value,
    })
  );
}

function enableMic(on) {
  state.micEnabled = on;
  const btn = el("toggleMicBtn");
  btn.textContent = on ? "Mic: Listening" : "Mic: Off";
  btn.classList.toggle("active", on);

  if (el("sttMode").value === "webspeech") {
    if (on) {
      if (!state.recognition) state.recognition = setupWebSpeech();
      if (state.recognition) {
        try { state.recognition.start(); } catch (_) {}
      }
    } else if (state.recognition) {
      try { state.recognition.stop(); } catch (_) {}
    }
  }
  if (!state.isAgentSpeaking && !state.isThinking) {
    setVoiceHUD(on ? "listening" : "idle", on ? "Listening..." : "Mic muted (type or hold PTT)");
  }
}

async function endAndSaveCall(waitForAudio = false) {
  if (!state.active) return;
  if (waitForAudio && (state.isAgentSpeaking || state.audioQueue.length > 0)) {
    await new Promise((resolve) => {
      const check = setInterval(() => {
        if (!state.isAgentSpeaking && state.audioQueue.length === 0) {
          clearInterval(check);
          resolve();
        }
      }, 150);
      setTimeout(() => { clearInterval(check); resolve(); }, 8000);
    });
  }

  state.active = false;
  enableMic(false);
  stopAgentSpeech();
  clearInterval(state.timerInterval);
  if (state.ws) {
    try { state.ws.close(); } catch (_) {}
    state.ws = null;
  }

  el("startCallBtn").disabled = false;
  el("endCallBtn").disabled = true;
  el("toggleMicBtn").disabled = true;
  el("pttBtn").disabled = true;
  el("silenceBtn").disabled = true;
  el("utteranceInput").disabled = true;
  el("sendTurnBtn").disabled = true;

  if (state.callId && state.recordedChunks.length > 0) {
    setVoiceHUD("thinking", "Saving WAV call recording...");
    const wavBlob = encodeWavFromFloat32(state.recordedChunks, state.sampleRate, 16000);
    const form = new FormData();
    form.append("recording", wavBlob, `${state.callId}.wav`);
    await fetch(`/api/calls/${state.callId}/recording`, { method: "POST", body: form });

    el("recordingPlayerDrawer").open = true;
    el("latestExports").innerHTML = `
      <audio controls src="/api/calls/${state.callId}/recording"></audio>
      <div class="saved-call-links">
        <a href="/api/calls/${state.callId}/recording" download>Download WAV</a>
        <a href="/api/calls/${state.callId}/transcript" download>Download Transcript (.md)</a>
      </div>
    `;
  }

  setVoiceHUD("idle", "Call saved");
  await refreshSavedCalls();
}

async function refreshSavedCalls() {
  const res = await fetch("/api/calls");
  const data = await res.json();
  const container = el("savedCallsList");
  if (!data.calls || data.calls.length === 0) {
    container.innerHTML = '<p class="muted">No saved calls yet.</p>';
    return;
  }
  container.innerHTML = "";
  data.calls.slice(0, 12).forEach((c) => {
    const card = document.createElement("div");
    card.className = "saved-call-card";
    card.innerHTML = `
      <div><strong>${c.customer_name || "Customer"}</strong> — <code>${c.disposition}</code></div>
      <div class="muted">${c.call_id} (${c.language || ""})</div>
      <div class="saved-call-links">
        ${c.has_recording ? `<a href="/api/calls/${c.call_id}/recording" target="_blank">Audio (.wav)</a>` : ""}
        <a href="/api/calls/${c.call_id}/transcript" target="_blank">Transcript (.md)</a>
      </div>
    `;
    container.appendChild(card);
  });
}

el("profileSelect").addEventListener("change", (e) => {
  if (e.target.value !== "custom") applyProfile(Number(e.target.value));
});
el("startCallBtn").addEventListener("click", startCall);
el("endCallBtn").addEventListener("click", () => endAndSaveCall(false));
el("toggleMicBtn").addEventListener("click", () => enableMic(!state.micEnabled));
el("interruptBtn").addEventListener("click", () => {
  stopAgentSpeech();
  setVoiceHUD(state.micEnabled ? "listening" : "idle", "Interrupted — listening");
});
el("silenceBtn").addEventListener("click", () => sendCustomerTurn("[SILENCE]"));

el("pttBtn").addEventListener("mousedown", () => {
  if (!state.active) return;
  stopAgentSpeech();
  state.pttActive = true;
  state.whisperSpeechChunks = [];
  if (el("sttMode").value === "webspeech" && !state.micEnabled) enableMic(true);
  setVoiceHUD("listening", "PTT active — speak now...");
});
el("pttBtn").addEventListener("mouseup", () => {
  if (!state.pttActive) return;
  state.pttActive = false;
  if (el("sttMode").value === "whisper") flushWhisperBuffer();
});

el("textTurnForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const txt = el("utteranceInput").value.trim();
  if (!txt) return;
  el("utteranceInput").value = "";
  sendCustomerTurn(txt);
});

loadDefaults();
