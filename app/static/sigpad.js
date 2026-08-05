(function () {
  var canvas = document.getElementById('pad');
  if (!canvas) return;

  var form = document.getElementById('sign-form');
  var hint = document.getElementById('pad-hint');
  var clearBtn = document.getElementById('pad-clear');
  var nameInput = document.getElementById('student_name');
  var ctx = canvas.getContext('2d');

  var strokes = [];
  var current = null;
  var startedAt = 0;
  var cssW = 0;
  var cssH = 0;

  // A DPR-aware backing store. Without this the signature renders as blurry
  // crayon on every phone made in the last decade.
  function size() {
    var dpr = window.devicePixelRatio || 1;
    var rect = canvas.getBoundingClientRect();
    cssW = Math.round(rect.width);
    cssH = Math.round(rect.height);
    canvas.width = cssW * dpr;
    canvas.height = cssH * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.lineWidth = 2.2;
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    ctx.strokeStyle = '#17181c';
    redraw();
  }

  function redraw() {
    ctx.clearRect(0, 0, cssW, cssH);
    strokes.forEach(function (stroke) {
      if (stroke.length === 1) {
        ctx.beginPath();
        ctx.arc(stroke[0][0], stroke[0][1], 1.1, 0, Math.PI * 2);
        ctx.fillStyle = '#17181c';
        ctx.fill();
        return;
      }
      ctx.beginPath();
      ctx.moveTo(stroke[0][0], stroke[0][1]);
      for (var i = 1; i < stroke.length; i++) ctx.lineTo(stroke[i][0], stroke[i][1]);
      ctx.stroke();
    });
    if (hint) hint.classList.toggle('hidden', strokes.length > 0);
  }

  function point(event) {
    var rect = canvas.getBoundingClientRect();
    return [
      Math.round((event.clientX - rect.left) * 10) / 10,
      Math.round((event.clientY - rect.top) * 10) / 10,
      Date.now() - startedAt
    ];
  }

  canvas.addEventListener('pointerdown', function (event) {
    event.preventDefault();
    canvas.setPointerCapture(event.pointerId);
    if (!startedAt) startedAt = Date.now();
    current = [point(event)];
    strokes.push(current);
    redraw();
  });

  canvas.addEventListener('pointermove', function (event) {
    if (!current) return;
    event.preventDefault();
    var p = point(event);
    var last = current[current.length - 1];
    // Drop sub-pixel jitter so the stored stroke stays small.
    if (Math.abs(p[0] - last[0]) < 0.8 && Math.abs(p[1] - last[1]) < 0.8) return;
    current.push(p);
    ctx.beginPath();
    ctx.moveTo(last[0], last[1]);
    ctx.lineTo(p[0], p[1]);
    ctx.stroke();
  });

  function endStroke(event) {
    if (!current) return;
    if (event && event.pointerId !== undefined && canvas.hasPointerCapture(event.pointerId)) {
      canvas.releasePointerCapture(event.pointerId);
    }
    current = null;
  }
  canvas.addEventListener('pointerup', endStroke);
  canvas.addEventListener('pointercancel', endStroke);
  canvas.addEventListener('pointerleave', endStroke);

  if (clearBtn) {
    clearBtn.addEventListener('click', function () {
      strokes = [];
      current = null;
      startedAt = 0;
      redraw();
    });
  }

  // Returning students on the same device shouldn't retype their name.
  if (nameInput && form && form.dataset.remember === '1') {
    try {
      var saved = window.localStorage.getItem('idc_student_name');
      if (saved && !nameInput.value) nameInput.value = saved;
    } catch (e) { /* private mode */ }
  }

  if (form) {
    form.addEventListener('submit', function (event) {
      var points = strokes.reduce(function (total, s) { return total + s.length; }, 0);
      if (points < 4) {
        event.preventDefault();
        canvas.focus();
        canvas.style.borderColor = '#a8501c';
        setTimeout(function () { canvas.style.borderColor = ''; }, 1600);
        return;
      }
      document.getElementById('strokes').value = JSON.stringify(strokes);
      document.getElementById('pad_w').value = cssW;
      document.getElementById('pad_h').value = cssH;
      document.getElementById('draw_ms').value = startedAt ? Date.now() - startedAt : 0;
      if (nameInput && form.dataset.remember === '1') {
        try { window.localStorage.setItem('idc_student_name', nameInput.value.trim()); } catch (e) {}
      }
      var button = form.querySelector('button[type=submit]');
      if (button) { button.disabled = true; button.textContent = 'Sending…'; }
    });
  }

  window.addEventListener('resize', function () {
    var previous = cssW;
    var rect = canvas.getBoundingClientRect();
    if (Math.round(rect.width) === previous) return;
    // Keep the drawing proportional if the viewport changes mid-signature.
    var scale = rect.width / (previous || rect.width);
    strokes = strokes.map(function (s) {
      return s.map(function (p) { return [p[0] * scale, p[1] * scale, p[2]]; });
    });
    size();
  });

  size();
})();
