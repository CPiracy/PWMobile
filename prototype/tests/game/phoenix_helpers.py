"""Join two private Phoenix Vale rosters alongside their human leaders."""

import argparse
import os
import secrets
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path
from socket import SHUT_RDWR
from threading import Event, Thread
from time import monotonic, sleep

from loopback_client import LoopbackCase, integer, pending_packets

from pwm.api.local_world import SESSION_SECONDS, read_account_file
from pwm.config.documents import ConfigFiles
from pwm.config.scenario import resolve_scenario
from pwm.db.party import members, party_for
from pwm.game import global_party, global_phoenix
from pwm.game.global_game import ENTER_SCENE, HEARTBEAT, HEARTBEAT_RESULT, GlobalGameServer
from pwm.protocol.catalog import command_type
from pwm.runtime import start_world

ROSTERS = (("local", "second", "third"), ("fourth", "fifth", "sixth"))
NAMES = {name: f"Phoenix{index}" for index, name in enumerate((*ROSTERS[0], *ROSTERS[1]), 1)}
HELPERS = tuple(name for _, *helpers in ROSTERS for name in helpers)
SCENE_ACK = 10276
CASE = LoopbackCase()


def _validate(game, database, keys):
    """Check the exact disposable world, named characters and four explicit keys."""
    world = game.world
    target = Path(database).resolve()
    if not target.is_file() or not target.samefile(world.state):
        raise ValueError("Phoenix helpers require the requested acceptance database")
    source = game.scenes.get(global_phoenix.SOURCE)
    room = game.scenes.get(global_phoenix.DESTINATION)
    if (
        world.game is not game
        or game.server_address[0] != "127.0.0.1"
        or world.sign_ins is not None
        or world.allow_registration
        or set(world.configured_accounts) != NAMES.keys()
        or source is None
        or not source.phoenix_readiness
        or source.party_instance_size != 3
        or source.party_floors != (212,)
        or room is None
        or not room.copy_progress
        or not room.copy_reward
        or room.copy_reward.get("item_id") != 2301
        or room.copy_deadline is None
        or room.copy_deadline <= world.clock()
    ):
        raise ValueError("Phoenix helpers require an active private diagnostic Phoenix acceptance profile")
    if keys.keys() != set(HELPERS) or any(
        not isinstance(keys[name], str)
        or not keys[name].isascii()
        or not secrets.compare_digest(keys[name], world.configured_accounts[name].access_key)
        for name in HELPERS
    ):
        raise ValueError("Provide the four designated Phoenix helper access keys")
    roles = {}
    for name, character in NAMES.items():
        matches = [row["id"] for row in world.account_store.characters(name) if row["name"] == character]
        if len(matches) != 1:
            raise ValueError(f"Missing prepared character {character} on account {name}")
        roles[name] = matches[0]
    return source, roles


def _release_ticket(game, account, token, ticket):
    """Revoke only the helper's unspent ticket and still-owned diagnostic session."""
    with game.tickets_lock:
        game.tickets.pop(ticket.encode("ascii"), None)
    with account.lock:
        if account.token == token:
            game.world.select_online_role(account, None)
            account.clear_session()


def _reserve_tickets(stack, game):
    """Check and reserve all four vacant accounts before the first TCP connection."""
    tickets = {}
    profiles = game.world.configured_accounts
    with ExitStack() as locks:
        for name in HELPERS:
            locks.enter_context(profiles[name].lock)
        for name in HELPERS:
            account = profiles[name]
            if account.game_socket is not None or game.session_valid(account, account.token):
                raise ValueError(f"Phoenix helper account {name} already has a session")
        for name in HELPERS:
            account = profiles[name]
            token = f"{name}.{secrets.token_urlsafe(32)}"
            account.token = token
            account.deadline = monotonic() + SESSION_SECONDS
            ticket = game.issue_ticket(account)["ticket"]
            stack.callback(_release_ticket, game, account, token, ticket)
            tickets[name] = ticket
    return tickets


def _read(client, opcode):
    """Read one expected native message while answering incoming server heartbeats."""
    return next(body for number, body in pending_packets(client, opcode) if number == opcode)


def _select(client, role, scenes):
    """Select the prepared role, acknowledge its scene and wait for the TCP barrier."""
    login = command_type(10003).FromString(_read(client, 10003))
    if login.f1 != 0 or role not in login.f6:
        raise ValueError("Phoenix helper ticket did not expose its designated role")
    client.send(11271, integer(1, role))
    result = command_type(12354).FromString(_read(client, 12354))
    if (result.f1, result.f2) != (0, role):
        raise ValueError("Phoenix helper role selection was refused")
    assignment = command_type(ENTER_SCENE).FromString(_read(client, ENTER_SCENE))
    if assignment.f1 not in scenes:
        raise ValueError("Phoenix helper role is outside the configured visit maps")
    client.send(SCENE_ACK, integer(1, 1))
    client.send(HEARTBEAT)
    _read(client, HEARTBEAT_RESULT)
    return assignment.f1, assignment.f2


