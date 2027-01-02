# ╔══════════════════════════════════════════════════════════════════════╗
# ║   TAMIZHAN MOVIES — ULTRA DOWNLOADER + AUTO-FIX  v9.9                ║
# ║   Menu [1] Download→Fix→Upload  [2] Direct ZIP  [3] GDrive ZIP       ║
# ║   [4] GDrive Clone→Remux→Patch  [5] Folder/File Auto-Fix             ║
# ║   [6] Manual Edit Tracks→Remux→Upload  [7] One-time Google login     ║
# ║   v9.9: Drive refuses a download? public link, then the v9.3 login   ║
# ╚══════════════════════════════════════════════════════════════════════╝

import base64
import copy
import getpass
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlencode, urlparse

import requests


# ══════════════════════════════════════════════════════════════════════
#  GOOGLE DRIVE LOGIN  (saved login, or the normal mount popup)
# ══════════════════════════════════════════════════════════════════════
# One-time login: these three values live in Colab Secrets (key icon on the
# left), never in this file. Create the last one with menu [7].
_SECRET_NAMES = ("GD_CLIENT_ID", "GD_CLIENT_SECRET", "GD_REFRESH_TOKEN")
_OAUTH_SCOPE  = "https://www.googleapis.com/auth/drive"
_SAVED_LOGIN  = None            # (id, secret, refresh token) once it works
_SAVED_TOKEN  = ["", 0.0]       # [access token, use until]
_SAVED_LOCK   = threading.Lock()
_SECRET_ERR   = {}              # secret name → why it could not be read


def _secret(name):
    """Read one Colab Secret. Returns "" on failure (reason in _SECRET_ERR)."""
    _SECRET_ERR.pop(name, None)
    try:
        from google.colab import userdata
        value = (userdata.get(name) or "").strip()
        if not value:
            _SECRET_ERR[name] = "is empty"
        return value
    except Exception as e:
        kind = type(e).__name__
        _SECRET_ERR[name] = {
            "SecretNotFoundError": "is missing — add it in Colab Secrets (🔑)",
            "NotebookAccessError": "is blocked — turn on 'Notebook access' for it",
        }.get(kind, f"could not be read ({kind})")
        return ""


def _saved_login_token(login, force=False):
    """Access token from the saved login (reused until shortly before expiry)."""
    with _SAVED_LOCK:
        if _SAVED_TOKEN[0] and not force and time.time() < _SAVED_TOKEN[1]:
            return _SAVED_TOKEN[0]
        err = ""
        permanent = False
        for attempt in range(3):
            if attempt:
                time.sleep(attempt * 2)
            try:
                r = requests.post(
                    "https://oauth2.googleapis.com/token",
                    data={"client_id": login[0], "client_secret": login[1],
                          "refresh_token": login[2], "grant_type": "refresh_token"},
                    timeout=20,
                )
                data = r.json()
            except requests.RequestException as e:
                err = f"network problem ({type(e).__name__})"
                permanent = False
                continue
            except ValueError:
                err = f"invalid answer from Google (HTTP {r.status_code})"
                permanent = not (r.status_code == 429 or r.status_code >= 500)
                if not permanent:
                    continue
                break
            if r.status_code == 200 and data.get("access_token"):
                _SAVED_TOKEN[0] = data["access_token"]
                _SAVED_TOKEN[1] = time.time() + int(data.get("expires_in", 3600)) - 600
                return _SAVED_TOKEN[0]
            err = data.get("error", f"HTTP {r.status_code}")
            permanent = not (
                r.status_code == 429 or r.status_code >= 500
                or err in ("temporarily_unavailable", "rate_limit_exceeded")
            )
            if permanent:
                break
        if err == "invalid_grant":
            err = "login expired or was removed — run menu [7] again"
            permanent = True
        elif err == "invalid_client":
            err = ("OAuth client ID/secret is wrong — check "
                   "GD_CLIENT_ID and GD_CLIENT_SECRET")
            permanent = True
        raise _SavedLoginError(f"saved Google login failed: {err}", permanent)


class _SavedLoginError(RuntimeError):
    """A saved-login error. permanent=True: retrying cannot help."""

    def __init__(self, message, permanent=False):
        super().__init__(message)
        self.permanent = permanent


def _activate_saved_login(login):
    """Test the saved login against Drive and switch it on.

    Returns:
      "ready"   -- Drive answered and the saved login is active.
      "offline" -- a temporary problem (network/5xx); keep trying silently.
      "invalid" -- the login cannot be used; the normal popups take over.
    """
    global _SAVED_LOGIN
    try:
        tok = _saved_login_token(login, force=True)
    except _SavedLoginError as e:
        print(f"⚠ {e}")
        if not e.permanent:
            # Keep the login: the next Drive call retries it silently.
            _SAVED_LOGIN = login
            return "offline"
        return "invalid"

    problem = ""
    for attempt in range(3):
        if attempt:
            time.sleep(attempt * 2)
        try:
            r = requests.get(
                "https://www.googleapis.com/drive/v3/files",
                params={"pageSize": "1", "fields": "files(id)"},
                headers={"Authorization": f"Bearer {tok}"}, timeout=20,
            )
        except requests.RequestException as e:
            problem = f"Drive check network problem ({type(e).__name__})"
            continue
        if r.status_code == 200:
            _SAVED_LOGIN = login
            return "ready"
        if r.status_code == 429 or r.status_code >= 500:
            problem = f"Drive answered temporary HTTP {r.status_code}"
            continue
        hint = (" — is the Google Drive API enabled in your Cloud project?"
                if r.status_code == 403 else "")
        print(f"⚠ Drive answered HTTP {r.status_code}{hint}")
        return "invalid"
    print(f"⚠ {problem} — saved login will retry automatically; no popup.")
    _SAVED_LOGIN = login
    return "offline"


_login = tuple(_secret(n) for n in _SECRET_NAMES)
_state = _activate_saved_login(_login) if all(_login) else "invalid"
if _state == "ready":
    print("✅ Google Drive connected with your saved login — no popup needed.")
elif _state == "offline":
    print("⏳ Google could not be reached — your saved login is tried again when needed.")
else:
    try:
        from google.colab import drive as _drv
        if not os.path.ismount("/content/drive"):
            _drv.mount("/content/drive")
        else:
            print("✅ Drive already mounted.")
    except Exception as _e:
        print(f"⚠ Drive mount skipped: {_e}")


# ══════════════════════════════════════════════════════════════════════
#  CONFIGURATION
# ══════════════════════════════════════════════════════════════════════
# Uploads go to this folder in the SHARED drive, never to My Drive. It is found by
# its name; GD_FOLDER_ID in Colab Secrets (folder link or ID) picks it exactly.
FOLDER       = "Tamizhan Movies"
LANG_ORDER   = ["tam", "tel", "mal", "kan", "hin", "eng", "kor", "und"]
THREADS      = 32
STREAM_CONNS = 8
MAX_RETRY    = 3
TIMEOUT      = (10, 300)

DL_HEADERS = {
    "Accept-Encoding": "identity",   # files must arrive byte-for-byte
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0 Safari/537.36"
    )
}

# Shared HTTP session with connection pooling
_SESSION = requests.Session()
_SESSION.headers.update(DL_HEADERS)
_adapter = requests.adapters.HTTPAdapter(
    pool_connections=64, pool_maxsize=64, max_retries=0
)
_SESSION.mount("http://",  _adapter)
_SESSION.mount("https://", _adapter)


# ══════════════════════════════════════════════════════════════════════
#  ANSI COLOUR CODES
# ══════════════════════════════════════════════════════════════════════
G = "\033[92m"   # Green
Y = "\033[93m"   # Yellow
R = "\033[91m"   # Red
C = "\033[96m"   # Cyan
W = "\033[97m"   # White
D = "\033[2m"    # Dim
M = "\033[95m"   # Magenta
B = "\033[94m"   # Blue
X = "\033[0m"    # Reset


# ══════════════════════════════════════════════════════════════════════
#  UTILITY FUNCTIONS
# ══════════════════════════════════════════════════════════════════════
def _input(prompt=""):
    """input() without colour codes: Colab shows them as strange text."""
    return input(re.sub(r"\033\[\d*m", "", prompt))


def _free_path(path):
    """Return path, or "name (2).ext", "name (3).ext"... if it already exists."""
    path    = Path(path)
    n, cand = 1, path
    while cand.exists():
        n   += 1
        cand = path.with_name(f"{path.stem} ({n}){path.suffix}")
    return cand


def _keep_failed(local, name):
    """Move a file that could not be uploaded to a safe place; returns its path."""
    folder = Path("/content/failed_uploads")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        return Path(local).replace(_free_path(folder / _safe_local(name)))
    except OSError:
        return Path(local)


def _fmt_size(b):
    """Format bytes into a human-readable string."""
    for unit in ("B", "KB", "MB", "GB"):
        if b < 1024:
            return f"{b:.1f} {unit}"
        b /= 1024
    return f"{b:.1f} TB"


def _fmt_eta(seconds):
    """Format seconds into HH:MM:SS or MM:SS string."""
    if seconds <= 0 or seconds > 86400:
        return "--:--"
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _lang_pri(lang):
    """Return sort priority for a language code (lower = higher priority)."""
    try:
        return LANG_ORDER.index(lang.lower().strip())
    except ValueError:
        return len(LANG_ORDER)


def _is_local(fp):
    """True for files on the Colab disk, False for the mounted Google Drive."""
    fp = Path(fp).resolve()
    return fp.is_relative_to("/content") and not fp.is_relative_to("/content/drive")


def _rm_local(fp):
    """Delete a temporary file, but never anything on the mounted Drive."""
    if _is_local(fp):
        Path(fp).unlink(missing_ok=True)


def _safe_local(name):
    """Turn a Drive item name into a safe single local file/folder name."""
    name = re.sub(r'[/\\\x00-\x1f]', "_", name).strip()
    if name in ("", ".", ".."):
        return "unnamed"
    ext  = Path(name).suffix
    if len(ext.encode()) > 10:
        ext = ""
    stem = name[:len(name) - len(ext)] if ext else name
    return stem.encode()[:200].decode("utf-8", "ignore") + ext


def _video_name(name):
    """Safe local name that always has a video extension (tools need one)."""
    name = _safe_local(name)
    known = {".mkv", ".mp4", ".avi", ".mov", ".ts", ".m4v", ".webm", ".mpeg", ".mpg"}
    return name if Path(name).suffix.lower() in known else name + ".mkv"


def _q(text):
    """Escape a value for a Drive search query (names with ' or \\)."""
    return text.replace("\\", "\\\\").replace("'", "\\'")


# Language normalisation map — ISO 639-2 three-letter codes
_LANG_NORM = {
    "tamil": "tam",      "ta": "tam",
    "telugu": "tel",     "te": "tel",
    "hindi": "hin",      "hi": "hin",
    "malayalam": "mal",  "ml": "mal",
    "kannada": "kan",    "kn": "kan",
    "english": "eng",    "en": "eng",
    "bengali": "ben",    "bn": "ben",
    "marathi": "mar",    "mr": "mar",
    "punjabi": "pan",    "pa": "pan",
    "gujarati": "guj",   "gu": "guj",
    "odia": "ori",       "or": "ori",
    "urdu": "urd",       "ur": "urd",
    "nepali": "nep",     "ne": "nep",
    "japanese": "jpn",   "ja": "jpn",
    "chinese": "chi",    "zh": "chi",
    "korean": "kor",     "ko": "kor",
    "french": "fre",     "fr": "fre",
    "spanish": "spa",    "es": "spa",
    "german": "ger",     "de": "ger",
    "portuguese": "por", "pt": "por",
    "russian": "rus",    "ru": "rus",
    "arabic": "ara",     "ar": "ara",
    "thai": "tha",       "th": "tha",
    "indonesian": "ind", "id": "ind",
    "malay": "may",      "ms": "may",
    "italian": "ita",    "it": "ita",
    "polish": "pol",     "pl": "pol",
    "turkish": "tur",    "tr": "tur",
    "vietnamese": "vie", "vi": "vie",
    "dutch": "dut",      "nl": "dut",
    "sinhala": "sin",    "si": "sin",
    "undetermined": "und",
    "unknown": "und",
    "none": "und",
}


def _norm_lang(lang):
    """Normalise any language string to a 3-letter ISO code."""
    if not lang:
        return "und"
    key = re.split(r"[-_]", lang.lower().strip())[0]   # "ta-IN" → "ta"
    # Already a valid 3-letter code?
    if len(key) == 3 and key.isalpha():
        return key
    # Unknown 2-letter codes stay as they are, so they are not mistaken for
    # an untagged track.
    return _LANG_NORM.get(key, key if len(key) == 2 and key.isalpha() else "und")


# Languages we keep in BOTH audio-sort and subtitle tracks.
# Subtitle tracks whose language is NOT in this set are dropped, except
# untagged ones ("und"): they may well be Tamil/English, so they are kept.
_KEEP_LANGS = {"tam", "tel", "mal", "kan", "hin", "eng", "kor"}


def _filter_subs(subs):
    """Keep only subtitle tracks whose language is in the priority set or unknown."""
    return [s for s in subs if s.get("language", "und") in _KEEP_LANGS | {"und"}]


# Human-readable display names for track title metadata.
# Media players show the track's title tag; using a proper name avoids
# players falling back to "Track N" when the tag is blank.
_LANG_DISPLAY = {
    "tam": "Tamil",
    "tel": "Telugu",
    "mal": "Malayalam",
    "kan": "Kannada",
    "hin": "Hindi",
    "eng": "English",
    "kor": "Korean",
    "ben": "Bengali",
    "mar": "Marathi",
    "pan": "Punjabi",
    "guj": "Gujarati",
    "ori": "Odia",
    "urd": "Urdu",
    "nep": "Nepali",
    "jpn": "Japanese",
    "chi": "Chinese",
    "fre": "French",
    "spa": "Spanish",
    "ger": "German",
    "por": "Portuguese",
    "rus": "Russian",
    "ara": "Arabic",
    "tha": "Thai",
    "ind": "Indonesian",
    "may": "Malay",
    "und": "Unknown",
}


def _lang_display(lang_code):
    """Return a human-readable name for a 3-letter ISO language code."""
    return _LANG_DISPLAY.get(lang_code.lower().strip(), lang_code.upper())


def _prompt_und_langs(audio_tracks):
    """
    For any audio track whose language is 'und', ask the user to enter
    the correct 3-letter ISO code (e.g. tam, tel, hin).
    Modifies the track dicts in-place; returns True if any were changed.
    """
    und_tracks = [t for t in audio_tracks if t.get("language", "und") == "und"]
    if not und_tracks:
        return False

    print(f"\n  {Y}⚠ {len(und_tracks)} audio track(s) with unknown language (und):{X}")
    changed = False
    for t in und_tracks:
        idx   = t.get("idx", "?")
        title = t.get("title") or f"Track idx {idx}"
        print(f"  {C}Track idx {idx}{X}  title: {Y}{title}{X}")
        while True:
            try:
                raw = _input(
                    "    Enter language code (tam/tel/mal/kan/hin/eng/kor/…)"
                    " or blank to keep 'und': "
                ).strip().lower()
            except (EOFError, KeyboardInterrupt):
                raw = ""
            if not raw:
                print(f"    {D}Kept as 'und'{X}")
                break
            if len(raw) == 3 and raw.isalpha():
                t["language"] = raw
                print(f"    {G}✔ Set to '{raw}' ({_lang_display(raw)}){X}")
                changed = True
                break
            print(f"    {R}Invalid — must be a 3-letter code (e.g. tam, tel, hin){X}")
    return changed


def _clean_site_prefix(name):
    """
    Strip leading site-name prefixes like 'www.example.com - '.
    Without "www." only common web endings count, so that titles such as
    "Mr.Robot - S01E01" keep their name.
    """
    cleaned = re.sub(
        r'^(?:www\.[a-z0-9_-]+\.[a-z]{2,6}'
        r'|[a-z0-9_-]+\.(?:com|net|org|info|biz|xyz|site|online))[\s_-]+',
        '', name, flags=re.IGNORECASE,
    ).strip(" -_")
    return cleaned if cleaned else name


def _clean_filename(name):
    """Remove site prefix from a full filename, preserving extension."""
    ext  = Path(name).suffix
    stem = _clean_site_prefix(Path(name).stem)
    return (stem + ext).strip() if stem else name


def _safe_name(url):
    """
    Derive a safe, filesystem-friendly filename from a URL.
    Falls back to an MD5-based name if the URL path is ambiguous.
    Caps total filename length at 200 characters.
    """
    parsed = urlparse(url)

    # Google CDN URLs have no meaningful path component
    if "googleusercontent.com" in parsed.netloc:
        return f"google_cdn_{hashlib.md5(url.encode()).hexdigest()[:16]}.mkv"

    try:
        name = Path(unquote(parsed.path)).name
    except Exception:
        name = ""

    name = re.sub(r'[/:*?"<>|]', "_", name).strip(". ")

    if not name or len(name) < 4:
        name = f"download_{hashlib.md5(url.encode()).hexdigest()[:16]}.mkv"

    ext  = Path(name).suffix.lower()
    stem = _clean_site_prefix(Path(name).stem)
    name = (stem + ext) if stem else name

    # Ensure a known media / archive extension
    _PRESERVE = {
        ".zip", ".rar", ".7z", ".tar", ".gz",
        ".mkv", ".mp4", ".avi", ".mov", ".ts", ".m4v", ".webm",
    }
    if Path(name).suffix.lower() not in _PRESERVE:
        name += ".mkv"

    # Enforce 200-char cap
    ext  = Path(name).suffix.lower()
    stem = Path(name).stem
    max_bytes = 200 - len(ext.encode())
    stem_bytes = stem.encode("utf-8")
    if len(stem_bytes) > max_bytes:
        h    = hashlib.md5(url.encode()).hexdigest()[:8]
        stem = stem_bytes[:max_bytes - 9].decode("utf-8", "ignore").rstrip() + "_" + h

    return stem + ext


# ══════════════════════════════════════════════════════════════════════
#  LIVE PROGRESS BAR
# ══════════════════════════════════════════════════════════════════════
class LiveBar:
    """Thread-safe animated progress bar with speed and ETA display."""

    BAR_WIDTH = 28
    _running  = set()               # bars that are still drawing

    def __init__(self, total_bytes, label="", phase=""):
        self.total  = max(total_bytes, 1)
        self.label  = label[:26]
        self.phase  = phase
        self.done   = 0
        self._lock  = threading.Lock()
        self._t0    = time.time()
        self._lb    = 0
        self._lt    = time.time()
        self._spd   = 0.0
        self._alive = True
        self._note  = ("", 0.0)     # [text, show until]
        LiveBar._running.add(self)
        threading.Thread(target=self._loop, daemon=True).start()

    @classmethod
    def stop_all(cls):
        """Stop every bar that is still drawing (after Ctrl-C / "Stop")."""
        for bar in list(cls._running):
            with bar._lock:         # wait for a draw in progress
                bar._alive = False
            cls._running.discard(bar)

    def say(self, text, seconds=6):
        """Show a short message inside the bar; it goes away by itself."""
        self._note = (text, time.time() + seconds)

    def update(self, n):
        """Add n bytes to the completed count and refresh speed."""
        with self._lock:
            self.done += n
            now = time.time()
            dt  = now - self._lt
            if dt >= 0.25:
                self._spd = (self.done - self._lb) / dt
                self._lb  = self.done
                self._lt  = now

    def set_done(self, n):
        """Set the absolute number of completed bytes (resume / restart)."""
        with self._lock:
            self.done = self._lb = n
            self._lt  = time.time()

    def advance_to(self, n):
        """Move forward to n completed bytes, so speed and ETA are shown."""
        if n < self.done:
            self.set_done(n)
        else:
            self.update(n - self.done)

    def _loop(self):
        while self._alive:
            self._draw()
            time.sleep(0.2)

    def _draw(self):
        with self._lock:
            if not self._alive:
                return
            pct    = min(self.done / self.total, 1.0)
            filled = int(self.BAR_WIDTH * pct)
            bar    = f"{G}{'▣' * filled}{D}{'▢' * (self.BAR_WIDTH - filled)}{X}"
            spd    = self._spd
            spd_s  = f"{spd / 1_048_576:7.1f} MB/s" if spd > 0 else "    ?.? MB/s"
            eta    = (self.total - self.done) / spd if spd > 0 else 0
            ela    = int(time.time() - self._t0)
            ph     = f" {D}{self.phase}{X}" if self.phase else ""
            note, until = self._note
            tail   = (f"{Y}{note}{X}" if note and time.time() < until
                      else f"ETA {_fmt_eta(eta)}  {ela}s   ")
            sys.stdout.write(
                f"\r\033[K  {C}{self.label:<26}{X}{ph} [{bar}] "
                f"{pct * 100:5.1f}%  {_fmt_size(self.done)}/{_fmt_size(self.total)}  "
                f"{Y}{spd_s}{X}  {tail}"
            )
            sys.stdout.flush()

    def finish(self, ok=True):
        self._alive = False
        LiveBar._running.discard(self)
        time.sleep(0.25)
        ela = time.time() - self._t0
        avg = self.total / ela / 1_048_576 if ela else 0
        ph  = f" {D}{self.phase}{X}" if self.phase else ""
        st  = f"{G}✔ Done{X}" if ok else f"{R}✘ Failed{X}"
        sys.stdout.write(
            f"\r\033[K  {C}{self.label:<26}{X}{ph}  {st}  "
            f"{_fmt_size(self.total)}  avg {avg:.1f} MB/s  {int(ela)}s\n"
        )
        sys.stdout.flush()


