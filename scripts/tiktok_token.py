"""One-time TikTok login, run on your own computer: python scripts/tiktok_token.py

Prints the three secrets to save in GitHub (TIKTOK_CLIENT_KEY, TIKTOK_CLIENT_SECRET,
TIKTOK_REFRESH_TOKEN). Nothing is sent anywhere except TikTok.
"""
import getpass
import secrets
import urllib.parse
import webbrowser

import requests

REDIRECT = "https://simonmiller71.github.io/euro-on-the-rocks-autopilot/"

key = input("TikTok Client key: ").strip()
secret = getpass.getpass("TikTok Client secret (hidden): ").strip()
state = secrets.token_urlsafe(16)
url = "https://www.tiktok.com/v2/auth/authorize/?" + urllib.parse.urlencode({
    "client_key": key, "scope": "user.info.basic,video.publish", "response_type": "code",
    "redirect_uri": REDIRECT, "state": state})
print("\nOpening TikTok. Log in as @euro_on_the_rocks and allow access.")
print("You will land on the project page; copy the whole address from the browser bar.\n")
webbrowser.open(url)
back = input("Paste the address here: ").strip()
code = urllib.parse.parse_qs(urllib.parse.urlparse(back).query)["code"][0]
r = requests.post("https://open.tiktokapis.com/v2/oauth/token/", data={
    "client_key": key, "client_secret": secret, "code": code, "grant_type": "authorization_code",
    "redirect_uri": REDIRECT}, timeout=60).json()
if "refresh_token" not in r:
    raise SystemExit(f"TikTok said: {r}")
print("\nSave these three as GitHub secrets:\n")
print("TIKTOK_CLIENT_KEY     =", key)
print("TIKTOK_CLIENT_SECRET  = (the secret you typed)")
print("TIKTOK_REFRESH_TOKEN  =", r["refresh_token"])
