"""A tiny state machine: locked turnstile; coin unlocks, push locks."""


class Turnstile:
    def __init__(self):
        self.locked = True
        self.coins = 0

    def coin(self) -> bool:
        self.coins += 1
        self.locked = False
        return self.locked

    def push(self) -> bool:
        was = self.locked
        self.locked = True
        return was