# ══════════════════════════════════════════════════════════════════════
#  TOOL INSTALLATION  (mkvtoolnix, ffmpeg)
# ══════════════════════════════════════════════════════════════════════
_APT_UPDATED = False


def _apt_install(apt_pkg, timeout=300):
    """apt-get update (once) + install. Returns (ok, error_text)."""
    global _APT_UPDATED
    env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
    try:
        if not _APT_UPDATED:
            subprocess.run(["apt-get", "update", "-y", "-q"],
                           capture_output=True, text=True, timeout=timeout, env=env)
            _APT_UPDATED = True
        r = subprocess.run(
            ["apt-get", "install", "-y", "-q", "--no-install-recommends", apt_pkg],
            capture_output=True, text=True, timeout=timeout, env=env,
        )
        if r.returncode != 0:
            # retry once: fix broken/locked state
            subprocess.run(["apt-get", "-f", "install", "-y", "-q"],
                           capture_output=True, text=True, timeout=timeout, env=env)
            r = subprocess.run(
                ["apt-get", "install", "-y", "-q", "--no-install-recommends", apt_pkg],
                capture_output=True, text=True, timeout=timeout, env=env,
            )
        return r.returncode == 0, (r.stderr or r.stdout or "")[-400:]
    except Exception as e:
        return False, str(e)


def _install_tools():
    """Install mkvmerge and ffmpeg via apt if not already present. Returns True on success."""
    ok = True
    for pkg, apt_pkg in [("mkvmerge", "mkvtoolnix"), ("ffmpeg", "ffmpeg")]:
        if shutil.which(pkg):
            print(f"  {G}✔ {pkg} ready.{X}")
            continue
        print(f"  {Y}📦 Installing {pkg}...{X}", end="", flush=True)
        good, err = _apt_install(apt_pkg)
        if good and shutil.which(pkg):
            print(f"\r  {G}✔ {pkg} installed.        {X}")
        else:
            print(f"\r  {R}✘ {pkg} install failed.{X}")
            if err.strip():
                print(f"{D}{err.strip()}{X}")
            ok = False
    return ok


def _ensure_unzip():
    """Install unzip via apt if not already present."""
    if not shutil.which("unzip"):
        good, _ = _apt_install("unzip")
        print(f"  {G}✔ unzip ready.{X}" if good
              else f"  {R}✘ unzip install failed.{X}")


# ══════════════════════════════════════════════════════════════════════
#  GOOGLE AUTH + TOKEN
# ══════════════════════════════════════════════════════════════════════
_AUTH_DONE = False
_AUTH_LOCK = threading.Lock()


def _colab_auth():
    """Authenticate with Google once per session (thread-safe)."""
    global _AUTH_DONE
    with _AUTH_LOCK:
        if not _AUTH_DONE:
            try:
                from google.colab import auth as _ca
                _ca.authenticate_user()
                _AUTH_DONE = True
                print(f"  {G}✔ Google auth complete.{X}")
            except Exception as e:
                print(f"  {Y}⚠ Auth failed: {e}{X}")


def _token(force=False):
    """
    Return a Google access token: from the saved login if there is one,
    otherwise via the Colab popup + gcloud. force=True after a 401 answer.
    """
    global _SAVED_LOGIN, _FOLDER_ID_CACHE
    if _SAVED_LOGIN:
        try:
            return _saved_login_token(_SAVED_LOGIN, force)
        except _SavedLoginError as e:
            # Colab can only show its popup from the main thread
            if (not e.permanent
                    or threading.current_thread() is not threading.main_thread()):
                raise
            print(f"\n{Y}⚠ {e} — using the Google popup instead.{X}")
            _SAVED_LOGIN = _FOLDER_ID_CACHE = None     # account may differ
    return _gcloud_token()


def _gcloud_token(force=False):
    """Access token of the Colab login popup (the way v9.3 worked)."""
    _colab_auth()
    err = None
    for _ in range(2):
        try:
            tok = subprocess.check_output(
                ["gcloud", "auth", "print-access-token"],
                stderr=subprocess.DEVNULL, timeout=30,
            ).decode().strip()
            if tok:
                return tok
            err = "empty token"
        except (subprocess.SubprocessError, OSError) as e:
            err = e
    raise RuntimeError(f"gcloud token fetch failed ({err})")


# ══════════════════════════════════════════════════════════════════════
#  GOOGLE DRIVE API HELPERS
# ══════════════════════════════════════════════════════════════════════
_DRIVE_PARAMS = {
    "supportsAllDrives":        "true",
    "includeItemsFromAllDrives": "true",
}

_FOLDER_ID_CACHE = None


def _drive_get(path, params=None, tok=None):
    """Perform a GET request against the Drive v3 API."""
    if tok is None:
        tok = _token()
    return _SESSION.get(
        f"https://www.googleapis.com/drive/v3/{path}",
        params={**_DRIVE_PARAMS, **(params or {})},
        headers={"Authorization": f"Bearer {tok}"},
        timeout=15,
    )


def _get_fname(fid):
    """Return the Drive filename for a given file ID, or None on failure."""
    try:
        r = _drive_get(f"files/{fid}", {"fields": "name"})
        if r.status_code == 200:
            return r.json().get("name")
    except Exception:
        pass
    return None


def _folder_error(text):
    print(f"  {R}✘ {text}{X}")
    print(f"  {Y}   Nothing was created in My Drive.{X}")


def _get_folder_id(tok):
    """
    ID of the "Tamizhan Movies" folder in the shared drive, or None with a
    message. It never creates a folder and never accepts one in My Drive.
    """
    global _FOLDER_ID_CACHE
    if _FOLDER_ID_CACHE:
        return _FOLDER_ID_CACHE

    fields = "id,name,mimeType,driveId,trashed,capabilities(canAddChildren)"

    def ask(path, params):
        nonlocal tok
        err = ""
        for attempt in range(4):
            if attempt:
                time.sleep(attempt)
            try:
                r = _drive_get(path, params, tok)
            except requests.RequestException as e:
                err = type(e).__name__
                continue
            if r.status_code == 200:
                return r.json()
            err = f"HTTP {r.status_code}"
            if r.status_code == 401:
                tok = _token(force=True)
            elif r.status_code not in (403, 429) and r.status_code < 500:
                break
        raise RuntimeError(err)

    wanted = _secret("GD_FOLDER_ID")
    try:
        if wanted:
            m = re.search(r"/folders/([\w-]+)", wanted)
            found = [ask(f"files/{m.group(1) if m else wanted}", {"fields": fields})]
        else:
            q = (f"name='{_q(FOLDER)}' and trashed=false and "
                 f"mimeType='application/vnd.google-apps.folder'")
            byid = {}
            # "user" also finds a folder shared with an account that is not a
            # member of the whole shared drive
            for corpora in ("allDrives", "user"):
                page = None
                while True:
                    d = ask("files", {
                        "q": q, "corpora": corpora, "pageSize": "100",
                        "fields": f"nextPageToken,files({fields})",
                        **({"pageToken": page} if page else {})})
                    byid.update((f["id"], f) for f in d.get("files", []))
                    page = d.get("nextPageToken")
                    if not page:
                        break
            found = list(byid.values())
    except RuntimeError as e:
        _folder_error(f"Could not look up the shared '{FOLDER}' folder ({e}).")
        if wanted:
            print(f"  {Y}   Check GD_FOLDER_ID, and that this Google account can open it.{X}")
        return None

    shared = [f for f in found if f.get("driveId") and not f.get("trashed")
              and f.get("mimeType") == "application/vnd.google-apps.folder"]
    if not shared:
        _folder_error(f"No '{FOLDER}' folder in a shared drive was found for this "
                      f"Google account.")
        print(f"  {Y}   Log in with the account that can open it, or save its link as "
              f"GD_FOLDER_ID in Colab Secrets.{X}")
        return None
    usable = [f for f in shared if f.get("capabilities", {}).get("canAddChildren")]
    if not usable:
        _folder_error(f"This Google account can see '{FOLDER}' but may not add files "
                      f"to it (it needs Contributor or higher).")
        return None
    if len(usable) > 1:
        _folder_error(f"{len(usable)} shared folders are called '{FOLDER}'. Save the link "
                      f"of the right one as GD_FOLDER_ID in Colab Secrets:")
        for f in usable:
            print(f"     https://drive.google.com/drive/folders/{f['id']}")
        return None

    _FOLDER_ID_CACHE = usable[0]["id"]
    print(f"  {G}✔ Uploads go to the shared drive: {usable[0]['name']}{X}")
    return _FOLDER_ID_CACHE


def _upload_folder_ready():
    """Check the upload folder BEFORE downloading anything."""
    try:
        return bool(_get_folder_id(_token()))
    except Exception as e:
        print(f"  {R}✘ Google login problem: {e}{X}")
        return False


_GOOGLE_URL = re.compile(r"^(?:https?://)?(?:[\w-]+\.)*google\.com/", re.IGNORECASE)


def _extract_fid(url):
    """Extract a file ID from a Google Drive URL (None for any other site)."""
    if not _GOOGLE_URL.match(url):
        return None
    for pattern in [
        r"/file/d/([a-zA-Z0-9_-]{20,})",
        r"[?&]id=([a-zA-Z0-9_-]{20,})",
        r"/d/([a-zA-Z0-9_-]{20,})",
    ]:
        m = re.search(pattern, url)
        if m:
            return m.group(1)
    return None


def _drive_meta(fid):
    """Return {name, size, mimeType} for a Drive file, or None."""
    try:
        r = _drive_get(f"files/{fid}", {"fields": "name,size,mimeType"})
        return r.json() if r.status_code == 200 else None
    except Exception as e:
        print(f"  {R}✘ Drive lookup failed: {e}{X}")
        return None


def _free_drive_name(name, folder_id, tok):
    """Return name, or "name (2).ext"... if the Drive folder already has it."""
    p, n, cand = Path(name), 1, name
    while n < 100:
        r = _drive_get("files", {
            "q": f"name='{_q(cand)}' and '{folder_id}' in parents and trashed=false",
            "fields": "files(id)", "pageSize": "1"}, tok)
        if r.status_code != 200 or not r.json().get("files"):
            break
        n   += 1
        cand = f"{p.stem} ({n}){p.suffix}"
    if cand != name:
        print(f"  {Y}✎ {name} is already on Drive — saving as {cand}{X}")
    return cand


def _list_videos_in_drive_folder(folder_fid, tok):
    """Video files directly inside a Drive folder (subfolders not included)."""
    return [{"id": f["fid"], "name": f["name"], "size": f["size"]}
            for f in _gdrive_list_folder(folder_fid, tok, recursive=False)
            if _is_video_file(f)]


def _create_drive_folder(folder_name, parent_id, tok):
    """Create a new folder inside parent_id and return the new folder ID."""
    try:
        r = _SESSION.post(
            "https://www.googleapis.com/drive/v3/files",
            params={"supportsAllDrives": "true"},
            headers={"Authorization": f"Bearer {tok}",
                     "Content-Type": "application/json"},
            json={
                "name":     folder_name,
                "mimeType": "application/vnd.google-apps.folder",
                "parents":  [parent_id],
            },
            timeout=20,
        )
        if r.status_code in (200, 201):
            new_id = r.json().get("id")
            print(f"  {G}✔ Drive folder created: {folder_name!r} (id={new_id[:20]}){X}")
            return new_id
        print(f"  {R}✘ Folder creation failed (HTTP {r.status_code}){X}")
    except Exception as e:
        print(f"  {R}✘ Folder creation error: {e}{X}")
    return None


# ── Folder listing (used by Menus [4] and [5]) ───────────────────────
_VIDEO_MIMES = {
    "video/x-matroska", "video/mp4", "video/avi", "video/quicktime",
    "video/x-msvideo",  "video/mp2t", "video/webm", "video/x-m4v",
    "video/mpeg",
}
_VIDEO_EXTS = {".mkv", ".mp4", ".avi", ".mov", ".ts", ".m4v", ".webm", ".mpeg", ".mpg"}


def _is_video_file(fi):
    if fi.get("mimeType", "").lower() in _VIDEO_MIMES:
        return True
    return Path(fi.get("name", "")).suffix.lower() in _VIDEO_EXTS


def _gdrive_list_folder(folder_fid, tok, recursive=True, _prefix=""):
    """Return all files in a Drive folder, by default with its subfolders."""
    items      = []
    page_token = None
    while True:
        params = {
            **_DRIVE_PARAMS,
            "q":       f"'{folder_fid}' in parents and trashed=false",
            "fields":  "nextPageToken,files(id,name,size,mimeType)",
            "pageSize": "200",
            "orderBy":  "name",
        }
        if page_token:
            params["pageToken"] = page_token
        r = _SESSION.get(
            "https://www.googleapis.com/drive/v3/files",
            params=params,
            headers={"Authorization": f"Bearer {tok}"},
            timeout=20,
        )
        if r.status_code != 200:
            print(f"  {Y}⚠ Drive listing incomplete (HTTP {r.status_code}).{X}")
            break
        data = r.json()
        for f in data.get("files", []):
            if f["mimeType"] == "application/vnd.google-apps.folder":
                if recursive:
                    items.extend(_gdrive_list_folder(
                        f["id"], tok, True, f"{_prefix}{f['name']}/"))
            else:
                items.append({
                    "fid":      f["id"],
                    "name":     f["name"],
                    "size":     int(f.get("size", 0)),
                    "mimeType": f.get("mimeType", ""),
                    "rel_path": f"{_prefix}{f['name']}",
                })
        page_token = data.get("nextPageToken")
        if not page_token:
            break
    return items


# ══════════════════════════════════════════════════════════════════════
#  AUTO-RENAME  (real details, read from the file on the Colab disk)
# ══════════════════════════════════════════════════════════════════════
_UPLOADED = ""                                 # name of the last file sent to Drive
# What the user gave for the files of this run, or None = keep the names.
# Keys: title, year, season, episode, source, untouched, typed, single, alone, nth.
_RENAME = None

_NAME_LANGS = {
    "tam": "Tamil", "tel": "Telugu", "mal": "Malayalam", "kan": "Kannada",
    "hin": "Hindi", "eng": "Eng", "kor": "Kor", "chi": "Chi", "zho": "Chi",
    "jpn": "Jap", "fre": "Fre", "fra": "Fre", "spa": "Spa", "ger": "Ger",
    "deu": "Ger", "ita": "Ita", "rus": "Rus", "tha": "Tha", "ben": "Ben",
    "mar": "Mar", "pan": "Pan", "guj": "Guj", "tur": "Tur", "ara": "Ara",
    "por": "Por", "ind": "Ind", "vie": "Vie",
}
_SERVICE = re.compile(r"\b(NF|AMZN|JHS|JIOHS|JIOHOTSTAR|JioHotstar|ZEE5|SONYLIV|SUNNXT|AHA|ATVP)\b")
# where the title ends in a name without a year
_TITLE_END = re.compile(
    r"\b(?:\d{3,4}p|4K|UHD|WEB[ -]?(?:DL|Rip)|TRUE[ -]WEB|Blu[ -]?Ray|(?:HQ[ -])?HD[ -]?Rip|"
    r"(?:BR|BD|DVD)[ -]?Rip|x26[45]|H[ .]?26[45]|HEVC)\b", re.I)
_KINDS = [
    (r"(?:BR|BD)[ -]?Rip", "BR-Rip"), (r"Blu[ -]?Ray", "BluRay"),
    (r"HQ[ -]HD[ -]?Rip", "HQ HDRip"), (r"HD[ -]?Rip", "HDRip"),
    (r"TRUE[ -]WEB[ -]?DL", "TRUE WEB-DL"), (r"WEB[ -]?DL", "WEB-DL"),
    (r"WEB[ -]?Rip", "WEBRip"),
]


