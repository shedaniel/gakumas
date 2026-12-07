import sys, json, urllib.parse
from pathlib import Path
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "DMMGamePlayerFastLauncher" / "DMMGamePlayerFastLauncher"))
from lib.dgp_session import DgpSession
from lib.browser import Browser
from cli import Launcher
raw = sys.argv[1]
code = urllib.parse.parse_qs(urllib.parse.urlparse(raw).query)["code"][0] if "code=" in raw else raw
l = Launcher(Path.home() / ".dmmgameplayerfastlauncher", Browser.CHROME, [], ["wine"])
l.use_device()
s = DgpSession(); s.login(code); l.write_token(s.actauth)
print("token saved; userinfo result_code:", s.post_dgp(s.USER_INFO).json()["result_code"])
