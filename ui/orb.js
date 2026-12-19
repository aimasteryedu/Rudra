/**
 * RudraOrb — 60fps Quantum Eye Orbital Core for RUDRA-AI.
 * Features triple counter-rotating gyroscopic plasma rings, geometric eye aperture,
 * radial telemetry equalizer bars, particle field, and state-driven shockwaves.
 */
(function () {
  const PALETTES = {
    offline:  { p: [100, 116, 139], s: [71, 85, 105],   a: [251, 191, 36],  c: [190, 208, 226], glow: 0.18, spd: 0.30, wave: 0.18 },
    booting:  { p: [56, 232, 255],  s: [129, 140, 248], a: [251, 191, 36],  c: [215, 250, 255], glow: 0.58, spd: 1.65, wave: 0.65 },
    ready:    { p: [56, 232, 255],  s: [52, 211, 153],  a: [251, 191, 36],  c: [224, 252, 255], glow: 0.52, spd: 0.72, wave: 0.35 },
    geo:      { p: [52, 211, 153],  s: [56, 232, 255],  a: [251, 191, 36],  c: [220, 255, 242], glow: 0.74, spd: 1.45, wave: 0.75 },
    external: { p: [56, 189, 248],  s: [251, 191, 36],  a: [251, 191, 36],  c: [224, 242, 254], glow: 0.42, spd: 0.64, wave: 0.30 },
    running:  { p: [34, 235, 255],  s: [251, 191, 36],  a: [52, 211, 153],  c: [248, 255, 255], glow: 0.86, spd: 2.50, wave: 1.00 },
    consent:  { p: [251, 191, 36],  s: [245, 158, 11],  a: [56, 232, 255],  c: [255, 248, 220], glow: 0.66, spd: 0.90, wave: 0.55 },
    done:     { p: [52, 211, 153],  s: [56, 232, 255],  a: [251, 191, 36],  c: [225, 255, 240], glow: 0.68, spd: 0.76, wave: 0.40 },
    error:    { p: [251, 113, 133], s: [244, 63, 94],   a: [251, 191, 36],  c: [255, 232, 235], glow: 0.72, spd: 1.95, wave: 0.90 },
  };

  const lerp = (a, b, t) => a + (b - a) * t;
  const lerp3 = (a, b, t) => [lerp(a[0], b[0], t), lerp(a[1], b[1], t), lerp(a[2], b[2], t)];
  const rgba = (c, a) => `rgba(${Math.round(c[0])},${Math.round(c[1])},${Math.round(c[2])},${Math.max(0, Math.min(1, a)).toFixed(3)})`;

  class RudraOrb {
    constructor(canvas, opts = {}) {
      this.canvas = canvas;
      this.ctx = canvas.getContext('2d');
      this.mini = !!opts.mini;
      this.state = 'offline';
      this.phase = Math.random() * Math.PI * 2;
      this.px = 0;
      this.py = 0;
      this.shock = 0;
      const init = PALETTES.offline;
      this.cur = { p: [...init.p], s: [...init.s], a: [...init.a], c: [...init.c], glow: init.glow, spd: init.spd, wave: init.wave };
      this.particles = Array.from({ length: this.mini ? 8 : 30 }, (_, i) => ({
        ang: (i / (this.mini ? 8 : 30)) * Math.PI * 2,
        orb: 0.56 + (i % 5) * 0.088,
        tilt: -0.6 + (i % 4) * 0.42,
        spd: 0.35 + (i % 7) * 0.14,
        sz: this.mini ? 1.0 : 1.0 + (i % 3) * 0.65,
        gold: i % 5 === 0,
      }));
      this._resize();
      window.addEventListener('resize', () => this._resize());
      if (!this.mini) {
        canvas.addEventListener('pointermove', (e) => {
          const r = canvas.getBoundingClientRect();
          this.px = ((e.clientX - r.left) / r.width - 0.5) * 2;
          this.py = ((e.clientY - r.top) / r.height - 0.5) * 2;
        });
        canvas.addEventListener('pointerleave', () => { this.px = 0; this.py = 0; });
      }
      this._last = performance.now();
      requestAnimationFrame((t) => this._tick(t));
    }

    setState(st) {
      const n = PALETTES[st] ? st : 'offline';
      if (n !== this.state && ['done', 'running', 'geo', 'error'].includes(n)) this.shock = 1.0;
      this.state = n;
    }

    _resize() {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const r = this.canvas.getBoundingClientRect();
      this.w = Math.max(28, Math.round(r.width));
      this.h = Math.max(28, Math.round(r.height));
      this.canvas.width = this.w * dpr;
      this.canvas.height = this.h * dpr;
      this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }

    _ring(cx, cy, rx, ry, rot, stroke, lw, start = 0, len = Math.PI * 2, glow = null) {
      const ctx = this.ctx;
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(rot);
      ctx.beginPath();
      ctx.ellipse(0, 0, rx, ry, 0, start, start + len);
      ctx.strokeStyle = stroke;
      ctx.lineWidth = lw;
      ctx.lineCap = 'round';
      if (glow && !this.mini) {
        ctx.shadowColor = glow;
        ctx.shadowBlur = 18;
      }
      ctx.stroke();
      ctx.restore();
    }

    _tick(now) {
      const dt = Math.min(0.05, (now - this._last) / 1000);
      this._last = now;
      const t = PALETTES[this.state];
      const e = 1 - Math.exp(-dt * 4.8);
      this.cur.p = lerp3(this.cur.p, t.p, e);
      this.cur.s = lerp3(this.cur.s, t.s, e);
      this.cur.a = lerp3(this.cur.a, t.a, e);
      this.cur.c = lerp3(this.cur.c, t.c, e);
      this.cur.glow = lerp(this.cur.glow, t.glow, e);
      this.cur.spd = lerp(this.cur.spd, t.spd, e);
      this.cur.wave = lerp(this.cur.wave, t.wave, e);
      this.phase += dt * this.cur.spd;
      if (this.shock > 0) this.shock = Math.max(0, this.shock - dt * 1.35);

      const ctx = this.ctx;
      const R = Math.min(this.w, this.h) * 0.45;
      const shake = this.state === 'error' ? Math.sin(this.phase * 15) * 2.1 * (this.shock + 0.15) : 0;
      const cx = this.w / 2 + (this.mini ? 0 : this.px * 7) + shake;
      const cy = this.h / 2 + (this.mini ? 0 : this.py * 6);
      ctx.clearRect(0, 0, this.w, this.h);

      // Ambient halo
      const halo = ctx.createRadialGradient(cx, cy, R * 0.08, cx, cy, R * 1.18);
      halo.addColorStop(0, rgba(this.cur.p, this.cur.glow * 0.56));
      halo.addColorStop(0.5, rgba(this.cur.s, this.cur.glow * 0.22));
      halo.addColorStop(1, rgba(this.cur.p, 0));
      ctx.fillStyle = halo;
      ctx.beginPath();
      ctx.arc(cx, cy, R * 1.18, 0, Math.PI * 2);
      ctx.fill();

      // Shockwave ripple
      if (this.shock > 0 && !this.mini) {
        ctx.beginPath();
        ctx.arc(cx, cy, R * (0.38 + (1 - this.shock) * 0.78), 0, Math.PI * 2);
        ctx.strokeStyle = rgba(this.cur.p, this.shock * 0.65);
        ctx.lineWidth = 2.2;
        ctx.stroke();
      }

      // Outer radial telemetry waveform bars (full orb only)
      if (!this.mini) {
        const bars = 64;
        ctx.save();
        ctx.translate(cx, cy);
        for (let i = 0; i < bars; i++) {
          const ang = (i / bars) * Math.PI * 2 + this.phase * 0.08;
          const major = i % 8 === 0;
          const sig = Math.abs(Math.sin(i * 0.7 + this.phase * 3.1) * Math.cos(i * 0.23 - this.phase * 1.7));
          const len = (major ? 7 : 3) + sig * 9.5 * this.cur.wave;
          const r0 = R * 0.89;
          ctx.beginPath();
          ctx.moveTo(Math.cos(ang) * r0, Math.sin(ang) * r0);
          ctx.lineTo(Math.cos(ang) * (r0 + len), Math.sin(ang) * (r0 + len));
          ctx.strokeStyle = rgba(major ? this.cur.a : this.cur.p, major ? 0.58 : 0.24 + sig * 0.28);
          ctx.lineWidth = major ? 1.8 : 1.1;
          ctx.stroke();
        }
        ctx.restore();
      }

      const breathe = 1 + Math.sin(this.phase * 2.1) * (0.02 + this.cur.wave * 0.03);
      const lw = this.mini ? 1.45 : 2.1;

      // Triple tilted gyroscopic rings
      this._ring(cx, cy, R * 0.80 * breathe, R * 0.30 * breathe, -0.54 + this.phase * 0.36, rgba(this.cur.p, 0.78), lw, 0, Math.PI * 2, rgba(this.cur.p, 0.6));
      this._ring(cx, cy, R * 0.76 * breathe, R * 0.31 * breathe, 0.58 - this.phase * 0.28, rgba(this.cur.a, 0.62), lw * 0.82, 0, Math.PI * 2, rgba(this.cur.a, 0.38));
      this._ring(cx, cy, R * 0.62 * breathe, R * 0.62 * breathe, this.phase * 0.62, rgba(this.cur.c, 0.86), lw * 0.9, 0.15, Math.PI * 0.68, rgba(this.cur.p, 0.65));
      this._ring(cx, cy, R * 0.62 * breathe, R * 0.62 * breathe, this.phase * 0.62 + Math.PI, rgba(this.cur.s, 0.62), lw * 0.75, 0.25, Math.PI * 0.45);

      // Orbiting particles
      for (const p of this.particles) {
        const a = p.ang + this.phase * p.spd;
        const x0 = Math.cos(a) * R * p.orb;
        const y0 = Math.sin(a) * R * p.orb * 0.42;
        const ct = Math.cos(p.tilt + this.phase * 0.14);
        const st = Math.sin(p.tilt + this.phase * 0.14);
        const depth = (Math.sin(a) + 1) * 0.5;
        ctx.beginPath();
        ctx.arc(cx + x0 * ct - y0 * st, cy + x0 * st + y0 * ct, p.sz * (0.65 + depth * 0.55), 0, Math.PI * 2);
        ctx.fillStyle = rgba(p.gold ? this.cur.a : (depth > 0.5 ? this.cur.c : this.cur.p), 0.26 + depth * 0.68);
        ctx.fill();
      }

      // Geometric Rudra EYE aperture
      if (!this.mini) {
        const ew = R * 0.43 * breathe;
        const eh = R * 0.22 * breathe;
        ctx.save();
        ctx.translate(cx, cy);
        ctx.beginPath();
        ctx.moveTo(-ew, 0);
        ctx.quadraticCurveTo(0, -eh * 1.45, ew, 0);
        ctx.quadraticCurveTo(0, eh * 1.45, -ew, 0);
        ctx.closePath();
        ctx.fillStyle = 'rgba(5, 11, 22, 0.72)';
        ctx.fill();
        ctx.strokeStyle = rgba(this.cur.p, 0.88);
        ctx.lineWidth = 1.9;
        ctx.shadowColor = rgba(this.cur.p, 0.8);
        ctx.shadowBlur = 14;
        ctx.stroke();
        ctx.restore();
      }

      // Luminous iris nucleus
      const cr = R * (this.mini ? 0.30 : 0.22) * breathe;
      const g = ctx.createRadialGradient(cx - cr * 0.22, cy - cr * 0.22, cr * 0.06, cx, cy, cr * 1.18);
      g.addColorStop(0, 'rgba(255,255,255,0.98)');
      g.addColorStop(0.32, rgba(this.cur.c, 0.94));
      g.addColorStop(0.72, rgba(this.cur.p, 0.82));
      g.addColorStop(1, rgba(this.cur.s, 0.08));
      ctx.beginPath();
      ctx.arc(cx, cy, cr * 1.18, 0, Math.PI * 2);
      ctx.fillStyle = g;
      ctx.fill();

      // Solar gold apex diamond
      if (!this.mini) {
        const dy = cy - R * 0.46 * breathe;
        ctx.beginPath();
        ctx.moveTo(cx, dy - 6);
        ctx.lineTo(cx + 4.5, dy);
        ctx.lineTo(cx, dy + 6);
        ctx.lineTo(cx - 4.5, dy);
        ctx.closePath();
        ctx.fillStyle = rgba(this.cur.a, 0.92);
        ctx.fill();
      }

      requestAnimationFrame((t2) => this._tick(t2));
    }
  }

  window.RudraOrb = RudraOrb;
})();
