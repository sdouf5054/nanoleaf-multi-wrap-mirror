"""Now playing title, artist and artwork on macOS.

Counterparts of the SMTC helpers in media_session.py:
get_current_session() -> dict or None if nothing is playing or paused
get_media_properties(session) -> (title, artist, artwork)
read_thumbnail_bytes(artwork) -> encoded image or None
is_paused(session) -> bool
get_app(session) -> "", the query does not read the player

Side effect: each get_current_session() call starts a short osascript process.
"""

import base64
import json
import subprocess

# macOS 15.4+ answers these private MediaRemote calls only for Apple's own programs, such as osascript
_SCRIPT = """
ObjC.import('Foundation');
function run() {
  $.NSBundle.bundleWithPath('/System/Library/PrivateFrameworks/MediaRemote.framework/').load;
  ObjC.bindFunction('MRMediaRemoteGetNowPlayingInfo', ['void', ['id', 'id']]);
  let info = null;
  $.MRMediaRemoteGetNowPlayingInfo(
    $.NSOperationQueue.mainQueue.underlyingQueue,
    ObjC.block(['void', ['id']], result => { info = result; }));
  const deadline = $.NSDate.dateWithTimeIntervalSinceNow(2);
  while (info === null) {
    if (deadline.timeIntervalSinceNow < 0) throw new Error('no answer from MediaRemote');
    $.NSRunLoop.currentRunLoop.runModeBeforeDate(
      $.NSDefaultRunLoopMode, $.NSDate.dateWithTimeIntervalSinceNow(0.05));
  }
  if (info.isNil()) return 'null';
  const get = key => info.objectForKey('kMRMediaRemoteNowPlayingInfo' + key);
  const artwork = get('ArtworkData');
  return JSON.stringify({
    title: ObjC.unwrap(get('Title')) || '',
    artist: ObjC.unwrap(get('Artist')) || '',
    state: $.NSClassFromString('MRNowPlayingRequest').localPlaybackState,
    artwork: artwork.isNil() ? null : ObjC.unwrap(artwork.base64EncodedStringWithOptions(0)),
  });
}
"""
_STATE_PAUSED = 2         # MRPlaybackStatePaused
_STATE_STOPPED = 3        # MRPlaybackStateStopped

_last_error = None


def _query():
    """Raise OSError, ValueError or subprocess.SubprocessError on failure."""
    result = subprocess.run(
        ["/usr/bin/osascript", "-l", "JavaScript", "-e", _SCRIPT],
        capture_output=True, check=True, timeout=4)   # seconds; the script itself gives up after 2
    return json.loads(result.stdout)


async def get_current_session():
    global _last_error
    try:
        session = _query()
        _last_error = None
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        error = (getattr(e, "stderr", None) or b"").decode(errors="replace").strip() or type(e).__name__
        if error != _last_error:      # polled every few seconds
            print(f"[now playing query failed] {error}")
        _last_error = error
        return None
    if session is None or session["state"] == _STATE_STOPPED:
        return None
    return session


async def get_media_properties(session):
    if session is None:
        return None, None, None
    return session["title"], session["artist"], session["artwork"]


def is_paused(session):
    return session["state"] == _STATE_PAUSED


def get_app(_session):
    return ""


async def read_thumbnail_bytes(artwork):
    return base64.b64decode(artwork) if artwork else None
