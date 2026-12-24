# hidapi raises ValueError for a closed device; TypeError and the like are left out so that bugs surface
HW_ERRORS = (OSError, IOError, ValueError)

HW_CONNECT_ERRORS = (OSError, IOError, ValueError, ConnectionError)

# consecutive grab() calls without a frame before a capture session counts as dead
STALE_NONE_THRESHOLD = 60

# seconds between attempts to reopen a dead capture
RECREATE_COOLDOWN = 2.0
