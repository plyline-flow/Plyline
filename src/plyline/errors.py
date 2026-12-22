class Stop(Exception):
    """Ends the command with this exit code and message. next_steps replaces what plyline wait tells the agent to do
    for the code, where that would be wrong for this message"""

    def __init__(self, code, message, next_steps=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.next_steps = next_steps
