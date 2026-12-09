"""Weekly collection window: Sunday 19:00 through Monday 12:00, Beijing."""
from datetime import datetime, timedelta
from .core import TZ, now

class OutsideWindow(RuntimeError):
 pass

def is_open(at=None):
 at=(at or now()).astimezone(TZ)
 return (at.weekday()==6 and at.hour>=19) or (at.weekday()==0 and at.hour<12)

def next_open(at=None):
 at=(at or now()).astimezone(TZ)
 start=(at+timedelta(days=(6-at.weekday())%7)).replace(hour=19,minute=0,second=0,microsecond=0)
 return start if start>at else start+timedelta(days=7)

def require_open():
 if not is_open():raise OutsideWindow('素材周报取数窗口外：仅周日19:00至周一12:00')

def guard(check):
 def checked():
  require_open()
  return check()
 return checked
