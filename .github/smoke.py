"""CI 점검 — 설치된 패키지가 이 OS 에서 핵심 동작을 하는지 (모듈 불러오기 · 작업 브랜치 · 명령 분류 · 에이전트 찾기 · 앱 시작).

usage: python .github/smoke.py [--app]
"""
import importlib
import os
import pkgutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path


def quality() -> None:
    """Offline checks. Never start a paid model, use personal credentials or publish work."""
    import json
    from types import SimpleNamespace
    from unittest.mock import patch
    from beom_workbench import codexbridge
    from beom_workbench.core import agents, agenthome, designstudio, docs, inbox, runner, storage
    from beom_workbench.modules import run as tools

    sample = {"issues": {"tells": [{"kind": "nested_cards", "el": "#summary", "text": "result"}]}}
    fixes, tips = tools._design_findings(sample)
    assert not fixes and tips and not designstudio._blocking(designstudio._lint(sample))
    sample["issues"]["contrast"] = [{"ratio": 1.5, "need": 4.5, "el": "label", "text": "due"}]
    assert tools._design_findings(sample)[0]

    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve()
        settings = SimpleNamespace(home=root)
        run = {"id": "run_000000000001", "agent": "codex", "target_root": str(root), "policy": {"web": "refuse"}}
        design = root / ".beom" / "design"
        design.mkdir(parents=True)
        with patch.object(tools, "_run", return_value=run), patch.dict(os.environ, BEOM_WORKBENCH_ROLE="studio",
                                                                       BEOM_WORKBENCH_STUDIO_WRITE="1"):
            assert not tools.wb_studio_file("../escape.html", "bad")["ok"]
            assert tools.wb_studio_file("demo.html", "<p>test</p>")["ok"]
            assert tools.wb_studio_file("demo.html")["content"] == "<p>test</p>"
            with patch.dict(os.environ, BEOM_WORKBENCH_STUDIO_WRITE="0"):
                assert not tools.wb_studio_file("demo.html", "x")["ok"]
            with patch.object(docs, "_get") as fetch:
                assert not tools.wb_github_search("design")["ok"]
                fetch.assert_not_called()
                run["policy"]["web"] = "allow"
                fetch.return_value = ("", "", b'{"items":[{"html_url":"https://github.com/example/project"}]}')
                assert len(tools.wb_github_search("design")["items"]) == 1
                assert fetch.call_args.kwargs["public_only"]
                run["policy"]["web"] = "refuse"
        with patch.object(designstudio, "_make_studio", return_value={"ok": False}):
            assert not designstudio.run_studio(settings, run, "", [])["ok"]
            assert (design / "demo.html").is_file()
        from beom_workbench.core import designreview, machine, textclean
        from beom_workbench.core import review
        patch_header = "diff --git a/x b/x\n"
        large = patch_header + "@@ -1 +1 @@\n+" + ("x" * 140003) + "TAIL\n"
        pieces, cut = review.split_diff(large)
        assert not cut and max(map(len, pieces)) <= review.MAX_DIFF
        assert "".join(pieces).count("x" * 30000) >= 2 and "TAIL" in pieces[-1]
        with patch.object(inbox, "events", return_value=([{
            "kind": "design_refs", "urls": ["https://a.example", "https://b.example"],
            "shots": ["a.png", "b.png"],
        }], None)):
            with tempfile.TemporaryDirectory() as folder:
                base = Path(folder).resolve()
                for image in ("a.png", "b.png", "other.png"):
                    (base / image).touch()
                assert designstudio._capture_index(settings, run, base, []) == {
                    "a.png": {"https://a.example"}, "b.png": {"https://b.example"},
                }
        another = designstudio._reference_scope("catalog")
        current = designstudio._reference_scope("calendar")
        assert current != another
        with patch.object(designstudio, "_library_items", return_value=[
                {"product": "store", "scope": another, "file": "outside.png"}, {"file": "legacy.png"}]):
            assert not designstudio._rank_pool(settings, root, design, [], "test", scope=current)
        assert not designreview.parse_bench('{"looks":[],"bench":[{"label":"bench-1","usable":"false"}]}')[0]["usable"]
        assert not designstudio.run_studio(settings, run, "sample", [], budget=0)["ok"]

        evidence = {"pc": "desk.png", "mobile": "phone.png", "pc_parts": ["bottom.png"]}
        for file in ("desk.png", "phone.png", "bottom.png"):
            (root / file).write_bytes(b"previous")
        key = designstudio._visual_key(root, evidence)
        assert key and not designstudio._visual_key(root, dict(evidence, static_preview=True))
        for file in ("desk.png", "phone.png", "bottom.png"):
            (root / file).write_bytes(b"changed")
            assert designstudio._visual_key(root, evidence) != key
            (root / file).write_bytes(b"previous")
        assert designstudio._visual_key(root, evidence) == key

        for vendor, parent, safe in (("claude", "fable", "opus"), ("codex", "gpt-6.3-astra-wm", "gpt-5.6-luna")):
            main_request = {"agent": vendor, "model": parent, "effort": "high"}
            child_request = agents.helper_run(main_request)
            assert child_request["model"] == safe and child_request["effort"] == "medium"
            maker = agents.helper_run({**main_request, "effort": "max"}, craft=True)  # the designer drawing the screen: high, never above
            assert maker["model"] == safe and maker["effort"] == "high"
            assert main_request["model"] == parent
        with patch.dict(os.environ, BEOM_WORKBENCH_JUDGE_MODEL="fable"):
            assert designreview.judge_model() == "opus"
        with patch.object(machine.Path, "home", return_value=design):
            lock = design / ".gpu-job.lock"
            assert machine.gpu_reservation() is None
            lock.write_text("{", encoding="utf8")
            assert machine.gpu_reservation() == {"state": "unknown"}
            lock.write_text('{"owner":"render","pid":42}', encoding="utf8")
            assert machine.gpu_reservation()["pid"] == 42
            lock.write_text('{"pid":42,"owner":"' + 'x' * 120 + '"}', encoding="utf-8")
            assert machine.gpu_reservation()["owner"] == 'x' * 120
            lock.write_bytes(lock.read_bytes() + b' ' * 4097)
            assert machine.gpu_reservation() == {"state": "unknown"}
            assert lock.exists()
            lock.unlink()
        assert textclean.preview("title\nGenerated by OpenAI Codex", remove_footer=True)["text"].strip() == "title"
        high = {"standing": 1.0, "overall": 9.0, "scores": {"identity": 2.0}}
        assert not designreview.passed(high)
        axes = {k: 8 for k in designreview.RUBRICS["screen"]["axes"]}
        valid = {**high, "scores": axes, "overall": 8, "verdict": "출근 시간의 차이가 바로 보인다"}
        assert designstudio._evidence_gap({"pc": "x.png", "mobile": "y.png", "static_preview": True})
        assert designstudio._evidence_gap({"pc": "x.png", "mobile": "y.png", "partial_capture": "timeout"})
        assert not designstudio._evidence_gap({"pc": "x.png", "mobile": "y.png", "coverage": "css hint"})
        assert not designreview.decision({**valid, "evidence_gap": "partial"})["ready"]
        assert designreview.decision(valid)["ready"]
        assert not designreview.decision({**valid, "ready": False})["ready"]
        assert not designreview.decision({**valid, "scores": {}})["ready"]
        assert designreview.passed({**valid, "overall": 6.9})
        assert designreview.passed({**valid, "bar": 8.3})
        assert designreview.passed({**valid, "scores": {**axes, "spacing": 4}})
        assert designreview.passed({**valid, "standing": 0.3})
        assert designreview._overall({"task": 8, "focus": 0}, 10) == 0
        critical = {**high, "scores": {"identity": 8.0}, "fixes": ["[필수] 핵심 조작 불가"]}
        assert not designreview.passed(critical)
        assert designreview.better({**critical, "fixes": []}, critical)
        sample = "\ufeff한\u200b글\u00a0👩\u200d💻\r\n"
        assert tools.wb_text_cleanup(sample)["text"] == sample[1:]
        clean = tools.wb_text_cleanup(sample, normalize_spacing=True)
        assert clean["text"] == "한글 👩\u200d💻\r\n" and clean["changed"] == 3
        assert not tools.wb_text_cleanup(clean["text"], normalize_spacing=True)["changed"]
        credit = "Co-Authored-By: Claude Sonnet 4.5 <noreply@anthropic.com>"
        body = "코드\u2009예시\r\nCo-Authored-By: Jane <jane@example.org>\r\n"
        for trailer in ("🤖️ Generated with [Claude Code](https://claude.com/code?utm_source=cli)",
                        "Created by [OpenAI Codex](https://chatgpt.com/codex/)"):
            assert tools.wb_text_cleanup(body + trailer, remove_footer=True)["text"] == body
        prose = "Created by Codex Studio, design by Jane"
        assert tools.wb_text_cleanup(prose, remove_footer=True)["text"] == prose
        assert tools.wb_text_cleanup(body + credit)["text"] == body + credit
        assert tools.wb_text_cleanup(body + credit, remove_footer=True)["text"] == body
        assert tools.wb_text_cleanup(credit + "\n본문", remove_footer=True)["text"] == credit + "\n본문"
        assert tools.wb_text_cleanup("\u2009a\u200d", True)["text"] == " a\u200d"
        import base64
        with patch.dict(os.environ, BEOM_WORKBENCH_TEXT_SERVICE="0"):
            assert not textclean.service_preview("x")["ok"]
        with patch.dict(os.environ, BEOM_WORKBENCH_TEXT_SERVICE="1"), patch.object(textclean.http.client, "HTTPConnection") as conn:
            reply = conn.return_value.getresponse.return_value
            reply.status = 200
            reply.read.return_value = json.dumps({"ok": True, "cleaned": base64.b64encode("수정".encode()).decode()}).encode()
            assert tools.wb_text_cleanup("원문", service=True)["text"] == "수정"
            reply.status = 302
            assert not tools.wb_text_cleanup("원문", service=True)["ok"]
        from contextlib import nullcontext
        from beom_workbench.core import brief, designreview, screens
        page, css = design / "demo.html", design / "demo-system.css"
        page.write_text('<link rel="stylesheet" href="demo-system.css"><p>work</p>', encoding="utf8")
        css.write_text("p{color:navy}", encoding="utf8")
        before = designreview.fingerprint([page])
        css.write_text("p{color:black}", encoding="utf8")
        assert before != designreview.fingerprint([page])
        assert brief._inline_page(page, design, (css.name,))
        assert not brief._inline_page(page, design, ())
        def fake_shots(pages):
            for spec in pages:
                Path(spec["out"]).touch()
            return [{"ok": True, "audit": {"issues": []}}, {"ok": True}]
        with patch.object(screens, "serve_folder", return_value=nullcontext(SimpleNamespace(base="http://localhost"))), \
                patch.object(screens, "capture", side_effect=fake_shots) as capture:
            item = designstudio._shoot(root, [page], "check")[0]
            assert designstudio._blocking(item["lint"]), "missing phone audit"
            capture.side_effect = lambda pages: [{"ok": True, "audit": {"issues": []}} for _ in pages]
            try:
                designstudio._shoot(root, [page], "check")
            except RuntimeError as e:
                assert "check-demo" in str(e)
            else:
                raise AssertionError("stale capture accepted")
        events = [{"type": "thread.started", "thread_id": "test"},
                  {"type": "item.completed", "item": {"type": "agent_message", "text": "done"}},
                  {"type": "turn.completed", "usage": {"input_tokens": 250, "cached_input_tokens": 200, "output_tokens": 50}}]
        output = "\n".join(map(json.dumps, events))
        assert not agents.codex_helper_result(json.dumps(events[1]))["ok"]
        with patch.object(storage, "load_prefs", return_value={}), patch.object(agenthome, "prepare", return_value={}), \
                patch.object(agenthome, "sync_creds"), patch.object(agents.Codex, "env", return_value={}), \
                patch.object(agents.Codex, "base", return_value=["codex"]), \
                patch.object(designstudio, "_run_timed", return_value=(output, "", False)) as invoke, \
                patch.object(runner, "add_helper_tokens") as usage:
            result = designstudio._run_designer(settings, run, design, "draw")
            assert result["ok"] and result["text"] == "done"
            argv = invoke.call_args.args[2]
            assert "read-only" in argv and "features.shell_tool=false" in argv and any("wb_studio_file" in x for x in argv)
            usage.assert_called_once()
        with patch.object(tools, "_opened_urls", return_value={"https://github.com/org/good"}):
            assert tools._research_problems(run, [{"source": "https://github.com/org/wrong"}])
            assert not tools._research_problems(run, [{"source": "https://github.com/org/good/#usage"}])
        with patch.object(tools, "_cycle_since", return_value=0), patch.object(tools, "_outcome_reqs", return_value={"R1": {}}):
            evidence = root / "results.json"
            evidence.write_text('{"return":-12.5,"count":200,"failed":5}', encoding="utf-8")
            for number, ok in [("12.5", False), ("20", False), ("5", True), ("-12.5", True)]:
                row = {"req": "R1", "file": evidence.name, "size": "200", "numbers": number}
                assert bool(tools._results_check(run, [row])[1]) != ok
        with patch.object(codexbridge, "emit") as emit:
            turn = codexbridge.Turn(None, {})
            turn.on_notification({"method": "account/rateLimits/updated",
                                  "params": {"rateLimits": {"primary": {"usedPercent": 100, "resetsAt": 1900000000}}}})
            turn.on_notification({"method": "error", "params": {"willRetry": True}})
            emit.assert_not_called()
            turn.on_notification({"method": "turn/completed", "params": {"turn": {"status": "failed",
                                  "error": {"codexErrorInfo": "usageLimitExceeded"}}}})
            assert "usage limit reached|1900000000" in emit.call_args.args[0]["error"]["message"]
        assert runner.classify_failure("line 429 in a script") is None
        for agent, event in [("codex", emit.call_args.args[0]),
                             ("claude", {"type": "result", "is_error": True, "errors": ["usage limit reached"]})]:
            text = agents.get(agent).parse(event)[-1]["text"]
            assert runner.classify_failure(text) == "limit"
            with patch.object(inbox, "load_run", return_value={**run, "agent": agent}):
                engine = runner.Runner(settings, run["id"])
            state = {"round": 1, "messages": [{"at": "1", "text": "keep", "delivered": True}]}
            with patch.object(runner, "toolserver_failures", return_value=[]), patch.object(inbox, "log"), \
                    patch.object(inbox, "update_run", side_effect=lambda s, rid, fn: fn(state)), patch.object(engine, "_set") as update:
                assert engine._after_failure({"is_error": True, "_why": text}, state["messages"]) == "stop"
                assert update.call_args.kwargs["stop_reason"] == "agent_limit"
                assert not state["messages"][0]["delivered"] and state["round"] == 0


