/**
 * Animated Arc Reactor core & live radial audio waveform canvas.
 */
class JarvisCoreVisualizer {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.state = "idle"; // idle | listening | thinking | speaking | stopped
    this.audioLevel = 0;
    this.reducedMotion = false;
    this.angle = 0;
    this.raf = null;
    this.resize();
  }

  resize() {
    const rect = this.canvas.getBoundingClientRect();
    const size = Math.max(180, Math.round(rect.width || 248));
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    this.canvas.width = size * dpr;
    this.canvas.height = size * dpr;
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.size = size;
  }

  setState(state) {
    this.state = state || "idle";
  }

  setAudioLevel(lvl) {
    this.audioLevel = Math.max(0, Math.min(1, lvl || 0));
  }

  setReducedMotion(flag) {
    this.reducedMotion = !!flag;
  }

  _palette() {
    const styles = getComputedStyle(document.documentElement);
    const accent = styles.getPropertyValue("--accent").trim() || "#00d4ff";
    if (this.state === "listening") return { primary: "#22e69c", secondary: accent, glow: "rgba(34,230,156,0.45)" };
    if (this.state === "thinking") return { primary: "#ffb020", secondary: accent, glow: "rgba(255,176,32,0.45)" };
    if (this.state === "stopped") return { primary: "#ff4057", secondary: "#7c1824", glow: "rgba(255,64,87,0.45)" };
    return { primary: accent, secondary: styles.getPropertyValue("--accent-2").trim() || "#3b82f6", glow: accent + "66" };
  }

  start() {
    if (this.raf) return;
    const loop = () => {
      this._draw();
      this.raf = requestAnimationFrame(loop);
    };
    this.raf = requestAnimationFrame(loop);
  }

  _draw() {
    const ctx = this.ctx;
    const s = this.size;
    const cx = s / 2;
    const cy = s / 2;
    const r = s * 0.44;
    const pal = this._palette();

    const speed =
      this.reducedMotion ? 0.002 :
      this.state === "stopped" ? 0 :
      this.state === "thinking" ? 0.036 :
      this.state === "speaking" ? 0.022 :
      this.state === "listening" ? 0.018 : 0.008;
    this.angle += speed;

    ctx.clearRect(0, 0, s, s);

    // Subtle radial bloom
    const synthPulse =
      this.state === "speaking" ? 0.35 + 0.35 * Math.abs(Math.sin(this.angle * 5)) :
      this.state === "thinking" ? 0.25 + 0.25 * Math.sin(this.angle * 4) :
      this.state === "listening" ? 0.2 + this.audioLevel * 0.75 :
      0.1 + 0.08 * Math.sin(this.angle * 2);

    const bloom = ctx.createRadialGradient(cx, cy, r * 0.08, cx, cy, r * 1.15);
    bloom.addColorStop(0, pal.glow);
    bloom.addColorStop(0.55, pal.primary + "1a");
    bloom.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = bloom;
    ctx.beginPath();
    ctx.arc(cx, cy, r * 1.15, 0, Math.PI * 2);
    ctx.fill();

    // Outer calibrated tick ring
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate(this.angle * 0.35);
    for (let i = 0; i < 48; i++) {
      const a = (i / 48) * Math.PI * 2;
      const major = i % 6 === 0;
      const len = major ? 9 : 4;
      ctx.strokeStyle = major ? pal.primary : pal.primary + "55";
      ctx.lineWidth = major ? 2 : 1;
      ctx.beginPath();
      ctx.moveTo(Math.cos(a) * (r - len), Math.sin(a) * (r - len));
      ctx.lineTo(Math.cos(a) * r, Math.sin(a) * r);
      ctx.stroke();
    }
    ctx.restore();

    // Waveform equalizer ring
    const bars = 40;
    const waveBase = r * 0.80;
    ctx.save();
    ctx.translate(cx, cy);
    for (let i = 0; i < bars; i++) {
      const a = (i / bars) * Math.PI * 2 - Math.PI / 2;
      let amp = 0.08;
      if (this.state === "listening") {
        amp = 0.1 + Math.max(this.audioLevel, 0.06) * (0.45 + 0.55 * Math.abs(Math.sin(i * 0.7 + this.angle * 8)));
      } else if (this.state === "speaking") {
        amp = 0.15 + 0.58 * Math.abs(Math.sin(i * 0.9 + this.angle * 10) * Math.cos(i * 0.3 - this.angle * 4));
      } else if (this.state === "thinking") {
        amp = 0.14 + 0.32 * Math.abs(Math.sin(i * 0.5 - this.angle * 6));
      } else if (this.state === "stopped") {
        amp = 0.04;
      } else {
        amp = 0.06 + 0.08 * Math.abs(Math.sin(i * 0.4 + this.angle * 2));
      }
      const len = amp * (r * 0.16);
      ctx.strokeStyle = pal.primary;
      ctx.globalAlpha = 0.4 + amp * 0.6;
      ctx.lineWidth = 2.2;
      ctx.beginPath();
      ctx.moveTo(Math.cos(a) * (waveBase - len * 0.4), Math.sin(a) * (waveBase - len * 0.4));
      ctx.lineTo(Math.cos(a) * (waveBase + len), Math.sin(a) * (waveBase + len));
      ctx.stroke();
    }
    ctx.globalAlpha = 1;
    ctx.restore();

    // Segmented counter-rotating arc ring
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate(-this.angle * 1.15);
    ctx.strokeStyle = pal.secondary;
    ctx.lineWidth = 4;
    for (let i = 0; i < 3; i++) {
      const start = i * ((Math.PI * 2) / 3);
      ctx.beginPath();
      ctx.arc(0, 0, r * 0.63, start + 0.18, start + 1.45);
      ctx.stroke();
    }
    ctx.restore();

    // Inner precision ring
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate(this.angle * 1.8);
    ctx.strokeStyle = pal.primary;
    ctx.lineWidth = 2;
    ctx.setLineDash([10, 7]);
    ctx.beginPath();
    ctx.arc(0, 0, r * 0.47, 0, Math.PI * 2);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.restore();

    // Central triangular/hex Arc Core glow
    const coreR = r * (0.24 + synthPulse * 0.07);
    const coreGrad = ctx.createRadialGradient(cx, cy, 2, cx, cy, coreR * 1.5);
    coreGrad.addColorStop(0, "#ffffff");
    coreGrad.addColorStop(0.35, pal.primary);
    coreGrad.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = coreGrad;
    ctx.beginPath();
    ctx.arc(cx, cy, coreR * 1.5, 0, Math.PI * 2);
    ctx.fill();

    // Crisp core ring
    ctx.strokeStyle = "#eaffff";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(cx, cy, coreR * 0.85, 0, Math.PI * 2);
    ctx.stroke();

    // Orbital nodes
    for (let i = 0; i < 3; i++) {
      const a = this.angle * (1.2 + i * 0.35) + i * 2.1;
      const nx = cx + Math.cos(a) * (r * 0.63);
      const ny = cy + Math.sin(a) * (r * 0.63);
      ctx.fillStyle = "#ffffff";
      ctx.beginPath();
      ctx.arc(nx, ny, 2.8, 0, Math.PI * 2);
      ctx.fill();
    }
  }
}

window.JarvisCoreVisualizer = JarvisCoreVisualizer;
