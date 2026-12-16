/* IndexWatch front-end helpers. No libraries. */
(function () {
  var doc = document;

  /* column help: hover, focus or tap a heading with data-tip (text comes from window.TIPS) */
  var tip = doc.getElementById('tip'), cur = null;
  function tipText(el) { var k = el.getAttribute('data-tip'); return (window.TIPS && window.TIPS[k]) || k; }
  function show(el) {
    if (!tip) return;
    cur = el; tip.textContent = tipText(el); tip.hidden = false;
    var r = el.getBoundingClientRect(), w = tip.offsetWidth, h = tip.offsetHeight, vw = doc.documentElement.clientWidth;
    var left = Math.min(Math.max(8, r.left + r.width / 2 - w / 2), vw - w - 8);
    var top = r.bottom + 8; if (top + h > window.innerHeight - 8) top = Math.max(8, r.top - h - 8);
    tip.style.left = left + 'px'; tip.style.top = top + 'px'; el.setAttribute('aria-describedby', 'tip');
  }
  function hide() { if (cur) { cur.removeAttribute('aria-describedby'); cur = null; } if (tip) tip.hidden = true; }
  doc.addEventListener('mouseover', function (e) { var el = e.target.closest('[data-tip]'); if (el) show(el); else if (cur) hide(); });
  doc.addEventListener('mouseout', function (e) { if (!e.relatedTarget) hide(); });
  doc.addEventListener('focusin', function (e) { var el = e.target.closest('[data-tip]'); if (el) show(el); });
  doc.addEventListener('focusout', hide);
  doc.addEventListener('keydown', function (e) { if (e.key === 'Escape') hide(); });
  window.addEventListener('scroll', hide, true);

  doc.addEventListener('click', function (e) {
    var el = e.target.closest('[data-tip]'); if (el) show(el); else hide();

    /* light / dark toggle: remembers the choice in this browser */
    var tg = e.target.closest('[data-theme-toggle]');
    if (tg) {
      var root = doc.documentElement, now = root.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
      root.setAttribute('data-theme', now);
      try { localStorage.setItem('iw-theme', now); } catch (x) {}
    }

    /* copy the text of an input: <button data-copy="input-id"> */
    var cp = e.target.closest('[data-copy]');
    if (cp) {
      var inp = doc.getElementById(cp.getAttribute('data-copy'));
      if (inp) {
        inp.select();
        try { navigator.clipboard.writeText(inp.value); } catch (x) { try { doc.execCommand('copy'); } catch (y) {} }
        var lab = cp.querySelector('span') || cp, old = lab.textContent;
        lab.textContent = 'Copied'; setTimeout(function () { lab.textContent = old; }, 1500);
      }
    }

    /* show / hide a password field: <button data-toggle-pw="input-id"> */
    var pw = e.target.closest('[data-toggle-pw]');
    if (pw) {
      var f = doc.getElementById(pw.getAttribute('data-toggle-pw'));
      if (f) {
        var showing = f.type === 'text';
        f.type = showing ? 'password' : 'text';
        pw.setAttribute('aria-label', showing ? 'Show password' : 'Hide password');
        pw.querySelectorAll('.ic-eye').forEach(function (n) { n.classList.toggle('hide', !showing); });
        pw.querySelectorAll('.ic-eyeoff').forEach(function (n) { n.classList.toggle('hide', showing); });
      }
    }
  });

  /* settings: the list on the left switches sections. "All settings" shows every section; with no script, everything is shown */
  var root = doc.getElementById('settings-root');
  if (root) {
    var tabs = [].slice.call(root.querySelectorAll('.sec-index a[data-tab]')), panels = [].slice.call(root.querySelectorAll('.tabpanel')), flash = doc.getElementById('flash');
    var known = function (n) { return tabs.some(function (a) { return a.getAttribute('data-tab') === n; }); };
    var select = function (name) {
      if (!known(name)) name = 'checks';
      tabs.forEach(function (a) {
        var on = a.getAttribute('data-tab') === name;
        a.classList.toggle('on', on);
        if (on) a.setAttribute('aria-current', 'true'); else a.removeAttribute('aria-current');
      });
      panels.forEach(function (p) { p.hidden = !(name === 'all' || p.getAttribute('data-tab') === name); });
      return name;
    };
    var current = 'checks';
    var _select = select; select = function (n) { current = _select(n); return current; };
    /* a form submitted from the All settings view returns there */
    root.addEventListener('submit', function (e) {
      var f = e.target, v = f.querySelector('input[name=view]');
      if (!v) { v = doc.createElement('input'); v.type = 'hidden'; v.name = 'view'; f.appendChild(v); }
      v.value = current === 'all' ? 'all' : '';
    });
    root.classList.add('tabs-on');
    select(root.getAttribute('data-start') || location.hash.slice(1) || 'checks');
    tabs.forEach(function (a) {
      a.addEventListener('click', function (e) {
        e.preventDefault();
        var n = select(a.getAttribute('data-tab'));
        if (flash) flash.hidden = true;
        try { history.pushState(null, '', '#' + n); } catch (x) {}
      });
    });
    window.addEventListener('popstate', function () { select(location.hash.slice(1) || 'checks'); });
  }

  /* setup guide: timezone from the browser, and a live "webhook received" check */
  var wtz = doc.getElementById('wiz-tz');
  if (wtz && wtz.getAttribute('data-detect') === '1') {
    try {
      var z = Intl.DateTimeFormat().resolvedOptions().timeZone, opts = [].slice.call(doc.querySelectorAll('#zones option'));
      if (z && opts.some(function (o) { return o.value === z; })) { wtz.value = z; var wn = doc.getElementById('wiz-tz-note'); if (wn) wn.hidden = false; }
    } catch (e) {}
  }
  var hooks = doc.getElementById('wiz-hooks');
  if (hooks && window.fetch) {
    var polls = 0;
    var tick = function () {
      polls++;
      fetch('/wizard/status.json', { credentials: 'same-origin' }).then(function (r) { return r.ok ? r.json() : null; }).then(function (d) {
        if (!d) return;
        [].slice.call(hooks.querySelectorAll('.hook')).forEach(function (h) {
          var s = d[h.getAttribute('data-slot')], p = h.querySelector('.hook-status');
          if (s && s.seen && p && !p.classList.contains('got')) {
            p.classList.add('got');
            p.innerHTML = '';
            var ic = doc.querySelector('#i-ok') ? '<svg class="ic ic-ok ic18" aria-hidden="true" focusable="false"><use href="#i-ok"/></svg>' : '';
            p.insertAdjacentHTML('beforeend', ic + '<span></span>');
            p.querySelector('span').textContent = 'Received at ' + s.local + '.';
          }
        });
      }).catch(function () {});
      if (polls < 200) setTimeout(tick, 3000);
    };
    setTimeout(tick, 3000);
  }
})();

