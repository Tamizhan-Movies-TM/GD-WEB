# Tamizhan v9.9 launcher: paste this into a Google Colab cell and run it.
# No login here on purpose. The script connects with your saved login from
# Colab Secrets, or shows the normal Google popup if none is saved (menu 7).
import re
import urllib.request

repo = "Tamizhan-Movies-TM/GD-WEB"
version = "master"
print("🔄 Loading script...")
try:
    # GitHub sends an old copy of "master" for up to 5 minutes after an update,
    # so ask for the newest commit and load exactly that one.
    refs = urllib.request.urlopen(
        f"https://github.com/{repo}.git/info/refs?service=git-upload-pack", timeout=15
    ).read().decode("utf-8", "replace")
    version = re.search(r"([0-9a-f]{40}) refs/heads/master\b", refs).group(1)
except Exception:
    pass                          # then the normal address, as before
url = f"https://raw.githubusercontent.com/{repo}/{version}/tamizhan-colab/tamizhan_v9.9.py"
code = urllib.request.urlopen(url, timeout=60).read().decode("utf-8")
print("🚀 Starting Tamizhan v9.9...\n")
exec(compile(code, "tamizhan_v9.9.py", "exec"), {"__name__": "__main__"})
