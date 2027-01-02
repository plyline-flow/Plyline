"""The pace of batches: how long tasks that wait at the same time give each other to join. Read from this module each
time, so that a test can shorten them"""

# Seconds without a new task after which the check begins
SETTLE = 10
# Seconds from the first task in line after which it begins whatever comes
LONGEST = 60
# Seconds between looks at what the other waits on this machine left here, which costs no look at the remote
LOOK = 1