def _read_title(text):
    """
    Title, year, season, episode and source that a file or folder name really
    says. Missing parts are "". episode is None for a double episode.
    """
    text = re.sub(r"^@\w+[\s._-]+(?=\S)", "", _clean_site_prefix(text))   # "@Channel - "
    if " " not in text:
        text = re.sub(r"[._]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()

    se = re.search(r"\bS(\d{1,2})(?!\d)", text, re.I)
    ep = re.search(r"(?:\bS\d{1,2}[ ._-]*|\b)E(?:P|pisode)?[ ._-]?(\d{1,3})(?!\d)", text, re.I)
    episode = ep.group(1).zfill(2) if ep else ""
    if ep and re.match(r"[ ._]*(?:-[ ._]*|E|EP)(?:EP?)?\d{1,3}(?![\dp])", text[ep.end():], re.I):
        episode = None                         # S01E01-E02: no single number

    # the year: "(2023)", else the last one before the quality words
    yr = re.search(r"[(\[]((?:19|20)\d\d)[)\]]", text)
    if not yr:
        stop = re.search(r"\b(?:\d{3,4}p|4K|WEB|Blu[ -]?Ray|HD[ -]?Rip|BR[ -]?Rip)", text, re.I)
        head = text[:stop.start()] if stop else text
        years = [m for m in re.finditer(r"(?<![\w-])((?:19|20)\d\d)(?![\w-])", head) if m.start()]
        yr = years[-1] if years else None

    cut   = min([m.start() for m in (se, ep, yr) if m] or [0])
    rest  = text[cut:]
    title = re.sub(r'[/\\<>"|?*]', "", text[:cut]).strip(" -_.([")
    kind  = next((name for pat, name in _KINDS
                  if re.search(r"\b" + pat + r"\b", rest, re.I)), "")
    serv  = _SERVICE.search(rest)
    serv  = serv.group(1) if serv else ""
    if serv.upper().startswith("JIO"):
        serv = "JHS"
    if kind in ("BluRay", "BR-Rip"):
        serv = ""                              # "AMZN Telugu" there is only an audio track
    return {
        "title": title, "year": yr.group(1) if yr else "",
        "season": se.group(1).zfill(2) if se else "", "episode": episode,
        "source": " ".join(x for x in (serv, kind) if x),
        "untouched": bool(re.search(r"\bUNTOUCHED\b", rest, re.I)),
    }


def _name_quality(fp):
    """("1080p" | "4K SDR - 2160p HQ" | ..., "AVC") of the video track."""
    v = (_video_streams(fp) or [None])[0]
    if not v:
        return "", ""
    w, h  = int(v.get("width") or 0), int(v.get("height") or 0)
    codec = {"h264": "AVC", "hevc": "HEVC", "av1": "AV1", "vp9": "VP9",
             "mpeg4": "XviD"}.get(v.get("codec_name"), (v.get("codec_name") or "").upper())
    hdr = ""
    if any("DOVI" in d.get("side_data_type", "") for d in v.get("side_data_list", [])):
        hdr = "DV"
    elif v.get("color_transfer") == "arib-std-b67":
        hdr = "HLG"
    elif v.get("color_transfer") == "smpte2084":
        hdr = "HDR10"
        try:                                   # HDR10+ is only marked in the frames
            r = subprocess.run(
                ["ffprobe", "-v", "quiet", "-select_streams", "v:0", "-show_frames",
                 "-read_intervals", "%+#2", "-print_format", "json", str(fp)],
                capture_output=True, text=True, timeout=60)
            if "2094-40" in r.stdout:
                hdr = "HDR10+"
        except Exception:
            pass
    if w >= 3000 or h >= 1700:
        return f"4K {hdr or 'SDR'} - 2160p HQ", codec
    res = next((name for name, mw, mh in (("1440p", 2400, 1300), ("1080p", 1700, 1000),
                                          ("720p", 1100, 700), ("480p", 700, 400))
                if w >= mw or h >= mh), "")      # smaller: no number, as in "HDRip - AVC"
    return f"{res} {hdr}".strip(), codec


def _audio_detail(s):
    """"DD+5.1 - 640Kbps", "AAC 2.0"... of one ffprobe audio stream."""
    codec, prof = s.get("codec_name", ""), s.get("profile") or ""
    ch = {1: "1.0", 2: "2.0", 6: "5.1", 7: "6.1", 8: "7.1"}.get(
        s.get("channels"), str(s.get("channels") or ""))
    atmos = " Atmos" if "atmos" in prof.lower() else ""
    if codec in ("eac3", "ac3"):
        rate = s.get("bit_rate") or s.get("tags", {}).get("BPS") or ""
        kbps = f" - {round(int(rate) / 1000)}Kbps" if str(rate).isdigit() else ""
        return f"DD{'+' if codec == 'eac3' else ''}{ch}{atmos}{kbps}"
    name = {"aac": "AAC", "truehd": "TrueHD", "opus": "Opus", "flac": "FLAC",
            "mp3": "MP3", "dts": prof if prof.startswith("DTS") else "DTS",
            }.get(codec, codec.upper())
    return f"{name} {ch}{atmos}".strip()


def _name_audio(fp):
    """
    (languages, details), in the order of LANG_ORDER:
    ("[Tamil + Telugu]", "(AAC 2.0)"), for one language ("Tamil", "(AAC 2.0)"),
    and with different audio ("[Tamil (DD+5.1...) + Eng (AAC 2.0)]", "").
    """
    langs = {}
    for s in _probe(fp, "a"):
        code = _norm_lang(s.get("tags", {}).get("language", "und"))
        if code == "und":
            print(f"  {Y}ℹ An audio track has no language — it is not in the name.{X}")
            continue
        det = langs.setdefault(code, [])
        one = _audio_detail(s)
        if one not in det:
            det.append(one)
    order  = sorted(langs, key=_lang_pri)
    groups = []                                # neighbours with the same audio
    for code in order:
        name, det = _NAME_LANGS.get(code, code.capitalize()), " & ".join(langs[code])
        if groups and groups[-1][1] == det:
            groups[-1][0].append(name)
        else:
            groups.append([[name], det])
    if not groups:
        return "", ""
    if len(langs) == 1:
        return groups[0][0][0], f"({groups[0][1]})"
    if len(groups) == 1:
        return f"[{' + '.join(groups[0][0])}]", f"({groups[0][1]})"
    return "[" + " + ".join(f"{' + '.join(n)} ({d})" for n, d in groups) + "]", ""


def _auto_name(local, old):
    """The full name for a NEW upload, or `old` when something is not certain."""
    if not _RENAME:
        return old
    try:
        own, plan = _read_title(Path(old).stem), _RENAME
        # a title for the whole ZIP is not the title of each movie in it
        use_plan  = plan["title"] and (plan["typed"] or plan["season"] or plan["single"])
        src       = plan if use_plan else own
        title, year = src["title"], src["year"]
        season    = own["season"] or plan["season"]
        if plan["episode"] and (plan["alone"] or own["episode"] == ""):
            # typed by the user; several links count up in their order
            season         = plan["season"] or season
            own["episode"] = str(int(plan["episode"]) + plan["nth"]).zfill(2)
        why = ""
        if not title or not year:
            why = "no title and year"
        elif own["episode"] is None:
            why = "double episode"
        elif season and not own["episode"]:
            why = "no episode number"
        elif own["episode"] and not season:
            why = "no season number"
        if why:
            print(f"  {Y}ℹ Name kept ({why}): {old}{X}")
            return old

        quality, codec = _name_quality(local)
        source = plan["source"] or own["source"]
        if not source:
            print(f"  {Y}ℹ The source (NF WEB-DL, BluRay...) is not known — left out of the name.{X}")
        size  = local.stat().st_size
        size  = (f"{size / 2**30:.1f}".removesuffix(".0") + "GB" if size >= 2**30
                 else f"{round(size / 2**20)}MB")
        subs  = {_norm_lang(s.get("tags", {}).get("language", "und")) for s in _probe(local, "s")}
        head  = f"{title} ({year})" + (f" S{season} EP{own['episode']}" if season else "")
        langs, audio = _name_audio(local)
        first = [quality, source] if quality.startswith("4K") and not season else [source, quality]
        if langs and "[" not in langs:         # only one language
            if season:
                langs = f"[{langs}]"
            else:                              # "Deluxe (2026) Tamil TRUE WEB-DL - 4K SDR - ..."
                head, langs, first = f"{head} {langs}", "", [source, quality]
        parts = [*first, codec,
                 "UNTOUCHED" if plan["untouched"] or own["untouched"] else "",
                 langs, audio, size, "ESub" if "eng" in subs else ""]
        new = f"{head} {' - '.join(p for p in parts if p)}{Path(old).suffix}"
        if new != old:
            print(f"  {G}✎ New name:{X} {Y}{new}{X}")
        return new
    except Exception as e:
        print(f"  {Y}⚠ Auto-rename skipped ({e}) — name kept.{X}")
        return old


def _rename_drive_file(fid, local, old):
    """Rename a Drive file whose content needs no change. True if renamed."""
    new = _auto_name(Path(local), old)
    if new == old:
        return False
    try:
        r = _SESSION.patch(
            f"https://www.googleapis.com/drive/v3/files/{fid}",
            params={"supportsAllDrives": "true"},
            headers={"Authorization": f"Bearer {_token()}"},
            json={"name": new}, timeout=30)
        if r.status_code == 200:
            print(f"  {G}✔ Renamed on Drive.{X}")
            return True
        print(f"  {Y}⚠ Could not rename it on Drive (HTTP {r.status_code}).{X}")
    except Exception as e:
        print(f"  {Y}⚠ Could not rename it on Drive ({e}).{X}")
    return False


def _set_rename(text, typed=False):
    """Use the title, source... in `text` for the files of this run."""
    global _RENAME
    p = _read_title(text)
    if not p["year"]:                          # a name without "(2023)" is no title
        p["title"] = ""
    if not typed:
        p["episode"] = ""
    _RENAME = {**p, "typed": typed, "single": False, "alone": False, "nth": 0}
    return _RENAME


def _ask_rename(drive=False):
    """
    [1] One question before the downloads, so the queue runs alone.
    [4] [5] (drive=True) the files have names already: Enter keeps them.
    """
    global _RENAME
    if drive:
        print(f"\n  {C}✎ Auto-rename{X}  {D}quality, codec, audio, size and subtitles are "
              f"read from each file{X}")
    if drive:
        print(f"  {D}Type title, year, season and source, for example:{X}")
        print(f"     {Y}Love Me Love My Voice (2023) S01 TRUE WEB-DL UNTOUCHED{X}")
        print(f"     {Y}Marsupilami (2026) AMZN WEB-DL{X}")
    else:
        print(f"  {D}Type title, year and source, for example: "
              f"{X}{Y}Movie Name (Year) NF WEB-DL{X}")
    if drive:
        print(f"  {W}Enter = keep the names{X}{D} · y = take title, year and source from each "
              f"file's own name{X}")
    else:
        print(f"  {D}Enter = take them from each file's own name · n = keep the names{X}")
    while True:
        text = _input("  Rename too? Title: " if drive else "  Title: ").strip()
        if text.lower() in ("n", "no", "0") or (drive and not text):
            _RENAME = None
            return
        if drive and text.lower() in ("y", "yes"):
            text = ""
        plan = _set_rename(text, typed=True)
        if not text or plan["title"]:
            break
        print(f"  {Y}⚠ Write the year too, for example: Movie Name (2026){X}")
    if text and not plan["source"]:
        src = _read_title("X (2000) " + _input(
            "  Source, for example NF WEB-DL (Enter = from the file name): "))
        plan["source"]    = src["source"]
        plan["untouched"] = plan["untouched"] or src["untouched"]


def _bare_title(name):
    """The title in a name without a year ("Beyond.the.Shadows.720p..."), or ""."""
    t = _read_title(name)
    if t["title"]:
        return t["title"]
    text = re.sub(r"^@\w+[\s._-]+(?=\S)", "", _clean_site_prefix(name))
    text = re.sub(r"[._\s]+", " ", text).strip()
    end  = _TITLE_END.search(text)
    serv = _SERVICE.search(text)
    cut  = min([m.start() for m in (end, serv) if m] or [0])
    title = re.sub(r'[/\\<>"|?*]', "", text[:cut]).strip(" -_.([")
    words = title.split()
    if (not re.search(r"[^\W\d_]", title)
            or re.fullmatch(r"(?:download|video|movie|film|file|index)(?: \w*\d\w*)?", title, re.I)
            or (len(words) == 1 and len(title) > 11 and re.search(r"\d", title))):
        return ""                              # a code or a general word is no title
    return title


def _ask_year(title):
    """Only the year is missing. A full title may be typed too. None = keep the name."""
    print(f"  {D}Enter = keep the name{X}")
    while True:
        text = _input(f"  Year of {title}: ").strip()
        if text.lower() in ("", "n", "no", "0"):
            return None
        year = re.fullmatch(r"[(\[]?((?:19|20)\d\d)[)\]]?", text)
        plan = _set_rename(f"{title} ({year.group(1)})" if year else text, typed=True)
        if plan["title"]:
            return {**plan, "episode": ""}     # the episode comes from the file's name
        print(f"  {Y}⚠ Type the year, for example: 2026{X}")


def _plan_links(urls):
    """
    [1] The rename plan of each link. A name with title, year and source (and
    the episode of a series) needs no question; only what is missing is asked for.
    """
    print(f"\n  {C}✎ Auto-rename{X}")
    auto, unclear, dead = dict(_set_rename("", typed=True)), [], []
    no_year = {}                               # title -> links where only the year is missing
    for i, url in enumerate(urls):
        fid  = _extract_fid(url) if _GOOGLE_URL.match(url) else None
        _waiting("Asking for the file name...")
        try:
            name = (_get_fname(fid) if fid else _link_name(url)) or ""
        except _LinkRefused as e:
            _waiting()
            dead.append(i)
            print(f"  {R}✘ [{i + 1}] The website refuses this link ({e}).{X}\n"
                  f"  {Y}   {_REFUSED_TEXT}{X}")
            continue
        _waiting()
        t    = _read_title(Path(name).stem)
        t["title"] = t["title"] or _bare_title(Path(name).stem)
        lack = [k for k in ("title", "year", "source") if not t[k]]
        if t["season"] and t["episode"] == "":
            lack.append("episode")
        elif t["episode"] and not t["season"]:
            lack.append("season")
        if lack:
            if lack == ["year"]:
                no_year.setdefault(t["title"], []).append(i)
            else:
                unclear.append(i)
            print(f"  {Y}⚠ [{i + 1}] {name[:60]}  (missing: {', '.join(lack)}){X}")
        else:
            print(f"  {G}✔ [{i + 1}] {t['title']} ({t['year']})"
                  + (f" S{t['season']}" if t["season"] else "")
                  + (f" EP{t['episode']}" if t["episode"] else "") + f" {t['source']}{X}")
    plans = [auto] * len(urls)
    for title, links in no_year.items():       # one question for all episodes of a series
        plan = _ask_year(title)
        for i in links:
            plans[i] = plan
    if unclear:
        if len(unclear) + len(dead) < len(urls):
            print(f"  {D}What you type is used only for the links with ⚠.{X}")
        _ask_rename()
        for nth, i in enumerate(unclear):      # several links count up in their order
            plans[i] = _RENAME and {**_RENAME, "alone": len(unclear) == 1, "nth": nth}
    for i in dead:
        plans[i] = "dead"
    return plans


# ══════════════════════════════════════════════════════════════════════
#  DRIVE UPLOAD  (resumable API — Maximum Speed)
# ══════════════════════════════════════════════════════════════════════
def _start_resumable_session(tok, mime, file_size, file_name, file_id, folder_id,
                             new_name=None):
    """
    Initiate a Drive resumable upload session. Returns the upload URL or None.
    Network drops and temporary server errors are retried, never raised.
    """
    if file_id:
        url    = (f"https://www.googleapis.com/upload/drive/v3/files/{file_id}"
                  f"?uploadType=resumable&supportsAllDrives=true")
        method = _SESSION.patch
        meta   = {"name": new_name} if new_name else {}
    else:
        if not folder_id:
            return None
        url    = ("https://www.googleapis.com/upload/drive/v3/files"
                  "?uploadType=resumable&supportsAllDrives=true")
        method = _SESSION.post
        meta   = {"name": file_name, "parents": [folder_id]}

    err = ""
    for attempt in range(MAX_RETRY):
        if attempt:
            time.sleep(2 ** attempt)
        try:
            resp = method(
                url,
                headers={
                    "Authorization":        f"Bearer {tok}",
                    "Content-Type":         "application/json",
                    "X-Upload-Content-Type": mime,
                    "X-Upload-Content-Length": str(file_size),
                },
                json=meta,
                timeout=30,
            )
        except requests.RequestException as e:
            err = f"network problem ({type(e).__name__})"
            continue
        if resp.status_code in (200, 308):
            return resp.headers.get("Location")
        err = f"HTTP {resp.status_code}"
        if resp.status_code not in (408, 429) and resp.status_code < 500:
            break                                  # permanent error
    print(f"  {Y}⚠ Could not start the upload: {err}{X}")
    return None


_MIME_MAP = {
    ".mkv":  "video/x-matroska", ".mp4": "video/mp4",
    ".avi":  "video/x-msvideo",  ".mov": "video/quicktime",
    ".ts":   "video/mp2t",       ".m4v": "video/x-m4v",
    ".webm": "video/webm",
}


def _upload_offset(upload_url, file_size):
    """
    Ask Drive how much of a resumable upload it already has.
    Returns file_size when complete, a byte offset, or None if unknown.
    """
    try:
        r = _SESSION.put(
            upload_url,
            headers={"Content-Range": f"bytes */{file_size}", "Content-Length": "0"},
            timeout=60, allow_redirects=False,
        )
    except Exception:
        return None
    if r.status_code in (200, 201):
        return file_size
    if r.status_code == 308:
        rng = r.headers.get("Range", "")
        return int(rng.rsplit("-", 1)[1]) + 1 if "-" in rng else 0
    return None


class _Piece:
    """Part of an open file, sent in 1 MB reads so the bar moves while it uploads."""

    def __init__(self, fh, start, length, bar):
        self._fh, self._bar = fh, bar
        self._len = self._left = length
        fh.seek(start)

    def __len__(self):
        return self._len

    def __iter__(self):
        return iter(self.read, b"")

    def read(self, _n=-1):
        buf = self._fh.read(min(1_048_576, self._left))
        self._left -= len(buf)
        self._bar.update(len(buf))
        return buf


def _upload_chunks(local_tmp, upload_url, file_size, label, tok):
    """
    Send a local file to Drive in 512 MB chunks using the given resumable URL.
    Retries temporary errors and continues from the offset Drive confirms.
    Returns True only when Drive answers 200/201 (upload finalised).
    """
    CHUNK     = 512 * 1024 * 1024
    MAX_FAILS = 5
    bar   = LiveBar(file_size, label, phase="☁ Upload")
    sent  = 0
    fails = 0
    err   = ""

    try:
        with open(local_tmp, "rb") as fh:
            while fails < MAX_FAILS:
                size   = min(CHUNK, file_size - sent)
                before = sent
                if size > 0:
                    try:
                        resp = _SESSION.put(
                            upload_url,
                            headers={
                                "Authorization":  f"Bearer {tok}",
                                "Content-Range":
                                    f"bytes {sent}-{sent + size - 1}/{file_size}",
                            },
                            data=_Piece(fh, sent, size, bar),
                            timeout=3600, allow_redirects=False,
                        )
                        code = resp.status_code
                    except requests.RequestException as e:
                        resp, code, err = None, 0, str(e)
                    if code in (200, 201):
                        bar.set_done(file_size)
                        bar.finish(True)
                        return True
                    if code == 308:
                        rng  = resp.headers.get("Range", "")
                        sent = int(rng.rsplit("-", 1)[1]) + 1 if "-" in rng else 0
                    else:
                        if code:
                            err = f"HTTP {code}"
                        if code == 401:
                            tok = _token(force=True)
                        elif code and code not in (408, 429) and code < 500:
                            break                      # permanent error
                if sent == before:                     # no progress → ask Drive
                    fails += 1
                    time.sleep(min(2 ** fails, 30))
                    off = _upload_offset(upload_url, file_size)
                    if off is not None:
                        if off >= file_size:
                            bar.set_done(file_size)
                            bar.finish(True)
                            return True
                        if off > sent:
                            fails = 0
                        sent = off
                else:
                    fails = 0
                bar.advance_to(sent)
        bar.finish(False)
        print(f"  {R}✘ Upload failed: {err or 'no progress'}{X}")
        return False
    except Exception as e:
        bar.finish(False)
        print(f"\n  {R}✘ Upload exception: {e}{X}")
        return False


def _save_copy(local_tmp, drive_fp):
    """
    The original Drive file could not be replaced: save the fixed file as a
    separate copy in FOLDER (never over an existing file). Returns "copy"/False.
    """
    drive_fp = Path(drive_fp)
    print(f"  {Y}⚠ Original Drive file was NOT changed (no edit permission or "
          f"upload error) — saving a copy instead.{X}")
    name = f"{drive_fp.stem} (fixed){drive_fp.suffix}"
    if _upload_new(local_tmp, name):
        print(f"  {Y}✔ Copy saved: {FOLDER}/{name}{X}")
        return "copy"
    return False


def _upload_new(local_tmp, name):
    """Upload as a new file into FOLDER through the API. Returns True/False."""
    try:
        tok    = _token()
        size   = local_tmp.stat().st_size
        folder = _get_folder_id(tok)
        if folder:
            name = _free_drive_name(name, folder, tok)
        url  = _start_resumable_session(
            tok, _MIME_MAP.get(local_tmp.suffix.lower(), "application/octet-stream"),
            size, name, None, folder)
        if url and _upload_chunks(local_tmp, url, size, name[:26], tok):
            _rm_local(local_tmp)
            return True
    except Exception as e:
        print(f"  {R}✘ {e}{X}")
    print(f"  {R}✘ Copy failed — file kept at {_keep_failed(local_tmp, name)}{X}")
    return False


def _upload_to_drive(local_tmp, drive_fp, known_fid=None, dest_folder_id=None):
    """
    Upload local_tmp to drive_fp via the Drive resumable API.
    If the file ID is known it performs an in-place PATCH (overwrite);
    otherwise it creates a new file and never replaces one with the same name.
    On any error the file is kept in /content/failed_uploads.
    Returns "patched", "created" or "copy" on success, False on failure.
    """
    local_tmp = Path(local_tmp)
    drive_fp  = Path(drive_fp)
    global _UPLOADED
    old_name  = drive_fp.name                  # menus 4 and 5: only if asked for
    drive_fp  = drive_fp.with_name(_auto_name(local_tmp, old_name))
    new_name  = drive_fp.name if known_fid and drive_fp.name != old_name else None
    _UPLOADED = drive_fp.name
    file_size = local_tmp.stat().st_size
    label     = drive_fp.stem[:26]
    mime      = _MIME_MAP.get(local_tmp.suffix.lower(), "application/octet-stream")

    def fallback():
        if known_fid:
            return _save_copy(local_tmp, drive_fp)
        print(f"  {R}✘ Upload failed — file kept at "
              f"{_keep_failed(local_tmp, drive_fp.name)}{X}")
        return False

    print(f"\n  {C}☁  Uploading to Drive via API{X}  ({_fmt_size(file_size)}, Maximum Speed)")

    try:
        tok = _token()
    except RuntimeError as e:
        if dest_folder_id:
            print(f"  {R}✘ Auth error: {e} — file kept at "
                  f"{_keep_failed(local_tmp, drive_fp.name)}{X}")
            return False
        print(f"  {Y}⚠ Auth error ({e}).{X}")
        return fallback()

    folder_id = dest_folder_id
    name      = drive_fp.name

    if dest_folder_id:
        # ZIP menus: always create a NEW file inside the given folder
        upload_url = _start_resumable_session(
            tok, mime, file_size, drive_fp.name, None, dest_folder_id
        )
        if upload_url and _upload_chunks(local_tmp, upload_url, file_size, label, tok):
            _rm_local(local_tmp)
            print(f"  {G}✔ Drive file created.{X}")
            return "created"
        print(f"  {R}✘ Upload failed — file kept at "
              f"{_keep_failed(local_tmp, drive_fp.name)}{X}")
        return False

    if not known_fid:
        folder_id = _get_folder_id(tok)
        if not folder_id:
            return fallback()

        try:
            name = _free_drive_name(name, folder_id, tok)
        except Exception:
            pass                    # Drive then keeps two files with one name

    upload_url = _start_resumable_session(
        tok, mime, file_size, name, known_fid, folder_id, new_name
    )
    if not upload_url:
        return fallback()

    success = _upload_chunks(local_tmp, upload_url, file_size, label, tok)
    if success:
        _rm_local(local_tmp)
        print(f"  {G}✔ Drive file {'updated in-place' if known_fid else 'created'}.{X}")
        return "patched" if known_fid else "created"
    return fallback()


# ══════════════════════════════════════════════════════════════════════
#  FFPROBE HELPERS
# ══════════════════════════════════════════════════════════════════════
def _probe(fp, sel):
    """Run ffprobe and return stream list for selector sel ('a', 's', 'v')."""
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json",
             "-show_streams", "-select_streams", sel, str(fp)],
            capture_output=True, text=True, timeout=60,
        )
        return json.loads(r.stdout).get("streams", [])
    except Exception:
        return []


