function codeCouncilApp() {
  return {
    settings: {
      decision_mode: "democratic",
      human_participation: "autonomous",
      chat_language: "bn",
      ui_language: "bn",
      allow_dynamic_summon: true,
      auto_save_guests: false,
      sound_effects: true,
      max_debate_rounds: 2,
      smart_prefilter: true,
      turn_delay_seconds: 4,
    },
    t: {},
    theme: "dark",
    reelMode: false,
    showRightPanel: true,
    showSettingsModal: false,
    openMenuTaskId: null,
    rightTab: "members",

    agents: [],
    tasks: [],
    currentTaskId: null,
    currentPrompt: "",
    taskInput: "",
    isRunning: false,
    sessionId: null,
    eventSource: null,

    // Chat stream items: { uid, kind: 'banner'|'guest'|'message'|'squad', ... }
    chatItems: [],
    typingAgent: null,
    humanWaitRound: null,
    humanInputText: "",

    // Results
    teamPlan: null,
    qaReport: null,
    generatedFiles: {},
    selectedFilePath: null,

    // Smooth Replay Player
    activeLogEvents: [],
    isReplaying: false,
    replayPaused: false,
    replaySpeed: 1,
    replayTimer: null,

    async init() {
      await this.fetchSettings();
      await this.loadLocale(this.settings.ui_language);
      await Promise.all([this.fetchAgents(), this.fetchTasks()]);
      this.$nextTick(() => {
        if (window.lucide) window.lucide.createIcons();
      });
      window.addEventListener("keydown", (e) => {
        if (e.key === "Escape") {
          if (this.openMenuTaskId) this.openMenuTaskId = null;
          else if (this.showSettingsModal) this.showSettingsModal = false;
          else if (this.reelMode) this.reelMode = false;
        }
      });
    },

    async loadLocale(lang) {
      const code = lang === "en" ? "en" : "bn";
      try {
        const res = await fetch(`/static/locales/${code}.json`);
        if (res.ok) {
          this.t = await res.json();
        }
      } catch (err) {
        console.error("Failed to load locale:", err);
      }
    },

    async fetchSettings() {
      const res = await fetch("/api/settings");
      if (res.ok) {
        this.settings = await res.json();
      }
    },

    async saveSettings() {
      const res = await fetch("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(this.settings),
      });
      if (res.ok) {
        this.settings = await res.json();
        await this.loadLocale(this.settings.ui_language);
      }
    },

    async fetchAgents() {
      const res = await fetch("/api/agents");
      if (res.ok) {
        this.agents = await res.json();
      }
    },

    async toggleAgent(agent) {
      const nextState = !agent.enabled;
      const res = await fetch(`/api/agents/${agent.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: nextState }),
      });
      if (res.ok) {
        agent.enabled = nextState;
      }
    },

    async fetchTasks() {
      const res = await fetch("/api/tasks");
      if (res.ok) {
        this.tasks = await res.json();
      }
    },

    async deleteTask(taskId) {
      this.openMenuTaskId = null;
      const msg = this.t.delete_confirm || "Delete this conversation permanently?";
      if (!window.confirm(msg)) return;
      const res = await fetch(`/api/tasks/${taskId}`, { method: "DELETE" });
      if (res.ok) {
        this.tasks = this.tasks.filter((item) => item.task_id !== taskId);
        if (this.currentTaskId === taskId) {
          this.resetWorkspace();
        }
      }
    },

    resetWorkspace() {
      this.stopReplay();
      if (this.eventSource) {
        this.eventSource.close();
        this.eventSource = null;
      }
      this.currentTaskId = null;
      this.currentPrompt = "";
      this.chatItems = [];
      this.typingAgent = null;
      this.humanWaitRound = null;
      this.teamPlan = null;
      this.qaReport = null;
      this.generatedFiles = {};
      this.selectedFilePath = null;
      this.activeLogEvents = [];
      this.isRunning = false;
      this.sessionId = null;
    },

    toggleTheme() {
      this.theme = this.theme === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", this.theme);
    },

    playPopSound() {
      if (!this.settings.sound_effects) return;
      try {
        const AudioCtx = window.AudioContext || window.webkitAudioContext;
        if (!AudioCtx) return;
        const ctx = new AudioCtx();
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = "sine";
        osc.frequency.setValueAtTime(520, ctx.currentTime);
        osc.frequency.exponentialRampToValueAtTime(860, ctx.currentTime + 0.06);
        gain.gain.setValueAtTime(0.06, ctx.currentTime);
        gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.09);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start();
        osc.stop(ctx.currentTime + 0.1);
      } catch (_) {
        // Ignore audio autoplay block before user interaction
      }
    },

    scrollToBottom() {
      this.$nextTick(() => {
        for (const id of ["chat-scroll-container", "reel-chat-scroll-container"]) {
          const el = document.getElementById(id);
          if (el) {
            el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
          }
        }
      });
    },

    phaseLabel(phase) {
      const map = {
        round_1: this.t.phase_round_1 || "🔥 ROUND 1",
        round_2: this.t.phase_round_2 || "⚔️ ROUND 2",
        voting: this.t.phase_voting || "🗳️ VOTING",
        architect_verdict: this.t.phase_architect_verdict || "⚖️ ARCHITECT VERDICT",
        code_gen: this.t.phase_code_gen || "💻 CODE GENERATION",
        qa_review: this.t.phase_qa_review || "🔍 QA REVIEW",
      };
      return map[phase] || phase.toUpperCase();
    },

    agentNameById(agentId) {
      const found = this.agents.find((a) => a.id === agentId);
      return found ? found.name : agentId;
    },

    agentColorById(agentId) {
      const found = this.agents.find((a) => a.id === agentId);
      return found ? found.avatar_color : "#6366F1";
    },

    getAgentIcon(agentOrId, nameFallback = "") {
      if (agentOrId && typeof agentOrId === "object" && agentOrId.icon) {
        return agentOrId.icon;
      }
      const idStr = typeof agentOrId === "string" ? agentOrId : (agentOrId && agentOrId.id) || "";
      const found = this.agents.find((a) => a.id === idStr);
      if (found && found.icon) {
        return found.icon;
      }
      const key = `${idStr} ${nameFallback} ${(agentOrId && agentOrId.name) || ""}`.toLowerCase();
      const map = [
        ["python", "devicon-python-plain colored"],
        ["javascript", "devicon-javascript-plain colored"],
        ["typescript", "devicon-typescript-plain colored"],
        ["php", "devicon-php-plain colored"],
        ["laravel", "devicon-laravel-original colored"],
        ["rust", "devicon-rust-original"],
        ["cpp", "devicon-cplusplus-plain colored"],
        ["c++", "devicon-cplusplus-plain colored"],
        ["golang", "devicon-go-original-wordmark colored"],
        ["java", "devicon-java-plain colored"],
        ["kotlin", "devicon-kotlin-plain colored"],
        ["html", "devicon-html5-plain colored"],
        ["tailwind", "devicon-tailwindcss-original colored"],
        ["sql", "devicon-postgresql-plain colored"],
        ["mysql", "devicon-mysql-plain colored"],
        ["sqlite", "devicon-sqlite-plain colored"],
        ["redis", "devicon-redis-plain colored"],
        ["docker", "devicon-docker-plain colored"],
        ["firebase", "devicon-firebase-plain colored"],
        ["mongodb", "devicon-mongodb-plain colored"],
        ["flutter", "devicon-flutter-plain colored"],
        ["dart", "devicon-dart-plain colored"],
        ["react", "devicon-react-original colored"],
        ["vue", "devicon-vuejs-plain colored"],
        ["svelte", "devicon-svelte-plain colored"],
        ["node", "devicon-nodejs-plain colored"],
        ["next", "devicon-nextjs-plain"],
        ["graphql", "devicon-graphql-plain colored"],
        ["kubernetes", "devicon-kubernetes-plain colored"],
        ["django", "devicon-django-plain"],
        ["fastapi", "devicon-fastapi-plain colored"],
        ["three", "devicon-threejs-original"],
        ["unity", "devicon-unity-plain"],
        ["swift", "devicon-swift-plain colored"],
        ["csharp", "devicon-csharp-plain colored"],
      ];
      for (const [needle, iconCls] of map) {
        if (key.includes(needle)) return iconCls;
      }
      return "";
    },

    groupedFileEntries() {
      const paths = Object.keys(this.generatedFiles).sort();
      return paths.map((fullPath) => {
        const parts = fullPath.split("/");
        const fileName = parts[parts.length - 1];
        const folder = parts.length > 1 ? parts.slice(0, -1).join("/") : "";
        return {
          fullPath,
          fileName,
          folder,
          depth: parts.length - 1,
        };
      });
    },

    isSelectedAgent(agentId) {
      if (!this.teamPlan) return false;
      return this.teamPlan.selected_agents.some((s) => s.agent_id === agentId);
    },

    isBenchedAgent(agentId) {
      if (!this.teamPlan) return false;
      return this.teamPlan.benched_agents.some((b) => b.agent_id === agentId);
    },

    applyEvent(ev) {
      const p = ev.payload || {};
      if (ev.type === "task_started") {
        this.currentTaskId = p.task_id;
        this.currentPrompt = p.prompt;
      } else if (ev.type === "phase_banner") {
        this.typingAgent = null;
        this.chatItems.push({
          uid: `b-${Date.now()}-${Math.random()}`,
          kind: "banner",
          text: this.phaseLabel(p.phase),
        });
        this.scrollToBottom();
      } else if (ev.type === "typing_start") {
        this.typingAgent = p;
        this.scrollToBottom();
      } else if (ev.type === "message") {
        this.typingAgent = null;
        this.chatItems.push({
          uid: p.id || `m-${Date.now()}-${Math.random()}`,
          kind: "message",
          ...p,
        });
        this.playPopSound();
        this.scrollToBottom();
      } else if (ev.type === "guest_joined") {
        const guest = p.agent;
        if (guest && !this.agents.some((a) => a.id === guest.id)) {
          this.agents.push(guest);
        }
        this.chatItems.push({
          uid: `g-${Date.now()}-${Math.random()}`,
          kind: "guest",
          guest,
          summoned_by: p.summoned_by,
        });
        this.playPopSound();
        this.scrollToBottom();
      } else if (ev.type === "human_wait") {
        this.typingAgent = null;
        this.humanWaitRound = p.round;
        this.scrollToBottom();
      } else if (ev.type === "team_plan") {
        this.teamPlan = p;
        this.chatItems.push({
          uid: `sq-${Date.now()}-${Math.random()}`,
          kind: "squad",
          plan: p,
        });
        this.playPopSound();
        this.scrollToBottom();
      } else if (ev.type === "file_written") {
        this.fetchTaskFiles(this.currentTaskId);
      } else if (ev.type === "qa_report") {
        this.qaReport = p;
        this.fetchTaskFiles(this.currentTaskId);
      } else if (ev.type === "task_completed") {
        this.typingAgent = null;
        this.isRunning = false;
        this.fetchTasks();
        if (this.currentTaskId) {
          this.fetchTaskLogEvents(this.currentTaskId);
        }
      } else if (ev.type === "error") {
        this.typingAgent = null;
        this.isRunning = false;
        this.chatItems.push({
          uid: `err-${Date.now()}`,
          kind: "banner",
          text: `⚠️ ${p.message || "Error"}`,
        });
      }
    },

    async startTask() {
      const prompt = this.taskInput.trim();
      if (!prompt || this.isRunning) return;

      this.resetWorkspace();
      this.currentPrompt = prompt;
      this.isRunning = true;

      const res = await fetch("/api/tasks", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ prompt, settings: this.settings }),
      });
      if (!res.ok) {
        this.isRunning = false;
        return;
      }
      const data = await res.json();
      this.sessionId = data.session_id;
      this.taskInput = "";

      const es = new EventSource(`/api/tasks/stream/${this.sessionId}`);
      this.eventSource = es;

      const eventTypes = [
        "task_started",
        "roster_ready",
        "phase_banner",
        "typing_start",
        "message",
        "guest_joined",
        "human_wait",
        "vote",
        "team_plan",
        "file_written",
        "qa_report",
        "task_completed",
        "error",
      ];
      for (const etype of eventTypes) {
        es.addEventListener(etype, (e) => {
          const parsed = JSON.parse(e.data);
          this.applyEvent(parsed);
          if (etype === "task_completed" || etype === "error") {
            es.close();
            this.eventSource = null;
          }
        });
      }
    },

    async sendHumanMessage(skip = false) {
      if (!this.sessionId || this.humanWaitRound === null) return;
      const content = skip ? "" : this.humanInputText.trim();
      await fetch(`/api/tasks/${this.sessionId}/human-message`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content }),
      });
      this.humanInputText = "";
      this.humanWaitRound = null;
    },

    async fetchTaskLogEvents(taskId) {
      if (!taskId || taskId === "demo") return;
      const res = await fetch(`/api/tasks/${taskId}/log`);
      if (res.ok) {
        const log = await res.json();
        this.activeLogEvents = log.events || [];
      }
    },

    async loadSavedTask(taskId) {
      this.resetWorkspace();
      const res = await fetch(`/api/tasks/${taskId}/log`);
      if (!res.ok) return;
      const log = await res.json();
      this.currentTaskId = log.task_id;
      this.currentPrompt = log.prompt;
      this.activeLogEvents = log.events || [];
      for (const ev of this.activeLogEvents) {
        this.applyEvent(ev);
      }
      await this.fetchTaskFiles(taskId);
    },

    async fetchTaskFiles(taskId) {
      if (!taskId || taskId === "demo") return;
      const res = await fetch(`/api/tasks/${taskId}/files`);
      if (res.ok) {
        this.generatedFiles = await res.json();
        const keys = Object.keys(this.generatedFiles);
        if (keys.length > 0 && !this.selectedFilePath) {
          this.selectFile(keys[0]);
        }
      }
    },

    selectFile(path) {
      this.selectedFilePath = path;
      this.$nextTick(() => {
        const codeEl = document.getElementById("code-preview-block");
        if (codeEl && window.hljs) {
          codeEl.removeAttribute("data-highlighted");
          window.hljs.highlightElement(codeEl);
        }
      });
    },

    async playDemoChat() {
      this.resetWorkspace();
      const lang = this.settings.chat_language === "en" ? "en" : "bn";
      const res = await fetch(`/api/demo-log?lang=${lang}`);
      if (!res.ok) return;
      const log = await res.json();
      this.currentTaskId = log.task_id;
      this.currentPrompt = log.prompt;
      this.activeLogEvents = log.events || [];
      this.startReplay();
    },

    startReplay() {
      if (!this.activeLogEvents.length) return;
      this.stopReplay();
      this.chatItems = [];
      this.teamPlan = null;
      this.qaReport = null;
      this.typingAgent = null;
      this.isReplaying = true;
      this.replayPaused = false;

      let idx = 0;
      const step = () => {
        if (!this.isReplaying) return;
        if (this.replayPaused) {
          this.replayTimer = setTimeout(step, 200);
          return;
        }
        if (idx >= this.activeLogEvents.length) {
          this.isReplaying = false;
          this.typingAgent = null;
          return;
        }

        const ev = this.activeLogEvents[idx];
        idx += 1;

        // Synthesize realistic typing indicator before messages during replay
        if (ev.type === "message") {
          const p = ev.payload;
          this.typingAgent = {
            agent_id: p.sender_id,
            agent_name: p.sender_name,
            badge: p.badge,
            avatar_color: p.avatar_color,
          };
          this.scrollToBottom();
          const typingMs = Math.round(950 / this.replaySpeed);
          this.replayTimer = setTimeout(() => {
            if (!this.isReplaying) return;
            this.applyEvent(ev);
            this.replayTimer = setTimeout(step, Math.round(700 / this.replaySpeed));
          }, typingMs);
        } else {
          this.applyEvent(ev);
          const delayMs = ev.type === "phase_banner" || ev.type === "guest_joined" ? 900 : 450;
          this.replayTimer = setTimeout(step, Math.round(delayMs / this.replaySpeed));
        }
      };

      step();
    },

    stopReplay() {
      if (this.replayTimer) {
        clearTimeout(this.replayTimer);
        this.replayTimer = null;
      }
      this.isReplaying = false;
      this.replayPaused = false;
    },

    toggleReplayPause() {
      this.replayPaused = !this.replayPaused;
    },

    cycleReplaySpeed() {
      const speeds = [1, 1.5, 2];
      const nextIdx = (speeds.indexOf(this.replaySpeed) + 1) % speeds.length;
      this.replaySpeed = speeds[nextIdx];
    },
  };
}