/* demo: forms that would save something are blocked by the server; explain it on the spot instead */
(function () {
  if (!document.body.hasAttribute('data-demo')) return;
  document.addEventListener('submit', function (e) {
    var f = e.target;
    if (!f || (f.getAttribute('method') || 'get').toLowerCase() !== 'post') return;
    e.preventDefault();
    var b = document.getElementById('demo-banner');
    if (!b) return;
    b.classList.add('flash');
    b.scrollIntoView({ block: 'nearest' });
    setTimeout(function () { b.classList.remove('flash'); }, 1600);
  }, true);
})();

/* update notice: "Hide" is remembered in this browser for that version only (a newer version shows it again) */
(function () {
  var b = document.getElementById('update-banner'); if (!b) return;
  var v = b.getAttribute('data-version');
  try { if (localStorage.getItem('iw-update-hidden') === v) { b.hidden = true; return; } } catch (e) {}
  var x = document.getElementById('update-dismiss');
  if (x) x.addEventListener('click', function () { b.hidden = true; try { localStorage.setItem('iw-update-hidden', v); } catch (e) {} });
})();

/* Settings, Pricing: a lifetime subscription has no months to enter */
(function () {
  [].forEach.call(document.querySelectorAll('input[data-life]'), function (c) {
    var m = document.querySelector('input[data-months="' + c.getAttribute('data-life') + '"]');
    if (!m) return;
    c.addEventListener('change', function () { m.style.visibility = c.checked ? 'hidden' : ''; });
  });
})();

/* grab page: "Run check again" asks first; "Show all" reveals the rest of a check's results in place */
(function () {
  document.addEventListener('submit', function (e) {
    var f = e.target, msg = f && f.getAttribute && f.getAttribute('data-confirm');
    if (msg && !window.confirm(msg)) e.preventDefault();
  });
  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('[data-show-more]');
    if (!a) return;
    var sec = a.closest('section');
    if (!sec) return;
    e.preventDefault();
    [].forEach.call(sec.querySelectorAll('tr.more'), function (r) { r.hidden = false; });
    a.parentNode.hidden = true;
  });
})();

/* Grabs page: the saved views menu closes on a click outside it or on Escape */
(function () {
  function closeAll(except) {
    [].forEach.call(document.querySelectorAll('details.vmenu[open]'), function (d) { if (d !== except) d.open = false; });
  }
  document.addEventListener('click', function (e) { closeAll(e.target.closest && e.target.closest('details.vmenu')); });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') closeAll(null); });
})();
