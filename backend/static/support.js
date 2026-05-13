/* ═══════════════════════════════════════════
   SUPPORT WIDGET — AI Chat, Live Agent, VoIP
   ═══════════════════════════════════════════ */

(function () {
  const WSBASE = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}`;
  let isSessionActive = false;
  let aiWS = null;
  let agentWS = null;
  let voipWS = null;
  let peerConnection = null;
  let localStream = null;
  let callTimer = null;
  let callSeconds = 0;
  let closeTimeout = null;

  /* ── DOM refs ── */
  const widget   = document.getElementById("support-widget");
  const views    = {
    ai:    document.getElementById("sw-ai"),
    agent: document.getElementById("sw-agent"),
    voip:  document.getElementById("sw-voip")
  };
  const aiMsgs   = document.getElementById("sw-ai-messages");
  const aiInput  = document.getElementById("sw-ai-input");
  const aiSend   = document.getElementById("sw-ai-send");
  const agMsgs   = document.getElementById("sw-agent-messages");
  const agInput  = document.getElementById("sw-agent-input");
  const agSend   = document.getElementById("sw-agent-send");
  const voipStatus = document.getElementById("sw-voip-status");
  const voipTimer  = document.getElementById("sw-voip-timer");
  const voipMute   = document.getElementById("sw-voip-mute");
  const voipHangup = document.getElementById("sw-voip-hangup");
  const backBtns  = document.querySelectorAll(".sw-back-btn");

  const fabContainer = document.getElementById("sw-fab-container");
  const fabMenu = document.getElementById("sw-fab-menu");
  const fabMain = document.getElementById("sw-fab-main");
  let fabOpen = false;

  /* ── Initial bot greeting ── */
  function addBotGreeting() {
    if (aiMsgs && aiMsgs.children.length === 0) {
      appendMsg(aiMsgs, "bot", "Hello! 👋 I'm the Barclays Trade Support Assistant. How can I help you today?");
    }
  }

  // Restore widget functionality by clicking header
  const header = document.querySelector(".sw-header");
  if (header) {
    header.addEventListener("click", (e) => {
      if (e.target.closest(".sw-close") || e.target.closest(".sw-faq-link")) return;
      if (widget.classList.contains("minimized")) {
        widget.classList.remove("minimized");
      }
    });
  }

  /* ── Widget Lifecycle ── */
  window.toggleSupportWidget = function () {
    if (closeTimeout) { clearTimeout(closeTimeout); closeTimeout = null; }
    if (widget.classList.contains("minimized")) {
      widget.classList.remove("minimized");
      return;
    }
    widget.classList.add("open");
    widget.classList.remove("minimized");
    if (!isSessionActive) {
      isSessionActive = true;
      showView("ai");
      connectAI();
      addBotGreeting();
    }
  };

  window.minimizeSupportWidget = function (e) {
    if (e) e.stopPropagation();
    if (widget.classList.contains("minimized")) {
      widget.classList.remove("minimized");
    } else {
      widget.classList.add("minimized");
      if (fabOpen) toggleFabMenu();
    }
  };

  window.closeSupportWidget = function (e) {
    if (e) e.stopPropagation();
    widget.classList.remove("open", "minimized");
    isSessionActive = false;
    disconnectAll();
    // Clear state safely to avoid race conditions
    if (closeTimeout) clearTimeout(closeTimeout);
    closeTimeout = setTimeout(() => {
      if (aiMsgs) aiMsgs.innerHTML = "";
      if (agMsgs) agMsgs.innerHTML = "";
      showView("ai");
      if (fabOpen) toggleFabMenu();
      closeTimeout = null;
    }, 300);
  };

  /* ── Floating Action Button ── */
  window.toggleFabMenu = function () {
    fabOpen = !fabOpen;
    if (fabOpen) {
      fabMenu.classList.add("open");
      fabMain.classList.add("active");
    } else {
      fabMenu.classList.remove("open");
      fabMain.classList.remove("active");
    }
  };

  function showView(v) {
    Object.values(views).forEach(el => { if (el) el.style.display = "none"; });
    if (views[v]) views[v].style.display = "flex";

    // Hide FAB if on VoIP view
    if (fabContainer) {
      if (v === "voip") fabContainer.style.display = "none";
      else fabContainer.style.display = "flex";
    }
  }

  /* ── Back buttons ── */
  backBtns.forEach(btn => btn.addEventListener("click", () => {
    // Preserve state, just change view
    showView("ai");
  }));

  /* ═══════════════════════════════════
     AI CHATBOT
     ═══════════════════════════════════ */
  function connectAI() {
    if (aiWS && aiWS.readyState === WebSocket.OPEN) return;
    aiWS = new WebSocket(`${WSBASE}/ws/support`);
    aiWS.onopen = () => {
      console.log("[Support Widget] AI chat connected");
    };
    aiWS.onmessage = (e) => {
      let msg;
      try { msg = JSON.parse(e.data); } catch(err) { console.error("[Support Widget] Bad JSON:", e.data); return; }
      appendMsg(aiMsgs, "bot", msg.content);
    };
    aiWS.onerror = (e) => {
      console.error("[Support Widget] AI WebSocket error:", e);
      appendMsg(aiMsgs, "system", "Connection error. The support service may be unavailable.");
    };
    aiWS.onclose = () => { aiWS = null; };
  }

  if (aiSend) aiSend.addEventListener("click", sendAIMessage);
  if (aiInput) aiInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendAIMessage(); }
  });

  function sendAIMessage() {
    const text = aiInput.value.trim();
    if (!text) return;
    if (!aiWS || aiWS.readyState !== WebSocket.OPEN) {
      appendMsg(aiMsgs, "system", "Connecting... Please wait before sending.");
      return;
    }
    appendMsg(aiMsgs, "user", text);
    aiWS.send(JSON.stringify({ content: text }));
    aiInput.value = "";
  }

  /* ═══════════════════════════════════
     LIVE AGENT CHAT
     ═══════════════════════════════════ */
  window.startLiveAgent = function() {
    if (fabOpen) toggleFabMenu();
    if (agentWS && agentWS.readyState === WebSocket.OPEN) {
      showView("agent");
      return; // already active
    }

    if (agMsgs) agMsgs.innerHTML = "";
    appendMsg(agMsgs, "system", "Connecting to a live agent...");
    showView("agent");

    agentWS = new WebSocket(`${WSBASE}/ws/agent-user`);
    agentWS.onopen = () => {
      console.log("[Support Widget] Live agent WebSocket connected");
      appendMsg(agMsgs, "system", "Connected. Waiting for an agent...");
    };
    agentWS.onmessage = (e) => {
      let msg;
      try { msg = JSON.parse(e.data); } catch(err) { console.error("[Support Widget] Bad JSON:", e.data); return; }
      if (msg.type === "system") {
        appendMsg(agMsgs, "system", msg.content);
      } else if (msg.type === "chat_accepted") {
        appendMsg(agMsgs, "system", msg.content);
        // Flush recent user activities context to agent
        if (window.userActivities) {
          window.userActivities.forEach(act => {
            if (agentWS && agentWS.readyState === WebSocket.OPEN) {
              agentWS.send(JSON.stringify({ type: "user_activity", content: act }));
            }
          });
        }
      } else if (msg.type === "agent_message") {
        appendMsg(agMsgs, "agent", msg.content);
      } else if (msg.type === "screen_share_request") {
        appendMsg(agMsgs, "system", msg.content + ` <button onclick="acceptScreenShare()" style="background:#8b5cf6;color:#fff;border:none;padding:4px 8px;border-radius:4px;cursor:pointer;font-size:10px;margin-left:8px;">Accept</button>`);
      } else if (msg.type === "call_invite") {
        appendMsg(agMsgs, "system", "The agent is calling you...");
        startVoIPCall();
      } else if (msg.type === "typing") {
        const typEl = document.getElementById("sw-agent-typing");
        if (typEl) typEl.style.display = "block";
      } else if (msg.type === "stop_typing") {
        const typEl = document.getElementById("sw-agent-typing");
        if (typEl) typEl.style.display = "none";
      } else if (msg.type === "chat_ended") {
        const typEl = document.getElementById("sw-agent-typing");
        if (typEl) typEl.style.display = "none";
        appendMsg(agMsgs, "system", msg.content + " Redirecting in 5s...");
        downloadTranscript();
        setTimeout(() => { showView("ai"); }, 5000);
        agentWS.close();
      } else if (msg.type === "chat_escalated") {
        const typEl = document.getElementById("sw-agent-typing");
        if (typEl) typEl.style.display = "none";
        appendMsg(agMsgs, "system", "⚠️ " + msg.content + " A senior manager will contact you shortly.");
        downloadTranscript();
        setTimeout(() => { showView("ai"); }, 5000);
        if (agentWS) agentWS.close();
      }
    };
    agentWS.onerror = (e) => {
      console.error("[Support Widget] Live agent WebSocket error:", e);
      appendMsg(agMsgs, "system", "Connection error. The live agent service may be unavailable.");
    };
    agentWS.onclose = () => {
      appendMsg(agMsgs, "system", "Agent disconnected.");
      agentWS = null;
    };
  };

  if (agSend) agSend.addEventListener("click", sendAgentMessage);
  if (agInput) agInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendAgentMessage(); }
  });

  function sendAgentMessage() {
    const text = agInput.value.trim();
    if (!text) return;
    if (!agentWS || agentWS.readyState !== WebSocket.OPEN) {
      appendMsg(agMsgs, "system", "Not connected. Please wait for the connection to establish.");
      return;
    }
    appendMsg(agMsgs, "user", text);
    agentWS.send(JSON.stringify({ content: text }));
    agInput.value = "";
  }

  window.endLiveAgentChat = function() {
    if (agentWS && agentWS.readyState === WebSocket.OPEN) {
      agentWS.send(JSON.stringify({ type: "chat_ended", content: "User ended the chat." }));
      agentWS.close();
    }
    agentWS = null;
    const typEl = document.getElementById("sw-agent-typing");
    if (typEl) typEl.style.display = "none";
    appendMsg(agMsgs, "system", "You ended the chat. Downloading transcript... Redirecting in 5s...");
    downloadTranscript();
    setTimeout(() => { showView("ai"); }, 5000);
  };

  /* ── User Telemetry & Utilities ── */
  function downloadTranscript() {
    let transcript = "Trade AI Support Transcript\nGenerated: " + new Date().toLocaleString() + "\n\n";
    if (agMsgs) {
      Array.from(agMsgs.children).forEach(wrapper => {
        const el = wrapper.querySelector('.sw-msg');
        if (!el) return;
        if (el.classList.contains("sw-msg-user")) transcript += "You: " + el.innerText + "\n";
        else if (el.classList.contains("sw-msg-agent")) transcript += "Agent: " + el.innerText + "\n";
        else if (el.classList.contains("sw-msg-system")) transcript += "[System]: " + el.innerText + "\n";
      });
    }
    const dataUri = "data:text/plain;charset=utf-8," + encodeURIComponent(transcript);
    const filename = `Support_Transcript_${Date.now()}.txt`;
    appendMsg(agMsgs, "system", `Your chat has concluded. <a href="${dataUri}" download="${filename}" style="display:inline-block;background:#3b82f6;color:#fff;text-decoration:none;padding:4px 8px;border-radius:4px;font-size:10px;margin-left:8px;">Download Transcript</a>`);
  }

  /* ═══════════════════════════════════
     WEBRTC VOIP
     ═══════════════════════════════════ */
  window.startVoIPCall = async function() {
    if (fabOpen) toggleFabMenu();
    showView("voip");
    if (voipWS && voipWS.readyState === WebSocket.OPEN) return; // Call active

    if (voipStatus) voipStatus.textContent = "Requesting microphone...";
    if (voipTimer) voipTimer.textContent = "";

    try {
      localStream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (err) {
      if (voipStatus) voipStatus.textContent = "Microphone access denied.";
      return;
    }

    if (voipStatus) voipStatus.textContent = "Dialing support...";

    voipWS = new WebSocket(`${WSBASE}/ws/voip`);
    voipWS.onopen = () => {
      voipWS.send(JSON.stringify({ type: "register", role: "user" }));
    };

    voipWS.onmessage = async (e) => {
      const msg = JSON.parse(e.data);
      if (msg.type === "call_accepted") {
        if (voipStatus) voipStatus.textContent = "Connecting...";
        await createPeerConnection();
        const offer = await peerConnection.createOffer();
        await peerConnection.setLocalDescription(offer);
        voipWS.send(JSON.stringify({ type: "offer", sdp: offer.sdp }));
      } else if (msg.type === "answer") {
        await peerConnection.setRemoteDescription(new RTCSessionDescription({ type: "answer", sdp: msg.sdp }));
      } else if (msg.type === "ice-candidate") {
        if (msg.candidate) {
          await peerConnection.addIceCandidate(new RTCIceCandidate(msg.candidate));
        }
      } else if (msg.type === "hangup") {
        endCall("Call ended by agent");
      }
    };

    voipWS.onclose = () => { voipWS = null; };
  };

  async function createPeerConnection() {
    peerConnection = new RTCPeerConnection({
      iceServers: [{ urls: "stun:stun.l.google.com:19302" }]
    });

    localStream.getTracks().forEach(track => {
      peerConnection.addTrack(track, localStream);
    });

    peerConnection.onicecandidate = (e) => {
      if (e.candidate && voipWS && voipWS.readyState === WebSocket.OPEN) {
        voipWS.send(JSON.stringify({ type: "ice-candidate", candidate: e.candidate.toJSON() }));
      }
    };

    peerConnection.ontrack = (e) => {
      const audio = new Audio();
      audio.srcObject = e.streams[0];
      audio.play();
      if (voipStatus) voipStatus.textContent = "Connected";
      startCallTimer();
    };

    peerConnection.onconnectionstatechange = () => {
      if (peerConnection.connectionState === "disconnected" || peerConnection.connectionState === "failed") {
        endCall("Call disconnected");
      }
    };
  }

  function startCallTimer() {
    callSeconds = 0;
    callTimer = setInterval(() => {
      callSeconds++;
      const m = String(Math.floor(callSeconds / 60)).padStart(2, "0");
      const s = String(callSeconds % 60).padStart(2, "0");
      if (voipTimer) voipTimer.textContent = `${m}:${s}`;
    }, 1000);
  }

  function hangupCall() {
    if (voipWS && voipWS.readyState === WebSocket.OPEN) {
      voipWS.send(JSON.stringify({ type: "hangup" }));
    }
    endCall("Call ended");
  }

  function endCall(reason) {
    if (callTimer) { clearInterval(callTimer); callTimer = null; }
    if (peerConnection) { peerConnection.close(); peerConnection = null; }
    if (localStream) { localStream.getTracks().forEach(t => t.stop()); localStream = null; }
    if (voipWS) { voipWS.close(); voipWS = null; }
    if (voipStatus) voipStatus.textContent = reason || "Call ended";
    if (voipTimer) voipTimer.textContent = "Redirecting in 5s...";

    setTimeout(() => {
      if (document.getElementById("sw-voip").style.display === "flex") {
        if (agentWS && agentWS.readyState === WebSocket.OPEN) {
          showView("agent");
        } else {
          showView("ai");
        }
      }
    }, 5000);
  }

  if (voipMute) voipMute.addEventListener("click", () => {
    if (localStream) {
      const track = localStream.getAudioTracks()[0];
      if (track) {
        track.enabled = !track.enabled;
        if (track.enabled) {
          voipMute.innerHTML = `<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" y1="19" x2="12" y2="22"/><line x1="8" y1="22" x2="16" y2="22"/></svg>`;
          voipMute.classList.remove("muted");
        } else {
          voipMute.innerHTML = `<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="2" y1="2" x2="22" y2="22"/><path d="M18.89 13.23A7.12 7.12 0 0 0 19 12v-2"/><path d="M5 10v2a7 7 0 0 0 12 5"/><path d="M15 9.34V5a3 3 0 0 0-5.68-1.33"/><path d="M9 9v3a3 3 0 0 0 5.12 2.12"/><line x1="12" y1="19" x2="12" y2="22"/><line x1="8" y1="22" x2="16" y2="22"/></svg>`;
          voipMute.classList.add("muted");
        }
      }
    }
  });

  if (voipHangup) voipHangup.addEventListener("click", () => {
    hangupCall();
  });

  /* ═══════════════════════════════════
     WEBRTC SCREEN SHARING
     ═══════════════════════════════════ */
  let screenStream = null;
  let screenPC = null;
  let screenWS = null;

  window.acceptScreenShare = async function() {
    try {
      screenStream = await navigator.mediaDevices.getDisplayMedia({
        video: { displaySurface: "browser" },
        audio: false,
        preferCurrentTab: true
      });
    } catch {
      appendMsg(agMsgs, "system", "Screen sharing was denied.");
      return;
    }
    appendMsg(agMsgs, "system", "Screen sharing started. Click the browser 'Stop Sharing' banner to end.");

    screenWS = new WebSocket(`${WSBASE}/ws/voip-video`);
    screenWS.onopen = () => { screenWS.send(JSON.stringify({ type: "register", role: "user" })); };

    let iceQueue = [];
    let isRemoteDescSet = false;

    screenWS.onmessage = async (e) => {
      const msg = JSON.parse(e.data);
      if (msg.type === "agent_joined") {
        screenPC = new RTCPeerConnection({ iceServers: [{ urls: "stun:stun.l.google.com:19302" }] });
        screenStream.getTracks().forEach(t => {
          if (t.kind === 'video') t.contentHint = 'detail';
          screenPC.addTrack(t, screenStream);
        });
        // Optimize bandwidth for lower latency
        const sender = screenPC.getSenders().find(s => s.track && s.track.kind === 'video');
        if (sender) {
          const params = sender.getParameters();
          if (!params.encodings) params.encodings = [{}];
          params.encodings[0].maxBitrate = 1500000; // 1.5 Mbps
          params.encodings[0].maxFramerate = 15;
          params.encodings[0].scaleResolutionDownBy = 1.5;
          sender.setParameters(params).catch(() => {});
        }
        screenPC.onicecandidate = (ev) => {
          if (ev.candidate && screenWS.readyState === WebSocket.OPEN) {
            screenWS.send(JSON.stringify({ type: "ice-candidate", candidate: ev.candidate.toJSON() }));
          }
        };
        const offer = await screenPC.createOffer();
        await screenPC.setLocalDescription(offer);
        screenWS.send(JSON.stringify({ type: "offer", sdp: offer.sdp }));
      } else if (msg.type === "answer") {
        await screenPC.setRemoteDescription(new RTCSessionDescription({ type: "answer", sdp: msg.sdp }));
        isRemoteDescSet = true;
        while(iceQueue.length > 0) {
          await screenPC.addIceCandidate(new RTCIceCandidate(iceQueue.shift()));
        }
      } else if (msg.type === "ice-candidate" && msg.candidate) {
        if (!isRemoteDescSet) {
           iceQueue.push(msg.candidate);
        } else {
           await screenPC.addIceCandidate(new RTCIceCandidate(msg.candidate));
        }
      } else if (msg.type === "hangup") {
        stopScreenShare();
      }
    };
    screenStream.getVideoTracks()[0].onended = () => { stopScreenShare(); };
  };

  function stopScreenShare() {
    if (screenPC) { screenPC.close(); screenPC = null; }
    if (screenStream) { screenStream.getTracks().forEach(t => t.stop()); screenStream = null; }
    if (screenWS && screenWS.readyState === WebSocket.OPEN) { screenWS.send(JSON.stringify({type:"hangup"})); screenWS.close(); }
    screenWS = null;
    appendMsg(agMsgs, "system", "Screen sharing ended.");
  }

  /* ── User Telemetry ── */
  const maxAct = 10;
  window.userActivities = [];
  window.trackActivity = function(desc) {
    const time = new Date().toLocaleTimeString([], {hour: '2-digit', minute:'2-digit'});
    const act = `[${time}] ${desc}`;
    window.userActivities.push(act);
    if (window.userActivities.length > maxAct) window.userActivities.shift();
    if (agentWS && agentWS.readyState === WebSocket.OPEN) {
      agentWS.send(JSON.stringify({ type: "user_activity", content: act }));
    }
  };

  /* ═══════════════════════════════════
     UTILITIES
     ═══════════════════════════════════ */
  function appendMsg(container, role, text) {
    if (!container) return;
    const bubble = document.createElement("div");
    bubble.className = `sw-msg sw-msg-${role}`;
    
    // Markdown formatting for the AI
    if (role === 'bot') {
      let formatted = text
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;') // escape
        .replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>') // bold
        .replace(/\n\n/g, '<br><br>') // double space
        .replace(/\n(?:-|\*)\s+(.*)/g, '<br>• $1') // bullet point
        .replace(/^(?:-|\*)\s+(.*)/gm, '• $1<br>') // bullet point start
        .replace(/\n(\d+\.)\s+(.*)/g, '<br><strong>$1</strong> $2') // numbered lists
        .replace(/\n/g, '<br>'); // generic new lines
      bubble.innerHTML = formatted;
    } else if (typeof text === 'string' && (text.includes("<button") || text.includes("<img") || text.includes("<a "))) {
      bubble.innerHTML = text;
    } else {
      bubble.textContent = text;
    }
    
    container.appendChild(bubble);
    container.scrollTop = container.scrollHeight;
  }

  function disconnectAll() {
    if (aiWS) { aiWS.close(); aiWS = null; }
    if (agentWS) { agentWS.close(); agentWS = null; }
    hangupCall();
  }
})();
