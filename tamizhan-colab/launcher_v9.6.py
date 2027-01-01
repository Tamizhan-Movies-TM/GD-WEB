# Tamizhan v9.6 launcher.
#
# Easiest: upload tamizhan_v9.6.py beside this cell (/content) and run this.
# Or host tamizhan_v9.6.py at the URL below and run this cell without uploading.
from pathlib import Path
import urllib.request

local_file = Path("/content/tamizhan_v9.6.py")
url = (
    "https://raw.githubusercontent.com/Tamizhan-Movies-TM/GD-WEB/master/"
    "tamizhan-colab/tamizhan_v9.6.py"
)

print("🔄 Loading Tamizhan v9.6...")
if local_file.is_file():
    code = local_file.read_text(encoding="utf-8")
else:
    try:
        code = urllib.request.urlopen(url, timeout=60).read().decode("utf-8")
    except Exception as exc:
        raise RuntimeError(
            "tamizhan_v9.6.py was not found in /content and could not be "
            "downloaded from the configured URL. Upload the v9.6 file to "
            "Colab Files first, or host it at the URL in launcher_v9.6.py."
        ) from exc

print("🚀 Starting Tamizhan v9.6...\n")
exec(compile(code, "tamizhan_v9.6.py", "exec"), {"__name__": "__main__"})
