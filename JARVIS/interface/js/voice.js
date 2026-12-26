/**
 * Voice Engine: Web Speech API STT + "Hey Jarvis" / Hindi wake word +
 * barge-in speech interruption + live mic waveform + edge-tts / browser TTS playback.
 */
class JarvisVoiceEngine {
  constructor(opts) {
    this.onTranscript = opts.onTranscript || (() => {});
    this.onCommand = opts.onCommand || (() => {});
    this.onState = opts.onState || (() => {});
    this.onAudioLevel = opts.onAudioLevel || (() => {});
    this.getConfig = opts.getConfig || (() => ({}));

    this.recognition = null;
    this.isListening = false;
    this.shouldAutoRestart = false;
    this.isSpeaking = false;
    this.audioEl = null;
    this.mediaStream = null;
    this.audioCtx = null;
    this.analyser = null;
    this.levelTimer = null;
    this.supportedSTT = !!(window.SpeechRecognition || window.webkitSpeechRecognition);
    this.hindiAliases = ["हे जार्विस", "जार्विस", "हाय जार्विस", "hey jarvis", "jarvis"];
  }

  _pickLang() {
    const cfg = this.getConfig();
    const lang = (cfg.language || "en-IN").trim();
    if (lang === "auto") return "en-IN";
    return lang;
  }

  checkWakeWord(text) {
    const cfg = this.getConfig();
    const wake = (cfg.wake_word || "hey jarvis").toLowerCase().trim();
    const list = new Set([wake]);
    if (wake.includes("jarvis")) {
      this.hindiAliases.forEach((a) => list.add(a));
    }
    const candidates = Array.from(list).sort((a, b) => b.length - a.length);
    const low = (text || "").toLowerCase();
    for (const phrase of candidates) {
      const idx = low.indexOf(phrase);
      if (idx !== -1) {
        const rest = text.slice(idx + phrase.length).replace(/^[\s,.:;!?-]+/, "");
        return { triggered: true, command: rest };
      }
    }
    return { triggered: false, command: text };
  }

