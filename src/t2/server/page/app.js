// T2 화면의 손잡이. **없어도 화면은 그대로 읽힙니다** — 좁히기는 주소,
// 근거는 <details>, 새로 고침은 <noscript> 의 meta refresh 가 대신합니다.
// 이 스크립트는 그걸 매끄럽게 만들 뿐이고, 바깥에서 아무것도 안 받아옵니다.
(function () {
  "use strict";
  var root = document.documentElement;
  root.classList.add("js");
  Array.prototype.forEach.call(document.querySelectorAll(".js-only"), function (el) { el.hidden = false; });

  var PERIOD = (parseInt(document.body.getAttribute("data-refresh"), 10) || 30) * 1000;
  var KEY = "t2.paused";
  var paused = false;
  try { paused = localStorage.getItem(KEY) === "1"; } catch (e) { /* 저장소가 막혀 있어도 됩니다 */ }

  var busy = false, timer = null, lastOk = Date.now(), failed = false;

  function $(sel) { return document.querySelector(sel); }
  function all(sel) { return Array.prototype.slice.call(document.querySelectorAll(sel)); }
  function pad(n) { return (n < 10 ? "0" : "") + n; }
  function clock(d) { return pad(d.getHours()) + ":" + pad(d.getMinutes()) + ":" + pad(d.getSeconds()); }

  // ── 시각 ── 서버는 받은 그대로 찍습니다. 여기서 보는 사람의 시간대로 바꿉니다.
  var zone = "";
  try { zone = Intl.DateTimeFormat().resolvedOptions().timeZone || ""; } catch (e) { /* 몰라도 됩니다 */ }
  function localize() {
    all("time[datetime][data-f]").forEach(function (el) {
      var d = new Date(el.getAttribute("datetime"));
      if (isNaN(d.getTime())) return;
      var text = pad(d.getMonth() + 1) + "-" + pad(d.getDate()) + " " + pad(d.getHours()) + ":" + pad(d.getMinutes());
      if (el.getAttribute("data-f") === "s") text += ":" + pad(d.getSeconds());
      el.textContent = text;
      el.title = el.getAttribute("datetime") + (zone ? " → " + zone : "");
    });
  }

  // ── 동기화 표시 ── 화면이 살아 있는지가 **늘** 보여야 합니다. 멈춘 화면이
  // 멀쩡해 보이면 그게 제일 큰 거짓말입니다.
  function paint() {
    var box = $("#sync"), txt = $("#sync-text"), btn = $("#sync-toggle");
    if (!box) return;
    box.className = "sync" + (failed ? " fail" : paused ? "" : " on");
    if (failed) {
      txt.textContent = "서버 연결 끊김 · 마지막 성공 " + clock(new Date(lastOk));
    } else if (paused) {
      txt.textContent = "자동 갱신 꺼짐 · " + clock(new Date(lastOk));
    } else {
      txt.textContent = "실시간 · " + clock(new Date(lastOk)) + " 갱신";
    }
    btn.textContent = paused ? "자동 갱신 켜기" : "일시정지";
    btn.setAttribute("aria-pressed", paused ? "true" : "false");
  }

  function schedule() {
    clearTimeout(timer);
    if (!paused) timer = setTimeout(refresh, PERIOD);
  }

  // ── 알림 ── 새 장애가 들어오면 탭 제목을 깜빡이고, 켜 두었으면 소리를 냅니다.
  // 브라우저 알림 권한은 https 에서만 되는데 사내 서버는 대개 http 라 쓰지 않습니다.
  var SOUND = "t2.sound", sound = false, audio = null, flashing = null, baseTitle = document.title;
  try { sound = localStorage.getItem(SOUND) === "1"; } catch (e) { /* 없어도 됩니다 */ }
  function counts(body) {
    return { live: +body.getAttribute("data-live") || 0, total: +body.getAttribute("data-total") || 0 };
  }
  var seenCounts = counts(document.body);
  function beep() {
    if (!sound) return;
    try {
      audio = audio || new (window.AudioContext || window.webkitAudioContext)();
      [0, 0.22].forEach(function (at) {
        var o = audio.createOscillator(), g = audio.createGain();
        o.frequency.value = 880; o.type = "sine";
        g.gain.setValueAtTime(0.0001, audio.currentTime + at);
        g.gain.exponentialRampToValueAtTime(0.25, audio.currentTime + at + 0.02);
        g.gain.exponentialRampToValueAtTime(0.0001, audio.currentTime + at + 0.18);
        o.connect(g); g.connect(audio.destination);
        o.start(audio.currentTime + at); o.stop(audio.currentTime + at + 0.2);
      });
    } catch (e) { /* 소리가 막혀 있어도 화면은 그대로입니다 */ }
  }
  function stopFlash() {
    if (flashing) { clearInterval(flashing); flashing = null; document.title = baseTitle; }
    root.removeAttribute("data-alert");
  }
  function flash(n) {
    stopFlash();
    root.setAttribute("data-alert", String(n));
    var on = false;
    flashing = setInterval(function () {
      on = !on;
      document.title = on ? "● 새 장애 " + n + "건" : baseTitle;
    }, 1000);
  }
  function alertIfNew(nextBody) {
    var next = counts(nextBody), grew = 0;
    if (next.live > seenCounts.live) grew = next.live - seenCounts.live;
    else if (next.total > seenCounts.total) grew = next.total - seenCounts.total;
    seenCounts = next;
    if (!grew) return;
    beep();
    flash(grew);
  }
  ["focus", "pointerdown", "keydown"].forEach(function (ev) {
    window.addEventListener(ev, function () { if (!document.hidden) stopFlash(); });
  });
  function paintSound() {
    var b = $("#sound");
    if (!b) return;
    b.textContent = sound ? "알림음 켜짐" : "알림음 꺼짐";
    b.setAttribute("aria-pressed", sound ? "true" : "false");
    b.classList.toggle("on", sound);
  }
  var soundBtn = $("#sound");
  if (soundBtn) {
    soundBtn.addEventListener("click", function () {
      sound = !sound;
      try { localStorage.setItem(SOUND, sound ? "1" : "0"); } catch (e) { /* 없어도 됩니다 */ }
      paintSound();
      if (sound) beep();  // 눌렀을 때 한 번 울려서 소리가 나는지 바로 압니다
    });
  }

  function rowKey(r) { return r.getAttribute("data-row") + "|" + r.getAttribute("data-hits"); }

  function refresh() {
    if (busy) return;
    if (document.hidden) { schedule(); return; }
    busy = true;
    var open = {}, seen = {};
    all("details[open][data-k]").forEach(function (d) { open[d.getAttribute("data-k")] = 1; });
    all("[data-row]").forEach(function (r) { seen[rowKey(r)] = 1; });
    fetch(location.href, { cache: "no-store", headers: { "Accept": "text/html" } })
      .then(function (res) {
        if (!res.ok) throw new Error(String(res.status));
        return res.text();
      })
      .then(function (html) {
        var doc = new DOMParser().parseFromString(html, "text/html");
        ["status", "tabs", "results", "chips", "cats"].forEach(function (id) {
          var now = document.getElementById(id), next = doc.getElementById(id);
          if (now && next) now.replaceWith(document.importNode(next, true));
        });
        // 고르는 칸의 목록(호스트 등)은 바뀔 수 있습니다. 쓰고 있는 칸은 안 건드립니다.
        all("form#filters select").forEach(function (sel) {
          var next = doc.getElementById(sel.id);
          if (next && document.activeElement !== sel) {
            sel.innerHTML = next.innerHTML;
            sel.className = next.className;
          }
        });
        baseTitle = doc.title;
        if (!flashing) document.title = baseTitle;
        alertIfNew(doc.body);
        all("details[data-k]").forEach(function (d) {
          if (open[d.getAttribute("data-k")]) d.open = true;
        });
        all("[data-row]").forEach(function (r) {
          if (!seen[rowKey(r)]) r.classList.add("fresh");
        });
        localize();
        lastOk = Date.now();
        failed = false;
      })
      .catch(function () { failed = true; })
      .then(function () { busy = false; paint(); schedule(); });
  }

  // ── 검색 ── 치는 대로 바로 좁히고, 잠시 멈추면 서버에 다시 묻습니다.
  // 서버가 답의 주인이라 주소에도 그대로 적습니다 — 복사해 넘기면 같은 화면입니다.
  var q = $("#q"), qTimer = null;
  function quick(text) {
    var words = text.toLowerCase().split(/\s+/).filter(Boolean);
    all("[data-search]").forEach(function (r) {
      var hay = r.getAttribute("data-search");
      r.hidden = !words.every(function (w) { return hay.indexOf(w) >= 0; });
    });
  }
  function commit() {
    var url = new URL(location.href);
    if (q.value.trim()) url.searchParams.set("q", q.value.trim());
    else url.searchParams.delete("q");
    history.replaceState(null, "", url.search ? url.pathname + url.search : url.pathname);
    refresh();
  }
  if (q) {
    q.addEventListener("input", function () {
      quick(q.value);
      clearTimeout(qTimer);
      qTimer = setTimeout(commit, 350);
    });
    q.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") { q.value = ""; quick(""); commit(); q.blur(); }
      if (ev.key === "Enter") { ev.preventDefault(); clearTimeout(qTimer); commit(); }
    });
  }

  // 고르면 바로 적용합니다. 적용 버튼은 자바스크립트가 없을 때만 보입니다.
  all("form#filters select").forEach(function (sel) {
    sel.addEventListener("change", function () { sel.form.submit(); });
  });

  // ── 단축키 ── /: 검색, r: 지금 갱신
  document.addEventListener("keydown", function (ev) {
    var tag = (ev.target.tagName || "").toLowerCase();
    if (tag === "input" || tag === "select" || tag === "textarea" || ev.metaKey || ev.ctrlKey || ev.altKey) return;
    if (ev.key === "/" && q) { ev.preventDefault(); q.focus(); q.select(); }
    if (ev.key === "r") { ev.preventDefault(); refresh(); }
  });

  var toggle = $("#sync-toggle");
  if (toggle) {
    toggle.addEventListener("click", function () {
      paused = !paused;
      try { localStorage.setItem(KEY, paused ? "1" : "0"); } catch (e) { /* 없어도 됩니다 */ }
      paint();
      if (paused) clearTimeout(timer); else refresh();
    });
  }
  var now = $("#sync-now");
  if (now) now.addEventListener("click", refresh);

  // 다른 탭에 가 있던 동안 멈춰 있었으면, 돌아오자마자 다시 읽습니다.
  document.addEventListener("visibilitychange", function () {
    if (!document.hidden && !paused && Date.now() - lastOk > PERIOD) refresh();
  });

  localize();
  paint();
  paintSound();
  schedule();
})();
