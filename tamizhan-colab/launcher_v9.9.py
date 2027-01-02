# Tamizhan v9.9 launcher: paste this into a Google Colab cell and run it.
# No login here on purpose. The script connects with your saved login from
# Colab Secrets, or shows the normal Google popup if none is saved (menu 7).
import urllib.request

url = "https://raw.githubusercontent.com/Tamizhan-Movies-TM/GD-WEB/master/tamizhan-colab/tamizhan_v9.9.py"
print("🔄 Loading script...")
code = urllib.request.urlopen(url, timeout=60).read().decode("utf-8")
print("🚀 Starting Tamizhan v9.9...\n")
exec(compile(code, "tamizhan_v9.9.py", "exec"), {"__name__": "__main__"})