def _own_party(game, role, leader, roster):
    """Confirm the helper, the leader and all three members in one database snapshot."""
    with game.world.transaction() as database:
        party = party_for(database, role)
        return (
            party is not None
            and party["leader_id"] == leader
            and {member["id"] for member in members(database, party["id"])} == roster
        )


def _watch(game, client, lobby, current, visited_scenes, identity, roles):
    """Respond to heartbeats, this leader's invite and this roster's Phoenix check."""
    name, leader_name, roster = identity
    role, leader = roles[name], roles[leader_name]
    while packet := client.receive():
        opcode, payload = packet
        if opcode == HEARTBEAT:
            client.send(HEARTBEAT_RESULT)
        elif opcode == ENTER_SCENE:
            assignment = command_type(opcode).FromString(payload)
            current = assignment.f1, assignment.f2
            if assignment.f1 in visited_scenes:
                client.send(SCENE_ACK, integer(1, 1))
        elif opcode == global_party.RECEIVE_INVITE and current == lobby:
            invitation = command_type(opcode).FromString(payload)
            accepted = (
                invitation.f1 == leader
                and invitation.f2 == NAMES[leader_name]
                and (invitation.f4, invitation.f5) == lobby
                and game.active_handler(game.world.configured_accounts[leader_name], leader) is not None
            )
            client.send(
                global_party.RESPOND,
                integer(1, int(accepted)) + integer(3, invitation.f1) + integer(5, invitation.f3),
            )
        elif opcode == global_phoenix.VIEW and current == lobby:
            view = command_type(opcode).FromString(payload)
            states = dict(zip(view.f1, view.f2))
            if (
                view.f3 == global_phoenix.DESTINATION
                and len(view.f1) == len(view.f2) == len(roster)
                and states.keys() == roster
                and set(states.values()) <= {0, 1}
                and states[role] == 0
                and states[leader] == 1
                and _own_party(game, role, leader, roster)
            ):
                client.send(global_phoenix.ANSWER, global_phoenix.OPEN_PAYLOAD)


def _watch_until_stopped(stopping, *args):
    """Treat local shutdown during a blocked read or write as normal completion."""
    try:
        _watch(*args)
    except (ConnectionError, EOFError):
        if not stopping.is_set():
            raise


class PhoenixHelpers:
    """Expose the selected role IDs and allow one helper to leave the screen scenario."""

    def __init__(self, game, roles, connections):
        """Keep the four socket lifetimes under the operator's context.

        Args:
            game: Local game listener that owns the corresponding handlers.
            roles: Helper account names and selected character IDs.
            connections: Active test connections with their readers and handlers.
        """
        self.roles = roles
        self._game = game
        self._connections = connections

    def disconnect(self, account):
        """Close one helper and wait for its native handler to leave the world.

        Args:
            account: One of the four helper account names.

        Raises:
            ValueError: The account is outside the helper roster.
            TimeoutError: The helper or its native handler did not close in time.
        """
        if account not in self.roles:
            raise ValueError(f"Not a Phoenix helper account: {account}")
        if (connection := self._connections.pop(account, None)) is None:
            return
        client, worker, handler, stopping = connection
        stopping.set()
        with suppress(OSError):
            client.socket.shutdown(SHUT_RDWR)
        worker.result(timeout=10)
        deadline = monotonic() + 10
        while monotonic() < deadline:
            with self._game.connections_lock:
                if handler not in self._game.connections:
                    return
            sleep(0.01)
        raise TimeoutError(f"Phoenix helper handler {account} did not disconnect")


@contextmanager
def phoenix_helpers(game, database, keys):
    """Run only the four prepared teammates on local TCP, with the two leaders untouched.

    Args:
        game: Running in-process diagnostic game listener.
        database: Explicit path of its disposable acceptance database.
        keys: Access keys of second, third, fifth and sixth on that listener.

    Yields:
        Helper role IDs and a way to disconnect one teammate during a run.

    Raises:
        ValueError: The profile, credentials, accounts or saved roles are unsuitable.
    """
    source, roles = _validate(game, database, keys)
    lobby = source.class_id, source.instance
    scenes = {source.class_id, global_phoenix.DESTINATION, *source.party_floors}
    with ExitStack() as stack:
        tickets = _reserve_tickets(stack, game)
        selected = {}
        for name in HELPERS:
            client = stack.enter_context(CASE.connect(game, tickets[name], send_mask=game.send_mask))
            current = _select(client, roles[name], scenes)
            handler = game.active_handler(game.world.configured_accounts[name], roles[name])
            if handler is None:
                raise ValueError(f"Phoenix helper {name} lost its admitted connection")
            selected[name] = client, current, handler
            client.socket.settimeout(None)
        with ExitStack() as workers:
            pool = workers.enter_context(ThreadPoolExecutor(max_workers=len(HELPERS)))
            connections = {}
            group = PhoenixHelpers(game, {name: roles[name] for name in HELPERS}, connections)
            for leader, *peers in ROSTERS:
                roster = {roles[name] for name in (leader, *peers)}
                for name in peers:
                    client, current, handler = selected[name]
                    stopping = Event()
                    work = pool.submit(
                        _watch_until_stopped,
                        stopping,
                        game,
                        client,
                        lobby,
                        current,
                        scenes,
                        (name, leader, roster),
                        roles,
                    )
                    connections[name] = client, work, handler, stopping
                    workers.callback(group.disconnect, name)
            yield group