def _audio_tracks(fp):
    """Return a list of audio-track dicts for the given file."""
    out = []
    for i, s in enumerate(_probe(fp, "a")):
        tags = s.get("tags", {})
        # Use only the explicit title tag (blank = no title written).
        # handler_name is an internal codec field, not a user-visible title.
        out.append({
            "idx":        s.get("index", i),
            "track_num":  i,
            "title":      tags.get("title") or "",   # blank = no title tag set
            "language":   _norm_lang(tags.get("language", "und")),
            "codec":      s.get("codec_name", "?"),
            "channels":   s.get("channels", "?"),
            "is_default": bool(s.get("disposition", {}).get("default", 0)),
            "is_forced":  bool(s.get("disposition", {}).get("forced",  0)),
        })
    return out


def _sub_tracks(fp):
    """Return a list of subtitle-track dicts for the given file."""
    out = []
    for i, s in enumerate(_probe(fp, "s")):
        tags = s.get("tags", {})
        out.append({
            "abs_index":  s.get("index", i),
            "track_num":  i,
            "title":      tags.get("title") or "",   # blank = no title tag set
            "language":   _norm_lang(tags.get("language", "und")),
            "codec":      s.get("codec_name", "?"),
            "is_default": bool(s.get("disposition", {}).get("default", 0)),
            "is_forced":  bool(s.get("disposition", {}).get("forced",  0)),
        })
    return out


def _video_streams(fp):
    """Real video streams. Cover art attached to an MKV is not a track."""
    return [s for s in _probe(fp, "v")
            if not s.get("disposition", {}).get("attached_pic")]


# ══════════════════════════════════════════════════════════════════════
#  MKVPROPEDIT HEADER CLEAN
# ══════════════════════════════════════════════════════════════════════
def _mkvpropedit_clean(fp, sorted_audio, eng_subs, use_titles=False):
    """
    Use mkvpropedit to clear the container title, blank video track name,
    and set correct language / default flags on all audio and subtitle tracks.
    This is called after mkvmerge remux to patch metadata in-place.
    """
    if not shutil.which("mkvpropedit"):
        _apt_install("mkvtoolnix")

    print(f"  {D}⚡ mkvpropedit header clean...{X}", end="", flush=True)
    args = [
        "mkvpropedit", str(fp),
        "--edit", "info",      "--set", "title=",
    ]
    if _video_streams(fp):
        args += ["--edit", "track:v1", "--set", "name="]

    def title(t):
        return (t.get("title") or "") if use_titles else ""

    for i, t in enumerate(sorted_audio):
        args += [
            "--edit", f"track:a{i + 1}",
            "--set",  f"name={title(t)}",
            "--set",  f"language={t['language']}",
            "--set",  f"flag-default={'1' if i == 0 else '0'}",
            "--set",  f"flag-forced={'1' if i == 0 else '0'}",
        ]
    for i, s in enumerate(eng_subs):
        args += [
            "--edit", f"track:s{i + 1}",
            "--set",  f"name={title(s)}",
            "--set",  f"language={s.get('language', 'und')}",
            "--set",  "flag-default=0",
            "--set",  "flag-forced=0",
        ]

    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=60)
        if r.returncode == 0:
            print(f"\r  {G}✔ Header clean done.{X}")
        else:
            print(f"\r  {Y}⚠ mkvpropedit: {(r.stdout or r.stderr).strip()[-120:]}{X}")
    except Exception as e:
        print(f"\r  {Y}⚠ mkvpropedit skipped: {e}{X}")


# ══════════════════════════════════════════════════════════════════════
#  SHARED REMUX BUILDER  (single source of truth for mkvmerge / ffmpeg)
# ══════════════════════════════════════════════════════════════════════
def _build_remux_cmd(src, tmp, sorted_audio, eng_subs, engine,
                     manual_delays=None, use_titles=False):
    """
    Build the mkvmerge or ffmpeg command list for a remux operation.
    Audio is sorted with Tamil (or highest-priority language) first.

    manual_delays: {stream_index: ms} from menu 6. Positive = audio plays later.
    use_titles:    menu 6 only — write the edited titles. Otherwise blank.
    """
    delays = {k: v for k, v in (manual_delays or {}).items() if v}

    def title(t):
        return (t.get("title") or "") if use_titles else ""

    if engine == "mkvmerge":
        audio_args = []
        for i, t in enumerate(sorted_audio):
            sid = str(t["idx"])
            yn  = "yes" if i == 0 else "no"
            audio_args += [
                "--default-track-flag",  f"{sid}:{yn}",
                "--forced-display-flag", f"{sid}:{yn}",
                "--track-name",          f"{sid}:{title(t)}",
                "--language",            f"{sid}:{t['language']}",
            ]
            if t["idx"] in delays:
                audio_args += ["--sync", f"{sid}:{delays[t['idx']]}"]

        if eng_subs:
            sub_args = ["--subtitle-tracks",
                        ",".join(str(s["abs_index"]) for s in eng_subs)]
            for s in eng_subs:
                sid = str(s["abs_index"])
                sub_args += [
                    "--default-track-flag",  f"{sid}:no",
                    "--forced-display-flag", f"{sid}:no",
                    "--track-name",          f"{sid}:{title(s)}",
                    "--language",            f"{sid}:{s.get('language', 'und')}",
                ]
        else:
            sub_args = ["--no-subtitles"]

        vids     = _video_streams(src)
        vid_args = []
        for i, s in enumerate(vids):
            vid_args += ["--track-name", f"{s['index']}:"]
            if i == 0:
                vid_args += ["--default-track-flag", f"{s['index']}:yes"]

        order = ",".join(
            [f"0:{s['index']}"     for s in vids]
            + [f"0:{t['idx']}"       for t in sorted_audio]
            + [f"0:{s['abs_index']}" for s in eng_subs]
        )
        return [
            "mkvmerge", "--engage", "no_variable_data",
            "--output", str(tmp), "--title", "",
            *vid_args,
            "--audio-tracks", ",".join(str(t["idx"]) for t in sorted_audio),
            *audio_args, *sub_args,
            "--track-order", order,
            str(src),
        ]

    # ── ffmpeg ────────────────────────────────────────────────────────
    # Filters cannot be used with "-c copy", so a delayed track is read from
    # an extra copy of the input that is opened with -itsoffset.
    inputs   = ["-i", str(src)]
    n_inputs = 1
    maps     = ["-map", "0:v?"]
    meta     = ["-metadata", "title=", "-metadata:s:v", "title="]
    disp     = []
    for i, t in enumerate(sorted_audio):
        inp = 0
        if t["idx"] in delays:
            inputs  += ["-itsoffset", f"{delays[t['idx']] / 1000:.3f}", "-i", str(src)]
            inp      = n_inputs
            n_inputs += 1
        maps += ["-map", f"{inp}:a:{t['track_num']}"]
        meta += [f"-metadata:s:a:{i}", f"title={title(t)}",
                 f"-metadata:s:a:{i}", f"language={t['language']}"]
        if title(t):
            meta += [f"-metadata:s:a:{i}", f"handler_name={title(t)}"]
        disp += [f"-disposition:a:{i}", "default+forced" if i == 0 else "0"]
    for i, s in enumerate(eng_subs):
        maps += ["-map", f"0:{s['abs_index']}"]
        meta += [f"-metadata:s:s:{i}", f"title={title(s)}",
                 f"-metadata:s:s:{i}", f"language={s.get('language', 'und')}"]
        if title(s):
            meta += [f"-metadata:s:s:{i}", f"handler_name={title(s)}"]
        disp += [f"-disposition:s:{i}", "0"]
    maps += ["-map", "0:t?"]

    return [
        "ffmpeg", "-nostdin", "-y", "-loglevel", "error",
        "-nostats", "-progress", "pipe:1",
        *inputs, *maps, "-map_metadata", "0", "-map_chapters", "0",
        "-c", "copy", *meta, *disp, str(tmp),
    ]


def _duration(fp):
    """Container duration in seconds, or 0 if unknown."""
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "quiet", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(fp)],
            capture_output=True, text=True, timeout=60,
        )
        return float(r.stdout.strip())
    except Exception:
        return 0.0


def _verify_remux(src, tmp, sorted_audio, eng_subs, delays=None):
    """
    Compare the remuxed file with its source BEFORE anything is overwritten.
    Returns an error text, or "" when the output looks complete.
    """
    if not tmp.exists() or tmp.stat().st_size == 0:
        return "output file is missing or empty"
    if len(_video_streams(tmp)) != len(_video_streams(src)):
        return "video track count changed"
    if len(_probe(tmp, "a")) != len(sorted_audio):
        return "audio track count is wrong"
    if len(_probe(tmp, "s")) != len(eng_subs):
        return "subtitle track count is wrong"
    d_src, d_out = _duration(src), _duration(tmp)
    if d_src and not d_out:
        return "output has no readable duration"
    slack = max(3.0, d_src * 0.01) + max(
        [abs(v) / 1000 for v in (delays or {}).values()] or [0])
    # A removed subtitle can outlast the video, so a shorter duration alone is
    # only an error when the file also lost a noticeable amount of data.
    if d_src - d_out > slack and tmp.stat().st_size < src.stat().st_size * 0.95:
        return f"output is too short ({d_out:.0f}s, source {d_src:.0f}s)"
    return ""


# ══════════════════════════════════════════════════════════════════════
#  SMART REMUX SKIP + REMUX RUN
# ══════════════════════════════════════════════════════════════════════
def _tracks_need_fix(fp, sorted_audio, eng_subs):
    """
    Return (needs_fix: bool, reason: str).

    Full checklist — every condition must be true to skip remux:
      1.  Audio count matches expected
      2.  Audio language order correct (highest-priority first)
      3.  Audio language tags correct on every track
      4.  Audio default flag: track 0 = True, rest = False
      5.  Audio forced flag: track 0 = True, rest = False
      6.  Audio track title is blank (we never write titles)
      7.  Subtitle count matches expected (already filtered to keep-list)
      8.  Subtitle language tags correct on every track
      9.  Subtitle default flag = False on every track
      10. Subtitle forced flag = False on every track
      11. Subtitle track title is blank (we never write titles)
      12. Video track name is blank
      13. Container title is blank
    """
    try:
        a_tracks = _audio_tracks(fp)
        s_tracks = _sub_tracks(fp)
    except Exception as e:
        return True, f"probe failed: {e}"

    # ── 1. Audio count ────────────────────────────────────────────────
    if len(a_tracks) != len(sorted_audio):
        return True, (f"audio count mismatch "
                      f"({len(a_tracks)} on disk vs {len(sorted_audio)} expected)")

    # ── 2-6. Per-audio-track checks ───────────────────────────────────
    for i, (on_disk, expected) in enumerate(zip(a_tracks, sorted_audio)):
        # 2. Language order
        if _norm_lang(on_disk["language"]) != _norm_lang(expected["language"]):
            return True, (f"audio[{i}] lang {on_disk['language']!r} "
                          f"≠ expected {expected['language']!r}")
        # 3+4. Default flag
        want_default = (i == 0)
        if bool(on_disk["is_default"]) != want_default:
            return True, (f"audio[{i}] default flag wrong "
                          f"(is {on_disk['is_default']}, want {want_default})")
        # 5. Forced flag
        want_forced = (i == 0)
        if bool(on_disk.get("is_forced", False)) != want_forced:
            return True, (f"audio[{i}] forced flag wrong "
                          f"(is {on_disk.get('is_forced', False)}, want {want_forced})")
        # 6. Track title must be blank (we always write blank titles)
        got_title = (on_disk.get("title") or "").strip()
        if got_title:
            return True, f"audio[{i}] title {got_title!r} should be blank"

    # ── 7. Subtitle count ─────────────────────────────────────────────
    if len(s_tracks) != len(eng_subs):
        return True, (f"sub count mismatch "
                      f"({len(s_tracks)} on disk vs {len(eng_subs)} expected)")

    # ── 8-11. Per-subtitle-track checks ──────────────────────────────
    for i, (on_disk, expected) in enumerate(zip(s_tracks, eng_subs)):
        exp_lang = _norm_lang(expected.get("language", "und"))
        # 8. Language tag
        if _norm_lang(on_disk["language"]) != exp_lang:
            return True, (f"sub[{i}] lang {on_disk['language']!r} "
                          f"≠ expected {exp_lang!r}")
        # 9. Default flag must be False
        if bool(on_disk.get("is_default", False)):
            return True, f"sub[{i}] default flag should be False"
        # 10. Forced flag must be False
        if bool(on_disk.get("is_forced", False)):
            return True, f"sub[{i}] forced flag should be False"
        # 11. Subtitle track title must be blank (we always write blank titles)
        got_title = (on_disk.get("title") or "").strip()
        if got_title:
            return True, f"sub[{i}] title {got_title!r} should be blank"

    # ── 12+13. Container/video title via ffprobe ──────────────────────
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json",
             "-show_format", "-show_streams", "-select_streams", "v", str(fp)],
            capture_output=True, text=True, timeout=30,
        )
        data = json.loads(r.stdout)
        # 12. Video track name must be blank
        for vs in data.get("streams", []):
            vtitle = (vs.get("tags", {}).get("title") or "").strip()
            if vtitle:
                return True, f"video track name not blank: {vtitle!r}"
        # 13. Container title must be blank
        fmt_title = (data.get("format", {}).get("tags", {}).get("title") or "").strip()
        if fmt_title:
            return True, f"container title not blank: {fmt_title!r}"
    except Exception:
        pass  # ffprobe unavailable — skip these two checks

    return False, "already correct"


