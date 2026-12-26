(function () {
  "use strict";
  var APP_VERSION = "6.0.0";
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  var BT = "\x60";
  var state = { tab: "chat", busy: false, ctrl: null, settings: null, meta: null, bodyTimer: null, memories: [], logsFor: null, conv: null, convTitle: "", attachments: [], threadsOpen: false };

  // ---------- utils
  function esc(s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
  function api(path, opts) {
    opts = opts || {};
    var init = { method: opts.method || "GET", headers: {} };
    if (opts.body !== undefined) { init.headers["Content-Type"] = "application/json"; init.body = JSON.stringify(opts.body); }
    return fetch(path, init).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) {
        if (!r.ok) throw new Error(j.error || ("HTTP " + r.status));
        return j;
      });
    });
  }
  var toastT;
  function toast(msg) { var t = $("#toast"); t.textContent = msg; t.classList.add("show"); clearTimeout(toastT); toastT = setTimeout(function () { t.classList.remove("show"); }, 2200); }
  function pctClass(p) { return p >= 90 ? "bad" : p >= 75 ? "warn" : ""; }
  function svg(path) { return '<svg viewBox="0 0 24 24">' + path + "</svg>"; }
  var ICON_CHEV = svg('<path d="m9 6 6 6-6 6"/>');
  var ICON_SKILL = svg('<path d="M12 3 14.5 9 21 9.5 16 14l1.5 6.5L12 17l-5.5 3.5L8 14 3 9.5 9.5 9z"/>');
  var ICON_CTX = svg('<path d="M6 2.5h8l4 4V21.5H6z"/><path d="M14 2.5v4h4M9 12h6M9 16h6"/>');
  var ICON_BOLT = svg('<path d="M13 2 4 14h7l-1 8 9-12h-7z"/>');
  var ICON_FLAME = svg('<path d="M12 2c1 3.5 5 5.5 5 11a5 5 0 0 1-10 0c0-2.6 1.3-4.3 2.6-5.6.2 1.7.9 2.8 2 3.4C11.4 8 11 5 12 2z"/>');

  // ---------- keyboard-safe layout for iOS Safari
  // v2.3.5: #app is pinned edge to edge (top/bottom 0) and only switches to an explicit pixel height while the
  // on-screen keyboard is really open. iOS Home Screen apps can report a short visualViewport at rest.
  var vv = window.visualViewport, rootEl = document.documentElement;
  var isStandalone = window.navigator.standalone === true || !!(window.matchMedia && window.matchMedia("(display-mode: standalone)").matches);
  rootEl.classList.toggle("standalone", isStandalone);
  function insetPx(side) {
    var p = document.createElement("div");
    p.style.cssText = "position:fixed;left:0;top:0;visibility:hidden;pointer-events:none;padding-top:env(safe-area-inset-" + side + ",0px)";
    document.body.appendChild(p);
    var v = parseFloat(getComputedStyle(p).paddingTop) || 0;
    p.parentNode.removeChild(p);
    return v;
  }
  // iOS 26.5+/27 Home Screen apps (WebKit bug 301994): the web view stops ~62px above the physical screen bottom and
  // the system paints that strip, home indicator included. The reported bottom safe-area inset would then add a second
  // band of dead space under the tab bar, so drop it in that case only. Everywhere else nothing changes.
  var lastGapKey = "";
  function fixStandaloneGap() {
    var iw = window.innerWidth, ih = window.innerHeight, sw = screen.width, sh = screen.height;
    var vvNote = vv ? Math.round(vv.height) : Math.round(ih || 0);
    var key = iw + "x" + ih + ":" + sw + "x" + sh + ":vv" + vvNote;
    if (key === lastGapKey) return;
    lastGapKey = key;
    rootEl.style.removeProperty("--sb");
    var portrait = ih >= iw;
    var phys = portrait ? Math.max(sw, sh) : Math.min(sw, sh);
    var gap = Math.round(phys - ih), st = insetPx("top"), sb = insetPx("bottom");
    var lift = isStandalone && st > 0 && sb > 0 && gap >= 20 && gap < 200;
    rootEl.classList.toggle("ios-gap", lift);
    if (lift) rootEl.style.setProperty("--sb", "0px");
    var dn = document.getElementById("displayNote");
    if (dn) dn.textContent = "Display: screen " + sw + "×" + sh + " · view " + iw + "×" + ih + " · safe area " + Math.round(st) + "/" + Math.round(sb) + (isStandalone ? " · Home Screen app" : " · browser") + (lift ? " · iOS bottom-gap fix on" : "") + " · vv " + vvNote;
  }
  var maxVH = Math.round(window.innerHeight || 0);
  var lastOrient = (window.innerWidth > window.innerHeight) ? "L" : "P";
  function resetMaxVH() {
    var curOrient = (window.innerWidth > window.innerHeight) ? "L" : "P";
    if (curOrient !== lastOrient) { lastOrient = curOrient; maxVH = Math.round(window.innerHeight || 0); }
    else if (window.innerHeight > maxVH) { maxVH = Math.round(window.innerHeight); }
  }
  function healViewportShrink() {
    var typing = !!(document.activeElement && /TEXTAREA|INPUT|SELECT/.test(document.activeElement.tagName));
    if (typing) return;
    if (maxVH > 0 && window.innerHeight < maxVH - 80) {
      var app = $("#app"), cs = $("#chatScroll"), prevTop = cs ? cs.scrollTop : 0;
      if (!app) return;
      app.style.display = "none";
      void app.offsetHeight;
      app.style.display = "";
      if (cs) {
        if (stick) { autoScrollUntil = Date.now() + 350; cs.scrollTop = cs.scrollHeight; }
        else { cs.scrollTop = prevTop; }
      }
      try { window.scrollTo(0, 0); } catch (e) {}
    }
  }
  // v2.5.1: keyboard detection compares the visual viewport against the tallest height seen in this orientation.
  // Chrome iOS can shrink window.innerHeight AND visualViewport.height together, so comparing vv.height with
  // window.innerHeight alone missed the keyboard and left #app at 100dvh (which never shrinks for the keyboard).
  var kbWasOpen = false;
  function fit() {
    resetMaxVH();
    var vvH = vv ? Math.round(vv.height) : Math.round(window.innerHeight || 0);
    var winH = Math.round(window.innerHeight || 0);
    var refH = Math.max(winH, maxVH);
    var kb = vvH > 0 && (vvH < refH - 100);
    var typing = !!(document.activeElement && /TEXTAREA|INPUT/.test(document.activeElement.tagName));
    var kbOpen = kb && typing;
    if (kbOpen) {
      rootEl.style.setProperty("--app-height", vvH + "px");
      rootEl.style.setProperty("--app-h", vvH + "px");
      if (vv && vv.offsetTop > 0) {
        rootEl.style.setProperty("--app-top", Math.round(vv.offsetTop) + "px");
        try { window.scrollTo(0, 0); } catch (e) {}
      } else {
        rootEl.style.setProperty("--app-top", "0px");
      }
    } else {
      rootEl.style.removeProperty("--app-height");
      rootEl.style.removeProperty("--app-h");
      rootEl.style.removeProperty("--app-top");
    }
    document.body.classList.toggle("kb", kbOpen);
    fixStandaloneGap();
    // Keep chat pinned to bottom across BOTH keyboard open and keyboard close (iOS Chrome clamps scrollTop on close).
    if (state.tab === "chat" && (
      (kbOpen && document.activeElement && document.activeElement.id === "input" && (!kbWasOpen || stick)) ||
      (!kbOpen && kbWasOpen && stick) ||
      (stick && state.busy)
    )) {
      autoScrollUntil = Date.now() + 450;
      var cs = $("#chatScroll");
      if (cs) {
        cs.scrollTop = cs.scrollHeight;
        requestAnimationFrame(function () { if (stick) cs.scrollTop = cs.scrollHeight; });
      }
    }
    kbWasOpen = kbOpen;
  }
  var fitRaf = 0;
  function fitSoon() { if (!fitRaf) fitRaf = requestAnimationFrame(function () { fitRaf = 0; fit(); }); }
  if (vv) {
    vv.addEventListener("resize", fitSoon);
    vv.addEventListener("scroll", function () { try { window.scrollTo(0, 0); } catch (e) {} fitSoon(); });
  }
  window.addEventListener("resize", fitSoon);
  window.addEventListener("orientationchange", function () { lastOrient = ""; setTimeout(function () { resetMaxVH(); fit(); }, 250); });
  document.addEventListener("focusin", function () { try { window.scrollTo(0, 0); } catch (e) {} setTimeout(fit, 50); setTimeout(fit, 180); setTimeout(fit, 360); });
  document.addEventListener("focusout", function () { setTimeout(function () { fit(); healViewportShrink(); }, 150); });
  document.addEventListener("visibilitychange", function () { if (!document.hidden) setTimeout(function () { fit(); healViewportShrink(); }, 120); });
  fit();

  // ---------- markdown
  function inline(s) {
    var codes = [];
    s = s.replace(new RegExp(BT + "([^" + BT + "]+)" + BT, "g"), function (_, c) { codes.push(c); return "\u0000" + (codes.length - 1) + "\u0000"; });
    s = esc(s);
    s = s.replace(/\*\*([^*]+?)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/(^|[^*\w])\*([^*\n]+?)\*(?!\w)/g, "$1<em>$2</em>");
    s = s.replace(/(^|[^_\w])_([^_\n]+?)_(?!\w)/g, "$1<em>$2</em>");
    s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
    s = s.replace(/\u0000(\d+)\u0000/g, function (_, i) { return "<code>" + esc(codes[+i]) + "</code>"; });
    return s;
  }
  var LANG_LABEL = { js: "JavaScript", javascript: "JavaScript", ts: "TypeScript", typescript: "TypeScript", py: "Python", python: "Python", sh: "Shell", bash: "Bash", shell: "Shell", zsh: "Shell", json: "JSON", html: "HTML", css: "CSS", md: "Markdown", markdown: "Markdown", sql: "SQL", yaml: "YAML", yml: "YAML", xml: "XML", c: "C", cpp: "C++", "c++": "C++", cs: "C#", java: "Java", go: "Go", rs: "Rust", rust: "Rust", ps1: "PowerShell", powershell: "PowerShell", dockerfile: "Dockerfile", txt: "Text", text: "Text", diff: "Diff" };
  function isTableSep(l) { return /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$/.test(l) || /^\s*\|\s*:?-{2,}:?\s*\|\s*$/.test(l); }
  function splitRow(l) {
    var t = l.trim().replace(/^\|/, "").replace(/\|$/, ""), cells = [], cur = "", inCode = false;
    for (var k = 0; k < t.length; k++) {
      var ch = t[k];
      if (ch === BT) inCode = !inCode;
      if (ch === "\\" && t[k + 1] === "|") { cur += "|"; k++; continue; }
      if (ch === "|" && !inCode) { cells.push(cur); cur = ""; continue; }
      cur += ch;
    }
    cells.push(cur);
    return cells;
  }
  function md(src) {
    var lines = String(src || "").replace(/\r/g, "").split("\n");
    var out = [], i = 0, para = [], list = null;
    function flushPara() { if (para.length) { out.push("<p>" + para.map(inline).join("<br>") + "</p>"); para = []; } }
    function flushList() { if (list) { out.push("<" + list.t + ">" + list.items.map(function (x) { return "<li>" + inline(x) + "</li>"; }).join("") + "</" + list.t + ">"); list = null; } }
    var fence = new RegExp("^\\s*(" + BT + BT + BT + "|~~~)\\s*([\\w+-]*)\\s*$");
    while (i < lines.length) {
      var l = lines[i], m;
      if ((m = l.match(fence))) {
        flushPara(); flushList();
        var mark = m[1], lang = m[2] || "", buf = [];
        i++;
        while (i < lines.length && !(new RegExp("^\\s*" + (mark === "~~~" ? "~~~" : BT + BT + BT) + "\\s*$").test(lines[i]))) { buf.push(lines[i]); i++; }
        i++;
        out.push('<div class="code"><div class="code-h"><span class="code-lang">' + esc(LANG_LABEL[lang.toLowerCase()] || lang || "text") + '</span><button type="button" class="copy" aria-label="Copy code">' + ICON_COPY + "<span>Copy</span></button></div><pre><code>" + esc(buf.join("\n")) + "</code></pre></div>");
        continue;
      }
      if (/^\s*$/.test(l)) { flushPara(); flushList(); i++; continue; }
      if ((m = l.match(/^(#{1,3})\s+(.*)$/))) { flushPara(); flushList(); out.push("<h" + m[1].length + ">" + inline(m[2]) + "</h" + m[1].length + ">"); i++; continue; }
      if (/^\s*([-*_])\s*\1\s*\1\s*$/.test(l)) { flushPara(); flushList(); out.push("<hr>"); i++; continue; }
      if ((m = l.match(/^\s*>\s?(.*)$/))) {
        flushPara(); flushList();
        var q = [m[1]]; i++;
        while (i < lines.length && (m = lines[i].match(/^\s*>\s?(.*)$/))) { q.push(m[1]); i++; }
        out.push("<blockquote>" + q.map(function (x) { return x.trim() ? inline(x) : ""; }).join("<br>") + "</blockquote>");
        continue;
      }
      if (l.indexOf("|") >= 0 && i + 1 < lines.length && isTableSep(lines[i + 1]) && /\|/.test(l)) {
        flushPara(); flushList();
        var aligns = splitRow(lines[i + 1]).map(function (c) { c = c.trim(); return /^:-+:$/.test(c) ? "center" : /^-+:$/.test(c) ? "right" : /^:-+$/.test(c) ? "left" : ""; });
        var heads = splitRow(l), rows = [];
        i += 2;
        while (i < lines.length && lines[i].trim() && lines[i].indexOf("|") >= 0) { rows.push(splitRow(lines[i])); i++; }
        var cell = function (tag, txt, k) { return "<" + tag + (aligns[k] ? ' style="text-align:' + aligns[k] + '"' : "") + ">" + inline(txt.trim()) + "</" + tag + ">"; };
        out.push('<div class="tbl-wrap"><table><thead><tr>' + heads.map(function (h, k) { return cell("th", h, k); }).join("") + "</tr></thead><tbody>" +
          rows.map(function (r) { return "<tr>" + heads.map(function (_, k) { return cell("td", r[k] == null ? "" : r[k], k); }).join("") + "</tr>"; }).join("") + "</tbody></table></div>");
        continue;
      }
      if ((m = l.match(/^\s*[-*+•]\s+(.*)$/))) { flushPara(); if (!list || list.t !== "ul") { flushList(); list = { t: "ul", items: [] }; } list.items.push(m[1]); i++; continue; }
      if ((m = l.match(/^\s*\d+[.)]\s+(.*)$/))) { flushPara(); if (!list || list.t !== "ol") { flushList(); list = { t: "ol", items: [] }; } list.items.push(m[1]); i++; continue; }
      if (list && /^\s{2,}\S/.test(l)) { list.items[list.items.length - 1] += " " + l.trim(); i++; continue; }
      flushList(); para.push(l); i++;
    }
    flushPara(); flushList();
    return out.join("");
  }
  document.addEventListener("click", function (e) {
    var b = e.target.closest(".copy");
    if (b) {
      var code = b.closest(".code").querySelector("code").textContent;
      copyText(code).then(function (ok) { if (ok) { flashCopied(b); toast("Code copied"); } else toast("Couldn't copy — long-press the code to copy"); });
      return;
    }
    var mb = e.target.closest(".msg-act");
    if (mb) onMsgAction(mb);
  });
  function fallbackCopy(t) {
    var ta = document.createElement("textarea"), ok = false, ae = document.activeElement;
    ta.value = t; ta.setAttribute("readonly", ""); ta.setAttribute("aria-hidden", "true");
    ta.style.cssText = "position:fixed;top:0;left:0;width:1px;height:1px;padding:0;border:0;opacity:0;font-size:16px";
    document.body.appendChild(ta);
    try {
      var sel = window.getSelection(), range = document.createRange();
      ta.contentEditable = "true"; ta.readOnly = false;
      range.selectNodeContents(ta); sel.removeAllRanges(); sel.addRange(range);
      ta.setSelectionRange(0, String(t).length);
      ok = document.execCommand("copy");
      sel.removeAllRanges();
    } catch (e) { ok = false; }
    ta.remove();
    if (ae && ae.focus && ae !== document.body) { try { ae.focus({ preventScroll: true }); } catch (e2) {} }
    return ok;
  }
  // v2.2.1: one copy path for every Copy button (Clipboard API on secure origins, execCommand fallback elsewhere)
  function copyText(t) {
    t = String(t == null ? "" : t);
    if (navigator.clipboard && navigator.clipboard.writeText && window.isSecureContext) {
      return navigator.clipboard.writeText(t).then(function () { return true; }, function () { return fallbackCopy(t); });
    }
    return Promise.resolve(fallbackCopy(t));
  }
  var ICON_COPY = svg('<rect x="9" y="9" width="11" height="11" rx="2.5"/><path d="M5 15V6a2 2 0 0 1 2-2h9"/>');
  var ICON_CHECK = svg('<path d="m5 12.5 4.5 4.5L19 7.5"/>');
  var ICON_RETRY = svg('<path d="M21 12a9 9 0 1 1-2.64-6.36"/><path d="M21 3v6h-6"/>');
  var ICON_SAVE = svg('<path d="M6 3.5h12v17l-6-4-6 4z"/>');
  var ICON_DOC = svg('<path d="M6 2.5h8l4 4V21.5H6z"/><path d="M14 2.5v4h4M9 12h6M9 16h6"/>');
  var ICON_EDIT = svg('<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/>');
  var ICON_SPEAK = svg('<polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.5 8.5a5 5 0 0 1 0 7"/><path d="M19 5a10 10 0 0 1 0 14"/>');
  function flashCopied(b, label) {
    if (!b) return;
    if (b._orig == null) b._orig = b.innerHTML;
    b.innerHTML = ICON_CHECK + (label === false ? "" : "<span>Copied</span>");
    b.classList.add("copied");
    clearTimeout(b._t);
    b._t = setTimeout(function () { b.innerHTML = b._orig; b.classList.remove("copied"); }, 1500);
  }

  // ---------- v2.3.3: focus management for sheets / lightbox
  var lastFocus = null;
  function rememberFocus() { var a = document.activeElement; lastFocus = a && a !== document.body ? a : null; }
  function restoreFocus() { var f = lastFocus; lastFocus = null; if (f && document.contains(f) && f.offsetParent !== null) { try { f.focus({ preventScroll: true }); } catch (e) {} } }
  function focusDialog(el) { if (!el) return; requestAnimationFrame(function () { try { el.focus({ preventScroll: true }); } catch (e) {} }); }

  // ---------- navigation: 4 tabs + Settings gear (v1.2.0: one place per job)
  var TITLES = { chat: "Gracie", world: "Gracie's World", soul: "Gracie's Soul", files: "Files", schedule: "Schedule", system: "System", memory: "Memory", settings: "Settings" };
  var MOOD_KEYS = ["content", "caring", "playful", "excited", "thoughtful", "calm", "focused", "proud", "annoyed", "pissed", "hurt", "flirty", "teasing", "seductive", "passionate", "afterglow"];
  var MOOD_LABELS = {
    content: "Content", caring: "Caring", playful: "Playful", excited: "Excited",
    thoughtful: "Thoughtful", calm: "Calm", focused: "Focused", proud: "Proud",
    annoyed: "Annoyed", pissed: "Pissed", hurt: "Hurt", flirty: "Flirty",
    teasing: "Teasing", seductive: "Seductive", passionate: "Passionate", afterglow: "Afterglow"
  };
  var MOOD_THEME_COLORS = {
    content: "#0C1124", caring: "#190C1C", playful: "#1B0B24", excited: "#1F110B",
    thoughtful: "#0A1024", calm: "#08171B", focused: "#0B131D", proud: "#18140A",
    annoyed: "#1C120A", pissed: "#1D090C", hurt: "#0C101E", flirty: "#1E0B1A",
    teasing: "#1F0A1D", seductive: "#1A0A14", passionate: "#1E080F", afterglow: "#181016"
  };
  var activeMood = "content", activeMoodLevel = 1;
  function validMood(m) { return MOOD_KEYS.indexOf(m) >= 0 ? m : "content"; }
  function themeMode() { return (state.settings && state.settings.theme_mode === "pinned") ? "pinned" : "auto"; }
  function applyMood(mood, force, level) {
    var m = validMood(mood);
    var lv = (level === 1 || level === 2 || level === 3) ? level : activeMoodLevel || 1;
    if (!force && themeMode() === "pinned") { m = validMood(state.settings && state.settings.theme_mood); lv = 2; }
    activeMood = m;
    activeMoodLevel = lv;
    document.documentElement.setAttribute("data-mood", m);
    document.body.setAttribute("data-mood", m);
    document.documentElement.setAttribute("data-mood-level", String(lv));
    document.body.setAttribute("data-mood-level", String(lv));
    var tc = document.querySelector('meta[name="theme-color"]');
    if (tc && MOOD_THEME_COLORS[m]) tc.setAttribute("content", MOOD_THEME_COLORS[m]);
    var ind = $("#moodInd"), lbl = $("#moodLabel");
    if (ind && lbl) {
      lbl.textContent = (MOOD_LABELS[m] || "Content") + (lv >= 3 ? " · Intense" : "");
      var showInd = state.tab === "chat" && themeMode() === "auto";
      ind.classList.toggle("hidden", !showInd);
    }
  }
  function renderAppearanceSettings() {
    var s = state.settings; if (!s) return;
    var tm = s.theme_mode === "pinned" ? "pinned" : "auto";
    var pm = validMood(s.theme_mood);
    var asEl = $("#autoSpeakSwitch"); if (asEl) asEl.checked = !!s.auto_speak;
    var valEl = $("#themeModeVal"); if (valEl) valEl.textContent = tm === "auto" ? "Auto" : "Pinned";
    $$("#themeModeSeg button").forEach(function (b) {
      var on = b.dataset.tm === tm;
      b.classList.toggle("on", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
    });
    var hintEl = $("#themeModeHint");
    if (hintEl) hintEl.textContent = tm === "auto"
      ? "Auto Mood lets Gracie smoothly shift UI accent colors based on the emotion in each reply."
      : "Pinned locks the UI to your chosen mood palette until you switch back to Auto Mood.";
    var curShown = tm === "pinned" ? pm : activeMood;
    $$("#moodGrid .mood-pill").forEach(function (b) {
      var on = b.dataset.mood === curShown;
      b.classList.toggle("on", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
    });
    applyMood(tm === "pinned" ? pm : activeMood, true);
  }
  function setTab(t) {
    if (!TITLES[t]) t = "chat";
    if (t !== "settings") state.prevTab = t;
    var prevT = state.tab;
    state.tab = t;
    document.body.dataset.tab = t;
    $$(".drawer-item").forEach(function (b) {
      var on = b.dataset.tab === t;
      b.classList.toggle("active", on);
      if (on) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
    });
    $$(".view").forEach(function (v) { v.classList.toggle("active", v.id === "view-" + t); });
    var av = $("#view-" + t);
    if (av && prevT !== t) { av.classList.remove("enter"); void av.offsetWidth; av.classList.add("enter"); }
    $("#viewTitle").textContent = TITLES[t];
    if (t === "system") loadMindCard();
    if (t === "soul") loadSoulTab();
    if (t === "world") startWorldSim(); else stopWorldSim();
    $("#newChatBtn").classList.toggle("hidden", t !== "chat");
    $("#refreshBtn").classList.toggle("hidden", t !== "system" && t !== "files" && t !== "schedule");
    document.body.classList.toggle("on-chat", t === "chat");
    if (t === "chat") setTimeout(updateJump, 0); else $("#jumpBtn").classList.add("hidden");
    $("#enginePill").classList.toggle("hidden", t !== "chat" || !state.engine);
    closeModeMenu();
    if (!dockMq.matches) closeDrawer();
    clearInterval(state.bodyTimer);
    if (t === "system") { loadSysTab(); state.bodyTimer = setInterval(function () { if (!document.hidden) loadSysTab(true); }, 15000); }
    if (t === "files") loadFilesTab();
    if (t === "schedule") loadSchedules();
    if (t === "memory") loadMemTab();
    if (t === "settings") loadSettings();
    if (t === "chat") scrollChat(true);
  }
  $$(".drawer-item").forEach(function (b) { b.addEventListener("click", function () { setTab(b.dataset.tab); }); });
  $("#refreshBtn").addEventListener("click", function () { if (state.tab === "system") loadSysTab(); else if (state.tab === "schedule") loadSchedules(); else loadFilesTab(); });


  // ---------- status
  
  function updatePresencePill(h) {
    var pill = $("#presencePill"), txt = $("#presenceText");
    if (!pill || !txt || !h) return;
    var act = h.current_activity || "Chilling";
    var busy = !!h.activity_busy;
    txt.textContent = act;
    pill.classList.toggle("busy", busy);
    pill.title = busy ? ("Gracie is busy: " + act) : ("Gracie is " + act);
  }

  function loadHealth() {
    api("/api/health").then(function (h) {
      var loaded = (h.ollama.loaded || []).map(function (m) { return m.name; });
      var dot = $("#statusDot");
      var engLabel = (h.engine && h.engine.label) || "";
      var turboAwake = !!(h.ok && /gemini|turbo|cloud|gpu/i.test(engLabel));
      var brainAwake = loaded.length > 0 || turboAwake;
      dot.className = "dot " + (h.ok && brainAwake ? "ok live" : h.ok ? "warn" : "bad");
      $("#statusText").textContent = !h.ok ? "Brain offline" : (turboAwake && !loaded.length) ? "Online · Gemini awake" : loaded.length ? "Online" : (!h.ollama.reachable ? "Brain offline" : "Online · brain asleep");
      if (h.engine && h.engine.label) renderEngine(h.engine);
      if (h.version && h.version !== APP_VERSION) showUpdateBanner(h.version);
      updatePresencePill(h);
    }).catch(function () { $("#statusDot").className = "dot bad"; $("#statusText").textContent = "Can't reach BlackPi2"; });
  }
  function showUpdateBanner(newVer) {
    if ($("#updateBanner")) return;
    var b = document.createElement("button");
    b.id = "updateBanner";
    b.type = "button";
    b.className = "offline-bar";
    b.style.cssText = "width:100%;cursor:pointer;border:0;background:rgba(139,92,246,.24);color:#f3e8ff;border-bottom:1px solid rgba(139,92,246,.5)";
    b.textContent = "Gracie v" + newVer + " is live — tap to refresh";
    b.addEventListener("click", function () {
      b.textContent = "Updating to v" + newVer + "…";
      var done = function () { location.replace(location.pathname + "?v=" + encodeURIComponent(newVer)); };
      if ("caches" in window) {
        caches.keys().then(function (ks) { return Promise.all(ks.map(function (k) { return caches.delete(k); })); }).then(done, done);
      } else done();
    });
    var tb = $(".topbar"), main = $(".app-main") || document.body;
    if (tb && tb.parentNode) tb.parentNode.insertBefore(b, tb.nextSibling);
    else main.insertBefore(b, main.firstChild);
  }

  // ---------- chat
  var msgs = $("#messages");
  if (msgs) msgs.addEventListener("load", function (e) { if (stick && e.target && e.target.tagName === "IMG") scrollChat(true); }, true);
  // v2.2.1: follow the stream only while the reader is at the bottom; otherwise show a jump button
  var stick = true, autoScrollUntil = 0;
  function distFromBottom() { var s = $("#chatScroll"); return s.scrollHeight - s.scrollTop - s.clientHeight; }
  function updateJump() {
    var away = distFromBottom() > 80 && $("#messages").children.length > 0;
    $("#jumpBtn").classList.toggle("hidden", !away || state.tab !== "chat");
    $("#jumpBtn").classList.toggle("fresh", !!state.newWhileAway && away);
  }
  function scrollChat(force) {
    var s = $("#chatScroll");
    if (force) { stick = true; state.newWhileAway = false; autoScrollUntil = Date.now() + 550; }
    if (stick) {
      autoScrollUntil = Math.max(autoScrollUntil, Date.now() + 180);
      s.scrollTop = s.scrollHeight;
    } else if (state.busy) {
      state.newWhileAway = true;
    }
    updateJump();
  }
  (function () {
    var s = $("#chatScroll"), lastTop = s.scrollTop;
    s.addEventListener("scroll", function () {
      var top = s.scrollTop, d = distFromBottom();
      if (Date.now() < autoScrollUntil) {
        if (stick && d > 8) s.scrollTop = s.scrollHeight;
        lastTop = s.scrollTop;
        updateJump();
        return;
      }
      if (top < lastTop - 6 && d > 80) { stick = false; }  // real user scroll up -> pause auto-follow
      else if (d <= 80) { stick = true; state.newWhileAway = false; }
      lastTop = top;
      updateJump();
    }, { passive: true });
    $("#jumpBtn").addEventListener("click", function () { stick = true; state.newWhileAway = false; s.scrollTo({ top: s.scrollHeight, behavior: "smooth" }); updateJump(); });
  })();
  function toolCard(t, running) {
    var d = document.createElement("details");
    d.className = "tool";
    var cls = running ? "run" : t.ok ? "" : "err";
    var args = t.args && Object.keys(t.args).length ? " " + esc(JSON.stringify(t.args)) : "";
    d.innerHTML = '<summary><span class="tstate ' + cls + '"></span><span class="tname">' + esc(t.name) + "</span>" +
      '<span class="muted small tsum">' + (running ? "running…" : t.ok ? esc(t.summary && t.summary.length < 60 ? t.summary : (t.short || "live data")) : (t.blocked ? "blocked" : "failed")) + "</span>" +
      '<svg class="chev" viewBox="0 0 24 24"><path d="m9 6 6 6-6 6"/></svg></summary><pre>' +
      (running ? "" : esc((args ? "args:" + args + "\n\n" : "") + JSON.stringify(t.ok ? t.data : { error: t.error }, null, 2))) + "</pre>";
    return d;
  }
  function addMessage(m) {
    var row = document.createElement("div");
    row.className = "msg " + m.role;
    var b = document.createElement("div");
    b.className = "bubble";
    row.appendChild(b);
    var atts = m.attachments || [];
    if (atts.length) {
      var aw = document.createElement("div");
      aw.className = "msg-atts"; aw.innerHTML = attsHtml(atts);
      if (m.role === "user") row.insertBefore(aw, b); else b.appendChild(aw);
    }
    if (m.role === "user") { b.textContent = m.content; if (!m.content && atts.length) b.classList.add("hidden"); }
    else {
      var tools = m.tools_used || [];
      var head = document.createElement("div");
      head.className = "tools";
      if (tools.length) {
        var pill = document.createElement("div");
        pill.className = "pill"; pill.innerHTML = ICON_BOLT + "Gracie used " + tools.length + " tool" + (tools.length > 1 ? "s" : "");
        head.appendChild(pill);
        tools.forEach(function (t) { head.appendChild(toolCard(t)); });
      }
      b.appendChild(head);
      var body = document.createElement("div");
      body.className = "md"; body.innerHTML = md(m.content);
      b.appendChild(body);
      if (m.created_at) { var meta = document.createElement("div"); meta.className = "meta"; meta.textContent = fmtTime(m.created_at); b.appendChild(meta); }
    }
    row._raw = m.content || "";
    if (m.id) row.dataset.id = m.id;
    row.appendChild(msgActions(m.role));
    msgs.appendChild(row);
    if (!state.bulk) refreshMsgActions();   // v2.3.3: history renders refresh once, not once per message (was O(n^2))
    return row;
  }
  function msgActions(role) {
    var a = document.createElement("div");
    a.className = "msg-acts";
    a.innerHTML = '<button type="button" class="msg-act" data-act="copy" aria-label="Copy message">' + ICON_COPY + "<span>Copy</span></button>" +
      (role === "user" ? '<button type="button" class="msg-act" data-act="edit" aria-label="Edit and reuse message">' + ICON_EDIT + "<span>Edit</span></button>"
                       : '<button type="button" class="msg-act" data-act="speak" aria-label="Listen to Gracie">' + ICON_SPEAK + "<span>Listen</span></button>" +
                         '<button type="button" class="msg-act" data-act="save" aria-label="Save reply to Knowledge">' + ICON_SAVE + "<span>Save</span></button>" +
                         '<button type="button" class="msg-act" data-act="retry" aria-label="Regenerate reply">' + ICON_RETRY + "<span>Retry</span></button>");
    return a;
  }
  function rawOf(row) {
    if (!row) return "";
    if (row.classList.contains("user")) return row.querySelector(".bubble").textContent;
    return row._raw || "";
  }
  function refreshMsgActions() {
    var rows = $$(".msg", msgs);
    var lastA = null;
    for (var i = rows.length - 1; i >= 0; i--) { if (rows[i].classList.contains("assistant")) { lastA = rows[i]; break; } }
    rows.forEach(function (r) {
      var retry = r.querySelector('[data-act="retry"]');
      // only when that reply is the very last message, so Retry never drops a newer unanswered question
      if (retry) retry.classList.toggle("hidden", r !== lastA || r !== rows[rows.length - 1] || state.busy || r.classList.contains("streaming"));
      var empty = !rawOf(r).trim();
      var sv = r.querySelector('[data-act="save"]');
      if (sv) sv.classList.toggle("hidden", empty || r.classList.contains("streaming"));
      var sp = r.querySelector('[data-act="speak"]');
      if (sp) sp.classList.toggle("hidden", empty || r.classList.contains("streaming"));
      var cp = r.querySelector('[data-act="copy"]');
      if (cp) cp.classList.toggle("hidden", empty);
      r.classList.toggle("no-acts", empty && (!retry || retry.classList.contains("hidden")));
    });
  }
  function fillComposer(text) {
    input.value = text;
    autosize();
    if (state.tab !== "chat") setTab("chat");
    try { input.focus({ preventScroll: true }); } catch (e) { input.focus(); }
    input.setSelectionRange(input.value.length, input.value.length);
  }
  function onMsgAction(b) {
    var row = b.closest(".msg"), act = b.dataset.act;
    if (act === "copy") {
      copyText(rawOf(row)).then(function (ok) { if (ok) { flashCopied(b); toast("Copied to clipboard"); } else toast("Couldn't copy — long-press the message to copy"); });
    } else if (act === "edit") {
      fillComposer(rawOf(row));
      toast("Message loaded — edit it and send");
    } else if (act === "save") {
      if (b.disabled) return;
      b.disabled = true;
      var body = row.dataset.id ? { message_id: Number(row.dataset.id) } : { content: rawOf(row) };
      api("/api/knowledge/save-reply", { method: "POST", body: body }).then(function (j) {
        b.classList.add("saved");
        toast(j.duplicate ? "Already in Knowledge" : "Saved to Knowledge");
        setTimeout(function () { b.classList.remove("saved"); }, 1800);
      }).catch(function (e) { toast("Couldn't save: " + e.message); }).then(function () { b.disabled = false; });
    } else if (act === "retry") {
      if (state.busy) return;
      var prev = row.previousElementSibling;
      while (prev && !prev.classList.contains("user")) prev = prev.previousElementSibling;
      if (!prev) return toast("Nothing to retry");
      var text = rawOf(prev);
      var patts = $$(".msg-att-img, .msg-att-doc", prev).map(function (x) { return x.dataset.att; }).filter(Boolean);
      b.disabled = true;
      api("/api/history/drop-last-turn", { method: "POST", body: { conversation_id: state.conv } }).then(function (j) {
        if (j.content || (j.attachments && j.attachments.length)) text = j.content;
        if (j.attachments && j.attachments.length) patts = j.attachments;
        return loadHistory();
      }).then(function () { send(text, patts); }).catch(function (e) { b.disabled = false; toast("Retry failed: " + e.message); });
    }
  }
  function fmtTime(s) {
    var d = new Date(String(s).replace(" ", "T"));
    if (isNaN(d)) return s;
    return d.toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  }
  var histSeq = 0;
  function loadHistory(convId, focusId, opts) {
    opts = opts || {};
    if (convId && state.conv && Number(convId) !== Number(state.conv) && state.busy && state.ctrl) { stop(); }
    var seq = ++histSeq;   // v2.3.3: rapid chat switches can't render an older response over a newer one
    var qs = "/api/history?limit=200" + (convId ? "&conversation_id=" + encodeURIComponent(convId) : (state.conv ? "&conversation_id=" + state.conv : ""));
    return api(qs).then(function (j) {
      if (seq !== histSeq) return;
      if (j.conversation) { state.conv = j.conversation.id; state.convTitle = j.conversation.title; state.convMode = j.conversation.mode === "nsfw" ? "nsfw" : "gabriel"; state.convCount = j.conversation.message_count || 0; } if (j.conversation && j.conversation.mood && themeMode() === "auto") applyMood(j.conversation.mood, false, j.conversation.mood_level || 1);
      try { if (state.conv) localStorage.setItem("gabriel.conv", String(state.conv)); } catch (e) {}
      var sc = $("#chatScroll"), keepTop = opts.keepScroll ? sc.scrollTop : null;
      msgs.innerHTML = "";
      state.bulk = true;
      try { j.messages.forEach(addMessage); } finally { state.bulk = false; }
      refreshMsgActions();
      $("#chatEmpty").classList.toggle("hidden", j.messages.length > 0);
      updateThreadLabel();
      if (keepTop !== null) { sc.scrollTop = keepTop; updateJump(); } else { scrollChat(true); requestAnimationFrame(function () { if (stick) scrollChat(true); }); }
      if (focusId) {
        var row = msgs.querySelector('.msg[data-id="' + focusId + '"]');
        if (row) { row.scrollIntoView({ block: "center" }); row.classList.add("flash"); setTimeout(function () { row.classList.remove("flash"); }, 1700); }
      }
    }).catch(function (e) {
      if (convId && /not found/.test(e.message)) { state.conv = null; return loadHistory(); }
      toast(e.message);
    });
  }
  var input = $("#input"), sendBtn = $("#sendBtn");
  function autosize() {
    input.style.height = "auto";
    var max = 6 * 22 + 16;   // ~6 lines, then scroll inside
    var h = Math.min(input.scrollHeight, max);
    input.style.height = h + "px";
    input.style.overflowY = input.scrollHeight > max ? "auto" : "hidden";
    updateJump();
  }
  input.addEventListener("input", autosize);
  input.addEventListener("paste", function () { setTimeout(autosize, 0); setTimeout(autosize, 60); });
  function isTouchMobile() {
    return window.matchMedia("(pointer: coarse)").matches || (navigator.maxTouchPoints > 0 && !window.matchMedia("(hover: hover)").matches);
  }
  input.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.isComposing && e.keyCode !== 229) {
      if (isTouchMobile()) return; // on iOS/mobile Return ALWAYS inserts a newline; Send button submits
      if (!e.shiftKey) { e.preventDefault(); if (state.busy) return; send(); }
    }
  });
  $("#composer").addEventListener("submit", function (e) { e.preventDefault(); if (state.busy) stop(); else send(); });
  sendBtn.addEventListener("pointerdown", function (e) { if (document.activeElement === input) e.preventDefault(); });  // keep the iOS keyboard open
  $$(".chip").forEach(function (c) { c.addEventListener("click", function () { if (!state.busy) send(c.dataset.q); }); });
  function setBusy(b) {
    state.busy = b;
    sendBtn.classList.toggle("stop", b);
    sendBtn.innerHTML = b ? svg('<rect x="7" y="7" width="10" height="10" rx="2"/>') : svg('<path d="M12 19V5"/><path d="m5 12 7-7 7 7"/>');
    sendBtn.setAttribute("aria-label", b ? "Stop" : "Send");
    sendBtn.title = b ? "Stop generating" : "Send";
    refreshMsgActions();
  }
  function stop() { if (state.ctrl) state.ctrl.abort(); }
  // v2.3.6: on phones/tablets the on-screen keyboard drops after sending so the full UI (tab bar included) comes back.
  // Desktop hardware keyboards keep focus in the box for fast follow-ups.
  function dropKeyboard() {
    var touch = document.body.classList.contains("kb") || window.matchMedia("(pointer: coarse)").matches || (navigator.maxTouchPoints > 0 && !window.matchMedia("(hover: hover)").matches);
    if (!touch || document.activeElement !== input) return;
    autoScrollUntil = Date.now() + 650;
    input.blur();
    fit(); setTimeout(function () { fit(); if (stick) scrollChat(true); }, 120); setTimeout(function () { fit(); if (stick) scrollChat(true); }, 400);
  }
  var lastSentText = "", lastSentAt = 0;
  function send(text, retryAtts) {
    var atts = retryAtts ? retryAtts.map(function (id) { return { id: id }; }) : state.attachments.filter(function (a) { return a.id && !a.error; });
    if (state.attachments.some(function (a) { return a.uploading; }) && !retryAtts) return toast("Still uploading — one moment");
    text = (text || input.value).trim();
    if ((!text && !atts.length) || state.busy) return;
    if (!retryAtts && text && text === lastSentText && (Date.now() - lastSentAt) < 2500) return;
    // v6.0.0: if user resends the exact same message as the last user bubble, retry in-place instead of duplicating
    if (!retryAtts && text) {
      var uRows = $$(".msg.user", msgs);
      var lastU = uRows.length ? uRows[uRows.length - 1] : null;
      if (lastU && rawOf(lastU).trim() === text && (Date.now() - lastSentAt) < 60000) {
        input.value = ""; autosize();
        return api("/api/history/drop-last-turn", { method: "POST", body: { conversation_id: state.conv } })
          .then(function () { return loadHistory(); })
          .then(function () { lastSentText = ""; send(text, []); })
          .catch(function (e) { toast("Retry failed: " + e.message); });
      }
    }
    lastSentText = text; lastSentAt = Date.now();
    input.value = ""; autosize();
    dropKeyboard();
    var shownAtts = retryAtts ? [] : state.attachments.filter(function (a) { return a.id && !a.error; });
    if (!retryAtts) { state.attachments.forEach(function (a) { if (a.localUrl) try { URL.revokeObjectURL(a.localUrl); } catch (x) {} }); state.attachments = []; renderAttachTray(); }
    $("#chatEmpty").classList.add("hidden");
    addMessage({ role: "user", content: text, attachments: shownAtts });
    var row = addMessage({ role: "assistant", content: "" });
    row.classList.add("streaming");
    refreshMsgActions();
    var bubble = row.querySelector(".bubble"), head = bubble.querySelector(".tools"), body = bubble.querySelector(".md");
    body.innerHTML = '<div class="typing"><i></i><i></i><i></i></div>';
    scrollChat(true);
    setBusy(true);
    var acc = "", pending = false, finished = false, toolCount = 0, pill = null, running = {}, forked = false;
    function render() { pending = false; row._raw = acc; body.innerHTML = md(acc) || (finished ? "" : '<div class="typing"><i></i><i></i><i></i></div>'); scrollChat(); }
    function queue() { if (!pending) { pending = true; requestAnimationFrame(render); } }
    var ctrl = new AbortController(); state.ctrl = ctrl;
    fetch("/api/chat/stream", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message: text, conversation_id: state.conv, attachments: atts.map(function (a) { return a.id; }) }), signal: ctrl.signal })
      .then(function (r) {
        if (!r.ok || !r.body) throw new Error("HTTP " + r.status);
        var reader = r.body.getReader(), dec = new TextDecoder(), buf = "";
        function pump() {
          return reader.read().then(function (x) {
            if (x.done) return;
            buf += dec.decode(x.value, { stream: true });
            var parts = buf.split("\n\n"); buf = parts.pop();
            parts.forEach(function (p) {
              if (p.indexOf("data: ") !== 0) return;
              var ev; try { ev = JSON.parse(p.slice(6)); } catch (e) { return; }
              if (ev.type === "start") {
                if (ev.forked) forked = true;
                if (ev.mode) state.convMode = ev.mode === "nsfw" ? "nsfw" : "gabriel";
                if (ev.conversation_id) state.conv = ev.conversation_id;
                if (ev.title) { state.convTitle = ev.title; updateThreadLabel(); }
              } else if (ev.type === "done") { if (ev.mood && themeMode() === "auto") applyMood(ev.mood, false, ev.level || 2);
                if (ev.id) row.dataset.id = ev.id;
              }
              if (ev.type === "thinking") {
                if (!pill) { pill = document.createElement("div"); pill.className = "pill"; head.appendChild(pill); }
                pill.innerHTML = ICON_BOLT + (toolCount ? "Thinking (step " + ev.round + ")…" : "Thinking…");
              } else if (ev.type === "tool_start") {
                if (!pill) { pill = document.createElement("div"); pill.className = "pill"; head.appendChild(pill); }
                toolCount++; pill.innerHTML = ICON_BOLT + "Calling " + esc(ev.name) + "…";
                var card = toolCard({ name: ev.name, args: ev.args }, true); running[ev.name] = card; head.appendChild(card);
              } else if (ev.type === "tool") {
                var c2 = toolCard(ev.result); var old = running[ev.result.name];
                if (old) head.replaceChild(c2, old); else head.appendChild(c2);
                pill.innerHTML = ICON_BOLT + (curMode() === "nsfw" ? "Used " : "Gracie used ") + toolCount + " tool" + (toolCount > 1 ? "s" : "");
              } else if (ev.type === "skill" || ev.type === "context") {
                head.appendChild(ctxNote(ev.type, ev.text));
              } else if (ev.type === "mood") {
                if (ev.mood && themeMode() === "auto") applyMood(ev.mood, false, ev.level || 2);
              } else if (ev.type === "notice") {
                var nt = document.createElement("div"); nt.className = "notice"; nt.textContent = ev.text; head.appendChild(nt);
              } else if (ev.type === "delta") { acc += ev.text; queue(); if (pill && !toolCount) { pill.remove(); pill = null; } }
              else if (ev.type === "done") {
                var meta = document.createElement("div"); meta.className = "meta";
                var st = ev.stats; meta.textContent = "Just now" + (st && st.tok_per_s ? " · " + st.tok_per_s + " tok/s" : "") + (st && st.total_s ? " · " + st.total_s + "s" : "") + (st && st.mode === "instant" ? " · instant" : "") + (st && st.engine === "turbo" ? " · Turbo" : "") + (st && st.engine === "nsfw" ? " · NSFW" : "") + (st && st.turbo_fallback ? " · local fallback" : "");
                bubble.appendChild(meta);
              } else if (ev.type === "error") { acc += "\n\n_" + ev.error + "_"; queue(); }
            });
            return pump();
          });
        }
        return pump();
      })
      .catch(function (e) {
        if (e.name === "AbortError") { acc += (acc ? "\n\n" : "") + "_Stopped._"; }
        else {
          acc += (acc ? "\n\n" : "") + "_Couldn't reach Gracie: " + e.message + "_";
          if (text && !input.value.trim()) { input.value = text; autosize(); }
        }
      })
      .then(function () {
        finished = true;
        render(); setBusy(false); state.ctrl = null;
        row.classList.remove("streaming");
        if (forked && state.conv) setTimeout(function () { loadHistory(state.conv); }, 400);   // v2.3.7: show only the new, separate chat
        if (!acc.trim() && !head.children.length) row.remove();
        if (!retryAtts && (atts.length > 0 || forked)) loadHistory(null, null, { keepScroll: !stick });   // v4.2.6: skip full DOM rebuild on normal text replies (no blink/flicker)
        refreshMsgActions();
        if (stick) { scrollChat(true); requestAnimationFrame(function () { if (stick) scrollChat(true); }); }
        loadHealth();
        if (!stick) updateJump();
      });
  }
  function ctxNote(type, text) {
    var d = document.createElement("details");
    d.className = "ctx-note " + type;
    d.innerHTML = "<summary>" + (type === "skill" ? ICON_SKILL : ICON_CTX) + "<span>" + esc(text) + "</span>" + ICON_CHEV.replace("<svg", '<svg class="chev"') + "</summary>" +
      '<div class="ctx-full">' + esc(text) + "</div>";
    return d;
  }
  $("#newChatBtn").addEventListener("click", function () { startNewChat(); });

  // ---------- shared icons & helpers
  var APP_ICONS = {
    immich: ["#f2b24c", '<path d="M4 7h3l2-2h6l2 2h3v12H4z"/><circle cx="12" cy="13" r="3.5"/>'],
    jellyfin: ["#a67cf5", '<path d="M12 3 3 19h18Z"/><path d="m12 10-3.5 6h7Z"/>'],
    vaultwarden: ["#4c8dff", '<path d="M12 3 4 6v6c0 5 3.5 8 8 9 4.5-1 8-4 8-9V6Z"/><rect x="9" y="10" width="6" height="5" rx="1"/><path d="M10 10V8.5a2 2 0 0 1 4 0V10"/>'],
    homeassistant: ["#41bdf5", '<path d="M3 11 12 3l9 8"/><path d="M5 9.5V20h14V9.5"/><circle cx="12" cy="14" r="2"/>'],
    adguard: ["#68bc71", '<path d="M12 3 4 6v6c0 5 3.5 8 8 9 4.5-1 8-4 8-9V6Z"/><path d="m8.5 12 2.5 2.5 4.5-5"/>']
  };
  var OS_ICON = {
    ios: '<rect x="7" y="2.5" width="10" height="19" rx="2.5"/><path d="M11 18.5h2"/>',
    android: '<rect x="7" y="2.5" width="10" height="19" rx="2.5"/><path d="M11 18.5h2"/>',
    linux: '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>',
    windows: '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>',
    macos: '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>'
  };
  var FILE_ICON = {
    dir: '<path d="M3 6.5h6l2 2h10V19H3z"/>',
    img: '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="m21 16-5-5-9 9"/>',
    audio: '<path d="M9 18V5l11-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="17" cy="16" r="3"/>',
    video: '<rect x="3" y="5" width="14" height="14" rx="2"/><path d="m17 10 4-2.5v9L17 14"/>',
    doc: '<path d="M6 2.5h8l4 4V21.5H6z"/><path d="M14 2.5v4h4M9 12h6M9 16h6"/>',
    zip: '<path d="M6 2.5h8l4 4V21.5H6z"/><path d="M11 6h1M11 9h1M11 12h1M10 15h3v3h-3z"/>'
  };
  var CHEV_R = ICON_CHEV.replace("<svg", '<svg class="chev-r"');
  function kindOf(ext) {
    if (/^(jpe?g|png|gif|webp|heic|svg)$/.test(ext)) return "img";
    if (/^(mp3|m4a|aac|wav|flac|ogg)$/.test(ext)) return "audio";
    if (/^(mp4|mov|m4v|mkv|avi|webm)$/.test(ext)) return "video";
    if (/^(zip|tar|gz|tgz|7z|rar|dmg|exe|deb|pkg|iso)$/.test(ext)) return "zip";
    return "doc";
  }
  function hsize(n) {
    if (n == null) return "";
    var u = ["B", "KB", "MB", "GB", "TB"], i = 0;
    while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
    return (i ? n.toFixed(n < 10 ? 1 : 0) : n) + " " + u[i];
  }
  function ago(iso) {
    if (!iso) return "";
    var d = new Date(iso); if (isNaN(d)) return "";
    var s = (Date.now() - d.getTime()) / 1000;
    if (s < 3600) return Math.max(1, Math.round(s / 60)) + " min ago";
    if (s < 86400) return Math.round(s / 3600) + " h ago";
    return Math.round(s / 86400) + " days ago";
  }

  // ---------- SYSTEM tab: the only place for Pi hardware, your 5 apps, Tailnet & core services
  function meter(label, used, total, pct, extra) {
    return '<div class="meter"><div class="meter-top"><b>' + label + "</b><span>" + used + " / " + total + " GiB · " + pct.toFixed(pct < 10 ? 1 : 0) + "%" + (extra || "") +
      '</span></div><div class="track"><div class="fill ' + pctClass(pct) + '" style="width:' + Math.max(1, Math.min(100, pct)) + '%"></div></div></div>';
  }
  function tile(k, v, s, cls) { return '<div class="tile"><div class="k">' + k + '</div><div class="v ' + (cls || "") + '">' + v + '</div><div class="s">' + s + "</div></div>"; }
  function cDot(c) { return c.healthy ? "ok" : c.state === "running" ? "warn" : "bad"; }
  function ctlBtns(name) {
    return '<button class="btn small" data-logs="' + esc(name) + '">Logs</button><button class="btn small warn" data-restart="' + esc(name) + '">Restart</button>';
  }
  function renderApps(j) {
    $("#appsCount").textContent = j.up + " of " + j.total + " healthy · " + j.checked_ms + " ms";
    $("#appsList").innerHTML = j.apps.map(function (a) {
      var ic = APP_ICONS[a.id] || ["#d8b46a", '<circle cx="12" cy="12" r="8"/>'];
      var dot = a.healthy ? "ok" : (a.up || a.main.state === "running") ? "warn" : "bad";
      var sub = esc(a.desc) + " · " + (a.healthy ? "Up" : a.up ? "Degraded" : "Down") + " · " + esc(a.main.status);
      var html = '<div class="app-row" data-app="' + esc(a.id) + '"><div class="row"><span class="app-ic" style="--tint:' + ic[0] + '">' + svg(ic[1]) + '</span>' +
        '<div class="row-main"><div class="row-l app-title">' + esc(a.name) + '<span class="dot ' + dot + '" title="' + (a.healthy ? "Healthy" : "Needs attention") + '"></span></div><div class="row-sub">' + sub + "</div></div></div>" +
        '<div class="app-btns"><a class="btn small gold" href="' + esc(a.url) + '" target="_blank" rel="noopener">Open</a>' + ctlBtns(a.container) + "</div>";
      if (a.backing.length) {
        var okN = a.backing.filter(function (b) { return b.healthy; }).length;
        html += '<details class="backing"><summary><span>' + a.backing.length + " backing containers · " + (okN === a.backing.length ? "all healthy" : okN + " healthy") + "</span>" + CHEV_R + "</summary>" +
          a.backing.map(function (b) {
            return '<div class="row"><div class="row-main"><div class="row-l app-title"><span class="dot ' + cDot(b) + '"></span>' + esc(b.name) + '</div><div class="row-sub">' + esc(b.status) + '</div></div><div class="mini-btns">' + ctlBtns(b.name) + "</div></div>";
          }).join("") + "</details>";
      }
      return html + "</div>";
    }).join("");
  }
  function renderTailnet(t) {
    var me = t.self;
    $("#tailnetName").textContent = t.online + " of " + t.total + " devices online";
    var html = '<div class="card hero"><span class="hero-ic">' + svg('<rect x="5" y="5" width="14" height="14" rx="2"/><rect x="9" y="9" width="6" height="6"/><path d="M9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3"/>') +
      '</span><div class="row-main"><div class="hero-name">BlackPi2</div><div class="hero-sub">' + esc(me.dns) + '</div><div class="hero-sub">' + esc(me.ip) + " · Tailscale " + esc((t.version || "").split("-")[0]) +
      '</div></div><span class="badge ' + (me.online ? "on" : "off") + '">' + (me.online ? "Online" : "Offline") + "</span></div>";
    html += '<div class="card list sp">' + (t.peers.length ? t.peers.map(function (p) {
      var os = (p.os || "").toLowerCase();
      var sub = (p.os || "?") + " · " + (p.ip || "–") + (p.online ? (p.active ? (p.direct ? " · direct" : (p.relay ? " · relay " + p.relay : "")) : "") : (p.last_seen ? " · last seen " + ago(p.last_seen) : ""));
      return '<div class="row file"><span class="dev-ic">' + svg(OS_ICON[os] || OS_ICON.linux) + '</span><div class="row-main"><div class="row-l">' + esc(p.name) + '</div><div class="row-sub">' + esc(sub) + '</div></div><span class="badge ' + (p.online ? "on" : "off") + '">' + (p.online ? "Online" : "Offline") + "</span></div>";
    }).join("") : '<div class="row"><span class="muted">No other devices on your tailnet.</span></div>') +
      '<div class="row"><div class="row-main"><div class="row-l">Taildrop queue</div><div class="row-sub">' + t.taildrop.waiting + " file" + (t.taildrop.waiting === 1 ? "" : "s") + ' waiting · Maid Bot sorts them</div></div><span class="badge ' + (t.taildrop.waiting ? "off" : "on") + '">' + (t.taildrop.waiting ? "Queued" : "Clear") + "</span></div></div>";
    html += '<details class="card tip sp"><summary>Stay connected: VPN On Demand' + CHEV_R + "</summary><ol>" +
      "<li>Open the <b>Tailscale</b> app on your iPhone.</li><li>Open its <b>Settings</b> and tap <b>VPN On Demand</b>.</li><li>Turn it on so it connects on <b>Wi-Fi</b> and <b>Cellular</b>.</li></ol>" +
      "<p>iOS then reconnects Tailscale by itself, so Gracie and your apps just open. The Tailscale app only needs to stay installed.</p></details>";
    $("#tailnetBox").innerHTML = html;
  }
  function loadSystem(silent) {
    var btn = $("#refreshBtn"); if (!silent) btn.style.opacity = ".4";
    var pv = Promise.all([api("/api/vitals"), api("/api/ollama")]).then(function (r) {
      var v = r[0].vitals, sv = r[0].services, ol = r[1];
      $("#vitalsTime").textContent = "Updated " + new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit", second: "2-digit" });
      var t = v.cpu_temp_c;
      var unit = (v.temp_unit || (state.settings && state.settings.temp_unit) || "F").toUpperCase();
      var dispT = unit === "F" && t != null ? (v.cpu_temp_f != null ? v.cpu_temp_f : Math.round((t * 9 / 5 + 32) * 10) / 10) : t;
      var tSub = unit === "F" && t != null ? (t + "°C · " + (t >= 75 ? "Hot — check cooling" : t >= 65 ? "Warm" : "Cool & healthy"))
        : (t >= 75 ? "Hot — check cooling" : t >= 65 ? "Warm" : "Cool and healthy");
      $("#tiles").innerHTML =
        tile("CPU temp", (dispT == null ? "–" : dispT) + "<small>°" + unit + "</small>", tSub, t >= 75 ? "bad" : "") +
        tile("CPU", v.cpu_percent + "<small>%</small>", (v.cpu_freq_mhz || "?") + " MHz · " + v.cores + " cores") +
        tile("Load", v.load_avg[0].toFixed(2), v.load_avg[1].toFixed(2) + " · " + v.load_avg[2].toFixed(2) + " (5m · 15m)") +
        tile("Uptime", esc(v.uptime), "Throttled flag " + esc(v.throttled || "n/a"));
      var bars = meter("RAM", v.ram.used_gib, v.ram.total_gib, v.ram.percent, "") + meter("Swap (zram)", v.swap.used_gib, v.swap.total_gib, v.swap.percent);
      if (v.sd) bars += meter("SD card", v.sd.used_gib, v.sd.total_gib, v.sd.percent);
      if (v.usb) bars += meter("USB drive · /mnt/usbdata", v.usb.used_gib, v.usb.total_gib, v.usb.percent, v.usb.mounted ? "" : " · NOT MOUNTED");
      var bm = (ol.status.loaded || [])[0];
      bars += '<div class="meter"><div class="meter-top"><b>Brain</b><span><span class="dot ' + (bm ? "ok live" : ol.status.reachable ? "warn" : "bad") + ' inline"></span>' +
        esc(bm ? bm.name + " · " + bm.size_gib + " GiB · " + (bm.forever ? "hot" : "unloads later") + " · Ollama " + (ol.version || "") : ol.status.reachable ? "No model loaded" : "Ollama unreachable") + "</span></div></div>";
      bars += '<div class="meter"><div class="meter-top"><b>Network</b><span>LAN ' + esc(v.lan_ip || "–") + " · TS " + esc(v.tailscale_ip || "–") + "</span></div></div>";
      $("#bars").innerHTML = bars;
      $("#servicesCard").innerHTML = sv.map(function (s) {
        var ok = s.state === "active";
        return '<div class="row"><span class="row-l">' + esc(s.name) + '</span><span class="status"><span class="dot ' + (ok ? "ok" : s.state === "activating" ? "warn" : "bad") + '"></span>' + esc(s.state) + "</span></div>";
      }).join("");
    }).catch(function (e) { if (!silent) toast("Vitals failed: " + e.message); });
    var pa = api("/api/apps").then(renderApps).catch(function (e) { $("#appsList").innerHTML = '<div class="row"><span class="muted">Couldn\'t check apps: ' + esc(e.message) + "</span></div>"; });
    var pt = api("/api/tailscale").then(renderTailnet).catch(function (e) { $("#tailnetBox").innerHTML = '<div class="foot-note">Couldn\'t read Tailscale: ' + esc(e.message) + "</div>"; });
    return Promise.all([pv, pa, pt]).then(function () { btn.style.opacity = ""; });
  }
  $("#view-system").addEventListener("click", function (e) {
    var l = e.target.closest("[data-logs]"), r = e.target.closest("[data-restart]");
    if (l) openLogs(l.dataset.logs);
    if (r) {
      var n = r.dataset.restart;
      if (!confirm("Restart " + n + "? It will be briefly unavailable.")) return;
      r.disabled = true; r.textContent = "Restarting…";
      api("/api/containers/" + encodeURIComponent(n) + "/restart", { method: "POST", body: {} })
        .then(function (j) { toast(n + " restarted in " + j.seconds + "s"); loadSystem(true); })
        .catch(function (e2) { toast("Restart failed: " + e2.message); r.disabled = false; r.textContent = "Restart"; });
    }
  });
  function openLogs(name) {
    state.logsFor = name; $("#sheetRefresh").classList.remove("hidden");
    $("#sheetTitle").textContent = name; $("#sheetSub").textContent = "Last 30 log lines"; $("#sheetBody").textContent = "Loading…";
    showSheet();
    api("/api/containers/" + encodeURIComponent(name) + "/logs?lines=30").then(function (j) {
      $("#sheetBody").textContent = j.lines.join("\n") || "(no log output)";
      var pre = $("#sheetBody"); pre.scrollTop = pre.scrollHeight;
    }).catch(function (e) { $("#sheetBody").textContent = "Couldn't load logs: " + e.message; });
  }
  function closeSheet() { if ($("#sheet").classList.contains("hidden")) return; $("#sheet").classList.add("hidden"); $("#sheetBackdrop").classList.add("hidden"); $("#sheetRefresh").classList.remove("hidden"); restoreFocus(); }
  // v2.3.3: one open path for the shared sheet (focus moves in; Esc, backdrop and Done hand it back)
  function showSheet() { if ($("#sheet").classList.contains("hidden")) rememberFocus(); $("#sheet").classList.remove("hidden"); $("#sheetBackdrop").classList.remove("hidden"); focusDialog($("#sheet")); }
  $("#sheetClose").addEventListener("click", closeSheet);
  $("#sheetBackdrop").addEventListener("click", closeSheet);
  $("#sheetRefresh").addEventListener("click", function () { if (state.logsFor) openLogs(state.logsFor); });
  $("#sheetCopy").addEventListener("click", function (e) {
    var b = e.currentTarget;
    copyText($("#sheetBody").textContent).then(function (ok) { if (ok) flashCopied(b); toast(ok ? "Copied to clipboard" : "Couldn't copy"); });
  });


  // ---------- memory
  function loadMemories() {
    return api("/api/memories").then(function (j) { state.memories = j.memories; renderMemories(); }).catch(function (e) { toast(e.message); });
  }
  function renderMemories() {
    var q = $("#memSearch").value.trim().toLowerCase();
    var list = state.memories.filter(function (m) { return !q || m.content.toLowerCase().indexOf(q) >= 0; });
    $("#memCount").textContent = list.length + (q ? " of " + state.memories.length : "");
    $("#memList").innerHTML = list.length ? list.map(function (m) {
      return '<div class="mem" data-id="' + m.id + '"><div class="mem-text">' + esc(m.content) + '</div><div class="mem-foot"><span class="muted small">#' + m.id + " · " + esc(fmtTime(m.created_at)) +
        '</span><div class="mini-btns"><button class="btn small ghost icon-only" data-copy aria-label="Copy memory">' + ICON_COPY + '</button><button class="btn small ghost" data-edit>Edit</button><button class="btn small ghost warn" data-del>Delete</button></div></div></div>';
    }).join("") : '<div class="row"><span class="muted">' + (q ? "No memories match." : "No memories yet.") + "</span></div>";
  }
  $("#memSearch").addEventListener("input", renderMemories);
  $("#memAddBtn").addEventListener("click", function () {
    var v = $("#memNew").value.trim(); if (!v) return toast("Type something to remember");
    api("/api/memories", { method: "POST", body: { content: v } }).then(function () { $("#memNew").value = ""; toast("Saved to memory"); loadMemories(); }).catch(function (e) { toast(e.message); });
  });
  $("#memList").addEventListener("click", function (e) {
    var card = e.target.closest(".mem"); if (!card) return;
    var id = card.dataset.id, mem = state.memories.filter(function (m) { return String(m.id) === id; })[0];
    if (e.target.closest("[data-del]")) {
      if (!confirm("Delete this memory?\n\n" + mem.content)) return;
      api("/api/memories/" + id, { method: "DELETE" }).then(function () { toast("Memory deleted"); loadMemories(); }).catch(function (e2) { toast(e2.message); });
    } else if (e.target.closest("[data-edit]")) {
      card.innerHTML = '<textarea rows="3">' + esc(mem.content) + '</textarea><div class="row-end gap"><button class="btn small ghost" data-cancel>Cancel</button><button class="btn small gold" data-save>Save</button></div>';
      var ta = card.querySelector("textarea"); ta.focus();
    } else if (e.target.closest("[data-cancel]")) { renderMemories(); }
    else if (e.target.closest("[data-save]")) {
      var val = card.querySelector("textarea").value.trim(); if (!val) return toast("Memory can't be empty");
      api("/api/memories/" + id, { method: "PUT", body: { content: val } }).then(function () { toast("Memory updated"); loadMemories(); }).catch(function (e3) { toast(e3.message); });
    }
  });


  // ---------- MEMORY tab: Memories | Knowledge (v2.0)
  var mx = { sub: "memories", kb: [], kbTimer: null };
  function setMemSub(sub) {
    mx.sub = sub;
    $$("#memSeg button").forEach(function (b) { b.classList.toggle("on", b.dataset.sub === sub); });
    $("#mem-memories").classList.toggle("hidden", sub !== "memories");
    $("#mem-knowledge").classList.toggle("hidden", sub !== "knowledge");
    $("#mem-skills").classList.toggle("hidden", sub !== "skills");
    loadMemTab();
  }
  $("#memSeg").addEventListener("click", function (e) { var b = e.target.closest("button"); if (b) setMemSub(b.dataset.sub); });
  function loadMemTab() { return mx.sub === "knowledge" ? loadKnowledge() : mx.sub === "skills" ? loadSkills() : loadMemories(); }
  var SRC_LABEL = { learned: "learned", web: "web", "usb-doc": "usb-doc", note: "note", handoff: "handoff" };
  function kbStatsText(st) {
    if (!st) return "";
    var by = st.by_source || {};
    return st.total + " notes" + Object.keys(by).map(function (k) { return " · " + by[k] + " " + k; }).join("");
  }
  function loadKnowledge() {
    var q = $("#kbSearch").value.trim(), seq = mx.kbSeq = (mx.kbSeq || 0) + 1;
    return api("/api/knowledge?limit=100" + (q ? "&q=" + encodeURIComponent(q) : "")).then(function (j) {
      if (seq !== mx.kbSeq) return;   // v2.3.3: a slow older search never overwrites a newer one
      mx.kb = j.items;
      $("#kbCount").textContent = (q ? j.items.length + " match" + (j.items.length === 1 ? "" : "es") + " · " : "") + kbStatsText(j.stats);
      $("#kbList").innerHTML = j.items.length ? j.items.map(function (k) {
        var src = SRC_LABEL[k.source] || k.source;
        return '<div class="mem kb-item" data-id="' + k.id + '"><div class="kb-top"><span class="kb-badge ' + esc(k.source) + '">' + esc(src) + '</span><div class="kb-title">' + esc(k.title) + "</div></div>" +
          '<div class="kb-snip">' + esc((k.snippet || "").replace(/\s+/g, " ").slice(0, 220)) + "</div>" +
          '<div class="mem-foot"><span class="muted small">#' + k.id + (k.tags ? " · " + esc(k.tags) : "") + '</span><div class="mini-btns"><button class="btn small ghost" data-view>View</button><button class="btn small ghost warn" data-del>Delete</button></div></div></div>';
      }).join("") : '<div class="row"><span class="muted">' + (q ? "No knowledge matches." : "Nothing learned yet. Tap Index USB Docs or Add Note.") + "</span></div>";
    }).catch(function (e) { toast(e.message); });
  }
  $("#kbSearch").addEventListener("input", function () { clearTimeout(mx.kbTimer); mx.kbTimer = setTimeout(loadKnowledge, 250); });
  $("#kbIndexBtn").addEventListener("click", function (e) {
    var btn = e.currentTarget; if (btn.disabled) return;
    btn.disabled = true; btn.textContent = "Indexing…"; $("#kbStatus").textContent = "Reading your USB Files and Lore Bibles…";
    api("/api/knowledge/index", { method: "POST", body: {} }).then(function (j) {
      $("#kbStatus").textContent = "Indexed " + j.indexed + " new, " + j.updated + " updated, " + j.unchanged + " unchanged, " + j.skipped + " skipped" +
        (j.removed ? ", " + j.removed + " removed" : "") + " in " + j.seconds + "s · " + kbStatsText(j.kb);
      toast((j.indexed + j.updated) + " docs indexed"); loadKnowledge();
    }).catch(function (e2) { $("#kbStatus").textContent = "Index failed: " + e2.message; })
      .then(function () { btn.disabled = false; btn.textContent = "Index USB Docs"; });
  });
  $("#kbAddBtn").addEventListener("click", function () { $("#kbAddCard").classList.toggle("hidden"); if (!$("#kbAddCard").classList.contains("hidden")) $("#kbTitle").focus(); });
  $("#kbCancel").addEventListener("click", function () { $("#kbAddCard").classList.add("hidden"); });
  $("#kbSave").addEventListener("click", function () {
    var t = $("#kbTitle").value.trim(), c = $("#kbContent").value.trim();
    if (!t || !c) return toast("Add a title and the note");
    api("/api/knowledge", { method: "POST", body: { title: t, content: c, tags: $("#kbTags").value.trim(), source: "learned" } }).then(function () {
      $("#kbTitle").value = ""; $("#kbContent").value = ""; $("#kbTags").value = ""; $("#kbAddCard").classList.add("hidden");
      toast("Saved to knowledge"); loadKnowledge();
    }).catch(function (e) { toast(e.message); });
  });
  $("#kbList").addEventListener("click", function (e) {
    var card = e.target.closest(".kb-item"); if (!card) return;
    var id = card.dataset.id, item = mx.kb.filter(function (k) { return String(k.id) === id; })[0] || {};
    if (e.target.closest("[data-del]")) {
      if (!confirm("Delete this knowledge note?\n\n" + item.title)) return;
      api("/api/knowledge/" + id, { method: "DELETE" }).then(function () { toast("Note deleted"); loadKnowledge(); }).catch(function (e2) { toast(e2.message); });
    } else if (e.target.closest("[data-view]") || e.target.closest(".kb-title")) {
      state.logsFor = null; $("#sheetRefresh").classList.add("hidden");
      $("#sheetTitle").textContent = item.title || "Note"; $("#sheetSub").textContent = (item.source || "") + (item.path ? " · " + item.path.replace("/mnt/usbdata/files/", "USB/").replace(/\/lore-bibles\//, "/Lore/") : "");
      $("#sheetBody").textContent = "Loading…";
      showSheet();
      api("/api/knowledge/" + id).then(function (j) { $("#sheetBody").textContent = j.item.content; $("#sheetBody").scrollTop = 0; })
        .catch(function (e3) { $("#sheetBody").textContent = "Couldn't load: " + e3.message; });
    }
  });

  // ---------- MEMORY > Skills (v2.2): playbooks Gracie follows when a message matches their triggers
  var SK_SRC = { "built-in": "built-in", user: "yours", learned: "learned", fabric: "fabric" };
  var sk = { items: [], editId: null };
  function loadSkills() {
    return api("/api/skills").then(function (j) {
      sk.items = j.skills || [];
      var on = sk.items.filter(function (x) { return x.enabled; }).length;
      $("#skCount").textContent = sk.items.length + " skills · " + on + " on";
      $("#skList").innerHTML = sk.items.length ? sk.items.map(function (s) {
        var tl = s.trigger_list || [];
        var chips = tl.slice(0, 6).map(function (t) { return '<span class="tchip">' + esc(t) + "</span>"; }).join("") + (tl.length > 6 ? '<span class="tchip more">+' + (tl.length - 6) + "</span>" : "");
        return '<div class="card sk' + (s.enabled ? "" : " off") + '" data-id="' + s.id + '">' +
          '<div class="row"><div class="row-main"><div class="kb-top"><span class="kb-badge ' + esc(s.source) + '">' + esc(SK_SRC[s.source] || s.source) + '</span><div class="row-l sk-name">' + esc(s.name) + "</div></div></div>" +
          '<span class="switch"><input type="checkbox" data-sk-toggle' + (s.enabled ? " checked" : "") + ' aria-label="Turn ' + esc(s.name) + ' on or off"><span></span></span></div>' +
          '<div class="sk-body"><div class="tchips">' + chips + '</div><div class="kb-snip">' + esc((s.instructions || "").replace(/\s+/g, " ").slice(0, 150)) + "</div>" +
          '<div class="mem-foot"><span class="muted small">' + (s.tools_hint ? "Tools: " + esc(s.tools_hint) : "#" + esc(s.slug)) + '</span><div class="mini-btns"><button class="btn small ghost" data-sk-view>View</button><button class="btn small ghost" data-sk-edit>Edit</button><button class="btn small ghost warn" data-sk-del>Delete</button></div></div></div></div>';
      }).join("") : '<div class="card"><div class="row"><span class="muted">No skills yet. Tap + Add Skill.</span></div></div>';
    }).catch(function (e) { toast(e.message); });
  }
  function skById(id) { return sk.items.filter(function (x) { return String(x.id) === String(id); })[0]; }
  function showSkForm(s) {
    sk.editId = s ? s.id : null;
    $("#skFormTitle").textContent = s ? "Edit skill" : "New skill";
    $("#skName").value = s ? s.name : ""; $("#skTriggers").value = s ? s.triggers : "";
    $("#skInstr").value = s ? s.instructions : ""; $("#skTools").value = s ? (s.tools_hint || "") : "";
    $("#skForm").classList.remove("hidden"); $("#skName").focus();
  }
  $("#skAddBtn").addEventListener("click", function () { if ($("#skForm").classList.contains("hidden") || sk.editId) showSkForm(null); else $("#skForm").classList.add("hidden"); });
  $("#skCancel").addEventListener("click", function () { $("#skForm").classList.add("hidden"); sk.editId = null; });
  $("#skSave").addEventListener("click", function () {
    var b = { name: $("#skName").value.trim(), triggers: $("#skTriggers").value.trim(), instructions: $("#skInstr").value.trim(), tools_hint: $("#skTools").value.trim() };
    if (!b.name || !b.triggers || !b.instructions) return toast("Add a name, triggers and the playbook");
    var editing = sk.editId;
    (editing ? api("/api/skills/" + editing, { method: "PATCH", body: b }) : api("/api/skills", { method: "POST", body: b }))
      .then(function () { toast(editing ? "Skill updated" : "Skill saved"); $("#skForm").classList.add("hidden"); sk.editId = null; loadSkills(); })
      .catch(function (e) { toast(e.message); });
  });
  $("#skList").addEventListener("change", function (e) {
    if (!e.target.matches("[data-sk-toggle]")) return;
    var id = e.target.closest(".sk").dataset.id, on = e.target.checked;
    api("/api/skills/" + id, { method: "PATCH", body: { enabled: on } }).then(function () { toast("Skill " + (on ? "on" : "off")); loadSkills(); })
      .catch(function (e2) { toast(e2.message); loadSkills(); });
  });
  $("#skList").addEventListener("click", function (e) {
    var card = e.target.closest(".sk"); if (!card) return;
    var s = skById(card.dataset.id); if (!s) return;
    if (e.target.closest("[data-sk-del]")) {
      if (!confirm('Delete the skill "' + s.name + '"?')) return;
      api("/api/skills/" + s.id, { method: "DELETE" }).then(function () { toast("Skill deleted"); loadSkills(); }).catch(function (e2) { toast(e2.message); });
    } else if (e.target.closest("[data-sk-edit]")) { showSkForm(s); }
    else if (e.target.closest("[data-sk-view]") || e.target.closest(".sk-name")) {
      openSheetText(s.name, (SK_SRC[s.source] || s.source) + " · triggers: " + (s.trigger_list || []).join(", "), s.instructions + (s.tools_hint ? "\n\nTools: " + s.tools_hint : ""));
    }
  });
  $("#skTestBtn").addEventListener("click", function () {
    var t = prompt("Type a message to see which skill and notes Gracie would use:"); if (!t || !t.trim()) return;
    Promise.all([api("/api/skills/match?q=" + encodeURIComponent(t)), api("/api/context?q=" + encodeURIComponent(t))]).then(function (r) {
      var m = r[0].match, c = r[1];
      $("#skStatus").textContent = (m ? "Skill: " + m.name + " (score " + m.score + ")" : "No skill matched") + " · " +
        (c.docs && c.docs.length ? "Context: " + c.docs.join(", ") : "No notes pulled") + " · " + ((r[0].ms || 0) + (c.ms || 0)).toFixed(1) + " ms";
    }).catch(function (e) { toast(e.message); });
  });

  // ---------- settings
  var PERM_LABEL = { pi_vitals: "Pi vitals", docker_inspect: "Docker status & logs", docker_restart: "Docker restarts", usb_and_maidbot: "USB files & Maid Bot", memory_write: "Save memories", web_access: "Web search & fetch", knowledge: "Knowledge base", routines: "Routines", skills: "Skills" };
  function permLabel(k) { return PERM_LABEL[k] || String(k).replace(/_/g, " ").replace(/^./, function (c) { return c.toUpperCase(); }); }
  function rangeFill(el) { var p = (el.value - el.min) / (el.max - el.min) * 100; el.style.setProperty("--p", p + "%"); }
  function saveSettings(patch, msg) {
    return api("/api/settings", { method: "POST", body: patch }).then(function (j) {
      state.settings = j.settings;
      if (state.meta && j.engine) { state.meta.engine = j.engine; state.meta.turbo_api_key_set = j.turbo_api_key_set; state.meta.turbo_api_key_hint = j.turbo_api_key_hint; }
      renderSettings(); toast(msg || "Saved");
    })
      .catch(function (e) { toast("Not saved: " + e.message); renderSettings(); });
  }
  function loadSettings() {
    return Promise.all([api("/api/settings"), api("/api/ollama")]).then(function (r) {
      state.meta = r[0]; state.settings = r[0].settings; state.ollama = r[1];
      renderSettings();
    }).catch(function (e) { toast(e.message); });
  }
  function renderSettings() {
    var s = state.settings, meta = state.meta, ol = state.ollama;
    if (!s || !meta || !ol) return;
    var models = ol.models.map(function (m) { return m.name; });
    if (models.indexOf(s.model) < 0) models.unshift(s.model);
    $("#setModel").innerHTML = models.map(function (n) { var m = ol.models.filter(function (x) { return x.name === n; })[0]; return '<option value="' + esc(n) + '"' + (n === s.model ? " selected" : "") + ">" + esc(n) + (m && m.parameter_size ? " · " + esc(m.parameter_size) : "") + "</option>"; }).join("");
    var t = $("#setTemp"); t.value = s.temperature; $("#tempVal").textContent = Number(s.temperature).toFixed(2); rangeFill(t);
    $$("#setCtx button").forEach(function (b) { b.classList.toggle("on", +b.dataset.v === +s.num_ctx); });
    $("#ctxVal").textContent = s.num_ctx + " tokens";
    var p = $("#setPredict"); p.value = s.num_predict; $("#predVal").textContent = s.num_predict; rangeFill(p);
    var env = ol.env, loaded = ol.status.loaded[0];
    var kv = [["version", ol.version], ["loaded", loaded ? loaded.name + " (" + loaded.size_gib + " GiB, ctx " + loaded.context + ")" : "none"], ["keep_alive", env.OLLAMA_KEEP_ALIVE === "-1" ? "forever (-1)" : env.OLLAMA_KEEP_ALIVE || "default 5m"], ["num_thread", ol.num_thread]];
    Object.keys(env).forEach(function (k) { if (k !== "OLLAMA_KEEP_ALIVE") kv.push([k.replace("OLLAMA_", "").toLowerCase(), env[k]]); });
    $("#runtimeKv").innerHTML = '<dl class="kv">' + kv.map(function (x) { return "<dt>" + esc(x[0]) + "</dt><dd>" + esc(x[1]) + "</dd>"; }).join("") + "</dl>";
    renderBrainSettings();
    renderPersona();
    $("#permList").innerHTML = Object.keys(meta.permissions).map(function (k) {
      return '<label class="row"><div class="row-main" style="white-space:normal"><div class="row-l">' + esc(permLabel(k)) + '</div><div class="row-sub" style="white-space:normal">' + esc(meta.permissions[k]) +
        '</div></div><span class="switch"><input type="checkbox" data-perm="' + k + '"' + (s["perm_" + k] ? " checked" : "") + "><span></span></span></label>";
    }).join("");
    renderV21Settings();
  }
  $("#setModel").addEventListener("change", function (e) { saveSettings({ model: e.target.value }, "Model set to " + e.target.value); });
  $("#setTemp").addEventListener("input", function (e) { $("#tempVal").textContent = Number(e.target.value).toFixed(2); rangeFill(e.target); });
  $("#setTemp").addEventListener("change", function (e) { saveSettings({ temperature: +e.target.value }, "Temperature saved"); });
  $("#setPredict").addEventListener("input", function (e) { $("#predVal").textContent = e.target.value; rangeFill(e.target); });
  $("#setPredict").addEventListener("change", function (e) { saveSettings({ num_predict: +e.target.value }, "Max tokens saved"); });
  $("#setCtx").addEventListener("click", function (e) { var b = e.target.closest("button"); if (b) saveSettings({ num_ctx: +b.dataset.v }, "Context set to " + b.dataset.v + " — applies on next message"); });
  // ---------- v2.3.7: per-mode personalities (Default | Turbo | NSFW). NSFW has its own base persona - never Gracie's.
  var PERSONA_INFO = {
    "default": { label: "Default · Gracie (local)", hint: "Gracie's personality in Default mode (local Qwen). Gracie never sees NSFW chats.", ph: "e.g. Call me by my first name. Keep answers under 5 sentences. Encourage me with a Bible verse when I'm stressed." },
    turbo: { label: "Turbo · Gracie (cloud)", hint: "Gracie's personality in Turbo mode (cloud). Leave empty to reuse your Default instructions.", ph: "Empty = same as Default. e.g. Go deeper on coding and explain your steps." },
    nsfw: { label: "NSFW · separate creative persona", hint: "The separate NSFW persona (local, uncensored). It is not Gracie and never gets Gracie's persona, instructions or memories.", ph: "e.g. Write in third person past tense. Lean dark and cinematic. Keep my lore consistent." }
  };
  var personaDraft = {};
  function personaMode() { return state.personaMode || curMode(); }
  function renderPersona() {
    var s = state.settings, meta = state.meta; if (!s || !meta) return;
    var m = personaMode(), info = PERSONA_INFO[m], ta = $("#setPersona");
    $$("#personaSeg button").forEach(function (b) { var on = b.getAttribute("data-m") === m; b.classList.toggle("on", on); b.setAttribute("aria-pressed", on ? "true" : "false"); });
    $("#personaHint").textContent = info.hint;
    $("#basePersonaSum").textContent = m === "nsfw" ? "NSFW mode's core persona (built in, not Gracie)" : "Gracie's core persona (built in)";
    $("#basePersona").textContent = m === "nsfw" ? (meta.nsfw_persona || "") : meta.base_persona;
    $("#personaLabel").textContent = "Custom instructions · " + info.label;
    ta.placeholder = info.ph;
    if (document.activeElement !== ta || ta.dataset.m !== m) ta.value = personaDraft[m] != null ? personaDraft[m] : (s["persona_" + m] || "");
    ta.dataset.m = m;
    $("#personaSection").classList.toggle("nsfw", m === "nsfw");
  }
  $("#setPersona").addEventListener("input", function (e) { personaDraft[e.target.dataset.m || personaMode()] = e.target.value; });
  $("#personaSeg").addEventListener("click", function (e) {
    var b = e.target.closest("button[data-m]"); if (!b) return;
    state.personaMode = b.getAttribute("data-m"); renderPersona();
  });
  $("#personaSave").addEventListener("click", function () {
    var m = personaMode(), patch = {}; patch["persona_" + m] = $("#setPersona").value;
    saveSettings(patch, (m === "nsfw" ? "NSFW" : m === "turbo" ? "Turbo" : "Default") + " personality saved").then(function () { delete personaDraft[m]; renderPersona(); });
  });
  $("#personaReset").addEventListener("click", function () {
    var m = personaMode(), name = m === "nsfw" ? "NSFW mode's" : (m === "turbo" ? "Gracie's Turbo" : "Gracie's Default");
    if (!confirm("Reset " + name + " custom instructions?")) return;
    var patch = {}; patch["persona_" + m] = ""; delete personaDraft[m]; $("#setPersona").value = "";
    saveSettings(patch, "Personality reset to default");
  });
  $("#permList").addEventListener("change", function (e) {
    var k = e.target.dataset.perm; if (!k) return;
    var patch = {}; patch["perm_" + k] = e.target.checked;
    saveSettings(patch, permLabel(k) + (e.target.checked ? " enabled" : " disabled"));
  });
  function warm(btn) {
    var label = btn.textContent; btn.disabled = true; btn.textContent = "Warming…";
    api("/api/ollama/warm", { method: "POST", body: {} }).then(function (j) {
      toast(j.model + (j.load_s > 1 ? " loaded in " + j.load_s + "s" : " is already hot"));
      if (state.tab === "settings") loadSettings(); if (state.tab === "system") loadSystem(true); loadHealth();
    }).catch(function (e) { toast("Warm failed: " + e.message); }).then(function () { btn.disabled = false; btn.textContent = label; });
  }
  $("#warmBtn").addEventListener("click", function (e) { warm(e.currentTarget); });
  $("#clearHistBtn").addEventListener("click", function () {
    if (!confirm("Clear this chat" + (state.convTitle ? " (“" + state.convTitle + "”)" : "") + "? Other chats, memories and settings stay.")) return;
    api("/api/history/clear", { method: "POST", body: { conversation_id: state.conv } }).then(function (j) { msgs.innerHTML = ""; $("#chatEmpty").classList.remove("hidden"); toast("Cleared " + j.cleared + " messages"); }).catch(function (e) { toast("Couldn't clear: " + e.message); });
  });


  // ---------- FILES tab: the only place for USB files, uploads & Maid Bot
  var fx = { sub: "browse", root: "usb-files", path: "", writable: true, target: null, busy: false };
  var ROOT_LABEL = { "usb-files": "USB Files", media: "Media", "lore-bibles": "Lore Bibles" };
  function setFilesSub(sub) {
    fx.sub = sub;
    $$("#filesSeg button").forEach(function (b) { b.classList.toggle("on", b.dataset.sub === sub); });
    $("#files-browse").classList.toggle("hidden", sub !== "browse");
    $("#files-maid").classList.toggle("hidden", sub !== "maid");
    if (mp.last) renderMaidLive(mp.last);
    loadFilesTab();
  }
  $("#filesSeg").addEventListener("click", function (e) { var b = e.target.closest("button"); if (b) setFilesSub(b.dataset.sub); });
  function loadFilesTab() { pollDownloads(); return fx.sub === "maid" ? loadMaid() : loadFiles(fx.root, fx.path); }
  function loadFiles(root, path) {
    fx.root = root; fx.path = path || "";
    var seq = fx.seq = (fx.seq || 0) + 1;   // v2.3.3: ignore stale folder responses after fast taps
    $$("#fileRoots button").forEach(function (b) { b.classList.toggle("on", b.dataset.root === root); });
    return api("/api/files?root=" + encodeURIComponent(root) + "&path=" + encodeURIComponent(fx.path)).then(function (j) {
      if (seq !== fx.seq) return;
      fx.path = j.path; fx.writable = !j.read_only;
      var crumbs = '<button data-path="">' + esc(ROOT_LABEL[root]) + "</button>", acc = [];
      j.crumbs.forEach(function (c) { acc.push(c); crumbs += '<span class="sep">/</span><button data-path="' + esc(acc.join("/")) + '">' + esc(c) + "</button>"; });
      $("#crumbs").innerHTML = crumbs;
      var inHopper = root === "usb-files" && (fx.path === "Downloads" || fx.path.indexOf("Downloads/") === 0);
      $("#mkdirBtn").classList.toggle("hidden", !fx.writable);
      $("#fileActions").classList.toggle("two", !fx.writable);
      $("#filesNote").textContent = !fx.writable ? "Lore Bibles is read-only. Tap a folder to open it, or a file to preview it. Sorter and Manual Upload save to USB Files."
        : inHopper ? "This is the Downloads hopper. Files here (from Sorter, FileZilla or ~/Downloads) get sorted by Maid Bot automatically. Existing files are never overwritten."
        : "Sorter drops files into Downloads for Maid Bot to sort automatically. Manual Upload lets you choose the exact folder. Existing files are never overwritten.";
      var rows = "";
      if (j.parent !== null) rows += '<button class="row file link up" data-path="' + esc(j.parent) + '"><span class="f-ic">' + svg('<path d="m15 18-6-6 6-6"/>') + '</span><div class="row-main"><div class="row-l">Back</div></div></button>';
      fx.entries = j.entries || [];
      rows += fx.entries.map(function (e, i) {
        var rel = (j.path ? j.path + "/" : "") + e.name;
        if (e.is_dir) return '<button class="row file link" data-path="' + esc(rel) + '"><span class="f-ic dir">' + svg(FILE_ICON.dir) + '</span><div class="row-main"><div class="row-l" title="' + esc(e.name) + '">' + esc(e.name) + '</div><div class="row-sub">' + (e.items == null ? "" : e.items + " item" + (e.items === 1 ? "" : "s") + " · ") + esc(e.mtime) + "</div></div>" + CHEV_R + "</button>";
        return '<div class="file-line"><button type="button" class="row file link" data-fidx="' + i + '"><span class="f-ic">' + svg(FILE_ICON[kindOf(e.ext)]) + '</span><div class="row-main"><div class="row-l" title="' + esc(e.name) + '">' + esc(e.name) + '</div><div class="row-sub">' + hsize(e.size) + " · " + esc(e.mtime) + '</div></div></button><button type="button" class="file-copy" data-copy-path="' + esc(ROOT_LABEL[root] + "/" + rel) + '" aria-label="Copy path of ' + esc(e.name) + '">' + ICON_COPY + "</button></div>";
      }).join("");
      if (!j.entries.length) rows += '<div class="row"><span class="muted">This folder is empty.</span></div>';
      if (j.truncated) rows += '<div class="row"><span class="muted">Showing the first 500 items.</span></div>';
      $("#fileList").innerHTML = rows;
    }).catch(function (e) { if (seq !== fx.seq) return; $("#fileList").innerHTML = '<div class="row"><span class="muted">Couldn\'t open folder: ' + esc(e.message) + "</span></div>"; });
  }
  $("#fileRoots").addEventListener("click", function (e) { var b = e.target.closest("button"); if (b) loadFiles(b.dataset.root, ""); });
  $("#crumbs").addEventListener("click", function (e) { var b = e.target.closest("button"); if (b) loadFiles(fx.root, b.dataset.path); });
  var IMG_EXT_RE = /\.(png|jpe?g|webp|gif)$/i;
  var TXT_EXT_RE = /\.(txt|md|markdown|json|csv|log|py|js|mjs|ts|html?|css|sh|ya?ml|xml|ini|conf|sql|diff)$/i;
  var fpCtrl = null;
  function closeFilePreview() {
    if (fpCtrl) { try { fpCtrl.abort(); } catch (e) {} fpCtrl = null; }
    $("#fpSheet").classList.add("hidden");
    $("#fpBackdrop").classList.add("hidden");
    $("#fpBody").innerHTML = "";
    restoreFocus();
  }
  function openFilePreview(entry) {
    var rel = (fx.path ? fx.path + "/" : "") + entry.name;
    var href = "/api/files/download?root=" + encodeURIComponent(fx.root) + "&path=" + encodeURIComponent(rel);
    var fullLabel = ROOT_LABEL[fx.root] + "/" + rel;
    var size = entry.size || 0;
    rememberFocus();
    $("#fpTitle").textContent = entry.name;
    $("#fpSub").textContent = hsize(size) + " · " + (entry.mtime || "");
    $("#fpCopyPath").onclick = function () { copyText(fullLabel).then(function (ok) { toast(ok ? "Path copied" : "Couldn't copy"); }); };
    var metaHtml = '<dl class="fp-meta"><dt>Name</dt><dd>' + esc(entry.name) + '</dd><dt>Size</dt><dd>' + esc(hsize(size)) + ' (' + size.toLocaleString() + ' B)</dd><dt>Modified</dt><dd>' + esc(entry.mtime || "–") + '</dd><dt>Path</dt><dd>' + esc(fullLabel) + '</dd></dl>';
    var btnsHtml = '<div class="fp-actions"><a class="btn gold" href="' + href + '" download="' + esc(entry.name) + '">Download</a><a class="btn" href="' + href + '" target="_blank" rel="noopener">Open in browser</a></div>';
    var isImg = IMG_EXT_RE.test(entry.name) && size <= 10 * 1024 * 1024;
    var isTxt = TXT_EXT_RE.test(entry.name) && size <= 512 * 1024;
    if (isImg) {
      $("#fpBody").innerHTML = '<img class="fp-img" src="' + href + '" alt="' + esc(entry.name) + '">' + metaHtml + btnsHtml;
    } else if (isTxt) {
      $("#fpBody").innerHTML = '<pre class="fp-pre">Loading preview…</pre>' + metaHtml + btnsHtml;
      if (fpCtrl) fpCtrl.abort();
      fpCtrl = window.AbortController ? new AbortController() : null;
      fetch(href, fpCtrl ? { signal: fpCtrl.signal } : undefined).then(function (r) { return r.text(); }).then(function (txt) {
        var pre = $(".fp-pre", $("#fpBody")); if (pre) pre.textContent = txt.slice(0, 120000);
      }).catch(function () { var pre = $(".fp-pre", $("#fpBody")); if (pre) pre.textContent = "Preview unavailable — use Download below."; });
    } else {
      var why = size > 10 * 1024 * 1024 ? "Large file (over 10 MB) — skipped inline preview to protect mobile memory." : "Binary or unsupported file type — download to open it.";
      $("#fpBody").innerHTML = '<p class="muted small" style="margin:0 0 12px">' + esc(why) + '</p>' + metaHtml + btnsHtml;
    }
    $("#fpSheet").classList.remove("hidden");
    $("#fpBackdrop").classList.remove("hidden");
    focusDialog($("#fpSheet"));
  }
  $("#fpClose").addEventListener("click", closeFilePreview);
  $("#fpBackdrop").addEventListener("click", closeFilePreview);
  $("#fileList").addEventListener("click", function (e) {
    var cp = e.target.closest("[data-copy-path]");
    if (cp) { e.preventDefault(); var pth = cp.dataset.copyPath; copyText(pth).then(function (ok) { if (ok) flashCopied(cp, false); toast(ok ? "Path copied: " + pth : "Couldn't copy"); }); return; }
    var fi = e.target.closest("button[data-fidx]");
    if (fi && fx.entries && fx.entries[+fi.dataset.fidx]) { openFilePreview(fx.entries[+fi.dataset.fidx]); return; }
    var b = e.target.closest("button[data-path]"); if (b) { loadFiles(fx.root, b.dataset.path); $("#view-files").scrollTop = 0; } });

  var CHUNK_BYTES = 3 * 1024 * 1024;   // 3 MB zero-copy sequential chunks (iOS jetsam safe)
  var upState = { cancelled: false, xhr: null, uploadId: "" };
  function makeUploadId() {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID().replace(/-/g, "");
    var s = "u"; while (s.length < 24) s += Math.floor(Math.random() * 16).toString(16);
    return s;
  }
  function abortChunkUpload(uid) {
    if (!uid) return Promise.resolve();
    return fetch("/api/upload/abort", { method: "POST", headers: { "X-Upload-Id": uid, "Content-Type": "application/json" }, body: JSON.stringify({ upload_id: uid }) }).catch(function () {});
  }
  function sendOneChunk(blob, headers, onProg) {
    return new Promise(function (resolve, reject) {
      var xhr = new XMLHttpRequest();
      upState.xhr = xhr;
      xhr.open("POST", "/api/upload/chunk");
      xhr.timeout = 90000;
      xhr.setRequestHeader("Content-Type", "application/octet-stream");
      Object.keys(headers).forEach(function (k) { xhr.setRequestHeader(k, String(headers[k])); });
      xhr.upload.onprogress = function (ev) { if (ev.lengthComputable && onProg) onProg(ev.loaded); };
      xhr.onload = function () {
        upState.xhr = null;
        var j = {}; try { j = JSON.parse(xhr.responseText || "{}"); } catch (e) {}
        if (xhr.status >= 200 && xhr.status < 300) resolve(j);
        else reject(new Error(j.error || ("HTTP " + xhr.status)));
      };
      xhr.onerror = function () { upState.xhr = null; reject(new Error("connection dropped")); };
      xhr.ontimeout = function () { upState.xhr = null; reject(new Error("chunk timed out")); };
      xhr.onabort = function () { upState.xhr = null; reject(new Error("cancelled")); };
      xhr.send(blob);
    });
  }
  function uploadOne(file, target, idx, total) {
    var uid = makeUploadId();
    upState.uploadId = uid;
    var fsize = file.size || 0;
    var totalChunks = Math.max(1, Math.ceil(fsize / CHUNK_BYTES));
    $("#upName").textContent = (total > 1 ? "(" + (idx + 1) + "/" + total + ") " : "") + file.name;
    var c = 0, lastRes = null;
    function sendChunkWithRetry(attempt) {
      if (upState.cancelled) return Promise.reject(new Error("cancelled"));
      var start = c * CHUNK_BYTES;
      var end = Math.min(fsize, start + CHUNK_BYTES);
      var slice = fsize === 0 ? new Blob([]) : file.slice(start, end);
      var headers = {
        "X-Upload-Id": uid,
        "X-Chunk-Index": c,
        "X-Total-Chunks": totalChunks,
        "X-Filename": encodeURIComponent(file.name),
        "X-Upload-Root": target.root,
        "X-Upload-Path": encodeURIComponent(target.path || ""),
        "X-Total-Size": fsize,
      };
      return sendOneChunk(slice, headers, function (loaded) {
        var pct = fsize > 0 ? Math.min(100, Math.round((start + loaded) / fsize * 100)) : 100;
        $("#upFill").style.width = pct + "%";
        $("#upPct").textContent = pct + "% (" + (c + 1) + "/" + totalChunks + ")";
      }).catch(function (err) {
        if (upState.cancelled || err.message === "cancelled" || attempt >= 3) throw err;
        var wait = [500, 1500, 3000][attempt] || 2000;
        $("#upPct").textContent = "Retry " + (attempt + 1) + "/3…";
        return new Promise(function (res) { setTimeout(res, wait); }).then(function () { return sendChunkWithRetry(attempt + 1); });
      });
    }
    function nextChunk() {
      if (upState.cancelled) return abortChunkUpload(uid).then(function () { throw new Error("cancelled"); });
      if (c >= totalChunks) return Promise.resolve(lastRes);
      return sendChunkWithRetry(0).then(function (j) {
        lastRes = j; c++;
        var pct = fsize > 0 ? Math.min(100, Math.round((Math.min(fsize, c * CHUNK_BYTES)) / fsize * 100)) : 100;
        $("#upFill").style.width = pct + "%";
        $("#upPct").textContent = pct + "% (" + Math.min(c, totalChunks) + "/" + totalChunks + ")";
        return nextChunk();
      });
    }
    return nextChunk().catch(function (err) {
      return abortChunkUpload(uid).then(function () { throw err; });
    });
  }
  $("#upCancelBtn").addEventListener("click", function () {
    upState.cancelled = true;
    if (upState.xhr) try { upState.xhr.abort(); } catch (e) {}
    if (upState.uploadId) abortChunkUpload(upState.uploadId);
    toast("Upload cancelled");
  });
  function startUpload(target) {
    if (fx.busy) return toast("An upload is already running");
    fx.target = target; $("#fileInput").value = ""; $("#fileInput").click();
  }
  $("#uploadHereBtn").addEventListener("click", function () { openMup(); });
  $("#uploadHopperBtn").addEventListener("click", function () { startUpload({ root: "usb-files", path: "Downloads", label: "Downloads", inbox: true }); });
  $("#fileInput").addEventListener("change", function (e) {
    var files = Array.prototype.slice.call(e.target.files || []), target = fx.target;
    if (!files.length || !target) return;
    runUploads(files, target);
  });
  function runUploads(files, target) {
    upState.cancelled = false; upState.uploadId = ""; fx.busy = true; $("#uploadProg").classList.remove("hidden"); $("#upFill").style.width = "1%"; $("#upPct").textContent = "0%";
    var done = [], renamed = 0, i = 0;
    function next() {
      if (i >= files.length) return Promise.resolve();
      var f = files[i];
      return uploadOne(f, target, i, files.length).then(function (j) { (j.saved || []).forEach(function (s) { done.push(s); if (s.renamed) renamed++; }); i++; return next(); });
    }
    next().then(function () {
      toast("Uploaded " + done.length + " file" + (done.length === 1 ? "" : "s") + " to " + target.label + (renamed ? " (" + renamed + " renamed to avoid overwriting)" : "") + (target.inbox ? " · Maid Bot will sort it" : ""));
    }).catch(function (err) { if (err.message !== "cancelled") toast("Upload failed: " + err.message); })
      .then(function () {
        fx.busy = false; $("#uploadProg").classList.add("hidden");
        if (target.inbox) maidKick();   // Sorter: watch Maid Bot pick it up
        if (fx.sub === "browse") { if (target.go) loadFiles(target.root, target.path); else loadFiles(fx.root, fx.path); }
      });
  }
  $("#mkdirBtn").addEventListener("click", function () {
    var name = prompt("New folder name in " + ROOT_LABEL[fx.root] + (fx.path ? "/" + fx.path : "") + ":");
    if (!name || !name.trim()) return;
    api("/api/files/mkdir", { method: "POST", body: { root: fx.root, path: fx.path, name: name.trim() } })
      .then(function (j) { toast("Created " + j.name); loadFiles(fx.root, fx.path); })
      .catch(function (e) { toast("Couldn't create folder: " + e.message); });
  });

  function loadMaid() {
    return api("/api/maidbot").then(renderMaid).catch(function (e) { $("#maidCard").innerHTML = '<div class="row"><span class="muted">Couldn\'t read Maid Bot: ' + esc(e.message) + "</span></div>"; });
  }
  function renderMaid(mb) {
      mp.last = mb;
      renderMaidLive(mb);
      var on = mb.active === "active";
      $("#maidCounts").textContent = on ? "Running" : (mb.active || "unknown");
      $("#maidStats").innerHTML =
        tile("Downloads", mb.downloads_count == null ? "–" : mb.downloads_count, "hopper · waiting to sort") +
        tile("Inbox", mb.inbox_count == null ? "–" : mb.inbox_count, "waiting to sort") +
        tile("Taildrop", mb.taildrop_count == null ? "–" : mb.taildrop_count, "waiting to sort");
      $("#maidCard").innerHTML = '<div class="row"><div class="row-main"><div class="row-l">maid-bot.service</div><div class="row-sub">Since ' + esc(mb.since || "–") + '</div></div><span class="status"><span class="dot ' + (on ? "ok" : "bad") + '"></span>' + esc(mb.sub || mb.active) + "</span></div>" +
        (mb.recent.length ? mb.recent.slice(0, 15).map(function (x) {
          return '<div class="row"><div class="row-main"><div class="row-l feed-file">' + esc(x.file) + '</div><div class="row-sub">' + esc(x.time.slice(5, 16)) + " → " + esc(x.dest.replace("/mnt/usbdata/", "").replace(/\/[^/]+$/, "/")) + " · " + esc(x.method) + "</div></div></div>";
        }).join("") : '<div class="row"><span class="muted">Nothing sorted yet.</span></div>');
  }
  $("#maidUploadBtn").addEventListener("click", function () { startUpload({ root: "usb-files", path: "Downloads", label: "Downloads", inbox: true }); });
  $("#maidBrowseHopper").addEventListener("click", function () { fx.root = "usb-files"; fx.path = "Downloads"; setFilesSub("browse"); });

  // ---------- v2.3.6: live Maid Bot status bar (what it's sorting and where to) + smart polling on the Files tab
  var mp = { timer: 0, kickUntil: 0, kickAt: 0, last: null, lastDoneKey: "" };
  var HOPPER_RE = /^(Downloads|Inbox|taildrop)(\/|$)/;
  function maidWaiting(mb) { return (mb.downloads_count || 0) + (mb.inbox_count || 0) + (mb.taildrop_count || 0); }
  function maidSorting(mb) { var ls = mb && mb.live_status; return !!(ls && ls.state === "sorting" && mb.active === "active"); }
  function relAgo(sec) {
    if (!sec) return "";
    var s = Math.max(0, Math.round(Date.now() / 1000 - sec));
    return s < 45 ? "just now" : s < 3600 ? Math.round(s / 60) + " min ago" : s < 86400 ? Math.round(s / 3600) + " h ago" : new Date(sec * 1000).toLocaleDateString();
  }
  function lastDone(mb) {
    var ld = mb.live_status && mb.live_status.last_done;
    if (ld && ld.file) return ld;
    var r = mb.recent && mb.recent[0];   // older Maid Bot builds: fall back to the sort log
    if (!r) return null;
    var dest = String(r.dest || "").replace("/mnt/usbdata/files/", "").replace("/mnt/usbdata/", "").replace(/\/[^/]+$/, "");
    var t = Date.parse(String(r.time || "").replace(" ", "T"));
    return { file: String(r.file || "").split("/").pop(), destination: dest, at: isNaN(t) ? 0 : t / 1000 };
  }
  function renderMaidLive(mb) {
    var el = $("#maidLive"); if (!el || !mb) return;
    // hopper counts include folders and files Maid Bot can't sort, so they only mean "about to sort" right after a Sorter upload
    var ls0 = mb.live_status || {};
    // the Sorter upload has been handled once Maid Bot is idle again with a sort finished after it
    if (mp.kickUntil && ls0.state === "idle" && ls0.last_done && ls0.last_done.at && ls0.last_done.at * 1000 >= mp.kickAt) mp.kickUntil = 0;
    var ls = ls0, on = mb.active === "active", sorting = maidSorting(mb), kicked = Date.now() < mp.kickUntil, w = kicked ? maidWaiting(mb) : 0, l, s, cls;
    if (sorting) {
      var moving = ls.stage === "moving" && ls.destination;
      cls = "sorting";
      l = "<span>" + (moving ? "Sorting" : "Classifying") + "</span><b>" + esc(ls.file || "a file") + "</b>" + (moving ? "" : "<span>…</span>");
      s = moving ? esc(ls.source || "hopper") + " → " + esc(ls.destination) : "Choosing a folder · from " + esc(ls.source || "hopper");
      if (w > 1) s += " · " + (w - 1) + " more in the hopper";
      el.title = (ls.file || "") + (moving ? " → " + ls.destination : "");
    } else if (!on) {
      cls = "stopped"; l = '<span class="solo">Maid Bot is ' + esc(mb.active || "not running") + "</span>"; s = "Files wait in Downloads until it runs again";
      el.title = "";
    } else {
      var ld = lastDone(mb);
      cls = w ? "queued" : "idle";
      l = w ? '<span class="solo">Up next · ' + w + " file" + (w === 1 ? "" : "s") + " in the hopper</span>" : ld ? "<span>Idle · Last sorted</span><b>" + esc(ld.file) + "</b>" : '<span class="solo">Idle · Watching Downloads, Inbox &amp; Taildrop</span>';
      s = w ? "Maid Bot sorts new files within about 10 seconds" : ld ? "→ " + esc(ld.destination || "sorted") + (ld.at ? " · " + relAgo(ld.at) : "") : "Drop files with Sorter and they're filed automatically";
      el.title = ld ? ld.file + " → " + (ld.destination || "") : "";
    }
    el.className = "maid-live " + cls;
    $("#maidLiveL").innerHTML = l; $("#maidLiveS").innerHTML = s;
    el.classList.toggle("hidden", !(fx.sub === "maid" || sorting || w > 0));
    // a sort finished while looking at a hopper folder: refresh the list so the file disappears
    var ldk = ls.last_done ? (ls.last_done.file + "|" + ls.last_done.at) : "";
    if (ldk && mp.lastDoneKey && ldk !== mp.lastDoneKey && fx.sub === "browse" && fx.root === "usb-files" && HOPPER_RE.test(fx.path) && !fx.busy) loadFiles(fx.root, fx.path);
    if (ldk) mp.lastDoneKey = ldk;
  }
  // v2.3.8: media download banner (Files tab), shown only while a download is active or recently finished
  var dl = { timer: 0 };
  function dlWhen(ts) { var t = Date.parse(String(ts || "").replace(" ", "T")); return isNaN(t) ? 0 : t; }
  function renderDownloads(d) {
    var el = $("#dlLive"); if (!el) return;
    var jobs = (d && d.jobs) || [], act = jobs.filter(function (j) { return /^(queued|searching|downloading|tagging)$/.test(j.status); });
    var recent = jobs.filter(function (j) { var t = dlWhen(j.finished_at); return /^(done|error)$/.test(j.status) && t && Date.now() - t < 10 * 60000; });
    var j = act.length ? act[act.length - 1] : recent[0], cls = "", l = "", s = "", pct = 0;
    if (!j) { el.classList.add("hidden"); return; }
    var name = j.chosen_title || j.query_or_url, m = j.metadata || {};
    if (act.length) {
      cls = "sorting"; pct = j.status === "downloading" ? Math.round(j.progress_pct || 0) : j.status === "tagging" ? 95 : 4;
      var verb = { queued: "Queued", searching: "Finding official source", downloading: "Downloading", tagging: "Tagging" }[j.status] || j.status;
      l = "<span>" + verb + (j.status === "downloading" ? " · " + pct + "%" : "") + "</span><b>" + esc(name) + "</b>";
      s = (j.kind === "video" ? "Video" : "Song") + (j.chosen_channel ? " · " + esc(j.chosen_channel) : "") + (j.source_badge ? " · " + esc(j.source_badge) : "") + (act.length > 1 ? " · " + (act.length - 1) + " more queued" : "");
    } else if (j.status === "done") {
      cls = "idle done"; pct = 100;
      l = "<span>Downloaded</span><b>" + esc(m.title || name) + "</b>";
      var tags = [m.artist, m.album, m.year].filter(Boolean).map(esc).join(" · ");
      s = (tags ? tags + " · " : "") + (m.metadata_source ? esc(m.metadata_source) + " · " : "") + esc(j.saved_to || "");
    } else {
      cls = "stopped"; pct = 0;
      l = "<span>Download failed</span><b>" + esc(name) + "</b>";
      s = esc(j.error || "unknown error");
    }
    el.className = "maid-live dl-live " + cls;
    $("#dlLiveL").innerHTML = l; $("#dlLiveS").textContent = ""; $("#dlLiveS").innerHTML = s;
    $("#dlFill").style.width = pct + "%";
    el.title = j.file_path || name;
    el.classList.remove("hidden");
  }
  function pollDownloads() {
    clearTimeout(dl.timer); dl.timer = 0;
    if (state.tab !== "files" || document.hidden) return;
    api("/api/downloads?limit=10").then(function (d) {
      renderDownloads(d);
      var act = (d.jobs || []).some(function (j) { return /^(queued|searching|downloading|tagging)$/.test(j.status); });
      dl.timer = setTimeout(pollDownloads, act ? 2500 : 15000);
    }).catch(function () { dl.timer = setTimeout(pollDownloads, 20000); });
  }
  function scheduleMaid(ms) {
    clearTimeout(mp.timer); mp.timer = 0;
    if (state.tab !== "files") return;
    mp.timer = setTimeout(pollMaid, ms);
  }
  function pollMaid() {
    mp.timer = 0;
    if (state.tab !== "files") return;
    if (document.hidden) return scheduleMaid(5000);
    api("/api/maidbot").then(function (mb) {
      if (state.tab !== "files") return;
      renderMaid(mb);
      var fast = maidSorting(mb) || Date.now() < mp.kickUntil;
      scheduleMaid(fast ? 2000 : 10000);
    }).catch(function () { scheduleMaid(15000); });
  }
  function maidKick() { mp.kickAt = Date.now() - 2000; mp.kickUntil = Date.now() + 45000; scheduleMaid(400); }

  // ---------- v2.3.6: Manual Upload — choose the destination folder, then the files
  var mup = { path: "", files: [], seq: 0 };
  function mupLabel(p) { return "USB Files" + (p ? " / " + p.split("/").join(" / ") : ""); }
  function openMup() {
    if (fx.busy) return toast("An upload is already running");
    mup.files = []; $("#mupInput").value = "";
    mup.path = fx.root === "usb-files" ? fx.path : "";
    if ($("#mupSheet").classList.contains("hidden")) rememberFocus();
    $("#mupSheet").classList.remove("hidden"); $("#mupBackdrop").classList.remove("hidden");
    renderMupFiles(); loadMupFolder(mup.path); focusDialog($("#mupSheet"));
  }
  function closeMup() {
    if ($("#mupSheet").classList.contains("hidden")) return;
    $("#mupSheet").classList.add("hidden"); $("#mupBackdrop").classList.add("hidden"); restoreFocus();
  }
  function loadMupFolder(path) {
    var seq = ++mup.seq;
    $("#mupFolders").innerHTML = '<div class="row"><span class="muted">Loading folders…</span></div>';
    return api("/api/files?root=usb-files&path=" + encodeURIComponent(path || "")).then(function (j) {
      if (seq !== mup.seq) return;
      mup.path = j.path || "";
      var crumbs = '<button type="button" data-path="">USB Files</button>', acc = [];
      j.crumbs.forEach(function (c) { acc.push(c); crumbs += '<span class="sep">/</span><button type="button" data-path="' + esc(acc.join("/")) + '">' + esc(c) + "</button>"; });
      $("#mupCrumbs").innerHTML = crumbs;
      var rows = "", dirs = j.entries.filter(function (e) { return e.is_dir; });
      if (j.parent !== null) rows += '<button type="button" class="row file link up" data-path="' + esc(j.parent) + '"><span class="f-ic">' + svg('<path d="m15 18-6-6 6-6"/>') + '</span><div class="row-main"><div class="row-l">Up one level</div></div></button>';
      rows += dirs.map(function (e) {
        var rel = (j.path ? j.path + "/" : "") + e.name;
        return '<button type="button" class="row file link" data-path="' + esc(rel) + '"><span class="f-ic dir">' + svg(FILE_ICON.dir) + '</span><div class="row-main"><div class="row-l" title="' + esc(e.name) + '">' + esc(e.name) + '</div><div class="row-sub">' + (e.items == null ? "Folder" : e.items + " item" + (e.items === 1 ? "" : "s")) + "</div></div>" + CHEV_R + "</button>";
      }).join("");
      if (!dirs.length) rows += '<div class="row"><span class="muted">No subfolders here. Files go straight into this folder.</span></div>';
      $("#mupFolders").innerHTML = rows;
      renderMupFiles();
    }).catch(function (e) { if (seq !== mup.seq) return; $("#mupFolders").innerHTML = '<div class="row"><span class="muted">Couldn\'t load folders: ' + esc(e.message) + "</span></div>"; });
  }
  function renderMupFiles() {
    var n = mup.files.length;
    $("#mupDest").textContent = mupLabel(mup.path);
    $("#mupHint").classList.toggle("hidden", !HOPPER_RE.test(mup.path));
    $("#mupFiles").textContent = n ? n + " file" + (n === 1 ? "" : "s") + ": " + mup.files.slice(0, 3).map(function (f) { return f.name; }).join(", ") + (n > 3 ? " +" + (n - 3) + " more" : "") : "No files chosen yet";
    $("#mupFiles").title = mup.files.map(function (f) { return f.name; }).join("\n");
    $("#mupGo").disabled = !n;
    $("#mupGo").textContent = n ? "Upload " + n + " file" + (n === 1 ? "" : "s") : "Upload";
    $("#mupPick").textContent = n ? "Change files" : "Choose files";
  }
  $("#mupCrumbs").addEventListener("click", function (e) { var b = e.target.closest("button[data-path]"); if (b) loadMupFolder(b.dataset.path); });
  $("#mupFolders").addEventListener("click", function (e) { var b = e.target.closest("button[data-path]"); if (b) { loadMupFolder(b.dataset.path); $("#mupBody").scrollTop = 0; } });
  $("#mupPick").addEventListener("click", function () { $("#mupInput").value = ""; $("#mupInput").click(); });
  $("#mupInput").addEventListener("change", function (e) { var f = Array.prototype.slice.call(e.target.files || []); if (f.length) { mup.files = f; renderMupFiles(); } });
  $("#mupGo").addEventListener("click", function () {
    if (!mup.files.length || fx.busy) return;
    var files = mup.files.slice(), p = mup.path;
    closeMup();
    runUploads(files, { root: "usb-files", path: p, label: mupLabel(p), inbox: HOPPER_RE.test(p), go: true });
  });
  $("#mupClose").addEventListener("click", closeMup);
  $("#mupBackdrop").addEventListener("click", closeMup);


  // ---------- v2.1: brain mode pill (Local / Turbo) in the Chat header
  function brainName(model) {
    var m = String(model || "");
    if (/gemini/i.test(m)) return "Gemini";
    if (/qwen/i.test(m)) return "Qwen";
    if (/llama/i.test(m)) return "Llama";
    if (/gpt/i.test(m)) return "GPT";
    if (/claude/i.test(m)) return "Claude";
    if (/grok/i.test(m)) return "Grok";
    if (/deepseek/i.test(m)) return "DeepSeek";
    if (/mistral|mixtral/i.test(m)) return "Mistral";
    return m.split(":")[0] || "model";
  }
  // v2.3.7: brain modes - Default (local Gracie), Turbo (cloud Gracie), NSFW (local uncensored, separate persona)
  var MODE_NAMES = { "default": "Default", turbo: "Turbo", nsfw: "NSFW" };
  function curMode() {
    var e = state.engine, s = state.settings;
    if (s && MODE_NAMES[s.brain_mode]) return s.brain_mode;
    if (e && MODE_NAMES[e.mode]) return e.mode;
    return e && e.engine === "turbo" ? "turbo" : "default";
  }
  function renderEngine(info) {
    if (!info || !info.label) return;
    state.engine = info;
    if (state.settings && MODE_NAMES[info.mode] && !info.fallback) state.settings.brain_mode = info.mode;
    var p = $("#enginePill"), mode = MODE_NAMES[info.mode] ? info.mode : (info.engine === "turbo" ? "turbo" : "default");
    var turbo = info.engine === "turbo", nsfw = info.engine === "nsfw";
    var word = nsfw ? "NSFW" : turbo ? "Turbo" : "Local";
    p.innerHTML = (nsfw ? ICON_FLAME : turbo ? ICON_BOLT : "") + "<span>" + word + '<span class="pill-model"> · ' + esc(brainName(info.model)) + "</span></span>" +
      '<svg class="pill-caret" viewBox="0 0 24 24" aria-hidden="true"><path d="m7 10 5 5 5-5"/></svg>';
    p.title = info.label + (info.turbo_missing ? " (Turbo has no API key yet)" : "");
    p.setAttribute("aria-label", "Brain mode: " + MODE_NAMES[mode] + " (" + info.label + (info.turbo_missing ? ", Turbo key missing, answering locally" : "") + "). Tap to switch.");
    p.classList.toggle("turbo", turbo);
    p.classList.toggle("nsfw", nsfw);
    p.classList.toggle("hidden", state.tab !== "chat");
    document.body.classList.toggle("mode-nsfw", nsfw);
    var inp = $("#input"); if (inp) inp.placeholder = nsfw ? "Message NSFW mode…" : "Message Gracie";
    var ce = $("#chatEmpty"); if (ce) ce.classList.toggle("nsfw", nsfw);
    applyMood(themeMode() === "pinned" ? (state.settings && state.settings.theme_mood) : activeMood, true);
    renderModeMenu();
  }
  function renderModeMenu() {
    var m = curMode();
    $$("#modeMenu [data-mode]").forEach(function (b) { b.setAttribute("aria-checked", b.getAttribute("data-mode") === m ? "true" : "false"); });
  }
  function openModeMenu() {
    var p = $("#enginePill"), menu = $("#modeMenu"), r = p.getBoundingClientRect();
    renderModeMenu();
    menu.classList.remove("hidden");
    var w = menu.offsetWidth, left = Math.max(8, Math.min(r.left, window.innerWidth - w - 8));
    menu.style.left = left + "px"; menu.style.top = Math.round(r.bottom + 8) + "px";
    p.setAttribute("aria-expanded", "true");
    var on = menu.querySelector('[aria-checked="true"]') || menu.querySelector("button"); if (on && !window.matchMedia("(pointer:coarse)").matches) on.focus();
  }
  function closeModeMenu() {
    var menu = $("#modeMenu"); if (!menu || menu.classList.contains("hidden")) return false;
    menu.classList.add("hidden"); $("#enginePill").setAttribute("aria-expanded", "false"); return true;
  }
  function modeKind(m) { return m === "nsfw" ? "nsfw" : "gabriel"; }
  function setBrainMode(mode, from) {
    var cur = curMode();
    if (mode === cur) { renderEngine(state.engine); return Promise.resolve(); }
    var go = function () {
      if (mode === "turbo" && !(state.meta && state.meta.turbo_api_key_set)) {
        openTurboSettings(); toast("Add a Turbo API key in Settings first"); renderBrainSettings(); return Promise.resolve();
      }
      var pill = $("#enginePill"); pill.disabled = true;
      var label = { "default": "Default mode · Gracie (local)", turbo: "Turbo mode · Gracie (cloud)", nsfw: "NSFW mode · uncensored local model" }[mode];
      return saveSettings({ brain_mode: mode }, label).then(function () {
        pill.disabled = false;
        loadHealth();
        // keep Gracie and NSFW chats separate: switching between them opens a fresh chat if this one has messages
        var hasMsgs = msgs.children.length > 0;
        if (modeKind(mode) !== modeKind(cur) && hasMsgs && state.convMode !== modeKind(mode) && !state.busy) {
          return api("/api/conversations", { method: "POST", body: {} }).then(function (j) {
            switchThread(j.conversation.id);
            toast(mode === "nsfw" ? "New NSFW chat · Gracie's chats stay separate" : "New chat with Gracie");
          }).catch(function () {});
        }
      });
    };
    if (state.meta && typeof state.meta.turbo_api_key_set === "boolean") return go();
    return api("/api/settings").then(function (j) { state.meta = j; state.settings = j.settings; return go(); });
  }
  function openTurboSettings() {
    if (state.tab !== "settings") setTab("settings");
    setTimeout(function () { var t = $("#turboSection"); if (t) t.scrollIntoView({ block: "start", behavior: "smooth" }); }, 300);
  }
  // v2.3.7: the pill opens a Default / Turbo / NSFW menu right from Chat
  $("#enginePill").addEventListener("click", function (e) {
    e.stopPropagation();
    if (!closeModeMenu()) openModeMenu();
  });
  $("#modeMenu").addEventListener("click", function (e) {
    var b = e.target.closest("[data-mode]"); if (!b) return;
    closeModeMenu();
    setBrainMode(b.getAttribute("data-mode"), "pill");
  });
  $("#modeMenu").addEventListener("keydown", function (e) {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    var items = $$("#modeMenu [data-mode]"), i = items.indexOf(document.activeElement);
    items[(i + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length].focus();
  });
  document.addEventListener("click", function (e) { if (!e.target.closest("#modeMenu") && !e.target.closest("#enginePill")) closeModeMenu(); });
  window.addEventListener("resize", function () { closeModeMenu(); });
  // Settings: Brain Mode dropdown + NSFW local model
  function renderBrainSettings() {
    var s = state.settings, meta = state.meta, ol = state.ollama; if (!s || !meta) return;
    var m = curMode(), bm = $("#brainMode");
    if (document.activeElement !== bm) bm.value = m;
    var keyOk = !!meta.turbo_api_key_set;
    $("#brainModeHint").textContent = m === "nsfw"
      ? "NSFW: uncensored local " + (s.nsfw_model || "model") + " with its own creative persona. Not Gracie; Gracie's chats, persona and memories stay separate."
      : m === "turbo" ? (keyOk ? "Turbo: Gracie thinks with " + s.turbo_model + " in the cloud; tools still run on the Pi." : "Turbo needs an API key below; until then Gracie answers locally.")
      : "Default: Gracie runs fully on the Pi with " + s.model + ".";
    $("#brainSection").classList.toggle("nsfw", m === "nsfw");
    var names = ol && ol.models ? ol.models.map(function (x) { return x.name; }) : [];
    if (s.nsfw_model && names.indexOf(s.nsfw_model) < 0) names.unshift(s.nsfw_model);
    var sel = $("#nsfwModel");
    sel.innerHTML = names.map(function (n) {
      var info = ol && ol.models ? ol.models.filter(function (x) { return x.name === n; })[0] : null;
      var tag = /abliterat|uncensor|dolphin/i.test(n) ? " · uncensored" : "";
      return '<option value="' + esc(n) + '"' + (n === s.nsfw_model ? " selected" : "") + ">" + esc(n) + (info && info.parameter_size ? " · " + esc(info.parameter_size) : "") + tag + "</option>";
    }).join("");
  }
  $("#brainMode").addEventListener("change", function (e) { setBrainMode(e.target.value, "settings").then(renderBrainSettings); });
  $("#nsfwModel").addEventListener("change", function (e) { saveSettings({ nsfw_model: e.target.value }, "NSFW model set to " + e.target.value).then(loadHealth); });

  // ---------- v2.1: SYSTEM tab = Status | Routines
  var sx = { sub: "status", routines: [], runs: [], editing: null };
  var KIND_LABEL = { system_health: "Health check", kb_reindex: "KB re-index", ai_prompt: "AI prompt", lore_sync: "Lore sync" };
  function setSysSub(sub) {
    sx.sub = sub;
    $$("#sysSeg button").forEach(function (b) { b.classList.toggle("on", b.dataset.sub === sub); });
    $("#sys-status").classList.toggle("hidden", sub !== "status");
    $("#sys-routines").classList.toggle("hidden", sub !== "routines");
    loadSysTab();
  }
  $("#sysSeg").addEventListener("click", function (e) { var b = e.target.closest("button"); if (b) setSysSub(b.dataset.sub); });
  function loadSysTab(silent) { return sx.sub === "routines" ? loadRoutines(silent) : loadSystem(silent); }
  function fmtWhen(s) {
    if (!s) return "never";
    var d = new Date(String(s).replace(" ", "T"));
    if (isNaN(d.getTime())) return s;
    var now = new Date(), tm = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    var day = function (off) { var x = new Date(now); x.setDate(now.getDate() + off); return x.toDateString(); };
    if (d.toDateString() === day(0)) return "today " + tm;
    if (d.toDateString() === day(1)) return "tomorrow " + tm;
    if (d.toDateString() === day(-1)) return "yesterday " + tm;
    return d.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" }) + " " + tm;
  }
  function rtCard(r) {
    var st = r.running ? "running" : (r.last_status || "");
    var sub = esc(r.schedule) + " · " + esc(KIND_LABEL[r.kind] || r.kind) + (r.notify ? " · push" : "") +
      (r.enabled ? (r.next_run ? " · next " + esc(fmtWhen(r.next_run)) : "") : " · paused");
    var last = r.running ? '<span class="rt-badge running">running</span><span class="muted small">working on it…</span>'
      : r.last_run_at ? '<span class="rt-badge ' + esc(st) + '">' + esc(st) + '</span><span class="muted small">' + esc(fmtWhen(r.last_run_at)) + "</span>"
      : '<span class="muted small">Not run yet</span>';
    return '<div class="card rt" data-id="' + r.id + '">' +
      '<div class="row"><div class="row-main"><div class="row-l">' + esc(r.name) + '</div><div class="row-sub">' + sub + "</div></div>" +
      '<span class="switch"><input type="checkbox" aria-label="Enabled" data-rt-toggle="' + r.id + '"' + (r.enabled ? " checked" : "") + "><span></span></span></div>" +
      '<div class="rt-last" data-rt-view="' + r.id + '"><div class="rt-top">' + last + "</div>" + (r.last_summary ? '<div class="rt-sum">' + esc(r.last_summary) + "</div>" : "") + "</div>" +
      '<div class="rt-actions"><button class="btn small gold" data-rt-run="' + r.id + '"' + (r.running ? " disabled" : "") + ">" + (r.running ? "Running…" : "Run now") + "</button>" +
      '<button class="btn small" data-rt-edit="' + r.id + '">Edit</button><button class="btn small ghost warn" data-rt-del="' + r.id + '">Delete</button></div></div>';
  }
  function loadRoutines(silent) {
    if (silent && (sx.editing !== null || sx.runBusy)) return Promise.resolve();
    return api("/api/routines").then(function (j) {
      sx.routines = j.routines; sx.runs = j.runs;
      $("#rtCount").textContent = j.routines.filter(function (r) { return r.enabled; }).length + " of " + j.routines.length + " on";
      $("#rtList").innerHTML = j.routines.length ? j.routines.map(rtCard).join("") : '<div class="card"><div class="row"><span class="muted">No routines yet. Tap + Add Routine.</span></div></div>';
    }).catch(function (e) { if (!silent) toast("Routines failed: " + e.message); });
  }
  function rtById(id) { return sx.routines.filter(function (r) { return String(r.id) === String(id); })[0]; }
  function openSheetText(title, sub, text) {
    state.logsFor = null; $("#sheetRefresh").classList.add("hidden");
    $("#sheetTitle").textContent = title; $("#sheetSub").textContent = sub; $("#sheetBody").textContent = text; $("#sheetBody").scrollTop = 0;
    showSheet();
  }
  function runLine(x) { return (x.started_at || "").slice(5, 16) + " · " + (x.routine_name || "#" + x.routine_id) + " · " + x.status + (x.notified ? " · pushed" : "") + "\n" + (x.summary || "") + "\n"; }
  function showRtForm(r) {
    sx.editing = r ? r.id : 0;
    $("#rtFormTitle").textContent = r ? "Edit routine" : "New routine";
    $("#rtName").value = r ? r.name : "";
    $("#rtKind").value = r ? r.kind : "system_health";
    $("#rtSchedule").value = r ? r.schedule : "daily 08:00";
    $("#rtPrompt").value = r ? (r.prompt || "") : "";
    $("#rtNotify").checked = r ? !!r.notify : true;
    $("#rtPrompt").classList.toggle("hidden", $("#rtKind").value !== "ai_prompt");
    $("#rtForm").classList.remove("hidden");
    $("#rtName").focus();
  }
  function hideRtForm() { sx.editing = null; $("#rtForm").classList.add("hidden"); }
  $("#rtAddBtn").addEventListener("click", function () { if (sx.editing === 0) hideRtForm(); else showRtForm(null); });
  $("#rtCancel").addEventListener("click", hideRtForm);
  $("#rtKind").addEventListener("change", function () { $("#rtPrompt").classList.toggle("hidden", $("#rtKind").value !== "ai_prompt"); });
  $("#rtSave").addEventListener("click", function () {
    var body = { name: $("#rtName").value.trim(), kind: $("#rtKind").value, schedule: $("#rtSchedule").value.trim(),
      prompt: $("#rtPrompt").value.trim(), notify: $("#rtNotify").checked };
    if (!body.name) return toast("Give the routine a name");
    var req = sx.editing ? api("/api/routines/" + sx.editing, { method: "PATCH", body: body }) : api("/api/routines", { method: "POST", body: Object.assign(body, { enabled: true }) });
    req.then(function () { toast(sx.editing ? "Routine updated" : "Routine added"); hideRtForm(); loadRoutines(); }).catch(function (e) { toast(e.message); });
  });
  $("#rtHistBtn").addEventListener("click", function () {
    api("/api/routines").then(function (j) {
      openSheetText("Recent runs", j.runs.length + " most recent", j.runs.length ? j.runs.map(runLine).join("\n") : "No runs yet.");
    }).catch(function (e) { toast(e.message); });
  });
  $("#rtList").addEventListener("change", function (e) {
    var id = e.target.dataset.rtToggle; if (!id) return;
    api("/api/routines/" + id, { method: "PATCH", body: { enabled: e.target.checked } })
      .then(function (j) { toast(j.routine.name + (j.routine.enabled ? " on" : " paused")); loadRoutines(); })
      .catch(function (e2) { toast(e2.message); loadRoutines(); });
  });
  $("#rtList").addEventListener("click", function (e) {
    var b = e.target.closest("[data-rt-run],[data-rt-edit],[data-rt-del],[data-rt-view]"); if (!b) return;
    var d = b.dataset;
    if (d.rtRun) {
      b.disabled = true; b.textContent = "Running…"; sx.runBusy = true;
      api("/api/routines/" + d.rtRun + "/run", { method: "POST", body: {} })
        .then(function (j) { toast(j.run.routine_name + ": " + j.run.status + (j.run.notified ? " · pushed" : "")); })
        .catch(function (e2) { toast("Run failed: " + e2.message); })
        .then(function () { sx.runBusy = false; loadRoutines(); });
    } else if (d.rtEdit) { showRtForm(rtById(d.rtEdit)); }
    else if (d.rtDel) {
      var r = rtById(d.rtDel);
      if (!confirm("Delete the routine \"" + (r ? r.name : "") + "\"?")) return;
      api("/api/routines/" + d.rtDel, { method: "DELETE" }).then(function () { toast("Routine deleted"); loadRoutines(); }).catch(function (e3) { toast(e3.message); });
    } else if (d.rtView) {
      var rv = rtById(d.rtView); if (!rv) return;
      var runs = sx.runs.filter(function (x) { return String(x.routine_id) === String(rv.id); });
      openSheetText(rv.name, rv.schedule + " · " + (KIND_LABEL[rv.kind] || rv.kind) + " · last " + fmtWhen(rv.last_run_at),
        (rv.last_summary || "Not run yet.") + (runs.length > 1 ? "\n\n— Earlier runs —\n" + runs.slice(1).map(runLine).join("\n") : ""));
    }
  });

  // ---------- v2.1: Settings - ntfy push alerts + Turbo Brain
  function renderV21Settings() {
    var s = state.settings, meta = state.meta; if (!s || !meta) return;
    $("#ntfyEnabled").checked = !!s.ntfy_enabled;
    $("#autoCtx").checked = s.auto_context !== false;
    var tu = (s.temp_unit || "F").toUpperCase();
    $$("#setTempUnit button").forEach(function (b) { var on = b.dataset.v === tu; b.classList.toggle("on", on); b.setAttribute("aria-pressed", on ? "true" : "false"); });
    renderAppearanceSettings();
    $("#ntfyTopic").textContent = s.ntfy_topic || "(not set)";
    if (document.activeElement !== $("#ntfyServer")) $("#ntfyServer").value = s.ntfy_server || "";
    var pr = meta.turbo_presets || {};
    if (!$("#turboPreset").options.length) $("#turboPreset").innerHTML = Object.keys(pr).map(function (k) { return '<option value="' + esc(k) + '">' + esc(pr[k].label) + "</option>"; }).join("");
    if (!state.turboDirty) { $("#turboPreset").value = s.turbo_preset; $("#turboBase").value = s.turbo_base_url || ""; $("#turboModel").value = s.turbo_model || ""; }
    renderTurboModelSeg();
    $("#turboKeyHint").textContent = meta.turbo_api_key_set ? "Saved " + meta.turbo_api_key_hint : "No key saved";
    $("#turboKey").placeholder = meta.turbo_api_key_set ? "Saved — paste a new key to replace" : "Paste API key";
    turboKeyLink();
    $("#turboSub").textContent = curMode() === "turbo" ? (meta.turbo_api_key_set ? "Active · " + s.turbo_model + " · falls back to local" : "Selected, but no API key yet — using local") : (meta.turbo_api_key_set ? "Ready · pick Turbo in Brain Mode to use " + s.turbo_model : "Not set up · add a key to enable Turbo mode");
    renderEngine(meta.engine);
    var eng = meta.engine || {};
    $("#aboutNote").textContent = "Gracie v" + (meta.version || APP_VERSION) + (eng.engine === "turbo" ? " · thinking with Turbo (" + eng.model + "), tools on the Pi." : eng.engine === "nsfw" ? " · NSFW mode uses " + eng.model + " locally on the Pi." : " runs entirely on the Pi.");
  }
  // v2.3.2: Turbo model presets (Fast / Coding / Deep) - a tap fills the Model box and saves through the normal Turbo save flow
  function renderTurboModelSeg() {
    var seg = $("#turboModelSeg"), row = $("#turboModelRow"); if (!seg || !row) return;
    var list = (state.meta && state.meta.turbo_model_presets) || [];
    var show = $("#turboPreset").value === "gemini" && list.length > 0;
    row.style.display = show ? "" : "none"; if (!show) return;
    if (seg.children.length !== list.length) seg.innerHTML = list.map(function (p) { var parts = String(p.label).split(" · "); return '<button type="button" data-model="' + esc(p.model) + '" title="' + esc(p.model) + '"><b>' + esc(parts[0]) + "</b>" + (parts[1] ? "<small>" + esc(parts.slice(1).join(" · ")) + "</small>" : "") + "</button>"; }).join("");
    var cur = $("#turboModel").value.trim(), hit = null;
    list.forEach(function (p) { if (p.model === cur) hit = p; });
    Array.prototype.forEach.call(seg.children, function (b) { var on = b.getAttribute("data-model") === cur; b.classList.toggle("on", on); b.setAttribute("aria-pressed", on ? "true" : "false"); });
    $("#turboModelHint").textContent = hit ? hit.model + " — " + hit.note : (cur ? "Custom model: " + cur + " (any model name works in the box below)" : "Pick a preset, or type any model name below");
  }
  $("#turboModelSeg").addEventListener("click", function (e) {
    var b = e.target.closest("button[data-model]"); if (!b) return;
    $("#turboModel").value = b.getAttribute("data-model"); state.turboDirty = true; renderTurboModelSeg();
    $("#turboSave").click();
  });
  $("#turboPreset").addEventListener("change", renderTurboModelSeg);
  $("#turboModel").addEventListener("input", renderTurboModelSeg);
  function turboKeyLink() {
    var p = (state.meta && state.meta.turbo_presets || {})[$("#turboPreset").value] || {};
    if (p.free_note) { $("#turboKeyLink").innerHTML = 'Free key: <a href="' + esc(p.keys) + '" target="_blank" rel="noopener">' + esc(p.keys.replace("https://", "")) + "</a> (" + esc(p.free_note) + ")"; return; }
    $("#turboKeyLink").innerHTML = p.keys ? 'Get a key: <a href="' + esc(p.keys) + '" target="_blank" rel="noopener">' + esc(p.keys.replace("https://", "")) + "</a>" : "Any OpenAI-compatible /chat/completions API with tool calling.";
  }
  $("#autoCtx").addEventListener("change", function (e) { saveSettings({ auto_context: e.target.checked }, e.target.checked ? "Auto-context on" : "Auto-context off"); });
  $("#setTempUnit").addEventListener("click", function (e) {
    var b = e.target.closest("button[data-v]"); if (!b) return;
    var v = b.dataset.v;
    saveSettings({ temp_unit: v }, "Temperature unit set to °" + v).then(function () { if (state.tab === "system") loadSysTab(true); });
  });
  var _tmSeg = $("#themeModeSeg");
  if (_tmSeg) _tmSeg.addEventListener("click", function (e) {
    var b = e.target.closest("button[data-tm]"); if (!b) return;
    var tm = b.dataset.tm;
    if (state.settings) state.settings.theme_mode = tm;
    renderAppearanceSettings();
    saveSettings({ theme_mode: tm }, tm === "auto" ? "Auto Mood enabled" : "Theme pinned to " + (MOOD_LABELS[validMood(state.settings && state.settings.theme_mood)] || "Content"));
  });
  var _mGrid = $("#moodGrid");
  if (_mGrid) _mGrid.addEventListener("click", function (e) {
    var b = e.target.closest("button[data-mood]"); if (!b) return;
    var md = validMood(b.dataset.mood);
    if (state.settings) state.settings.theme_mood = md;
    activeMood = md;
    applyMood(md, true);
    renderAppearanceSettings();
    saveSettings({ theme_mood: md }, (themeMode() === "pinned" ? "Theme pinned: " : "Resting mood: ") + (MOOD_LABELS[md] || md));
  });
  $("#ntfyEnabled").addEventListener("change", function (e) { saveSettings({ ntfy_enabled: e.target.checked }, "Push alerts " + (e.target.checked ? "on" : "off")); });
  $("#ntfyCopy").addEventListener("click", function () {
    var t = (state.settings || {}).ntfy_topic || ""; if (!t) return;
    copyText(t).then(function (ok) { toast(ok ? "Topic copied" : "Couldn't copy — long-press the topic to copy"); });
  });
  $("#ntfyServerSave").addEventListener("click", function () { saveSettings({ ntfy_server: $("#ntfyServer").value.trim() }, "ntfy server saved"); });
  $("#ntfyTest").addEventListener("click", function (e) {
    var b = e.currentTarget; b.disabled = true; b.textContent = "Sending…";
    api("/api/ntfy/test", { method: "POST", body: {} }).then(function (j) { toast(j.ok ? "Test push sent (HTTP " + j.status + ")" : "Push failed (HTTP " + j.status + ")"); })
      .catch(function (e2) { toast("Push failed: " + e2.message); }).then(function () { b.disabled = false; b.textContent = "Send Test Push"; });
  });
  $("#turboPreset").addEventListener("change", function (e) {
    state.turboDirty = true;
    var p = (state.meta.turbo_presets || {})[e.target.value] || {};
    if (e.target.value !== "custom") { $("#turboBase").value = p.base_url || ""; $("#turboModel").value = p.model || ""; }
    turboKeyLink();
    renderTurboModelSeg();   // v2.3.3: re-render after the model box changes (the earlier listener saw the old model)
  });
  ["#turboBase", "#turboModel"].forEach(function (id) { $(id).addEventListener("input", function () { state.turboDirty = true; }); });
  $("#turboSave").addEventListener("click", function () {
    var patch = { turbo_preset: $("#turboPreset").value, turbo_base_url: $("#turboBase").value.trim(), turbo_model: $("#turboModel").value.trim() };
    var k = $("#turboKey").value.trim(); if (k) patch.turbo_api_key = k;
    saveSettings(patch, "Turbo settings saved").then(function () { $("#turboKey").value = ""; state.turboDirty = false; renderV21Settings(); });
  });
  $("#turboClear").addEventListener("click", function () {
    if (!confirm("Remove the saved API key? Gracie will use the local model.")) return;
    $("#turboKey").value = ""; saveSettings({ turbo_api_key_clear: true }, "API key cleared");
  });
  $("#turboTest").addEventListener("click", function (e) {
    var b = e.currentTarget; b.disabled = true; b.textContent = "Testing…"; $("#turboStatus").textContent = "Testing the saved settings…";
    api("/api/turbo/test", { method: "POST", body: {} }).then(function (j) {
      $("#turboStatus").textContent = j.ok ? "✅ Connected to " + j.model + " in " + j.latency_ms + " ms" : "❌ " + (j.error || "failed");
    }).catch(function (e2) { $("#turboStatus").textContent = "❌ " + e2.message; }).then(function () { b.disabled = false; b.textContent = "Test Connection"; });
  });


  // ---------- v2.2.1: desktop keyboard shortcuts
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") {
      if (closeModeMenu()) { $("#enginePill").focus(); return; }
      if (!$("#lightbox").classList.contains("hidden")) { closeLightbox(); return; }
      if (state.threadsOpen && thr.editing !== null && document.activeElement && document.activeElement.closest(".thr-edit")) { thr.editing = null; renderThreads(); return; }
      if (!$("#schedEditSheet").classList.contains("hidden")) { closeSchedEdit(); return; }
      if (!$("#fpSheet").classList.contains("hidden")) { closeFilePreview(); return; }
      if (state.drawerOpen) { closeDrawer(); return; }
      if (state.threadsOpen) { closeThreads(); return; }
      if (!$("#mupSheet").classList.contains("hidden")) { closeMup(); return; }
      if (!$("#sheet").classList.contains("hidden")) { closeSheet(); return; }
      if (state.tab === "settings") { setTab(state.prevTab || "chat"); return; }
      return;
    }
    var ae = document.activeElement, typing = ae && (/^(INPUT|TEXTAREA|SELECT)$/.test(ae.tagName) || ae.isContentEditable);
    if ((e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && (e.key === "k" || e.key === "K")) {
      e.preventDefault();
      if (state.tab !== "chat") setTab("chat");
      openDrawer(); setTimeout(function () { var ds = $("#drawerChatSearch"); if (ds) ds.focus(); }, 60);
      return;
    }
    if (e.key === "/" && !typing && !e.metaKey && !e.ctrlKey && !e.altKey) {
      e.preventDefault();
      if (state.tab !== "chat") setTab("chat");
      input.focus();
    }
  });

  // ---------- v2.2.1: copy buttons in Memory (memories) — added without clutter via a small icon button
  $("#memList").addEventListener("click", function (e) {
    var b = e.target.closest("[data-copy]"); if (!b) return;
    var card = b.closest(".mem"), id = card && card.dataset.id;
    var mem = state.memories.filter(function (m) { return String(m.id) === id; })[0];
    if (mem) copyText(mem.content).then(function (ok) { if (ok) flashCopied(b, false); toast(ok ? "Memory copied" : "Couldn't copy"); });
  }, true);

  // keep the jump button + toasts anchored just above the composer as it grows
  (function () {
    var cw = $(".composer-wrap");
    function setCw() { $("#view-chat").style.setProperty("--cw", cw.offsetHeight + "px"); document.documentElement.style.setProperty("--cw", cw.offsetHeight + "px"); document.documentElement.style.setProperty("--tb", "0px"); }
    if (window.ResizeObserver) new ResizeObserver(setCw).observe(cw);
    window.addEventListener("resize", setCw);
    setCw();
  })();
  document.body.classList.toggle("on-chat", state.tab === "chat");
  document.body.dataset.tab = state.tab;

  // ======================= v2.3.4: one adaptive layout for every screen =======================
  // Phones: bottom tab bar + gear in the top bar. >=768px: the same 4 tabs become a side rail and the
  // single Settings button moves to the bottom of it (the DOM node is moved, never duplicated).
  var railMq = window.matchMedia("(min-width: 768px)");
  var dockMq = window.matchMedia("(min-width: 1024px)");
  function openDrawer() {
    if (dockMq.matches) {
      document.body.classList.remove("drawer-collapsed");
      $("#drawerBtn").setAttribute("aria-expanded", "true");
      loadDrawerThreads();
      return;
    }
    state.drawerOpen = true;
    document.body.classList.add("drawer-open");
    $("#drawerBackdrop").classList.remove("hidden");
    $("#drawerBtn").setAttribute("aria-expanded", "true");
    var mainEl = $("#appMain");
    if (mainEl) mainEl.inert = true;
    loadDrawerThreads();
    focusDialog($("#drawerClose"));
  }
  function closeDrawer() {
    if (dockMq.matches) {
      var mainEl0 = $("#appMain"); if (mainEl0) mainEl0.inert = false;
      $("#drawerBackdrop").classList.add("hidden");
      document.body.classList.remove("drawer-open");
      state.drawerOpen = false;
      return;
    }
    if (!state.drawerOpen && !document.body.classList.contains("drawer-open")) return;
    state.drawerOpen = false;
    document.body.classList.remove("drawer-open");
    $("#drawerBackdrop").classList.add("hidden");
    $("#drawerBtn").setAttribute("aria-expanded", "false");
    var mainEl = $("#appMain");
    if (mainEl) mainEl.inert = false;
  }
  function toggleDrawer() {
    if (dockMq.matches) {
      var collapsed = document.body.classList.toggle("drawer-collapsed");
      $("#drawerBtn").setAttribute("aria-expanded", collapsed ? "false" : "true");
      return;
    }
    if (state.drawerOpen) closeDrawer(); else openDrawer();
  }
  $("#drawerBtn").addEventListener("click", toggleDrawer);
  $("#drawerClose").addEventListener("click", closeDrawer);
  $("#drawerBackdrop").addEventListener("click", closeDrawer);
  function syncDock() {
    var mainEl = $("#appMain");
    if (dockMq.matches) {
      document.body.classList.remove("drawer-open");
      $("#drawerBackdrop").classList.add("hidden");
      if (mainEl) mainEl.inert = false;
      $("#drawerBtn").setAttribute("aria-expanded", document.body.classList.contains("drawer-collapsed") ? "false" : "true");
      loadDrawerThreads();
    } else if (!state.drawerOpen) {
      $("#drawerBtn").setAttribute("aria-expanded", "false");
      if (mainEl) mainEl.inert = false;
    }
  }
  if (dockMq.addEventListener) dockMq.addEventListener("change", syncDock); else dockMq.addListener(syncDock);
  // Chrome-iOS safe swipe-first drawer controls:
  // Outer 0-24px edges belong to Chrome Back/Forward swipe, so open from body (startX >= 28, dx > 55, |dx| > 1.8*|dy|).
  (function () {
    var x0 = null, y0 = null, edgeOpen = false;
    function inHScroller(el) {
      if (!el || !el.closest) return true;
      if (el.closest(".chips, pre, .tbl-wrap, .sched-weeks, input, textarea, select, [data-no-drawer-swipe], .sheet, .mode-menu, .lightbox")) return true;
      var cur = el;
      while (cur && cur !== document.body && cur !== document.documentElement) {
        if (cur.scrollWidth > cur.clientWidth + 4) {
          var ox = getComputedStyle(cur).overflowX;
          if (ox === "auto" || ox === "scroll") return true;
        }
        cur = cur.parentElement;
      }
      return false;
    }
    document.addEventListener("touchstart", function (e) {
      if (dockMq.matches || !e.touches || e.touches.length !== 1) return;
      var t = e.touches[0];
      if (!state.drawerOpen) {
        if (t.clientX >= 28 && !inHScroller(e.target)) { x0 = t.clientX; y0 = t.clientY; edgeOpen = true; }
        else { x0 = null; }
      } else if (e.target.closest("#drawer, #drawerBackdrop")) {
        x0 = t.clientX; y0 = t.clientY; edgeOpen = false;
      } else { x0 = null; }
    }, { passive: true });
    document.addEventListener("touchend", function (e) {
      if (x0 === null || !e.changedTouches || !e.changedTouches.length) return;
      var dx = e.changedTouches[0].clientX - x0, dy = e.changedTouches[0].clientY - y0;
      x0 = null;
      if (Math.abs(dx) > Math.abs(dy) * 1.8) {
        if (edgeOpen && dx > 55) openDrawer();
        else if (!edgeOpen && dx < -55) closeDrawer();
      }
    }, { passive: true });
    document.addEventListener("touchcancel", function () { x0 = null; }, { passive: true });
  })();
  // Drawer searchable chat list
  var dthr = { list: [], editing: null, confirmDel: null, timer: null, query: "" };
  function loadDrawerThreads() {
    return api("/api/conversations").then(function (j) {
      dthr.list = j.conversations || [];
      var sub = $("#drawerThreadsSub");
      if (sub) sub.textContent = String(dthr.list.length);
      if (!dthr.query) renderDrawerThreads();
    }).catch(function () {});
  }
  function renderDrawerThreads() {
    var body = $("#drawerThreads");
    if (!body) return;
    if (!dthr.list.length) { body.innerHTML = '<div class="thr-empty" style="padding:10px;font-size:13px;color:var(--muted)">No chats yet.</div>'; return; }
    body.innerHTML = dthr.list.map(function (c) {
      var meta = fmtTime(c.updated_at);
      if (dthr.editing === c.id) {
        return '<div class="thr" data-id="' + c.id + '"><div class="thr-edit"><input type="text" maxlength="80" value="' + esc(c.title) + '" aria-label="Chat title"><button type="button" class="btn small gold" data-dtact="save">OK</button><button type="button" class="btn small ghost" data-dtact="cancel">×</button></div></div>';
      }
      var right = dthr.confirmDel === c.id
        ? '<div class="thr-confirm"><button type="button" class="btn small danger" data-dtact="del-yes">Del</button><button type="button" class="btn small ghost" data-dtact="cancel">No</button></div>'
        : '<button type="button" class="thr-btn" data-dtact="rename" aria-label="Rename ' + esc(c.title) + '">' + ICON_PENCIL + '</button><button type="button" class="thr-btn" data-dtact="del" aria-label="Delete ' + esc(c.title) + '">' + ICON_TRASH + '</button>';
      return '<div class="thr' + (c.id === state.conv ? " on" : "") + '" data-id="' + c.id + '"><button type="button" class="thr-main" data-dtact="open"><div class="thr-title">' +
        (c.mode === "nsfw" ? '<span class="thr-tag">NSFW</span>' : "") + esc(c.title) +
        '</div><div class="thr-prev">' + esc(plainPreview(c.preview) || meta) + '</div></button>' + right + '</div>';
    }).join("");
    var inp = $(".thr-edit input", body);
    if (inp) { inp.focus(); inp.select(); inp.addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); renameDrawerThread(Number(inp.closest(".thr").dataset.id), inp.value); } }); }
  }
  function renameDrawerThread(id, title) {
    api("/api/conversations/" + id, { method: "PATCH", body: { title: title } }).then(function (j) {
      dthr.editing = null;
      if (id === state.conv) { state.convTitle = j.conversation.title; updateThreadLabel(); }
      toast("Chat renamed"); loadDrawerThreads();
    }).catch(function (e) { toast(e.message); });
  }
  function startNewChat() {
    if (state.busy) return toast("Wait for the current reply to finish");
    return api("/api/conversations", { method: "POST", body: {} }).then(function (j) {
      var ds = $("#drawerChatSearch"); if (ds) ds.value = "";
      dthr.query = "";
      if (!dockMq.matches) closeDrawer();
      setTab("chat");
      return loadHistory(j.conversation.id).then(function () { loadDrawerThreads(); toast("New chat started"); });
    }).catch(function (e) { toast(e.message); });
  }
  $("#drawerNewChat").addEventListener("click", startNewChat);
  $("#drawerThreads").addEventListener("click", function (e) {
    var sr = e.target.closest(".sr-item");
    if (sr) { if (!dockMq.matches) closeDrawer(); if (state.tab !== "chat") setTab("chat"); return loadHistory(Number(sr.dataset.conv), Number(sr.dataset.msg)); }
    var b = e.target.closest("[data-dtact]"); if (!b) return;
    var row = b.closest(".thr"), id = Number(row.dataset.id), act = b.dataset.dtact;
    if (act === "open") { if (!dockMq.matches) closeDrawer(); if (state.tab !== "chat") setTab("chat"); loadHistory(id).then(renderDrawerThreads); }
    else if (act === "rename") { dthr.editing = id; dthr.confirmDel = null; renderDrawerThreads(); }
    else if (act === "del") { dthr.confirmDel = id; dthr.editing = null; renderDrawerThreads(); }
    else if (act === "cancel") { dthr.editing = null; dthr.confirmDel = null; renderDrawerThreads(); }
    else if (act === "save") renameDrawerThread(id, $(".thr-edit input", row).value);
    else if (act === "del-yes") {
      b.disabled = true;
      api("/api/conversations/" + id, { method: "DELETE" }).then(function (j) {
        dthr.confirmDel = null; toast("Chat deleted");
        if (id === state.conv) { state.conv = null; loadHistory(j.current && j.current.id); }
        loadDrawerThreads();
      }).catch(function (e2) { b.disabled = false; toast(e2.message || "Could not delete chat"); });
    }
  });
  $("#drawerChatSearch").addEventListener("input", function (e) {
    var q = e.target.value.trim();
    dthr.query = q;
    clearTimeout(dthr.timer);
    if (!q) return renderDrawerThreads();
    dthr.timer = setTimeout(function () {
      api("/api/chat/search?q=" + encodeURIComponent(q)).then(function (j) {
        if (dthr.query !== q) return;
        var res = j.results || [];
        $("#drawerThreads").innerHTML = res.length ? res.map(function (r) {
          return '<button type="button" class="sr-item" data-conv="' + r.conversation_id + '" data-msg="' + r.message_id + '"><div class="sr-top"><b>' + highlight(r.title, q) + "</b><span>" +
            (r.mode === "nsfw" ? "NSFW · " : "") + esc(fmtTime(r.created_at)) + '</span></div><div class="sr-snip">' + highlight(r.snippet, q) + "</div></button>";
        }).join("") : '<div class="thr-empty" style="padding:10px;font-size:13px;color:var(--muted)">No matching chats.</div>';
      }).catch(function () {});
    }, 180);
  });
  syncDock();
  loadDrawerThreads();
  $("#main").addEventListener("animationend", function (e) { if (e.target.classList && e.target.classList.contains("view")) e.target.classList.remove("enter"); });



  // ======================= v2.3.0: chat threads + search, attachments, KB upload =======================
  var ICON_X = svg('<path d="M6 6l12 12M18 6 6 18"/>');
  var ICON_PENCIL = svg('<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/>');
  var ICON_TRASH = svg('<path d="M4 7h16"/><path d="M10 11v6M14 11v6"/><path d="M6 7l1 13h10l1-13"/><path d="M9 7V4h6v3"/>');
  var ATT_MAX = 4, ATT_MAX_BYTES = 15 * 1024 * 1024;
  var ATT_EXT_RE = /\.(txt|md|pdf|docx|csv|json|log|py|js|html|css|sh|ya?ml|xml|ini|conf)$/i;

  function hsize2(n) {
    if (n == null) return "";
    if (n < 1024) return n + " B";
    if (n < 1048576) return (n / 1024).toFixed(n < 10240 ? 1 : 0) + " KB";
    return (n / 1048576).toFixed(1) + " MB";
  }
  function attsHtml(atts) {
    return (atts || []).map(function (a) {
      if (a.kind === "image") return '<button type="button" class="msg-att-img" data-att="' + esc(a.id) + '" data-full="' + esc(a.url) + '" aria-label="Open photo ' + esc(a.name) + '"><img src="' + esc(a.url) + '" alt="' + esc(a.name) + '" loading="lazy"></button>';
      return '<a class="msg-att-doc" data-att="' + esc(a.id) + '" href="' + esc(a.url) + '" target="_blank" rel="noopener">' + ICON_DOC + "<span>" + esc(a.name) + "</span><small>" + esc(hsize2(a.size)) + "</small></a>";
    }).join("");
  }
  function updateThreadLabel() {
    var t = $("#viewTitle");
    if (state.tab === "chat" && state.convTitle && state.convTitle !== "Main Chat") t.textContent = state.convTitle;
    else if (state.tab === "chat") t.textContent = "Gracie";
    $("#newChatBtn").setAttribute("title", "New chat");
  }
  var _setTabOrig = setTab;
  setTab = function (t) { _setTabOrig(t); if (state.tab === "chat") updateThreadLabel(); applyMood(themeMode() === "pinned" ? (state.settings && state.settings.theme_mood) : activeMood, true); };
  // v2.3.6: Maid Bot live status polls only while the Files tab is open
  var _setTabMaid = setTab;
  setTab = function (t) { _setTabMaid(t); if (state.tab === "files") scheduleMaid(fx.sub === "maid" ? 2000 : 500); else { clearTimeout(mp.timer); mp.timer = 0; } };

  // ---------- attachments tray
  function renderAttachTray() {
    var tray = $("#attachTray");
    tray.innerHTML = state.attachments.map(function (a, i) {
      var thumb = a.kind === "image" && a.localUrl ? '<img src="' + esc(a.localUrl) + '" alt="">' : '<span class="att-ico">' + ICON_DOC + "</span>";
      var sub = a.uploading ? "Uploading…" : a.error ? esc(a.error) : hsize2(a.size) + (a.kind === "text" && a.chars ? " · " + a.chars.toLocaleString() + " chars" : "");
      return '<div class="att-chip' + (a.uploading ? " uploading" : "") + (a.error ? " error" : "") + '">' + thumb +
        '<div class="att-meta"><div class="att-name">' + esc(a.name) + '</div><div class="att-sub">' + sub + "</div></div>" +
        '<button type="button" class="att-x" data-i="' + i + '" aria-label="Remove ' + esc(a.name) + '">' + ICON_X + "</button></div>";
    }).join("");
    tray.classList.toggle("hidden", !state.attachments.length);
    $("#attachBtn").classList.toggle("on", !!state.attachments.length);
  }
  $("#attachTray").addEventListener("click", function (e) {
    var b = e.target.closest(".att-x"); if (!b) return;
    var a = state.attachments.splice(Number(b.dataset.i), 1)[0];
    if (a && a.localUrl) try { URL.revokeObjectURL(a.localUrl); } catch (x) {}
    renderAttachTray();
  });
  $("#attachBtn").addEventListener("click", function () { $("#chatFileInput").click(); });
  $("#chatFileInput").addEventListener("change", function (e) {
    addFiles(e.target.files); e.target.value = "";
  });
  input.addEventListener("paste", function (e) {
    var items = (e.clipboardData && e.clipboardData.files) || [];
    var imgs = Array.prototype.filter.call(items, function (f) { return /^image\//.test(f.type); });
    if (imgs.length) { e.preventDefault(); addFiles(imgs); }
  });
  (function () {   // drag & drop onto the chat (desktop)
    var v = $("#view-chat");
    ["dragenter", "dragover"].forEach(function (n) { v.addEventListener(n, function (e) { if (e.dataTransfer && Array.prototype.indexOf.call(e.dataTransfer.types || [], "Files") >= 0) e.preventDefault(); }); });
    v.addEventListener("drop", function (e) { if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) { e.preventDefault(); addFiles(e.dataTransfer.files); } });
  })();

  function compressImage(file) {
    // Resize large photos (iPhone shots are 3-12 MB) to max 1280px, JPEG q0.82. Falls back to the original if undecodable.
    return new Promise(function (resolve) {
      if (!/^image\//.test(file.type) && !/\.(heic|heif)$/i.test(file.name || "")) return resolve(file);
      if (file.type === "image/gif") return resolve(file);
      var url = URL.createObjectURL(file), img = new Image();
      img.onload = function () {
        try {
          var w = img.naturalWidth, h = img.naturalHeight, max = 1280, scale = Math.min(1, max / Math.max(w, h));
          if (scale === 1 && file.size < 900 * 1024 && /image\/(jpeg|png|webp)/.test(file.type)) { URL.revokeObjectURL(url); return resolve(file); }
          var c = document.createElement("canvas");
          c.width = Math.max(1, Math.round(w * scale)); c.height = Math.max(1, Math.round(h * scale));
          var g = c.getContext("2d"); g.fillStyle = "#fff"; g.fillRect(0, 0, c.width, c.height); g.drawImage(img, 0, 0, c.width, c.height);
          c.toBlob(function (blob) {
            URL.revokeObjectURL(url);
            if (!blob) return resolve(file);
            var name = (file.name || "photo").replace(/\.[^.]+$/, "") + ".jpg";
            resolve(new File([blob], name, { type: "image/jpeg" }));
          }, "image/jpeg", 0.82);
        } catch (err) { URL.revokeObjectURL(url); resolve(file); }
      };
      img.onerror = function () { URL.revokeObjectURL(url); resolve(file); };
      img.src = url;
    });
  }
  function uploadBlob(url, file) {
    var fd = new FormData();
    fd.append("file", file, file.name || "upload");
    return fetch(url, { method: "POST", body: fd }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) { if (!r.ok) throw new Error(j.error || ("HTTP " + r.status)); return j; });
    });
  }
  function addFiles(list) {
    var files = Array.prototype.slice.call(list || []);
    files.forEach(function (f) {
      if (state.attachments.length >= ATT_MAX) return toast("Up to " + ATT_MAX + " attachments per message");
      var isImg = /^image\//.test(f.type) || /\.(heic|heif|png|jpe?g|webp|gif)$/i.test(f.name || "");
      if (!isImg && !ATT_EXT_RE.test(f.name || "")) return toast("Can't attach " + (f.name || "that file") + " — use photos, PDF, Word or text files");
      if (f.size > 40 * 1024 * 1024) return toast(f.name + " is too large (max 15 MB)");
      var a = { name: f.name || (isImg ? "photo.jpg" : "file"), kind: isImg ? "image" : "text", size: f.size, uploading: true };
      if (isImg) try { a.localUrl = URL.createObjectURL(f); } catch (x) {}
      state.attachments.push(a);
      renderAttachTray();
      (isImg ? compressImage(f) : Promise.resolve(f)).then(function (out) {
        if (out.size > ATT_MAX_BYTES) throw new Error("too large (max 15 MB)");
        return uploadBlob("/api/chat/upload", out);
      }).then(function (j) {
        a.id = j.id; a.kind = j.kind; a.size = j.size; a.url = j.url; a.chars = j.chars; a.name = j.name; a.uploading = false;
        if (j.note) toast(j.name + ": " + j.note);
        renderAttachTray();
      }).catch(function (e) { a.uploading = false; a.error = e.message; renderAttachTray(); toast("Upload failed: " + e.message); });
    });
  }
  msgs.addEventListener("click", function (e) {
    var b = e.target.closest(".msg-att-img"); if (!b) return;
    rememberFocus(); $("#lightboxImg").src = b.dataset.full; $("#lightbox").classList.remove("hidden"); focusDialog($("#lightbox"));
  });
  function closeLightbox() { $("#lightbox").classList.add("hidden"); $("#lightboxImg").removeAttribute("src"); restoreFocus(); }
  $("#lightbox").addEventListener("click", closeLightbox);

  // ---------- threads drawer
  var thr = { list: [], editing: null, confirmDel: null, timer: null, query: "" };
  function closeThreads() {
    state.threadsOpen = false;
    $("#threadsSheet").classList.remove("open"); $("#threadsSheet").setAttribute("aria-hidden", "true");
    $("#threadsBackdrop").classList.add("hidden");
    restoreFocus();
  }
  $("#threadsClose").addEventListener("click", closeThreads);
  $("#threadsBackdrop").addEventListener("click", closeThreads);
  function loadThreads() {
    return api("/api/conversations").then(function (j) {
      thr.list = j.conversations || [];
      $("#threadsSub").textContent = thr.list.length + (thr.list.length === 1 ? " chat" : " chats");
      if (!thr.query) renderThreads();
    }).catch(function (e) { toast(e.message); });
  }
  function plainPreview(s) { return String(s || "").replace(new RegExp("[*_#>" + BT + "~]+", "g"), "").replace(/\s+/g, " ").trim(); }   // v2.3.3: no raw markdown in chat previews
  function renderThreads() {
    var body = $("#threadsBody");
    if (!thr.list.length) { body.innerHTML = '<div class="thr-empty">No chats yet.</div>'; return; }
    body.innerHTML = thr.list.map(function (c) {
      var meta = (c.message_count ? c.message_count + " message" + (c.message_count === 1 ? "" : "s") + " · " : "Empty · ") + fmtTime(c.updated_at);
      if (thr.editing === c.id) {
        return '<div class="thr" data-id="' + c.id + '"><div class="thr-edit"><input type="text" maxlength="80" value="' + esc(c.title) + '" aria-label="Chat title">' +
          '<button class="btn small gold" data-tact="save">Save</button><button class="btn small ghost" data-tact="cancel">Cancel</button></div></div>';
      }
      var right = thr.confirmDel === c.id
        ? '<div class="thr-confirm"><span>Delete?</span><button class="btn small danger" data-tact="del-yes">Delete</button><button class="btn small ghost" data-tact="cancel">No</button></div>'
        : '<button class="thr-btn" data-tact="rename" aria-label="Rename ' + esc(c.title) + '">' + ICON_PENCIL + '</button><button class="thr-btn" data-tact="del" aria-label="Delete ' + esc(c.title) + '">' + ICON_TRASH + "</button>";
      return '<div class="thr' + (c.id === state.conv ? " on" : "") + '" data-id="' + c.id + '"><button class="thr-main" data-tact="open"><div class="thr-title">' + (c.mode === "nsfw" ? '<span class="thr-tag">NSFW</span>' : "") + esc(c.title) +
        '</div><div class="thr-prev">' + esc(plainPreview(c.preview) || meta) + (c.preview ? " · " + esc(meta) : "") + "</div></button>" + right + "</div>";
    }).join("");
    var inp = $(".thr-edit input", body);
    if (inp) { inp.focus(); inp.select(); inp.addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); renameThread(Number(inp.closest(".thr").dataset.id), inp.value); } }); }
  }
  function switchThread(id, focusId) {
    if (state.busy) return toast("Wait for the current reply to finish");
    closeThreads();
    if (state.tab !== "chat") setTab("chat");
    return loadHistory(id, focusId);
  }
  function renameThread(id, title) {
    api("/api/conversations/" + id, { method: "PATCH", body: { title: title } }).then(function (j) {
      thr.editing = null;
      if (id === state.conv) { state.convTitle = j.conversation.title; updateThreadLabel(); }
      toast("Chat renamed"); loadThreads();
    }).catch(function (e) { toast(e.message); });
  }
  $("#threadNewBtn").addEventListener("click", function () {
    if (state.busy) return toast("Wait for the current reply to finish");
    api("/api/conversations", { method: "POST", body: {} }).then(function (j) {
      $("#chatSearch").value = ""; thr.query = "";
      switchThread(j.conversation.id);
      toast("New chat started");
    }).catch(function (e) { toast(e.message); });
  });
  $("#threadsBody").addEventListener("click", function (e) {
    var sr = e.target.closest(".sr-item");
    if (sr) return switchThread(Number(sr.dataset.conv), Number(sr.dataset.msg));
    var b = e.target.closest("[data-tact]"); if (!b) return;
    var row = b.closest(".thr"), id = Number(row.dataset.id), act = b.dataset.tact;
    if (act === "open") switchThread(id);
    else if (act === "rename") { thr.editing = id; thr.confirmDel = null; renderThreads(); }
    else if (act === "del") { thr.confirmDel = id; thr.editing = null; renderThreads(); }
    else if (act === "cancel") { thr.editing = null; thr.confirmDel = null; renderThreads(); }
    else if (act === "save") renameThread(id, $(".thr-edit input", row).value);
    else if (act === "del-yes") {
      api("/api/conversations/" + id, { method: "DELETE" }).then(function (j) {
        thr.confirmDel = null;
        toast("Chat deleted");
        if (id === state.conv) { state.conv = null; loadHistory(j.current && j.current.id); }
        loadThreads();
      }).catch(function (e2) { toast(e2.message); });
    }
  });
  function highlight(text, q) {
    var h = esc(text);
    if (!q) return h;
    var eq = esc(q).replace(/[.*+?^$()|[\]\\{}]/g, "\\$&");
    try { return h.replace(new RegExp("(" + eq + ")", "ig"), "<mark>$1</mark>"); } catch (e) { return h; }
  }
  $("#chatSearch").addEventListener("input", function (e) {
    var q = e.target.value.trim();
    thr.query = q;
    clearTimeout(thr.timer);
    if (!q) return renderThreads();
    thr.timer = setTimeout(function () {
      api("/api/chat/search?q=" + encodeURIComponent(q)).then(function (j) {
        if (thr.query !== q) return;
        var res = j.results || [];
        $("#threadsBody").innerHTML = res.length ? res.map(function (r) {
          return '<button class="sr-item" data-conv="' + r.conversation_id + '" data-msg="' + r.message_id + '"><div class="sr-top"><b>' + highlight(r.title, q) + "</b><span>" +
            (r.role === "user" ? "You" : "Gracie") + " · " + esc(fmtTime(r.created_at)) + '</span></div><div class="sr-snip">' + highlight(r.snippet, q) + "</div></button>";
        }).join("") : '<div class="thr-empty">No messages match “' + esc(q) + "”.</div>";
      }).catch(function (e2) { toast(e2.message); });
    }, 200);
  });

  // ---------- Memory > Knowledge: upload files straight into the KB
  $("#kbUploadBtn").addEventListener("click", function () { $("#kbFileInput").click(); });
  $("#kbFileInput").addEventListener("change", function (e) {
    var files = Array.prototype.slice.call(e.target.files || []); e.target.value = "";
    if (!files.length) return;
    var btn = $("#kbUploadBtn"), ok = 0, errs = [];
    btn.disabled = true; btn.textContent = "Uploading…";
    var chain = Promise.resolve();
    files.forEach(function (f) {
      chain = chain.then(function () {
        if (f.size > ATT_MAX_BYTES) throw new Error(f.name + " is too large (max 15 MB)");
        $("#kbStatus").textContent = "Uploading " + f.name + "…";
        return uploadBlob("/api/knowledge/upload", f).then(function () { ok++; }, function (er) { errs.push(f.name + ": " + er.message); });
      }).catch(function (er) { errs.push(er.message); });
    });
    chain.then(function () {
      btn.disabled = false; btn.innerHTML = svg('<path d="M12 16V4"/><path d="m6 10 6-6 6 6"/><path d="M4 20h16"/>') + "+ Upload File";
      $("#kbStatus").textContent = errs.length ? errs.join(" · ") : "";
      toast(ok ? "Added " + ok + " file" + (ok === 1 ? "" : "s") + " to Knowledge" : "Upload failed");
      loadKnowledge();
    });
  });

  // v2.3.4: swipe a bottom sheet down by its handle/header to dismiss it (phones)
  (function () {
    function wire(sheet, close) {
      if (!sheet) return;
      var y0 = null, dy = 0;
      sheet.addEventListener("touchstart", function (e) {
        if (railMq.matches) return;
        var t = e.target;
        if (!t.closest(".grabber, .sheet-h") || t.closest("button, input, a, select, textarea")) return;
        y0 = e.touches[0].clientY; dy = 0; sheet.classList.add("dragging");
      }, { passive: true });
      sheet.addEventListener("touchmove", function (e) {
        if (y0 === null) return;
        dy = Math.max(0, e.touches[0].clientY - y0);
        sheet.style.transform = "translateY(" + dy + "px)";
      }, { passive: true });
      function end() {
        if (y0 === null) return;
        y0 = null; sheet.classList.remove("dragging"); sheet.style.transform = "";
        if (dy > 110) close();
        dy = 0;
      }
      sheet.addEventListener("touchend", end); sheet.addEventListener("touchcancel", end);
    }
    wire($("#sheet"), closeSheet); wire($("#threadsSheet"), closeThreads); wire($("#mupSheet"), closeMup); wire($("#fpSheet"), closeFilePreview); wire($("#schedEditSheet"), closeSchedEdit);
  })();


  // ---------- v2.4.2: Full-Roster Work Schedule OCR + Coworkers
  var sched = {
    list: [],
    activeId: null,
    view: "mine",       // "mine" | "roster"
    parsing: false,
    confirmDel: null,
    editMode: null,
    editIdx: -1,
    editStatus: "scheduled",
  };
  var SCHED_DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

  function localTodayIso() {
    var d = new Date();
    return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
  }
  function fmtDateShort(iso) {
    if (!iso || !/^\d{4}-\d{2}-\d{2}$/.test(iso)) return "";
    var p = iso.split("-"), d = new Date(Number(p[0]), Number(p[1]) - 1, Number(p[2]));
    return d.toLocaleDateString([], { month: "short", day: "numeric" });
  }
  function fmtWeekRange(sc) {
    var a = fmtDateShort(sc.week_start), b = fmtDateShort(sc.week_end);
    if (a && b && sc.week_start !== sc.week_end) {
      var yr = sc.week_end ? ", " + sc.week_end.slice(0, 4) : "";
      return a + " – " + b + yr;
    }
    return a || b || ("Schedule #" + sc.id);
  }
  function fmt12h(hhmm) {
    if (!hhmm || !/^\d{2}:\d{2}$/.test(hhmm)) return hhmm || "";
    var p = hhmm.split(":"), h = Number(p[0]), m = p[1];
    var am = h < 12 ? "AM" : "PM", h12 = h % 12 || 12;
    return h12 + ":" + m + " " + am;
  }
  function fmt12hCompact(hhmm) {
    if (!hhmm || !/^\d{2}:\d{2}$/.test(hhmm)) return hhmm || "";
    var p = hhmm.split(":"), h = Number(p[0]), m = Number(p[1]);
    var am = h < 12 ? "a" : "p", h12 = h % 12 || 12;
    return m === 0 ? (h12 + am) : (h12 + ":" + String(m).padStart(2, "0") + am);
  }
  function fmtCompactName(full) {
    var s = String(full || "").trim();
    if (!s) return "Staff";
    if (s.indexOf(",") !== -1) {
      var parts = s.split(",").map(function (x) { return x.trim(); }).filter(Boolean);
      if (parts.length >= 2) {
        var first = parts[1].split(/\s+/)[0] || parts[1];
        var last = parts[0].split(/\s+/)[0] || parts[0];
        first = first.charAt(0).toUpperCase() + first.slice(1).toLowerCase();
        return first + " " + last.charAt(0).toUpperCase() + ".";
      }
    }
    var words = s.split(/\s+/).filter(Boolean);
    if (words.length >= 2) {
      var w0 = words[0];
      if (w0 === w0.toUpperCase() && w0.length > 2) w0 = w0.charAt(0).toUpperCase() + w0.slice(1).toLowerCase();
      return w0 + " " + words[words.length - 1].charAt(0).toUpperCase() + ".";
    }
    if (s === s.toUpperCase() && s.length > 2) return s.charAt(0).toUpperCase() + s.slice(1).toLowerCase();
    return s;
  }
  function shiftHours(sh) {
    if (!sh || sh.status !== "scheduled" || !sh.start_time || !sh.end_time) return null;
    if (!/^\d{2}:\d{2}$/.test(sh.start_time) || !/^\d{2}:\d{2}$/.test(sh.end_time)) return null;
    var a = sh.start_time.split(":"), b = sh.end_time.split(":");
    var sm = Number(a[0]) * 60 + Number(a[1]), em = Number(b[0]) * 60 + Number(b[1]);
    if (em === sm) return 0;
    if (em < sm) em += 1440;
    return Math.round(((em - sm) / 60) * 100) / 100;
  }
  function fmtHrs(v) {
    if (v == null || isNaN(v)) return "0h";
    var n = Math.round(Number(v) * 100) / 100;
    return (n % 1 === 0 ? String(n) : n.toFixed(2).replace(/0$/, "")) + "h";
  }
  function setSchedStatus(kind, htmlMsg, dismissible) {
    var el = $("#schedStatus");
    if (!el) return;
    if (!kind) {
      el.className = "sched-status hidden";
      el.setAttribute("role", "status");
      el.innerHTML = "";
      return;
    }
    el.className = "sched-status " + kind;
    el.setAttribute("role", kind === "error" ? "alert" : "status");
    var dismissBtn = dismissible
      ? '<button type="button" class="sched-status-x" id="schedStatusDismiss" aria-label="Dismiss message">×</button>'
      : "";
    el.innerHTML = '<div class="sched-status-body">' + htmlMsg + "</div>" + dismissBtn;
    var xBtn = $("#schedStatusDismiss");
    if (xBtn) xBtn.addEventListener("click", function () { setSchedStatus("", ""); });
  }
  function activeSchedule() {
    for (var i = 0; i < sched.list.length; i++) if (sched.list[i].id === sched.activeId) return sched.list[i];
    return sched.list[0] || null;
  }
  function loadSchedules() {
    return api("/api/schedules").then(function (j) {
      sched.list = j.schedules || [];
      if (!sched.list.length) sched.activeId = null;
      else if (!sched.list.some(function (x) { return x.id === sched.activeId; })) sched.activeId = sched.list[0].id;
      renderSchedules();
    }).catch(function (e) {
      setSchedStatus("error", "<div><b>Couldn't load schedules</b><div>" + esc(e.message) + "</div></div>", true);
    });
  }
  function isOwnerName(sc, name) {
    if (!sc || !sc.employee_name || !name) return false;
    return String(sc.employee_name).trim().toLowerCase() === String(name).trim().toLowerCase();
  }
  function buildRosterDays(sc) {
    var roster = sc.roster || [];
    var dayMap = {};
    var order = [];
    function ensureDay(dt, dow) {
      var k = dt || dow || "";
      if (!k) return null;
      if (!dayMap[k]) {
        dayMap[k] = { key: k, date: dt || null, day_of_week: dow || null, entries: [] };
        order.push(k);
      }
      return dayMap[k];
    }
    (sc.shifts || []).forEach(function (sh) { ensureDay(sh.date, sh.day_of_week); });
    roster.forEach(function (emp) {
      (emp.shifts || []).forEach(function (sh) {
        var bucket = ensureDay(sh.date, sh.day_of_week);
        if (!bucket) return;
        bucket.entries.push({
          employee_name: emp.employee_name || "Staff",
          role: sh.role || emp.role || null,
          total_hours: emp.total_hours,
          status: sh.status || "unknown",
          start_time: sh.start_time || null,
          end_time: sh.end_time || null,
          notes: sh.notes || null,
          is_owner: isOwnerName(sc, emp.employee_name),
        });
      });
    });
    var days = order.map(function (k) { return dayMap[k]; });
    days.sort(function (a, b) {
      if (a.date && b.date && a.date !== b.date) return a.date < b.date ? -1 : 1;
      if (a.date && !b.date) return -1;
      if (!a.date && b.date) return 1;
      var ia = SCHED_DAYS.indexOf(a.day_of_week), ib = SCHED_DAYS.indexOf(b.day_of_week);
      return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib);
    });
    days.forEach(function (d) {
      d.entries.sort(function (a, b) {
        var rank = function (x) {
          if (x.status === "scheduled") return 0;
          if (x.status === "unknown") return 1;
          return 2;
        };
        var ra = rank(a), rb = rank(b);
        if (ra !== rb) return ra - rb;
        if (a.start_time && b.start_time && a.start_time !== b.start_time) return a.start_time < b.start_time ? -1 : 1;
        if (a.start_time && !b.start_time) return -1;
        if (!a.start_time && b.start_time) return 1;
        return String(a.employee_name).toLowerCase().localeCompare(String(b.employee_name).toLowerCase());
      });
    });
    return days;
  }
  function renderMyShifts(sc, todayIso) {
    var shifts = sc.shifts || [];
    if (!shifts.length) {
      return '<div class="card sched-empty-sub">No shifts found for your row yet. Switch to <b>Full Roster</b> and tap <b>This is me</b> on your name.</div>';
    }
    return '<div class="sched-days">' + shifts.map(function (sh, idx) {
      var st = sh.status === "scheduled" || sh.status === "off" ? sh.status : "unknown";
      var isToday = Boolean(sh.date && sh.date === todayIso);
      var dayLabel = sh.day_of_week || ("Day " + (idx + 1));
      var dtLabel = fmtDateShort(sh.date);
      var timeTxt = "Check photo";
      var badgeTxt = "Check photo";
      var durTxt = "";
      if (st === "off") { timeTxt = "Day Off"; badgeTxt = "Off"; }
      else if (st === "scheduled") {
        if (sh.start_time && sh.end_time) {
          timeTxt = fmt12h(sh.start_time) + " – " + fmt12h(sh.end_time);
          var dh = shiftHours(sh);
          if (dh != null) durTxt = fmtHrs(dh);
        } else { timeTxt = "Time missing — tap to set"; }
        badgeTxt = sh.role || "Scheduled";
      } else if (sh.start_time || sh.end_time) {
        timeTxt = (sh.start_time ? fmt12h(sh.start_time) : "?") + " – " + (sh.end_time ? fmt12h(sh.end_time) : "?");
      }

      var cws = sh.coworkers || [];
      var cwHtml = "";
      if (cws.length) {
        var cwLabel = st === "scheduled" ? "Working with you" : "Crew on shift";
        var pills = cws.map(function (cw) {
          var rng = (cw.start_time && cw.end_time)
            ? (fmt12hCompact(cw.start_time) + "–" + fmt12hCompact(cw.end_time))
            : "TBD";
          var shortNm = fmtCompactName(cw.name);
          var fullTitle = (cw.name || "Staff") + (cw.role ? " (" + cw.role + ")" : "") +
            (cw.start_time && cw.end_time ? " · " + fmt12h(cw.start_time) + "–" + fmt12h(cw.end_time) : "") +
            (cw.overlaps ? " · Overlaps your shift" : "");
          return '<span class="sched-cw-pill' + (cw.overlaps ? " overlap" : "") + '" title="' + esc(fullTitle) + '">' +
            (cw.overlaps ? '<span class="sched-cw-dot" aria-hidden="true"></span>' : "") +
            '<span class="sched-cw-nm">' + esc(shortNm) + "</span>" +
            '<span class="sched-cw-sep" aria-hidden="true">·</span>' +
            '<span class="sched-cw-tm">' + esc(rng) + "</span>" +
          "</span>";
        }).join("");
        cwHtml = '<div class="sched-cw-wrap">' +
          '<div class="sched-cw-lbl">' + esc(cwLabel) + ' <span class="sched-cw-cnt">' + cws.length + "</span></div>" +
          '<div class="sched-cw-pills">' + pills + "</div>" +
        "</div>";
      } else if ((sc.roster || []).length > 1) {
        cwHtml = '<div class="sched-cw-wrap"><div class="sched-cw-empty">No other staff scheduled</div></div>';
      }

      return '<div class="sched-day-card ' + st + (isToday ? " is-today" : "") + '" data-day-date="' + esc(sh.date || "") + '">' +
        '<button type="button" class="sched-day-btn" data-sidx="' + idx + '">' +
          '<div class="sched-day-l">' +
            '<div class="sched-day-head">' +
              '<span class="sched-day-name">' + esc(dayLabel) + "</span>" +
              (dtLabel ? '<span class="sched-day-date">' + esc(dtLabel) + "</span>" : "") +
              (isToday ? '<span class="sched-today-pill">Today</span>' : "") +
            "</div>" +
            '<div class="sched-day-time">' + esc(timeTxt) + "</div>" +
            (sh.notes ? '<div class="sched-day-note">' + esc(sh.notes) + "</div>" : "") +
          "</div>" +
          '<div class="sched-day-r">' +
            '<span class="sched-badge ' + st + '">' + esc(badgeTxt) + "</span>" +
            (durTxt ? '<span class="sched-dur">' + esc(durTxt) + "</span>" : "") +
          "</div>" +
        "</button>" +
        cwHtml +
      "</div>";
    }).join("") + "</div>";
  }
  function renderFullRoster(sc, todayIso) {
    var roster = sc.roster || [];
    if (!roster.length) {
      return '<div class="card sched-empty-sub">This week was added without a full store roster. Upload a schedule photo to see everyone working each day.</div>';
    }
    var days = buildRosterDays(sc);
    return '<div class="sched-roster-days">' + days.map(function (d) {
      var isToday = Boolean(d.date && d.date === todayIso);
      var workingCount = d.entries.filter(function (x) { return x.status === "scheduled"; }).length;
      var dayTitle = d.day_of_week || "Day";
      var dtLabel = fmtDateShort(d.date);
      var rowsHtml = d.entries.map(function (en) {
        var st = en.status === "scheduled" || en.status === "off" ? en.status : "unknown";
        var tmTxt = st === "off"
          ? "Off"
          : (st === "scheduled" && en.start_time && en.end_time
              ? (fmt12h(en.start_time) + " – " + fmt12h(en.end_time))
              : (st === "scheduled" ? "Time TBD" : "Check photo"));
        var actionHtml = en.is_owner
          ? '<span class="sched-you-pill">You</span>'
          : '<button type="button" class="btn small sched-me-btn" data-set-me="' + esc(en.employee_name) + '">This is me</button>';
        return '<div class="sched-rrow ' + st + (en.is_owner ? " is-owner" : "") + '">' +
          '<div class="sched-rrow-l">' +
            '<div class="sched-rrow-name">' + esc(en.employee_name) +
              (en.role ? ' <span class="sched-rrow-role">' + esc(en.role) + "</span>" : "") +
            "</div>" +
            '<div class="sched-rrow-time">' + esc(tmTxt) +
              (en.notes ? ' <span class="sched-rrow-note">· ' + esc(en.notes) + "</span>" : "") +
            "</div>" +
          "</div>" +
          '<div class="sched-rrow-r">' + actionHtml + "</div>" +
        "</div>";
      }).join("");
      return '<div class="card sched-rday' + (isToday ? " is-today" : "") + '">' +
        '<div class="sched-rday-h">' +
          '<div class="sched-day-head">' +
            '<span class="sched-day-name">' + esc(dayTitle) + "</span>" +
            (dtLabel ? '<span class="sched-day-date">' + esc(dtLabel) + "</span>" : "") +
            (isToday ? '<span class="sched-today-pill">Today</span>' : "") +
          "</div>" +
          '<span class="sched-rday-cnt">' + workingCount + " working</span>" +
        "</div>" +
        '<div class="sched-rrows">' + rowsHtml + "</div>" +
      "</div>";
    }).join("") + "</div>";
  }
  function renderSchedules() {
    var weeksEl = $("#schedWeeks"), contentEl = $("#schedContent");
    if (!weeksEl || !contentEl) return;
    if (!sched.list.length) {
      weeksEl.classList.add("hidden");
      weeksEl.innerHTML = "";
      contentEl.innerHTML = '<div class="card sched-shell">' +
        '<div class="sched-ic" aria-hidden="true"><svg viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M16 3v4M8 3v4M3 10h18"/><path d="M8 14h3M8 17h6"/></svg></div>' +
        "<h2>No schedules saved yet</h2>" +
        "<p>Upload a photo of your weekly store schedule to extract your shifts and everyone working with you using Gemini Vision, or tap <b>+ Add Week</b> to enter one by hand.</p>" +
        '<div class="muted small">All schedules live in gracie.db and are included in nightly backups.</div>' +
        "</div>";
      return;
    }
    if (sched.list.length > 1) {
      weeksEl.classList.remove("hidden");
      weeksEl.innerHTML = sched.list.map(function (sc) {
        var on = sc.id === sched.activeId;
        var lbl = fmtDateShort(sc.week_start) || ("Week #" + sc.id);
        return '<button type="button" role="tab" aria-selected="' + (on ? "true" : "false") + '" class="sched-week-pill' + (on ? " on" : "") + '" data-wid="' + sc.id + '">' + esc(lbl) + "</button>";
      }).join("");
    } else {
      weeksEl.classList.add("hidden");
      weeksEl.innerHTML = "";
    }

    var sc = activeSchedule();
    var todayIso = localTodayIso();
    var shifts = sc.shifts || [];
    var roster = sc.roster || [];
    var workDays = shifts.filter(function (x) { return x.status === "scheduled"; }).length;
    var dispHrs = sc.total_hours != null ? sc.total_hours : sc.calculated_hours;
    var hrsText = fmtHrs(dispHrs) + " total";
    if (sc.total_hours != null && Math.abs(Number(sc.total_hours) - Number(sc.calculated_hours || 0)) > 0.5) {
      hrsText += " (calc " + fmtHrs(sc.calculated_hours) + ")";
    }
    var chips = '<span class="sched-chip em">' + esc(workDays + (workDays === 1 ? " shift" : " shifts")) + "</span>" +
      '<span class="sched-chip">' + esc(hrsText) + "</span>";
    if (sc.store_number) chips += '<span class="sched-chip">Store #' + esc(sc.store_number) + "</span>";
    if (sc.employee_name) chips += '<span class="sched-chip">' + esc(sc.employee_name) + "</span>";
    if (roster.length) chips += '<span class="sched-chip">' + esc(roster.length + " staff") + "</span>";

    var delBtn = sched.confirmDel === sc.id
      ? '<button type="button" class="btn small danger" id="schedDelConfirm">Confirm Delete</button><button type="button" class="btn small ghost" id="schedDelCancel">Keep</button>'
      : '<button type="button" class="btn small danger" id="schedDelBtn">Delete Week</button>';

    var sumHtml = '<div class="card sched-summary">' +
      '<div class="sched-sum-top"><div class="sched-sum-range">' + esc(fmtWeekRange(sc)) + "</div></div>" +
      '<div class="sched-sum-meta">' + chips + "</div>" +
      '<div class="sched-sum-actions">' +
        '<button type="button" class="btn small" id="schedEditWeekBtn">Edit Week</button>' +
        (sc.has_image && sc.image_url ? '<button type="button" class="btn small" id="schedViewPhotoBtn">View Photo</button>' : "") +
        delBtn +
      "</div></div>";

    var viewToggle = '<div class="seg seg2 sched-view-seg" id="schedViewSeg" role="tablist" aria-label="Schedule view">' +
      '<button type="button" role="tab" aria-selected="' + (sched.view === "mine" ? "true" : "false") + '" class="' + (sched.view === "mine" ? "on" : "") + '" data-sview="mine">My Shifts</button>' +
      '<button type="button" role="tab" aria-selected="' + (sched.view === "roster" ? "true" : "false") + '" class="' + (sched.view === "roster" ? "on" : "") + '" data-sview="roster">Full Roster' + (roster.length ? " (" + roster.length + ")" : "") + "</button>" +
    "</div>";

    var matchPrompt = "";
    if (roster.length && !sc.employee_name) {
      matchPrompt = '<div class="sched-match-banner">' +
        '<div><b>Pick your row to highlight your shifts</b><div>We saved the full store roster — tap <b>This is me</b> next to your name in Full Roster.</div></div>' +
        '<button type="button" class="btn small sched-jump-roster" id="schedJumpRoster">Open Roster</button>' +
      "</div>";
    }

    var warnHtml = "";
    if (sc.warnings && sc.warnings.length) {
      warnHtml = '<div class="sched-warns"><b>Heads up — double-check these notes:</b><ul>' +
        sc.warnings.map(function (w) { return "<li>" + esc(w) + "</li>"; }).join("") +
        "</ul></div>";
    }

    var bodyHtml = sched.view === "roster" ? renderFullRoster(sc, todayIso) : renderMyShifts(sc, todayIso);
    contentEl.innerHTML = sumHtml + viewToggle + matchPrompt + warnHtml + bodyHtml;
  }

  function setEditStatus(st) {
    sched.editStatus = st;
    $$("#seStatus button").forEach(function (b) { b.classList.toggle("on", b.dataset.st === st); });
    $("#seTimeRow").classList.toggle("hidden", st === "off");
  }
  function openSchedShiftEdit(idx) {
    var sc = activeSchedule();
    if (!sc || !sc.shifts || !sc.shifts[idx]) return;
    var sh = sc.shifts[idx];
    sched.editMode = "shift";
    sched.editIdx = idx;
    $("#schedEditTitle").textContent = "Edit " + (sh.day_of_week || "Shift");
    $("#schedEditSub").textContent = fmtDateShort(sh.date) || fmtWeekRange(sc);
    $("#schedShiftFields").classList.remove("hidden");
    $("#schedWeekFields").classList.add("hidden");
    $("#seDate").value = sh.date || "";
    $("#seDay").value = sh.day_of_week || "";
    setEditStatus(sh.status === "off" || sh.status === "unknown" ? sh.status : "scheduled");
    $("#seStart").value = sh.start_time || "";
    $("#seEnd").value = sh.end_time || "";
    $("#seRole").value = sh.role || "";
    $("#seNotes").value = sh.notes || "";
    $("#schedEditSave").textContent = "Save Shift";
    rememberFocus();
    $("#schedEditBackdrop").classList.remove("hidden");
    $("#schedEditSheet").classList.remove("hidden");
    focusDialog($("#schedEditSheet"));
  }
  function openSchedWeekEdit(isNew) {
    var sc = isNew ? null : activeSchedule();
    sched.editMode = isNew ? "new-week" : "week";
    sched.editIdx = -1;
    $("#schedEditTitle").textContent = isNew ? "Add Schedule Week" : "Edit Week Details";
    $("#schedEditSub").textContent = isNew ? "Creates 7 editable day cards" : fmtWeekRange(sc);
    $("#schedShiftFields").classList.add("hidden");
    $("#schedWeekFields").classList.remove("hidden");
    if (isNew) {
      var now = new Date();
      var day = now.getDay(), diff = now.getDate() - day + (day === 0 ? -6 : 1);
      var mon = new Date(now.getFullYear(), now.getMonth(), diff);
      var sun = new Date(mon.getFullYear(), mon.getMonth(), mon.getDate() + 6);
      var iso = function (d) { return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0"); };
      $("#swStart").value = iso(mon);
      $("#swEnd").value = iso(sun);
      $("#swStore").value = "";
      $("#swHours").value = "";
      $("#swEmp").value = "";
      $("#schedEditSave").textContent = "Create Week";
    } else {
      $("#swStart").value = sc.week_start || "";
      $("#swEnd").value = sc.week_end || "";
      $("#swStore").value = sc.store_number || "";
      $("#swHours").value = sc.total_hours != null ? String(sc.total_hours) : "";
      $("#swEmp").value = sc.employee_name || "";
      $("#schedEditSave").textContent = "Save Week";
    }
    rememberFocus();
    $("#schedEditBackdrop").classList.remove("hidden");
    $("#schedEditSheet").classList.remove("hidden");
    focusDialog($("#schedEditSheet"));
  }
  function closeSchedEdit() {
    if ($("#schedEditSheet").classList.contains("hidden")) return;
    $("#schedEditSheet").classList.add("hidden");
    $("#schedEditBackdrop").classList.add("hidden");
    restoreFocus();
  }
  function makeBlankWeekShifts(startIso) {
    var out = [], base = null;
    if (/^\d{4}-\d{2}-\d{2}$/.test(startIso || "")) {
      var p = startIso.split("-");
      base = new Date(Number(p[0]), Number(p[1]) - 1, Number(p[2]));
    }
    for (var i = 0; i < 7; i++) {
      var dStr = null, dow = SCHED_DAYS[i];
      if (base) {
        var d = new Date(base.getFullYear(), base.getMonth(), base.getDate() + i);
        dStr = d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
        dow = SCHED_DAYS[(d.getDay() + 6) % 7];
      }
      out.push({ date: dStr, day_of_week: dow, status: "off", start_time: null, end_time: null, role: null, notes: null });
    }
    return out;
  }

  $("#schedUploadBtn").addEventListener("click", function () { if (!sched.parsing) $("#schedFile").click(); });
  $("#schedAddWeekBtn").addEventListener("click", function () { openSchedWeekEdit(true); });
  $("#schedFile").addEventListener("change", function (e) {
    var f = e.target.files && e.target.files[0];
    e.target.value = "";
    if (!f) return;
    if (f.size > 15 * 1024 * 1024) {
      setSchedStatus("error", "<div><b>Photo too large</b><div>Image is larger than 15 MB. Please upload a smaller photo.</div></div>", true);
      return;
    }
    sched.parsing = true;
    $("#schedUploadBtn").disabled = true;
    $("#schedUploadLabel").textContent = "Reading…";
    setSchedStatus("parsing", '<span class="sched-spinner" aria-hidden="true"></span><div><b>Reading full weekly schedule with Gemini Vision…</b><div class="muted small">Extracting all employees & shifts so you can see who works with you.</div></div>', false);
    var fd = new FormData();
    fd.append("file", f, f.name || "schedule.jpg");
    fetch("/api/schedules/ocr", { method: "POST", body: fd }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) { return { ok: r.ok, status: r.status, data: j }; });
    }).then(function (res) {
      if (!res.ok || !res.data.ok) {
        var errMsg = res.data.error || ("Could not read that schedule image (HTTP " + res.status + ").");
        setSchedStatus("error", "<div><b>Couldn't read schedule</b><div>" + esc(errMsg) + "</div></div>", true);
        return;
      }
      var rec = res.data.schedule;
      sched.activeId = rec.id;
      sched.confirmDel = null;
      sched.view = (rec.roster && rec.roster.length && !rec.employee_name) ? "roster" : "mine";
      if (rec.warnings && rec.warnings.length) {
        setSchedStatus("warn", "<div><b>Schedule imported with " + rec.warnings.length + " note(s) to check below.</b></div>", true);
      } else {
        setSchedStatus("", "");
      }
      toast("Schedule imported");
      return loadSchedules();
    }).catch(function (err) {
      setSchedStatus("error", "<div><b>Upload failed</b><div>" + esc(err.message) + "</div></div>", true);
    }).then(function () {
      sched.parsing = false;
      $("#schedUploadBtn").disabled = false;
      $("#schedUploadLabel").textContent = "Upload Schedule Photo";
    });
  });

  $("#schedWeeks").addEventListener("click", function (e) {
    var b = e.target.closest("button[data-wid]");
    if (!b) return;
    sched.activeId = Number(b.dataset.wid);
    sched.confirmDel = null;
    renderSchedules();
  });
  $("#schedContent").addEventListener("click", function (e) {
    var vBtn = e.target.closest("button[data-sview]");
    if (vBtn) { sched.view = vBtn.dataset.sview === "roster" ? "roster" : "mine"; renderSchedules(); return; }
    if (e.target.closest("#schedJumpRoster")) { sched.view = "roster"; renderSchedules(); return; }
    var meBtn = e.target.closest("button[data-set-me]");
    if (meBtn) {
      var targetSc = activeSchedule();
      if (!targetSc) return;
      var chosenName = meBtn.dataset.setMe;
      meBtn.disabled = true;
      api("/api/schedules/" + targetSc.id, {
        method: "PUT",
        body: { owner_employee_name: chosenName },
      }).then(function () {
        sched.view = "mine";
        toast("Highlighting " + chosenName);
        return loadSchedules();
      }).catch(function (err) {
        meBtn.disabled = false;
        setSchedStatus("error", "<div><b>Couldn't update your row</b><div>" + esc(err.message) + "</div></div>", true);
      });
      return;
    }
    var dayBtn = e.target.closest("button[data-sidx]");
    if (dayBtn) { openSchedShiftEdit(Number(dayBtn.dataset.sidx)); return; }
    if (e.target.closest("#schedEditWeekBtn")) { openSchedWeekEdit(false); return; }
    if (e.target.closest("#schedViewPhotoBtn")) {
      var sc = activeSchedule();
      if (sc && sc.image_url) { rememberFocus(); $("#lightboxImg").src = sc.image_url; $("#lightbox").classList.remove("hidden"); focusDialog($("#lightbox")); }
      return;
    }
    if (e.target.closest("#schedDelBtn")) { sched.confirmDel = activeSchedule().id; renderSchedules(); return; }
    if (e.target.closest("#schedDelCancel")) { sched.confirmDel = null; renderSchedules(); return; }
    if (e.target.closest("#schedDelConfirm")) {
      var target = activeSchedule();
      if (!target) return;
      api("/api/schedules/" + target.id, { method: "DELETE" }).then(function () {
        sched.confirmDel = null;
        toast("Schedule deleted");
        return loadSchedules();
      }).catch(function (err) { toast("Delete failed: " + err.message); });
    }
  });

  $("#seStatus").addEventListener("click", function (e) {
    var b = e.target.closest("button[data-st]");
    if (b) setEditStatus(b.dataset.st);
  });
  $("#schedEditClose").addEventListener("click", closeSchedEdit);
  $("#schedEditBackdrop").addEventListener("click", closeSchedEdit);
  $("#schedEditSave").addEventListener("click", function () {
    var btn = $("#schedEditSave");
    btn.disabled = true;
    var p;
    if (sched.editMode === "new-week") {
      var ws = $("#swStart").value || "";
      var hrsVal = $("#swHours").value.trim();
      p = api("/api/schedules", {
        method: "POST",
        body: {
          week_start: ws,
          week_end: $("#swEnd").value || "",
          store_number: $("#swStore").value.trim(),
          employee_name: $("#swEmp").value.trim(),
          total_hours: hrsVal === "" ? null : Number(hrsVal),
          shifts: makeBlankWeekShifts(ws),
        },
      }).then(function (j) { sched.activeId = j.schedule.id; toast("Week created"); });
    } else if (sched.editMode === "week") {
      var sc = activeSchedule();
      var hv = $("#swHours").value.trim();
      p = api("/api/schedules/" + sc.id, {
        method: "PUT",
        body: {
          week_start: $("#swStart").value || "",
          week_end: $("#swEnd").value || "",
          store_number: $("#swStore").value.trim(),
          employee_name: $("#swEmp").value.trim(),
          total_hours: hv === "" ? null : Number(hv),
        },
      }).then(function () { toast("Week updated"); });
    } else {
      var sc2 = activeSchedule();
      var copy = (sc2.shifts || []).map(function (x) {
        return {
          date: x.date || null,
          day_of_week: x.day_of_week || null,
          status: x.status || "unknown",
          start_time: x.start_time || null,
          end_time: x.end_time || null,
          role: x.role || null,
          notes: x.notes || null,
        };
      });
      var st = sched.editStatus;
      copy[sched.editIdx] = {
        date: $("#seDate").value || null,
        day_of_week: $("#seDay").value || null,
        status: st,
        start_time: st === "off" ? null : ($("#seStart").value || null),
        end_time: st === "off" ? null : ($("#seEnd").value || null),
        role: $("#seRole").value.trim() || null,
        notes: $("#seNotes").value.trim() || null,
      };
      p = api("/api/schedules/" + sc2.id, { method: "PUT", body: { shifts: copy } }).then(function () { toast("Shift saved"); });
    }
    p.then(function () {
      closeSchedEdit();
      return loadSchedules();
    }).catch(function (err) {
      toast("Save failed: " + err.message);
    }).then(function () {
      btn.disabled = false;
    });
  });

  // ---------- boot
  loadHealth(); setInterval(function () { if (!document.hidden) loadHealth(); }, 30000);
  api("/api/settings").then(function (j) { state.meta = j; state.settings = j.settings; if (themeMode() === "pinned") applyMood(j.settings && j.settings.theme_mood, true); renderAppearanceSettings(); }).catch(function () {});
  var savedConv = null;
  try { savedConv = localStorage.getItem("gabriel.conv"); } catch (e) {}
  loadHistory(savedConv ? Number(savedConv) : null);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) { loadHealth(); if (state.tab === "system") loadSysTab(true); if (state.tab === "chat" && !state.busy && state.conv) loadHistory(state.conv, null, { keepScroll: !stick }); } });

  // ---------- v2.7.0: Resilient PWA Service Worker + Online/Offline Reconnect Banner
  (function () {
    var bar = $("#offlineBar");
    function syncNet() { if (bar) bar.classList.toggle("hidden", navigator.onLine !== false); }
    window.addEventListener("online", function () { syncNet(); toast("Back online — reconnected to BlackPi2"); });
    window.addEventListener("offline", syncNet);
    syncNet();
    if ("serviceWorker" in navigator) {
      window.addEventListener("load", function () {
        navigator.serviceWorker.register("/sw.js").catch(function () {});
      });
    }
  })();


  // ---------- v2.8.0: Gracie Voice (Piper TTS) — single shared iOS-Chrome-safe <audio> element
  var gracieAudio = new Audio();
  gracieAudio.playsInline = true;
  gracieAudio.preload = "auto";
  var speakingBtn = null;
  function stopSpeaking() {
    try { gracieAudio.pause(); gracieAudio.currentTime = 0; } catch (e) {}
    if (speakingBtn) { speakingBtn.classList.remove("speaking"); var sp = speakingBtn.querySelector("span"); if (sp) sp.textContent = "Listen"; speakingBtn = null; }
  }
  gracieAudio.addEventListener("ended", stopSpeaking);
  gracieAudio.addEventListener("error", stopSpeaking);
  function speakText(text, btn) {
    if (!text || !text.trim()) return;
    if (btn && speakingBtn === btn) { stopSpeaking(); return; }
    stopSpeaking();
    if (btn) { speakingBtn = btn; btn.classList.add("speaking"); var sp = btn.querySelector("span"); if (sp) sp.textContent = "…"; }
    // v4.2.5: unlock iOS WebKit audio element synchronously inside the user tap gesture before async /api/tts
    try { gracieAudio.src = "data:audio/wav;base64,UklGRigAAABXQVZFZm10IBIAAAABAAEARKwAAIhYAQACABAAAABkYXRhAgAAAAEA"; var _u = gracieAudio.play(); if (_u && _u.catch) _u.catch(function () {}); } catch (e) {}
    api("/api/tts", { method: "POST", body: { text: text, mood: activeMood, level: activeMoodLevel } }).then(function (j) {
      if (btn && speakingBtn !== btn) return;
      if (btn) { var sp2 = btn.querySelector("span"); if (sp2) sp2.textContent = "Stop"; }
      gracieAudio.src = j.url;
      var pr = gracieAudio.play();
      if (pr && pr.catch) pr.catch(function () { stopSpeaking(); toast("Tap Listen to play audio on iOS"); });
    }).catch(function (e) { stopSpeaking(); toast(e.message || "Voice unavailable"); });
  }
  var asSw = $("#autoSpeakSwitch");
  if (asSw) {
    asSw.addEventListener("change", function () {
      var on = !!asSw.checked;
      if (state.settings) state.settings.auto_speak = on;
      saveSettings({ auto_speak: on }, on ? "Auto-Speak enabled" : "Auto-Speak turned off");
    });
  }
  document.addEventListener("click", function (e) {
    var b = e.target.closest('.msg-act[data-act="speak"]');
    if (!b) return;
    var row = b.closest(".msg");
    if (row) speakText(rawOf(row), b);
  });


  // ---------- v4.1.0: Two-Way Voice Mic (Web Speech API) + Mind & Pulse Card ----------
  (function initVoiceMic() {
    var btn = $("#micBtn");
    if (!btn) return;
    var SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) { btn.style.display = "none"; return; }
    var rec = null, listening = false;
    btn.addEventListener("click", function () {
      if (listening && rec) { try { rec.stop(); } catch (e) {} return; }
      try {
        rec = new SR();
        rec.lang = "en-US";
        rec.interimResults = true;
        rec.continuous = false;
        listening = true;
        btn.classList.add("rec");
        var inp = $("#input"), base = inp ? inp.value : "";
        rec.onresult = function (ev) {
          var t = "";
          for (var i = 0; i < ev.results.length; i++) t += ev.results[i][0].transcript;
          if (inp) { inp.value = (base ? base + " " : "") + t; inp.dispatchEvent(new Event("input")); }
        };
        rec.onend = function () { listening = false; btn.classList.remove("rec"); };
        rec.onerror = function (ev) {
          listening = false; btn.classList.remove("rec");
          var code = (ev && ev.error) || "";
          if (code === "no-speech" || code === "aborted") return;
          toast(code === "not-allowed" ? "Mic permission denied" : ("Mic error: " + (code || "unavailable")));
        };
        rec.start();
      } catch (e) { listening = false; btn.classList.remove("rec"); toast("Mic unavailable"); }
    });
  })();

  function loadMindCard() {
    var el = $("#mindCard");
    if (!el) return;
    api("/api/autonomy").then(function (st) {
      var mode = (st.config && st.config.autonomy_mode) || "auto";
      var som = st.somatic || {};
      var diary = (st.diaries && st.diaries[0]) ? st.diaries[0].summary : "First nightly dream runs at 3:00 AM.";
      el.innerHTML =
        '<div class="row"><strong>Gracie&#39;s Mind &amp; Pulse</strong><span class="mind-pill">' + esc(st.mind_state || "IDLE") + '</span></div>' +
        '<div class="muted" style="font-size:12.5px;margin-top:4px">' +
          (som.temp_f ? esc(som.temp_f + "°F · " + (som.ram_avail_gib || "?") + " GiB free · ") : "") +
          'Quiet ' + esc((st.config && st.config.quiet_start) || "22:00") + '–' + esc((st.config && st.config.quiet_end) || "08:00") +
        '</div>' +
        (st.active_goal ? '<div style="font-size:12.5px;margin-top:6px"><strong>Focus:</strong> ' + esc(st.active_goal) + '</div>' : '') +
        '<div class="muted" style="font-size:12px;margin-top:6px"><strong>Latest Dream:</strong> ' + esc(diary) + '</div>' +
        (function () {
          var ms = st.memory_stats || {};
          var loops = (st.open_loops || []).slice(0, 3);
          var statsLine = '<div class="muted" style="font-size:11.5px;margin-top:5px">Episodic Memories: <strong>' + esc(ms.total || 0) + '</strong> · Reflections: <strong>' + esc(ms.reflections || 0) + '</strong> · Builder Queue: <strong>' + esc(ms.builder_queue_pending || 0) + '</strong> · Traits: <strong>' + esc(ms.traits || 0) + '</strong></div>';
          if (!loops.length) return statsLine;
          return statsLine + '<div style="font-size:12px;margin-top:6px"><strong>Open Loops:</strong> ' + loops.map(function (lp) {
            return '<span style="display:inline-flex;align-items:center;gap:4px;margin:2px 6px 0 0;padding:2px 7px;border-radius:999px;background:rgba(255,255,255,.07)">' + esc(lp.topic) + ' <button type="button" data-resolve-loop="' + lp.id + '" style="border:0;background:none;color:inherit;cursor:pointer;padding:0 2px;font-weight:700" title="Mark resolved">✓</button></span>';
          }).join("") + '</div>';
        })() +
        '<div class="mind-actions">' +
          ["auto", "quiet", "paused"].map(function (m) {
            return '<button type="button" class="pill' + (mode === m ? " on" : "") + '" data-amode="' + m + '">' + m.toUpperCase() + '</button>';
          }).join("") +
          '<button type="button" class="pill" data-apulse="heartbeat">Pulse Now</button>' +
          '<button type="button" class="pill" data-apulse="dream">Dream Now</button><button type="button" class="pill" data-apulse="explore">Explore Web</button>' +
        '</div>';
    }).catch(function () {});
  }
  document.addEventListener("click", function (e) {
    var mb = e.target.closest("[data-amode]");
    if (mb) {
      api("/api/autonomy/config", { method: "POST", body: JSON.stringify({ autonomy_mode: mb.dataset.amode }) })
        .then(function () { toast("Autonomy: " + mb.dataset.amode.toUpperCase()); loadMindCard(); })
        .catch(function (err) { toast("Autonomy update failed: " + ((err && err.message) || "error")); });
      return;
    }
    var rl = e.target.closest("[data-resolve-loop]");
    if (rl) {
      api("/api/open-loops", { method: "POST", body: JSON.stringify({ action: "resolve", id: Number(rl.dataset.resolveLoop) }) })
        .then(function () { toast("Loop resolved"); loadMindCard(); })
        .catch(function (err) { toast("Resolve failed: " + ((err && err.message) || "error")); });
      return;
    }
    var pb = e.target.closest("[data-apulse]");
    if (pb) {
      var act = pb.dataset.apulse;
      toast("Running " + act + "…");
      api("/api/autonomy/pulse", { method: "POST", body: JSON.stringify({ action: act }) })
        .then(function () { toast("Done: " + act); loadMindCard(); })
        .catch(function (err) { toast("Pulse failed: " + ((err && err.message) || "error")); });
    }
  });

  // ---------- v6.0.0: Gracie's Read-Only Soul & Journal Tab
  // ---------- v6.0.0: Gracie's Live 2D Cyber-Cozy Sim World (60fps HTML5 Canvas)
  var _wSprites = {};
  function getWorldSprite(key) {
    if (!key) return null;
    if (_wSprites[key] === false) return null;
    if (_wSprites[key] && _wSprites[key].complete && _wSprites[key].naturalWidth > 0) return _wSprites[key];
    if (!_wSprites[key]) {
      var img = new Image();
      img.onerror = function () { _wSprites[key] = false; };
      img.src = "/sprites/" + encodeURIComponent(key) + ".png";
      _wSprites[key] = img;
    }
    return null;
  }
  var _wData = null, _wRaf = 0, _wPoll = 0, _wGx = 54, _wGy = 74, _wBound = false, _wActive = false;
  var _wLighting = {
    violet:   { glow: "rgba(139,92,246,0.22)", rim: "#a78bfa", floor: "#121020" },
    amber:    { glow: "rgba(245,158,11,0.22)", rim: "#fbbf24", floor: "#18130c" },
    midnight: { glow: "rgba(56,189,248,0.18)", rim: "#38bdf8", floor: "#090d18" },
    cozy:     { glow: "rgba(244,114,182,0.20)", rim: "#f472b6", floor: "#191018" }
  };

  var _wRipples = [], _wLastWander = 0, _wMicroDx = 0, _wMicroDy = 0;
  function worldInteract(action, extra, okMsg) {
    var payload = Object.assign({ action: action }, extra || {});
    api("/api/world/interact", { method: "POST", body: payload }).then(function (d) {
      if (d && d.ok) {
        _wData = d;
        _wMicroDx = 0; _wMicroDy = 0;
        renderWorldCards();
        if (okMsg) toast(okMsg);
      }
    }).catch(function (e) { toast("Loft error: " + (e && e.message ? e.message : "failed")); });
  }

  function fetchWorld() {
    if (document.hidden || !_wActive) return;
    api("/api/world").then(function (d) {
      if (!d || !d.ok) return;
      if (!_wData && d.state) { _wGx = Number(d.state.x) || 54; _wGy = Number(d.state.y) || 74; }
      _wData = d;
      renderWorldCards();
    }).catch(function () {});
  }

  function renderWorldCards() {
    if (!_wData || !_wData.state) return;
    var st = _wData.state, rooms = _wData.rooms || {};
    var rLbl = (rooms[st.room] && rooms[st.room].label) || st.room || "Loft";
    var rt = $("#worldRoomTitle"), sp = $("#worldSkyPill");
    if (rt) rt.textContent = "Gracie's Loft · " + rLbl;
    var wx = _wData.weather || {}; var wxTxt = wx.temp_f != null ? (" · " + Math.round(wx.temp_f) + "°F " + (wx.cond || "")) : "";
    if (sp) sp.textContent = String(_wData.sky || "live").toUpperCase() + wxTxt.toUpperCase();
    var mBtn = $("#wBtnMusic");
    if (mBtn) mBtn.textContent = st.music_on ? "🎵 Synth: ON" : "🔇 Synth: OFF";

    var sc = $("#worldStatsCard");
    if (sc) {
      var bar = function (lbl, val, col) {
        var v = Math.max(0, Math.min(100, Number(val) || 0));
        return '<div style="margin-bottom:6px"><div class="row" style="font-size:12px;margin-bottom:3px"><span>' + esc(lbl) + '</span><span class="muted">' + v + '%</span></div>' +
          '<div style="height:6px;border-radius:999px;background:rgba(255,255,255,.08);overflow:hidden"><div style="height:100%;width:' + v + '%;background:' + col + ';border-radius:999px;transition:width .4s"></div></div></div>';
      };
      sc.innerHTML =
        '<div class="row" style="font-size:13px;margin-bottom:8px"><span><strong>Now:</strong> ' + esc(st.activity || "Chilling") + '</span><span class="mind-pill" style="margin-left:6px">⚡ ' + esc(st.sparks != null ? st.sparks : 120) + ' Sparks</span></div>' +'<div class="muted" style="font-size:11.5px;margin-bottom:8px;line-height:1.5">💿 <strong>' + esc(st.music_on ? (st.now_playing || "Dark Synth Vinyl") : "Paused") + '</strong> · 📺 <strong>' + esc(st.tv_on ? (st.tv_channel || "ON") : "TV Off") + '</strong><br>📖 <strong>' + esc((st.current_book || "Neuromancer").slice(0, 26)) + '</strong> (p.' + esc(st.book_page || 1) + ') · 🖥️ <strong>' + esc(st.computer_app || "BlackPi2 Terminal") + '</strong></div>' +
        bar("⚡ Energy", st.energy, "#a78bfa") +
        bar("✨ Vibe", st.vibe, "#f59e0b") +
        bar("🔍 Curiosity", st.curiosity, "#38bdf8") +
        bar("☕ Cafecito", st.cafecito, "#f472b6") +(_wData.dream_goal ? ('<div style="margin-top:8px;padding-top:8px;border-top:1px solid rgba(255,255,255,.08)"><div class="row" style="font-size:12px;margin-bottom:4px"><span>🎯 Saving for: <strong>' + esc(_wData.dream_goal.icon) + ' ' + esc(_wData.dream_goal.name) + '</strong></span><span class="muted">⚡ ' + esc(_wData.dream_goal.current) + '/' + esc(_wData.dream_goal.price) + '</span></div><div style="height:6px;border-radius:999px;background:rgba(255,255,255,.08);overflow:hidden"><div style="height:100%;width:' + esc(_wData.dream_goal.pct) + '%;background:linear-gradient(90deg,#8b5cf6,#f59e0b);border-radius:999px;transition:width .4s"></div></div></div>') : "");
    }

    var ib = $("#worldItemsBox");
    if (ib) {
      var items = _wData.items || [];
      ib.innerHTML = '<div class="sec-h" style="margin:6px 0 8px;font-size:11.5px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted)">In Her Loft (' + items.length + ')</div>' +
        '<div class="card">' + (items.length ? items.map(function (it) {
          return '<div class="row" style="padding:6px 0;border-top:1px solid rgba(255,255,255,.06);font-size:13px;align-items:flex-start"><div style="flex:1"><strong>' + esc(it.icon || "✨") + ' ' + esc(it.name) + '</strong> <span class="muted" style="font-size:11px">(' + esc(it.room) + ')</span>' +
            (it.note ? '<div class="muted" style="font-size:12px;margin-top:2px">' + esc(it.note) + '</div>' : '') + '</div><button type="button" class="btn sm w-rm-item" data-id="' + esc(it.id) + '" style="padding:2px 7px;font-size:11px" title="Tidy up">×</button></div>';
        }).join("") : '<div class="muted" style="font-size:12.5px">No items yet.</div>') + '</div>';
    }

    var cp = $("#worldCatalogPanel");
    if (cp && _wData.catalog) {
      var spk = Number(st.sparks || 0);
      var ownedSet = {}; (_wData.items || []).forEach(function (it) { ownedSet[it.name] = true; });
      var cKeys = Object.keys(_wData.catalog);
      cp.innerHTML = '<div class="muted" style="font-size:11.5px;margin-bottom:6px">Loft Catalog (Balance: <strong>⚡ ' + spk + ' Sparks</strong>)</div><div style="display:flex;flex-wrap:wrap;gap:6px">' +
        cKeys.map(function (k) {
          var it = _wData.catalog[k], own = !!ownedSet[it.name];
          return '<button type="button" class="btn sm w-buy-btn" data-key="' + esc(k) + '"' + (own || spk < it.price ? ' disabled style="opacity:.5"' : '') + '>' + esc(it.icon) + ' ' + esc(it.name) + ' · ' + (own ? 'Owned' : ('⚡' + it.price)) + '</button>';
        }).join("") + '</div>';
    }
    var rb = $("#worldRecipesBox");
    if (rb && _wData.recipes) {
      rb.innerHTML = Object.keys(_wData.recipes).map(function (k) {
        var r = _wData.recipes[k];
        return '<button type="button" class="btn sm w-craft-btn" data-key="' + esc(k) + '">' + esc(r.icon) + ' ' + esc(r.name) + '</button>';
      }).join("");
    }
    var lb = $("#worldLogBox");
    if (lb) {
      var log = _wData.log || [];
      lb.innerHTML = '<div class="sec-h" style="margin:6px 0 8px;font-size:11.5px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted)">Loft Activity</div>' +
        '<div class="card">' + (log.length ? log.slice(0, 8).map(function (l) {
          return '<div style="padding:5px 0;border-top:1px solid rgba(255,255,255,.06);font-size:12.5px"><span class="muted" style="font-size:11px">' + esc((l.created_at || "").slice(11, 16)) + '</span> · <strong>' + esc(l.actor) + ':</strong> ' + esc(l.detail) + '</div>';
        }).join("") : '<div class="muted" style="font-size:12.5px">Quiet in the loft so far.</div>') + '</div>';
    }
  }

  function drawWorldFrame(ts) {
    if (!_wActive) { _wRaf = 0; return; }
    if (document.hidden) { _wRaf = requestAnimationFrame(drawWorldFrame); return; }
    var cv = $("#worldCanvas");
    if (!cv || !cv.getContext) { _wRaf = 0; return; }
    var ctx = cv.getContext("2d"), W = cv.width, H = cv.height, t = (ts || 0) * 0.001;
    var st = (_wData && _wData.state) || { target_x: 54, target_y: 74, lighting: "violet", music_on: 1, thought: "Loading loft…", room: "couch" };
    var pal = _wLighting[st.lighting] || _wLighting.violet;
    var sky = (_wData && _wData.sky) || "night";

    if (t - _wLastWander > 5.5) {
      _wLastWander = t;
      _wMicroDx = (Math.random() - 0.5) * 8;
      _wMicroDy = (Math.random() - 0.5) * 5;
    }
    var tx = Math.max(10, Math.min(90, (Number(st.target_x) || 54) + _wMicroDx));
    var ty = Math.max(16, Math.min(86, (Number(st.target_y) || 74) + _wMicroDy));
    _wGx += (tx - _wGx) * 0.045;
    _wGy += (ty - _wGy) * 0.045;

    ctx.fillStyle = pal.floor;
    ctx.fillRect(0, 0, W, H);
    ctx.strokeStyle = "rgba(255,255,255,0.035)";
    ctx.lineWidth = 1;
    for (var gx = 40; gx < W; gx += 40) { ctx.beginPath(); ctx.moveTo(gx, 96); ctx.lineTo(gx, H); ctx.stroke(); }
    for (var gy = 100; gy < H; gy += 40) { ctx.beginPath(); ctx.moveTo(0, gy); ctx.lineTo(W, gy); ctx.stroke(); }

    var grad = ctx.createLinearGradient(0, 0, 0, 96);
    if (sky === "day") { grad.addColorStop(0, "#1d4ed8"); grad.addColorStop(1, "#60a5fa"); }
    else if (sky === "sunset") { grad.addColorStop(0, "#4c1d95"); grad.addColorStop(0.6, "#db2777"); grad.addColorStop(1, "#f59e0b"); }
    else if (sky === "dawn") { grad.addColorStop(0, "#1e1b4b"); grad.addColorStop(1, "#fb7185"); }
    else { grad.addColorStop(0, "#050714"); grad.addColorStop(1, "#1e1b4b"); }
    ctx.fillStyle = grad;
    ctx.fillRect(14, 10, W - 28, 82);
    ctx.strokeStyle = pal.rim;
    ctx.lineWidth = 2;
    ctx.strokeRect(14, 10, W - 28, 82);

    if (sky === "night" || sky === "dawn") {
      for (var si = 0; si < 22; si++) {
        var sx = 28 + ((si * 97) % (W - 56)), sy = 18 + ((si * 37) % 62);
        var al = 0.35 + 0.55 * Math.abs(Math.sin(t * 1.4 + si));
        ctx.fillStyle = "rgba(255,255,255," + al.toFixed(2) + ")";
        ctx.fillRect(sx, sy, 2.5, 2.5);
      }
      ctx.fillStyle = "#fde68a";
      ctx.beginPath(); ctx.arc(W - 68, 38, 12, 0, Math.PI * 2); ctx.fill();
    } else {
      ctx.fillStyle = "#fde047";
      ctx.beginPath(); ctx.arc(W - 76, 40, 14, 0, Math.PI * 2); ctx.fill();
    }
    var wxCond = (_wData && _wData.weather && _wData.weather.cond) || "clear";
    if (wxCond === "cloudy" || wxCond === "rain") {
      ctx.fillStyle = "rgba(226,232,240,0.28)";
      for (var ci = 0; ci < 3; ci++) {
        var cx = 40 + (((t * 14) + ci * 230) % (W - 90));
        ctx.beginPath(); ctx.ellipse(cx, 32 + (ci % 2) * 14, 34, 12, 0, 0, Math.PI * 2); ctx.fill();
      }
    }
    if (wxCond === "rain") {
      ctx.strokeStyle = "rgba(147,197,253,0.55)"; ctx.lineWidth = 1.4;
      for (var rni = 0; rni < 26; rni++) {
        var rx = 20 + ((rni * 27) % (W - 40)), ry = 14 + (((t * 130) + rni * 19) % 74);
        ctx.beginPath(); ctx.moveTo(rx, ry); ctx.lineTo(rx - 4, ry + 9); ctx.stroke();
      }
    }

    // Live LED Update Marquee Wall Board (Gracie's #507 request!)
    var updTxt = String((_wData && _wData.latest_update) || "v6.0.0 — Gracie's Living Apartment");
    ctx.fillStyle = "rgba(8,6,18,0.92)";
    ctx.strokeStyle = "rgba(139,92,246,0.55)";
    ctx.lineWidth = 1.2;
    ctx.beginPath(); ctx.roundRect(14, 98, W - 28, 22, 6); ctx.fill(); ctx.stroke();
    ctx.save();
    ctx.beginPath(); ctx.rect(20, 98, W - 40, 22); ctx.clip();
    ctx.font = "600 11.5px ui-monospace, SFMono-Regular, Menlo, monospace";
    var mw = ctx.measureText(updTxt).width + 80;
    var mx = W - 20 - ((t * 42) % (mw + W));
    ctx.fillStyle = "#c4b5fd";
    ctx.fillText("★ " + updTxt + "   ·   ★ " + updTxt, mx, 113);
    ctx.restore();

    var zones = [
      { id: "balcony",  x: 250, y: 58,  w: 220, h: 46, lbl: "Neon Balcony",    ic: "🌙" },
      { id: "desk",     x: 36,  y: 128, w: 210, h: 108, lbl: "Terminal Desk",  ic: "🖥️" },
      { id: "cafecito", x: 474, y: 128, w: 210, h: 108, lbl: "Cafecito Bar",   ic: "☕" },
      { id: "synth",    x: 36,  y: 298, w: 210, h: 126, lbl: "Synth & Vinyl",  ic: "🎹" },
      { id: "couch",    x: 290, y: 298, w: 240, h: 126, lbl: "Chill Lounge",   ic: "🛋️" }
    ];
    zones.forEach(function (z) {
      var active = st.room === z.id;
      ctx.fillStyle = active ? pal.glow : "rgba(255,255,255,0.035)";
      ctx.strokeStyle = active ? pal.rim : "rgba(255,255,255,0.12)";
      ctx.lineWidth = active ? 2.2 : 1.2;
      ctx.beginPath(); ctx.roundRect(z.x, z.y, z.w, z.h, 14); ctx.fill(); ctx.stroke();
      ctx.fillStyle = active ? "#f5f3ff" : "rgba(226,232,240,0.68)";
      ctx.font = "600 14px system-ui, -apple-system, sans-serif";
      ctx.fillText(z.ic + " " + z.lbl, z.x + 12, z.y + 24);
      if (z.id === "synth" && st.music_on) {
        for (var bi = 0; bi < 8; bi++) {
          var bh = 8 + Math.abs(Math.sin(t * 5 + bi * 0.9)) * 28;
          ctx.fillStyle = bi % 2 ? "#f59e0b" : "#a78bfa";
          ctx.fillRect(z.x + 18 + bi * 22, z.y + z.h - 14 - bh, 12, bh);
        }
      }
    });

    // Drawn 2D Appliances: Dual Monitors on Desk, Steaming Espresso Machine, Spinning Vinyl Turntable
    ctx.fillStyle = "#1e1b4b"; ctx.fillRect(54, 166, 46, 28); ctx.strokeStyle = "#8b5cf6"; ctx.lineWidth = 1.5; ctx.strokeRect(54, 166, 46, 28);
    ctx.fillStyle = "#0f172a"; ctx.fillRect(108, 170, 38, 24); ctx.strokeStyle = "#f59e0b"; ctx.strokeRect(108, 170, 38, 24);
    // Espresso steam particles on Cafecito Bar
    ctx.fillStyle = "rgba(255,255,255,0.22)";
    for (var sti = 0; sti < 3; sti++) {
      ctx.beginPath(); ctx.arc(604 + Math.sin(t * 2 + sti) * 4, 170 - ((t * 14 + sti * 11) % 24), 3, 0, Math.PI * 2); ctx.fill();
    }
    // Spinning Vinyl Record on Synth Deck
    ctx.save(); ctx.translate(206, 368); ctx.rotate(st.music_on ? t * 2.4 : 0);
    ctx.fillStyle = "#09090b"; ctx.beginPath(); ctx.arc(0, 0, 18, 0, Math.PI * 2); ctx.fill();
    ctx.strokeStyle = "#a78bfa"; ctx.lineWidth = 1.2; ctx.beginPath(); ctx.arc(0, 0, 12, 0, Math.PI * 1.4); ctx.stroke();
    ctx.fillStyle = "#f59e0b"; ctx.beginPath(); ctx.arc(0, 0, 5, 0, Math.PI * 2); ctx.fill();
    ctx.restore();

    // Live Glowing Amber Nixie Tube Wall Clock (renders real Georgia ET time once Gracie crafts nixie_clock!)
    var hasNixie = ((_wData && _wData.items) || []).some(function (it) { return it.sprite_key === "nixie_clock" || /nixie|clock/i.test(it.name || ""); });
    if (hasNixie) {
      var clkTxt = new Date().toLocaleTimeString("en-US", { timeZone: "America/New_York", hour: "numeric", minute: "2-digit" });
      ctx.fillStyle = "rgba(18,10,6,0.94)";
      ctx.strokeStyle = "#f59e0b";
      ctx.lineWidth = 1.6;
      ctx.beginPath(); ctx.roundRect(268, 128, 184, 34, 8); ctx.fill(); ctx.stroke();
      ctx.fillStyle = "#fbbf24";
      ctx.shadowColor = "#f59e0b"; ctx.shadowBlur = 10;
      ctx.font = "700 16px ui-monospace, SFMono-Regular, Menlo, monospace";
      ctx.textAlign = "center";
      ctx.fillText("🕰️ " + clkTxt + " ET", 360, 151);
      ctx.textAlign = "left";
      ctx.shadowBlur = 0;
    }

    // Live Animated CRT TV Screen when TV is ON
    if (st.tv_on) {
      ctx.fillStyle = "#090d1a";
      ctx.strokeStyle = "#38bdf8";
      ctx.lineWidth = 1.6;
      ctx.beginPath(); ctx.roundRect(458, 308, 62, 42, 6); ctx.fill(); ctx.stroke();
      // Animated scanlines / retro glow
      for (var tvl = 0; tvl < 5; tvl++) {
        ctx.fillStyle = tvl % 2 ? "rgba(56,189,248,0.35)" : "rgba(167,139,250,0.35)";
        ctx.fillRect(463, 314 + tvl * 6 + ((t * 8) % 3), 52, 2.5);
      }
      ctx.fillStyle = "#bae6fd"; ctx.font = "600 9px monospace";
      ctx.fillText("TV LIVE", 470, 344);
    }

    // Render Keepsakes & Placed Furniture (uses /sprites/<sprite_key>.png if present, else crisp emoji)
    ctx.imageSmoothingEnabled = false;
    var items = (_wData && _wData.items) || [];
    ctx.font = "20px system-ui, sans-serif";
    items.slice(0, 18).forEach(function (it) {
      var px = (Number(it.x) / 100) * W, py = (Number(it.y) / 100) * H;
      var spr = getWorldSprite(it.sprite_key);
      if (spr) ctx.drawImage(spr, px - 16, py - 16, 32, 32);
      else ctx.fillText(it.icon || "✨", px - 10, py + 8);
    });

    var gxPx = (_wGx / 100) * W, gyPx = (_wGy / 100) * H;
    var bob = Math.sin(t * 3.4) * 3.5;

    var moodStr = String((_wData && _wData.mood) || "content").toLowerCase();
    var hCol = /flirty|affectionate|loving|warm/.test(moodStr) ? "244,114,182" : (/pissed|annoyed|fiery/.test(moodStr) ? "245,158,11" : (/sleepy|tired|dream/.test(moodStr) ? "56,189,248" : "139,92,246"));
    var halo = ctx.createRadialGradient(gxPx, gyPx + bob, 4, gxPx, gyPx + bob, 40);
    halo.addColorStop(0, "rgba(" + hCol + ",0.58)");
    halo.addColorStop(1, "rgba(" + hCol + ",0)");
    ctx.fillStyle = halo;
    ctx.beginPath(); ctx.arc(gxPx, gyPx + bob, 38, 0, Math.PI * 2); ctx.fill();

    ctx.fillStyle = "rgba(0,0,0,0.45)";
    ctx.beginPath(); ctx.ellipse(gxPx, gyPx + 24, 16, 6, 0, 0, Math.PI * 2); ctx.fill();

    var gSpr = getWorldSprite("gracie_idle");
    if (gSpr) {
      ctx.imageSmoothingEnabled = false;
      ctx.drawImage(gSpr, gxPx - 24, gyPx - 32 + bob, 48, 48);
    } else {
    ctx.fillStyle = "#7c3aed";
    ctx.beginPath(); ctx.roundRect(gxPx - 13, gyPx - 2 + bob, 26, 22, 9); ctx.fill();
    ctx.fillStyle = "#1e1b2e";
    ctx.beginPath(); ctx.arc(gxPx, gyPx - 14 + bob, 17, 0, Math.PI * 2); ctx.fill();
    ctx.fillStyle = "#f1c29b";
    ctx.beginPath(); ctx.arc(gxPx, gyPx - 12 + bob, 12.5, 0, Math.PI * 2); ctx.fill();
    var blinking = (t % 4.2) > 4.05 || /sleepy|dream/.test(moodStr) || /resting|dreaming/i.test(st.activity || "");
    ctx.fillStyle = "#1e1b2e";
    if (blinking) {
      ctx.fillRect(gxPx - 6.5, gyPx - 13 + bob, 4, 1.5);
      ctx.fillRect(gxPx + 2.5, gyPx - 13 + bob, 4, 1.5);
    } else {
      ctx.beginPath(); ctx.arc(gxPx - 4.5, gyPx - 13 + bob, 2, 0, Math.PI * 2); ctx.arc(gxPx + 4.5, gyPx - 13 + bob, 2, 0, Math.PI * 2); ctx.fill();
    }
    if (/resting|dreaming/i.test(st.activity || "")) {
      ctx.font = "600 13px system-ui"; ctx.fillStyle = "rgba(186,230,253,0.85)";
      ctx.fillText("Zzz", gxPx + 16, gyPx - 24 - ((t * 10) % 14));
    } else if (/flirty|affectionate|loving/.test(moodStr)) {
      ctx.font = "13px system-ui";
      ctx.fillText("💜", gxPx + 16, gyPx - 22 - ((t * 12) % 16));
    }
    ctx.strokeStyle = "#9f1239"; ctx.lineWidth = 1.6;
    ctx.beginPath(); ctx.arc(gxPx, gyPx - 9.5 + bob, 3.8, 0.15 * Math.PI, 0.85 * Math.PI); ctx.stroke();
    ctx.strokeStyle = "#c4b5fd"; ctx.lineWidth = 2.5;
    ctx.beginPath(); ctx.arc(gxPx, gyPx - 14 + bob, 13.5, Math.PI * 1.15, Math.PI * 1.85); ctx.stroke();
    }

    var th = String(st.thought || "Chilling 💜").slice(0, 44);
    ctx.font = "500 13px system-ui, -apple-system, sans-serif";
    var bw = Math.min(300, ctx.measureText(th).width + 24);
    var bx = Math.max(12, Math.min(W - bw - 12, gxPx - bw / 2));
    var by = Math.max(14, gyPx - 66 + bob);
    ctx.fillStyle = "rgba(15,12,28,0.92)";
    ctx.strokeStyle = pal.rim;
    ctx.lineWidth = 1.5;
    ctx.beginPath(); ctx.roundRect(bx, by, bw, 28, 12); ctx.fill(); ctx.stroke();
    ctx.fillStyle = "#f5f3ff";
    ctx.fillText(th, bx + 12, by + 18);

    if (st.music_on) {
      ctx.font = "15px system-ui, sans-serif";
      ctx.fillStyle = "rgba(245,158,11,0.75)";
      ctx.fillText("♪", 60 + Math.sin(t * 2.2) * 14, 304 - ((t * 18) % 34));
      ctx.fillStyle = "rgba(167,139,250,0.75)";
      ctx.fillText("♫", 110 + Math.cos(t * 1.9) * 14, 312 - (((t * 18) + 16) % 34));
    }
    for (var ri = _wRipples.length - 1; ri >= 0; ri--) {
      var rp = _wRipples[ri];
      var age = t - rp.t;
      if (age > 0.7) { _wRipples.splice(ri, 1); continue; }
      ctx.strokeStyle = "rgba(196,181,253," + (1 - age / 0.7).toFixed(2) + ")";
      ctx.lineWidth = 2;
      ctx.beginPath(); ctx.arc(rp.x, rp.y, 8 + age * 42, 0, Math.PI * 2); ctx.stroke();
    }
    _wRaf = requestAnimationFrame(drawWorldFrame);
  }

  function bindWorldEvents() {
    if (_wBound) return;
    _wBound = true;
    var cv = $("#worldCanvas");
    if (cv) {
      cv.addEventListener("click", function (ev) {
        var r = cv.getBoundingClientRect();
        var px = ((ev.clientX - r.left) / r.width) * 100;
        var py = ((ev.clientY - r.top) / r.height) * 100;
        _wRipples.push({ x: (px / 100) * cv.width, y: (py / 100) * cv.height, t: performance.now() * 0.001 });
        var dist = Math.hypot(px - _wGx, py - _wGy);
        var hitItem = null;
        ((_wData && _wData.items) || []).forEach(function (it) {
          if (!hitItem && Math.hypot(px - Number(it.x), py - Number(it.y)) < 7.5) hitItem = it;
        });
        if (dist < 11) worldInteract("tap_gracie", {}, "Tapped Gracie 💜");
        else if (hitItem) worldInteract("move_to", { x: Math.round(Number(hitItem.x)), y: Math.round(Number(hitItem.y)) }, (hitItem.icon || "✨") + " " + hitItem.name + (hitItem.note ? " — " + hitItem.note : ""));
        else worldInteract("move_to", { x: Math.round(px), y: Math.round(py) });
      });
    }
    var bCaf = $("#wBtnCafecito"), bMus = $("#wBtnMusic"), bLit = $("#wBtnLight"), bGft = $("#wBtnGift"), bNot = $("#wBtnNote");
    var gPan = $("#worldGiftPanel"), nPan = $("#worldNotePanel");
    if (bCaf) bCaf.addEventListener("click", function () { worldInteract("brew_cafecito", {}, "Brewed cafecito ☕"); });
    if (bMus) bMus.addEventListener("click", function () { worldInteract("toggle_music", {}, "Toggled Synth 🎵"); });
    if (bLit) bLit.addEventListener("click", function () { worldInteract("cycle_lighting", {}, "Switched loft lighting 💡"); });
    if (bGft && gPan) bGft.addEventListener("click", function () { gPan.classList.toggle("hidden"); if (nPan) nPan.classList.add("hidden"); });
    if (bNot && nPan) bNot.addEventListener("click", function () { nPan.classList.toggle("hidden"); if (gPan) gPan.classList.add("hidden"); });
    document.querySelectorAll(".w-qgift").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var nm = btn.getAttribute("data-name"), ic = btn.getAttribute("data-icon") || "🎁", rm = btn.getAttribute("data-room") || "couch";
        worldInteract("drop_gift", { name: nm, icon: ic, room: rm, note: "Dropped for Gracie" }, "Dropped " + ic + " " + nm + "!");
        if (gPan) gPan.classList.add("hidden");
      });
    });
    var gSend = $("#wGiftSend");
    if (gSend) gSend.addEventListener("click", function () {
      var ni = $("#wGiftName"), nti = $("#wGiftNote");
      var nm = (ni && ni.value || "").trim(), nt = (nti && nti.value || "").trim();
      if (!nm) return toast("Enter a gift name first");
      worldInteract("drop_gift", { name: nm, note: nt || "Gifted by Isaac", icon: "🎁" }, "Dropped 🎁 " + nm + "!");
      if (ni) ni.value = ""; if (nti) nti.value = ""; if (gPan) gPan.classList.add("hidden");
    });
    var nSend = $("#wNoteSend");
    if (nSend) nSend.addEventListener("click", function () {
      var ni = $("#wNoteText"), nt = (ni && ni.value || "").trim();
      if (!nt) return toast("Write a note first");
      worldInteract("leave_note", { note: nt }, "Pinned sticky note 📝");
      if (ni) ni.value = ""; if (nPan) nPan.classList.add("hidden");
    });
    var ib = $("#worldItemsBox");
    if (ib) ib.addEventListener("click", function (ev) {
      var btn = ev.target && ev.target.closest ? ev.target.closest(".w-rm-item") : null;
      if (!btn) return;
      worldInteract("remove_item", { id: Number(btn.getAttribute("data-id")) }, "Tidied up item");
    });
    var bCat = $("#wBtnCatalog"), bCrf = $("#wBtnCraft"), cPan = $("#worldCatalogPanel"), fPan = $("#worldCraftPanel");
    if (bCat && cPan) bCat.addEventListener("click", function () { cPan.classList.toggle("hidden"); if (gPan) gPan.classList.add("hidden"); if (nPan) nPan.classList.add("hidden"); if (fPan) fPan.classList.add("hidden"); });
    if (bCrf && fPan) bCrf.addEventListener("click", function () { fPan.classList.toggle("hidden"); if (gPan) gPan.classList.add("hidden"); if (nPan) nPan.classList.add("hidden"); if (cPan) cPan.classList.add("hidden"); });
    if (cPan) cPan.addEventListener("click", function (ev) {
      var btn = ev.target && ev.target.closest ? ev.target.closest(".w-buy-btn") : null;
      if (!btn || btn.disabled) return;
      worldInteract("buy_item", { item_key: btn.getAttribute("data-key") }, "Purchased for Gracie's loft! ✨");
    });
    if (fPan) fPan.addEventListener("click", function (ev) {
      var btn = ev.target && ev.target.closest ? ev.target.closest(".w-craft-btn") : null;
      if (!btn) return;
      worldInteract("craft_item", { recipe_key: btn.getAttribute("data-key") }, "Crafted at Workbench! 🔧 (+15 Sparks)");
      fPan.classList.add("hidden");
    });
    var crSend = $("#wCraftSend");
    if (crSend) crSend.addEventListener("click", function () {
      var ci = $("#wCraftName"), nm = (ci && ci.value || "").trim();
      if (!nm) return toast("Name what you want to build");
      worldInteract("craft_item", { name: nm, icon: "🔧" }, "Built " + nm + "! (+15 Sparks)");
      if (ci) ci.value = ""; if (fPan) fPan.classList.add("hidden");
    });
    var bTv = $("#wBtnTv"), bTr = $("#wBtnTrack"), bBk = $("#wBtnBook"), bAu = $("#wBtnAudio");
    if (bTv) bTv.addEventListener("click", function () { worldInteract("use_device", { device: "tv" }, "Changed CRT TV channel 📺"); });
    if (bTr) bTr.addEventListener("click", function () { worldInteract("use_device", { device: "music" }, "Next track spinning 💿"); });
    if (bBk) bBk.addEventListener("click", function () { worldInteract("use_device", { device: "book" }, "Read a few pages 📖 (+6 Sparks)"); });
    var _wAudioCtx = null, _wAudioTimer = 0;
    function stopLoFi() {
      if (_wAudioTimer) { clearInterval(_wAudioTimer); _wAudioTimer = 0; }
      if (_wAudioCtx) { try { _wAudioCtx.close(); } catch (e) {} _wAudioCtx = null; }
      if (bAu) bAu.textContent = "🔇 Audio";
    }
    if (bAu) bAu.addEventListener("click", function () {
      if (_wAudioTimer) { stopLoFi(); toast("Lo-fi synth muted"); return; }
      try {
        var AC = window.AudioContext || window.webkitAudioContext;
        _wAudioCtx = new AC();
        var chords = [[220, 261.63, 329.63, 392], [174.61, 220, 261.63, 329.63], [196, 246.94, 293.66, 392], [164.81, 196, 246.94, 329.63]];
        var step = 0;
        var playChord = function () {
          if (!_wAudioCtx || document.hidden || !_wActive) return;
          var now = _wAudioCtx.currentTime, notes = chords[step++ % chords.length];
          notes.forEach(function (freq) {
            var osc = _wAudioCtx.createOscillator(), g = _wAudioCtx.createGain();
            osc.type = "triangle"; osc.frequency.value = freq;
            g.gain.setValueAtTime(0.001, now);
            g.gain.exponentialRampToValueAtTime(0.025, now + 0.35);
            g.gain.exponentialRampToValueAtTime(0.0008, now + 2.6);
            osc.connect(g); g.connect(_wAudioCtx.destination);
            osc.start(now); osc.stop(now + 2.7);
          });
        };
        playChord();
        _wAudioTimer = setInterval(playChord, 2800);
        bAu.textContent = "🔊 Lo-Fi ON";
        toast("Lo-fi loft synth playing 🎶");
      } catch (e) { toast("Audio unavailable on this browser"); }
    });
  }

  function startWorldSim() {
    _wActive = true;
    bindWorldEvents();
    fetchWorld();
    if (!_wRaf) _wRaf = requestAnimationFrame(drawWorldFrame);
    if (!_wPoll) _wPoll = setInterval(fetchWorld, 4000);
  }

  function stopWorldSim() {
    _wActive = false;
    if (_wRaf) { cancelAnimationFrame(_wRaf); _wRaf = 0; }
    if (_wPoll) { clearInterval(_wPoll); _wPoll = 0; }
  }

  function loadSoulTab() {
    var wrap = $("#soulWrap");
    if (!wrap) return;
    api("/api/soul").then(function (d) {
      var st = d.state || {};
      var cats = d.traits_by_category || {};
      var catKeys = Object.keys(cats).sort();
      var kindLabels = { journal_self: "About Herself", journal_isaac: "About Isaac", journal_life: "Journal", dream: "3 AM Dream", explore: "Web Rabbit-Hole", chat: "Reflection" };
      var out = [];
      out.push(
        '<div class="card" style="margin-bottom:14px;border-color:rgba(139,92,246,.32)">' +
          '<div class="row"><strong>Gracie&#39;s Personal Space</strong><span class="mind-pill">READ-ONLY</span></div>' +
          '<div class="muted" style="font-size:12.5px;margin-top:6px">Her own self-built identity, private journal entries, and thoughts—only Gracie writes here.</div>' +
          (st.active_goal ? '<div style="font-size:13px;margin-top:8px"><strong>Current Focus:</strong> ' + esc(st.active_goal) + '</div>' : '') +
          '<div class="muted" style="font-size:12px;margin-top:6px">Soul Traits: <strong>' + esc(d.traits_count || 0) + '</strong> · Journal Entries: <strong>' + esc((d.journal || []).length) + '</strong> · State: <strong>' + esc(st.mind_state || "IDLE") + '</strong></div>' +
        '</div>'
      );
      out.push('<div class="sec-h" style="margin:14px 0 8px;font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted)">Her Soul Matrix</div>');
      if (!catKeys.length) {
        out.push('<div class="card muted" style="font-size:13px;margin-bottom:14px">Gracie hasn&#39;t written her first Soul traits yet.</div>');
      } else {
        catKeys.forEach(function (ck) {
          var items = cats[ck] || [];
          out.push(
            '<div class="card" style="margin-bottom:10px">' +
              '<div class="row" style="margin-bottom:6px"><strong style="text-transform:capitalize;color:#c4b5fd">' + esc(ck.replace(/_/g, " ")) + '</strong><span class="muted" style="font-size:11.5px">' + items.length + '</span></div>' +
              items.map(function (it) {
                return '<div style="font-size:13.5px;line-height:1.45;padding:6px 0;border-top:1px solid rgba(255,255,255,.06)">' + esc(it.trait) + '</div>';
              }).join("") +
            '</div>'
          );
        });
      }
      out.push('<div class="sec-h" style="margin:18px 0 8px;font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted)">Her Personal Journal</div>');
      var jList = d.journal || [];
      if (!jList.length) {
        out.push('<div class="card muted" style="font-size:13px;margin-bottom:14px">No journal entries yet—her 3 AM Dream, web rabbit-holes, and personal thoughts will appear here automatically.</div>');
      } else {
        jList.forEach(function (je) {
          var lbl = kindLabels[je.kind] || je.kind || "Journal";
          out.push(
            '<div class="card" style="margin-bottom:10px">' +
              '<div class="row"><span class="mind-pill" style="margin-left:0">' + esc(lbl) + '</span><span class="muted" style="font-size:11.5px">' + esc((je.created_at || "").slice(0, 16)) + '</span></div>' +
              (je.title ? '<div style="font-size:14px;font-weight:600;margin-top:8px;color:#f3e8ff">' + esc(je.title) + '</div>' : '') +
              '<div style="font-size:13.5px;line-height:1.5;margin-top:6px;white-space:pre-wrap">' + esc(je.body) + '</div>' +
              (je.mood ? '<div class="muted" style="font-size:11.5px;margin-top:6px">Mood: ' + esc(je.mood) + '</div>' : '') +
            '</div>'
          );
        });
      }
      var loops = d.open_loops || [], bq = d.builder_queue || [];
      if (loops.length || bq.length) {
        out.push('<div class="sec-h" style="margin:18px 0 8px;font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted)">On Her Mind</div>');
        out.push(
          '<div class="card" style="margin-bottom:14px">' +
            (loops.length ? '<div style="font-size:12.5px;margin-bottom:8px"><strong>Open Loops:</strong> ' + loops.map(function (l) { return esc(l.topic); }).join(" · ") + '</div>' : '') +
            (bq.length ? '<div style="font-size:12.5px"><strong>Builder Wishes:</strong> ' + bq.map(function (b) { return esc(b.title) + ' (' + esc(b.status) + ')'; }).join(" · ") + '</div>' : '') +
          '</div>'
        );
      }
      wrap.innerHTML = out.join("");
    }).catch(function () {
      wrap.innerHTML = '<div class="card muted" style="font-size:13px">Could not load Gracie&#39;s journal right now.</div>';
    });
  }

  setTimeout(loadMindCard, 1200);
  setInterval(loadHealth, 30000);
})();
