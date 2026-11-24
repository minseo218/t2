"""화면에 같이 실어 보내는 스크립트. **없어도 화면은 그대로 읽힙니다.**

새로 고침은 `<noscript>` 안의 meta refresh, 검색은 Enter 로 보내는 폼, 창은
`:target` 이 대신합니다. 이 스크립트는 그걸 매끄럽게 할 뿐이고 바깥에서 아무것도
안 받아옵니다 — 같은 주소를 다시 읽는 것 말고는 요청을 안 합니다.

- 자동 새로고침: 페이지를 통째로 다시 띄우지 않고 본문만 갈아 끼웁니다.
  스크롤, 펼친 칸, 고른 탭이 그대로 남습니다. 창이 열려 있거나 칸에 뭘 쓰고
  있으면 그 차례는 건너뜁니다.
- 새 감지: 건수가 늘면 탭 제목이 깜빡이고, 켜 두었으면 소리가 납니다.
- 검색: `/` 로 바로 가고, 치는 대로 표가 좁혀집니다. Enter 는 서버에 묻습니다.
"""

JS = r"""
(function () {
  "use strict";
  var body = document.body;
  var PERIOD = (parseInt(body.getAttribute("data-auto"), 10) || 0) * 1000;
  function all(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }
  function pad(n) { return (n < 10 ? "0" : "") + n; }
  function clock(d) { return pad(d.getHours()) + ":" + pad(d.getMinutes()) + ":" + pad(d.getSeconds()); }
  all("[data-js]").forEach(function (el) { el.hidden = false; });

  // 새 감지
  var SOUND = "t2.sound", sound = false, audio = null, flashing = null, baseTitle = document.title;
  try { sound = localStorage.getItem(SOUND) === "1"; } catch (e) {}
  function counts(b) { return { hot: +b.getAttribute("data-hot") || 0, total: +b.getAttribute("data-total") || 0 }; }
  var seen = counts(body);
  function beep() {
    if (!sound) return;
    try {
      audio = audio || new (window.AudioContext || window.webkitAudioContext)();
      [0, 0.22].forEach(function (at) {
        var o = audio.createOscillator(), g = audio.createGain(), t = audio.currentTime + at;
        o.frequency.value = 880;
        g.gain.setValueAtTime(0.0001, t);
        g.gain.exponentialRampToValueAtTime(0.25, t + 0.02);
        g.gain.exponentialRampToValueAtTime(0.0001, t + 0.18);
        o.connect(g); g.connect(audio.destination);
        o.start(t); o.stop(t + 0.2);
      });
    } catch (e) {}
  }
  function stopFlash() {
    if (flashing) { clearInterval(flashing); flashing = null; }
    document.title = baseTitle;
  }
  function flash(n) {
    stopFlash();
    var on = false;
    flashing = setInterval(function () {
      on = !on;
      document.title = on ? "● 새 감지 " + n + "건" : baseTitle;
    }, 1000);
  }
  ["focus", "pointerdown", "keydown"].forEach(function (ev) {
    window.addEventListener(ev, function () { if (!document.hidden && flashing) stopFlash(); });
  });
  function paintSound() {
    var b = document.getElementById("sound");
    if (!b) return;
    b.textContent = sound ? "알림음 켜짐" : "알림음 꺼짐";
    b.classList.toggle("on", sound);
    b.setAttribute("aria-pressed", sound ? "true" : "false");
  }
  var soundBtn = document.getElementById("sound");
  if (soundBtn) soundBtn.addEventListener("click", function () {
    sound = !sound;
    try { localStorage.setItem(SOUND, sound ? "1" : "0"); } catch (e) {}
    paintSound();
    beep();
  });

  // 자동 새로고침
  var busy = false, timer = null, lastOk = Date.now(), failed = false;
  function paintSync() {
    var s = document.getElementById("sync");
    if (!s || !PERIOD) return;
    s.textContent = failed ? "연결 끊김 · " + clock(new Date(lastOk)) : "갱신 " + clock(new Date(lastOk));
    s.classList.toggle("bad", failed);
  }
  function schedule() { clearTimeout(timer); if (PERIOD) timer = setTimeout(refresh, PERIOD); }
  function modalOpen() {
    var h = location.hash;
    return h && h !== "#_" && h !== "#" && document.getElementById(h.slice(1)) &&
      document.getElementById(h.slice(1)).classList.contains("modal");
  }
  function typing() {
    var a = document.activeElement, tag = a && (a.tagName || "").toLowerCase();
    return tag === "input" || tag === "textarea" || tag === "select";
  }
  function refresh() {
    if (busy) return;
    if (document.hidden || modalOpen() || typing()) { schedule(); return; }
    busy = true;
    var open = all("main details").map(function (d) { return d.open; });
    var checked = all("main input[type=radio]:checked").map(function (r) { return r.id; });
    var y = window.scrollY, q = document.getElementById("q"), text = q ? q.value : "";
    fetch(location.href, { cache: "no-store", headers: { "Accept": "text/html" } })
      .then(function (res) { if (!res.ok) throw new Error(String(res.status)); return res.text(); })
      .then(function (html) {
        var doc = new DOMParser().parseFromString(html, "text/html");
        ["main", ".side nav", ".side .foot", ".clock"].forEach(function (sel) {
          var now = document.querySelector(sel), next = doc.querySelector(sel);
          if (now && next) now.innerHTML = next.innerHTML;
        });
        var dets = all("main details");
        if (dets.length === open.length) dets.forEach(function (d, i) { d.open = open[i]; });
        checked.forEach(function (id) { var r = document.getElementById(id); if (r) r.checked = true; });
        all("[data-js]").forEach(function (el) { el.hidden = false; });
        var nq = document.getElementById("q");
        if (nq && text) { nq.value = text; quick(text); }
        bindSearch();
        window.scrollTo(0, y);
        baseTitle = doc.title;
        if (!flashing) document.title = baseTitle;
        var next = counts(doc.body), grew = Math.max(next.hot - seen.hot, 0) || Math.max(next.total - seen.total, 0);
        seen = next;
        body.setAttribute("data-hot", next.hot);
        body.setAttribute("data-total", next.total);
        if (grew) { beep(); flash(grew); }
        lastOk = Date.now(); failed = false;
      })
      .catch(function () { failed = true; })
      .then(function () { busy = false; paintSync(); schedule(); });
  }
  document.addEventListener("visibilitychange", function () {
    if (!document.hidden && PERIOD && Date.now() - lastOk > PERIOD) refresh();
  });

  // 검색
  function quick(text) {
    var words = text.toLowerCase().split(/\s+/).filter(Boolean);
    all("[data-search]").forEach(function (r) {
      var hay = r.getAttribute("data-search");
      r.hidden = !words.every(function (w) { return hay.indexOf(w) >= 0; });
    });
    all("tr.grp").forEach(function (g) {
      var n = g.nextElementSibling, any = false;
      while (n && !n.classList.contains("grp")) { if (!n.hidden) any = true; n = n.nextElementSibling; }
      g.hidden = !any;
    });
  }
  function bindSearch() {
    var q = document.getElementById("q");
    if (!q || q.getAttribute("data-bound")) return;
    q.setAttribute("data-bound", "1");
    q.addEventListener("input", function () { quick(q.value); });
    q.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") { q.value = ""; quick(""); q.blur(); }
    });
  }
  bindSearch();
  document.addEventListener("keydown", function (ev) {
    if (typing() || ev.metaKey || ev.ctrlKey || ev.altKey) return;
    var q = document.getElementById("q");
    if (ev.key === "/" && q) { ev.preventDefault(); q.focus(); q.select(); }
  });

  paintSound();
  paintSync();
  schedule();
})();
"""
