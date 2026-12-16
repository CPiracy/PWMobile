"""Pure storyboard for two devices. Holds no identifiers, secrets or network code."""

from enum import Enum, auto

DAY = 86400


class Screen(Enum):
    """Visible states in the exercise."""

    LOGIN = auto()
    CODE = auto()
    RETRY = auto()
    READY = auto()
    PENDING = auto()
    PLAYING = auto()
    REPLACED = auto()


class World:
    """Single-account illustration with deliberately short sample deadlines."""

    remember_lifetime = 3 * DAY
    admission_lifetime = 10

    def __init__(self):
        """Create two independent actors and no active game."""
        self.now = 0
        self.active = None
        self.deadlines = {}
        self.a = Device(self, "A")
        self.b = Device(self, "B")

    def restart(self):
        """Retain the sample deadlines while clearing volatile game state."""
        self.active = None
        self.deadlines = dict(self.deadlines)
        for device in (self.a, self.b):
            device.pending_until = None
            device.screen = Screen.LOGIN

    def revoke(self, device):
        """Remove one actor's permission without notifying the sibling.

        Args:
            device: Actor whose saved sign-in is no longer valid.
        """
        self.deadlines.pop(device.label, None)
        device.pending_until = None
        if self.active is device:
            self.active = None


class Device:
    """Synthetic UI actions for a single actor."""

    def __init__(self, world, label):
        """Initialize the actor at the login screen.

        Args:
            world: Shared virtual clock and game state.
            label: A or B.
        """
        self.world = world
        self.label = label
        self.screen = Screen.LOGIN
        self.sign_ins = 0
        self.pending_until = None
        self.remembered = False
        self.out_of_sync = False

    def sign_in(self, *, code_ok=True):
        """Play the two-step sign-in scene.

        Args:
            code_ok: Simulated outcome of the second factor.
        """
        self.world.revoke(self)
        self.sign_ins += 1
        self.remembered = False
        self.screen = Screen.CODE
        self.answer(code_ok=code_ok)

    def answer(self, *, code_ok):
        """Apply a synthetic answer without reading any code.

        Args:
            code_ok: Whether the exercise should advance.
        """
        if self.screen == Screen.CODE and code_ok:
            self.world.deadlines[self.label] = self.world.now + self.world.remember_lifetime
            self.remembered = True
            self.out_of_sync = False
            self.screen = Screen.READY

    def resume(self, *, offline=False, reply_lost=False):
        """Explore a remembered screen with different delivery outcomes.

        Args:
            offline: Nothing reached the model world.
            reply_lost: The model world advanced but the device missed the result.
        """
        if not self.remembered:
            self.screen = Screen.LOGIN
        elif offline:
            self.screen = Screen.RETRY
        elif self.out_of_sync or self.world.now >= self.world.deadlines.get(self.label, 0):
            self.logout()
        else:
            self.world.deadlines[self.label] = self.world.now + self.world.remember_lifetime
            self.out_of_sync = reply_lost
            self.screen = Screen.RETRY if reply_lost else Screen.READY

    def choose_play(self):
        """Represent explicit selection without changing the current player.

        Returns:
            Whether the device is waiting for game acceptance.
        """
        if self.screen not in (Screen.READY, Screen.REPLACED, Screen.PLAYING):
            return False
        if self.label not in self.world.deadlines:
            return False
        self.pending_until = self.world.now + self.world.admission_lifetime
        self.screen = Screen.PENDING
        return True

    def accept(self, *, valid=True):
        """Apply one indivisible storyboard transition.

        Args:
            valid: Simulated game decision.

        Returns:
            Whether this actor became the active player.
        """
        if self.pending_until is None:
            return False
        deadline = self.pending_until
        self.pending_until = None
        if not valid or self.world.now >= deadline or self.label not in self.world.deadlines:
            self.screen = Screen.READY
            return False
        previous = self.world.active
        if previous is not None and previous is not self:
            previous.screen = Screen.REPLACED
        self.world.active = self
        self.screen = Screen.PLAYING
        return True

    def logout(self):
        """Return only this actor to the login screen."""
        self.world.revoke(self)
        self.remembered = False
        self.out_of_sync = False
        self.screen = Screen.LOGIN
