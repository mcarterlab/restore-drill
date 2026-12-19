"""AES-256-CBC at rest for archives that leave the process.

Two things this module is careful about, because they are the two ways a small
encryption wrapper goes wrong:

1. **The key never sits next to the data.** It defaults to ``~/.restore-drill/key``
   and is created with the narrowest permission the platform offers (ACL on
   Windows, 0600 on POSIX). Point it somewhere else with ``key=`` or the
   ``RESTORE_DRILL_KEY`` environment variable; keep it off the backup medium.

2. **CBC gives confidentiality, not integrity.** There is no MAC over the
   ciphertext, so a flipped byte may decrypt without complaint. The integrity
   gate is the archive digest recorded in the manifest at snapshot time — see
   ``snapshot.py`` and the first check in ``verify.py``. Do not use this module as
   proof that a file was not tampered with.

The only dependency is the `openssl` command-line tool, which ships with Git for
Windows, macOS and essentially every Linux distribution.
"""
import hashlib
import hmac as _hmac
import os
import secrets
import shutil
import subprocess

ITERATIONS = 200000
KEY_ENV = "RESTORE_DRILL_KEY"
CREATE_NO_WINDOW = 0x08000000

# Native openssl on Windows is not the MSYS one; try the absolute paths Git ships
# before falling back to PATH, because a MSYS shell's `openssl` cannot read MSYS
# /tmp paths that a native Python passes it.
_WINDOWS_OPENSSL = [
    r"C:\Program Files\Git\mingw64\bin\openssl.exe",
    r"C:\Program Files\Git\usr\bin\openssl.exe",
    r"C:\Program Files (x86)\Git\mingw64\bin\openssl.exe",
]

def openssl_path():
    """Absolute path to an openssl binary, or raise."""
    if os.name == "nt":
        for p in _WINDOWS_OPENSSL:
            if os.path.exists(p):
                return p
    p = shutil.which("openssl")
    if p:
        return p
    raise RuntimeError("openssl not found on PATH - cannot encrypt or decrypt")

def key_path(path=None):
    return path or os.environ.get(KEY_ENV) or os.path.join(
        os.path.expanduser("~"), ".restore-drill", "key")

def ensure_key(path=None):
    """Return the key file path, creating a 256-bit key and locking it down once."""
    p = key_path(path)
    d = os.path.dirname(os.path.abspath(p))
    if d:
        os.makedirs(d, exist_ok=True)
    if not os.path.exists(p):
        with open(p, "w", encoding="utf-8") as f:
            f.write(secrets.token_hex(32))
        _restrict(p)
    return p

def _restrict(p):
    """Owner-only permissions. Best effort, never fatal."""
    try:
        if os.name == "nt":
            user = os.environ.get("USERNAME") or os.environ.get("USER")
            subprocess.run(["icacls", p, "/inheritance:r", "/grant:r", "%s:F" % user],
                           capture_output=True,
                           creationflags=CREATE_NO_WINDOW)
        else:
            os.chmod(p, 0o600)
    except Exception:
        pass

def key_bytes(key=None):
    """The key file's contents as bytes. Read, never printed."""
    with open(ensure_key(key), "rb") as f:
        return f.read().strip()


def mac_bytes(data, key=None):
    """HMAC-SHA256 of `data` under the backup key, as hex.

    This is what closes the manifest's trust hole: the digest that says "the archive
    has not changed" can no longer be rewritten by whoever can write the backup
    medium, because producing a matching tag requires the key, and the key lives off
    the medium. It is symmetric, so it authenticates to the key holder - it is not a
    public signature and does not prove the archive to a third party.
    """
    return _hmac.new(key_bytes(key), data, hashlib.sha256).hexdigest()


def mac_file(path, key=None):
    """HMAC-SHA256 of a file's bytes, as hex."""
    with open(path, "rb") as f:
        return mac_bytes(f.read(), key)


def _run(args):
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = CREATE_NO_WINDOW
    r = subprocess.run([openssl_path()] + args, capture_output=True, text=True, **kw)
    if r.returncode != 0:
        raise RuntimeError("openssl failed: %s" % (r.stderr or r.stdout or "").strip()[:200])

def encrypt_file(src, dst, key=None):
    """AES-256-CBC (PBKDF2, 200k iterations, random salt) src -> dst."""
    k = ensure_key(key)
    _run(["enc", "-aes-256-cbc", "-pbkdf2", "-iter", str(ITERATIONS), "-salt",
          "-in", src, "-out", dst, "-pass", "file:" + k])

def decrypt_file(src, dst, key=None):
    """Inverse of encrypt_file. Wrong key, or a truncated file, raises."""
    k = ensure_key(key)
    _run(["enc", "-d", "-aes-256-cbc", "-pbkdf2", "-iter", str(ITERATIONS),
          "-in", src, "-out", dst, "-pass", "file:" + k])

def main(argv=None):
    import sys
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 3 or argv[0] not in ("encrypt", "decrypt"):
        print("usage: python -m restore_drill.crypto encrypt|decrypt <in> <out>")
        return 2
    (encrypt_file if argv[0] == "encrypt" else decrypt_file)(argv[1], argv[2])
    print("ok")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
