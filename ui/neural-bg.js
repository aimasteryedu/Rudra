/**
 * RudraNeuralBG — Subtle interactive 60fps neural constellation canvas.
 * Reacts softly to cursor movement with synaptic links and quantum drift.
 */
(function () {
  const prefersReduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (prefersReduced) return;

  const canvas = document.createElement('canvas');
  canvas.id = 'neural-bg';
  canvas.setAttribute('aria-hidden', 'true');
  Object.assign(canvas.style, {
    position: 'fixed',
    inset: '0',
    width: '100vw',
    height: '100vh',
    pointerEvents: 'none',
    zIndex: '0',
    opacity: '0.62',
  });
  document.body.prepend(canvas);

  const ctx = canvas.getContext('2d');
  let w = 0, h = 0, dpr = 1;
  const mouse = { x: -9999, y: -9999 };
  const NODE_COUNT = window.innerWidth < 760 ? 28 : 54;
  const LINK_DIST = window.innerWidth < 760 ? 110 : 145;

  const nodes = Array.from({ length: NODE_COUNT }, (_, i) => ({
    x: Math.random() * window.innerWidth,
    y: Math.random() * window.innerHeight,
    vx: (Math.random() - 0.5) * 0.28,
    vy: (Math.random() - 0.5) * 0.28,
    r: 1.1 + (i % 3) * 0.55,
    gold: i % 9 === 0,
    phase: Math.random() * Math.PI * 2,
  }));

  function resize() {
    dpr = Math.min(window.devicePixelRatio || 1, 1.75);
    w = window.innerWidth;
    h = window.innerHeight;
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  resize();
  window.addEventListener('resize', resize);
  window.addEventListener('pointermove', (e) => { mouse.x = e.clientX; mouse.y = e.clientY; }, { passive: true });
  window.addEventListener('pointerleave', () => { mouse.x = -9999; mouse.y = -9999; });

  function tick() {
    ctx.clearRect(0, 0, w, h);
    for (let i = 0; i < nodes.length; i++) {
      const a = nodes[i];
      a.x += a.vx;
      a.y += a.vy;
      a.phase += 0.015;
      if (a.x < -10) a.x = w + 10;
      if (a.x > w + 10) a.x = -10;
      if (a.y < -10) a.y = h + 10;
      if (a.y > h + 10) a.y = -10;

      // Cursor gentle repulsion/attraction glow
      const mdx = mouse.x - a.x;
      const mdy = mouse.y - a.y;
      const mdist = Math.hypot(mdx, mdy);
      if (mdist < 190 && mdist > 1) {
        const alpha = (1 - mdist / 190) * 0.24;
        ctx.beginPath();
        ctx.moveTo(a.x, a.y);
        ctx.lineTo(mouse.x, mouse.y);
        ctx.strokeStyle = a.gold ? `rgba(251, 191, 36, ${alpha.toFixed(3)})` : `rgba(56, 232, 255, ${alpha.toFixed(3)})`;
        ctx.lineWidth = 0.85;
        ctx.stroke();
      }

      for (let j = i + 1; j < nodes.length; j++) {
        const b = nodes[j];
        const dx = a.x - b.x;
        const dy = a.y - b.y;
        const d = Math.hypot(dx, dy);
        if (d < LINK_DIST) {
          const alpha = (1 - d / LINK_DIST) * 0.13;
          ctx.beginPath();
          ctx.moveTo(a.x, a.y);
          ctx.lineTo(b.x, b.y);
          ctx.strokeStyle = (a.gold || b.gold)
            ? `rgba(251, 191, 36, ${(alpha * 0.85).toFixed(3)})`
            : `rgba(56, 232, 255, ${alpha.toFixed(3)})`;
          ctx.lineWidth = 0.7;
          ctx.stroke();
        }
      }

      const pulse = 0.6 + 0.4 * Math.sin(a.phase);
      ctx.beginPath();
      ctx.arc(a.x, a.y, a.r * (0.85 + pulse * 0.25), 0, Math.PI * 2);
      ctx.fillStyle = a.gold
        ? `rgba(251, 191, 36, ${(0.36 + pulse * 0.36).toFixed(3)})`
        : `rgba(90, 234, 255, ${(0.28 + pulse * 0.38).toFixed(3)})`;
      ctx.fill();
    }
    requestAnimationFrame(tick);
  }
  requestAnimationFrame(tick);
})();
