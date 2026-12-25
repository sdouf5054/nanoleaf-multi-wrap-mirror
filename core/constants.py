# hidapi raises ValueError for a closed device; TypeError and the like are left out so that bugs surface
HW_ERRORS = (OSError, IOError, ValueError)

HW_CONNECT_ERRORS = (OSError, IOError, ValueError, ConnectionError)
