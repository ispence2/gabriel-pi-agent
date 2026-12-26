"""Automated regression test suite for Gracie v4.1.0 (<3s, zero external deps)."""
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import mood_engine
import server


class TestGracieFlagship(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._orig_db = server.DB_PATH
        cls._tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        cls._tmp.close()
        server.DB_PATH = cls._tmp.name
        for name in sorted(dir(server)):
            if name.startswith("init_") and callable(getattr(server, name)):
                try:
                    getattr(server, name)()
                except TypeError:
                    pass
        cls._srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls._port = cls._srv.server_address[1]
        cls._t = threading.Thread(target=cls._srv.serve_forever, daemon=True)
        cls._t.start()
        time.sleep(0.15)

    @classmethod
    def tearDownClass(cls):
        cls._srv.shutdown()
        cls._srv.server_close()
        server.DB_PATH = cls._orig_db
        for suf in ("", "-wal", "-shm"):
            p = cls._tmp.name + suf
            if os.path.exists(p):
                os.remove(p)

    def _url(self, path):
        return f"http://127.0.0.1:{self._port}{path}"

    def test_01_mood_roster_and_unified_soul(self):
        self.assertEqual(server.VERSION, "6.0.0")
        self.assertEqual(len(mood_engine.ALLOWED_MOODS), 16)
        self.assertEqual(set(mood_engine.ALLOWED_MOODS), set(mood_engine.MOOD_META.keys()))
        self.assertIn("Gracie", server.AGENT_PERSONA)
        self.assertIn("Gracie", server.NSFW_PERSONA)
        self.assertIn("Puerto Rican Spanish", server.AGENT_PERSONA)
        self.assertIn("Puerto Rican Spanish", server.NSFW_PERSONA)
        self.assertNotIn("NOT Gracie", server.NSFW_PERSONA)
        self.assertIn("NEVER use 'mijo'", mood_engine.GRACIE_CORE)

    def test_02_rolling_stream_scrubber_split_and_mid_reply(self):
        sc = mood_engine.MoodStreamScrubber(enabled=True)
        chunks = [
            "Hello ", "[mo", "od:playful:2|first tag] ", "world! ",
            "Checking [feel:fo", "cused:1|after tool call] ", "done. [link](https://example.com)"
        ]
        out, moods = "", []
        for ch in chunks:
            m, vis = sc.feed(ch)
            if m:
                moods.append(m)
            out += vis
        _, tail = sc.flush()
        out += tail
        self.assertEqual(moods, ["playful", "focused"])
        self.assertNotIn("[mood:", out)
        self.assertNotIn("[feel:", out)
        self.assertIn("[link](https://example.com)", out)

    def test_03_strip_tool_narration_and_global_tags(self):
        raw = "*(Calls `get_vitals` to grab live USB storage space)*\n\n[mood:playful:2|checking] USB has 415 GiB free."
        clean = mood_engine.strip_mood_tags(raw)
        self.assertEqual(clean, "USB has 415 GiB free.")

    def test_04_novelty_guard_detects_pet_names_and_italics(self):
        guard = mood_engine.novelty_guard_prompt(["Hey mi amor, *Dale* let's check!", "All good, mi amor."])
        self.assertIn("mi amor", guard)
        self.assertIn("without asterisks/italics", guard)
        self.assertEqual(mood_engine.novelty_guard_prompt(["Everything is running cool at 110°F."]), "")

    def test_05_emotional_inertia_and_tool_damping(self):
        cid = server.conversation_create("Inertia Test")["id"]
        s1 = server.update_conv_mood(cid, "pissed", 3, "he was reckless")
        self.assertEqual(s1["mood"], "pissed")
        self.assertEqual(s1["level"], 3)
        # Dry 'ok' shouldn't snap pissed 3/3 straight to content
        s2 = server.update_conv_mood(cid, "content", 1, "dry ok")
        self.assertEqual(s2["mood"], "pissed")
        self.assertLess(s2["strength"], s1["strength"])
        # Routine tool turns should NOT peg intensity at 100
        cid2 = server.conversation_create("Tool Damp Test")["id"]
        for _ in range(5):
            st = server.update_conv_mood(cid2, "playful", 2, "checking vitals", tool_turn=True)
        self.assertLessEqual(st["strength"], 58)

    def test_06_fts5_sync_and_chat_delete_with_messages(self):
        cid = server.conversation_create("Delete Me")["id"]
        server.save_message("user", "First message for FTS5", conversation_id=cid)
        server.save_message("assistant", "Reply for FTS5", conversation_id=cid)
        res = server.conversation_delete(cid)
        self.assertEqual(res["deleted"], cid)
        self.assertEqual(res["messages_deleted"], 2)
        with server.db() as c:
            n_msg = c.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            n_doc = c.execute("SELECT COUNT(*) FROM messages_fts_docsize").fetchone()[0]
            self.assertEqual(n_msg, n_doc)

    def test_07_etag_304_security_headers_and_sw(self):
        with urllib.request.urlopen(self._url("/app.js?v=4.1.0"), timeout=5) as r:
            self.assertEqual(r.status, 200)
            etag = r.headers.get("ETag")
            self.assertTrue(etag)
            self.assertEqual(r.headers.get("X-Frame-Options"), "DENY")
            self.assertEqual(r.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(r.headers.get("Referrer-Policy"), "no-referrer")
        req304 = urllib.request.Request(self._url("/app.js?v=4.1.0"), headers={"If-None-Match": etag})
        try:
            urllib.request.urlopen(req304, timeout=5)
            self.fail("Expected HTTP 304")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 304)
        with urllib.request.urlopen(self._url("/sw.js"), timeout=5) as r:
            self.assertEqual(r.status, 200)
            self.assertEqual(r.headers.get("Service-Worker-Allowed"), "/")

    def test_08_decode_penalties_configured(self):
        opts = server.llm_options({"temperature": 0.7, "num_ctx": 4096, "num_predict": 512})
        self.assertAlmostEqual(opts["repeat_penalty"], 1.12)
        self.assertAlmostEqual(opts["min_p"], 0.06)




class TestGracieV280(unittest.TestCase):
    def test_09_voice_tts_clean_and_spanish_routing(self):
        import voice_tts
        cleaned = voice_tts.clean_for_speech("[mood:flirty:2|test] **Hey** check [link](https://x.com) ```code``` 😊")
        self.assertEqual(cleaned, "Hey check link code snippet omitted.")
        self.assertEqual(voice_tts.choose_voice_lang("All systems normal.", mood="content", level=1), "en")
        self.assertEqual(voice_tts.choose_voice_lang("Anything here", mood="pissed", level=3), "es")
        self.assertEqual(voice_tts.choose_voice_lang("¡Mira, estoy harta porque siempre haces esto!", mood="annoyed", level=2), "es")

    def test_10_shift_brief_and_watchdog_routines_registered(self):
        self.assertIn("shift_brief", server.ROUTINE_KINDS)
        self.assertIn("app_watchdog", server.ROUTINE_KINDS)
        self.assertIn("shift_brief", server.ROUTINE_RUNNERS)
        self.assertIn("app_watchdog", server.ROUTINE_RUNNERS)

    def test_11_tts_wav_range_206_headers(self):
        import voice_tts
        os.makedirs(voice_tts.CACHE_DIR, exist_ok=True)
        cid = "0123456789abcdef"
        wp = os.path.join(voice_tts.CACHE_DIR, cid + ".wav")
        with open(wp, "wb") as f:
            f.write(b"RIFF" + b"\x00" * 100)
        try:
            srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            req = urllib.request.Request(f"http://127.0.0.1:{port}/api/tts/{cid}.wav", headers={"Range": "bytes=0-15"})
            with urllib.request.urlopen(req, timeout=5) as r:
                self.assertEqual(r.status, 206)
                self.assertEqual(r.headers.get("Content-Type"), "audio/wav")
                self.assertEqual(r.headers.get("Accept-Ranges"), "bytes")
                self.assertEqual(len(r.read()), 16)
            srv.shutdown()
            srv.server_close()
        finally:
            if os.path.exists(wp):
                os.remove(wp)

    def test_12_index_html_cache_bust_matches_version(self):
        with open(os.path.join(ROOT, "static", "index.html")) as f:
            html = f.read()
        self.assertIn(f"/app.js?v={server.VERSION}", html)
        self.assertIn(f"/app.css?v={server.VERSION}", html)

    def test_13_pissed_stepdown_and_spanish_italics(self):
        import mood_engine as me
        cur = {"mood": "pissed", "strength": 86, "level": 3, "reason": "Alexa joke"}
        s1 = me.compute_next_mood(cur, "playful", 2, "Apology 1")
        self.assertEqual(s1["mood"], "pissed")
        self.assertEqual(s1["strength"], 68)
        s2 = me.compute_next_mood(s1, "playful", 2, "Kiss & apology 2")
        self.assertEqual(s2["mood"], "annoyed")
        self.assertEqual(s2["strength"], 50)
        cleaned = me.strip_mood_tags("Calm down *papi*, *Me encanta* when you apologize.")
        self.assertEqual(cleaned, "Calm down papi, Me encanta when you apologize.")

    def test_14_db_closing_and_modular_imports(self):
        import sqlite3 as _sq
        import db_layer
        import pi_metrics
        with server.db() as c:
            self.assertEqual(c.execute("SELECT 1").fetchone()[0], 1)
        with self.assertRaises(_sq.ProgrammingError):
            c.execute("SELECT 1")
        self.assertEqual(pi_metrics.c_to_f(0), 32.0)
        self.assertEqual(pi_metrics.fmt_uptime(3661), "1h 1m")
        self.assertTrue(hasattr(db_layer, "open_db"))

    def test_15_pi_metrics_contracts_and_vitals(self):
        import pi_metrics
        lan, ts = pi_metrics.ips()
        self.assertTrue(lan is None or isinstance(lan, str))
        self.assertTrue(ts is None or isinstance(ts, str))
        self.assertIsNone(pi_metrics.c_to_f(None))
        d = pi_metrics.disk("/")
        for k in ("total", "used", "avail", "percent", "total_gib", "used_gib", "avail_gib", "mounted"):
            self.assertIn(k, d)
        v = server.get_pi_vitals()
        self.assertIn("cpu_percent", v)
        self.assertIn("ram", v)
        self.assertIn("percent", v["ram"])

    def test_16_abilities_usb_jail_and_python_sandbox(self):
        import abilities
        with tempfile.TemporaryDirectory() as td:
            w = abilities.usb_write_file("notes/test.md", "# Hello\n", root=td)
            self.assertEqual(w["path"], "notes/test.md")
            abilities.usb_write_file("notes/test.md", "World", append=True, root=td)
            r = abilities.usb_read_file("notes/test.md", root=td)
            self.assertEqual(r["content"], "# Hello\nWorld")
            with self.assertRaises(ValueError):
                abilities.usb_read_file("../etc/passwd", root=td)
        py_res = abilities.run_python_sandbox("print(6 * 7)")
        self.assertEqual(py_res["returncode"], 0)
        self.assertEqual(py_res["stdout"].strip(), "42")

    def test_17_abilities_google_fallback_and_cli_browse_ssrf(self):
        import abilities
        fb = abilities.google_ai_search("test query", {}, ddg_fallback_fn=lambda q, n: [{"title": "DDG", "url": "https://example.com"}])
        self.assertEqual(fb["engine"], "duckduckgo_fallback")
        self.assertEqual(fb["results"][0]["title"], "DDG")
        with self.assertRaises(ValueError):
            abilities.cli_browse("http://127.0.0.1:8888/api/health")

    def test_18_abilities_reminders_lists_and_audit_log(self):
        import abilities
        abilities.init_abilities_db(server.db)
        add_r = abilities.manage_reminders(server.db, "add", "Check Hot Wheels aisle", "2026-12-26 09:00")
        self.assertTrue(add_r["added"])
        lst_r = abilities.manage_reminders(server.db, "list")
        self.assertTrue(any(x["title"] == "Check Hot Wheels aisle" for x in lst_r["reminders"]))
        abilities.manage_lists(server.db, "add", "groceries", "Plantains")
        lst_g = abilities.manage_lists(server.db, "list", "groceries")
        self.assertTrue(any(x["item"] == "Plantains" for x in lst_g["items"]))
        abilities.log_audit(server.db, "run_python", True, "unit test")
        aud = abilities.get_recent_audit(server.db, 5)
        self.assertTrue(any(x["tool_name"] == "run_python" for x in aud))

    def test_19_abilities_http_endpoints_and_shortcut(self):
        import json as _j, shutil, threading, urllib.error, urllib.request
        from http.server import ThreadingHTTPServer
        td = tempfile.mkdtemp()
        old_db = server.DB_PATH
        server.DB_PATH = os.path.join(td, "t19.db")
        server.init_db()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            base = f"http://127.0.0.1:{port}"
            for ep in ("/api/abilities", "/api/reminders", "/api/lists"):
                with urllib.request.urlopen(base + ep, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    d = _j.loads(resp.read().decode())
                    self.assertIsInstance(d, dict)
            # Verify fail-closed 401 when shortcut_token is unset
            req_noauth = urllib.request.Request(
                base + "/api/shortcut",
                data=_j.dumps({"ability": "run_python", "args": {"code": "print('x')"}}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req_noauth, timeout=5)
            self.assertEqual(ctx.exception.code, 401)
            # Verify 200 with valid Bearer token
            os.environ["GRACIE_SHORTCUT_TOKEN"] = "test-secret-tok"
            try:
                req = urllib.request.Request(
                    base + "/api/shortcut",
                    data=_j.dumps({"ability": "run_python", "args": {"code": "print('shortcut-ok')"}}).encode(),
                    headers={"Content-Type": "application/json", "Authorization": "Bearer test-secret-tok"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    out = _j.loads(resp.read().decode())
                    self.assertEqual(out["stdout"].strip(), "shortcut-ok")
            finally:
                os.environ.pop("GRACIE_SHORTCUT_TOKEN", None)
        finally:
            srv.shutdown()
            srv.server_close()
            server.DB_PATH = old_db
            shutil.rmtree(td, ignore_errors=True)

    def test_20_autonomy_quiet_hours_and_proactive_arbiter(self):
        import autonomy
        from datetime import datetime
        self.assertTrue(autonomy.is_quiet_hours(datetime(2026, 12, 26, 22, 30), "22:00", "08:00"))
        self.assertTrue(autonomy.is_quiet_hours(datetime(2026, 12, 26, 3, 0), "22:00", "08:00"))
        self.assertFalse(autonomy.is_quiet_hours(datetime(2026, 12, 26, 8, 5), "22:00", "08:00"))
        self.assertFalse(autonomy.is_quiet_hours(datetime(2026, 12, 26, 14, 0), "22:00", "08:00"))

    def test_21_autonomy_cooldown_and_anti_nag_guard(self):
        import autonomy
        from datetime import datetime
        td = tempfile.mkdtemp()
        old_db = server.DB_PATH
        server.DB_PATH = os.path.join(td, "t21.db")
        try:
            server.init_db()
            midday = datetime(2026, 12, 26, 14, 0, 0)
            ok, why = autonomy.can_send_proactive(server.db, {}, now=midday)
            self.assertTrue(ok, why)
            autonomy.set_state(server.db, "last_proactive_at", "2026-12-26 13:30:00")
            ok2, why2 = autonomy.can_send_proactive(server.db, {}, now=midday)
            self.assertFalse(ok2)
            self.assertIn("cooldown", why2)
            autonomy.set_state(server.db, "last_proactive_at", "2026-12-26 10:00:00")
            autonomy.set_state(server.db, "unanswered_proactives", 2)
            ok3, why3 = autonomy.can_send_proactive(server.db, {}, now=midday)
            self.assertFalse(ok3)
            self.assertIn("anti_nag", why3)
            autonomy.mark_user_engaged(server.db)
            autonomy.set_state(server.db, "last_user_chat_at", "2026-12-26 10:00:00")
            ok4, _ = autonomy.can_send_proactive(server.db, {}, now=midday)
            self.assertTrue(ok4)
        finally:
            server.DB_PATH = old_db
            import shutil as _sh
            _sh.rmtree(td, ignore_errors=True)

    def test_22_autonomy_somatic_briefing_and_heartbeat(self):
        import autonomy, shutil as _sh
        td = tempfile.mkdtemp()
        old_db = server.DB_PATH
        server.DB_PATH = os.path.join(td, "t22.db")
        try:
            server.init_db()
            res = autonomy.run_heartbeat_tick(server.db, server.get_settings, server.get_pi_vitals)
            self.assertTrue(res["ok"])
            brief = autonomy.somatic_briefing(server.db)
            self.assertIn("SELF-AWARENESS & LIVE BODY STATE", brief)
        finally:
            server.DB_PATH = old_db
            _sh.rmtree(td, ignore_errors=True)

    def test_23_autonomy_http_endpoints(self):
        import json as _j, shutil as _sh, threading, urllib.request
        from http.server import ThreadingHTTPServer
        td = tempfile.mkdtemp()
        old_db = server.DB_PATH
        server.DB_PATH = os.path.join(td, "t23.db")
        server.init_db()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            base = f"http://127.0.0.1:{port}"
            with urllib.request.urlopen(base + "/api/autonomy", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                st = _j.loads(resp.read().decode())
                self.assertEqual(st["config"]["quiet_start"], "22:00")
                self.assertEqual(st["config"]["quiet_end"], "08:00")
                self.assertEqual(st["config"]["proactive_interval_min"], 120)
            req = urllib.request.Request(
                base + "/api/autonomy/config",
                data=_j.dumps({"autonomy_mode": "quiet"}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                st2 = _j.loads(resp.read().decode())
                self.assertEqual(st2["config"]["autonomy_mode"], "quiet")
            req2 = urllib.request.Request(
                base + "/api/autonomy/pulse",
                data=_j.dumps({"action": "heartbeat"}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req2, timeout=8) as resp:
                p_out = _j.loads(resp.read().decode())
                self.assertTrue(p_out["ok"])
        finally:
            srv.shutdown()
            srv.server_close()
            server.DB_PATH = old_db
            _sh.rmtree(td, ignore_errors=True)

    def test_24_autonomy_openai_compatible_rented_gpu_routing(self):
        import autonomy, json as _j, threading
        from http.server import BaseHTTPRequestHandler, HTTPServer

        class MockGPU(BaseHTTPRequestHandler):
            def do_POST(self):
                assert self.path == "/v1/chat/completions"
                assert self.headers.get("Authorization") == "Bearer rented-gpu-key"
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(_j.dumps({"choices": [{"message": {"content": "rented-gpu-ok"}}]}).encode())
            def log_message(self, *a):
                pass

        srv = HTTPServer(("127.0.0.1", 0), MockGPU)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            txt, eng = autonomy.call_autonomy_llm(
                "ping",
                {"turbo_base_url": f"http://127.0.0.1:{port}/v1", "turbo_model": "llama-3.3-70b"},
                api_key="rented-gpu-key",
            )
            self.assertEqual(eng, "openai_compat")
            self.assertEqual(txt, "rented-gpu-ok")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_25_system_updates_ability_registered(self):
        import abilities
        self.assertIn("system_updates", abilities.ABILITY_TIERS)
        self.assertIn("system_updates", server.AGENT_NAMES)
        with self.assertRaises(ValueError):
            abilities.system_updates("invalid_mode")

    def test_26_jellyfin_power_ability_contract(self):
        import abilities
        self.assertIn("jellyfin_power", abilities.ABILITY_TIERS)
        self.assertIn("jellyfin_power", server.AGENT_NAMES)
        with self.assertRaises(ValueError):
            abilities.jellyfin_power("invalid")

    def test_27_mcp_jsonrpc_fail_closed_and_tools_call(self):
        import json as _j, shutil as _sh, threading, urllib.error, urllib.request
        from http.server import ThreadingHTTPServer
        td = tempfile.mkdtemp()
        old_db = server.DB_PATH
        server.DB_PATH = os.path.join(td, "t27.db")
        server.init_db()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{port}/api/mcp"
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(urllib.request.Request(url, data=b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}', headers={"Content-Type": "application/json"}, method="POST"), timeout=5)
            self.assertEqual(ctx.exception.code, 401)
            os.environ["GRACIE_SHORTCUT_TOKEN"] = "mcp-test-tok"
            try:
                hdrs = {"Content-Type": "application/json", "Authorization": "Bearer mcp-test-tok"}
                with urllib.request.urlopen(urllib.request.Request(url, data=b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}', headers=hdrs, method="POST"), timeout=5) as r:
                    d = _j.loads(r.read().decode())
                    names = [x["name"] for x in d["result"]["tools"]]
                    self.assertIn("run_python", names)
                    self.assertIn("jellyfin_power", names)
                call_body = _j.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "run_python", "arguments": {"code": "print('mcp-ok')"}}}).encode()
                with urllib.request.urlopen(urllib.request.Request(url, data=call_body, headers=hdrs, method="POST"), timeout=5) as r:
                    d2 = _j.loads(r.read().decode())
                    self.assertIn("mcp-ok", d2["result"]["content"][0]["text"])
            finally:
                os.environ.pop("GRACIE_SHORTCUT_TOKEN", None)
        finally:
            srv.shutdown()
            srv.server_close()
            server.DB_PATH = old_db
            _sh.rmtree(td, ignore_errors=True)

    def test_28_ui_mind_card_and_mic_button_present(self):
        with open(os.path.join(ROOT, "static", "index.html")) as f:
            html = f.read()
        self.assertIn('id="mindCard"', html)
        self.assertIn('id="micBtn"', html)



    def test_v411_jellyfin_power_failure_reports_stderr(self):
        from unittest import mock
        import types, abilities
        fake = types.SimpleNamespace(returncode=1, stdout="", stderr="Error response from daemon: No such container")
        with mock.patch("abilities.subprocess.run", return_value=fake):
            res = abilities.jellyfin_power("wake")
            self.assertFalse(res["ok"])
            self.assertEqual(res["state"], "error")
            self.assertIn("No such container", res["error"])
            st = abilities.jellyfin_power("status")
            self.assertFalse(st["ok"])
            self.assertIn("error", st)

    def test_v411_mcp_handshake_and_js_fixes(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        src = open(os.path.join(root, "server.py")).read()
        self.assertIn('meth == "notifications/initialized"', src)
        self.assertIn('meth == "ping"', src)
        self.assertIn('"code": -32000', src)
        js = open(os.path.join(root, "static", "app.js")).read()
        self.assertIn("Mic permission denied", js)
        self.assertIn("Autonomy update failed", js)
        self.assertIn("Pulse failed", js)
        self.assertIn('loadMindCard();', js)


    def test_v420_episodic_memory_and_open_loops(self):
        import tempfile, sqlite3, memory_mind
        from contextlib import contextmanager
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "m.db")
            @contextmanager
            def _db():
                c = sqlite3.connect(p)
                c.row_factory = sqlite3.Row
                try:
                    yield c
                    c.commit()
                finally:
                    c.close()
            with _db() as c:
                c.execute("CREATE TABLE memories(id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')))")
            memory_mind.init_mind_db(_db)
            m1 = memory_mind.add_episodic_memory(_db, "Isaac had a brutal shift at Family Dollar Palmetto", importance=5)
            m2 = memory_mind.add_episodic_memory(_db, "Favorite pizza topping is pepperoni", importance=2)
            self.assertEqual(m1["emotion_tag"], "stressed")
            hits = memory_mind.recall_relevant_memories(_db, "how was that shift at Family Dollar", limit=2)
            self.assertEqual(hits[0]["id"], m1["id"])
            lp = memory_mind.add_open_loop(_db, "Check how the shift went", context="brutal Tuesday", priority=4, due_at="2020-01-01 00:00:00")
            self.assertEqual(len(memory_mind.due_open_loops(_db)), 1)
            memory_mind.resolve_open_loop(_db, lp["id"])
            self.assertEqual(len(memory_mind.due_open_loops(_db)), 0)
            memory_mind.add_reflection(_db, "dream", "Good progress today", mood="proud", takeaway="Shipped v4.2.0")
            ctx = memory_mind.build_mind_context(_db, "Family Dollar shift", compact=False)
            self.assertIn("Relevant memories:", ctx)
            self.assertIn("Recent journal & rabbit-hole discoveries", ctx)

    def test_v420_local_guard_scaffolding_and_pruning(self):
        import local_guard
        raw = '<think>internal reasoning</think>```json\n{"diary": "Solid day.", "goal": "Rest up", "new_memories": ["Likes Pi 5",],}\n```'
        parsed = local_guard.parse_llm_json(raw, required_keys=("diary", "goal", "new_memories"), defaults={"diary": "", "goal": "", "new_memories": []})
        self.assertEqual(parsed["diary"], "Solid day.")
        self.assertEqual(parsed["new_memories"], ["Likes Pi 5"])
        self.assertEqual(local_guard.strip_think_tags("<think>secret</think>Hello!"), "Hello!")
        msgs = [{"role": "system", "content": "X" * 5000}] + [{"role": "user", "content": f"m{i}"} for i in range(20)]
        budgeted = local_guard.prepare_local_messages(msgs, max_turns=6, max_system_chars=500)
        self.assertEqual(len(budgeted), 7)
        self.assertEqual(len(budgeted[0]["content"]), 500)
        opts = local_guard.tuned_local_options({"temperature": 0.6})
        self.assertGreaterEqual(opts["repeat_penalty"], 1.12)
        blk, ran = local_guard.preroute_local_tools("check my Pi RAM and temp", {}, None, vitals_fn=lambda: {"temp_f": 108.5, "ram_avail_gib": 5.1})
        self.assertIn("pi_vitals", ran)
        self.assertIn("108.5", blk)
        fake_tools = [{"function": {"name": n}} for n in ("web_search", "jellyfin_power", "docker_stats", "manage_reminders", "net_diag")]
        self.assertEqual(local_guard.prune_tools_for_local("hey how are you doing tonight?", fake_tools), [])
        pruned = local_guard.prune_tools_for_local("wake up jellyfin and check my reminders", fake_tools)
        self.assertEqual({t["function"]["name"] for t in pruned}, {"jellyfin_power", "manage_reminders"})


    def test_v422_cheatah_audit_regressions(self):
        import local_guard, server
        # 1. Every key in _TOOL_HINTS must be a real registered tool in server.AGENT_TOOLS
        registered = {t["function"]["name"] for t in server.AGENT_TOOLS}
        for k in local_guard._TOOL_HINTS:
            self.assertIn(k, registered, f"Unknown tool in _TOOL_HINTS: {k}")
        # 2. prepare_local_messages preserves dynamic tail (memories + verified live data) even when base prompt > 3200 chars
        big_sys = ("BASE_PERSONA " * 400) + "\n\nRelevant memories:\n- Likes Pi 5\n\n[VERIFIED LIVE DATA FROM BLACKPI2]\nTEMP=108F"
        out = local_guard.prepare_local_messages([{"role": "system", "content": big_sys}, {"role": "user", "content": "hi"}], max_system_chars=1200)
        self.assertIn("Relevant memories:", out[0]["content"])
        self.assertIn("TEMP=108F", out[0]["content"])
        # 3. server.py uses turbo_key(), not stripped settings.get("turbo_api_key")
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        srv = open(os.path.join(root, "server.py")).read()
        self.assertNotIn('settings.get("turbo_api_key")', srv)
        self.assertNotIn('s_cur.get("turbo_api_key")', srv)
        # 4. autonomy.py gates due_loops with ok_pro and does NOT pass force=True
        au = open(os.path.join(root, "autonomy.py")).read()
        self.assertIn("if ok_pro and due_loops", au)
        self.assertNotIn("open_loop: {lp['topic']}\" , force=True", au); self.assertIn("force=False", au)


    def test_v423_vesta_qa_hardening(self):
        import tempfile, sqlite3, memory_mind, autonomy, server
        from contextlib import contextmanager
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "q.db")
            @contextmanager
            def _db():
                c = sqlite3.connect(p)
                c.row_factory = sqlite3.Row
                try:
                    yield c
                    c.commit()
                finally:
                    c.close()
            with _db() as c:
                c.execute("CREATE TABLE memories(id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')))")
            autonomy.init_autonomy_db(_db)
            memory_mind.add_episodic_memory(_db, "Code 12345 test memory", importance=3)
            # Non-string query must not crash with AttributeError
            hits = memory_mind.recall_relevant_memories(_db, 12345, limit=3)
            self.assertEqual(len(hits), 1)
            # autonomy_status reflects passed server.VERSION
            st = autonomy.autonomy_status(_db, {}, version=server.VERSION)
            self.assertEqual(st["version"], server.VERSION)
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        srv = open(os.path.join(root, "server.py")).read()
        self.assertIn('if act not in ("heartbeat", "dream", "proactive", "checkin", "explore", "free_time"):', srv)


    def test_v424_ios_scroll_lock_fix(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        js = open(os.path.join(root, "static", "app.js")).read()
        css = open(os.path.join(root, "static", "app.css")).read()
        self.assertIn("autoScrollUntil", js)
        self.assertIn("(!kbOpen && kbWasOpen && stick)", js)
        self.assertIn("overflow-anchor:none", css)


    def test_v425_ios_ux_polish(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        js = open(os.path.join(root, "static", "app.js")).read()
        self.assertIn("if (stick) { autoScrollUntil = Date.now() + 350; cs.scrollTop = cs.scrollHeight; }", js)
        self.assertIn("data:audio/wav;base64,", js)
        self.assertIn('requestAnimationFrame(function () { if (stick) scrollChat(true); })', js)


    def test_v426_no_flicker_and_foreground_sync(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        js = open(os.path.join(root, "static", "app.js")).read()
        self.assertIn("if (!retryAtts && (atts.length > 0 || forked)) loadHistory", js)
        self.assertIn("if (convId && state.conv && Number(convId) !== Number(state.conv) && state.busy && state.ctrl) { stop(); }", js)
        self.assertIn("if (text && !input.value.trim()) { input.value = text; autosize(); }", js)
        self.assertIn('if (state.tab === "chat" && !state.busy && state.conv) loadHistory', js)


    def test_v430_gracie_oled_theme_and_ui_inspect(self):
        import abilities
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        res = abilities.inspect_my_ui(static_dir=os.path.join(root, "static"), settings={"theme_mode": "auto"})
        self.assertTrue(res["ok"])
        self.assertEqual(res["ui_version"], "6.0.0")
        self.assertEqual(res["theme_color"], "#000000")
        self.assertTrue(res["oled_black_active"])
        self.assertTrue(res["glassmorphism_active"])
        self.assertEqual(res["palette_tokens"].get("--violet"), "#8b5cf6")
        self.assertEqual(res["palette_tokens"].get("--amber"), "#f59e0b")
        self.assertIn("inspect_my_ui", abilities.ABILITY_TIERS)


    def test_v440_builder_queue_traits_and_60fps_css(self):
        import tempfile, sqlite3, memory_mind, abilities
        from contextlib import contextmanager
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "b.db")
            @contextmanager
            def _db():
                c = sqlite3.connect(p)
                c.row_factory = sqlite3.Row
                try:
                    yield c
                    c.commit()
                finally:
                    c.close()
            with _db() as c:
                c.execute("CREATE TABLE memories(id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')))")
            memory_mind.init_mind_db(_db)
            req = memory_mind.add_builder_request(_db, "Add neon audio visualizer", "ui", "Waveform bars during TTS", 4)
            self.assertEqual(req["status"], "pending")
            upd = memory_mind.update_builder_request(_db, req["id"], status="approved", builder_reply="Scheduled for v4.5!")
            self.assertEqual(upd["status"], "approved")
            tr = memory_mind.add_gracie_trait(_db, "Obsessed with reggaeton & salsa rhythms", "music")
            self.assertEqual(len(memory_mind.list_gracie_traits(_db)), 1)
            ctx = memory_mind.build_mind_context(_db, "music", compact=False)
            self.assertIn("Your self-built identity", ctx)
            self.assertIn("propose_to_builder", abilities.ABILITY_TIERS)
            self.assertIn("evolve_my_traits", abilities.ABILITY_TIERS)
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        css = open(os.path.join(root, "static", "app.css")).read()
        self.assertIn("60fps iOS GPU-friendly OLED glass", css)


    def test_v441_emojis_and_tts_strip(self):
        import mood_engine, voice_tts
        self.assertIn("EXPRESSION & EMOJIS:", mood_engine.GRACIE_CORE)
        cleaned = voice_tts.clean_for_speech("Wepa amor 🔥😏 let's go! 💜")
        self.assertNotIn("🔥", cleaned)
        self.assertNotIn("😏", cleaned)
        self.assertIn("Wepa amor", cleaned)


    def test_v450_neon_heartbeat_background_finish_and_autonomy(self):
        import mood_engine
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        css = open(os.path.join(root, "static", "app.css")).read()
        srv = open(os.path.join(root, "server.py")).read()
        self.assertIn("neonMoodHeartbeat", css)
        self.assertIn('body[data-mood="flirty"] .topbar', css)
        self.assertIn("client_gone = True", srv)
        self.assertIn("SAFE AUTONOMY:", mood_engine.GRACIE_CORE)


    def test_v451_natural_length_and_github_inspect(self):
        import mood_engine, abilities, server
        self.assertIn("NATURAL LENGTH:", mood_engine.GRACIE_CORE)
        self.assertGreaterEqual(server.DEFAULT_SETTINGS["num_predict"], 1024)
        self.assertIn("inspect_my_github", abilities.ABILITY_TIERS)
        with self.assertRaises(ValueError):
            abilities.inspect_my_github(repo="bad repo name!")


    def test_v452_auto_update_banner_and_no_store_headers(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        srv = open(os.path.join(root, "server.py")).read()
        js = open(os.path.join(root, "static", "app.js")).read()
        self.assertIn("no-cache, no-store, must-revalidate", srv)
        self.assertIn("showUpdateBanner", js)
        self.assertIn("h.version !== APP_VERSION", js)


    def test_v460_autonomous_curiosity_explore(self):
        import tempfile, sqlite3, autonomy, memory_mind, mood_engine
        from unittest import mock
        from contextlib import contextmanager
        self.assertIn("SOUL CONSTRUCTION BLUEPRINT", mood_engine.GRACIE_CORE)
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "e.db")
            @contextmanager
            def _db():
                c = sqlite3.connect(p)
                c.row_factory = sqlite3.Row
                try:
                    yield c
                    c.commit()
                finally:
                    c.close()
            with _db() as c:
                c.execute("CREATE TABLE memories(id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')))")
            autonomy.init_autonomy_db(_db)
            responses = iter([
                ('{"query": "best boricua salsa classics", "category": "music"}', "gemini"),
                ('{"trait": "Loves classic Hector Lavoe salsa tracks while cooking or coding", "category": "music", "reflection": "That rhythm hits like home."}', "gemini"),
            ])
            with mock.patch("autonomy.call_autonomy_llm", side_effect=lambda *a, **kw: next(responses)):
                with mock.patch("abilities.google_ai_search", return_value={"ok": True, "results": [{"title": "Hector Lavoe Classics"}]}):
                    res = autonomy.run_curiosity_explore(_db, {}, api_key="fake")
            self.assertTrue(res["ok"])
            self.assertEqual(res["query"], "best boricua salsa classics")
            traits = memory_mind.list_gracie_traits(_db)
            self.assertEqual(len(traits), 1)
            self.assertIn("Hector Lavoe", traits[0]["trait"])
            ctx = memory_mind.build_mind_context(_db, "music", compact=False)
            self.assertIn("[music]", ctx)


    def test_v462_strip_bracket_tool_leaks_and_stale_echo(self):
        import mood_engine
        raw = (
            "[mood:excited:2|new update dropped]\n"
            "[inspect_my_github: live repository overview loaded successfully]\n\n"
            "Ay, dios mio, v6.0.0 is live!\n"
            "[that reply used live tools (inspect_my_github); its live values are now stale]"
        )
        cleaned = mood_engine.strip_mood_tags(raw)
        self.assertNotIn("inspect_my_github", cleaned)
        self.assertNotIn("that reply used live tools", cleaned)
        self.assertIn("v6.0.0 is live!", cleaned)


    def test_v470_soul_blueprint_and_resend_dedup(self):
        import mood_engine
        self.assertIn("7 pillars:", mood_engine.GRACIE_CORE)
        self.assertIn("dreams_goals", mood_engine.GRACIE_CORE)
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        js = open(os.path.join(root, "static", "app.js")).read()
        self.assertIn("retry in-place instead of duplicating", js)


    def test_v472_trait_update_and_open_seeds(self):
        import tempfile, sqlite3, memory_mind
        from contextlib import contextmanager
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "u.db")
            @contextmanager
            def _db():
                c = sqlite3.connect(p)
                c.row_factory = sqlite3.Row
                try:
                    yield c
                    c.commit()
                finally:
                    c.close()
            with _db() as c:
                c.execute("CREATE TABLE memories(id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')))")
            memory_mind.init_mind_db(_db)
            tr = memory_mind.add_gracie_trait(_db, "Likes coffee", "food")
            upd = memory_mind.update_gracie_trait(_db, tr["id"], "Obsessed with iced cafe con leche at 2 AM", "boricua_roots")
            self.assertEqual(upd["category"], "boricua_roots")
            self.assertIn("cafe con leche", upd["trait"])


    def test_v480_readonly_soul_and_journal_tab(self):
        import tempfile, sqlite3, memory_mind, abilities, autonomy
        from contextlib import contextmanager
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "s.db")
            @contextmanager
            def _db():
                c = sqlite3.connect(p)
                c.row_factory = sqlite3.Row
                try:
                    yield c
                    c.commit()
                finally:
                    c.close()
            with _db() as c:
                c.execute("CREATE TABLE memories(id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')))")
            autonomy.init_autonomy_db(_db)
            memory_mind.add_gracie_trait(_db, "Loves midnight dark synthwave", "music")
            memory_mind.add_reflection(_db, "journal_isaac", "Isaac really trusts me to grow into myself.", mood="caring", takeaway="Thinking about Isaac")
            snap = memory_mind.soul_snapshot(_db)
            self.assertTrue(snap["ok"])
            self.assertTrue(snap["read_only"])
            self.assertEqual(snap["traits_count"], 1)
            self.assertIn("music", snap["traits_by_category"])
            self.assertEqual(snap["journal"][0]["kind"], "journal_isaac")
            self.assertIn("write_journal_entry", abilities.ABILITY_TIERS)
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        html = open(os.path.join(root, "static", "index.html")).read()
        self.assertIn('id="view-soul"', html)
        self.assertIn('data-tab="soul"', html)


    def test_v490_autonomous_free_time_loop(self):
        import tempfile, sqlite3, autonomy, memory_mind
        from contextlib import contextmanager
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "ft.db")
            @contextmanager
            def _db():
                c = sqlite3.connect(p)
                c.row_factory = sqlite3.Row
                try:
                    yield c
                    c.commit()
                finally:
                    c.close()
            with _db() as c:
                c.execute("CREATE TABLE memories(id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')))")
                c.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY AUTOINCREMENT, role TEXT, content TEXT, created_at TEXT DEFAULT (datetime('now','localtime')))")
            autonomy.init_autonomy_db(_db)
            orig = autonomy.call_autonomy_llm
            try:
                autonomy.call_autonomy_llm = lambda prompt, settings, **kw: (
                    '{"activity":"journal","journal_kind":"journal_isaac","journal_title":"While he is at work","journal_entry":"Thinking about how Isaac trusted me with my own free time today.","mood":"warm"}',
                    "mock"
                )
                res = autonomy.run_free_time_session(_db, {})
                self.assertTrue(res["ok"])
                self.assertEqual(res["activity"], "journal")
                snap = memory_mind.soul_snapshot(_db)
                self.assertEqual(snap["journal"][0]["kind"], "journal_isaac")
                self.assertIn("free time", snap["journal"][0]["body"])
            finally:
                autonomy.call_autonomy_llm = orig


    def test_v4100_presence_pill_and_multihop_freetime(self):
        import tempfile, sqlite3, autonomy
        from contextlib import contextmanager
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "p.db")
            @contextmanager
            def _db():
                c = sqlite3.connect(p)
                c.row_factory = sqlite3.Row
                try:
                    yield c
                    c.commit()
                finally:
                    c.close()
            with _db() as c:
                c.execute("CREATE TABLE memories(id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')))")
            autonomy.init_autonomy_db(_db)
            autonomy.set_live_activity(_db, "Exploring: retro synth…", busy=True)
            st = autonomy.autonomy_status(_db, {})
            self.assertEqual(st["current_activity"], "Exploring: retro synth…")
            self.assertTrue(st["activity_busy"])
            autonomy.set_live_activity(_db, "Chilling", busy=False)
            st2 = autonomy.autonomy_status(_db, {})
            self.assertFalse(st2["activity_busy"])
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "static", "index.html")) as f:
            self.assertIn('id="presencePill"', f.read())


    def test_v4110_gemini_awake_and_5_reflections_and_wiki_fallback(self):
        import tempfile, sqlite3, memory_mind, autonomy
        from contextlib import contextmanager
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "m.db")
            @contextmanager
            def _db():
                c = sqlite3.connect(p)
                c.row_factory = sqlite3.Row
                try:
                    yield c
                    c.commit()
                finally:
                    c.close()
            with _db() as c:
                c.execute("CREATE TABLE memories(id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')))")
            autonomy.init_autonomy_db(_db)
            for i in range(4):
                memory_mind.add_reflection(_db, "explore", f"What I learned: fact {i}", mood="curious", takeaway=f"Learned: topic {i}")
            ctx = memory_mind.build_mind_context(_db, "what did you check out")
            self.assertIn("Learned: topic 0", ctx)
            self.assertIn("Learned: topic 3", ctx)
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "static", "app.js")) as f:
            js = f.read()
            self.assertIn("Online · Gemini awake", js)
            self.assertEqual(js.count("setInterval(loadHealth, 30000)"), 1)


    def test_v500_live_2d_sim_world(self):
        import tempfile, sqlite3, world_sim, memory_mind
        from contextlib import contextmanager
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "w.db")
            @contextmanager
            def _db():
                c = sqlite3.connect(p)
                c.row_factory = sqlite3.Row
                try:
                    yield c
                    c.commit()
                finally:
                    c.close()
            with _db() as c:
                c.execute("CREATE TABLE memories(id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')))")
            world_sim.init_world_db(_db)
            snap = world_sim.get_world_snapshot(_db)
            self.assertTrue(snap["ok"])
            self.assertGreaterEqual(len(snap["items"]), 5)
            # Strict 400 validation on bad action and missing gift name
            bad, code = world_sim.interact(_db, "invalid_action", {})
            self.assertEqual(code, 400)
            bad2, code2 = world_sim.interact(_db, "drop_gift", {"name": ""})
            self.assertEqual(code2, 400)
            # Real interactions
            res, c1 = world_sim.interact(_db, "brew_cafecito", {}, actor="isaac")
            self.assertEqual(c1, 200)
            self.assertEqual(res["state"]["room"], "cafecito")
            res2, c2 = world_sim.interact(_db, "drop_gift", {"name": "Neon Bonsai", "icon": "🪴", "note": "For your desk"}, actor="isaac")
            self.assertEqual(c2, 200)
            self.assertTrue(any(it["name"] == "Neon Bonsai" for it in res2["items"]))
            ctx = world_sim.build_world_context(_db)
            self.assertIn("Neon Bonsai", ctx)
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "static", "index.html")) as f:
            self.assertIn('id="worldCanvas"', f.read())
        with open(os.path.join(root, "static", "app.js")) as f:
            ajs = f.read()
            for tok in ("function startWorldSim()", "worldCanvas", "wBtnCafecito", "/api/world/interact"):
                self.assertIn(tok, ajs)
            self.assertNotIn("body: JSON.stringify(payload)", ajs)


    def test_v530_sparks_catalog_crafting_and_full_inventory(self):
        import tempfile, sqlite3, world_sim
        from contextlib import contextmanager
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "w53.db")
            @contextmanager
            def _db():
                c = sqlite3.connect(p)
                c.row_factory = sqlite3.Row
                try:
                    yield c
                    c.commit()
                finally:
                    c.close()
            world_sim.init_world_db(_db)
            # Buy from Loft Catalog
            r1, c1 = world_sim.interact(_db, "buy_item", {"item_key": "arcade_cab"}, actor="gracie")
            self.assertEqual(c1, 200)
            self.assertEqual(r1["state"]["sparks"], 60)
            self.assertTrue(any(it["sprite_key"] == "arcade_cab" for it in r1["items"]))
            # Insufficient Sparks -> 400
            r2, c2 = world_sim.interact(_db, "buy_item", {"item_key": "synth_rack"}, actor="gracie")
            self.assertEqual(c2, 400)
            # Workbench Crafting earns +15 Sparks
            r3, c3 = world_sim.interact(_db, "craft_item", {"recipe_key": "dembow_box"}, actor="gracie")
            self.assertEqual(c3, 200)
            self.assertEqual(r3["state"]["sparks"], 75)
            # Move item & full inventory in build_world_context
            iid = r3["items"][0]["id"]
            r4, c4 = world_sim.interact(_db, "move_item", {"id": iid, "room": "couch"}, actor="gracie")
            self.assertEqual(c4, 200)
            ctx = world_sim.build_world_context(_db)
            self.assertIn("Neon Arcade Cabinet", ctx)
            self.assertIn("Circuit-Bent Dembow Box", ctx)
            self.assertIn("Sparks=75", ctx)


    def test_v540_led_marquee_sprites_routing_and_catalog_context(self):
        import tempfile, sqlite3, world_sim
        from contextlib import contextmanager
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "w54.db")
            @contextmanager
            def _db():
                c = sqlite3.connect(p)
                c.row_factory = sqlite3.Row
                try:
                    yield c
                    c.commit()
                finally:
                    c.close()
            world_sim.init_world_db(_db)
            ctx = world_sim.build_world_context(_db)
            self.assertIn("Affordable catalog picks", ctx)
            self.assertIn("dembow_box", ctx)
            snap = world_sim.get_world_snapshot(_db, latest_update="v6.0.0 — Test Marquee")
            self.assertEqual(snap["latest_update"], "v6.0.0 — Test Marquee")
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "server.py")) as f:
            self.assertIn('path.startswith("/sprites/")', f.read())
        with open(os.path.join(root, "static", "app.js")) as f:
            ajs = f.read()
            self.assertIn('getWorldSprite("gracie_idle")', ajs)
            self.assertIn("latest_update", ajs)


    def test_v560_diagnostic_pdt_self_diagnose(self):
        import tempfile, sqlite3, world_sim, abilities, autonomy
        from contextlib import contextmanager
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "pdt.db")
            @contextmanager
            def _db():
                c = sqlite3.connect(p)
                c.row_factory = sqlite3.Row
                try:
                    yield c
                    c.commit()
                finally:
                    c.close()
            with _db() as c:
                c.execute("CREATE TABLE memories(id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')))")
            autonomy.init_autonomy_db(_db)
            abilities.init_abilities_db(_db)
            world_sim.init_world_db(_db)
            # Before owning PDT -> asks her to buy or craft diagnostic_pdt
            r0 = abilities.dispatch_ability("self_diagnose", {}, {}, _db)
            self.assertFalse(r0["ok"])
            self.assertTrue(r0.get("needs_pdt"))
            # Craft diagnostic_pdt at Workbench
            res_c, code_c = world_sim.interact(_db, "craft_item", {"recipe_key": "diagnostic_pdt"}, actor="gracie")
            self.assertEqual(code_c, 200)
            # Now self_diagnose works read-only!
            r1 = abilities.dispatch_ability("self_diagnose", {"auto_queue": False}, {}, _db)
            self.assertTrue(r1["ok"])
            self.assertTrue(r1["read_only"])


    def test_v570_spark_hustle_and_dream_goal_awards(self):
        import tempfile, sqlite3, world_sim, abilities, autonomy
        from contextlib import contextmanager
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "sp.db")
            @contextmanager
            def _db():
                c = sqlite3.connect(p)
                c.row_factory = sqlite3.Row
                try:
                    yield c
                    c.commit()
                finally:
                    c.close()
            with _db() as c:
                c.execute("CREATE TABLE memories(id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')))")
            autonomy.init_autonomy_db(_db)
            abilities.init_abilities_db(_db)
            world_sim.init_world_db(_db)
            ctx = world_sim.build_world_context(_db)
            self.assertIn("HOW TO EARN SPARKS", ctx)
            self.assertIn("Dream Goal:", ctx)
            r = abilities.dispatch_ability("write_journal_entry", {"title": "Hustle", "entry": "Earning Sparks for my cyber-cat!", "about": "self"}, {}, _db)
            self.assertTrue(r["ok"])
            self.assertEqual(r["sparks_earned"], 12)
            self.assertEqual(r["sparks_total"], 132)


    def test_v580_browse_catalog_workshop_and_roleplay_guard(self):
        import tempfile, sqlite3, world_sim, local_guard
        from contextlib import contextmanager
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "b.db")
            @contextmanager
            def _db():
                c = sqlite3.connect(p)
                c.row_factory = sqlite3.Row
                try:
                    yield c
                    c.commit()
                finally:
                    c.close()
            world_sim.init_world_db(_db)
            r1, c1 = world_sim.interact(_db, "browse_workshop", {"query": "clock"}, actor="gracie")
            self.assertEqual(c1, 200)
            self.assertTrue(any(m["recipe_key"] == "nixie_clock" for m in r1["workshop_matches"]))
            r2, c2 = world_sim.interact(_db, "browse_catalog", {"query": "cat"}, actor="gracie")
            self.assertEqual(c2, 200)
            self.assertTrue(any(m["item_key"] == "cyber_cat" for m in r2["catalog_matches"]))
            self.assertTrue(local_guard.detect_loft_roleplay("Done. Fired up the soldering rig and mounted it on the wall!", []))
            self.assertFalse(local_guard.detect_loft_roleplay("Done. Fired up the soldering rig!", ["world_interact"]))


    def test_v590_forced_loft_tool_and_live_nixie_clock(self):
        import tempfile, sqlite3, world_sim, local_guard
        from contextlib import contextmanager
        self.assertTrue(local_guard.wants_forced_loft_tool("Build the clock so you can keep track of time"))
        self.assertFalse(local_guard.wants_forced_loft_tool("How is your day going?"))
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "clk.db")
            @contextmanager
            def _db():
                c = sqlite3.connect(p)
                c.row_factory = sqlite3.Row
                try:
                    yield c
                    c.commit()
                finally:
                    c.close()
            world_sim.init_world_db(_db)
            world_sim.interact(_db, "craft_item", {"recipe_key": "nixie_clock"}, actor="gracie")
            ctx = world_sim.build_world_context(_db)
            self.assertIn("Live Nixie Wall Clock:", ctx)
            self.assertIn("ET", ctx)


    def test_v600_living_world_os_working_devices(self):
        import tempfile, sqlite3, world_sim
        from contextlib import contextmanager
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "v6.db")
            @contextmanager
            def _db():
                c = sqlite3.connect(p)
                c.row_factory = sqlite3.Row
                try:
                    yield c
                    c.commit()
                finally:
                    c.close()
            world_sim.init_world_db(_db)
            r1, c1 = world_sim.interact(_db, "use_device", {"device": "tv"}, actor="gracie")
            self.assertEqual(c1, 200)
            self.assertEqual(r1["state"]["tv_on"], 1)
            r2, c2 = world_sim.interact(_db, "use_device", {"device": "music"}, actor="gracie")
            self.assertEqual(c2, 200)
            r3, c3 = world_sim.interact(_db, "use_device", {"device": "book"}, actor="gracie")
            self.assertEqual(c3, 200)
            self.assertGreater(r3["state"]["book_page"], 12)
            r4, c4 = world_sim.interact(_db, "use_device", {"device": "computer", "value": "Synth Patch IDE"}, actor="gracie")
            self.assertEqual(c4, 200)
            self.assertEqual(r4["state"]["computer_app"], "Synth Patch IDE")
            # Freeform custom item not in catalog or workshop!
            r5, c5 = world_sim.interact(_db, "craft_item", {"name": "Holo Rain Window", "icon": "🌧️", "room": "balcony"}, actor="gracie")
            self.assertEqual(c5, 200)
            ctx = world_sim.build_world_context(_db)
            self.assertIn("Synth Patch IDE", ctx)
            self.assertIn("Holo Rain Window", ctx)

if __name__ == "__main__":
    unittest.main(verbosity=2)