def pins() -> None:
    """Every file the picture generator downloads is pinned by size and sha256, and is offered, never forced (it is about 11 GB)."""
    from beom_workbench.core import designstudio, imagegen, setup
    lock = imagegen.lock()
    files = [*lock["engine"]["assets"].values(), *lock["model"]["files"].values()]
    assert files and all(len(f["sha256"]) == 64 and f["size"] > 0 for f in files), files
    assert "image-gen" not in setup.REQUIRED
    assert "wb_design_image" in " ".join(designstudio.TOOLS)
    assert imagegen.size(3840, 2160) == (1536, 864)


def core() -> None:
    quality()
    pins()
    import beom_workbench
    skip = ("beom_workbench.app",) if sys.platform.startswith("linux") else ()
    for m in pkgutil.walk_packages(beom_workbench.__path__, "beom_workbench."):
        if not m.name.startswith(skip):
            importlib.import_module(m.name)
    from beom_workbench.core import agents, inbox, workbranch

    repo = Path(tempfile.mkdtemp()) / "repo"
    repo.mkdir()
    for args in (["init", "-q", "-b", "main"], ["commit", "-q", "--allow-empty", "-m", "init"]):
        subprocess.run(["git", *args], cwd=repo, check=True)
    wb = workbranch.start(repo, "smoke 작업", "run_000001")
    assert workbranch.current(repo) == wb["branch"] == "feature/smoke-작업", wb

    def kind(cmd: str) -> str:
        return inbox.classify("Bash", {"command": cmd}, repo, [])

    assert kind("git push") == "publish" and kind("git switch main") == "branch" and kind("rm -rf /etc") == "delete"
    print([(s["id"], bool(s.get("exe"))) for s in agents.statuses(check=False)])

    from beom_workbench.core import sandbox
    st = sandbox.status()
    print("sandbox", st)
    assert st["ready"] or st.get("install"), st  # 준비됐거나, 처음 설정에서 돌릴 설치 명령이 있다
    if sys.platform == "darwin":
        assert st["ready"], st  # macOS 는 기본 내장
    if sys.platform == "win32":  # 내장 격리 실행 — 안쪽 쓰기는 되고 바깥은 막힌다
        assert st["ready"], st
        work = Path(tempfile.mkdtemp()) / "work"
        work.mkdir()
        outside = Path.home() / "sbx-smoke-outside.txt"
        run = {"target_root": str(work), "policy": {}}
        cmd = sandbox.wrap_powershell(f"Set-Content inside.txt ok; Set-Content '{outside}' bad -ErrorAction SilentlyContinue; "
                                      "$x = (& cmd /c echo piped); Write-Output \"captured=$x\"", run)
        out = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], cwd=work, capture_output=True, timeout=180)
        print("sandbox run", out.returncode, out.stdout.decode("utf-8", "replace")[-200:])
        assert (work / "inside.txt").is_file() and not outside.exists() and b"captured=piped" in out.stdout
    if sys.platform != "win32":
        s = sandbox.claude_settings({"target_root": str(repo), "policy": {}})["sandbox"]
        # 격리는 켜고, 막힌 명령은 권한 확인을 거쳐 격리 밖에서 다시 시도할 수 있다 (권한 규칙이 허락·카드·거절을 정한다)
        assert s["enabled"] and s["allowUnsandboxedCommands"] is True and s["autoAllowBashIfSandboxed"] is False, s
    print("core ok")


def app() -> None:
    threading.Timer(20, lambda: os._exit(0)).start()  # 창이 뜨고 화면을 그릴 시간을 준 뒤 끝낸다
    from beom_workbench.app import main
    sys.exit(main.main([]))


if __name__ == "__main__":
    app() if "--app" in sys.argv else quality() if "--quality" in sys.argv else core()