@contextmanager
def operator_world(database, accounts_path, *, api_port=8060, game_port=19090):
    """Use the normal launcher with the operator's profile and existing listeners.

    Args:
        database: Existing writable copy of the prepared acceptance database.
        accounts_path: Explicit synthetic accounts file for this run.
        api_port: Existing diagnostic API port, or zero to allocate a test port.
        game_port: Existing game port, or zero to allocate a test port.

    Yields:
        Game server in the process running the local console.
    """
    files = ConfigFiles.load(map(Path, os.environ["PWM_ACCEPTANCE_PROFILE"].split(os.pathsep)))
    if files.model.server.client is not None:
        raise ValueError("The Phoenix console requires the diagnostic profile")
    ready = Future()

    def factory(world, **options):
        """Expose the game object produced by the standard runtime."""
        game = GlobalGameServer(world, **options)
        ready.set_result(game)
        return game

    def launch():
        """Run the diagnostic listeners and report synchronous startup failures."""
        try:
            start_world(
                ["--accounts-file", str(accounts_path)],
                database=database,
                api_port=api_port,
                game_port=game_port,
                settings=files.model,
                scenario=resolve_scenario(files),
                game_factory=factory,
            )
        except BaseException as error:
            if not ready.done():
                ready.set_exception(error)
            else:
                raise

    worker = Thread(target=launch, daemon=True)
    worker.start()
    game = ready.result(timeout=90)
    deadline = monotonic() + 10
    while game.world.game is not game:
        if not worker.is_alive() or monotonic() >= deadline:
            raise RuntimeError("Phoenix diagnostic listeners did not start")
        sleep(0.01)
    try:
        yield game
    finally:
        if worker.is_alive():
            game.world.shutdown()
        worker.join(timeout=10)
        if worker.is_alive():
            raise TimeoutError("Phoenix diagnostic listeners did not stop")


def operator_console(game, database, keys, *, read=input):
    """Operate the four helpers and the two prepared leaders from local stdin.

    Args:
        game: Running diagnostic game server.
        database: Its explicit acceptance copy.
        keys: Four synthetic helper access keys on this server.
        read: Command reader, normally the operator's terminal.
    """
    _, roles = _validate(game, database, keys)
    leaders = {roster[0]: roles[roster[0]] for roster in ROSTERS}
    print("Commands: start, stop, status, drop <helper>, floor <local|fourth>, quit", flush=True)
    with ExitStack() as stack:
        helpers = None
        while True:
            try:
                words = read("phoenix> ").split()
            except (EOFError, KeyboardInterrupt):
                return
            match words:
                case ["start"] if helpers is None:
                    try:
                        helpers = stack.enter_context(phoenix_helpers(game, database, keys))
                    except (ValueError, OSError, AssertionError) as error:
                        print(f"Helpers unavailable: {error}", flush=True)
                    else:
                        print("Four Phoenix helpers connected.", flush=True)
                case ["stop"] if helpers is not None:
                    stack.close()
                    helpers = None
                case ["drop", name] if helpers is not None and name in HELPERS:
                    helpers.disconnect(name)
                case ["floor", name] if name in leaders:
                    handler = game.active_handler(game.world.configured_accounts[name], leaders[name])
                    if handler is not None and handler.scene.class_id == global_phoenix.DESTINATION:
                        if not game.transfer_role(name, leaders[name], 212):
                            print("The active visit refused this floor transfer.", flush=True)
                    else:
                        print("Choose the acknowledged Phoenix leader on map 43.", flush=True)
                case ["status"]:
                    for name, role in roles.items():
                        live = game.active_handler(game.world.configured_accounts[name], role)
                        print(
                            f"{NAMES[name]}: {live.scene.class_id}/{live.scene.instance}"
                            if live
                            else f"{NAMES[name]}: offline"
                        )
                case ["quit"]:
                    return
                case _:
                    print("Command unavailable.", flush=True)


def main(argv=None):
    """Start the local Phoenix acceptance console with an explicit database copy."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepared-db", type=Path, required=True)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--accounts-file", type=Path, required=True)
    parser.add_argument("--api-port", type=int, default=8060)
    parser.add_argument("--game-port", type=int, default=19090)
    args = parser.parse_args(argv)
    if not args.database.is_file() or not args.prepared_db.is_file() or args.database.samefile(args.prepared_db):
        parser.error("--database must be a separate existing working copy of --prepared-db")
    keys = read_account_file(args.accounts_file)
    if keys.keys() != NAMES.keys():
        parser.error("--accounts-file must define only the six synthetic acceptance accounts")
    with operator_world(args.database, args.accounts_file, api_port=args.api_port, game_port=args.game_port) as game:
        operator_console(game, args.database, {name: keys[name] for name in HELPERS})


if __name__ == "__main__":
    main()
