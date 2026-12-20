(function () {
  "use strict";
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  var BT = "\x60";
  var state = { tab: "chat", busy: false, ctrl: null, settings: null, meta: null, bodyTimer: null, memories: [], logsFor: null };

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
  function gb(n) { return (n / 1073741824).toFixed(1); }
  function pctClass(p) { return p >= 90 ? "bad" : p >= 75 ? "warn" : ""; }
  function svg(path) { return '<svg viewBox="0 0 24 24">' + path + "</svg>"; }
  var ICON_CHEV = svg('<path d="m9 6 6 6-6 6"/>');
  var ICON_BOLT = svg('<path d="M13 2 4 14h7l-1 8 9-12h-7z"/>');

  // ---------- keyboard-safe layout for iOS Safari
  var vv = window.visualViewport;
  function fit() {
    var h = vv ? vv.height : window.innerHeight;
    document.documentElement.style.setProperty("--app-h", h + "px");
    var app = $("#app");
    app.style.transform = vv && vv.offsetTop ? "translateY(" + vv.offsetTop + "px)" : "";
    var kb = vv ? (window.innerHeight - vv.height > 120) : false;
    document.body.classList.toggle("kb", kb && document.activeElement && /TEXTAREA|INPUT/.test(document.activeElement.tagName));
  }
  if (vv) { vv.addEventListener("resize", fit); vv.addEventListener("scroll", fit); }
  window.addEventListener("resize", fit);
  document.addEventListener("focusin", function () { setTimeout(fit, 50); });
  document.addEventListener("focusout", function () { setTimeout(fit, 80); });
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
        out.push('<div class="code"><div class="code-h"><span>' + esc(lang || "text") + '</span><button type="button" class="copy">Copy</button></div><pre><code>' + esc(buf.join("\n")) + "</code></pre></div>");
        continue;
      }
      if (/^\s*$/.test(l)) { flushPara(); flushList(); i++; continue; }
      if ((m = l.match(/^(#{1,3})\s+(.*)$/))) { flushPara(); flushList(); out.push("<h" + m[1].length + ">" + inline(m[2]) + "</h" + m[1].length + ">"); i++; continue; }
      if (/^\s*([-*_])\s*\1\s*\1\s*$/.test(l)) { flushPara(); flushList(); out.push("<hr>"); i++; continue; }
      if ((m = l.match(/^\s*>\s?(.*)$/))) { flushPara(); flushList(); out.push("<blockquote>" + inline(m[1]) + "</blockquote>"); i++; continue; }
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
    if (!b) return;
    var code = b.closest(".code").querySelector("code").textContent;
    var done = function () { b.textContent = "Copied"; setTimeout(function () { b.textContent = "Copy"; }, 1400); };
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(code).then(done, function () { fallbackCopy(code); done(); });
    else { fallbackCopy(code); done(); }
  });
  function fallbackCopy(t) { var ta = document.createElement("textarea"); ta.value = t; ta.style.position = "fixed"; ta.style.opacity = "0"; document.body.appendChild(ta); ta.select(); try { document.execCommand("copy"); } catch (e) {} ta.remove(); }

  // ---------- tabs
  var TITLES = { chat: "Gabriel", hub: "Hub", body: "Body", memory: "Memory", settings: "Settings" };
  function setTab(t) {
    state.tab = t;
    $$(".tab").forEach(function (b) { b.classList.toggle("active", b.dataset.tab === t); });
    $$(".view").forEach(function (v) { v.classList.toggle("active", v.id === "view-" + t); });
    $("#viewTitle").textContent = TITLES[t];
    $("#newChatBtn").classList.toggle("hidden", t !== "chat");
    $("#refreshBtn").classList.toggle("hidden", t !== "body" && t !== "hub");
    clearInterval(state.bodyTimer);
    if (t === "body") { loadBody(); state.bodyTimer = setInterval(function () { if (!document.hidden) loadBody(true); }, 15000); }
    if (t === "hub") { loadHub(); state.bodyTimer = setInterval(function () { if (!document.hidden && hub.sub !== "files") loadHub(true); }, 30000); }
    if (t === "memory") loadMemories();
    if (t === "settings") loadSettings();
    if (t === "chat") scrollChat(true);
  }
  $$(".tab").forEach(function (b) { b.addEventListener("click", function () { setTab(b.dataset.tab); }); });

  // ---------- status
  function loadHealth() {
    api("/api/health").then(function (h) {
      var loaded = (h.ollama.loaded || []).map(function (m) { return m.name; });
      var dot = $("#statusDot");
      dot.className = "dot " + (h.ok && loaded.length ? "ok live" : h.ok ? "warn" : "bad");
      $("#statusText").textContent = !h.ollama.reachable ? "Brain offline" : loaded.length ? "Online · " + loaded[0] + " ready" : "Online · brain asleep";
    }).catch(function () { $("#statusDot").className = "dot bad"; $("#statusText").textContent = "Can't reach the Pi"; });
  }

  // ---------- chat
  var msgs = $("#messages");
  function scrollChat(force) {
    var s = $("#chatScroll");
    if (force || s.scrollHeight - s.scrollTop - s.clientHeight < 160) s.scrollTop = s.scrollHeight;
  }
  function toolCard(t, running) {
    var d = document.createElement("details");
    d.className = "tool";
    var cls = running ? "run" : t.ok ? "" : "err";
    var args = t.args && Object.keys(t.args).length ? " " + esc(JSON.stringify(t.args)) : "";
    d.innerHTML = '<summary><span class="tstate ' + cls + '"></span><span class="tname">' + esc(t.name) + "</span>" +
      '<span class="muted small">' + (running ? "running…" : t.ok ? "live data" : (t.blocked ? "blocked" : "failed")) + "</span>" +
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
    if (m.role === "user") { b.textContent = m.content; }
    else {
      var tools = m.tools_used || [];
      var head = document.createElement("div");
      head.className = "tools";
      if (tools.length) {
        var pill = document.createElement("div");
        pill.className = "pill"; pill.innerHTML = ICON_BOLT + "Live from the Pi · " + tools.length + " tool" + (tools.length > 1 ? "s" : "");
        head.appendChild(pill);
        tools.forEach(function (t) { head.appendChild(toolCard(t)); });
      }
      b.appendChild(head);
      var body = document.createElement("div");
      body.className = "md"; body.innerHTML = md(m.content);
      b.appendChild(body);
      if (m.created_at) { var meta = document.createElement("div"); meta.className = "meta"; meta.textContent = fmtTime(m.created_at); b.appendChild(meta); }
    }
    msgs.appendChild(row);
    return row;
  }
  function fmtTime(s) {
    var d = new Date(String(s).replace(" ", "T"));
    if (isNaN(d)) return s;
    return d.toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  }
  function loadHistory() {
    return api("/api/history?limit=150").then(function (j) {
      msgs.innerHTML = "";
      j.messages.forEach(addMessage);
      $("#chatEmpty").classList.toggle("hidden", j.messages.length > 0);
      scrollChat(true);
    }).catch(function (e) { toast(e.message); });
  }
  var input = $("#input"), sendBtn = $("#sendBtn");
  function autosize() { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 132) + "px"; }
  input.addEventListener("input", autosize);
  input.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing && window.matchMedia("(hover: hover)").matches) { e.preventDefault(); send(); }
  });
  $("#composer").addEventListener("submit", function (e) { e.preventDefault(); if (state.busy) stop(); else send(); });
  $$(".chip").forEach(function (c) { c.addEventListener("click", function () { if (!state.busy) send(c.dataset.q); }); });
  function setBusy(b) {
    state.busy = b;
    sendBtn.classList.toggle("stop", b);
    sendBtn.innerHTML = b ? svg('<rect x="7" y="7" width="10" height="10" rx="2"/>') : svg('<path d="M12 19V5"/><path d="m5 12 7-7 7 7"/>');
    sendBtn.setAttribute("aria-label", b ? "Stop" : "Send");
  }
  function stop() { if (state.ctrl) state.ctrl.abort(); }
  function send(text) {
    text = (text || input.value).trim();
    if (!text || state.busy) return;
    input.value = ""; autosize();
    if (!text || text === input.value) {}
    $("#chatEmpty").classList.add("hidden");
    addMessage({ role: "user", content: text });
    var row = addMessage({ role: "assistant", content: "" });
    var bubble = row.querySelector(".bubble"), head = bubble.querySelector(".tools"), body = bubble.querySelector(".md");
    body.innerHTML = '<div class="typing"><i></i><i></i><i></i></div>';
    scrollChat(true);
    setBusy(true);
    var acc = "", pending = false, toolCount = 0, pill = null, running = {};
    function render() { pending = false; body.innerHTML = md(acc) || '<div class="typing"><i></i><i></i><i></i></div>'; scrollChat(); }
    function queue() { if (!pending) { pending = true; requestAnimationFrame(render); } }
    var ctrl = new AbortController(); state.ctrl = ctrl;
    fetch("/api/chat/stream", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message: text }), signal: ctrl.signal })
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
              if (ev.type === "tool_start") {
                if (!pill) { pill = document.createElement("div"); pill.className = "pill"; head.appendChild(pill); }
                toolCount++; pill.innerHTML = ICON_BOLT + "Checking the Pi…";
                var card = toolCard({ name: ev.name, args: ev.args }, true); running[ev.name] = card; head.appendChild(card);
              } else if (ev.type === "tool") {
                var c2 = toolCard(ev.result); var old = running[ev.result.name];
                if (old) head.replaceChild(c2, old); else head.appendChild(c2);
                pill.innerHTML = ICON_BOLT + "Live from the Pi · " + toolCount + " tool" + (toolCount > 1 ? "s" : "");
              } else if (ev.type === "delta") { acc += ev.text; queue(); }
              else if (ev.type === "done") {
                var meta = document.createElement("div"); meta.className = "meta";
                var st = ev.stats; meta.textContent = "Just now" + (st && st.tok_per_s ? " · " + st.tok_per_s + " tok/s" : "");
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
        else { acc += (acc ? "\n\n" : "") + "_Couldn't reach Gabriel: " + e.message + "_"; }
      })
      .then(function () { render(); setBusy(false); state.ctrl = null; loadHealth(); });
  }
  $("#newChatBtn").addEventListener("click", function () {
    if (state.busy) return;
    if (!msgs.children.length) return toast("Chat is already clear");
    if (!confirm("Start a new chat? This clears the saved conversation (memories stay).")) return;
    api("/api/history/clear", { method: "POST", body: {} }).then(function () { msgs.innerHTML = ""; $("#chatEmpty").classList.remove("hidden"); toast("New chat started"); });
  });

  // ---------- body
  function meter(label, used, total, pct, extra) {
    return '<div class="meter"><div class="meter-top"><b>' + label + "</b><span>" + used + " / " + total + " GiB · " + pct.toFixed(pct < 10 ? 1 : 0) + "%" + (extra || "") +
      '</span></div><div class="track"><div class="fill ' + pctClass(pct) + '" style="width:' + Math.max(1, Math.min(100, pct)) + '%"></div></div></div>';
  }
  function loadBody(silent) {
    var btn = $("#refreshBtn"); if (!silent) btn.style.opacity = ".4";
    return Promise.all([api("/api/vitals"), api("/api/containers"), api("/api/maidbot"), api("/api/ollama")]).then(function (r) {
      var v = r[0].vitals, sv = r[0].services, cs = r[1].containers, mb = r[2], ol = r[3];
      $("#vitalsTime").textContent = "Updated " + new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit", second: "2-digit" });
      var t = v.cpu_temp_c;
      $("#tiles").innerHTML =
        tile("CPU temp", t + "<small>°C</small>", t >= 75 ? "Hot — check cooling" : t >= 65 ? "Warm" : "Cool and healthy", t >= 75 ? "bad" : "") +
        tile("CPU", v.cpu_percent + "<small>%</small>", (v.cpu_freq_mhz || "?") + " MHz · " + v.cores + " cores") +
        tile("Load", v.load_avg[0].toFixed(2), v.load_avg[1].toFixed(2) + " · " + v.load_avg[2].toFixed(2) + " (5m · 15m)") +
        tile("Uptime", esc(v.uptime), "Throttled flag " + esc(v.throttled || "n/a"));
      var bars = meter("RAM", v.ram.used_gib, v.ram.total_gib, v.ram.percent, "") + meter("Swap (zram)", v.swap.used_gib, v.swap.total_gib, v.swap.percent);
      if (v.sd) bars += meter("SD card", v.sd.used_gib, v.sd.total_gib, v.sd.percent);
      if (v.usb) bars += meter("USB drive · /mnt/usbdata", v.usb.used_gib, v.usb.total_gib, v.usb.percent, v.usb.mounted ? "" : " · NOT MOUNTED");
      bars += '<div class="meter"><div class="meter-top"><b>Network</b><span>LAN ' + esc(v.lan_ip || "–") + " · TS " + esc(v.tailscale_ip || "–") + "</span></div></div>";
      $("#bars").innerHTML = bars;
      var loaded = ol.status.loaded || [];
      var bm = loaded[0];
      $("#brainCard").innerHTML =
        '<div class="row"><div class="row-main"><div class="row-l">' + esc(bm ? bm.name : (state.settings ? state.settings.model : "llama3.2:3b")) + '</div><div class="row-sub">' +
        (bm ? bm.size_gib + " GiB in RAM · ctx " + bm.context + " · " + (bm.forever ? "kept hot forever" : "unloads later") : ol.status.reachable ? "Not loaded — warm it to answer instantly" : "Ollama is not reachable") +
        '</div></div><span class="status"><span class="dot ' + (bm ? "ok live" : ol.status.reachable ? "warn" : "bad") + '"></span>' + (bm ? "Loaded" : "Idle") + "</span></div>" +
        '<div class="row"><div class="row-main"><div class="row-l">Ollama ' + esc(ol.version || "") + '</div><div class="row-sub">' + Object.keys(ol.env).filter(function (k) { return k !== "OLLAMA_HOST"; }).map(function (k) { return k.replace("OLLAMA_", "") + "=" + ol.env[k]; }).join(" · ") + "</div></div>" +
        (bm ? "" : '<button class="btn small" data-warm>Warm</button>') + "</div>";
      $("#servicesCard").innerHTML = sv.map(function (s) {
        var ok = s.state === "active";
        return '<div class="row"><span class="row-l">' + esc(s.name) + '</span><span class="status"><span class="dot ' + (ok ? "ok" : s.state === "activating" ? "warn" : "bad") + '"></span>' + esc(s.state) + "</span></div>";
      }).join("");
      var running = cs.filter(function (c) { return c.state === "running"; }).length;
      $("#containersCount").textContent = running + " of " + cs.length + " running";
      $("#containersCard").innerHTML = cs.map(function (c) {
        var ok = c.state === "running", unhealthy = /unhealthy/.test(c.status);
        return '<div class="row"><div class="row-main"><div class="row-l"><span class="dot ' + (ok && !unhealthy ? "ok" : ok ? "warn" : "bad") + '" style="display:inline-block;margin-right:8px;vertical-align:middle"></span>' + esc(c.name) +
          '</div><div class="row-sub">' + esc(c.status) + " · " + esc(c.image) + '</div></div><div class="mini-btns"><button class="btn small" data-logs="' + esc(c.name) + '">Logs</button><button class="btn small warn" data-restart="' + esc(c.name) + '">Restart</button></div></div>';
      }).join("");
      $("#maidCounts").textContent = (mb.active === "active" ? "Running" : mb.active) + " · Inbox " + mb.inbox_count + " · Taildrop " + mb.taildrop_count;
      $("#maidCard").innerHTML = '<div class="row"><div class="row-main"><div class="row-l">maid-bot.service</div><div class="row-sub">Since ' + esc(mb.since || "–") + '</div></div><span class="status"><span class="dot ' + (mb.active === "active" ? "ok" : "bad") + '"></span>' + esc(mb.sub || mb.active) + "</span></div>" +
        (mb.recent.length ? mb.recent.slice(0, 10).map(function (x) {
          return '<div class="row"><div class="row-main"><div class="row-l feed-file">' + esc(x.file) + '</div><div class="row-sub">' + esc(x.time.slice(5, 16)) + " → " + esc(x.dest.replace("/mnt/usbdata/", "").replace(/\/[^/]+$/, "/")) + " · " + esc(x.method) + "</div></div></div>";
        }).join("") : '<div class="row"><span class="muted">Nothing sorted yet.</span></div>');
    }).catch(function (e) { toast("Body refresh failed: " + e.message); })
      .then(function () { btn.style.opacity = ""; });
  }
  function tile(k, v, s, cls) { return '<div class="tile"><div class="k">' + k + '</div><div class="v ' + (cls || "") + '">' + v + '</div><div class="s">' + s + "</div></div>"; }
  $("#refreshBtn").addEventListener("click", function () { if (state.tab === "hub") loadHub(); else loadBody(); });
  $("#view-body").addEventListener("click", function (e) {
    var l = e.target.closest("[data-logs]"), r = e.target.closest("[data-restart]"), w = e.target.closest("[data-warm]");
    if (l) openLogs(l.dataset.logs);
    if (r) {
      var n = r.dataset.restart;
      if (!confirm("Restart " + n + "? It will be briefly unavailable.")) return;
      r.disabled = true; r.textContent = "Restarting…";
      api("/api/containers/" + encodeURIComponent(n) + "/restart", { method: "POST", body: {} })
        .then(function (j) { toast(n + " restarted in " + j.seconds + "s"); loadBody(true); })
        .catch(function (e2) { toast("Restart failed: " + e2.message); r.disabled = false; r.textContent = "Restart"; });
    }
    if (w) warm(w);
  });
  function openLogs(name) {
    state.logsFor = name;
    $("#sheetTitle").textContent = name; $("#sheetSub").textContent = "Last 30 log lines"; $("#sheetBody").textContent = "Loading…";
    $("#sheet").classList.remove("hidden"); $("#sheetBackdrop").classList.remove("hidden");
    api("/api/containers/" + encodeURIComponent(name) + "/logs?lines=30").then(function (j) {
      $("#sheetBody").textContent = j.lines.join("\n") || "(no log output)";
      var pre = $("#sheetBody"); pre.scrollTop = pre.scrollHeight;
    }).catch(function (e) { $("#sheetBody").textContent = "Couldn't load logs: " + e.message; });
  }
  function closeSheet() { $("#sheet").classList.add("hidden"); $("#sheetBackdrop").classList.add("hidden"); }
  $("#sheetClose").addEventListener("click", closeSheet);
  $("#sheetBackdrop").addEventListener("click", closeSheet);
  $("#sheetRefresh").addEventListener("click", function () { if (state.logsFor) openLogs(state.logsFor); });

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
        '</span><div class="mini-btns"><button class="btn small ghost" data-edit>Edit</button><button class="btn small ghost warn" data-del>Delete</button></div></div></div>';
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

  // ---------- settings
  function rangeFill(el) { var p = (el.value - el.min) / (el.max - el.min) * 100; el.style.setProperty("--p", p + "%"); }
  function saveSettings(patch, msg) {
    return api("/api/settings", { method: "POST", body: patch }).then(function (j) { state.settings = j.settings; renderSettings(); toast(msg || "Saved"); })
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
    $("#basePersona").textContent = meta.base_persona;
    if (document.activeElement !== $("#setPersona")) $("#setPersona").value = s.persona_addendum || "";
    $("#permList").innerHTML = Object.keys(meta.permissions).map(function (k) {
      return '<label class="row"><div class="row-main" style="white-space:normal"><div class="row-l">' + esc(k) + '</div><div class="row-sub" style="white-space:normal">' + esc(meta.permissions[k]) +
        '</div></div><span class="switch"><input type="checkbox" data-perm="' + k + '"' + (s["perm_" + k] ? " checked" : "") + "><span></span></span></label>";
    }).join("");
    $("#hubList").innerHTML = meta.hub.map(function (h) {
      return '<a class="row link" href="' + esc(h.url) + '" target="_blank" rel="noopener"><div class="row-main"><div class="row-l">' + esc(h.name) + '</div><div class="row-sub">' + esc(h.desc) + " · " + esc(h.url.replace("https://", "")) + "</div></div>" + ICON_CHEV.replace("<svg", '<svg class="chev-r"') + "</a>";
    }).join("");
  }
  $("#setModel").addEventListener("change", function (e) { saveSettings({ model: e.target.value }, "Model set to " + e.target.value); });
  $("#setTemp").addEventListener("input", function (e) { $("#tempVal").textContent = Number(e.target.value).toFixed(2); rangeFill(e.target); });
  $("#setTemp").addEventListener("change", function (e) { saveSettings({ temperature: +e.target.value }, "Temperature saved"); });
  $("#setPredict").addEventListener("input", function (e) { $("#predVal").textContent = e.target.value; rangeFill(e.target); });
  $("#setPredict").addEventListener("change", function (e) { saveSettings({ num_predict: +e.target.value }, "Max tokens saved"); });
  $("#setCtx").addEventListener("click", function (e) { var b = e.target.closest("button"); if (b) saveSettings({ num_ctx: +b.dataset.v }, "Context set to " + b.dataset.v + " — applies on next message"); });
  $("#personaSave").addEventListener("click", function () { saveSettings({ persona_addendum: $("#setPersona").value }, "Instructions saved"); });
  $("#personaReset").addEventListener("click", function () {
    if (!confirm("Reset Gabriel's custom instructions to default?")) return;
    $("#setPersona").value = ""; saveSettings({ persona_addendum: state.meta.defaults.persona_addendum }, "Persona reset to default");
  });
  $("#permList").addEventListener("change", function (e) {
    var k = e.target.dataset.perm; if (!k) return;
    var patch = {}; patch["perm_" + k] = e.target.checked;
    saveSettings(patch, k + (e.target.checked ? " enabled" : " disabled"));
  });
  function warm(btn) {
    var label = btn.textContent; btn.disabled = true; btn.textContent = "Warming…";
    api("/api/ollama/warm", { method: "POST", body: {} }).then(function (j) {
      toast(j.model + (j.load_s > 1 ? " loaded in " + j.load_s + "s" : " is already hot"));
      if (state.tab === "settings") loadSettings(); if (state.tab === "body") loadBody(true); loadHealth();
    }).catch(function (e) { toast("Warm failed: " + e.message); }).then(function () { btn.disabled = false; btn.textContent = label; });
  }
  $("#warmBtn").addEventListener("click", function (e) { warm(e.currentTarget); });
  $("#clearHistBtn").addEventListener("click", function () {
    if (!confirm("Clear all chat history? Memories and settings stay.")) return;
    api("/api/history/clear", { method: "POST", body: {} }).then(function (j) { msgs.innerHTML = ""; $("#chatEmpty").classList.remove("hidden"); toast("Cleared " + j.cleared + " messages"); });
  });


  // ---------- hub: apps / tailnet / files (v1.1)
  var hub = { sub: "apps", root: "usb-files", path: "" };
  var APP_ICONS = {
    immich: ["#f2b24c", '<path d="M4 7h3l2-2h6l2 2h3v12H4z"/><circle cx="12" cy="13" r="3.5"/>'],
    jellyfin: ["#a67cf5", '<path d="M12 3 3 19h18Z"/><path d="m12 10-3.5 6h7Z"/>'],
    filebrowser: ["#5aa9f5", '<path d="M3 6h6l2 2h10v11H3z"/>'],
    vaultwarden: ["#4c8dff", '<path d="M12 3 4 6v6c0 5 3.5 8 8 9 4.5-1 8-4 8-9V6Z"/><rect x="9" y="10" width="6" height="5" rx="1"/><path d="M10 10V8.5a2 2 0 0 1 4 0V10"/>'],
    syncthing: ["#3cc0b4", '<path d="M20 12a8 8 0 0 1-14 5.3"/><path d="M4 12A8 8 0 0 1 18 6.7"/><path d="M18 3v4h-4M6 21v-4h4"/>'],
    openwebui: ["#d8b46a", '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12Z"/><path d="M8.5 12h.01M12 12h.01M15.5 12h.01"/>'],
    homeassistant: ["#41bdf5", '<path d="M3 11 12 3l9 8"/><path d="M5 9.5V20h14V9.5"/><circle cx="12" cy="14" r="2"/>'],
    homepage: ["#a3adba", '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>'],
    uptimekuma: ["#5cdd8b", '<path d="M3 12h4l3-8 4 16 3-8h4"/>'],
    dockge: ["#2f9cf0", '<rect x="4" y="10" width="4" height="4"/><rect x="9" y="10" width="4" height="4"/><rect x="14" y="10" width="4" height="4"/><rect x="9" y="5" width="4" height="4"/><path d="M2 15c1 4 5 5 9 5 6 0 9-3 11-7"/>'],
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
  function setHubSub(sub) {
    hub.sub = sub;
    $$("#hubSeg button").forEach(function (b) { b.classList.toggle("on", b.dataset.sub === sub); });
    ["apps", "tailnet", "files"].forEach(function (k) { $("#hub-" + k).classList.toggle("hidden", k !== sub); });
    loadHub();
  }
  $("#hubSeg").addEventListener("click", function (e) { var b = e.target.closest("button"); if (b) setHubSub(b.dataset.sub); });
  function loadHub(silent) {
    if (hub.sub === "apps") return loadApps(silent);
    if (hub.sub === "tailnet") return loadTailnet(silent);
    return loadFiles(hub.root, hub.path);
  }
  function loadApps() {
    return api("/api/hub").then(function (j) {
      var html = '<div class="hub-summary"><span class="dot ' + (j.up === j.total ? "ok" : "warn") + '"></span>' + j.up + " of " + j.total + " apps up · checked in " + j.checked_ms + " ms</div>";
      j.groups.forEach(function (g) {
        html += '<div class="section-h"><span>' + esc(g.name) + '</span></div><div class="app-grid">' + g.apps.map(function (a) {
          var ic = APP_ICONS[a.id] || ["#d8b46a", '<circle cx="12" cy="12" r="8"/>'];
          return '<a class="app-card" href="' + esc(a.url) + '" target="_blank" rel="noopener"><span class="app-ic" style="--tint:' + ic[0] + '">' + svg(ic[1]) + '</span><div class="app-txt"><div class="app-name">' + esc(a.name) +
            '</div><div class="app-sub">' + esc(a.desc) + '</div></div><span class="dot app-dot ' + (a.up ? "ok" : "bad") + '" title="' + (a.up ? "Up" : "Down") + '"></span></a>';
        }).join("") + "</div>";
      });
      $("#hub-apps").innerHTML = html;
    }).catch(function (e) { $("#hub-apps").innerHTML = '<div class="foot-note">Couldn\'t check apps: ' + esc(e.message) + "</div>"; });
  }
  function loadTailnet() {
    return api("/api/tailscale").then(function (t) {
      var me = t.self;
      var html = '<div class="section-h"><span>This Pi</span><span class="muted small">' + esc(t.tailnet || "") + "</span></div>" +
        '<div class="card hero"><span class="hero-ic">' + svg('<rect x="5" y="5" width="14" height="14" rx="2"/><rect x="9" y="9" width="6" height="6"/><path d="M9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3"/>') + '</span><div class="row-main"><div class="hero-name">' + esc((state.meta && state.meta.device) || "This Pi") + '</div><div class="hero-sub">' + esc(me.dns) + "</div><div class=\"hero-sub\">" + esc(me.ip) + " · Tailscale " + esc((t.version || "").split("-")[0]) +
        '</div></div><span class="badge ' + (me.online ? "on" : "off") + '">' + (me.online ? "Online" : "Offline") + "</span></div>";
      html += '<div class="section-h"><span>Devices</span><span class="muted small">' + t.online + " of " + t.total + " online</span></div><div class=\"card list\">" +
        (t.peers.length ? t.peers.map(function (p) {
          var os = (p.os || "").toLowerCase();
          var sub = (p.os || "?") + " · " + (p.ip || "–") + (p.online ? (p.active ? (p.direct ? " · direct" : (p.relay ? " · relay " + p.relay : "")) : "") : (p.last_seen ? " · last seen " + ago(p.last_seen) : ""));
          return '<div class="row file"><span class="dev-ic">' + svg(OS_ICON[os] || OS_ICON.linux) + '</span><div class="row-main"><div class="row-l">' + esc(p.name) + '</div><div class="row-sub">' + esc(sub) + '</div></div><span class="badge ' + (p.online ? "on" : "off") + '">' + (p.online ? "Online" : "Offline") + "</span></div>";
        }).join("") : '<div class="row"><span class="muted">No other devices on your tailnet.</span></div>') + "</div>";
      html += '<div class="section-h"><span>Taildrop</span></div><div class="card list"><div class="row"><div class="row-main"><div class="row-l">' + t.taildrop.waiting + " file" + (t.taildrop.waiting === 1 ? "" : "s") + ' waiting</div><div class="row-sub">Share to this Pi with Tailscale from the iOS share sheet; Maid Bot sorts it.</div></div><span class="badge ' + (t.taildrop.waiting ? "off" : "on") + '">' + (t.taildrop.waiting ? "Queued" : "Clear") + "</span></div></div>";
      html += '<div class="section-h"><span>Stay connected</span></div><details class="card tip"><summary>Turn on VPN On Demand' + ICON_CHEV.replace("<svg", '<svg class="chev-r"') + "</summary><ol>" +
        "<li>Open the <b>Tailscale</b> app on your iPhone.</li><li>Open its <b>Settings</b> and tap <b>VPN On Demand</b>.</li><li>Turn it on so it connects on <b>Wi-Fi</b> and <b>Cellular</b>.</li></ol>" +
        "<p>iOS then reconnects Tailscale by itself, so Gabriel and every Hub app just open. The Tailscale app only needs to stay installed.</p></details>";
      $("#hub-tailnet").innerHTML = html;
    }).catch(function (e) { $("#hub-tailnet").innerHTML = '<div class="foot-note">Couldn\'t read Tailscale: ' + esc(e.message) + "</div>"; });
  }
  var ROOT_LABEL = { "usb-files": "USB Files", media: "Media", extra: "Extra" };
  function loadFiles(root, path) {
    hub.root = root; hub.path = path || "";
    $$("#fileRoots button").forEach(function (b) { b.classList.toggle("on", b.dataset.root === root); });
    return api("/api/files?root=" + encodeURIComponent(root) + "&path=" + encodeURIComponent(hub.path)).then(function (j) {
      hub.path = j.path;
      var crumbs = '<button data-path="">' + esc(ROOT_LABEL[root]) + "</button>", acc = [];
      j.crumbs.forEach(function (c) { acc.push(c); crumbs += '<span class="sep">/</span><button data-path="' + esc(acc.join("/")) + '">' + esc(c) + "</button>"; });
      $("#crumbs").innerHTML = crumbs;
      var rows = "";
      if (j.parent !== null) rows += '<button class="row file link" data-path="' + esc(j.parent) + '"><span class="f-ic">' + svg('<path d="m15 18-6-6 6-6"/>') + '</span><div class="row-main"><div class="row-l">Back</div></div></button>';
      rows += j.entries.map(function (e) {
        var rel = (j.path ? j.path + "/" : "") + e.name;
        if (e.is_dir) return '<button class="row file link" data-path="' + esc(rel) + '"><span class="f-ic dir">' + svg(FILE_ICON.dir) + '</span><div class="row-main"><div class="row-l">' + esc(e.name) + '</div><div class="row-sub">' + (e.items == null ? "" : e.items + " item" + (e.items === 1 ? "" : "s") + " · ") + esc(e.mtime) + "</div></div>" + ICON_CHEV.replace("<svg", '<svg class="chev-r"') + "</button>";
        var href = "/api/files/download?root=" + encodeURIComponent(root) + "&path=" + encodeURIComponent(rel);
        return '<a class="row file link" href="' + href + '" target="_blank" rel="noopener"><span class="f-ic">' + svg(FILE_ICON[kindOf(e.ext)]) + '</span><div class="row-main"><div class="row-l">' + esc(e.name) + '</div><div class="row-sub">' + hsize(e.size) + " · " + esc(e.mtime) + "</div></div></a>";
      }).join("");
      if (!j.entries.length) rows += '<div class="row"><span class="muted">This folder is empty.</span></div>';
      if (j.truncated) rows += '<div class="row"><span class="muted">Showing the first 500 items.</span></div>';
      $("#fileList").innerHTML = rows;
    }).catch(function (e) { $("#fileList").innerHTML = '<div class="row"><span class="muted">Couldn\'t open folder: ' + esc(e.message) + "</span></div>"; });
  }
  $("#fileRoots").addEventListener("click", function (e) { var b = e.target.closest("button"); if (b) loadFiles(b.dataset.root, ""); });
  $("#crumbs").addEventListener("click", function (e) { var b = e.target.closest("button"); if (b) loadFiles(hub.root, b.dataset.path); });
  $("#fileList").addEventListener("click", function (e) { var b = e.target.closest("button[data-path]"); if (b) { loadFiles(hub.root, b.dataset.path); $("#view-hub").scrollTop = 0; } });

  // ---------- boot
  loadHealth(); setInterval(function () { if (!document.hidden) loadHealth(); }, 30000);
  api("/api/settings").then(function (j) {
    state.meta = j; state.settings = j.settings;
    if (j.owner && j.owner !== "Owner") $("#greet").textContent = "Peace, " + j.owner + ".";
    if (j.extra_root) { ROOT_LABEL.extra = j.extra_root; var eb = $("#extraRootBtn"); eb.textContent = j.extra_root; eb.classList.remove("hidden"); }
  }).catch(function () {});
  loadHistory();
  document.addEventListener("visibilitychange", function () { if (!document.hidden) { loadHealth(); if (state.tab === "body") loadBody(true); if (state.tab === "hub" && hub.sub !== "files") loadHub(true); } });
})();
