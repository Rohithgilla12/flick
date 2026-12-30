#!/usr/bin/env python3
"""Turns a Docker image into rootfs.erofs (one read-only file the guest maps as memory) and spec.

usage: import.py REF OUTDIR [--docker|--registry]

Like docker run, it prefers an image that the local Docker already has, and otherwise asks the registry.

Python images often leave out compiled bytecode, so every new container compiles the modules it imports again. Here the
image's own Python compiles them once, and the result is stored where Python looks for it. FLICK_PYC=0 turns this off.
"""
import concurrent.futures, glob, gzip, hashlib, io, json, os, re, shutil, stat, struct, subprocess, sys, tarfile, tempfile, urllib.error, urllib.request

BLOCK = 4096
HOT_MAX = 256 << 20  # how much of the image each waiting VM touches ahead of time
INDEX_TYPES = ("application/vnd.oci.image.index.v1+json", "application/vnd.docker.distribution.manifest.list.v2+json")
MANIFEST_TYPES = ("application/vnd.oci.image.manifest.v1+json", "application/vnd.docker.distribution.manifest.v2+json")


class ImportFailed(Exception):
    pass


class Registry:
    def __init__(self, ref):
        name, _, digest = ref.partition("@")
        head, _, rest = name.partition("/")
        if rest and ("." in head or ":" in head or head == "localhost"):
            host, path = head, rest
        else:
            host, path = "docker.io", name
        repo, _, tag = path.partition(":")
        if host == "docker.io":
            host, repo = "registry-1.docker.io", repo if "/" in repo else "library/" + repo
        self.base, self.repo, self.tag, self.token = f"https://{host}/v2/{repo}", repo, digest or tag or "latest", None

    def open(self, path, accept=()):
        for attempt in (0, 1):
            req = urllib.request.Request(f"{self.base}/{path}", headers={"Accept": ", ".join(accept) or "*/*", "User-Agent": "flick"})
            if self.token:
                req.add_unredirected_header("Authorization", "Bearer " + self.token)
            try:
                return urllib.request.urlopen(req, timeout=60)
            except urllib.error.HTTPError as e:
                if e.code != 401 or attempt:
                    raise ImportFailed(f"registry said {e.code} for {self.repo}:{self.tag}. If the image is only on this Mac, use --docker") from None
                want = dict(re.findall(r'(\w+)="([^"]*)"', e.headers.get("WWW-Authenticate", "")))
                if "realm" not in want:
                    raise ImportFailed("registry needs a login that flick does not support. Pull it with docker, then use --docker") from None
                url = f"{want['realm']}?service={want.get('service', '')}&scope=repository:{self.repo}:pull"
                try:
                    with urllib.request.urlopen(url, timeout=60) as r:
                        got = json.load(r)
                except urllib.error.HTTPError as denied:
                    raise ImportFailed(f"registry refused access to {self.repo} ({denied.code})") from None
                self.token = got.get("token") or got.get("access_token")

    def manifest(self, which):
        with self.open(f"manifests/{which}", INDEX_TYPES + MANIFEST_TYPES) as r:
            body = r.read()
        if which.startswith("sha256:") and "sha256:" + hashlib.sha256(body).hexdigest() != which:
            raise ImportFailed("manifest does not match its digest")
        return json.loads(body)

    def blob(self, digest, into):
        path, h = os.path.join(into, digest.replace(":", "-")), hashlib.sha256()
        with self.open(f"blobs/{digest}") as r, open(path, "wb") as f:
            while chunk := r.read(1 << 20):
                h.update(chunk)
                f.write(chunk)
        if "sha256:" + h.hexdigest() != digest:
            raise ImportFailed(f"{digest} arrived damaged")
        return path

    def fetch(self, into):
        m = self.manifest(self.tag)
        if "manifests" in m:
            arm = [x for x in m["manifests"] if x.get("platform", {}).get("os") == "linux" and x["platform"].get("architecture") == "arm64"]
            if not arm:
                has = sorted({x.get("platform", {}).get("architecture", "?") for x in m["manifests"]} - {"unknown"})
                raise ImportFailed(f"no arm64 Linux build of this image (it has: {', '.join(has)})")
            m = self.manifest(arm[0]["digest"])
        with concurrent.futures.ThreadPoolExecutor(6) as ex:
            layers = list(ex.map(lambda digest: self.blob(digest, into), topmost(l["digest"] for l in m["layers"])))
        with open(self.blob(m["config"]["digest"], into)) as f:
            return json.load(f), layers


