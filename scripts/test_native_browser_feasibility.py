"""Manual Windows probe; set NEVE_TEST_HEADLESS_SHELL_DIR to a trusted test browser directory."""
import ctypes as c
from contextlib import closing, ExitStack
from ctypes import wintypes as w
import os
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

if sys.platform != "win32":
    if __name__ == "__main__":
        sys.exit("Windows only")
    import pytest
    pytest.skip("Windows only", allow_module_level=True)

import win32api
import win32event
import win32job
import win32process
import win32pipe
import win32security as sec


ROOT = Path(__file__).resolve().parents[1]
HTML = """<!doctype html><p id="result"></p><script>
const gl = document.createElement("canvas").getContext("webgl");
if (gl) {
  gl.clearColor(1,0,0,1); gl.clear(gl.COLOR_BUFFER_BIT);
  const pixel = new Uint8Array(4);
  gl.readPixels(0,0,1,1,gl.RGBA,gl.UNSIGNED_BYTE,pixel);
  result.textContent = String(pixel);
}
console.error("NEVE_PIXEL=" + result.textContent);
</script>"""

P = c.c_void_p
D = w.DWORD
class Startup(c.Structure):
    _fields_ = [("cb", D), ("reserved", P), ("desktop", P), ("title", P),
                ("dimensions", D * 7), ("flags", D), ("show", w.WORD),
                ("size", w.WORD), ("reserved2", P), ("handles", P * 3)]

class Extended(c.Structure):
    _fields_ = [("si", Startup), ("attrs", P)]

class Caps(c.Structure):
    _fields_ = [("sid", P), ("capabilities", P), ("count", D), ("reserved", D)]

class Process(c.Structure):
    _fields_ = [("process", P), ("thread", P), ("pid", D), ("tid", D)]

k = c.WinDLL("kernel32", use_last_error=True)
adv = c.WinDLL("advapi32", use_last_error=True)
u = c.WinDLL("userenv", use_last_error=True)

def api(dll, name, ret, *args):
    f = getattr(dll, name)
    f.restype, f.argtypes = ret, args
    return f

init = api(k, "InitializeProcThreadAttributeList", w.BOOL, P, D, D, c.POINTER(c.c_size_t))
update = api(k, "UpdateProcThreadAttribute", w.BOOL, P, D, c.c_size_t, P, c.c_size_t, P, P)
delete_attrs = api(k, "DeleteProcThreadAttributeList", None, P)
create = api(k, "CreateProcessW", w.BOOL, w.LPCWSTR, w.LPWSTR, P, P, w.BOOL, D, P, w.LPCWSTR, P, P)
free_sid = api(adv, "FreeSid", P, P)
profile = api(u, "CreateAppContainerProfile", c.c_long, w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, P, D, c.POINTER(P))
delete_profile = api(u, "DeleteAppContainerProfile", c.c_long, w.LPCWSTR)
token_info = api(adv, "GetTokenInformation", w.BOOL, P, D, P, D, c.POINTER(D))

def check(value):
    if not value:
        raise c.WinError(c.get_last_error())

def hr(code):
    if code:
        raise OSError(f"profile HRESULT 0x{code & 0xffffffff:08x}")

def acl(path, *args):
    subprocess.run(["icacls", str(path), *args], check=True, capture_output=True)

def environment(work):
    return {**{k: os.environ[k] for k in ("SystemRoot", "WINDIR")},
            **dict.fromkeys(("TMP", "TEMP", "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA"), str(work))}

def token_number(token, info_class):
    value, size = D(), D()
    check(token_info(int(token), info_class, c.byref(value), 4, c.byref(size)))
    return value.value

