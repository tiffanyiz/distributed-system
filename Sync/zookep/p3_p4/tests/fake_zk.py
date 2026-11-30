# -*- coding: utf-8 -*-
"""
ZooKeeper TIRUAN dalam-memori, hanya untuk menguji LOGIKA kode P3/P4 tanpa server asli.
Meniru subset kazoo yang dipakai: create/get/set(version)/get_children/exists/ensure_path,
ChildrenWatch, transaction(check, set_data), Lock, add_listener, ephemeral + sesi.
BUKAN pengganti ZooKeeper: tidak ada jaringan, latensi, atau ZAB.
"""
import itertools
import queue
import threading
from collections import namedtuple

from kazoo.exceptions import (BadVersionError, ConnectionLoss, NodeExistsError, NoNodeError,
                              RolledBackError)
from kazoo.protocol.states import KazooState

Stat = namedtuple("Stat", "version")


def _parent(path):
    return path.rsplit("/", 1)[0] or "/"


class FakeServer:
    def __init__(self):
        self.mu = threading.RLock()
        self.nodes = {}        # path -> {"data", "version", "owner"}
        self.watch = {}        # parent -> [(client, func)]
        self.locks = {}
        self._sid = itertools.count(1)

    def new_session(self):
        return next(self._sid)

    def children(self, path):
        return sorted(p.rsplit("/", 1)[1] for p in self.nodes if _parent(p) == path)

    def _fire(self, parent):
        kids = self.children(parent)
        for client, func in list(self.watch.get(parent, [])):
            client._dispatch(lambda f=func, k=list(kids): f(k))

    def make(self, path, data, owner):
        with self.mu:
            if path in self.nodes:
                return False
            self.nodes[path] = {"data": data, "version": 0, "owner": owner}
            self._fire(_parent(path))
            return True

    def expire(self, sid):
        with self.mu:
            dead = [p for p, n in self.nodes.items() if n["owner"] == sid]
            for p in dead:
                del self.nodes[p]
            for parent in {_parent(p) for p in dead}:
                self._fire(parent)


class FakeTxn:
    def __init__(self, client):
        self.c = client
        self.ops = []

    def check(self, path, version):
        self.ops.append(("check", path, None, version))

    def set_data(self, path, value, version=-1):
        self.ops.append(("set", path, value, version))

    def commit(self):
        self.c._check()
        srv = self.c.srv
        with srv.mu:
            for i, (kind, path, _v, ver) in enumerate(self.ops):
                node = srv.nodes.get(path)
                err = None
                if node is None:
                    err = NoNodeError()
                elif ver != -1 and node["version"] != ver:
                    err = BadVersionError()
                if err is not None:
                    return [RolledBackError() for _ in range(i)] + [err] + \
                           [RolledBackError() for _ in range(len(self.ops) - i - 1)]
            out = []
            for kind, path, value, _ver in self.ops:
                if kind == "check":
                    out.append(True)
                else:
                    node = srv.nodes[path]
                    node["data"], node["version"] = value, node["version"] + 1
                    out.append(Stat(node["version"]))
            return out


class FakeLock:
    def __init__(self, srv, path):
        with srv.mu:
            self._l = srv.locks.setdefault(path, threading.Lock())
        self.held = False

    def acquire(self, blocking=True, timeout=None):
        self.held = self._l.acquire(blocking, -1 if timeout is None else timeout)
        return self.held

    def release(self):
        if self.held:
            self._l.release()
            self.held = False
            return True
        return False


class FakeClient:
    def __init__(self, server):
        self.srv = server
        self.sid = None
        self.partitioned = False
        self._listeners = []
        self._q = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()

    # --- thread callback bergaya kazoo: satu thread per klien, berurutan
    def _pump(self):
        while True:
            fn = self._q.get()
            if fn is None:
                return
            try:
                fn()
            except Exception as exc:            # pragma: no cover
                print("callback error:", repr(exc))

    def _dispatch(self, fn):
        self._q.put(fn)

    def _check(self):
        if self.partitioned or self.sid is None:
            raise ConnectionLoss()

    def _notify(self, state):
        for l in list(self._listeners):
            self._dispatch(lambda l=l: l(state))

    # --- siklus hidup
    def start(self):
        self.sid = self.srv.new_session()

    def stop(self):
        if self.sid is not None:
            self.srv.expire(self.sid)           # sesi ditutup rapi -> ephemeral hilang
        self.sid = None

    def close(self):
        self._q.put(None)

    def add_listener(self, fn):
        self._listeners.append(fn)

    # --- kontrol uji
    def partition(self):
        self.partitioned = True
        self._notify(KazooState.SUSPENDED)

    def expire_session_on_server(self):
        self.srv.expire(self.sid)

    def heal(self):
        """Sambung kembali: sesi lama sudah kedaluwarsa -> LOST, lalu sesi baru -> CONNECTED."""
        self.partitioned = False
        self._notify(KazooState.LOST)
        self.sid = self.srv.new_session()
        self._notify(KazooState.CONNECTED)

    # --- API data
    def ensure_path(self, path):
        self._check()
        cur = ""
        for part in path.strip("/").split("/"):
            cur += "/" + part
            self.srv.make(cur, b"", None)

    def create(self, path, value=b"", ephemeral=False, makepath=False, sequence=False):
        self._check()
        parent = _parent(path)
        if parent != "/" and parent not in self.srv.nodes:
            if not makepath:
                raise NoNodeError()
            self.ensure_path(parent)
        if not self.srv.make(path, value, self.sid if ephemeral else None):
            raise NodeExistsError()
        return path

    def exists(self, path):
        self._check()
        n = self.srv.nodes.get(path)
        return Stat(n["version"]) if n else None

    def get(self, path):
        self._check()
        with self.srv.mu:
            n = self.srv.nodes.get(path)
            if n is None:
                raise NoNodeError()
            return n["data"], Stat(n["version"])

    def set(self, path, value, version=-1):
        self._check()
        with self.srv.mu:
            n = self.srv.nodes.get(path)
            if n is None:
                raise NoNodeError()
            if version != -1 and n["version"] != version:
                raise BadVersionError()
            n["data"], n["version"] = value, n["version"] + 1
            return Stat(n["version"])

    def get_children(self, path):
        self._check()
        with self.srv.mu:
            if path not in self.srv.nodes:
                raise NoNodeError()
            return self.srv.children(path)

    def ChildrenWatch(self, path):
        def deco(func):
            with self.srv.mu:
                self.srv.watch.setdefault(path, []).append((self, func))
                kids = self.srv.children(path)
            self._dispatch(lambda: func(list(kids)))
            return func
        return deco

    def transaction(self):
        return FakeTxn(self)

    def Lock(self, path, identifier=None):
        return FakeLock(self.srv, path)