def topmost(layers):
    """Keeps only the last of equal layers. It already covers or hides all that an earlier one could add."""
    return list(dict.fromkeys(reversed(list(layers))))[::-1]


def from_docker(ref, into):
    saved = os.path.join(into, "saved.tar")
    p = subprocess.run(["docker", "save", "-o", saved, ref], capture_output=True, text=True)
    if p.returncode:
        raise ImportFailed(p.stderr.strip())
    with tarfile.open(saved) as t:
        m = json.load(t.extractfile("manifest.json"))[0]
        layers = []
        for i, name in enumerate(m["Layers"]):
            member = t.getmember(name)
            while member.issym() or member.islnk():
                member = t.getmember(os.path.normpath(os.path.join(os.path.dirname(member.name), member.linkname)) if member.issym() else member.linkname)
            layers.append(os.path.join(into, f"layer-{i}"))
            with t.extractfile(member) as src, open(layers[-1], "wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
        return json.load(t.extractfile(m["Config"])), layers


def docker_has(ref):
    try:
        p = subprocess.run(["docker", "image", "inspect", "-f", "{{.Os}}/{{.Architecture}}", ref], capture_output=True, text=True, timeout=10)
        return p.returncode == 0 and p.stdout.strip() == "linux/arm64"
    except (OSError, subprocess.TimeoutExpired):
        return False


def plain_tar(path):
    """Decompresses a layer to a seekable tar file."""
    with open(path, "rb") as f:
        magic = f.read(4)
    out = path + ".tar"
    if magic[:2] == b"\x1f\x8b":
        with gzip.open(path, "rb") as src, open(out, "wb") as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
        os.unlink(path)
        return out
    if magic == b"\x28\xb5\x2f\xfd":
        with open(out, "wb") as dst:
            subprocess.run(["tar", "-cf", "-", "@" + path], stdout=dst, check=True)
        os.unlink(path)
        return out
    return path


class Node:
    __slots__ = ("mode", "uid", "gid", "mtime", "size", "blk", "rdev", "link", "xattrs", "nlink", "nid", "ino", "cold")

    def __init__(self, mode, uid=0, gid=0, mtime=0):
        self.mode, self.uid, self.gid, self.mtime = mode, uid, gid, max(0, int(mtime))
        self.size = self.blk = self.rdev = self.nlink = self.nid = self.ino = 0
        self.link, self.xattrs, self.cold = None, [], False

    @property
    def is_dir(self):
        return stat.S_ISDIR(self.mode)


KIND = {tarfile.DIRTYPE: stat.S_IFDIR, tarfile.SYMTYPE: stat.S_IFLNK, tarfile.CHRTYPE: stat.S_IFCHR, tarfile.BLKTYPE: stat.S_IFBLK, tarfile.FIFOTYPE: stat.S_IFIFO}
XATTR_PREFIX = {"user.": 1, "trusted.": 4, "security.": 6}
FT = {stat.S_IFREG: 1, stat.S_IFDIR: 2, stat.S_IFCHR: 3, stat.S_IFBLK: 4, stat.S_IFIFO: 5, stat.S_IFSOCK: 6, stat.S_IFLNK: 7}


def parents(path):
    while "/" in path:
        path = path.rpartition("/")[0]
        yield path


def is_hot(path, mode):
    """Files a command reads while it starts: programs, libraries, and compiled Python."""
    return bool(mode & 0o111) or ".so" in path or path.endswith((".pyc", ".jar", ".js", "/passwd", "/group"))


class Writer:
    """Lays blocks out one after another, from `start`."""

    def __init__(self, f, start):
        self.f, self.blk = f, start

    def data(self, src, size):
        at = self.blk
        self.f.seek(at * BLOCK)
        left = size
        while left:
            chunk = src.read(min(left, 1 << 20))
            if not chunk:
                raise ImportFailed("a layer ended early")
            self.f.write(chunk)
            left -= len(chunk)
        self.blk += (size + BLOCK - 1) // BLOCK
        return at


def merge(layers, hot, cold):
    """Reads layers from the top down, so each path is taken from the newest layer that has it and nothing is written twice."""
    nodes, hidden, opaque = {"": Node(stat.S_IFDIR | 0o755)}, set(), set()
    for layer in reversed(layers):
        path = plain_tar(layer)
        new_hidden, new_opaque, made = set(), set(), {}
        with tarfile.open(path) as t:
            members = {}
            for m in t:
                members[os.path.normpath("/" + m.name).lstrip("/")] = m
            for p, m in members.items():
                base = p.rpartition("/")[2]
                if base == ".wh..wh..opq":
                    new_opaque.add(p.rpartition("/")[0])
                    continue
                if base.startswith(".wh."):
                    new_hidden.add(p[: len(p) - len(base)] + base[4:])
                    continue
                if p in hidden or (p in nodes and p):
                    continue
                if any(q in hidden or q in opaque or (q in nodes and not nodes[q].is_dir) for q in parents(p)) or "" in opaque:
                    continue
                src_path, src = p, m
                while src.islnk():
                    src_path = os.path.normpath("/" + src.linkname).lstrip("/")
                    if src_path not in members:
                        raise ImportFailed(f"{p} links to {src_path}, which is not in its layer")
                    src = members[src_path]
                n = made.get(src_path)
                if n is None:
                    n = made[src_path] = Node(KIND.get(src.type, stat.S_IFREG) | (src.mode & 0o7777), src.uid, src.gid, src.mtime)
                    for k, v in src.pax_headers.items():
                        if k.startswith("SCHILY.xattr."):
                            name = k[13:]
                            pre = next((x for x in XATTR_PREFIX if name.startswith(x)), None)
                            if pre:
                                n.xattrs.append((XATTR_PREFIX[pre], name[len(pre):].encode(), v.encode("utf-8", "surrogateescape")))
                    if src.issym():
                        n.link = src.linkname.encode("utf-8", "surrogateescape")
                        n.size = len(n.link)
                    elif src.ischr() or src.isblk():
                        n.rdev = (src.devminor & 0xFF) | (src.devmajor << 8) | ((src.devminor & ~0xFF) << 12)
                    elif src.isreg():
                        n.size = src.size
                        if src.size:
                            n.cold = not is_hot(src_path, src.mode)
                            n.blk = (cold if n.cold else hot).data(t.extractfile(src), src.size)
                nodes[p] = n
        hidden |= new_hidden
        opaque |= new_opaque
        os.unlink(path)
    for p in list(nodes):
        for q in parents(p):
            if q not in nodes:
                nodes[q] = Node(stat.S_IFDIR | 0o755)
    return nodes


MODULE = re.compile(r"(?:^|.*/)lib/python3(?:\.(\d+))?/(?!test/|(?:.*/)?__pycache__/).*\.py")
COMPILE = """
import os, py_compile, sys
out = sys.stdout.buffer
for name in sys.argv[1:]:
    try:
        py_compile.compile("/" + name, "/tmp/pyc", doraise=True, optimize=0, invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP)
        with open("/tmp/pyc", "rb") as f: code = f.read()
    except Exception: code = b""
    out.write(len(code).to_bytes(4, "little") + code)
"""


def uncompiled(nodes):
    """The library modules that have no bytecode, by the interpreter that would import them."""
    pythons = {}
    for p, n in nodes.items():
        m = re.fullmatch(r"(?:.*/)?bin/python3\.(\d+)", p)
        if m and stat.S_ISREG(n.mode) and n.mode & 0o111:
            pythons.setdefault(m[1], p)
    found = {}
    for p, n in nodes.items():
        m = MODULE.fullmatch(p)
        # Debian keeps packages for its one Python 3 in lib/python3.
        minor = m and (m[1] or (next(iter(pythons)) if len(pythons) == 1 else None))
        if minor in pythons and stat.S_ISREG(n.mode) and n.size and bytecode_path(p, minor) not in nodes:
            found.setdefault(minor, []).append(p)
    return {(minor, pythons[minor]): sorted(paths) for minor, paths in found.items()}


def bytecode_path(p, minor):
    folder, _, base = p.rpartition("/")
    return f"{folder}/__pycache__/{base[:-3]}.cpython-3{minor}.pyc"


def compile_python(nodes, folder):
    """Runs the image in `folder` in a few VMs that compile its modules. Returns (module, bytecode path, bytecode) for each."""
    root, workers = os.path.dirname(os.path.realpath(__file__)), min(6, os.cpu_count() or 1)
    vm, snap = os.path.join(root, "bin/flick-vm"), os.path.join(folder, "compile.snap")
    todo = uncompiled(nodes)
    if not todo:
        return []
    subprocess.run([vm, "freeze", folder, snap, os.path.join(root, "kernel/Image"), os.path.join(root, "guest"), "1", "1024"],
                   check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)

    def work(job):
        python, paths = job
        done = subprocess.run([vm, "once", snap, "/" + python, "-I", "-c", COMPILE, *paths], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=300).stdout
        out, at = [], 0
        for _ in paths:
            size = int.from_bytes(done[at : at + 4], "little")
            out.append(done[at + 4 : at + 4 + size])
            at += 4 + size
        if at != len(done):
            raise ValueError("incomplete answer")
        return out

    jobs = [(minor, python, paths[i : i + 200]) for (minor, python), paths in todo.items() for i in range(0, len(paths), 200)]
    with concurrent.futures.ThreadPoolExecutor(workers) as ex:
        results = list(ex.map(lambda j: work(j[1:]), jobs))
    # No code means the file is not valid for this Python, such as a template.
    return [(p, bytecode_path(p, minor), code) for (minor, _, paths), codes in zip(jobs, results) for p, code in zip(paths, codes) if code]


def pack_xattrs(xattrs):
    if not xattrs:
        return b""
    out = bytearray(12)
    for index, name, value in xattrs:
        out += struct.pack("<BBH", len(name), index, len(value)) + name + value
        out += bytes(-len(out) % 4)
    return bytes(out)


def dir_blocks(entries):
    """entries: sorted (name, nid, type). Each block holds its 12-byte records first, then their names."""
    out, i = bytearray(), 0
    while i < len(entries):
        used, j = 0, i
        while j < len(entries) and used + 12 + len(entries[j][0]) <= BLOCK:
            used += 12 + len(entries[j][0])
            j += 1
        out += bytes(-len(out) % BLOCK)
        at, recs, names = 12 * (j - i), bytearray(), bytearray()
        for name, nid, kind in entries[i:j]:
            recs += struct.pack("<QHBB", nid, at + len(names), kind, 0)
            names += name
        out += recs + names
        i = j
    return bytes(out)


def write_erofs(nodes, out, name, cold_at):
    """`cold_at` is the block where the cold files start: their own numbers count from there."""
    children = {p: [] for p, n in nodes.items() if n.is_dir}
    for p in nodes:
        if p:
            children[p.rpartition("/")[0]].append(p)
    for n in nodes.values():
        n.nlink = 0
    order, seen, at = [], set(), 64
    for p in [""] + sorted(x for x in nodes if x):
        n = nodes[p]
        n.nlink += 1
        if id(n) in seen:
            continue
        seen.add(id(n))
        need = 64 + len(pack_xattrs(n.xattrs)) + (len(n.link) if n.link is not None else 0)
        if need > BLOCK:
            raise ImportFailed(f"{p}: metadata too large")
        if at % BLOCK + need > BLOCK:
            at += -at % BLOCK
        n.nid, n.ino = at // 32, len(order) + 1
        order.append(n)
        at += need + -need % 32
    for p, kids in children.items():
        n = nodes[p]
        n.nlink = 2 + sum(nodes[k].is_dir for k in kids)
        up = nodes[p.rpartition("/")[0]] if p else n
        entries = [(b".", n.nid, 2), (b"..", up.nid, 2)]
        entries += [(k.rpartition("/")[2].encode("utf-8", "surrogateescape"), nodes[k].nid, FT[stat.S_IFMT(nodes[k].mode)]) for k in kids]
        raw = dir_blocks(sorted(entries))
        n.size, n.blk = len(raw), out.data(io.BytesIO(raw), len(raw))
    meta, base = bytearray(at), out.blk
    for n in order:
        x = pack_xattrs(n.xattrs)
        special = stat.S_IFMT(n.mode) in (stat.S_IFCHR, stat.S_IFBLK)
        layout = 2 if n.link is not None else 0
        meta[n.nid * 32 : n.nid * 32 + 64] = struct.pack("<HHHHQIIIIQII16x", 1 | layout << 1, (len(x) - 12) // 4 + 1 if x else 0, n.mode, 0, n.size,
                                                       n.rdev if special else n.blk + (cold_at if n.cold else 0), n.ino, n.uid, n.gid, n.mtime, 0, n.nlink)
        tail = x + (n.link or b"")
        meta[n.nid * 32 + 64 : n.nid * 32 + 64 + len(tail)] = tail
    out.data(io.BytesIO(bytes(meta)), len(meta))
    sb = struct.pack("<IIIBBHQQIIII16s16sIHHHBBIQB23x", 0xE0F5E1E2, 0, 0, 12, 0, nodes[""].nid, len(order), 0, 0, out.blk, base, 0,
                     hashlib.md5(name.encode()).digest(), b"flick", 0, 0, 0, 0, 0, 0, 0, 0, 0)
    assert len(sb) == 128
    out.f.seek(1024)
    out.f.write(sb)
    out.f.truncate((out.blk * BLOCK + (2 << 20) - 1) >> 21 << 21)


# Linux's numbers, which differ from macOS's.
SIGNALS = {"HUP": 1, "INT": 2, "QUIT": 3, "ABRT": 6, "KILL": 9, "USR1": 10, "USR2": 12, "TERM": 15, "CONT": 18, "WINCH": 28, "PWR": 30, "RTMIN": 34}


def signal_number(text):
    """`SIGQUIT`, `QUIT`, `3`, or `SIGRTMIN+3` as a number. Anything unknown becomes TERM, the usual one."""
    name, _, more = text.upper().removeprefix("SIG").partition("+")
    n = int(name) if name.isdigit() else SIGNALS.get(name, 15)
    return n + (int(more) if more.isdigit() else 0)


def spec(config):
    """The image's defaults, in the same tagged form the client uses for a request: tag byte, text, NUL."""
    c, out = config.get("config") or {}, []
    out += [("E", e) for e in c.get("Env") or []]
    out += [("W", c["WorkingDir"])] if c.get("WorkingDir") else []
    out += [("U", c["User"])] if c.get("User") else []
    out += [("N", a) for a in c.get("Entrypoint") or []]
    out += [("A", a) for a in c.get("Cmd") or []]
    out += [("G", str(signal_number(c["StopSignal"])))] if c.get("StopSignal") else []
    return b"".join(t.encode() + s.encode() + b"\0" for t, s in out)


def finish(nodes, out, cold, name):
    """Writes the cold files and all metadata after the hot files. Returns where the hot files end."""
    hot = out.blk
    cold.f.seek(0)
    size = os.fstat(cold.f.fileno()).st_size
    if size:
        out.data(cold.f, size)
    write_erofs(nodes, out, name, hot)
    return hot


def main():
    args = [a for a in sys.argv[1:] if a not in ("--docker", "--registry")]
    if len(args) != 2:
        sys.exit(__doc__)
    ref, outdir = args
    os.makedirs(os.path.dirname(os.path.abspath(outdir)), exist_ok=True)
    tmp = tempfile.mkdtemp(prefix=".import-", dir=os.path.dirname(os.path.abspath(outdir)))
    try:
        config, layers = from_docker(ref, tmp) if "--docker" in sys.argv or "--registry" not in sys.argv and docker_has(ref) else Registry(ref).fetch(tmp)
        if config.get("architecture") != "arm64":
            raise ImportFailed(f"image is for {config.get('architecture')}, and flick runs arm64 only")
        part = os.path.join(tmp, "rootfs.erofs")
        with open(part, "w+b") as f, open(os.path.join(tmp, "cold"), "w+b") as rest:
            out, cold = Writer(f, 1), Writer(rest, 0)
            nodes = merge(layers, out, cold)
            hot = finish(nodes, out, cold, ref)
            if os.environ.get("FLICK_PYC") != "0":
                with open(os.path.join(tmp, "spec"), "wb") as s:
                    s.write(b"H0\0")
                f.flush()
                try:
                    compiled = compile_python(nodes, tmp)
                except (OSError, ValueError, subprocess.SubprocessError) as e:
                    print(f"flick: {ref} works, but its Python modules could not be compiled ahead of time ({type(e).__name__})", file=sys.stderr)
                    compiled = []
                if compiled:
                    out.blk = hot
                    for module, path, code in compiled:
                        src = nodes[module]
                        nodes.setdefault(path.rpartition("/")[0], Node(stat.S_IFDIR | 0o755, src.uid, src.gid, src.mtime))
                        n = nodes[path] = Node(stat.S_IFREG | 0o644, src.uid, src.gid, src.mtime)
                        n.size, n.blk = len(code), out.data(io.BytesIO(code), len(code))
                    hot = finish(nodes, out, cold, ref)
        os.makedirs(outdir, exist_ok=True)
        with open(os.path.join(outdir, "spec"), "wb") as f:
            f.write(spec(config) + b"H%d\0" % min(hot * BLOCK, HOT_MAX))
        # A snapshot only works with the exact image it was made from.
        for old in glob.glob(os.path.join(glob.escape(outdir), "*.snap")):
            os.remove(old)
        os.rename(part, os.path.join(outdir, "rootfs.erofs"))
        print(f"{ref}: {len(nodes)} files, {os.path.getsize(os.path.join(outdir, 'rootfs.erofs')) >> 20} MB", file=sys.stderr)
    except (ImportFailed, OSError) as e:
        sys.exit(f"flick: cannot import {ref}: {e}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