def _run_remux(src, tmp, sorted_audio, eng_subs, engine,
               manual_delays=None, use_titles=False):
    """
    Execute the remux with a live progress bar, then verify the result.
    Returns True on success, False on failure (tmp is removed on failure).
    """
    src, tmp = Path(src), Path(tmp)
    cmd   = _build_remux_cmd(src, tmp, sorted_audio, eng_subs, engine,
                             manual_delays=manual_delays, use_titles=use_titles)
    fsize = src.stat().st_size
    bar   = LiveBar(fsize, src.stem[:26], phase="⚙ Remux")
    lines = []
    proc  = None
    # mkvmerge: 1 = finished with warnings.  ffmpeg: 1 = FAILED.
    good  = (0, 1) if engine == "mkvmerge" else (0,)

    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, errors="replace", bufsize=1,
        )
        for line in proc.stdout:
            m = re.search(r"Progress:\s*(\d+)%", line)
            p = engine == "ffmpeg" and re.match(r"(\w+)=\s*(\S*)\s*$", line)
            if m:
                bar.advance_to(fsize * int(m.group(1)) // 100)
            elif p:                                # ffmpeg -progress key=value
                if p.group(1) == "total_size" and p.group(2).isdigit():
                    bar.advance_to(min(int(p.group(2)), fsize))
            elif line.strip():
                lines.append(line.strip())
        proc.wait()

        if proc.returncode in good:
            problem = _verify_remux(src, tmp, sorted_audio, eng_subs, manual_delays)
        else:
            problem = f"{engine} failed (exit {proc.returncode})"
        bar.finish(not problem)

        if problem:
            tmp.unlink(missing_ok=True)
            print(f"  {R}✘ Remux rejected: {problem}{X}")
            for ln in lines[-3:]:
                print(f"  {R}{ln[:200]}{X}")
            return False

        if engine == "mkvmerge":
            _mkvpropedit_clean(tmp, sorted_audio, eng_subs, use_titles)
        return True

    except Exception as e:
        bar.finish(False)
        tmp.unlink(missing_ok=True)
        print(f"\n  {R}✘ Remux exception: {e}{X}")
        return False
    finally:
        if proc and proc.poll() is None:           # "Stop" was pressed
            proc.kill()
            proc.wait()
            tmp.unlink(missing_ok=True)


# ══════════════════════════════════════════════════════════════════════
#  DOWNLOAD ENGINE  (parallel with resume, single stream; for Drive and URLs)
# ══════════════════════════════════════════════════════════════════════
class _RangeRejected(RuntimeError):
    """Server did not honour a Range request (fall back to one stream)."""


class _TooBusy(RuntimeError):
    """HTTP 429/503: too many connections. What is downloaded so far is kept."""


class _DriveRefused(RuntimeError):
    """Google Drive does not hand out this file to this login (403/404)."""


class _Damaged(_DriveRefused):
    """The download is not byte for byte the file on Drive."""


def _drive_reason(r):
    """Google's own word for a 403/404, for example downloadQuotaExceeded."""
    try:
        err = r.json()["error"]
        return (err.get("errors") or [{}])[0].get("reason") or err.get("message", "")
    except Exception:
        return ""


def _part_state(part):
    """Path of the small JSON file that records which bytes of a .part are real."""
    part = Path(part)
    return part.with_name(part.name + ".json")


def _discard_part(part):
    Path(part).unlink(missing_ok=True)
    _part_state(part).unlink(missing_ok=True)


def _check_not_html(r):
    if "text/html" in r.headers.get("Content-Type", "").lower():
        raise RuntimeError("got a web page (HTML), not a file — link expired or blocked")


def _parallel_dl(get, part, size, bar, key, n_conn=THREADS):
    """
    Download `size` bytes into `part` with n_conn parallel Range requests.

    get(start, end) must return a streaming response for that byte range.
    Progress of every segment is saved next to the .part file, so a failed or
    interrupted download really resumes when the same file is requested again.
    Raises _RangeRejected if the server refuses Range requests, RuntimeError on
    other failures (the .part is kept for resume).
    """
    part  = Path(part)
    state = _part_state(part)
    segs  = None
    if part.exists() and state.exists() and part.stat().st_size == size:
        try:
            st = json.loads(state.read_text())
            if st["key"] == key and st["size"] == size:
                segs = [list(map(int, s)) for s in st["segs"]]   # [next, end]
        except Exception:
            segs = None

    if segs:
        have = size - sum(e - p + 1 for p, e in segs)
        if not bar.done:                       # not when it only goes on with fewer
            bar.say(f"🔁 resuming from {_fmt_size(have)}")
        bar.set_done(have)
    else:
        _discard_part(part)
        n    = max(1, min(n_conn, size // 1_048_576))
        cs   = size // n
        segs = [[i * cs, size - 1 if i == n - 1 else (i + 1) * cs - 1]
                for i in range(n)]
        with open(part, "wb") as fh:
            fh.truncate(size)

    lock   = threading.Lock()
    cancel = threading.Event()
    last   = [0.0]

    def save(force=False):
        with lock:
            if not force and time.time() - last[0] < 2:
                return
            last[0] = time.time()
            tmp = state.with_name(state.name + ".new")
            tmp.write_text(json.dumps({"key": key, "size": size, "segs": segs}))
            tmp.replace(state)

    def work(seg):
        end, fails = seg[1], 0
        while seg[0] <= end and not cancel.is_set():
            start = seg[0]
            try:
                r = get(start, end)
                try:
                    code = r.status_code
                    if code in (408, 429, 500, 502, 503, 504) and fails + 1 < MAX_RETRY:
                        raise RuntimeError(f"HTTP {code}")
                    if code in (429, 503):
                        raise _TooBusy(f"HTTP {code}, too many connections")
                    # Anything but 206 would put wrong bytes at this offset
                    if code != 206:
                        raise _RangeRejected(f"HTTP {code} for a Range request")
                    cr = re.match(r"bytes (\d+)-", r.headers.get("Content-Range", ""))
                    if cr and int(cr.group(1)) != start:
                        raise _RangeRejected("server sent the wrong byte range")
                    fd = os.open(str(part), os.O_WRONLY)
                    try:
                        for c in r.iter_content(1_048_576):
                            if cancel.is_set():
                                return
                            c = c[:end - seg[0] + 1]
                            if not c:
                                break
                            os.pwrite(fd, c, seg[0])
                            seg[0] += len(c)
                            bar.update(len(c))
                            save()
                    finally:
                        os.close(fd)
                finally:
                    r.close()
                if seg[0] <= end:
                    raise RuntimeError("connection closed early")
            except (_RangeRejected, _TooBusy, _DriveRefused):
                raise
            except Exception as e:
                fails = 1 if seg[0] > start else fails + 1
                if fails >= MAX_RETRY:
                    raise RuntimeError(f"bytes {seg[0]}-{end}: {e}") from e
                cancel.wait(fails * 2)

    ex = ThreadPoolExecutor(max_workers=max(1, min(n_conn, len(segs))))
    try:
        for fut in as_completed([ex.submit(work, s) for s in segs if s[0] <= s[1]]):
            fut.result()
    except BaseException:
        cancel.set()                      # also on Ctrl-C / "Stop" in Colab
        ex.shutdown(wait=True, cancel_futures=True)
        save(force=True)
        raise
    ex.shutdown(wait=True)
    state.unlink(missing_ok=True)


def _stream_dl(get, dst, bar):
    """Single-connection download. get() must return a streaming response."""
    for attempt in range(1, MAX_RETRY + 1):
        try:
            bar.set_done(0)
            r = get()
            try:
                r.raise_for_status()
                _check_not_html(r)
                want = 0
                if not r.headers.get("Content-Encoding"):
                    want = int(r.headers.get("Content-Length", 0))
                if want:
                    bar.total = want
                got = 0
                with open(dst, "wb") as f:
                    for c in r.iter_content(1_048_576):
                        f.write(c)
                        got += len(c)
                        bar.update(len(c))
            finally:
                r.close()
            if want and got != want:
                raise RuntimeError(f"incomplete: {got} of {want} bytes")
            if got == 0:
                raise RuntimeError("server sent an empty file")
            return
        except _DriveRefused:
            raise
        except Exception as e:
            if attempt == MAX_RETRY:
                raise RuntimeError(f"Stream failed: {e}") from e
            time.sleep(attempt)


def _parallel_polite(get, part, size, bar, key):
    """_parallel_dl that goes on with fewer connections when the server is busy."""
    for n, fewer in ((THREADS, STREAM_CONNS), (STREAM_CONNS, 2), (2, 1), (1, 0)):
        try:
            return _parallel_dl(get, part, size, bar, key, n)
        except _TooBusy as e:
            if not fewer:
                if bar.done:                   # keep it: the same link resumes
                    raise
                raise _RangeRejected(str(e)) from e
            bar.say(f"⚠ too many connections — going on with {fewer}", 8)
            time.sleep(3)


# ══════════════════════════════════════════════════════════════════════
#  DRIVE DOWNLOAD  (saved login, public link, Colab login)
# ══════════════════════════════════════════════════════════════════════
def _drive_api_dl(fid, part, size, bar, token):
    """
    Download through the Drive API with the login behind token(force).
    Raises _DriveRefused with Google's reason; the .part is then kept.
    """
    base_url = f"https://www.googleapis.com/drive/v3/files/{fid}"
    params   = {"alt": "media", **_DRIVE_PARAMS}
    tok_ref  = [token()]
    tok_lock = threading.Lock()

    def get(start=None, end=None):
        for _ in range(2):
            used = tok_ref[0]
            h = {"Authorization": f"Bearer {used}"}
            if start is not None:
                h["Range"] = f"bytes={start}-{end}"
            r = _SESSION.get(base_url, params=params, headers=h,
                             stream=True, timeout=(15, 600))
            if r.status_code != 401:
                break
            r.close()
            with tok_lock:
                if tok_ref[0] == used:
                    tok_ref[0] = token(force=True)
        if r.status_code in (403, 404):
            reason = _drive_reason(r)
            r.close()
            if "ateLimitExceeded" in reason:
                raise _TooBusy(f"Google: {reason}")
            if reason == "cannotDownloadAbusiveFile" and "acknowledgeAbuse" not in params:
                params["acknowledgeAbuse"] = "true"
                return get(start, end)
            raise _DriveRefused(f"HTTP {r.status_code} {reason}".strip())
        return r

    try:
        probe = get(0, 0)
        probe.close()
        if probe.status_code == 206:
            total = probe.headers.get("Content-Range", "").rsplit("/", 1)[-1]
            real  = int(total) if total.isdigit() else size
            if real > 0:
                bar.total = real
                try:
                    return _parallel_polite(get, part, real, bar, fid)
                except _RangeRejected as e:
                    bar.say(f"⚠ {e} — single stream", 8)
        _discard_part(part)
        _stream_dl(get, part, bar)
    except _TooBusy as e:
        raise _DriveRefused(str(e)) from e


_SAME_AS_DRIVE = set()                         # downloads whose MD5 was compared


def _check_md5(part, want):
    """Compare a finished download with the MD5 that Google keeps of the file."""
    h = hashlib.md5()
    with open(part, "rb") as fh:
        while buf := fh.read(8 * 1024 * 1024):
            h.update(buf)
    if h.hexdigest() != want:
        _discard_part(part)
        raise _Damaged("the download arrived damaged")


_DRIVE_WAY = ""                                # what worked last, tried first


def _drive_download(fid, dest, size, phase="⬇ DL→Local", public_first=False):
    """
    Download Drive file `fid` to `dest`. Used by every Drive menu. When Google
    refuses one way, the next is tried: this script's login → the public link
    → the Colab login popup that v9.3 used. Returns True on success.
    public_first (menu 3): start with the public link, which is often still
    open when the login's download quota is used up.
    """
    global _DRIVE_WAY
    dest = Path(dest)
    if dest.exists() and size > 0 and dest.stat().st_size == size:
        print(f"  {G}✔ Already cached locally.{X}")
        return True

    dest.parent.mkdir(parents=True, exist_ok=True)
    part   = dest.with_name(f".{fid[:16]}.part")
    single = dest.with_name(f".{fid[:16]}.public")      # never over the .part

    def public(bar):
        try:
            _stream_dl(lambda: _public_drive_get(fid), single, bar)
            if size > 0 and single.stat().st_size != size:
                raise RuntimeError("the public link sent another size")
            _discard_part(part)
            single.replace(part)
        finally:
            single.unlink(missing_ok=True)

    ways = [("login", "", lambda bar: _drive_api_dl(fid, part, size, bar, _token)),
            ("public", "the public link", public)]
    if _SAVED_LOGIN:
        ways.append(("colab", "the Colab login, as in v9.3 (allow the popup)",
                     lambda bar: _drive_api_dl(fid, part, size, bar, _gcloud_token)))
    first = _DRIVE_WAY                                   # the good one first
    if public_first and first in ("", "login"):
        first = "public"
    ways.sort(key=lambda w: w[0] != first)

    want_md5 = ""
    try:
        r = _drive_get(f"files/{fid}", {"fields": "md5Checksum"})
        want_md5 = r.json().get("md5Checksum", "") if r.status_code == 200 else ""
    except Exception:
        pass

    _SAME_AS_DRIVE.discard(str(dest))
    refused = []
    for n, (way, text, download) in enumerate(ways):
        if n:
            print(f"  {C}↻ Trying {text or 'the saved login'}...{X}")
        bar = LiveBar(size or 1, dest.name[:26], phase=phase)
        try:
            download(bar)
            if want_md5:
                _check_md5(part, want_md5)
                _SAME_AS_DRIVE.add(str(dest))
            part.replace(dest)
            bar.total = dest.stat().st_size
            bar.finish(True)
            _DRIVE_WAY = way
            return True
        except Exception as e:
            bar.finish(False)
            print(f"  {Y}⚠ {text or 'Saved login'}: {str(e)[:160]}{X}")
            refused.append(str(e))
            if way != "public" and not isinstance(e, _DriveRefused):
                break                          # network trouble, not a refusal

    print(f"  {R}✘ Drive download failed.{X}")
    if any("uotaExceeded" in e for e in refused):
        print(f"  {Y}   Google's download limit is used up for now. The file is fine: try again\n"
              f"     later, or in Google Drive use ⋮ → Make a copy and paste the copy's link.{X}")
    if _part_state(part).exists():
        print(f"  {C}🔁 Partial download kept — run the same link again to resume.{X}")
    else:
        _discard_part(part)
    return False


def _public_drive_get(fid):
    """Open a publicly shared Drive file through the /uc download page."""
    fb = requests.Session()
    fb.headers.update(DL_HEADERS)
    r1 = fb.get("https://drive.google.com/uc",
                params={"export": "download", "id": fid},
                stream=True, timeout=(15, 60))
    if "text/html" not in r1.headers.get("Content-Type", "").lower():
        return r1
    m       = re.search(r'confirm=([0-9A-Za-z_\-]+)', r1.text)
    confirm = m.group(1) if m else "t"
    for ck in fb.cookies:
        if "download_warning" in ck.name.lower():
            confirm = ck.value
    form = re.search(r'<form[^>]+action="(https://drive\.usercontent\.google\.com/[^"]+)"',
                     r1.text)
    if form:
        fields = dict(re.findall(r'<input[^>]+name="([^"]+)"[^>]+value="([^"]*)"', r1.text))
        return fb.get(form.group(1).replace("&amp;", "&"), params=fields,
                      stream=True, timeout=(15, 600))
    return fb.get("https://drive.google.com/uc",
                  params={"export": "download", "id": fid, "confirm": confirm},
                  stream=True, timeout=(15, 600))


def _drive_download_local(fid, fname, size):
    """Download a Drive file to /content. Returns the local Path or None."""
    local = Path("/content") / _video_name(fname)
    return local if _drive_download(fid, local, size) else None


# ══════════════════════════════════════════════════════════════════════
#  EXTERNAL URL DOWNLOADER  (parallel → fewer connections → stream)
# ══════════════════════════════════════════════════════════════════════
ASK_TIMEOUT = (10, 30)                         # a question, not a download
_LINK_RANGE = {}                               # url → (parallel?, size), used once
_LINK_NAMES = {}                               # url → name the website gave
_REFUSED = {401, 403, 404, 410}
_REFUSED_TEXT = ("The link has expired, was for one use, or works only in the browser "
                 "that opened it. Get a new link and paste it at once.")


class _LinkRefused(RuntimeError):
    """The website does not give this file (any more)."""


def _waiting(text=""):
    """A line that is there only while a website is asked; "" removes it."""
    sys.stdout.write("\r\033[K" + (f"  {D}⏳ {text}{X}" if text else ""))
    sys.stdout.flush()


def _server_range(url):
    """
    Check whether the server supports HTTP Range requests.
    Returns (supports_range: bool, content_length: int).
    """
    if url in _LINK_RANGE:                     # _link_name has just seen it
        return _LINK_RANGE.pop(url)
    try:
        h  = _SESSION.head(
            url, timeout=ASK_TIMEOUT, allow_redirects=True,
            headers={"Accept-Encoding": "identity"},
        )
        if h.status_code not in (405, 403, 520, 521, 522, 523, 524):
            cl = int(h.headers.get("content-length", 0))
            if cl > 0 and h.headers.get("accept-ranges", "").lower() == "bytes":
                return True, cl
    except Exception:
        pass

    try:
        r = _SESSION.get(
            url, headers={"Range": "bytes=0-0"},
            stream=True, timeout=ASK_TIMEOUT, allow_redirects=True,
        )
        try:
            for _ in r.iter_content(16):
                break
        finally:
            r.close()
        if r.status_code == 206:
            cr = r.headers.get("content-range", "")
            try:
                total = int(cr.split("/")[-1])
            except Exception:
                total = int(r.headers.get("content-length", 0))
            return (True, total) if total > 0 else (False, 0)
        if r.status_code == 200:
            return False, int(r.headers.get("content-length", 0))
    except Exception:
        pass

    try:
        r = _SESSION.get(url, stream=True, timeout=ASK_TIMEOUT, allow_redirects=True)
        try:
            for _ in r.iter_content(16):
                break
        finally:
            r.close()
        if r.status_code == 200:
            return False, int(r.headers.get("content-length", 0))
    except Exception:
        pass
    return False, 0


def _url_download(url, part, size, parallel, bar):
    """
    Parallel Range → fewer connections → single stream.
    Servers without Range support go straight to one stream.
    """
    def get(start=None, end=None):
        h = {} if start is None else {"Range": f"bytes={start}-{end}"}
        return _SESSION.get(url, headers=h, stream=True, timeout=TIMEOUT)

    if parallel and size > 0:
        key = hashlib.md5(url.encode()).hexdigest()
        for dl in (_parallel_polite, lambda *a: _parallel_dl(*a, STREAM_CONNS)):
            try:
                dl(get, part, size, bar, key)
                return
            except _RangeRejected as e:
                _discard_part(part)
                bar.set_done(0)
                bar.say(f"⚠ {e} — trying another way", 8)
    _discard_part(part)
    _stream_dl(get, part, bar)


def _link_name(url):
    """
    File name for a download link. When the link itself has none (only a code),
    the website is asked for the real one.
    """
    exts = (".mkv", ".mp4", ".avi", ".mov", ".ts", ".m4v", ".webm", ".zip", ".rar", ".7z")
    if Path(unquote(urlparse(url).path)).suffix.lower() in exts:
        return _safe_name(url)
    if url in _LINK_NAMES:
        return _LINK_NAMES[url]
    try:
        r = _SESSION.get(url, headers={"Range": "bytes=0-0"}, stream=True,
                         timeout=ASK_TIMEOUT)
        if r.status_code in _REFUSED:          # perhaps it only dislikes the Range
            r.close()
            r = _SESSION.get(url, stream=True, timeout=ASK_TIMEOUT)
            if r.status_code in _REFUSED:
                r.close()
                raise _LinkRefused(f"HTTP {r.status_code}")
        try:
            head, final = r.headers.get("Content-Disposition", ""), r.url
            total = r.headers.get("Content-Range", "").rsplit("/", 1)[-1]
            if r.status_code == 206 and total.isdigit():
                _LINK_RANGE[url] = (True, int(total))
        finally:
            r.close()
        m = re.search(r"filename\*\s*=\s*[\w-]*'[^']*'([^;]+)", head, re.I)
        if m:
            real = unquote(m.group(1).strip().strip('"'))
        else:
            m = (re.search(r'filename\s*=\s*"([^"]+)"', head, re.I)
                 or re.search(r"filename\s*=\s*([^;]+)", head, re.I))
            real = unquote(m.group(1).strip()) if m else ""
            try:                               # UTF-8 that was read as Latin-1
                real = real.encode("latin-1").decode("utf-8")
            except UnicodeError:
                pass
        if not real:                           # the link leads to a named file
            last = Path(unquote(urlparse(final).path)).name
            real = last if Path(last).suffix.lower() in exts else ""
        real = re.split(r"[/\\]", real)[-1].strip(". ")
        if real:
            _LINK_NAMES[url] = _safe_name("http://x/" + quote(real, safe=""))
            return _LINK_NAMES[url]
    except _LinkRefused:
        raise
    except Exception:
        pass
    return _safe_name(url)


def _download_external(url, idx, total):
    """
    Download an external URL to /content (parallel → multi → single stream).
    Google Drive file links are downloaded through the Drive API.
    Returns (local_path, drive_dest_path) or (None, None) on failure.
    """
    if _GOOGLE_URL.match(url):
        fid  = _extract_fid(url)
        meta = _drive_meta(fid) if fid else None
        if not meta or meta.get("mimeType", "").startswith("application/vnd.google-apps"):
            print(f"\n{W}[{idx + 1}/{total}]{X} {R}✘ Not a readable Drive file link "
                  f"(for folders use menu 4 or 5).{X}")
            return None, None
        name = _clean_filename(_safe_local(meta["name"]))
        print(f"\n{W}[{idx + 1}/{total}]{X} {Y}{name}{X}")
        local = _drive_download_local(fid, name, int(meta.get("size", 0)))
        return (local, Path(FOLDER) / name) if local else (None, None)

    try:
        name   = _link_name(url)
    except _LinkRefused as e:
        print(f"\n{W}[{idx + 1}/{total}]{X} {R}✘ The website refuses this link ({e}).{X}\n"
              f"  {Y}   {_REFUSED_TEXT}{X}")
        return None, None
    drive_dest = Path(FOLDER) / name
    dest       = Path("/content") / name
    tmp        = Path("/content") / f".{name}.part"

    print(f"\n{W}[{idx + 1}/{total}]{X} {Y}{name}{X}")

    _waiting("Waiting for the website's answer...")
    parallel, size = _server_range(url)
    _waiting()
    if parallel:
        print(f"  {G}✔ Parallel ({THREADS} threads){X}  {_fmt_size(size)}")
    else:
        print(f"  {Y}⚡ Stream mode{X}  "
              f"{_fmt_size(size) if size else 'unknown size'}")

    # Return cached copy if it matches expected size
    if dest.exists() and size > 0 and dest.stat().st_size == size:
        print(f"  {G}✔ Already cached — {_fmt_size(size)}{X}")
        return dest, drive_dest

    bar = LiveBar(size or 1, name[:26], phase="↓ Download")
    try:
        _url_download(url, tmp, size, parallel, bar)
        tmp.replace(dest)
        bar.total = dest.stat().st_size
        bar.finish()
        return dest, drive_dest
    except Exception as e:
        bar.finish(False)
        if re.search(r"\b(401|403|404|410)\b", str(e)):
            print(f"  {R}✘ The website refuses this link.{X}\n  {Y}   {_REFUSED_TEXT}{X}")
        else:
            print(f"  {R}✘ Failed: {e}{X}")
        if _part_state(tmp).exists():
            print(f"  {C}🔁 Partial download kept — enter the same URL again to resume.{X}")
        else:
            _discard_part(tmp)
        return None, None


# ══════════════════════════════════════════════════════════════════════
#  ZIP HELPERS  (shared by Menu [2] and Menu [3])
# ══════════════════════════════════════════════════════════════════════
def _extract_zip_with_progress(local_zip, extract_dir):
    """
    Run unzip with live per-file progress reporting.
    Returns True on success.
    """
    print(f"\n  {C}{'─' * 66}{X}")
    print(f"  {C}📦 EXTRACTING  {D}{local_zip.name[:55]}{X}")
    print(f"  {C}{'─' * 66}{X}")

    r_list = subprocess.run(
        ["unzip", "-l", str(local_zip)],
        capture_output=True, text=True, errors="replace", timeout=300,
    )
    zip_file_list   = []
    zip_uncompressed = 0

    if r_list.returncode == 0:
        for ln in r_list.stdout.splitlines():
            ln = ln.strip()
            mm = re.match(r"^\s*(\d+)\s+\S+\s+\S+\s+(.+)$", ln)
            if mm and not ln.startswith("---") and not ln.lower().startswith("length"):
                try:
                    fsz = int(mm.group(1))
                    fnm = mm.group(2).strip()
                    zip_file_list.append((fsz, fnm))
                    zip_uncompressed += fsz
                except ValueError:
                    pass

    print(f"  {D}Archive: {len(zip_file_list)} item(s)  "
          f"Uncompressed: {_fmt_size(zip_uncompressed)}{X}\n")

    extracted_count = 0
    extracted_bytes = 0
    damaged         = []
    t0              = time.time()

    proc = subprocess.Popen(
        ["unzip", "-o", "-P", "", str(local_zip), "-d", str(extract_dir)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, errors="replace", bufsize=1,
    )

    for line in proc.stdout:
        line = line.rstrip()
        if not line:
            continue
        llow = line.lower().lstrip()

        if llow.startswith("inflating:") or llow.startswith("extracting:"):
            parts   = line.split(":", 1)
            relpath = parts[1].strip() if len(parts) > 1 else line
            crc     = re.search(r"\s+bad CRC [0-9a-f]+.*$", relpath)
            if crc:
                relpath = relpath[:crc.start()]
            relname = Path(relpath).name
            if crc:
                damaged.append(relname)
            fsz     = 0
            for ms, mn in zip_file_list:
                if mn.endswith(relname) or mn == relpath:
                    fsz = ms
                    break
            extracted_bytes += fsz
            extracted_count += 1
            pct = (extracted_bytes / zip_uncompressed * 100) if zip_uncompressed else 0
            ela = time.time() - t0
            spd = extracted_bytes / ela / 1_048_576 if ela > 0.1 else 0
            bf  = int(28 * min(pct / 100, 1.0))
            bbar = f"{G}{'▣' * bf}{D}{'▢' * (28 - bf)}{X}"
            print(
                f"  {G}[{extracted_count}]{X} [{bbar}] {pct:5.1f}%  "
                f"{Y}{_fmt_size(fsz):>10}{X}  {C}{relname[:40]}{X}  "
                f"{D}{spd:.1f} MB/s{X}" + (f"  {R}✘ damaged{X}" if crc else "")
            )
        elif llow.startswith("archive:"):
            pass                               # its name may hold "error", "bad"...
        elif llow.startswith("creating:"):
            parts   = line.split(":", 1)
            relpath = parts[1].strip() if len(parts) > 1 else line
            print(f"  {D}  📁 {Path(relpath).name[:55]}{X}")
        elif re.search(r"error|cannot|failed|bad", llow):
            print(f"  {R}  ⚠ {line[:80]}{X}")

    proc.wait()
    if proc.returncode not in (0, 1):   # 1 = extracted with warnings
        print(f"\n  {R}✘ Extraction failed (exit {proc.returncode}){X}"
              + (f"  {Y}ZIP is password protected.{X}" if proc.returncode == 82 else ""))
        if damaged:
            print(f"  {R}  {len(damaged)} of {extracted_count} files in this ZIP are damaged.{X}")
            if str(local_zip) in _SAME_AS_DRIVE:
                print(f"  {Y}   The download is exactly the ZIP that is on Google Drive, so that ZIP\n"
                      f"     itself is damaged. Trying again will not help: use another copy.{X}")
            else:
                print(f"  {Y}   Perhaps only the download is damaged: try once more.{X}")
        return False

    ela = time.time() - t0
    avg = zip_uncompressed / ela / 1_048_576 if ela > 0 else 0
    print(f"\n  {G}✔ Extraction complete{X}  {extracted_count} file(s)  "
          f"{_fmt_size(zip_uncompressed)}  avg {avg:.1f} MB/s  {int(ela)}s")
    return True


def _fresh_dir(path):
    """Empty folder for one ZIP, so files of an earlier run never mix in."""
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True)
    return path


def _finish_dir(path):
    """Remove the ZIP folder unless it still holds videos that failed."""
    if any(f.is_file() and f.suffix.lower() in _VIDEO_EXTS for f in path.rglob("*")):
        print(f"  {Y}⚠ Failed file(s) kept in {path}{X}")
    else:
        shutil.rmtree(path, ignore_errors=True)


def _process_video_files_from_dir(extract_dir, folder_name, new_folder_id, tok,
                                  source_label="ZIP", ask_und=True):
    """
    Remux and upload all video files found inside extract_dir.
    Returns (ok_count, fail_count).
    """
    VIDEO_EXTS  = {".mkv", ".mp4", ".avi", ".mov", ".ts", ".m4v", ".webm"}
    video_files = sorted(
        f for f in extract_dir.rglob("*")
        if f.is_file() and f.suffix.lower() in VIDEO_EXTS
    )

    if not video_files:
        print(f"  {Y}⚠ No video files found inside {source_label} — skipped.{X}")
        return 0, 1

    # ── Contents table (parallel probe) ──────────────────────────────
    print(f"\n  {M}{'─' * 66}{X}")
    print(f"  {M}📋 {source_label} CONTENTS — {len(video_files)} video file(s){X}")
    print(f"  {M}{'─' * 66}{X}")

    def _probe_file(vf):
        with ThreadPoolExecutor(max_workers=2) as _ex:
            return _ex.submit(_audio_tracks, vf).result(), \
                   _ex.submit(_sub_tracks,   vf).result()

    with ThreadPoolExecutor(max_workers=min(len(video_files), 8)) as _pex:
        probe_results = list(_pex.map(_probe_file, video_files))

    meta_cache = []
    for i, vf in enumerate(video_files):
        sz            = vf.stat().st_size
        aud, subs     = probe_results[i]
        eng_s         = _filter_subs(subs)   # keep only tam/tel/mal/kan/hin/eng/kor
        sorted_a      = sorted(aud, key=lambda t: _lang_pri(t["language"]))
        langs         = " + ".join(t["language"] for t in sorted_a) if sorted_a else "?"
        engine        = "mkv" if vf.suffix.lower() == ".mkv" else "ff"
        meta_cache.append((aud, subs, sorted_a, eng_s))
        sub_col = f"{G}{len(eng_s)}sub✔{X}" if eng_s else f"{D} — {X}"
        print(
            f"  {G}[{i + 1}]{X} {Y}{_fmt_size(sz):>9}{X} {D}{engine:>3}{X}  "
            f"{C}{langs[:22]:<22}{X}  sub:{sub_col}  {W}{vf.name[:42]}{X}"
        )
    print(f"  {M}{'─' * 66}{X}\n")

    if _RENAME:
        _RENAME["single"] = len(video_files) == 1
    ok = fail = 0
    for vi, vf in enumerate(video_files):
        print(f"\n  {W}[{vi + 1}/{len(video_files)}]{X} {Y}{vf.name[:55]}{X}")
        out_name = _clean_filename(vf.name)
        if out_name != vf.name:
            print(f"  {Y}✎ Renamed: {vf.name} → {out_name}{X}")
        print(f"\n  {C}🤖 Auto-Fix:{X} {Y}{out_name[:60]}{X}")
        try:
            success = auto_fix_v6(vf, dest_folder_id=new_folder_id,
                                  dest_name=out_name, ask_und=ask_und)
        except Exception as e:
            print(f"  {R}✘ Auto-Fix exception: {e}{X}")
            success = False
        # free disk after success; a failed file is kept for a manual retry
        for _f in ({vf} if success else ()):
            try:
                if _f.exists():
                    _f.unlink()
            except Exception:
                pass
        if success:
            ok += 1
        else:
            fail += 1

    return ok, fail


# ══════════════════════════════════════════════════════════════════════
#  AUTO-FIX v6 ENGINE
# ══════════════════════════════════════════════════════════════════════
def _fast_fix_possible(fp, sorted_audio, eng_subs):
    """
    True when the ONLY problems are metadata (titles / language tags /
    default+forced flags / video name / container title), i.e. same tracks in
    the same order.  mkvpropedit can fix those in place in ~1 s, no remux.
    """
    try:
        a = _audio_tracks(fp)
        s = _sub_tracks(fp)
    except Exception:
        return False
    if len(a) != len(sorted_audio) or len(s) != len(eng_subs):
        return False
    if any(x["idx"] != y["idx"] for x, y in zip(a, sorted_audio)):
        return False
    if any(x["abs_index"] != y["abs_index"] for x, y in zip(s, eng_subs)):
        return False
    return True


def auto_fix_v6(fp, known_fid=None, drive_dest=None,
                 dest_folder_id=None, dest_name=None, ask_und=True):
    """
    Core fix routine (shared by ALL menus):
      1. Probe audio + subtitle tracks in parallel.
      2. Sort audio so the highest-priority language is track 0.
      3. Keep priority-language and untagged subtitles.
      4. Remux with mkvmerge (MKV) or ffmpeg (other containers).
      5. Verify the result, then free the LOCAL source file.
      6. Upload result to Drive via resumable API.
    dest_folder_id: if given, upload result as a NEW file into that Drive
                    folder (used by ZIP menus 2 & 3) instead of PATCH/overwrite.
    dest_name:      final file name for that upload (defaults to fp.name).
    ask_und:        True = ask for a language code for 'und' audio tracks;
                    False = keep them as 'und' (no prompt, just a note).
    Returns a true value on success: "patched", "created", "copy" (original
    not changed, copy saved) or "unchanged" (was already correct).
    """
    fp = Path(fp)

    with ThreadPoolExecutor(max_workers=2) as _ex:
        before_audio = _ex.submit(_audio_tracks, fp).result()
        before_subs  = _ex.submit(_sub_tracks,   fp).result()

    if not before_audio:
        print(f"  {Y}⚠ No audio tracks — skipped.{X}")
        _rm_local(fp)                              # free the Colab disk
        return False

    # If any audio track is 'und', ask once then continue automatically
    if ask_und:
        _prompt_und_langs(before_audio)

    sorted_audio = sorted(before_audio, key=lambda t: _lang_pri(t["language"]))
    eng_subs     = _filter_subs(before_subs)   # keep only tam/tel/mal/kan/hin/eng/kor
    dropped_subs = len(before_subs) - len(eng_subs)
    engine       = "mkvmerge" if fp.suffix.lower() == ".mkv" else "ffmpeg"
    drive_fp     = Path(drive_dest) if drive_dest else fp
    out_name     = dest_name or fp.name
    if dest_folder_id:
        drive_fp = Path(out_name)

    print(f"\n  {C}⚡ Auto-Fix v6{X}  {D}Engine: {engine}{X}")
    if before_audio != sorted_audio:
        print(f"  {Y}↕ Audio reorder → [{sorted_audio[0]['language']}] will be track 0{X}")
    else:
        print(f"  {G}✔ Audio order already correct{X}")
    if eng_subs:
        drop_note = f"  {D}({dropped_subs} other-lang sub(s) removed){X}" if dropped_subs else ""
        print(f"  {G}✔ {len(eng_subs)} subtitle(s) kept (tam/tel/mal/kan/hin/eng/kor/untagged){X}{drop_note}")
    else:
        note = f"  {D}({dropped_subs} other-lang sub(s) removed){X}" if dropped_subs else ""
        print(f"  {D}  no subtitles{X}{note}")
    print()

    # ── v9.0: Smart remux skip ────────────────────────────────────────
    needs_fix, reason = _tracks_need_fix(fp, sorted_audio, eng_subs)
    if not needs_fix:
        print(f"  {G}⚡ SMART SKIP:{X} tracks already correct — remux not needed.")
        print(f"  {D}  ({reason}){X}")
        if dest_folder_id:
            res = _upload_to_drive(fp, drive_fp, None, dest_folder_id=dest_folder_id)
            if res:
                print(f"  {G}✔ Fix complete (no remux)!{X}  {Y}{_UPLOADED}{X}")
            return res
        # v9.2 FIX: a freshly downloaded local file (menu 1) has NO copy on
        # Drive yet — a smart skip must still upload it, not just return.
        if not known_fid and drive_dest and _is_local(fp):
            res = _upload_to_drive(fp, drive_fp, None)
            if res:
                print(f"  {G}✔ Fix complete (no remux)!{X}  {Y}{_UPLOADED}{X}")
            return res
        if known_fid and _rename_drive_file(known_fid, fp, drive_fp.name):
            return "renamed"
        print(f"  {G}✔ Fix complete (no remux)!{X}  {Y}{drive_fp.name[:55]}{X}")
        return "unchanged"
    else:
        print(f"  {Y}⚙ Fix required:{X} {D}{reason}{X}")

    # v9.2: und audio kept as-is (menu 2) — just mention it at fix/remux time
    if not ask_und:
        for _t in before_audio:
            if _t.get("language", "und") == "und":
                _nm = _t.get("title") or f"idx {_t.get('idx', '?')}"
                print(f"  {Y}ℹ Audio '{_nm}' language is 'und' — kept as original 'und'.{X}")

    # ── v9.2: FAST FIX — metadata-only problems, fix in place (no remux) ──
    # Only for local MKV files (menus 1, 2, 3). Drive-patch menus (4, 5)
    # keep the normal path.
    fast_done = False
    if (fp.suffix.lower() == ".mkv" and not known_fid and _is_local(fp)
            and _fast_fix_possible(fp, sorted_audio, eng_subs)):
        print(f"  {C}⚡ Fast fix:{X} metadata only — mkvpropedit in-place (no remux)")
        _mkvpropedit_clean(fp, sorted_audio, eng_subs)
        still, why = _tracks_need_fix(fp, sorted_audio, eng_subs)
        if not still:
            fast_done = True
            tmp = fp
        else:
            print(f"  {Y}⚠ Fast fix incomplete ({why}) — full remux.{X}")

    if not fast_done:
        # Download from Drive FUSE to local NVMe if needed (improves remux speed)
        src = fp
        if known_fid and not _is_local(fp):
            try:
                tok  = _token()
                meta = _SESSION.get(
                    f"https://www.googleapis.com/drive/v3/files/{known_fid}",
                    params={"fields": "size,name", **_DRIVE_PARAMS},
                    headers={"Authorization": f"Bearer {tok}"},
                    timeout=15,
                )
                if meta.status_code == 200:
                    info = meta.json()
                    sz   = int(info.get("size", 0))
                    nm   = info.get("name", fp.name)
                    if sz > 0:
                        local = _drive_download_local(known_fid, nm, sz)
                        if local:
                            src = local
            except Exception as ex:
                print(f"  {Y}⚠ Local DL skipped ({ex}) — using Drive FUSE{X}")

        tmp = _free_path(Path("/content") / (src.stem[:60] + "_AUTOFIX_TMP" + src.suffix))
        ok  = _run_remux(src, tmp, sorted_audio, eng_subs, engine)

        if not ok:
            print(f"  {Y}ℹ Nothing was overwritten or uploaded.{X}")
            return False

        # Free the local source to reclaim disk space (never a Drive file)
        for _f in {src, fp}:
            if _f.exists() and _is_local(_f) and _f != tmp:
                try:
                    _sz = _f.stat().st_size
                    _f.unlink(missing_ok=True)
                    print(f"  {D}🗑 Source freed ({_fmt_size(_sz)}) — starting upload.{X}")
                except Exception:
                    pass

    if dest_folder_id:
        result = _upload_to_drive(tmp, drive_fp, None, dest_folder_id=dest_folder_id)
    else:
        result = _upload_to_drive(tmp, drive_fp, known_fid)
    if result:
        print(f"\n  {G}✔ Fix complete!{X}  {Y}{_UPLOADED}{X}")
    return result


def _try_fix(*args, **kw):
    """auto_fix_v6 that never lets one bad file stop the whole queue."""
    try:
        return auto_fix_v6(*args, **kw)
    except Exception as e:
        print(f"  {R}✘ Auto-Fix exception: {e}{X}")
        return False


# Public alias used by some external callers
auto_fix_silent = auto_fix_v6


# ══════════════════════════════════════════════════════════════════════
#  MANUAL TRACK EDITOR  (used by Menu [6])
# ══════════════════════════════════════════════════════════════════════
def _manual_edit_all_tracks(audio_tracks, sub_tracks):
    """
    Interactive editor: show every audio + subtitle track in a table.
    The user edits title + language for each track in one pass.
    Press Enter to keep the current value; type 'x' to cancel this file.
    Returns (edited_audio_list, edited_sub_list), or None when cancelled.
    """
    print(f"\n{M}{'═' * 68}{X}")
    print(f"  {M}✏  MANUAL TRACK EDITOR{X}")
    print(f"  {D}Press Enter = keep current value.   - = clear title.   x = cancel this file.{X}")
    print(f"{M}{'═' * 68}{X}")

    # Display current state — show effective player name when title is blank
    print(f"\n  {C}🔊 Audio Tracks:{X}")
    for t in audio_tracks:
        dflt      = f"{G}★ default{X}" if t["is_default"] else f"{D}no{X}"
        raw_title = t.get("title") or ""
        show      = raw_title or f"{D}(→ will use: {_lang_display(t['language'])}){X}"
        print(
            f"    [{t['track_num']}] Lang:{C}{t['language']:<5}{X}  "
            f"Title:{Y}{raw_title[:35]:<35}{X}  {show}  "
            f"Codec:{t['codec']} {t['channels']}ch  {dflt}"
        )
    if sub_tracks:
        print(f"\n  {C}💬 Subtitle Tracks:{X}")
        for s in sub_tracks:
            dflt      = f"{G}★ default{X}" if s["is_default"] else f"{D}no{X}"
            raw_title = s.get("title") or ""
            show      = raw_title or f"{D}(→ will use: {_lang_display(s['language'])}){X}"
            print(
                f"    [{s['track_num']}] Lang:{C}{s['language']:<5}{X}  "
                f"Title:{Y}{raw_title[:35]:<35}{X}  {show}  "
                f"Codec:{s['codec']}  {dflt}"
            )
    else:
        print(f"  {D}  (no subtitle tracks){X}")

    print(f"\n{C}{'─' * 68}{X}")
    print(f"  {W}Enter new values below  {D}(Enter = keep · - = clear title · x = cancel):{X}\n")

    new_audio = copy.deepcopy(audio_tracks)
    new_subs  = copy.deepcopy(sub_tracks)

    def _ask(prompt, current):
        try:
            val = _input(f"    {prompt} [{C}{current}{X}]: ").strip()
        except (EOFError, KeyboardInterrupt):
            return None
        if val.lower() == "x":
            return None
        if val == "-":
            return ""
        return val if val else current

    # Edit audio tracks
    print(f"  {C}🔊 Audio — edit each track:{X}")
    for t in new_audio:
        print(f"\n  {W}Audio [{t['track_num']}]  "
              f"title:{Y}{t['title'] or ''}{X}  lang:{C}{t['language']}{X}")
        v = _ask("New title  (Enter=keep, x=cancel file)", t["title"] or "")
        if v is None:
            return None
        t["title"] = v
        v = _ask("New lang   (e.g. tam/eng/hin, Enter=keep, x=cancel file)", t["language"])
        if v is None:
            return None
        t["language"] = _norm_lang(v) if v and v != t["language"] else t["language"]

    # Edit subtitle tracks
    if new_subs:
        print(f"\n  {C}💬 Subtitles — edit each track:{X}")
        for s in new_subs:
            print(f"\n  {W}Subtitle [{s['track_num']}]  "
                  f"title:{Y}{s['title'] or ''}{X}  lang:{C}{s['language']}{X}")
            v = _ask("New title  (Enter=keep, x=cancel file)", s["title"] or "")
            if v is None:
                return None
            s["title"] = v
            v = _ask("New lang   (e.g. eng/tam, Enter=keep, x=cancel file)", s["language"])
            if v is None:
                return None
            s["language"] = _norm_lang(v) if v and v != s["language"] else s["language"]

    # Re-sort by priority after all edits so the summary reflects final order
    new_audio = sorted(new_audio, key=lambda t: _lang_pri(t["language"]))
    new_subs  = sorted(new_subs,  key=lambda s: _lang_pri(s.get("language", "und")))

    # Summary — shown in priority order
    print(f"\n{G}{'─' * 68}{X}")
    print(f"  {G}✔ Updated track list (sorted by priority):{X}")
    print(f"  {D}  Player will show these names:{X}")
    for i, t in enumerate(new_audio):
        marker    = f" {G}★ default+forced{X}" if i == 0 else ""
        disp_name = t.get("title") or _lang_display(t["language"])
        print(f"    {G}Audio [{i}]{X}  "
              f"lang:{C}{t['language']:<5}{X}  "
              f"player-name:{Y}{disp_name}{X}{marker}")
    filtered_subs = _filter_subs(new_subs)
    dropped = [s for s in new_subs if s not in filtered_subs]
    for i, s in enumerate(filtered_subs):
        disp_name = s.get("title") or _lang_display(s.get("language", "und"))
        print(f"    {C}Sub   [{i}]{X}  "
              f"lang:{C}{s.get('language', 'und'):<5}{X}  "
              f"player-name:{Y}{disp_name}{X}")
    if dropped:
        print(f"    {Y}⚠ {len(dropped)} subtitle(s) outside tam/tel/mal/kan/hin/eng/kor "
              f"will be dropped: {', '.join(s['language'] for s in dropped)}{X}")
    print(f"{G}{'─' * 68}{X}\n")

    return new_audio, new_subs


# ══════════════════════════════════════════════════════════════════════
#  MENU [1] — Download → Auto-Rename → Auto-Fix → Upload
# ══════════════════════════════════════════════════════════════════════
def run_fix_and_upload(first_url=None):
    """[1] Also used for a link pasted at the main menu (first_url)."""
    global _RENAME
    if not _install_tools():
        return

    print(f"\n{M}{'═' * 68}{X}")
    print(f"  {M}📥 Download → Auto-Rename → Auto-Fix → Upload to Drive{X}")
    print(f"  {W}Enter URLs (one per line). Blank line to start  "
          f"{D}(type 0 to cancel):{X}")
    print(f"{M}{'═' * 68}{X}\n")

    urls = [first_url] if first_url else []
    while True:
        try:
            raw = _input(f"  {D}URL {len(urls) + 1}: {X}").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not raw:
            break
        if raw in ("0", "back", "cancel", "q", "quit"):
            print(f"  {Y}↩ Cancelled — returning to menu.{X}")
            return
        if raw.startswith(("http://", "https://")) and "." in raw and len(raw) > 12:
            urls.append(raw)
            print(f"    {G}✔ {D}{raw[:70]}{X}")
        else:
            print(f"    {R}⚠ Not a valid URL — skipped.  {D}(type 0 to cancel){X}")

    if not urls:
        print(f"\n  {Y}No URLs entered.{X}")
        return

    print(f"\n  {G}✔ {len(urls)} URL(s) queued.{X}")
    try:
        plans = _plan_links(urls)
    except (EOFError, KeyboardInterrupt):
        return
    print(f"{'─' * 68}\n")
    ok = fail = 0

    for i, url in enumerate(urls):
        if plans[i] == "dead":                 # said above already
            fail += 1
            continue
        _RENAME = plans[i]
        local_path, drive_path = _download_external(url, i, len(urls))
        if local_path is None:
            fail += 1
            print(f"\n{'─' * 68}")
            continue
        print(f"  {G}✔ File: {Y}{local_path.name}{X}")
        print(f"\n  {C}🤖 Auto-Fix:{X} {Y}{local_path.name}{X}")
        if _try_fix(local_path, known_fid=None, drive_dest=drive_path):
            ok += 1
        else:
            fail += 1
        print(f"\n{'─' * 68}")

    print(f"\n{'═' * 68}")
    print(f"  {G}✔ Done: {ok}{X}   {R}✘ Failed: {fail}{X}   Saved to: {Y}{FOLDER}{X}")
    print(f"{'═' * 68}\n")


# ══════════════════════════════════════════════════════════════════════
#  MENU [2] — Direct ZIP URL → Download → Extract → Remux → Upload
# ══════════════════════════════════════════════════════════════════════
def direct_zip_downloader():
    if not _install_tools():
        return
    _ensure_unzip()

    print(f"\n{M}{'═' * 68}{X}")
    print(f"  {M}📦 DIRECT ZIP URL → EXTRACT → AUTO-RENAME → AUTO-FIX → UPLOAD{X}")
    print(f"  {W}Paste direct ZIP URLs (one per line). "
          f"Blank line to start  {D}(type 0 to cancel):{X}")
    print(f"{M}{'═' * 68}{X}\n")

    zip_urls = []
    while True:
        try:
            raw = _input(f"  {D}ZIP URL {len(zip_urls) + 1}: {X}").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not raw:
            break
        if raw in ("0", "back", "cancel", "q", "quit"):
            print(f"  {Y}↩ Cancelled — returning to menu.{X}")
            return
        if _GOOGLE_URL.match(raw):
            print(f"    {R}⚠ Google Drive link — use menu 3 for this ZIP.{X}")
        elif raw.startswith(("http://", "https://")):
            zip_urls.append(raw)
            print(f"    {G}✔ {D}{raw[:60]}{X}")
        else:
            print(f"    {R}⚠ Not a URL — skipped.  {D}(type 0 to cancel){X}")

    if not zip_urls:
        print(f"\n  {Y}No valid ZIP URLs entered.{X}")
        return

    try:
        folder_name = _input(
            f"\n  {W}New Drive folder name  {D}(0 to cancel){W}: {X}"
        ).strip()
    except (EOFError, KeyboardInterrupt):
        return
    if not folder_name or folder_name in ("0", "back", "cancel", "q", "quit"):
        print(f"  {Y}↩ Cancelled — returning to menu.{X}")
        return
    _set_rename(folder_name)                   # no question: episodes are always renamed

    try:
        tok = _token()
    except RuntimeError as e:
        print(f"  {R}✘ Auth error: {e}{X}")
        return

    parent_id = _get_folder_id(tok)
    if not parent_id:
        print(f"  {R}✘ Could not resolve parent folder ID.{X}")
        return

    new_folder_id = None                       # made after the first good download

    total_ok = total_fail = 0

    for zip_idx, url in enumerate(zip_urls):
        zip_name = _safe_name(url)
        if not zip_name.lower().endswith(".zip"):
            zip_name = Path(zip_name).stem + ".zip"
        local_zip = Path("/content") / zip_name
        tmp_zip   = Path("/content") / f".{zip_name}.part"

        parallel, size = _server_range(url)
        dl_ok = False

        if local_zip.exists() and size > 0 and local_zip.stat().st_size == size:
            print(f"  {G}✔ Already cached locally — {_fmt_size(size)}{X}")
            dl_ok = True
        else:
            bar = LiveBar(size or 1, zip_name[:26], phase="↓ ZIP DL")
            try:
                _url_download(url, tmp_zip, size, parallel, bar)
                tmp_zip.replace(local_zip)
                bar.finish(True)
                dl_ok = True
            except Exception as e:
                bar.finish(False)
                print(f"  {R}✘ ZIP download failed: {e}{X}")
                if _part_state(tmp_zip).exists():
                    print(f"  {C}🔁 Partial download kept — enter the same URL "
                          f"again to resume.{X}")
                else:
                    _discard_part(tmp_zip)

        if not dl_ok:
            total_fail += 1
            print(f"\n{'─' * 68}")
            continue

        extract_dir = _fresh_dir(
            Path("/content") / f"_dzip_{hashlib.md5(url.encode()).hexdigest()[:10]}")

        if not _extract_zip_with_progress(local_zip, extract_dir):
            local_zip.unlink(missing_ok=True)
            shutil.rmtree(extract_dir, ignore_errors=True)
            total_fail += 1
            print(f"\n{'─' * 68}")
            continue

        local_zip.unlink(missing_ok=True)
        new_folder_id = new_folder_id or _create_drive_folder(
            folder_name, parent_id, _token())
        if not new_folder_id:
            shutil.rmtree(extract_dir, ignore_errors=True)
            total_fail += 1
            continue
        z_ok, z_fail = _process_video_files_from_dir(
            extract_dir, folder_name, new_folder_id, tok, ask_und=False
        )
        total_ok   += z_ok
        total_fail += z_fail
        _finish_dir(extract_dir)
        print(f"\n  {G}ZIP {zip_idx + 1} done{X} — {G}✔ {z_ok}{X}  {R}✘ {z_fail}{X}")
        print(f"{'─' * 68}")

    print(f"\n{'═' * 68}")
    print(f"  {G}✔ Total uploaded: {total_ok}{X}   {R}✘ Failed: {total_fail}{X}")
    print(f"  Saved to: {Y}{FOLDER}/{folder_name}{X}")
    print(f"{'═' * 68}\n")


# ══════════════════════════════════════════════════════════════════════
#  MENU [3] — G-Drive ZIP → Extract → Remux → Upload
# ══════════════════════════════════════════════════════════════════════
def gdrive_zip_extractor():
    if not _install_tools():
        return
    _ensure_unzip()

    print(f"\n{M}{'═' * 68}{X}")
    print(f"  {M}🗜  G-DRIVE ZIP EXTRACTOR → REMUX → UPLOAD{X}")
    print(f"  {W}Paste Drive ZIP share URLs (one per line). "
          f"Blank line to start  {D}(type 0 to cancel):{X}")
    print(f"{M}{'═' * 68}{X}\n")

    zip_entries = []
    while True:
        try:
            raw = _input(f"  {D}ZIP URL {len(zip_entries) + 1}: {X}").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not raw:
            break
        if raw in ("0", "back", "cancel", "q", "quit"):
            print(f"  {Y}↩ Cancelled — returning to menu.{X}")
            return
        fid = _extract_fid(raw)
        if fid:
            zip_entries.append(fid)
            print(f"    {G}✔ ID: {fid}{X}")
        else:
            print(f"    {R}⚠ Could not parse Drive file ID — skipped.  "
                  f"{D}(type 0 to cancel){X}")

    if not zip_entries:
        print(f"\n  {Y}No valid ZIP URLs entered.{X}")
        return

    try:
        folder_name = _input(
            f"\n  {W}New Drive folder name  {D}(0 to cancel){W}: {X}"
        ).strip()
    except (EOFError, KeyboardInterrupt):
        return
    if not folder_name or folder_name in ("0", "back", "cancel", "q", "quit"):
        print(f"  {Y}↩ Cancelled — returning to menu.{X}")
        return
    _set_rename(folder_name)                   # no question: episodes are always renamed

    try:
        tok = _token()
    except RuntimeError as e:
        print(f"  {R}✘ Auth error: {e}{X}")
        return

    parent_id = _get_folder_id(tok)
    if not parent_id:
        print(f"  {R}✘ Could not resolve parent folder ID.{X}")
        return

    new_folder_id = None                       # made after the first good download

    total_ok = total_fail = 0

    for zip_idx, fid in enumerate(zip_entries):
        print(f"\n{W}[ZIP {zip_idx + 1}/{len(zip_entries)}]{X}  {C}ID: {fid}{X}")
        fname = _get_fname(fid)
        if not fname:
            print(f"  {R}✘ Could not resolve ZIP filename — skipped.{X}")
            total_fail += 1
            continue
        print(f"  {G}✔ {fname}{X}")

        local_zip = Path("/content") / _safe_local(fname)
        zip_size  = int((_drive_meta(fid) or {}).get("size", 0))

        if not _drive_download(fid, local_zip, zip_size, "⬇ ZIP DL", public_first=True):
            total_fail += 1
            continue

        extract_dir = _fresh_dir(Path("/content") / f"_zip_{fid[:16]}")

        if not _extract_zip_with_progress(local_zip, extract_dir):
            local_zip.unlink(missing_ok=True)
            shutil.rmtree(extract_dir, ignore_errors=True)
            total_fail += 1
            continue

        local_zip.unlink(missing_ok=True)
        new_folder_id = new_folder_id or _create_drive_folder(
            folder_name, parent_id, _token())
        if not new_folder_id:
            shutil.rmtree(extract_dir, ignore_errors=True)
            total_fail += 1
            continue
        z_ok, z_fail = _process_video_files_from_dir(
            extract_dir, folder_name, new_folder_id, tok
        )
        total_ok   += z_ok
        total_fail += z_fail
        _finish_dir(extract_dir)
        print(f"\n  {G}ZIP {zip_idx + 1} done{X} — {G}✔ {z_ok}{X}  {R}✘ {z_fail}{X}")
        print(f"{'─' * 68}")

    print(f"\n{'═' * 68}")
    print(f"  {G}✔ Total uploaded: {total_ok}{X}   {R}✘ Failed: {total_fail}{X}")
    print(f"  Folder: {Y}{FOLDER}/{folder_name}{X}")
    print(f"{'═' * 68}\n")


# ══════════════════════════════════════════════════════════════════════
#  MENU [4] — GDrive Clone → Auto-Remux → PATCH back to Drive
# ══════════════════════════════════════════════════════════════════════
def gdrive_clone_to_colab():
    """[4] Clone Drive file(s)/folder → remux → PATCH back in-place. Supports multiple URLs."""
    print(f"\n{M}{'═' * 68}{X}")
    print(f"  {M}📂 [4] GDRIVE CLONE → REMUX → PATCH BACK TO DRIVE  v9.9{X}")
    print(f"  {W}Paste Google Drive FILE or FOLDER share URLs.{X}")
    print(f"  {D}One URL per line · blank line = start · type 0 to cancel{X}")
    print(f"{M}{'═' * 68}{X}\n")

    raw_urls = []
    while True:
        try:
            raw = _input(f"  {D}URL {len(raw_urls) + 1}: {X}").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not raw:
            break
        if raw in ("0", "back", "cancel", "q", "quit"):
            print(f"  {Y}↩ Cancelled — returning to menu.{X}")
            return
        raw_urls.append(raw)

    if not raw_urls:
        print(f"\n  {Y}No URLs entered.{X}")
        return

    print(f"\n  {G}✔ {len(raw_urls)} URL(s) queued.{X}\n{'─' * 68}\n")
    try:
        _ask_rename(drive=True)
    except (EOFError, KeyboardInterrupt):
        return
    nth = 0

    try:
        tok = _token()
    except Exception as e:
        print(f"  {R}✘ Auth error: {e}{X}")
        return

    if not _install_tools():
        return

    grand_ok        = grand_fail    = 0
    t_grand_start   = time.time()

    for url_idx, raw in enumerate(raw_urls):
        print(f"\n{M}{'═' * 68}{X}")
        print(f"  {M}🔗 URL [{url_idx + 1}/{len(raw_urls)}]:{X} {C}{raw[:65]}{X}")
        print(f"{M}{'═' * 68}{X}\n")

        # Resolve Drive ID (file or folder)
        fid = _extract_fid(raw)
        if not fid:
            m = re.search(r"/folders/([a-zA-Z0-9_-]{20,})", raw)
            if m:
                fid = m.group(1)
        if not fid:
            print(f"  {R}✘ Could not parse Drive ID from URL — skipped.{X}")
            grand_fail += 1
            continue
        print(f"  {G}✔ Drive ID: {fid}{X}")

        try:
            tok = _token()
        except Exception as e:
            print(f"  {R}✘ Auth error: {e} — skipped.{X}")
            grand_fail += 1
            continue

        meta = _drive_meta(fid)
        if not meta:
            print(f"  {R}✘ Drive item not readable — skipped.{X}")
            grand_fail += 1
            continue

        item_name = meta.get("name", "unknown")
        item_mime = meta.get("mimeType", "")
        item_size = int(meta.get("size", 0))
        is_folder = item_mime == "application/vnd.google-apps.folder"
        print(f"  {G}✔ {item_name}{X}  "
              f"{D}({'folder' if is_folder else _fmt_size(item_size)}){X}")

        # Own folder named by ID: an item called "drive" must never point at
        # /content/drive (the mounted Google Drive) because it is deleted later.
        dest_base = Path("/content") / f"_clone_{fid[:20]}"

        if is_folder:
            print(f"\n  {D}Scanning folder tree...{X}", end="", flush=True)
            all_files   = _gdrive_list_folder(fid, tok)
            video_files = [f for f in all_files if _is_video_file(f)]
            if not video_files:
                print(f"\r  {Y}No video files found in this folder — skipped.{X}")
                continue
            print(f"\r  {G}✔ Found {len(video_files)} video file(s):{X}")
            for i, fi in enumerate(video_files[:40], 1):
                print(f"    {G}[{i}]{X} {Y}{fi['rel_path'][:55]}{X}  "
                      f"{D}{_fmt_size(fi['size'])}{X}")
            if len(video_files) > 40:
                print(f"    {D}... and {len(video_files) - 40} more{X}")
        else:
            fi_single = {
                "fid": fid, "name": item_name, "size": item_size,
                "mimeType": item_mime, "rel_path": item_name,
            }
            if not _is_video_file(fi_single):
                print(f"  {Y}⚠ Not a video file — skipped.{X}")
                grand_fail += 1
                continue
            video_files = [fi_single]
            print(f"  {G}✔ Found 1 video file: {item_name[:55]}{X}")

        total_bytes = sum(f["size"] for f in video_files)
        print(f"\n  {W}Action : {G}Clone → Auto-Remux → PATCH back to Drive{X}")
        print(f"  {W}Files  : {G}{len(video_files)}{X}  "
              f"{D}({_fmt_size(total_bytes)} total){X}")
        print(f"  {Y}⚠ Drive files will be overwritten in-place (PATCH same file ID).{X}")
        print(f"  {G}✔ Auto-proceeding...{X}\n{'─' * 68}")

        ok_count = fail_count = 0
        t_start  = time.time()

        for idx, fi in enumerate(video_files):
            if _RENAME:                        # counted here, also when a file fails
                _RENAME.update(alone=len(raw_urls) == len(video_files) == 1, nth=nth)
            nth += 1
            fname      = fi["name"]
            fsize      = fi["size"]
            src_fid    = fi["fid"]
            local_path = dest_base / src_fid[:20] / _video_name(fname)
            print(f"\n{W}[{idx + 1}/{len(video_files)}]{X} "
                  f"{Y}{fi['rel_path'][:60]}{X}  {D}{_fmt_size(fsize)}{X}")

            if not _drive_download(src_fid, local_path, fsize, "↓ Clone"):
                print(f"  {R}✘ Clone failed — skipping.{X}")
                fail_count += 1
                print(f"{'─' * 68}")
                continue

            drive_dest = Path(FOLDER) / _safe_local(fname)
            print(f"\n  {C}🤖 Auto-Fix:{X} {Y}{fname}{X}")
            try:
                success = auto_fix_v6(local_path, known_fid=src_fid,
                                      drive_dest=drive_dest)
            except Exception as e:
                print(f"  {R}✘ Auto-Fix exception: {e}{X}")
                success = False

            if local_path.exists():
                try:
                    sz = local_path.stat().st_size
                    local_path.unlink(missing_ok=True)
                    print(f"  {D}🗑 Local clone freed ({_fmt_size(sz)}).{X}")
                except Exception:
                    pass

            if success:
                ok_count += 1
                print({
                    "copy":      f"  {Y}✔ Done — original unchanged, copy saved in {FOLDER}{X}",
                    "renamed":   f"  {G}✔ Done — already correct, only the name changed.{X}",
                    "unchanged": f"  {G}✔ Done — already correct, nothing to change.{X}",
                }.get(success, f"  {G}✔ Done — Drive file patched in-place.{X}"))
            else:
                fail_count += 1
            print(f"{'─' * 68}")

        ela = time.time() - t_start
        print(f"\n  {G}✔ Fixed: {ok_count}{X}   {R}✘ Failed: {fail_count}{X}   "
              f"Total: {len(video_files)}")
        print(f"  Time: {int(ela)}s  ({_fmt_eta(ela)})")
        grand_ok   += ok_count
        grand_fail += fail_count

        # keep the folder only when it holds a resumable partial download
        if dest_base.exists() and not any(dest_base.rglob("*.part.json")):
            shutil.rmtree(dest_base, ignore_errors=True)

    ela_total = time.time() - t_grand_start
    print(f"\n{'═' * 68}")
    print(f"  {G}✔ Total Fixed: {grand_ok}{X}  {R}✘ Total Failed: {grand_fail}{X}  "
          f"URLs: {len(raw_urls)}")
    print(f"  Total Time: {int(ela_total)}s  ({_fmt_eta(ela_total)})")
    print(f"{'═' * 68}\n")


# ══════════════════════════════════════════════════════════════════════
#  MENU [5] — Auto-Fix via Google Drive URL (Folder or File)
# ══════════════════════════════════════════════════════════════════════
def auto_fix_smart():
    """[5] Auto-Fix via Drive URL — accepts Folder URL(s) and/or File URL(s)."""
    if not _install_tools():
        return

    print(f"\n{M}{'=' * 68}{X}")
    print(f"  {M}🤖 AUTO-FIX via Google Drive URL{X}")
    print(f"  {W}Paste a Drive FOLDER URL  — fixes every video inside it.{X}")
    print(f"  {W}Paste Drive FILE URL(s)   — fixes each file individually.{X}")
    print(f"  {D}(one URL per line · blank line = start · type 0 to cancel){X}")
    print(f"{M}{'=' * 68}{X}\n")

    raw_urls = []
    while True:
        try:
            raw = _input(f"  {D}URL {len(raw_urls) + 1}: {X}").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not raw:
            break
        if raw in ("0", "back", "cancel", "q", "quit"):
            print(f"  {Y}↩ Cancelled — returning to menu.{X}")
            return
        raw_urls.append(raw)

    if not raw_urls:
        print(f"\n  {Y}No URLs entered.{X}")
        return

    folder_entries = []
    file_entries   = []

    for raw in raw_urls:
        m = re.search(r"/folders/([a-zA-Z0-9_-]{20,})", raw)
        if m:
            folder_entries.append(m.group(1))
            print(f"  {G}✔ Folder URL — ID: {m.group(1)}{X}")
            continue
        fid = _extract_fid(raw)
        if fid:
            file_entries.append((raw, fid))
            print(f"  {G}✔ File URL  — ID: {fid}{X}")
        else:
            print(f"  {R}⚠ Could not parse Drive ID — skipped: {raw[:60]}{X}")

    if not folder_entries and not file_entries:
        return
    try:
        _ask_rename(drive=True)
    except (EOFError, KeyboardInterrupt):
        return
    print()
    ok = fail = skip = 0
    nth = 0

    # ── Process folders ────────────────────────────────────────────────
    for folder_fid in folder_entries:
        print(f"\n{C}{'─' * 68}{X}")
        print(f"  {C}📂 Folder ID: {folder_fid}{X}")
        try:
            tok   = _token()
            items = _list_videos_in_drive_folder(folder_fid, tok)
        except Exception as e:
            print(f"  {R}✘ API error: {e}{X}")
            fail += 1
            continue

        if not items:
            print(f"  {Y}No video files found in that folder.{X}")
            continue

        print(f"  {G}✔ Found {len(items)} video file(s):{X}")
        for i, it in enumerate(items):
            sz = _fmt_size(int(it.get("size", 0))) if it.get("size") else "? size"
            print(f"    {G}[{i + 1}]{X} {Y}{it['name'][:55]}{X}  {D}{sz}{X}")
        print()

        ans = _input(
            f"  {W}Fix ALL {len(items)} files in this folder? (yes/no): {X}"
        ).strip().lower()
        if ans != "yes":
            print(f"  {D}Skipped folder.{X}")
            continue
        print(f"\n{'─' * 68}\n")

        for i, it in enumerate(items):
            if _RENAME:                        # counted here, also when a file fails
                _RENAME.update(alone=False, nth=nth)
            nth += 1
            fid   = it["id"]
            fname = it["name"]
            size  = int(it.get("size", 0))
            print(f"{W}[{i + 1}/{len(items)}]{X} {Y}{fname[:55]}{X}  "
                  f"{C}id:{fid[:20]}{X}")
            local_fp = _drive_download_local(fid, fname, size)
            if not local_fp:
                print(f"  {R}✘ Download failed — skipped.{X}")
                fail += 1
                print(f"\n{'─' * 68}")
                continue
            if not _audio_tracks(local_fp):
                print(f"  {D}No audio tracks — skipped.{X}")
                skip += 1
                local_fp.unlink(missing_ok=True)
                print(f"\n{'─' * 68}")
                continue
            drive_dest = Path(FOLDER) / _safe_local(fname)
            if _try_fix(local_fp, known_fid=fid, drive_dest=drive_dest):
                ok += 1
                local_fp.unlink(missing_ok=True)  # clean smart-skip leftover
            else:
                fail += 1
                local_fp.unlink(missing_ok=True)
            print(f"\n{'─' * 68}")

    # ── Process individual files ───────────────────────────────────────
    if file_entries:
        print(f"\n{C}{'─' * 68}{X}")
        print(f"  {C}🎬 Processing {len(file_entries)} file(s)...{X}\n{'─' * 68}\n")

        for i, (url, fid) in enumerate(file_entries):
            if _RENAME:                        # counted here, also when a file fails
                _RENAME.update(alone=len(raw_urls) == 1, nth=nth)
            nth += 1
            print(f"{W}[{i + 1}/{len(file_entries)}]{X}  {C}{fid}{X}")
            try:
                tok    = _token()
                r_meta = _drive_get(f"files/{fid}", {"fields": "name,size"}, tok)
                if r_meta.status_code != 200:
                    print(f"  {R}✘ API error {r_meta.status_code} — skipped.{X}")
                    fail += 1
                    print(f"\n{'─' * 68}")
                    continue
                info  = r_meta.json()
                fname = info.get("name", "")
                size  = int(info.get("size", 0))
            except Exception as e:
                print(f"  {R}✘ Metadata fetch failed: {e}{X}")
                fail += 1
                print(f"\n{'─' * 68}")
                continue

            if not fname:
                print(f"  {R}✘ Could not resolve filename.{X}")
                fail += 1
                print(f"\n{'─' * 68}")
                continue

            print(f"  {G}✔ {fname}  {D}({_fmt_size(size)}){X}")
            local_fp = _drive_download_local(fid, fname, size)
            if not local_fp:
                print(f"  {R}✘ Download failed — skipped.{X}")
                fail += 1
                print(f"\n{'─' * 68}")
                continue
            if not _audio_tracks(local_fp):
                print(f"  {D}No audio tracks — skipped.{X}")
                local_fp.unlink(missing_ok=True)
                fail += 1
                print(f"\n{'─' * 68}")
                continue

            drive_dest = Path(FOLDER) / _safe_local(fname)
            if _try_fix(local_fp, known_fid=fid, drive_dest=drive_dest):
                ok += 1
                local_fp.unlink(missing_ok=True)  # clean smart-skip leftover
            else:
                fail += 1
                local_fp.unlink(missing_ok=True)
            print(f"\n{'─' * 68}")

    print(f"\n{'=' * 68}")
    print(f"  {G}✔ Fixed: {ok}{X}  {R}✘ Failed: {fail}{X}  {D}Skipped: {skip}{X}")
    print(f"{'=' * 68}\n")


# ══════════════════════════════════════════════════════════════════════
#  MENU [6] — Manual Edit Tracks → Remux → Upload
# ══════════════════════════════════════════════════════════════════════
def manual_edit_and_upload():
    """
    [6] Manual Edit Tracks → Remux → Upload
    Paste Drive file URL(s) or direct video URL(s).
    Edits every audio + subtitle title & language before remux + upload.
    """
    if not _install_tools():
        return

    print(f"\n{M}{'═' * 68}{X}")
    print(f"  {M}✏  [6] MANUAL EDIT TRACKS → REMUX → UPLOAD{X}")
    print(f"  {W}Paste Drive file URL(s) or direct video URL(s).{X}")
    print(f"  {D}One URL per line · blank line = start · 0 = cancel{X}")
    print(f"{M}{'═' * 68}{X}\n")

    raw_urls = []
    while True:
        try:
            raw = _input(f"  {D}URL {len(raw_urls) + 1}: {X}").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not raw:
            break
        if raw in ("0", "back", "cancel", "q", "quit"):
            print(f"  {Y}↩ Cancelled.{X}")
            return
        raw_urls.append(raw)

    if not raw_urls:
        print(f"\n  {Y}No URLs entered.{X}")
        return

    print(f"\n  {G}✔ {len(raw_urls)} URL(s) queued.{X}\n{'─' * 68}\n")
    ok = fail = skip = 0

    for i, raw in enumerate(raw_urls):
        print(f"\n{W}[{i + 1}/{len(raw_urls)}]{X}  {C}{raw[:70]}{X}")

        # ── Resolve URL to a local file ───────────────────────────────
        fid        = _extract_fid(raw)
        local_fp   = None
        drive_dest = None
        known_fid  = None

        if fid:
            # Google Drive file URL
            try:
                tok    = _token()
                r_meta = _drive_get(f"files/{fid}", {"fields": "name,size"}, tok)
                if r_meta.status_code != 200:
                    print(f"  {R}✘ Drive API {r_meta.status_code} — skipped.{X}")
                    fail += 1
                    continue
                info  = r_meta.json()
                fname = info.get("name", "")
                size  = int(info.get("size", 0))
            except Exception as e:
                print(f"  {R}✘ Metadata error: {e}{X}")
                fail += 1
                continue
            if not fname:
                print(f"  {R}✘ Could not resolve filename.{X}")
                fail += 1
                continue
            print(f"  {G}✔ {fname}  {D}({_fmt_size(size)}){X}")
            local_fp   = _drive_download_local(fid, fname, size)
            drive_dest = Path(FOLDER) / _safe_local(fname)
            known_fid  = fid

        elif raw.startswith(("http://", "https://")):
            # Direct video URL
            local_fp, drive_dest = _download_external(raw, i, len(raw_urls))
            known_fid = None
        else:
            print(f"  {R}✘ Not a valid Drive or direct URL — skipped.{X}")
            fail += 1
            continue

        if not local_fp:
            print(f"  {R}✘ Download failed — skipped.{X}")
            fail += 1
            continue

        # ── Probe tracks ─────────────────────────────────────────────
        with ThreadPoolExecutor(max_workers=2) as _ex:
            a_tracks = _ex.submit(_audio_tracks, local_fp).result()
            s_tracks = _ex.submit(_sub_tracks,   local_fp).result()

        if not a_tracks:
            print(f"  {Y}⚠ No audio tracks — skipped.{X}")
            local_fp.unlink(missing_ok=True)
            fail += 1
            continue

        sorted_audio = sorted(a_tracks, key=lambda t: _lang_pri(t["language"]))
        all_subs     = s_tracks   # pass ALL subs to editor

        print(f"\n  {C}File:{X} {Y}{local_fp.name[:60]}{X}")
        print(f"  Audio: {len(a_tracks)} track(s)   Subs: {len(s_tracks)} track(s)")

        # ── Manual edit ───────────────────────────────────────────────
        # NOTE: _manual_edit_all_tracks already re-sorts new_audio by priority
        # and shows the final order in the summary before returning.
        edited = _manual_edit_all_tracks(sorted_audio, all_subs)
        if edited is None:
            print(f"  {Y}↩ Cancelled — file skipped, nothing was changed or uploaded.{X}")
            local_fp.unlink(missing_ok=True)
            skip += 1
            print(f"\n{'─' * 68}")
            continue
        sorted_audio, all_subs = edited
        sorted_audio = sorted(sorted_audio, key=lambda t: _lang_pri(t["language"]))

        # Keep only tam/tel/mal/kan/hin/eng/kor subtitles; drop the rest
        eng_subs = _filter_subs(all_subs)

        # ── A/V sync correction (Menu 6 only) ────────────────────────
        manual_delays = {}
        print(f"\n  {C}⏱ Audio sync — delay per track in ms{X}")
        print(f"  {D}+200 = audio plays later · -150 = audio plays earlier · "
              f"blank = no change{X}")
        for t in sorted_audio:
            while True:
                try:
                    raw_d = _input(f"  {Y}{_lang_display(t['language'])}{X} "
                                  f"(idx {t['idx']}) delay ms: ").strip()
                except EOFError:
                    raw_d = ""
                if not raw_d:
                    break
                try:
                    manual_delays[t["idx"]] = int(raw_d)
                    break
                except ValueError:
                    print(f"    {Y}⚠ Enter a whole number, e.g. 200 or -150.{X}")

        # ── Remux ─────────────────────────────────────────────────────
        engine = "mkvmerge" if local_fp.suffix.lower() == ".mkv" else "ffmpeg"
        tmp    = _free_path(
            Path("/content") / (local_fp.stem[:60] + "_MANU6_TMP" + local_fp.suffix))
        print(f"\n  {C}⚙ Remuxing  [{engine}]...{X}")

        if not _run_remux(local_fp, tmp, sorted_audio, eng_subs, engine,
                                      manual_delays=manual_delays, use_titles=True):
            local_fp.unlink(missing_ok=True)
            fail += 1
            print(f"\n{'─' * 68}")
            continue

        # ── Free source before upload ─────────────────────────────────
        if local_fp.exists() and _is_local(local_fp) and local_fp != tmp:
            try:
                _sz = local_fp.stat().st_size
                local_fp.unlink(missing_ok=True)
                print(f"  {D}🗑 Source freed ({_fmt_size(_sz)}) — uploading...{X}")
            except Exception:
                pass

        # ── Upload ────────────────────────────────────────────────────
        fp_drive = Path(drive_dest) if drive_dest else Path(FOLDER) / tmp.name
        if _upload_to_drive(tmp, fp_drive, known_fid):
            print(f"  {G}✔ Done!{X}  {Y}{fp_drive.name[:55]}{X}")
            ok += 1
        else:
            fail += 1
        print(f"\n{'─' * 68}")

    print(f"\n{'═' * 68}")
    print(f"  {G}✔ Done: {ok}{X}  {R}✘ Failed: {fail}{X}  {Y}Cancelled: {skip}{X}  Saved to: {Y}{FOLDER}{X}")
    print(f"{'═' * 68}\n")


# ══════════════════════════════════════════════════════════════════════
#  MENU [7] — One-time Google login
# ══════════════════════════════════════════════════════════════════════
def one_time_login():
    """[7] Create a refresh token so later runs need no Google popup."""
    global _FOLDER_ID_CACHE
    print(f"\n{M}{'═' * 68}{X}")
    print(f"  {M}🔑 [7] ONE-TIME GOOGLE LOGIN{X}")
    print(f"  {D}Needs GD_CLIENT_ID and GD_CLIENT_SECRET (OAuth client, type "
          f"'Desktop app').{X}")
    print(f"{M}{'═' * 68}{X}\n")

    cid  = _secret("GD_CLIENT_ID")
    csec = _secret("GD_CLIENT_SECRET")
    if cid and csec:
        print(f"  {G}✔ Client ID and secret found in Colab Secrets.{X}")
    else:
        for name in ("GD_CLIENT_ID", "GD_CLIENT_SECRET"):
            if name in _SECRET_ERR:
                print(f"  {Y}✘ {name} {_SECRET_ERR[name]}{X}")
        cid  = cid  or _input("  Client ID (Enter = cancel): ").strip()
        csec = csec or (getpass.getpass("  Client secret (hidden): ").strip() if cid else "")
    if not cid or not csec:
        print(f"  {Y}↩ Cancelled.{X}")
        return

    redirect  = "http://127.0.0.1:53682"
    state     = secrets.token_urlsafe(16)
    verifier  = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    link = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
        "client_id": cid, "redirect_uri": redirect, "response_type": "code",
        "scope": _OAUTH_SCOPE, "access_type": "offline", "prompt": "consent",
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
    })
    print(f"\n  {W}1.{X} Open this link. When Google asks, choose the account whose "
          f"Drive should receive the uploads:\n\n{link}\n")
    print(f"  {W}2.{X} The browser then shows {Y}\"This site can't be reached\"{X}. "
          f"That is normal.")
    print(f"  {W}3.{X} Copy the FULL address of that page (http://127.0.0.1:53682/?...) "
          f"and paste it here.\n")
    back = getpass.getpass("  Paste address (hidden, Enter = cancel): ").strip()
    if not back:
        print(f"  {Y}↩ Cancelled.{X}")
        return
    q = parse_qs(urlparse(back).query)
    if "error" in q:
        print(f"  {R}✘ Google answered: {q['error'][0]}{X}")
        return
    if "code" not in q or q.get("state", [""])[0] != state:
        print(f"  {R}✘ That is not the address from this login link. "
              f"Start menu 7 again.{X}")
        return

    try:
        r = requests.post(
            "https://oauth2.googleapis.com/token",
            data={"client_id": cid, "client_secret": csec, "code": q["code"][0],
                  "code_verifier": verifier, "redirect_uri": redirect,
                  "grant_type": "authorization_code"},
            timeout=20,
        )
        data = r.json()
    except (requests.RequestException, ValueError) as e:
        print(f"  {R}✘ Could not reach Google ({type(e).__name__}).{X}")
        return
    refresh = data.get("refresh_token")
    if not refresh:
        print(f"  {R}✘ Login failed: "
              f"{data.get('error_description') or data.get('error') or r.status_code}{X}")
        return
    state = _activate_saved_login((cid, csec, refresh))
    if state == "invalid":
        return
    _FOLDER_ID_CACHE = None          # the new login may be another account
    done = (f"{G}✔ Login works.{X}" if state == "ready" else
            f"{Y}⚠ Login created, but Drive could not be checked just now.{X}")

    print(f"  {done} Save this value in Colab Secrets as "
          f"{Y}GD_REFRESH_TOKEN{X} and turn on 'Notebook access':\n\n{refresh}\n")
    print(f"  {R}⚠ Private: it opens your whole Drive. Never share it or put it "
          f"on GitHub.{X}")
    verified = False
    while not verified:
        _input("  Press Enter AFTER saving — the value is then cleared from the screen. ")
        verified = _secret("GD_REFRESH_TOKEN") == refresh
        if not verified:
            why = _SECRET_ERR.get("GD_REFRESH_TOKEN", "does not match the value above")
            print(f"  {Y}⚠ GD_REFRESH_TOKEN {why}.{X}")
            if _input("  Fix it, then type R to check again (Enter = skip): "
                     ).strip().lower() != "r":
                break
    try:
        from IPython.display import clear_output
        clear_output()
    except Exception:
        print("\033[2J\033[H", end="")
    if verified and _secret("GD_CLIENT_ID") == cid and _secret("GD_CLIENT_SECRET") == csec:
        print(f"  {G}✔ Done. Next time the script connects without a popup.{X}")
    else:
        print(f"  {Y}⚠ The login works in this session, but not all three values are "
              f"saved in Colab Secrets yet:{X}")
        for name, value in zip(_SECRET_NAMES, (cid, csec, refresh)):
            ok = _secret(name) == value
            print(f"   {'✔' if ok else '✘'} {name}")
        print(f"  {Y}The popups come back next time until all three are saved.{X}")
    print(f"  {Y}If you can still see the value above, clear this cell's output.{X}")


# ══════════════════════════════════════════════════════════════════════
#  BANNER + MAIN MENU
# ══════════════════════════════════════════════════════════════════════
def _banner():
    print(f"""{C}
╔══════════════════════════════════════════════════════════════╗
║    🎬📺 TAMIZHAN MOVIES — DOWNLOADER + AUTO-FIX  v9.9       ║
║   Direct Download → Fix → Upload to Drive (Maximum Speed)    ║
║   ⚡ Smart remux skip  🔁 Resume broken downloads           ║
╚══════════════════════════════════════════════════════════════╝{X}
  Folder  : {Y}{FOLDER}{X} (shared drive)
  Threads : {G}{THREADS}{X}  Pool: {G}64 connections{X}  Stream-conns: {G}{STREAM_CONNS}{X}

  Auto-Fix rules:
    🎬 Video      → default = {G}YES{X}
    🔊 Audio      → {G}Tamil first{X} (default+forced=✔), Tel→Mal→Kan→Hin→Eng→Kor→others, titles cleared
    💬 Subtitles  → {G}KEEP only{X} tam/tel/mal/kan/hin/eng/kor + untagged — all other languages {R}removed{X}
    📤 Upload     → Drive API resumable, 512 MB chunks, {G}Maximum Speed{X}
""")


def main_menu():
    global _RENAME
    _banner()
    while True:
        _RENAME = None                         # asked again for every run
        print(f"""{C}╔══════════════════════════════════════════════════════╗
║              MAIN MENU — What to do?                 ║
╚══════════════════════════════════════════════════════╝{X}
  {G}[1]{X} 📥  Download → Auto-Rename → Auto-Fix → Upload to Drive  {D}(paste any direct URL & CDN URL){X}
  {G}[2]{X} 📦  Direct ZIP file URL → Download → Extract → Auto-Rename → Auto-Fix → Upload to Drive  {D}(paste any direct ZIP URL){X}
  {G}[3]{X} 🗃️  G-Drive ZIP file Extractor → Auto-Rename → Auto-Fix → Upload to Drive  {D}(paste G-Drive ZIP share URL){X}
  {G}[4]{X} ♻️  GDrive Clone to Colab → Auto-Remux → PATCH back to Drive  {D}(folder or file URL — in-place, can rename too){X}
  {G}[5]{X} 🤖  Auto-Fix via Drive URL — Folder or File(s)  {D}(paste any Drive folder/file URL, can rename too){X}
  {G}[6]{X} ✏️  Manual Edit Tracks → Remux → Upload  {D}(edit audio+sub title & lang before remux){X}
  {G}[7]{X} 🔑  One-time Google login  {D}(set up once — no popup on later runs){X}
  {G}[0]{X} ⏻  Exit
""")
        try:
            ch = _input(f"  {W}Choice: {X}").strip()
        except (EOFError, KeyboardInterrupt):
            break

        actions = {
            "1": run_fix_and_upload,    "2": direct_zip_downloader,
            "3": gdrive_zip_extractor,  "4": gdrive_clone_to_colab,
            "5": auto_fix_smart,        "6": manual_edit_and_upload,
            "7": one_time_login,
        }
        if ch.startswith(("http://", "https://")) and "." in ch and len(ch) > 12:
            actions[ch] = lambda: run_fix_and_upload(ch)     # pasted link
        if ch in actions:
            try:
                if ch not in ("4", "5", "7") and not _upload_folder_ready():
                    continue
                actions[ch]()
            except KeyboardInterrupt:
                LiveBar.stop_all()
                print(f"\n  {Y}↩ Stopped — returning to menu.{X}")
            except Exception as e:
                print(f"\n  {R}✘ Unexpected error: {e} — returning to menu.{X}")
        elif ch == "0":
            print(f"\n  {G}Goodbye! 🎬{X}\n")
            break
        else:
            print(f"  {Y}Invalid — enter 1-7/0 or paste a direct URL.{X}")


# ══════════════════════════════════════════════════════════════════════
#  STARTUP
# ══════════════════════════════════════════════════════════════════════
try:
    import __main__ as _m
    _m.auto_fix_silent = auto_fix_v6
    print(f"{G}✔ auto_fix_silent → v6 engine patched.{X}")
except Exception:
    pass

print(f"{G}✔ Tamizhan v9.9 loaded — all menus ready.  ⚡ Smart-skip  🔁 Resume  🎵 A/V Sync Fix{X}")
try:
    main_menu()
finally:
    LiveBar.stop_all()
