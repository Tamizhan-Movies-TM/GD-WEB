import urllib.request

# One-time-auth launcher: if Colab Secrets hold the refresh token, NO popup at all.
# (the main script mounts Drive itself via rclone + saved token)
def _has_rt():
    try:
        from google.colab import userdata
        return all(userdata.get(k) for k in ("GD_CLIENT_ID", "GD_CLIENT_SECRET", "GD_REFRESH_TOKEN"))
    except Exception:
        return False

if _has_rt():
    print("✅ Saved token found — auto-connect, no auth popup.")
else:
    from google.colab import auth, drive
    auth.authenticate_user()
    drive.mount('/content/drive')
    print("✅ Auth & Drive ready (popup). Add GD_* secrets to skip this.")

url = "https://cdn.jsdelivr.net/gh/Tamizhan-Movies-TM/GD-WEB@master/privacy/tamizhan_v9.5.py"
print("🔄 Loading script...")
code = urllib.request.urlopen(url).read().decode()
print("🚀 Starting Tamizhan v9.5...\n")
exec(code, {"__name__": "__main__"})
