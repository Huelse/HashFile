import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlencode, urlparse

from app.server import server as s


class HashTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.files = self.root / "files"
        self.files.mkdir()
        db = patch.multiple(s, DATA_DIR=tmp.name, DB_PATH=str(self.root / "test.db"),
                            _write_conn=None, _tasks={})
        db.start()
        self.addCleanup(db.stop)
        self.addCleanup(self.close_db)
        s._init_db()

    def close_db(self):
        if s._write_conn:
            s._write_conn.close()

    def request(self, method, uid="1", **params):
        handler = object.__new__(s.HashHandler)
        handler.headers = {"X-Trim-Userid": uid}
        reply = {}
        def capture(data, status=200):
            json.dumps(data, ensure_ascii=False).encode()
            reply.update(data, code=status)
        handler._json = capture
        getattr(handler, "_handle_" + method)(urlparse("/?" + urlencode(params)))
        return reply

    def submit(self, path, **params):
        reply = self.request("api", path=path, **params)
        self.assertEqual(reply["code"], 202, reply)
        return s._tasks[reply["task"]]

    def finish(self, task, uid="1"):
        end = time.monotonic() + 5
        while not task["finished_at"] and time.monotonic() < end:
            time.sleep(.01)
        self.assertIsNotNone(task["finished_at"])
        self.assertIsNone(task["error"])
        return self.request("hash_status", uid=uid, id=task["id"])

    def test_b3sum_arch(self):
        for arch, name in (("x86_64", "b3sum"), ("aarch64", "b3sum-aarch64"),
                           ("arm64", "b3sum-aarch64")):
            with self.subTest(arch=arch), patch("platform.machine", return_value=arch):
                self.assertEqual(Path(s._b3sum_path()).name, name)

    def test_bundled_b3sum(self):
        for name, machine in (("b3sum", 62), ("b3sum-aarch64", 183)):
            with self.subTest(name=name):
                binary = Path(s.__file__).parent / "bin" / name
                self.assertTrue(os.access(binary, os.X_OK), binary)
                with binary.open("rb") as stream:
                    header = stream.read(20)
                self.assertEqual(header[:6], b"\x7fELF\x02\x01")  # ELF64, little endian
                self.assertEqual(int.from_bytes(header[18:20], "little"), machine)

    def test_blake3(self):
        path = self.files / "abc"
        path.write_bytes(b"abc")
        expected = "6437b3ac38465133ffb63b75273a8db548c558465d79db03fd359c6cd5bd9d85"
        result = self.finish(self.submit(path, algo="blake3"))["results"][0]
        self.assertEqual(result["hash"], expected)
        cli = Path(s.__file__).with_name("hashcli")
        output = subprocess.check_output(["bash", cli, "-a", "blake3", "-j", path])
        self.assertEqual(json.loads(output)["results"][0]["hash"], expected)

    def test_space(self):
        (self.files / "a").write_bytes(b"one")
        path = self.files / "a "
        path.write_bytes(b"two")
        result = self.finish(self.submit(path))["results"][0]
        self.assertEqual(result["file"], str(path))
        self.assertEqual(result["hash"], hashlib.sha256(b"two").hexdigest())

    def test_bad_encoding(self):
        with open(os.fsencode(self.files) + b"/bad\xff", "wb"):
            pass
        (self.files / "ok").touch()
        data = self.finish(self.submit(self.files, recursive="true"))
        self.assertEqual(data["done"], 2)
        self.assertEqual(sum("error" in r for r in data["results"]), 1)
        self.assertEqual(s._list_history("1")[1], 2)

    def test_file_types(self):
        pipe = self.files / "pipe"
        os.mkfifo(pipe)
        path = self.files / "normal"
        path.touch()
        link = self.files / "link"
        link.symlink_to(path)
        for recursive in ("true", "false"):
            rows = self.finish(self.submit(self.files, recursive=recursive, timeout=1))["results"]
            self.assertEqual([r["file"] for r in rows], [str(path)])
        self.assertEqual(self.finish(self.submit(link))["done"], 1)
        self.assertEqual(self.request("api", path=pipe)["code"], 400)

    def test_duplicates(self):
        def save(path, digest="a", algo="sha256", uid="1"):
            s._save_history_one(dict(file=path, hash=digest, algo=algo), uid)
        save("one")
        save("one")
        save("two", uid="2")
        save("three", algo="blake3")
        self.assertEqual(s._list_history("1", dup=True)[1], 0)
        save("old")
        save("old", "b")
        save("failed")
        save("failed", None)
        save("two")
        save("three")
        save("four", "c")
        save("five", "c")
        with patch.object(s, "PER_PAGE", 1):
            first, total = s._list_history("1", dup=True)
            self.assertEqual(total, 2)
            self.assertCountEqual([r["path"] for r in first], ["one", "two", "three"])
            self.assertEqual(s._list_history("1", q="one", dup=True), (first, 1))
            self.assertEqual(len(s._list_history("1", page=2, dup=True)[0]), 2)

    def test_worker_config(self):
        with patch.object(os, "cpu_count", return_value=16):
            for raw, expected in [("2", 2), ("", 4), ("-1", 4), ("65", 4)]:
                with patch.dict(os.environ, HASHFILE_MAX_WORKERS=raw):
                    self.assertEqual(s._worker_limit(), expected)

    def test_queue_and_cancel(self):
        for n in range(15):
            (self.files / str(n)).touch()
        release = threading.Event()
        started = threading.Event()
        queued = threading.Event()
        lock = threading.Lock()
        submissions = []
        active = 0
        peak = 0

        def blocked(path, algo, expected, timeout, task):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(active, peak)
                if active == 2:
                    started.set()
            release.wait(5)
            with lock:
                active -= 1
            return dict(file=path, algo=algo, hash="ok")

        with s.concurrent.futures.ThreadPoolExecutor(2) as pool:
            submit = pool.submit
            def record(*args):
                with lock:
                    submissions.append(args[-1]["uid"])
                    if len(submissions) == 8:
                        queued.set()
                return submit(*args)
            with patch.multiple(s, _MAX_WORKERS=2, _hash_pool=pool, _hash_one=blocked), \
                    patch.object(pool, "submit", record):
                try:
                    first = self.submit(self.files)
                    self.assertTrue(started.wait(2))
                    second = self.submit(self.files, uid="2")
                    self.assertTrue(queued.wait(2))
                    self.assertEqual(submissions.count("1"), 4)
                    self.assertEqual(submissions.count("2"), 4)
                    self.assertEqual(self.request("hash_cancel", id=second["id"])["code"], 404)
                    self.request("hash_cancel", id=second["id"], uid="2")
                    self.assertEqual(self.finish(second, uid="2")["status"], "cancelled")
                finally:
                    release.set()
                self.assertEqual(self.finish(first)["done"], 15)
                self.assertEqual(peak, 2)
                self.assertEqual(s._list_history("2")[1], 0)

    def test_idle_purge(self):
        server = object.__new__(s.ThreadingUnixHTTPServer)
        now = time.time()
        proc = unittest.mock.Mock()
        s._tasks.update(
            old=dict(finished_at=now - s.TASK_TTL - 1),
            recent=dict(finished_at=now),
            stuck=dict(finished_at=None, created_at=now - s.TASK_MAX_AGE - 1,
                       procs={proc}, procs_lock=threading.Lock()))
        with patch.object(time, "monotonic", return_value=100):
            server.service_actions()
            self.assertEqual(list(s._tasks), ["recent"])
            proc.kill.assert_called_once()
            s._tasks["recent"]["finished_at"] = now - s.TASK_TTL - 1
            server.service_actions()
            self.assertIn("recent", s._tasks)
        with patch.object(time, "monotonic", return_value=100 + s.PURGE_INTERVAL):
            server.service_actions()
            self.assertFalse(s._tasks)

    def test_chunk_and_history(self):
        path = self.files / "a\\b\nc"
        path.write_bytes(b"abc")
        with patch.object(s, "STATUS_CHUNK", 1):
            task = self.submit(self.files, algo="sha256,sha256,md5")
            first = self.finish(task)
            self.assertTrue(first["more"])
            tail = self.request("hash_status", id=task["id"], since=1)
            self.assertFalse(tail["more"])
            rows = first["results"] + tail["results"]
            self.assertEqual({r["algo"] for r in rows}, {"md5", "sha256"})
            for row in rows:
                self.assertEqual(row["hash"], hashlib.new(row["algo"], b"abc").hexdigest())
            self.assertEqual(s._list_history("1")[1], 2)

    def test_cli_directory(self):
        path = self.files / "a "
        path.write_bytes(b"abc")
        os.mkfifo(self.files / "pipe")
        (self.files / "link").symlink_to(path)
        target = self.root / "folder"
        target.symlink_to(self.files)
        out = subprocess.check_output(["bash", "app/server/hashcli", "-r", "-j", target],
                                      timeout=5)
        rows = json.loads(out)["results"]
        self.assertEqual([r["file"] for r in rows], [str(target / "a ")])
        self.assertEqual(rows[0]["hash"], hashlib.sha256(b"abc").hexdigest())

    def test_cancel_running(self):
        path = self.files / "file"
        path.touch()
        command = self.root / "slow"
        command.write_text("#!/bin/sh\nexec sleep 10\n")
        command.chmod(0o700)
        with patch.dict(s.ALGO_CMDS, sha256=str(command)):
            tasks = [self.submit(path, timeout=0) for _ in range(3)]
            try:
                self.assertEqual(self.request("api", path=path)["code"], 429)
                end = time.monotonic() + 2
                while not tasks[0]["procs"] and time.monotonic() < end:
                    time.sleep(.01)
                procs = list(tasks[0]["procs"])
                self.assertTrue(procs)
            finally:
                for task in tasks:
                    self.request("hash_cancel", id=task["id"])
                for task in tasks:
                    self.assertEqual(self.finish(task)["status"], "cancelled")
            self.assertTrue(all(p.poll() is not None for p in procs))

    def test_cancel_waits_for_worker_registering_proc(self):
        """取消与「检查 cancelled → 登记 proc」必须用同一把 procs_lock。

        旧实现先在锁外读 procs，集合为空就直接返回：worker 在持锁检查完
        cancelled=False、还没 add(proc) 时被切走，取消方这次 kill 看不到它，
        compute_hashes 的 finally 也看不到（随后卡死在 wait(running)），
        worker 醒来 add 之后这台 *sum 就再没人 kill，永远占 CPU。
        """
        path = self.files / "file"
        path.write_bytes(b"x")
        command = self.root / "slow"
        command.write_text("#!/bin/sh\nexec sleep 30\n")
        command.chmod(0o700)

        registered = threading.Event()  # worker 已通过 cancelled 检查，正持锁 add
        release = threading.Event()

        spawned = []

        class PausingSet(set):
            def add(self, item):
                spawned.append(item)
                registered.set()
                release.wait(2)     # 放大「检查完、还没登记」窗口
                super().add(item)

        task = {
            "id": "cancel-register-race", "uid": "1", "path": str(self.files),
            "status": "running", "cancelled": False,
            "procs": PausingSet(), "procs_lock": threading.Lock(),
            "results": None, "error": None, "done": 0, "total": None,
            "created_at": time.time(), "finished_at": None,
        }
        s._tasks[task["id"]] = task
        worker = threading.Thread(
            target=s._run_hash_task,
            args=(task, str(self.files), ["sha256"], False, "", None),
            daemon=True,
        )

        def cleanup():
            release.set()
            for proc in list(task["procs"] or ()):
                if proc.poll() is None:
                    proc.kill()

        self.addCleanup(cleanup)
        with patch.dict(s.ALGO_CMDS, sha256=str(command)):
            worker.start()
            self.assertTrue(registered.wait(3))

            reply = {}
            canceler = threading.Thread(
                target=lambda: reply.update(
                    self.request("hash_cancel", id=task["id"])), daemon=True)
            canceler.start()
            # 未修时取消方立即返回（没等 add），并陪 compute_hashes 的 0.25s
            # 轮询一起走到 finally 的第二次 kill——两次都看到空集合。
            time.sleep(0.5)
            release.set()
            canceler.join(3)
            worker.join(3)
            if worker.is_alive():
                for proc in list(task["procs"] or ()):
                    if proc.poll() is None:
                        proc.kill()
                self.fail("取消后又登记进来的 sha256sum 一直活着，任务卡在 running")
            self.assertEqual(reply.get("success"), True)
            self.assertEqual(task["status"], "cancelled")
            self.assertTrue(spawned)
            self.assertTrue(all(p.poll() is not None for p in spawned))

    def test_task_pool_listing(self):
        path = self.files / "file"
        path.write_bytes(b"abc")
        task = self.submit(path, algo="sha256,md5")
        self.finish(task)

        reply = self.request("hash_tasks")
        self.assertTrue(reply["success"])
        self.assertEqual(len(reply["tasks"]), 1)
        row = reply["tasks"][0]
        self.assertEqual(row["id"], task["id"])
        self.assertEqual(row["path"], str(path))
        self.assertEqual(row["algos"], ["sha256", "md5"])
        self.assertEqual(row["status"], "done")
        self.assertEqual((row["done"], row["total"]), (2, 2))
        self.assertIsInstance(row["created_at"], float)
        self.assertIsNotNone(row["finished_at"])
        self.assertFalse(row["cancelling"])
        # 列表只回摘要，不带任务的结果列表与进程句柄
        self.assertNotIn("results", row)
        self.assertNotIn("procs", row)

        # 任务池按 uid 隔离：别的用户看不到这个任务
        self.assertEqual(self.request("hash_tasks", uid="2")["tasks"], [])

    def test_task_pool_cancelling_flag(self):
        now = time.time()
        base = {"uid": "1", "path": "/x", "algos": ["sha256"], "done": 0,
                "total": 1, "created_at": now, "finished_at": None}
        s._tasks["cancelling"] = dict(
            base, id="cancelling", status="running", cancelled=True)
        s._tasks["running"] = dict(
            base, id="running", status="running", cancelled=False, created_at=now + 1)
        s._tasks["done"] = dict(
            base, id="done", status="done", cancelled=True,
            finished_at=now, created_at=now - 1)

        rows = self.request("hash_tasks")["tasks"]
        # 进行中的排前面，同状态内新的排前面
        self.assertEqual([r["id"] for r in rows], ["running", "cancelling", "done"])
        by_id = {r["id"]: r for r in rows}
        self.assertFalse(by_id["running"]["cancelling"])
        self.assertTrue(by_id["cancelling"]["cancelling"])
        self.assertFalse(by_id["done"]["cancelling"])

    def test_default_timeout_ten_minutes(self):
        path = self.files / "file"
        path.touch()
        with patch.object(s.threading, "Thread") as thread_cls:
            reply = self.request("api", path=str(path), algo="sha256")
            self.assertEqual(reply["code"], 202)
            # _run_hash_task 的 args：task, path, algos, recursive, expected, sub_timeout
            self.assertEqual(thread_cls.call_args.kwargs["args"][5], 600)
            thread_cls.return_value.start.assert_called_once()
        html = (Path(s.__file__).resolve().parent.parent
                / "www" / "index.html").read_text(encoding="utf-8")
        self.assertIn('<option value="600" selected>10 分钟</option>', html)
        self.assertNotIn('<option value="60" selected>', html)

    def test_stop_prevents_late_registration(self):
        path = self.files / "file"
        path.touch()
        with patch.object(s, "_stopping", False), patch.object(s.threading, "Thread") as thread:
            task = self.submit(path)
            self.assertFalse(self.request("hash_status", id=task["id"])["cancelling"])
            s._cancel_all_tasks()
            self.assertTrue(self.request("hash_status", id=task["id"])["cancelling"])
            self.assertEqual(self.request("api", path=path)["code"], 503)
            thread.assert_called_once()

    def test_cancel_retry_after_completion(self):
        path = self.files / "file"
        path.touch()
        task = self.submit(path)
        self.finish(task)
        for _ in range(2):
            self.assertTrue(self.request("hash_cancel", id=task["id"])["success"])
        status = self.request("hash_status", id=task["id"])
        self.assertEqual(status["status"], "done")
        self.assertFalse(status["cancelling"])