def check_page(reader, writer, page):
    import msvcrt
    pending = b""
    seq = 0
    def call(method, params=None, session=None):
        nonlocal pending, seq
        seq += 1
        msg = dict(id=seq, method=method, params=params or {})
        if session:
            msg["sessionId"] = session
        writer.write(json.dumps(msg).encode() + b"\0")
        until = time.monotonic() + 15
        while time.monotonic() < until:
            while b"\0" in pending:
                chunk, pending = pending.split(b"\0", 1)
                event = json.loads(chunk)
                if event.get("id") == seq:
                    if "error" in event:
                        raise RuntimeError(event["error"])
                    return event["result"]
            _, available, _ = win32pipe.PeekNamedPipe(msvcrt.get_osfhandle(reader.fileno()), 0)
            if available:
                pending += reader.read(min(available, 65536))
            else:
                time.sleep(.04)
        raise TimeoutError(method)
    print("CDP:", call("Browser.getVersion")["product"], flush=True)
    target = call("Target.createTarget", {"url": "about:blank"})["targetId"]
    session = call("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
    call("Page.navigate", {"url": page}, session)
    for _ in range(30):
        result = call("Runtime.evaluate", {"expression": "document.querySelector('#result')?.textContent",
                                           "returnByValue": True}, session)
        if result["result"].get("value") == "255,0,0,255":
            return "verified WebGL pixel"
        time.sleep(.1)
    return "no verified WebGL pixel"

def launch(argv, work, sid, lpac):
    import msvcrt
    size = c.c_size_t()
    n = 1 + int(lpac is not None) + int(bool(lpac))
    init(None, n, 0, c.byref(size))
    attrs = c.create_string_buffer(size.value)
    check(init(attrs, n, 0, c.byref(size)))
    try:
        cap = Caps(sid, None, 0, 0)
        if lpac is not None:
            check(update(attrs, 0, 0x20009, c.byref(cap), c.sizeof(cap), None, None))
        if lpac:
            optout = D(1)
            check(update(attrs, 0, 0x2000f, c.byref(optout), 4, None, None))
        with ExitStack() as stack, open(os.devnull, "rb") as inp, (work / "output").open("wb") as out:
            children = []
            for _ in range(2):
                r, wr = os.pipe()
                children.extend([stack.enter_context(os.fdopen(r, "rb", 0)), stack.enter_context(os.fdopen(wr, "wb", 0))])
            cin, writer, reader, cout = children
            fds = [msvcrt.get_osfhandle(f.fileno()) for f in (inp, out)]
            channels = [msvcrt.get_osfhandle(f.fileno()) for f in (cin, cout)]
            for handle in fds + channels:
                os.set_handle_inheritable(handle, True)
            handles = (P * 4)(*fds, *channels)
            check(update(attrs, 0, 0x20002, handles, c.sizeof(handles), None, None))
            si, pi = Extended(), Process()
            si.si.cb, si.si.flags = c.sizeof(si), 0x100
            si.si.handles[:] = [*fds, fds[1]]
            si.attrs = c.addressof(attrs)
            env = c.create_unicode_buffer("\0".join(f"{k}={v}" for k,v in sorted(environment(work).items())) + "\0")
            flags = 0x08000000 | 0x80000 | 0x400 | 4  # no console, extended startup, unicode, suspended
            job = win32job.CreateJobObject(None, "")
            kind = win32job.JobObjectExtendedLimitInformation
            limits = win32job.QueryInformationJobObject(job, kind)
            limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(job, kind, limits)
            cmd = c.create_unicode_buffer(subprocess.list2cmdline(list(map(str, [
                *argv[:-1], "--remote-debugging-pipe", "--remote-debugging-io-pipes=%s,%s" % tuple(channels), "about:blank"]))))
            check(create(str(argv[0]), cmd, None, None, True, flags, env, str(work), c.byref(si), c.byref(pi)))
            try:
                win32job.AssignProcessToJobObject(job, pi.process)
                with closing(sec.OpenProcessToken(pi.process, 8)) as token:
                    if token_number(token, 29) != int(lpac is not None):
                        raise RuntimeError("unexpected AppContainer token state")
                    # TOKEN_GROUPS starts with the capability count.
                    buf, used = c.create_string_buffer(4096), D()
                    check(token_info(int(token), 30, buf, len(buf), c.byref(used)))
                    if D.from_buffer(buf).value != 0:
                        raise RuntimeError("unexpected capabilities")
                win32process.ResumeThread(pi.thread)
                cin.close()
                cout.close()
                try:
                    return check_page(reader, writer, argv[-1])
                except (OSError, RuntimeError) as exc:
                    return f"{exc}; process status 0x{win32process.GetExitCodeProcess(pi.process):08x}"
            finally:
                if win32event.WaitForSingleObject(pi.process, 0):
                    win32api.TerminateProcess(pi.process, 1)
                job.Close()
                win32event.WaitForSingleObject(pi.process, 5000)
                win32api.CloseHandle(pi.thread)
                win32api.CloseHandle(pi.process)
    finally:
        delete_attrs(attrs)

def probe():
    supplied = os.environ.get("NEVE_TEST_HEADLESS_SHELL_DIR")
    if not supplied or not (Path(supplied) / "headless_shell.exe").is_file():
        raise SystemExit("Set NEVE_TEST_HEADLESS_SHELL_DIR to a directory containing headless_shell.exe")
    bundle = Path(supplied).resolve(strict=True)
    name, sid = "NeveProbe." + uuid.uuid4().hex, P()
    with tempfile.TemporaryDirectory(prefix="neve-browser-probe-") as scratch, tempfile.TemporaryDirectory(
            prefix="native-browser-probe-", dir=ROOT / "backend/project_agent") as tmp:
        root = Path(tmp)
        hr(profile(name, name, name, None, 0, c.byref(sid)))
        try:
            text_sid = sec.ConvertSidToStringSid(sec.SID(c.string_at(sid, 8 + 4 * c.c_ubyte.from_address(sid.value+1).value)))
            grant = "*" + text_sid
            acl(root, "/grant", grant + ":(OI)(CI)RX")
            binary = Path(shutil.copytree(bundle, root / "bin")) / "headless_shell.exe"
            page = root / "fixed.html"
            page.write_text(HTML, encoding="ascii")
            results = {}
            for label in ("installed-control", "staged-control", "LPAC", "AppContainer"):
                work = Path(scratch) / label
                work.mkdir()
                isolated = label in ("LPAC", "AppContainer")
                executable = bundle / binary.name if label == "installed-control" else binary
                argv = [executable, "--headless", "--no-first-run", "--disable-background-networking",
                        "--enable-logging", "--log-file=" + str(work / "chrome.log"),
                        "--user-data-dir=" + str(work / "user"), page.as_uri()]
                if isolated:
                    acl(work, "/grant", grant + ":(OI)(CI)M")
                    acl(work, "/setintegritylevel", "(OI)(CI)L")
                code = launch(argv, work, sid, (label == "LPAC") if isolated else None)
                data = (work / "output").read_bytes()
                if (work / "chrome.log").is_file():
                    data += (work / "chrome.log").read_bytes()[-2500:]
                rendered = code == "verified WebGL pixel"
                results[label] = rendered
                print(f"{label}: {code}, output bytes={len(data)}", flush=True)
                if not rendered:
                    print(data.decode(errors="replace")[:1800], flush=True)
            return results["installed-control"] and (results["LPAC"] or results["AppContainer"])
        finally:
            free_sid(sid)
            hr(delete_profile(name))

if __name__ == "__main__":
    with closing(sec.OpenProcessToken(win32api.GetCurrentProcess(), 8)) as t:
        if sec.GetTokenInformation(t, sec.TokenElevation):
            if "--filtered" in sys.argv:
                sys.exit("could not obtain non-elevated test token")
            with closing(sec.OpenProcessToken(win32api.GetCurrentProcess(), 0xf01ff)) as full, closing(sec.CreateRestrictedToken(full, 4, [], [], [])) as reduced:
                sec.SetTokenInformation(reduced, sec.TokenIntegrityLevel, (sec.ConvertStringSidToSid("S-1-16-8192"), 32))
                # This built-in Administrator's default DACL omits its own user SID.
                # Give the disposable token ownership access to objects it creates (e.g. stdio pipes).
                dacl = sec.GetTokenInformation(reduced, sec.TokenDefaultDacl)
                dacl.AddAccessAllowedAce(sec.ACL_REVISION, 0x10000000, sec.GetTokenInformation(reduced, sec.TokenUser)[0])
                sec.SetTokenInformation(reduced, sec.TokenDefaultDacl, dacl)
                cmd = subprocess.list2cmdline([sys.executable, "-u", __file__, "--filtered"])
                p, thread, _, _ = win32process.CreateProcessAsUser(reduced, None, cmd, None, None, True, 0,
                                                                    None, str(ROOT), win32process.STARTUPINFO())
                thread.Close()
                win32event.WaitForSingleObject(p, win32event.INFINITE)
                sys.exit(win32process.GetExitCodeProcess(p))
        il = sec.ConvertSidToStringSid(sec.GetTokenInformation(t, sec.TokenIntegrityLevel)[0])
        if il != "S-1-16-8192":
            sys.exit("expected medium integrity, got " + il)
    print("Testing with non-elevated medium-integrity token.", flush=True)
    sys.exit(0 if probe() else 1)