  async _startMicMeter() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return;
    try {
      this.mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      this.audioCtx = new AudioCtx();
      const src = this.audioCtx.createMediaStreamSource(this.mediaStream);
      this.analyser = this.audioCtx.createAnalyser();
      this.analyser.fftSize = 64;
      src.connect(this.analyser);
      const data = new Uint8Array(this.analyser.frequencyBinCount);
      this.levelTimer = setInterval(() => {
        if (!this.analyser) return;
        this.analyser.getByteFrequencyData(data);
        let sum = 0;
        for (let i = 0; i < data.length; i++) sum += data[i];
        this.onAudioLevel(sum / (data.length * 255));
      }, 60);
    } catch (_) {
      // SpeechRecognition can still run on some Android browsers even if AudioContext blocked
    }
  }

  _stopMicMeter() {
    if (this.levelTimer) {
      clearInterval(this.levelTimer);
      this.levelTimer = null;
    }
    if (this.mediaStream) {
      this.mediaStream.getTracks().forEach((t) => t.stop());
      this.mediaStream = null;
    }
    if (this.audioCtx) {
      this.audioCtx.close().catch(() => {});
      this.audioCtx = null;
      this.analyser = null;
    }
    this.onAudioLevel(0);
  }

  startListening(continuousMode) {
    const cfg = this.getConfig();
    if (!cfg.mic_allowed) {
      this.onTranscript("Microphone access is disabled in Settings.", true);
      return false;
    }
    if (!this.supportedSTT) {
      this.onTranscript("Browser SpeechRecognition unavailable. Use Chrome on Android/Desktop or Termux:API.", true);
      return false;
    }
    if (this.isListening) return true;

    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    this.recognition = new SpeechRec();
    this.recognition.lang = this._pickLang();
    this.recognition.interimResults = true;
    this.recognition.continuous = !!continuousMode;
    this.shouldAutoRestart = !!continuousMode;

    this.recognition.onstart = () => {
      this.isListening = true;
      this.onState("listening");
      this._startMicMeter();
    };

    this.recognition.onresult = (event) => {
      let interim = "";
      let finalTxt = "";
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const chunk = event.results[i][0].transcript;
        if (event.results[i].isFinal) finalTxt += chunk;
        else interim += chunk;
      }

      const activeText = (finalTxt || interim).trim();
      if (!activeText) return;

      // Barge-in: interrupt JARVIS speech immediately when user starts talking
      if (this.isSpeaking && this.getConfig().interrupt_on_speech) {
        this.stopSpeaking();
      }

      this.onTranscript(activeText, false);

      if (finalTxt.trim()) {
        const text = finalTxt.trim();
        const cfgNow = this.getConfig();
        if (this.shouldAutoRestart && cfgNow.wake_word_enabled) {
          const hit = this.checkWakeWord(text);
          if (hit.triggered) {
            if (hit.command) {
              this.onCommand(hit.command, "voice-wake");
            } else {
              this.onTranscript("Wake word detected — listening for command...", false);
              this.speak("Yes, I'm listening.", "en");
            }
          }
        } else {
          this.onCommand(text, "voice");
        }
      }
    };

    this.recognition.onerror = (event) => {
      if (event.error === "no-speech" || event.error === "aborted") return;
      this.onTranscript(`Voice error: ${event.error}`, true);
      if (event.error === "not-allowed" || event.error === "service-not-allowed") {
        this.shouldAutoRestart = false;
      }
    };

    this.recognition.onend = () => {
      this.isListening = false;
      this._stopMicMeter();
      if (this.shouldAutoRestart && this.getConfig().mic_allowed) {
        setTimeout(() => {
          if (this.shouldAutoRestart && !this.isListening) {
            this.startListening(true);
          }
        }, 350);
      } else if (!this.isSpeaking) {
        this.onState("idle");
      }
    };

    try {
      this.recognition.start();
      return true;
    } catch (err) {
      this.onTranscript(`Could not start microphone: ${err.message}`, true);
      return false;
    }
  }

  stopListening() {
    this.shouldAutoRestart = false;
    if (this.recognition) {
      try {
        this.recognition.stop();
      } catch (_) {}
      this.recognition = null;
    }
    this.isListening = false;
    this._stopMicMeter();
    if (!this.isSpeaking) this.onState("idle");
  }

  stopSpeaking() {
    if (this.audioEl) {
      this.audioEl.pause();
      this.audioEl.src = "";
      this.audioEl = null;
    }
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    fetch("/api/voice/stop", { method: "POST" }).catch(() => {});
    this.isSpeaking = false;
    this.onState(this.isListening ? "listening" : "idle");
  }

  async playTTSResult(ttsPayload) {
    if (!ttsPayload || !ttsPayload.ok) return;
    this.stopSpeaking();

    if (ttsPayload.audio_url && !ttsPayload.use_browser_tts) {
      this.isSpeaking = true;
      this.onState("speaking");
      const audio = new Audio(ttsPayload.audio_url);
      this.audioEl = audio;
      audio.onended = () => {
        this.isSpeaking = false;
        this.onState(this.isListening ? "listening" : "idle");
      };
      audio.onerror = () => {
        this.isSpeaking = false;
        this._speakBrowser(ttsPayload.text || "", ttsPayload.lang || "en-IN", ttsPayload.rate || 1.0);
      };
      try {
        await audio.play();
        return;
      } catch (_) {
        this.isSpeaking = false;
        this._speakBrowser(ttsPayload.text || "", ttsPayload.lang || "en-IN", ttsPayload.rate || 1.0);
        return;
      }
    }

    if (ttsPayload.use_browser_tts && ttsPayload.text) {
      this._speakBrowser(ttsPayload.text, ttsPayload.lang || "en-IN", ttsPayload.rate || 1.0);
    }
  }

  _speakBrowser(text, lang, rate) {
    if (!("speechSynthesis" in window) || !text) return;
    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(text);
    utter.lang = lang || this._pickLang();
    utter.rate = Math.max(0.6, Math.min(1.6, parseFloat(rate) || 1.0));
    utter.onstart = () => {
      this.isSpeaking = true;
      this.onState("speaking");
    };
    utter.onend = () => {
      this.isSpeaking = false;
      this.onState(this.isListening ? "listening" : "idle");
    };
    utter.onerror = () => {
      this.isSpeaking = false;
      this.onState(this.isListening ? "listening" : "idle");
    };
    window.speechSynthesis.speak(utter);
  }

  async speak(text, lang = "") {
    if (!this.getConfig().enabled) return;
    try {
      const resp = await fetch("/api/voice/speak", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, lang }),
      });
      const payload = await resp.json();
      await this.playTTSResult(payload);
    } catch (_) {
      this._speakBrowser(text, lang || this._pickLang(), this.getConfig().speech_rate || 1.0);
    }
  }
}

window.JarvisVoiceEngine = JarvisVoiceEngine;
