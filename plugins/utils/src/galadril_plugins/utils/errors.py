"""Public failures shared by the independent mailbox contexts."""


class MailError(RuntimeError):
    """Public errors contain neither provider responses nor connection secrets."""
