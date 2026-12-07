import sys
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "DMMGamePlayerFastLauncher" / "DMMGamePlayerFastLauncher"))
from lib.dgp_session import DgpSession
print(DgpSession().get_login_url())
